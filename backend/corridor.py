"""Corridor matching, departure-window grouping, and cached Amazon Location lookups."""

from __future__ import annotations

import math
import os
from datetime import datetime, timezone
from typing import Any

HUBS: dict[str, dict[str, Any]] = {
    "campus25": {
        "id": "campus25",
        "name": "KIIT Campus 25 Gate",
        "short": "Campus 25",
        "zone": "KIIT North",
        "order": 1,
        "lat": 20.3612,
        "lon": 85.8240,
    },
    "qc4": {
        "id": "qc4",
        "name": "QC-4 Hostel Gate",
        "short": "QC-4",
        "zone": "KIIT Campus",
        "order": 2,
        "lat": 20.3563,
        "lon": 85.8211,
    },
    "kp7": {
        "id": "kp7",
        "name": "KP-7 Hostel Gate",
        "short": "KP-7",
        "zone": "KIIT Campus",
        "order": 3,
        "lat": 20.3547,
        "lon": 85.8145,
    },
    "kiit_sq": {
        "id": "kiit_sq",
        "name": "KIIT Square",
        "short": "KIIT Sq",
        "zone": "KIIT Main",
        "order": 4,
        "lat": 20.3534,
        "lon": 85.8266,
    },
    "patia": {
        "id": "patia",
        "name": "Patia Square",
        "short": "Patia",
        "zone": "Patia",
        "order": 5,
        "lat": 20.3446,
        "lon": 85.8245,
    },
    "nalco": {
        "id": "nalco",
        "name": "Kalinga Hospital / Nalco Sq",
        "short": "Nalco Sq",
        "zone": "Chandrasekharpur",
        "order": 6,
        "lat": 20.3208,
        "lon": 85.8186,
    },
    "jaydev": {
        "id": "jaydev",
        "name": "Jaydev Vihar Square",
        "short": "Jaydev Vihar",
        "zone": "Central BBSR",
        "order": 7,
        "lat": 20.2995,
        "lon": 85.8246,
    },
    "acharya": {
        "id": "acharya",
        "name": "Acharya Vihar",
        "short": "Acharya Vihar",
        "zone": "Central BBSR",
        "order": 8,
        "lat": 20.2974,
        "lon": 85.8342,
    },
    "station": {
        "id": "station",
        "name": "Bhubaneswar Railway Station (Master Canteen)",
        "short": "BBSR Station",
        "zone": "Transit Hub",
        "order": 9,
        "lat": 20.2673,
        "lon": 85.8435,
    },
    "airport": {
        "id": "airport",
        "name": "Biju Patnaik Int'l Airport (BBI)",
        "short": "BBI Airport",
        "zone": "Transit Hub",
        "order": 10,
        "lat": 20.2528,
        "lon": 85.8178,
    },
}

DEPARTURE_WINDOWS: list[dict[str, str]] = [
    {"id": "EARLY_MORNING", "label": "Early Morning", "range": "04:00 - 07:59"},
    {"id": "MIDDAY", "label": "Midday", "range": "08:00 - 13:59"},
    {"id": "EVENING", "label": "Evening", "range": "14:00 - 18:59"},
    {"id": "LATE_NIGHT", "label": "Late Night", "range": "19:00 - 23:59"},
]


def classify_departure_window(time_hhmm: str) -> str:
    """Map HH:MM departure time into a term-break departure window."""
    hour = int(time_hhmm.split(":")[0])
    if 4 <= hour < 8:
        return "EARLY_MORNING"
    if 8 <= hour < 14:
        return "MIDDAY"
    if 14 <= hour < 19:
        return "EVENING"
    return "LATE_NIGHT"


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in km."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return r * (2 * math.atan2(math.sqrt(a), math.sqrt(1 - a)))


def _point_to_segment_km(
    px: float, py: float, ax: float, ay: float, bx: float, by: float
) -> tuple[float, float]:
    """Return (perpendicular_distance_km, progress_t in [0, 1]) from P onto segment A->B."""
    # Local equirectangular projection around Bhubaneswar (~20.3 deg N)
    cos_lat = math.cos(math.radians(20.31))
    kx = 111.32 * cos_lat
    ky = 110.57
    px_k, py_k = px * ky, py * kx
    ax_k, ay_k = ax * ky, ay * kx
    bx_k, by_k = bx * ky, by * kx

    dx, dy = bx_k - ax_k, by_k - ay_k
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq < 1e-9:
        return math.hypot(px_k - ax_k, py_k - ay_k), 0.0

    t = ((px_k - ax_k) * dx + (py_k - ay_k) * dy) / seg_len_sq
    t_clamped = max(0.0, min(1.0, t))
    proj_x = ax_k + t_clamped * dx
    proj_y = ay_k + t_clamped * dy
    return math.hypot(px_k - proj_x, py_k - proj_y), t_clamped


