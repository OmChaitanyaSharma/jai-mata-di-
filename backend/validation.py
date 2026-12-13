"""Strict server-side input validation and sanitization."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from corridor import HUBS

ALLOWED_VEHICLE_TYPES = {"Cab", "Auto", "Personal Car"}
ALLOWED_REPORT_REASONS = {
    "NO_SHOW",
    "UNSAFE_BEHAVIOUR",
    "ROUTE_DEVIATION",
    "FAKE_LISTING",
    "OTHER",
}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
TAG_RE = re.compile(r"[<>]")


class ValidationError(ValueError):
    """Raised when request payload fails schema or security checks."""


def _clean_text(value: Any, field: str, max_len: int, required: bool = False) -> str:
    if value is None:
        if required:
            raise ValidationError(f"{field} is required.")
        return ""
    if not isinstance(value, str):
        raise ValidationError(f"{field} must be a string.")
    cleaned = " ".join(value.strip().split())
    if required and not cleaned:
        raise ValidationError(f"{field} cannot be empty.")
    if len(cleaned) > max_len:
        raise ValidationError(f"{field} exceeds maximum length of {max_len}.")
    if TAG_RE.search(cleaned):
        raise ValidationError(f"{field} cannot contain < or > characters.")
    return cleaned


def validate_create_ride(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValidationError("JSON body must be an object.")

    origin_id = _clean_text(payload.get("originId"), "originId", 32, required=True)
    dest_id = _clean_text(payload.get("destId"), "destId", 32, required=True)
    if origin_id not in HUBS or dest_id not in HUBS:
        raise ValidationError("Invalid campus or transit hub.")
    if origin_id == dest_id:
        raise ValidationError("Origin and destination must be different.")

    pickup_point = _clean_text(payload.get("pickupPoint"), "pickupPoint", 80, required=True)
    departure_date = _clean_text(payload.get("departureDate"), "departureDate", 10, required=True)
    departure_time = _clean_text(payload.get("departureTime"), "departureTime", 5, required=True)
    if not DATE_RE.match(departure_date):
        raise ValidationError("departureDate must use YYYY-MM-DD format.")
    try:
        datetime.strptime(departure_date, "%Y-%m-%d")
    except ValueError as exc:
        raise ValidationError("departureDate is not a valid calendar date.") from exc
    if not TIME_RE.match(departure_time):
        raise ValidationError("departureTime must use 24h HH:MM format.")

    try:
        total_seats = int(payload.get("totalSeats", 3))
    except (TypeError, ValueError) as exc:
        raise ValidationError("totalSeats must be an integer.") from exc
    if not (1 <= total_seats <= 6):
        raise ValidationError("totalSeats must be between 1 and 6.")

    vehicle_type = _clean_text(payload.get("vehicleType") or "Cab", "vehicleType", 24, required=True)
    if vehicle_type not in ALLOWED_VEHICLE_TYPES:
        raise ValidationError("Invalid vehicleType.")

    women_only = bool(payload.get("womenOnly", False))
    notes = _clean_text(payload.get("notes", ""), "notes", 160, required=False)
    contact_hint = _clean_text(payload.get("contactHint", ""), "contactHint", 60, required=False)

    return {
        "originId": origin_id,
        "destId": dest_id,
        "pickupPoint": pickup_point,
        "departureDate": departure_date,
        "departureTime": departure_time,
        "totalSeats": total_seats,
        "vehicleType": vehicle_type,
        "womenOnly": women_only,
        "notes": notes,
        "contactHint": contact_hint or "Share via verified Trip Record",
    }


def validate_join_request(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValidationError("JSON body must be an object.")
    pickup_hub_id = _clean_text(payload.get("pickupHubId"), "pickupHubId", 32, required=True)
    if pickup_hub_id not in HUBS:
        raise ValidationError("Invalid pickupHubId.")
    pickup_note = _clean_text(payload.get("pickupNote", ""), "pickupNote", 120, required=False)
    return {
        "pickupHubId": pickup_hub_id,
        "pickupNote": pickup_note,
    }


def validate_report(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValidationError("JSON body must be an object.")
    ride_id = _clean_text(payload.get("rideId"), "rideId", 64, required=True)
    reason = _clean_text(payload.get("reason"), "reason", 32, required=True)
    if reason not in ALLOWED_REPORT_REASONS:
        raise ValidationError("Invalid report reason.")
    details = _clean_text(payload.get("details"), "details", 400, required=True)
    return {
        "rideId": ride_id,
        "reason": reason,
        "details": details,
    }


def validate_watchlist(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValidationError("JSON body must be an object.")
    origin_id = _clean_text(payload.get("originId"), "originId", 32, required=True)
    dest_id = _clean_text(payload.get("destId"), "destId", 32, required=True)
    if origin_id not in HUBS or dest_id not in HUBS or origin_id == dest_id:
        raise ValidationError("Invalid corridor hubs for alert.")
    departure_date = _clean_text(payload.get("departureDate"), "departureDate", 10, required=True)
    if not DATE_RE.match(departure_date):
        raise ValidationError("departureDate must use YYYY-MM-DD.")
    window_id = _clean_text(payload.get("windowId"), "windowId", 24, required=True)
    if window_id not in {"EARLY_MORNING", "MIDDAY", "EVENING", "LATE_NIGHT"}:
        raise ValidationError("Invalid departure window.")
    return {
        "originId": origin_id,
        "destId": dest_id,
        "departureDate": departure_date,
        "windowId": window_id,
    }
