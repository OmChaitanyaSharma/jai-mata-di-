"""Functional and Shannon adversarial pentest verification suite for RideMesh."""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

os.environ["LOCAL_DEV_MODE"] = "true"
os.environ["ALLOWED_ORIGIN"] = "https://example.cloudfront.net"

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import storage as storage_mod  # noqa: E402
from api_handler import lambda_handler  # noqa: E402
from corridor import evaluate_corridor_match  # noqa: E402


def _call(
    method: str,
    path: str,
    body: dict | None = None,
    token: str | None = None,
    qs: dict | None = None,
) -> tuple[int, dict]:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Local-Demo-Token"] = token
    event = {
        "rawPath": path,
        "queryStringParameters": qs or {},
        "headers": headers,
        "body": json.dumps(body) if body is not None else "",
        "isBase64Encoded": False,
        "requestContext": {"http": {"method": method}},
    }
    resp = lambda_handler(event, None)
    return int(resp["statusCode"]), json.loads(resp["body"] or "{}")


class RideMeshAndShannonTests(unittest.TestCase):
    def setUp(self) -> None:
        storage_mod._LOCAL_STORE = storage_mod.InMemoryStorage()

    def test_corridor_overlap_and_direction(self) -> None:
        ride = {"originId": "campus25", "destId": "airport"}
        exact = evaluate_corridor_match(ride, "campus25", "airport")
        self.assertIsNotNone(exact)
        self.assertEqual(exact["matchType"], "EXACT_ROUTE")

        corridor = evaluate_corridor_match(ride, "patia", "jaydev")
        self.assertIsNotNone(corridor)
        self.assertEqual(corridor["matchType"], "CORRIDOR_STOP")
        self.assertGreaterEqual(corridor["score"], 62)

        reverse = evaluate_corridor_match(ride, "airport", "campus25")
        self.assertIsNone(reverse)

    def test_end_to_end_flow_and_atomic_seat_lock(self) -> None:
        # Host Aarav posts a 1-seat ride
        status, created = _call(
            "POST",
            "/rides",
            body={
                "originId": "campus25",
                "destId": "airport",
                "pickupPoint": "Campus 25 Gate",
                "departureDate": "2026-12-15",
                "departureTime": "09:30",
                "totalSeats": 1,
                "vehicleType": "Cab",
                "womenOnly": False,
                "notes": "Morning flight share",
                "contactHint": "PIN 9911 at gate",
            },
            token="demo-student-aarav",
        )
        self.assertEqual(status, 201)
        ride_id = created["ride"]["rideId"]

        # Ananya and Rohan both request the last seat
        s1, req1 = _call(
            "POST",
            f"/rides/{ride_id}/join",
            body={"pickupHubId": "patia", "pickupNote": "Near Big Bazaar"},
            token="demo-student-ananya",
        )
        self.assertEqual(s1, 201)
        s2, req2 = _call(
            "POST",
            f"/rides/{ride_id}/join",
            body={"pickupHubId": "jaydev", "pickupNote": "Near Square"},
            token="demo-student-rohan",
        )
        self.assertEqual(s2, 201)

        # Aarav approves Ananya -> ride becomes FULL
        s_app, app_body = _call(
            "POST",
            f"/rides/{ride_id}/requests/{req1['request']['reqId']}/approve",
            token="demo-student-aarav",
        )
        self.assertEqual(s_app, 200)
        self.assertEqual(app_body["ride"]["seatsAvailable"], 0)
        self.assertEqual(app_body["ride"]["status"], "FULL")

        # Approving Rohan afterwards must fail with 409 Conflict (no overbooking)
        s_over, _ = _call(
            "POST",
            f"/rides/{ride_id}/requests/{req2['request']['reqId']}/approve",
            token="demo-student-aarav",
        )
        self.assertEqual(s_over, 409)

        # Confirmed co-rider Ananya can read Trip Record; unconfirmed Rohan gets 403 Forbidden
        s_trip_ok, trip_data = _call("GET", f"/trips/{ride_id}", token="demo-student-ananya")
        self.assertEqual(s_trip_ok, 200)
        self.assertIn("tripPin", trip_data["tripRecord"])

        s_trip_deny, _ = _call("GET", f"/trips/{ride_id}", token="demo-student-rohan")
        self.assertEqual(s_trip_deny, 403)

    def test_shannon_pentest_vectors(self) -> None:
        # 1. CWE-306: Unauthenticated write rejected
        s_unauth, _ = _call(
            "POST",
            "/rides",
            body={
                "originId": "kp7",
                "destId": "station",
                "pickupPoint": "Gate",
                "departureDate": "2026-12-15",
                "departureTime": "11:00",
                "totalSeats": 2,
            },
        )
        self.assertEqual(s_unauth, 401)

        # 2. CWE-284: Host spoofing ignored; caller sub enforced from auth context
        s_spoof, spoof_body = _call(
            "POST",
            "/rides",
            body={
                "hostSub": "demo-ananya-kiit-002",
                "originId": "kp7",
                "destId": "station",
                "pickupPoint": "KP-7 Gate",
                "departureDate": "2026-12-15",
                "departureTime": "11:00",
                "totalSeats": 2,
            },
            token="demo-student-aarav",
        )
        self.assertEqual(s_spoof, 201)
        rid = spoof_body["ride"]["rideId"]

        # Ananya joins Aarav's ride
        _, req = _call(
            "POST",
            f"/rides/{rid}/join",
            body={"pickupHubId": "patia"},
            token="demo-student-ananya",
        )

        # 3. CWE-639 (BOLA/IDOR): Rohan cannot approve Ananya's request on Aarav's ride
        s_idor, _ = _call(
            "POST",
            f"/rides/{rid}/requests/{req['request']['reqId']}/approve",
            token="demo-student-rohan",
        )
        self.assertEqual(s_idor, 403)

        # 4. CWE-79: XSS angle-bracket payload rejected cleanly
        s_xss, _ = _call(
            "POST",
            "/rides",
            body={
                "originId": "kp7",
                "destId": "station",
                "pickupPoint": "<script>alert(1)</script>",
                "departureDate": "2026-12-15",
                "departureTime": "12:00",
                "totalSeats": 2,
            },
            token="demo-student-aarav",
        )
        self.assertEqual(s_xss, 400)

        # 5. CWE-200: Public GET /rides never leaks tripPin or contactHint
        s_pub, pub_body = _call("GET", "/rides")
        self.assertEqual(s_pub, 200)
        for r in pub_body["rides"]:
            self.assertNotIn("tripPin", r)
            self.assertNotIn("contactHint", r)
            self.assertNotIn("hostSub", r)

        # 6. CWE-639: Non-owner cannot withdraw Ananya's request or cancel Aarav's ride
        s_wd_deny, _ = _call(
            "POST",
            f"/rides/{rid}/requests/{req['request']['reqId']}/withdraw",
            token="demo-student-rohan",
        )
        self.assertEqual(s_wd_deny, 403)

        s_can_deny, _ = _call("POST", f"/rides/{rid}/cancel", token="demo-student-rohan")
        self.assertEqual(s_can_deny, 403)

        # Owner CAN withdraw own request and host CAN cancel own ride
        s_wd_ok, wd_body = _call(
            "POST",
            f"/rides/{rid}/requests/{req['request']['reqId']}/withdraw",
            token="demo-student-ananya",
        )
        self.assertEqual(s_wd_ok, 200)
        self.assertEqual(wd_body["request"]["status"], "WITHDRAWN")

        s_can_ok, can_body = _call("POST", f"/rides/{rid}/cancel", token="demo-student-aarav")
        self.assertEqual(s_can_ok, 200)
        self.assertEqual(can_body["ride"]["status"], "CANCELLED")


if __name__ == "__main__":
    unittest.main(verbosity=2)
