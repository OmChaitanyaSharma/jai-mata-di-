"""AWS Lambda HTTP API handler for RideMesh."""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from auth import UnauthorizedError, extract_caller
from corridor import (
    DEPARTURE_WINDOWS,
    HUBS,
    classify_departure_window,
    compute_route_metrics,
    evaluate_corridor_match,
)
from storage import ConflictError, ForbiddenError, NotFoundError, get_storage
from validation import (
    ValidationError,
    validate_create_ride,
    validate_join_request,
    validate_report,
    validate_watchlist,
)


def _cors_origin(event: dict[str, Any]) -> str:
    allowed = os.environ.get("ALLOWED_ORIGIN", "*").strip()
    if allowed == "*":
        return "*"
    headers = {str(k).lower(): v for k, v in (event.get("headers") or {}).items()}
    origin = headers.get("origin", "")
    allowed_list = [o.strip() for o in allowed.split(",") if o.strip()]
    return origin if origin in allowed_list else allowed_list[0]


def _response(event: dict[str, Any], status: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": _cors_origin(event),
            "Access-Control-Allow-Headers": "Content-Type,Authorization,X-Local-Demo-Token",
            "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
        "body": json.dumps(body),
    }


def _parse_body(event: dict[str, Any]) -> dict[str, Any]:
    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        import base64

        raw = base64.b64decode(raw).decode("utf-8")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValidationError("Invalid JSON body.") from exc
    if not isinstance(data, dict):
        raise ValidationError("Request body must be a JSON object.")
    return data


def _enqueue_sqs(event_type: str, payload: dict[str, Any]) -> bool:
    queue_url = os.environ.get("SQS_QUEUE_URL", "").strip()
    if not queue_url:
        return False
    try:
        import boto3

        sqs = boto3.client("sqs", region_name=os.environ.get("AWS_REGION", "eu-north-1"))
        sqs.send_message(
            QueueUrl=queue_url,
            MessageBody=json.dumps({"eventType": event_type, "payload": payload}),
        )
        return True
    except Exception:
        return False


def _sanitize_public_ride(ride: dict[str, Any], caller_sub: str | None) -> dict[str, Any]:
    """Strip sensitive fields (tripPin, raw hostSub, contactHint) from public board responses."""
    booked = max(0, int(ride["totalSeats"]) - int(ride["seatsAvailable"]))
    total_riders_if_joined = booked + 2  # host + existing riders + 1 prospective joiner
    est_fare = int(ride.get("estimatedTotalFareInr", 360))
    return {
        "rideId": ride["rideId"],
        "hostName": ride["hostName"],
        "hostHostel": ride["hostHostel"],
        "campusVerified": bool(ride.get("campusVerified", True)),
        "isOwnRide": bool(caller_sub and ride["hostSub"] == caller_sub),
        "originId": ride["originId"],
        "originName": HUBS[ride["originId"]]["name"],
        "originShort": HUBS[ride["originId"]]["short"],
        "destId": ride["destId"],
        "destName": HUBS[ride["destId"]]["name"],
        "destShort": HUBS[ride["destId"]]["short"],
        "pickupPoint": ride["pickupPoint"],
        "departureDate": ride["departureDate"],
        "departureTime": ride["departureTime"],
        "windowId": ride["windowId"],
        "totalSeats": int(ride["totalSeats"]),
        "seatsAvailable": int(ride["seatsAvailable"]),
        "vehicleType": ride["vehicleType"],
        "womenOnly": bool(ride.get("womenOnly", False)),
        "notes": ride.get("notes", ""),
        "distanceKm": float(ride.get("distanceKm", 14.0)),
        "durationMin": int(ride.get("durationMin", 30)),
        "estimatedTotalFareInr": est_fare,
        "estimatedSplitPerRiderInr": max(30, round(est_fare / total_riders_if_joined)),
        "status": ride.get("status", "OPEN"),
    }


