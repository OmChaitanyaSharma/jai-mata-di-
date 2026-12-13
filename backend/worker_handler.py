"""AWS Lambda SQS Worker for async ride matching, S3 trip records, and SNS alerts."""

from __future__ import annotations

import json
import os
from typing import Any

from corridor import evaluate_corridor_match
from storage import get_storage


def _publish_sns(subject: str, message: str) -> None:
    topic_arn = os.environ.get("SNS_TOPIC_ARN", "").strip()
    if not topic_arn:
        return
    import boto3

    sns = boto3.client("sns", region_name=os.environ.get("AWS_REGION", "eu-north-1"))
    sns.publish(TopicArn=topic_arn, Subject=subject[:100], Message=message)


def _archive_trip_record_s3(trip: dict[str, Any]) -> None:
    bucket = os.environ.get("RECEIPTS_BUCKET_NAME", "").strip()
    if not bucket:
        return
    import boto3

    s3 = boto3.client("s3", region_name=os.environ.get("AWS_REGION", "eu-north-1"))
    key = f"trip-records/{trip['rideId']}.json"
    s3.put_object(
        Bucket=bucket,
        Key=key,
        Body=json.dumps(trip, indent=2).encode("utf-8"),
        ContentType="application/json",
    )


def process_event(event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    storage = get_storage()

    if event_type == "NEW_RIDE_MATCH":
        watchers = storage.list_matching_watchlist(
            payload["departureDate"], payload["windowId"]
        )
        matched = []
        for w in watchers:
            res = evaluate_corridor_match(payload, w["originId"], w["destId"])
            if res:
                matched.append(w["watcherName"])
        if matched:
            _publish_sns(
                "RideMesh Match Found",
                f"New ride {payload['rideId']} by {payload['hostName']} on {payload['departureDate']} "
                f"({payload['windowId']}) matches watchlist riders: {', '.join(matched)}.",
            )
        return {"matchedWatchers": len(matched)}

    if event_type == "RIDE_CONFIRMED":
        trip = payload.get("trip")
        if isinstance(trip, dict) and trip.get("rideId"):
            _archive_trip_record_s3(trip)
        _publish_sns(
            "RideMesh Pickup Confirmed",
            f"Rider {payload.get('riderName')} confirmed for ride {payload.get('rideId')} "
            f"at {payload.get('pickupPoint')} on {payload.get('departureDate')} {payload.get('departureTime')}.",
        )
        return {"archived": True}

    if event_type == "SAFETY_REPORT":
        _publish_sns(
            f"[RideMesh Safety Report] {payload.get('reason')}",
            f"Report {payload.get('reportId')} filed against ride {payload.get('rideId')} "
            f"by {payload.get('reporterName')}: {payload.get('details')}",
        )
        return {"notified": True}

    if event_type == "TRIP_SOS":
        _publish_sns(
            f"[URGENT RideMesh SOS] Ride {payload.get('rideId')}",
            f"SOS triggered by {payload.get('triggeredBy')} for ride {payload.get('rideId')} "
            f"(pickup: {payload.get('pickupPoint')}, date: {payload.get('departureDate')}). "
            f"Note: {payload.get('note')}",
        )
        return {"sosNotified": True}

    return {"ignored": True}


def lambda_handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    results = []
    for record in event.get("Records", []):
        body = json.loads(record["body"])
        res = process_event(body.get("eventType", ""), body.get("payload", {}))
        results.append(res)
    return {"processed": len(results), "results": results}
