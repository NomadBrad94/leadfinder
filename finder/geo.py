"""Geography helpers: postcode lookup, distance, and the search grid."""
from __future__ import annotations

import math
from dataclasses import dataclass

import httpx

EARTH_KM = 6371.0088
KM_PER_MILE = 1.609344


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_KM * math.asin(math.sqrt(a))


def miles(km: float) -> float:
    return km / KM_PER_MILE


@dataclass(frozen=True)
class Rect:
    south: float
    west: float
    north: float
    east: float

    def to_restriction(self) -> dict:
        return {
            "rectangle": {
                "low": {"latitude": self.south, "longitude": self.west},
                "high": {"latitude": self.north, "longitude": self.east},
            }
        }

    def split(self) -> list["Rect"]:
        mlat, mlng = (self.south + self.north) / 2, (self.west + self.east) / 2
        return [
            Rect(self.south, self.west, mlat, mlng),
            Rect(self.south, mlng, mlat, self.east),
            Rect(mlat, self.west, self.north, mlng),
            Rect(mlat, mlng, self.north, self.east),
        ]

    def size_km(self) -> float:
        """Length of the rect's shorter side, in km."""
        mid = (self.south + self.north) / 2
        h = haversine_km(self.south, self.west, self.north, self.west)
        w = haversine_km(mid, self.west, mid, self.east)
        return min(h, w)

    def contains(self, lat: float, lng: float) -> bool:
        return self.south <= lat <= self.north and self.west <= lng <= self.east

    def intersects_circle(self, lat: float, lng: float, radius_km: float) -> bool:
        clat = min(max(lat, self.south), self.north)
        clng = min(max(lng, self.west), self.east)
        return haversine_km(lat, lng, clat, clng) <= radius_km


def build_grid(lat: float, lng: float, radius_km: float, cell_km: float) -> list[Rect]:
    """Square-ish cells covering the circle; cells entirely outside are dropped."""
    dlat = cell_km / 111.32
    dlng = cell_km / (111.32 * math.cos(math.radians(lat)))
    rlat = radius_km / 111.32
    rlng = radius_km / (111.32 * math.cos(math.radians(lat)))
    n_lat = math.ceil(2 * rlat / dlat)
    n_lng = math.ceil(2 * rlng / dlng)
    south0, west0 = lat - n_lat * dlat / 2, lng - n_lng * dlng / 2
    cells = []
    for i in range(n_lat):
        for j in range(n_lng):
            r = Rect(
                south0 + i * dlat,
                west0 + j * dlng,
                south0 + (i + 1) * dlat,
                west0 + (j + 1) * dlng,
            )
            if r.intersects_circle(lat, lng, radius_km):
                cells.append(r)
    return cells


def lookup_postcode(postcode: str, api_key: str | None = None) -> tuple[float, float]:
    """Postcode → (lat, lng). Tries postcodes.io, then Google Geocoding via Places."""
    pc = postcode.replace(" ", "")
    try:
        r = httpx.get(f"https://api.postcodes.io/postcodes/{pc}", timeout=10)
        if r.status_code == 200:
            res = r.json()["result"]
            return res["latitude"], res["longitude"]
    except httpx.HTTPError:
        pass
    if not api_key:
        raise RuntimeError(f"Could not look up {postcode}: postcodes.io unreachable and no Google key set")
    r = httpx.post(
        "https://places.googleapis.com/v1/places:searchText",
        headers={"X-Goog-Api-Key": api_key, "X-Goog-FieldMask": "places.location"},
        json={"textQuery": f"{postcode}, UK", "regionCode": "GB"},
        timeout=15,
    )
    r.raise_for_status()
    places = r.json().get("places") or []
    if not places:
        raise RuntimeError(f"Google could not find {postcode}")
    loc = places[0]["location"]
    return loc["latitude"], loc["longitude"]
