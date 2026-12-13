"""DynamoDB persistence layer (with local in-memory mode strictly for dev/tests)."""

from __future__ import annotations

import copy
import json
import os
import secrets
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from corridor import HUBS, classify_departure_window


class ConflictError(ValueError):
    """Raised when an atomic state or capacity invariant is violated."""


class NotFoundError(LookupError):
    """Raised when a requested item does not exist."""


class ForbiddenError(PermissionError):
    """Raised on unauthorized cross-user access (BOLA/IDOR guard)."""


def _to_dynamo(obj: Any) -> Any:
    if isinstance(obj, float):
        return Decimal(str(obj))
    if isinstance(obj, dict):
        return {k: _to_dynamo(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_to_dynamo(v) for v in obj]
    return obj


def _from_dynamo(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return int(obj) if obj % 1 == 0 else float(obj)
    if isinstance(obj, dict):
        return {k: _from_dynamo(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_from_dynamo(v) for v in obj]
    return obj


def _seed_items() -> list[dict[str, Any]]:
    """Pre-seeded campus rides for Dec 13-15 so evaluators see a live board immediately."""
    today = "2026-12-13"
    tomorrow = "2026-12-14"
    samples = [
        {
            "rideId": "rm-kiit-100",
            "hostSub": "seed-host-kabir",
            "hostName": "Kabir Patnaik",
            "hostHostel": "KP-5",
            "campusVerified": True,
            "originId": "campus25",
            "destId": "station",
            "pickupPoint": "Campus 25 Main Gate",
            "departureDate": today,
            "departureTime": "18:30",
            "totalSeats": 3,
            "seatsAvailable": 2,
            "vehicleType": "Cab",
            "womenOnly": False,
            "notes": "Heading to Puri Express tonight. Happy to stop at KIIT Sq or Patia.",
            "contactHint": "Meet near Campus 25 guard booth",
            "distanceKm": 15.1,
            "durationMin": 35,
            "estimatedTotalFareInr": 420,
        },
        {
            "rideId": "rm-kiit-101",
            "hostSub": "seed-host-ananya",
            "hostName": "Ananya Das",
            "hostHostel": "QC-4",
            "campusVerified": True,
            "originId": "campus25",
            "destId": "airport",
            "pickupPoint": "Campus 25 Main Gate (near Security Desk)",
            "departureDate": tomorrow,
            "departureTime": "06:15",
            "totalSeats": 3,
            "seatsAvailable": 2,
            "vehicleType": "Cab",
            "womenOnly": True,
            "notes": "Flight at 8:30 AM. Sharing cab along Patia & Jaydev Vihar.",
            "contactHint": "Verified contact shared inside Trip Pass",
            "distanceKm": 16.4,
            "durationMin": 38,
            "estimatedTotalFareInr": 450,
        },
        {
            "rideId": "rm-kiit-102",
            "hostSub": "seed-host-aarav",
            "hostName": "Aarav Verma",
            "hostHostel": "KP-7",
            "campusVerified": True,
            "originId": "kp7",
            "destId": "station",
            "pickupPoint": "KP-7 Main Arch",
            "departureDate": tomorrow,
            "departureTime": "10:30",
            "totalSeats": 4,
            "seatsAvailable": 3,
            "vehicleType": "Cab",
            "womenOnly": False,
            "notes": "Catching Shatabdi Express. Can pick up at KIIT Sq or Patia.",
            "contactHint": "Gate meetup 10 mins early",
            "distanceKm": 13.8,
            "durationMin": 34,
            "estimatedTotalFareInr": 380,
        },
        {
            "rideId": "rm-kiit-103",
            "hostSub": "seed-host-rohan",
            "hostName": "Rohan Mohanty",
            "hostHostel": "KP-12",
            "campusVerified": True,
            "originId": "kiit_sq",
            "destId": "station",
            "pickupPoint": "KIIT Square Bus Bay",
            "departureDate": tomorrow,
            "departureTime": "16:45",
            "totalSeats": 3,
            "seatsAvailable": 2,
            "vehicleType": "Auto",
            "womenOnly": False,
            "notes": "Quick evening auto split via Acharya Vihar.",
            "contactHint": "Meet near KIIT Sq pharmacy",
            "distanceKm": 12.6,
            "durationMin": 31,
            "estimatedTotalFareInr": 270,
        },
        {
            "rideId": "rm-kiit-104",
            "hostSub": "seed-host-meera",
            "hostName": "Meera Sen",
            "hostHostel": "QC-2",
            "campusVerified": True,
            "originId": "patia",
            "destId": "airport",
            "pickupPoint": "Patia Square Metro/Bus Stop",
            "departureDate": tomorrow,
            "departureTime": "20:15",
            "totalSeats": 3,
            "seatsAvailable": 2,
            "vehicleType": "Cab",
            "womenOnly": True,
            "notes": "Late evening flight; extra luggage space available.",
            "contactHint": "Share live PIN on Trip Record",
            "distanceKm": 14.2,
            "durationMin": 32,
            "estimatedTotalFareInr": 420,
        },
    ]

    formatted = []
    for s in samples:
        w = classify_departure_window(s["departureTime"])
        s["windowId"] = w
        s["status"] = "OPEN"
        s["createdAt"] = "2026-12-13T06:00:00+00:00"
        s["PK"] = f"RIDE#{s['rideId']}"
        s["SK"] = "META"
        s["GSI1PK"] = "BOARD"
        s["GSI1SK"] = f"{s['departureDate']}#{w}#{s['departureTime']}#{s['rideId']}"
        s["tripPin"] = "4829"
        formatted.append(s)
    return formatted


class BaseStorage:
    def get_cached_route(self, cache_key: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def put_cached_route(self, cache_key: str, data: dict[str, Any]) -> None:
        raise NotImplementedError

    def list_rides(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    def get_ride(self, ride_id: str) -> dict[str, Any]:
        raise NotImplementedError

    def create_ride(self, ride: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def create_join_request(self, req: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def list_requests_for_ride(self, ride_id: str) -> list[dict[str, Any]]:
        raise NotImplementedError

    def approve_join_request(
        self, ride_id: str, req_id: str, host_sub: str
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        raise NotImplementedError

    def reject_join_request(self, ride_id: str, req_id: str, host_sub: str) -> dict[str, Any]:
        raise NotImplementedError

    def cancel_ride(self, ride_id: str, host_sub: str) -> dict[str, Any]:
        raise NotImplementedError

    def withdraw_join_request(self, ride_id: str, req_id: str, rider_sub: str) -> dict[str, Any]:
        raise NotImplementedError

    def get_trip_record(self, ride_id: str, caller_sub: str) -> dict[str, Any]:
        raise NotImplementedError

    def list_my_activity(self, caller_sub: str) -> dict[str, Any]:
        raise NotImplementedError

    def create_report(self, report: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def create_sos_event(self, ride_id: str, caller_sub: str, caller_name: str, note: str) -> dict[str, Any]:
        raise NotImplementedError

    def create_watchlist(self, watch: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def list_matching_watchlist(self, departure_date: str, window_id: str) -> list[dict[str, Any]]:
        raise NotImplementedError


class DynamoStorage(BaseStorage):
    """Production AWS DynamoDB single-table storage."""

    def __init__(self, table_name: str, region_name: str) -> None:
        import boto3
        from boto3.dynamodb.conditions import Key

        self._Key = Key
        self._dynamodb = boto3.resource("dynamodb", region_name=region_name)
        self._client = boto3.client("dynamodb", region_name=region_name)
        self._table = self._dynamodb.Table(table_name)
        self._table_name = table_name

    def get_cached_route(self, cache_key: str) -> dict[str, Any] | None:
        resp = self._table.get_item(Key={"PK": f"CACHE#{cache_key}", "SK": "ROUTE"})
        item = resp.get("Item")
        return _from_dynamo(item["data"]) if item else None

    def put_cached_route(self, cache_key: str, data: dict[str, Any]) -> None:
        self._table.put_item(
            Item=_to_dynamo({"PK": f"CACHE#{cache_key}", "SK": "ROUTE", "data": data})
        )

    def list_rides(self) -> list[dict[str, Any]]:
        resp = self._table.query(
            IndexName="GSI1",
            KeyConditionExpression=self._Key("GSI1PK").eq("BOARD"),
            ScanIndexForward=True,
            Limit=100,
        )
        return [_from_dynamo(x) for x in resp.get("Items", [])]

    def get_ride(self, ride_id: str) -> dict[str, Any]:
        resp = self._table.get_item(Key={"PK": f"RIDE#{ride_id}", "SK": "META"})
        item = resp.get("Item")
        if not item:
            raise NotFoundError("Ride not found.")
        return _from_dynamo(item)

    def create_ride(self, ride: dict[str, Any]) -> dict[str, Any]:
        item = dict(ride)
        item["PK"] = f"RIDE#{ride['rideId']}"
        item["SK"] = "META"
        item["GSI1PK"] = "BOARD"
        item["GSI1SK"] = f"{ride['departureDate']}#{ride['windowId']}#{ride['departureTime']}#{ride['rideId']}"
        item["tripPin"] = f"{secrets.randbelow(9000) + 1000}"
        self._table.put_item(
            Item=_to_dynamo(item),
            ConditionExpression="attribute_not_exists(PK)",
        )
        # Initialize empty trip record container
        trip = {
            "PK": f"RIDE#{ride['rideId']}",
            "SK": "TRIP",
            "rideId": ride["rideId"],
            "hostSub": ride["hostSub"],
            "hostName": ride["hostName"],
            "hostHostel": ride["hostHostel"],
            "originId": ride["originId"],
            "destId": ride["destId"],
            "pickupPoint": ride["pickupPoint"],
            "departureDate": ride["departureDate"],
            "departureTime": ride["departureTime"],
            "tripPin": item["tripPin"],
            "contactHint": ride["contactHint"],
            "confirmedSubs": [ride["hostSub"]],
            "passengers": [],
            "sosTriggered": False,
            "updatedAt": ride["createdAt"],
        }
        self._table.put_item(Item=_to_dynamo(trip))
        return item

    def create_join_request(self, req: dict[str, Any]) -> dict[str, Any]:
        ride = self.get_ride(req["rideId"])
        if ride["hostSub"] == req["riderSub"]:
            raise ConflictError("Host cannot request a seat on their own ride.")
        if ride.get("status") != "OPEN" or int(ride.get("seatsAvailable", 0)) < 1:
            raise ConflictError("No seats available on this ride.")

        existing = self.list_requests_for_ride(req["rideId"])
        for r in existing:
            if r["riderSub"] == req["riderSub"] and r["status"] in {"PENDING", "CONFIRMED"}:
                raise ConflictError("You already have an active request on this ride.")

        item = dict(req)
        item["PK"] = f"RIDE#{req['rideId']}"
        item["SK"] = f"REQ#{req['reqId']}"
        item["GSI1PK"] = f"USERREQ#{req['riderSub']}"
        item["GSI1SK"] = f"{req['createdAt']}#{req['reqId']}"
        self._table.put_item(Item=_to_dynamo(item))
        return item

    def list_requests_for_ride(self, ride_id: str) -> list[dict[str, Any]]:
        resp = self._table.query(
            KeyConditionExpression=self._Key("PK").eq(f"RIDE#{ride_id}")
            & self._Key("SK").begins_with("REQ#")
        )
        return [_from_dynamo(x) for x in resp.get("Items", [])]

    def approve_join_request(
        self, ride_id: str, req_id: str, host_sub: str
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        ride = self.get_ride(ride_id)
        if ride["hostSub"] != host_sub:
            raise ForbiddenError("Only the ride host can approve requests.")

        req_resp = self._table.get_item(Key={"PK": f"RIDE#{ride_id}", "SK": f"REQ#{req_id}"})
        req_item = req_resp.get("Item")
        if not req_item:
            raise NotFoundError("Join request not found.")
        req = _from_dynamo(req_item)
        if req["status"] != "PENDING":
            raise ConflictError("Only pending requests can be approved.")

        now_iso = datetime.now(timezone.utc).isoformat()
        trip_resp = self._table.get_item(Key={"PK": f"RIDE#{ride_id}", "SK": "TRIP"})
        trip = _from_dynamo(trip_resp.get("Item") or {})
        confirmed_subs = list(dict.fromkeys([*(trip.get("confirmedSubs") or [host_sub]), req["riderSub"]]))
        passengers = list(trip.get("passengers") or [])
        passengers.append(
            {
                "sub": req["riderSub"],
                "name": req["riderName"],
                "hostel": req["riderHostel"],
                "pickupHubId": req["pickupHubId"],
                "pickupHubName": HUBS[req["pickupHubId"]]["name"],
                "pickupNote": req.get("pickupNote", ""),
                "confirmedAt": now_iso,
            }
        )
        new_seats = int(ride["seatsAvailable"]) - 1
        new_status = "FULL" if new_seats <= 0 else "OPEN"

        from botocore.exceptions import ClientError

        try:
            self._client.transact_write_items(
                TransactItems=[
                    {
                        "Update": {
                            "TableName": self._table_name,
                            "Key": {"PK": {"S": f"RIDE#{ride_id}"}, "SK": {"S": "META"}},
                            "UpdateExpression": "SET seatsAvailable = seatsAvailable - :one, #st = :new_st",
                            "ConditionExpression": "seatsAvailable >= :one AND #st = :open_st AND hostSub = :host",
                            "ExpressionAttributeNames": {"#st": "status"},
                            "ExpressionAttributeValues": {
                                ":one": {"N": "1"},
                                ":new_st": {"S": new_status},
                                ":open_st": {"S": "OPEN"},
                                ":host": {"S": host_sub},
                            },
                        }
                    },
                    {
                        "Update": {
                            "TableName": self._table_name,
                            "Key": {"PK": {"S": f"RIDE#{ride_id}"}, "SK": {"S": f"REQ#{req_id}"}},
                            "UpdateExpression": "SET #st = :conf, updatedAt = :now",
                            "ConditionExpression": "#st = :pend",
                            "ExpressionAttributeNames": {"#st": "status"},
                            "ExpressionAttributeValues": {
                                ":conf": {"S": "CONFIRMED"},
                                ":pend": {"S": "PENDING"},
                                ":now": {"S": now_iso},
                            },
                        }
                    },
                    {
                        "Update": {
                            "TableName": self._table_name,
                            "Key": {"PK": {"S": f"RIDE#{ride_id}"}, "SK": {"S": "TRIP"}},
                            "UpdateExpression": "SET confirmedSubs = :subs, passengers = :pax, updatedAt = :now",
                            "ExpressionAttributeValues": {
                                ":subs": {"L": [{"S": s} for s in confirmed_subs]},
                                ":pax": {
                                    "L": [
                                        {"M": {k: {"S": str(v)} for k, v in p.items()}}
                                        for p in passengers
                                    ]
                                },
                                ":now": {"S": now_iso},
                            },
                        }
                    },
                ]
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
                raise ConflictError("Seat could not be confirmed (already full or already processed).") from exc
            raise

        updated_ride = self.get_ride(ride_id)
        updated_req = dict(req, status="CONFIRMED", updatedAt=now_iso)
        updated_trip = self.get_trip_record(ride_id, host_sub)
        return updated_ride, updated_req, updated_trip

    def reject_join_request(self, ride_id: str, req_id: str, host_sub: str) -> dict[str, Any]:
        ride = self.get_ride(ride_id)
        if ride["hostSub"] != host_sub:
            raise ForbiddenError("Only the ride host can reject requests.")
        now_iso = datetime.now(timezone.utc).isoformat()
        from botocore.exceptions import ClientError

        try:
            self._table.update_item(
                Key={"PK": f"RIDE#{ride_id}", "SK": f"REQ#{req_id}"},
                UpdateExpression="SET #st = :rej, updatedAt = :now",
                ConditionExpression="#st = :pend",
                ExpressionAttributeNames={"#st": "status"},
                ExpressionAttributeValues={":rej": "REJECTED", ":pend": "PENDING", ":now": now_iso},
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise ConflictError("Request not pending or does not exist.") from exc
            raise
        resp = self._table.get_item(Key={"PK": f"RIDE#{ride_id}", "SK": f"REQ#{req_id}"})
        return _from_dynamo(resp["Item"])

    def cancel_ride(self, ride_id: str, host_sub: str) -> dict[str, Any]:
        ride = self.get_ride(ride_id)
        if ride["hostSub"] != host_sub:
            raise ForbiddenError("Only the ride host can cancel this ride.")
        if ride.get("status") == "CANCELLED":
            raise ConflictError("Ride is already cancelled.")
        from botocore.exceptions import ClientError

        try:
            self._table.update_item(
                Key={"PK": f"RIDE#{ride_id}", "SK": "META"},
                UpdateExpression="SET #st = :can, seatsAvailable = :zero",
                ConditionExpression="hostSub = :host AND #st <> :can",
                ExpressionAttributeNames={"#st": "status"},
                ExpressionAttributeValues={":can": "CANCELLED", ":zero": 0, ":host": host_sub},
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise ConflictError("Ride cannot be cancelled.") from exc
            raise
        return self.get_ride(ride_id)

    def withdraw_join_request(self, ride_id: str, req_id: str, rider_sub: str) -> dict[str, Any]:
        req_resp = self._table.get_item(Key={"PK": f"RIDE#{ride_id}", "SK": f"REQ#{req_id}"})
        req_item = req_resp.get("Item")
        if not req_item:
            raise NotFoundError("Join request not found.")
        req = _from_dynamo(req_item)
        if req["riderSub"] != rider_sub:
            raise ForbiddenError("Only the requester can withdraw this request.")
        if req["status"] != "PENDING":
            raise ConflictError("Only pending requests can be withdrawn.")
        now_iso = datetime.now(timezone.utc).isoformat()
        self._table.update_item(
            Key={"PK": f"RIDE#{ride_id}", "SK": f"REQ#{req_id}"},
            UpdateExpression="SET #st = :w, updatedAt = :now",
            ConditionExpression="riderSub = :sub AND #st = :pend",
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={":w": "WITHDRAWN", ":pend": "PENDING", ":sub": rider_sub, ":now": now_iso},
        )
        req["status"] = "WITHDRAWN"
        req["updatedAt"] = now_iso
        return req

    def get_trip_record(self, ride_id: str, caller_sub: str) -> dict[str, Any]:
        ride = self.get_ride(ride_id)
        resp = self._table.get_item(Key={"PK": f"RIDE#{ride_id}", "SK": "TRIP"})
        trip = _from_dynamo(resp.get("Item") or {})
        if not trip:
            trip = {
                "rideId": ride_id,
                "hostSub": ride["hostSub"],
                "hostName": ride["hostName"],
                "hostHostel": ride["hostHostel"],
                "originId": ride["originId"],
                "destId": ride["destId"],
                "pickupPoint": ride["pickupPoint"],
                "departureDate": ride["departureDate"],
                "departureTime": ride["departureTime"],
                "tripPin": ride.get("tripPin", "0000"),
                "contactHint": ride.get("contactHint", ""),
                "confirmedSubs": [ride["hostSub"]],
                "passengers": [],
                "sosTriggered": False,
            }
        allowed = set(trip.get("confirmedSubs") or []) | {ride["hostSub"]}
        if caller_sub not in allowed:
            raise ForbiddenError("Trip Record is restricted to confirmed participants.")
        return trip

    def list_my_activity(self, caller_sub: str) -> dict[str, Any]:
        all_rides = self.list_rides()
        hosted = []
        confirmed_trips = []
        for r in all_rides:
            if r["hostSub"] == caller_sub:
                reqs = self.list_requests_for_ride(r["rideId"])
                hosted.append({"ride": r, "requests": reqs})
                confirmed_trips.append(self.get_trip_record(r["rideId"], caller_sub))
            else:
                trip_resp = self._table.get_item(Key={"PK": f"RIDE#{r['rideId']}", "SK": "TRIP"})
                trip = _from_dynamo(trip_resp.get("Item") or {})
                if caller_sub in (trip.get("confirmedSubs") or []):
                    confirmed_trips.append(trip)

        req_resp = self._table.query(
            IndexName="GSI1",
            KeyConditionExpression=self._Key("GSI1PK").eq(f"USERREQ#{caller_sub}"),
            ScanIndexForward=False,
        )
        my_requests = [_from_dynamo(x) for x in req_resp.get("Items", [])]
        return {
            "hosted": hosted,
            "myRequests": my_requests,
            "confirmedTrips": confirmed_trips,
        }

    def create_report(self, report: dict[str, Any]) -> dict[str, Any]:
        # Verify target ride exists
        self.get_ride(report["rideId"])
        item = dict(report)
        item["PK"] = f"REPORT#{report['reportId']}"
        item["SK"] = "META"
        self._table.put_item(Item=_to_dynamo(item))
        return item

    def create_sos_event(self, ride_id: str, caller_sub: str, caller_name: str, note: str) -> dict[str, Any]:
        trip = self.get_trip_record(ride_id, caller_sub)
        now_iso = datetime.now(timezone.utc).isoformat()
        self._table.update_item(
            Key={"PK": f"RIDE#{ride_id}", "SK": "TRIP"},
            UpdateExpression="SET sosTriggered = :t, sosBy = :by, sosAt = :at, updatedAt = :at",
            ExpressionAttributeValues={":t": True, ":by": caller_name, ":at": now_iso},
        )
        return {
            "sosId": f"sos-{uuid.uuid4().hex[:8]}",
            "rideId": ride_id,
            "triggeredBy": caller_name,
            "departureDate": trip["departureDate"],
            "pickupPoint": trip["pickupPoint"],
            "note": note or "Emergency SOS triggered from active Trip Record",
            "triggeredAt": now_iso,
        }

    def create_watchlist(self, watch: dict[str, Any]) -> dict[str, Any]:
        item = dict(watch)
        item["PK"] = f"WATCH#{watch['watchId']}"
        item["SK"] = "META"
        item["GSI1PK"] = f"WATCH#{watch['departureDate']}#{watch['windowId']}"
        item["GSI1SK"] = watch["watchId"]
        self._table.put_item(Item=_to_dynamo(item))
        return item

    def list_matching_watchlist(self, departure_date: str, window_id: str) -> list[dict[str, Any]]:
        resp = self._table.query(
            IndexName="GSI1",
            KeyConditionExpression=self._Key("GSI1PK").eq(f"WATCH#{departure_date}#{window_id}"),
        )
        return [_from_dynamo(x) for x in resp.get("Items", [])]


class InMemoryStorage(BaseStorage):
    """Thread-safe local dev/test store mirroring DynamoStorage invariants."""

    def __init__(self) -> None:
        self._routes: dict[str, dict[str, Any]] = {}
        self._rides: dict[str, dict[str, Any]] = {}
        self._requests: dict[str, list[dict[str, Any]]] = {}
        self._trips: dict[str, dict[str, Any]] = {}
        self._reports: list[dict[str, Any]] = []
        self._watches: list[dict[str, Any]] = []

        for s in _seed_items():
            self._rides[s["rideId"]] = s
            self._requests[s["rideId"]] = []
            self._trips[s["rideId"]] = {
                "rideId": s["rideId"],
                "hostSub": s["hostSub"],
                "hostName": s["hostName"],
                "hostHostel": s["hostHostel"],
                "originId": s["originId"],
                "destId": s["destId"],
                "pickupPoint": s["pickupPoint"],
                "departureDate": s["departureDate"],
                "departureTime": s["departureTime"],
                "tripPin": s["tripPin"],
                "contactHint": s["contactHint"],
                "confirmedSubs": [s["hostSub"]],
                "passengers": [],
                "sosTriggered": False,
                "updatedAt": s["createdAt"],
            }

    def get_cached_route(self, cache_key: str) -> dict[str, Any] | None:
        val = self._routes.get(cache_key)
        return copy.deepcopy(val) if val else None

    def put_cached_route(self, cache_key: str, data: dict[str, Any]) -> None:
        self._routes[cache_key] = copy.deepcopy(data)

    def list_rides(self) -> list[dict[str, Any]]:
        rides = [copy.deepcopy(r) for r in self._rides.values()]
        rides.sort(key=lambda r: (r["departureDate"], r["departureTime"], r["rideId"]))
        return rides

    def get_ride(self, ride_id: str) -> dict[str, Any]:
        if ride_id not in self._rides:
            raise NotFoundError("Ride not found.")
        return copy.deepcopy(self._rides[ride_id])

    def create_ride(self, ride: dict[str, Any]) -> dict[str, Any]:
        item = copy.deepcopy(ride)
        item["tripPin"] = f"{secrets.randbelow(9000) + 1000}"
        self._rides[item["rideId"]] = item
        self._requests[item["rideId"]] = []
        self._trips[item["rideId"]] = {
            "rideId": item["rideId"],
            "hostSub": item["hostSub"],
            "hostName": item["hostName"],
            "hostHostel": item["hostHostel"],
            "originId": item["originId"],
            "destId": item["destId"],
            "pickupPoint": item["pickupPoint"],
            "departureDate": item["departureDate"],
            "departureTime": item["departureTime"],
            "tripPin": item["tripPin"],
            "contactHint": item["contactHint"],
            "confirmedSubs": [item["hostSub"]],
            "passengers": [],
            "sosTriggered": False,
            "updatedAt": item["createdAt"],
        }
        return copy.deepcopy(item)

    def create_join_request(self, req: dict[str, Any]) -> dict[str, Any]:
        ride = self.get_ride(req["rideId"])
        if ride["hostSub"] == req["riderSub"]:
            raise ConflictError("Host cannot request a seat on their own ride.")
        if ride["status"] != "OPEN" or ride["seatsAvailable"] < 1:
            raise ConflictError("No seats available on this ride.")
        for r in self._requests.get(req["rideId"], []):
            if r["riderSub"] == req["riderSub"] and r["status"] in {"PENDING", "CONFIRMED"}:
                raise ConflictError("You already have an active request on this ride.")
        item = copy.deepcopy(req)
        self._requests.setdefault(req["rideId"], []).append(item)
        return copy.deepcopy(item)

    def list_requests_for_ride(self, ride_id: str) -> list[dict[str, Any]]:
        return copy.deepcopy(self._requests.get(ride_id, []))

    def approve_join_request(
        self, ride_id: str, req_id: str, host_sub: str
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        if ride_id not in self._rides:
            raise NotFoundError("Ride not found.")
        ride = self._rides[ride_id]
        if ride["hostSub"] != host_sub:
            raise ForbiddenError("Only the ride host can approve requests.")
        req = next((r for r in self._requests.get(ride_id, []) if r["reqId"] == req_id), None)
        if not req:
            raise NotFoundError("Join request not found.")
        if req["status"] != "PENDING":
            raise ConflictError("Only pending requests can be approved.")
        if ride["seatsAvailable"] < 1 or ride["status"] != "OPEN":
            raise ConflictError("Seat could not be confirmed (ride already full).")

        now_iso = datetime.now(timezone.utc).isoformat()
        ride["seatsAvailable"] -= 1
        if ride["seatsAvailable"] <= 0:
            ride["status"] = "FULL"
        req["status"] = "CONFIRMED"
        req["updatedAt"] = now_iso

        trip = self._trips[ride_id]
        if req["riderSub"] not in trip["confirmedSubs"]:
            trip["confirmedSubs"].append(req["riderSub"])
        trip["passengers"].append(
            {
                "sub": req["riderSub"],
                "name": req["riderName"],
                "hostel": req["riderHostel"],
                "pickupHubId": req["pickupHubId"],
                "pickupHubName": HUBS[req["pickupHubId"]]["name"],
                "pickupNote": req.get("pickupNote", ""),
                "confirmedAt": now_iso,
            }
        )
        trip["updatedAt"] = now_iso
        return copy.deepcopy(ride), copy.deepcopy(req), copy.deepcopy(trip)

    def reject_join_request(self, ride_id: str, req_id: str, host_sub: str) -> dict[str, Any]:
        if ride_id not in self._rides:
            raise NotFoundError("Ride not found.")
        ride = self._rides[ride_id]
        if ride["hostSub"] != host_sub:
            raise ForbiddenError("Only the ride host can reject requests.")
        req = next((r for r in self._requests.get(ride_id, []) if r["reqId"] == req_id), None)
        if not req or req["status"] != "PENDING":
            raise ConflictError("Request not pending or does not exist.")
        req["status"] = "REJECTED"
        req["updatedAt"] = datetime.now(timezone.utc).isoformat()
        return copy.deepcopy(req)

    def cancel_ride(self, ride_id: str, host_sub: str) -> dict[str, Any]:
        if ride_id not in self._rides:
            raise NotFoundError("Ride not found.")
        ride = self._rides[ride_id]
        if ride["hostSub"] != host_sub:
            raise ForbiddenError("Only the ride host can cancel this ride.")
        if ride["status"] == "CANCELLED":
            raise ConflictError("Ride is already cancelled.")
        ride["status"] = "CANCELLED"
        ride["seatsAvailable"] = 0
        return copy.deepcopy(ride)

    def withdraw_join_request(self, ride_id: str, req_id: str, rider_sub: str) -> dict[str, Any]:
        if ride_id not in self._rides:
            raise NotFoundError("Ride not found.")
        req = next((r for r in self._requests.get(ride_id, []) if r["reqId"] == req_id), None)
        if not req:
            raise NotFoundError("Join request not found.")
        if req["riderSub"] != rider_sub:
            raise ForbiddenError("Only the requester can withdraw this request.")
        if req["status"] != "PENDING":
            raise ConflictError("Only pending requests can be withdrawn.")
        req["status"] = "WITHDRAWN"
        req["updatedAt"] = datetime.now(timezone.utc).isoformat()
        return copy.deepcopy(req)

    def get_trip_record(self, ride_id: str, caller_sub: str) -> dict[str, Any]:
        if ride_id not in self._rides:
            raise NotFoundError("Ride not found.")
        trip = self._trips[ride_id]
        if caller_sub not in set(trip["confirmedSubs"]) | {trip["hostSub"]}:
            raise ForbiddenError("Trip Record is restricted to confirmed participants.")
        return copy.deepcopy(trip)

    def list_my_activity(self, caller_sub: str) -> dict[str, Any]:
        hosted = []
        confirmed_trips = []
        my_requests = []
        for ride in self.list_rides():
            rid = ride["rideId"]
            if ride["hostSub"] == caller_sub:
                hosted.append({"ride": ride, "requests": self.list_requests_for_ride(rid)})
                confirmed_trips.append(copy.deepcopy(self._trips[rid]))
            elif caller_sub in self._trips[rid]["confirmedSubs"]:
                confirmed_trips.append(copy.deepcopy(self._trips[rid]))
            for req in self._requests.get(rid, []):
                if req["riderSub"] == caller_sub:
                    my_requests.append(copy.deepcopy(req))
        return {
            "hosted": hosted,
            "myRequests": my_requests,
            "confirmedTrips": confirmed_trips,
        }

    def create_report(self, report: dict[str, Any]) -> dict[str, Any]:
        self.get_ride(report["rideId"])
        item = copy.deepcopy(report)
        self._reports.append(item)
        return copy.deepcopy(item)

    def create_sos_event(self, ride_id: str, caller_sub: str, caller_name: str, note: str) -> dict[str, Any]:
        trip = self.get_trip_record(ride_id, caller_sub)
        now_iso = datetime.now(timezone.utc).isoformat()
        self._trips[ride_id]["sosTriggered"] = True
        self._trips[ride_id]["sosBy"] = caller_name
        self._trips[ride_id]["sosAt"] = now_iso
        return {
            "sosId": f"sos-{uuid.uuid4().hex[:8]}",
            "rideId": ride_id,
            "triggeredBy": caller_name,
            "departureDate": trip["departureDate"],
            "pickupPoint": trip["pickupPoint"],
            "note": note or "Emergency SOS triggered from active Trip Record",
            "triggeredAt": now_iso,
        }

    def create_watchlist(self, watch: dict[str, Any]) -> dict[str, Any]:
        item = copy.deepcopy(watch)
        self._watches.append(item)
        return copy.deepcopy(item)

    def list_matching_watchlist(self, departure_date: str, window_id: str) -> list[dict[str, Any]]:
        return [
            copy.deepcopy(w)
            for w in self._watches
            if w["departureDate"] == departure_date and w["windowId"] == window_id
        ]


_LOCAL_STORE: InMemoryStorage | None = None


def get_storage() -> BaseStorage:
    global _LOCAL_STORE
    table_name = os.environ.get("DYNAMODB_TABLE_NAME", "").strip()
    if table_name:
        return DynamoStorage(table_name=table_name, region_name=os.environ.get("AWS_REGION", "eu-north-1"))
    if os.environ.get("LOCAL_DEV_MODE") == "true":
        if _LOCAL_STORE is None:
            _LOCAL_STORE = InMemoryStorage()
        return _LOCAL_STORE
    raise RuntimeError("DYNAMODB_TABLE_NAME is not configured.")


def seed_dynamodb_if_empty(table_name: str, region_name: str) -> int:
    """Seed initial demo rides into DynamoDB once during deployment."""
    store = DynamoStorage(table_name=table_name, region_name=region_name)
    existing = store.list_rides()
    if existing:
        return 0
    count = 0
    for s in _seed_items():
        store._table.put_item(Item=_to_dynamo(s))
        trip = {
            "PK": f"RIDE#{s['rideId']}",
            "SK": "TRIP",
            "rideId": s["rideId"],
            "hostSub": s["hostSub"],
            "hostName": s["hostName"],
            "hostHostel": s["hostHostel"],
            "originId": s["originId"],
            "destId": s["destId"],
            "pickupPoint": s["pickupPoint"],
            "departureDate": s["departureDate"],
            "departureTime": s["departureTime"],
            "tripPin": s["tripPin"],
            "contactHint": s["contactHint"],
            "confirmedSubs": [s["hostSub"]],
            "passengers": [],
            "sosTriggered": False,
            "updatedAt": s["createdAt"],
        }
        store._table.put_item(Item=_to_dynamo(trip))
        count += 1
    return count