def evaluate_corridor_match(
    ride: dict[str, Any],
    query_origin_id: str | None,
    query_dest_id: str | None,
) -> dict[str, Any] | None:
    """
    Determine whether a rider seeking (query_origin_id -> query_dest_id)
    matches the host ride along the same travel corridor.
    """
    if not query_origin_id and not query_dest_id:
        return {"matched": True, "score": 100, "matchType": "ALL_RIDES", "detourKm": 0.0}

    r_orig = HUBS.get(ride.get("originId", ""))
    r_dest = HUBS.get(ride.get("destId", ""))
    if not r_orig or not r_dest:
        return None

    # Exact endpoint match
    if (not query_origin_id or ride["originId"] == query_origin_id) and (
        not query_dest_id or ride["destId"] == query_dest_id
    ):
        return {"matched": True, "score": 100, "matchType": "EXACT_ROUTE", "detourKm": 0.0}

    q_orig = HUBS.get(query_origin_id) if query_origin_id else r_orig
    q_dest = HUBS.get(query_dest_id) if query_dest_id else r_dest
    if not q_orig or not q_dest:
        return None

    # Corridor projection check: rider's pickup & drop must lie within 2.5 km of host corridor
    # and preserve forward travel progress (t_origin < t_dest).
    dist_orig, t_orig = _point_to_segment_km(
        q_orig["lat"], q_orig["lon"], r_orig["lat"], r_orig["lon"], r_dest["lat"], r_dest["lon"]
    )
    dist_dest, t_dest = _point_to_segment_km(
        q_dest["lat"], q_dest["lon"], r_orig["lat"], r_orig["lon"], r_dest["lat"], r_dest["lon"]
    )

    max_detour = max(dist_orig, dist_dest)
    if max_detour <= 2.8 and t_orig < t_dest - 0.05:
        overlap_ratio = max(0.0, min(1.0, t_dest - t_orig))
        score = int(round(max(62, min(97, 98 - (max_detour * 7.5) - ((1 - overlap_ratio) * 18)))))
        return {
            "matched": True,
            "score": score,
            "matchType": "CORRIDOR_STOP",
            "detourKm": round(max_detour, 2),
        }

    return None


def compute_route_metrics(
    origin_id: str,
    dest_id: str,
    storage: Any = None,
) -> dict[str, Any]:
    """
    Return route distance, ETA, and coordinates using DynamoDB RouteCache first,
    then Amazon Location Service (if configured), with deterministic fallback.
    """
    orig = HUBS[origin_id]
    dest = HUBS[dest_id]
    cache_key = f"{origin_id}->{dest_id}"

    if storage is not None:
        cached = storage.get_cached_route(cache_key)
        if cached:
            return cached

    # Try Amazon Location Service when configured in AWS Lambda
    calculator_name = os.environ.get("LOCATION_CALCULATOR_NAME", "").strip()
    source = "haversine-road-model"
    distance_km = round(haversine_km(orig["lat"], orig["lon"], dest["lat"], dest["lon"]) * 1.28, 2)
    duration_min = max(8, int(round(distance_km * 2.3)))
    geometry = [[orig["lon"], orig["lat"]], [dest["lon"], dest["lat"]]]

    if calculator_name:
        try:
            import boto3

            loc = boto3.client("location", region_name=os.environ.get("AWS_REGION", "eu-north-1"))
            resp = loc.calculate_route(
                CalculatorName=calculator_name,
                DeparturePosition=[orig["lon"], orig["lat"]],
                DestinationPosition=[dest["lon"], dest["lat"]],
                TravelMode="Car",
                IncludeLegGeometry=True,
            )
            summary = resp["Summary"]
            distance_km = round(float(summary["Distance"]), 2)
            duration_min = max(5, int(round(float(summary["DurationSeconds"]) / 60.0)))
            legs = resp.get("Legs", [])
            if legs and legs[0].get("Geometry", {}).get("LineString"):
                geometry = legs[0]["Geometry"]["LineString"]
            source = "amazon-location-service"
        except Exception:
            # Fail safe to deterministic distance if Location Service quota/network blips
            source = "haversine-fallback"

    # Estimate standard auto/cab cost in INR (used purely for split display; no payments)
    est_cab_fare = int(max(80, min(900, round(55 + distance_km * 24, -1))))

    route_data = {
        "cacheKey": cache_key,
        "origin": orig,
        "destination": dest,
        "distanceKm": distance_km,
        "durationMin": duration_min,
        "estimatedTotalFareInr": est_cab_fare,
        "geometry": geometry,
        "source": source,
        "cachedAt": datetime.now(timezone.utc).isoformat(),
    }

    if storage is not None:
        storage.put_cached_route(cache_key, route_data)

    return route_data