def lambda_handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    http = event.get("requestContext", {}).get("http", {})
    method = (http.get("method") or event.get("httpMethod") or "GET").upper()
    path = (event.get("rawPath") or event.get("path") or "/").rstrip("/") or "/"

    if method == "OPTIONS":
        return _response(event, 204, {})

    try:
        storage = get_storage()

        # 1. Health & AWS capability check
        if method == "GET" and path == "/health":
            return _response(
                event,
                200,
                {
                    "ok": True,
                    "service": "ridemesh-api",
                    "region": os.environ.get("AWS_REGION", "eu-north-1"),
                    "paymentsEnabled": False,
                    "awsBindings": {
                        "dynamodb": bool(os.environ.get("DYNAMODB_TABLE_NAME")),
                        "locationService": bool(os.environ.get("LOCATION_CALCULATOR_NAME")),
                        "sqs": bool(os.environ.get("SQS_QUEUE_URL")),
                        "sns": bool(os.environ.get("SNS_TOPIC_ARN")),
                        "s3Receipts": bool(os.environ.get("RECEIPTS_BUCKET_NAME")),
                    },
                },
            )

        # 2. Transit hubs & departure windows
        if method == "GET" and path == "/hubs":
            return _response(
                event,
                200,
                {
                    "hubs": sorted(HUBS.values(), key=lambda h: h["order"]),
                    "windows": DEPARTURE_WINDOWS,
                },
            )

        # 3. Term-Break Departure Board + Corridor Matching
        if method == "GET" and path == "/rides":
            caller = extract_caller(event, required=False)
            caller_sub = caller["sub"] if caller else None
            params = event.get("queryStringParameters") or {}
            origin_q = (params.get("originId") or "").strip() or None
            dest_q = (params.get("destId") or "").strip() or None
            date_q = (params.get("date") or "").strip() or None
            window_q = (params.get("windowId") or "").strip() or None
            women_only_q = str(params.get("womenOnly", "")).lower() == "true"

            rides = storage.list_rides()
            matched_rides = []
            for r in rides:
                if r.get("status") == "CANCELLED":
                    continue
                if date_q and r["departureDate"] != date_q:
                    continue
                if window_q and r["windowId"] != window_q:
                    continue
                if women_only_q and not r.get("womenOnly"):
                    continue
                match = evaluate_corridor_match(r, origin_q, dest_q)
                if not match:
                    continue
                pub = _sanitize_public_ride(r, caller_sub)
                pub["matchScore"] = match["score"]
                pub["matchType"] = match["matchType"]
                pub["detourKm"] = match["detourKm"]
                matched_rides.append(pub)

            matched_rides.sort(
                key=lambda x: (-x["matchScore"], x["departureDate"], x["departureTime"])
            )
            return _response(
                event,
                200,
                {
                    "rides": matched_rides,
                    "windows": DEPARTURE_WINDOWS,
                    "notice": "Estimated split only. No in-app payments.",
                },
            )

        # 4. Route preview (uses DynamoDB RouteCache + Amazon Location Service)
        if method == "GET" and path == "/route-preview":
            params = event.get("queryStringParameters") or {}
            origin_id = (params.get("originId") or "").strip()
            dest_id = (params.get("destId") or "").strip()
            if origin_id not in HUBS or dest_id not in HUBS or origin_id == dest_id:
                raise ValidationError("Valid distinct originId and destId are required.")
            route = compute_route_metrics(origin_id, dest_id, storage=storage)
            return _response(event, 200, {"route": route})

        # 5. Post a new ride (Cognito JWT required)
        if method == "POST" and path == "/rides":
            caller = extract_caller(event, required=True)
            data = validate_create_ride(_parse_body(event))
            route = compute_route_metrics(data["originId"], data["destId"], storage=storage)
            ride_id = f"rm-{uuid.uuid4().hex[:8]}"
            now_iso = datetime.now(timezone.utc).isoformat()
            ride = {
                "rideId": ride_id,
                "hostSub": caller["sub"],
                "hostName": caller["name"],
                "hostHostel": caller["hostel"],
                "campusVerified": bool(caller.get("campusVerified", True)),
                "originId": data["originId"],
                "destId": data["destId"],
                "pickupPoint": data["pickupPoint"],
                "departureDate": data["departureDate"],
                "departureTime": data["departureTime"],
                "windowId": classify_departure_window(data["departureTime"]),
                "totalSeats": data["totalSeats"],
                "seatsAvailable": data["totalSeats"],
                "vehicleType": data["vehicleType"],
                "womenOnly": data["womenOnly"],
                "notes": data["notes"],
                "contactHint": data["contactHint"],
                "distanceKm": route["distanceKm"],
                "durationMin": route["durationMin"],
                "estimatedTotalFareInr": route["estimatedTotalFareInr"],
                "routeSource": route["source"],
                "status": "OPEN",
                "createdAt": now_iso,
            }
            created = storage.create_ride(ride)
            queued = _enqueue_sqs(
                "NEW_RIDE_MATCH",
                {
                    "rideId": ride_id,
                    "originId": ride["originId"],
                    "destId": ride["destId"],
                    "departureDate": ride["departureDate"],
                    "windowId": ride["windowId"],
                    "hostName": ride["hostName"],
                },
            )
            return _response(
                event,
                201,
                {
                    "ride": _sanitize_public_ride(created, caller["sub"]),
                    "asyncMatchQueued": queued,
                },
            )

        # 6. Join request + pickup confirmation point
        m_join = re.fullmatch(r"/rides/([a-zA-Z0-9_-]+)/join", path)
        if method == "POST" and m_join:
            caller = extract_caller(event, required=True)
            ride_id = m_join.group(1)
            data = validate_join_request(_parse_body(event))
            req = {
                "reqId": f"req-{uuid.uuid4().hex[:8]}",
                "rideId": ride_id,
                "riderSub": caller["sub"],
                "riderName": caller["name"],
                "riderHostel": caller["hostel"],
                "pickupHubId": data["pickupHubId"],
                "pickupNote": data["pickupNote"],
                "status": "PENDING",
                "createdAt": datetime.now(timezone.utc).isoformat(),
            }
            created_req = storage.create_join_request(req)
            return _response(event, 201, {"request": created_req})

        # 7. Host approves join request (atomic seat lock + Trip Record update)
        m_app = re.fullmatch(r"/rides/([a-zA-Z0-9_-]+)/requests/([a-zA-Z0-9_-]+)/approve", path)
        if method == "POST" and m_app:
            caller = extract_caller(event, required=True)
            ride_id, req_id = m_app.group(1), m_app.group(2)
            ride, req, trip = storage.approve_join_request(ride_id, req_id, caller["sub"])
            _enqueue_sqs(
                "RIDE_CONFIRMED",
                {
                    "rideId": ride_id,
                    "reqId": req_id,
                    "riderName": req["riderName"],
                    "pickupPoint": ride["pickupPoint"],
                    "departureDate": ride["departureDate"],
                    "departureTime": ride["departureTime"],
                    "trip": trip,
                },
            )
            return _response(
                event,
                200,
                {
                    "ride": _sanitize_public_ride(ride, caller["sub"]),
                    "request": req,
                    "tripRecord": trip,
                },
            )

        # 8. Host rejects join request
        m_rej = re.fullmatch(r"/rides/([a-zA-Z0-9_-]+)/requests/([a-zA-Z0-9_-]+)/reject", path)
        if method == "POST" and m_rej:
            caller = extract_caller(event, required=True)
            ride_id, req_id = m_rej.group(1), m_rej.group(2)
            req = storage.reject_join_request(ride_id, req_id, caller["sub"])
            return _response(event, 200, {"request": req})

        # 8b. Host cancels ride
        m_can = re.fullmatch(r"/rides/([a-zA-Z0-9_-]+)/cancel", path)
        if method == "POST" and m_can:
            caller = extract_caller(event, required=True)
            ride = storage.cancel_ride(m_can.group(1), caller["sub"])
            return _response(event, 200, {"ride": _sanitize_public_ride(ride, caller["sub"])})

        # 8c. Rider withdraws pending join request
        m_wd = re.fullmatch(r"/rides/([a-zA-Z0-9_-]+)/requests/([a-zA-Z0-9_-]+)/withdraw", path)
        if method == "POST" and m_wd:
            caller = extract_caller(event, required=True)
            req = storage.withdraw_join_request(m_wd.group(1), m_wd.group(2), caller["sub"])
            return _response(event, 200, {"request": req})

        # 9. My activity (hosted rides + pending requests + confirmed Trip Records)
        if method == "GET" and path == "/my/activity":
            caller = extract_caller(event, required=True)
            act = storage.list_my_activity(caller["sub"])
            hosted_clean = [
                {
                    "ride": _sanitize_public_ride(h["ride"], caller["sub"]),
                    "requests": h["requests"],
                }
                for h in act["hosted"]
            ]
            return _response(
                event,
                200,
                {
                    "hosted": hosted_clean,
                    "myRequests": act["myRequests"],
                    "confirmedTrips": act["confirmedTrips"],
                },
            )

        # 10. Trip Record (restricted to host & confirmed co-riders)
        m_trip = re.fullmatch(r"/trips/([a-zA-Z0-9_-]+)", path)
        if method == "GET" and m_trip:
            caller = extract_caller(event, required=True)
            trip = storage.get_trip_record(m_trip.group(1), caller["sub"])
            return _response(event, 200, {"tripRecord": trip})

        # 11. Safety / Incident Report
        if method == "POST" and path == "/reports":
            caller = extract_caller(event, required=True)
            data = validate_report(_parse_body(event))
            report = {
                "reportId": f"rep-{uuid.uuid4().hex[:8]}",
                "rideId": data["rideId"],
                "reporterSub": caller["sub"],
                "reporterName": caller["name"],
                "reason": data["reason"],
                "details": data["details"],
                "status": "OPEN",
                "createdAt": datetime.now(timezone.utc).isoformat(),
            }
            saved = storage.create_report(report)
            queued = _enqueue_sqs("SAFETY_REPORT", saved)
            return _response(
                event,
                201,
                {"reportId": saved["reportId"], "status": "RECEIVED", "alertQueued": queued},
            )

        # 12. Live Trip SOS alert (participants only)
        m_sos = re.fullmatch(r"/sos/([a-zA-Z0-9_-]+)", path)
        if method == "POST" and m_sos:
            caller = extract_caller(event, required=True)
            body = _parse_body(event)
            note = str(body.get("note", ""))[:160]
            sos = storage.create_sos_event(m_sos.group(1), caller["sub"], caller["name"], note)
            queued = _enqueue_sqs("TRIP_SOS", sos)
            return _response(event, 201, {"sos": sos, "alertQueued": queued})

        # 13. Departure-window watchlist alert
        if method == "POST" and path == "/watchlist":
            caller = extract_caller(event, required=True)
            data = validate_watchlist(_parse_body(event))
            watch = {
                "watchId": f"wtc-{uuid.uuid4().hex[:8]}",
                "watcherSub": caller["sub"],
                "watcherName": caller["name"],
                "watcherEmail": caller["email"],
                "originId": data["originId"],
                "destId": data["destId"],
                "departureDate": data["departureDate"],
                "windowId": data["windowId"],
                "createdAt": datetime.now(timezone.utc).isoformat(),
            }
            saved = storage.create_watchlist(watch)
            return _response(event, 201, {"watch": saved})

        return _response(event, 404, {"error": "Route not found."})

    except UnauthorizedError as exc:
        return _response(event, 401, {"error": str(exc)})
    except ForbiddenError as exc:
        return _response(event, 403, {"error": str(exc)})
    except NotFoundError as exc:
        return _response(event, 404, {"error": str(exc)})
    except (ValidationError, ConflictError) as exc:
        status = 409 if isinstance(exc, ConflictError) else 400
        return _response(event, status, {"error": str(exc)})
    except Exception:
        # Never leak stack traces or internal infrastructure details
        return _response(event, 500, {"error": "Internal server error."})
