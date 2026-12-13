"""Verified caller identity extraction from API Gateway Cognito JWT claims."""

from __future__ import annotations

import os
from typing import Any


class UnauthorizedError(PermissionError):
    """Raised when no verified caller identity is present."""


# Used strictly when LOCAL_DEV_MODE=true for local offline testing / adversarial tests.
# Never enabled in AWS Lambda production deployments.
LOCAL_DEMO_USERS: dict[str, dict[str, Any]] = {
    "demo-student-aarav": {
        "sub": "demo-aarav-kiit-001",
        "name": "Aarav Verma",
        "email": "aarav.2205123@kiit.ac.in",
        "hostel": "KP-7",
        "campusVerified": True,
    },
    "demo-student-ananya": {
        "sub": "demo-ananya-kiit-002",
        "name": "Ananya Das",
        "email": "ananya.2205488@kiit.ac.in",
        "hostel": "QC-4",
        "campusVerified": True,
    },
    "demo-student-rohan": {
        "sub": "demo-rohan-kiit-003",
        "name": "Rohan Mohanty",
        "email": "rohan.2205901@kiit.ac.in",
        "hostel": "KP-12",
        "campusVerified": True,
    },
}


def extract_caller(event: dict[str, Any], required: bool = True) -> dict[str, Any] | None:
    """
    Derive caller identity ONLY from API Gateway Cognito JWT authorizer claims.
    Never trust client-supplied user IDs in request bodies or query strings.
    """
    claims = (
        event.get("requestContext", {})
        .get("authorizer", {})
        .get("jwt", {})
        .get("claims")
    )

    if isinstance(claims, dict) and claims.get("sub"):
        email = str(claims.get("email", "")).lower()
        name = str(claims.get("name") or claims.get("cognito:username") or email.split("@")[0])
        hostel = str(claims.get("custom:hostel") or "KIIT Hostel")
        return {
            "sub": str(claims["sub"]),
            "email": email,
            "name": name,
            "hostel": hostel,
            "campusVerified": email.endswith("@kiit.ac.in") or bool(claims.get("email_verified")),
        }

    # Local dev / test harness fallback (explicitly gated behind LOCAL_DEV_MODE=true)
    if os.environ.get("LOCAL_DEV_MODE") == "true":
        headers = {str(k).lower(): v for k, v in (event.get("headers") or {}).items()}
        demo_token = headers.get("x-local-demo-token", "").strip()
        if demo_token in LOCAL_DEMO_USERS:
            return dict(LOCAL_DEMO_USERS[demo_token])

    if required:
        raise UnauthorizedError("Verified Cognito campus login required.")
    return None
