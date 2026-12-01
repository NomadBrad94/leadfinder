"""Google Places API (New) Text Search, with a grid that splits busy cells."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Iterable

import httpx

from .geo import Rect

SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"

PLACE_FIELDS = [
    "id", "displayName", "formattedAddress", "location", "types", "primaryType",
    "nationalPhoneNumber", "internationalPhoneNumber", "websiteUri", "googleMapsUri",
    "rating", "userRatingCount", "businessStatus", "photos",
]
FIELD_MASK = ",".join(f"places.{f}" for f in PLACE_FIELDS) + ",nextPageToken"

MAX_PAGES = 3          # Google stops at 60 results (3 x 20)
PAGE_SIZE = 20
MIN_CELL_KM = 2.0      # don't split below this


@dataclass(frozen=True)
class Query:
    text: str
    included_type: str | None = None
    category: str = "holiday let"


# Free-text searches catch self-catering lets that Google tags only as "lodging".
DEFAULT_QUERIES: list[Query] = [
    Query("holiday cottage", category="holiday cottage"),
    Query("holiday let", category="holiday let"),
    Query("self catering accommodation", category="self catering"),
    Query("serviced apartment", category="serviced apartment"),
    Query("holiday home", category="holiday let"),
    Query("airbnb", category="holiday let"),
    Query("holiday lodge", category="lodge"),
    Query("shepherd's hut", category="glamping"),
    Query("glamping", category="glamping"),
    Query("cottage", included_type="cottage", category="holiday cottage"),
    Query("guest room", included_type="private_guest_room", category="private room"),
    Query("guest house", included_type="guest_house", category="guest house"),
    Query("farm stay", included_type="farmstay", category="farm stay"),
    Query("bed and breakfast", included_type="bed_and_breakfast", category="B&B"),
]


@dataclass
class SweepStats:
    requests: int = 0
    cells_searched: int = 0
    cells_split: int = 0
    errors: list[str] = field(default_factory=list)


class PlacesClient:
    def __init__(self, api_key: str, pause: float = 0.05):
        self.client = httpx.Client(
            timeout=30,
            headers={"X-Goog-Api-Key": api_key, "X-Goog-FieldMask": FIELD_MASK},
        )
        self.pause = pause
        self.stats = SweepStats()

    def _post(self, body: dict) -> dict:
        for attempt in range(4):
            self.stats.requests += 1
            r = self.client.post(SEARCH_URL, json=body)
            if r.status_code == 200:
                return r.json()
            if r.status_code in (429, 500, 503) and attempt < 3:
                time.sleep(2 ** attempt)
                continue
            raise RuntimeError(f"Places API {r.status_code}: {r.text[:300]}")
        raise RuntimeError("unreachable")

    def search_cell(self, q: Query, cell: Rect) -> tuple[list[dict], bool]:
        """Return (places, saturated). saturated=True means Google hit its 60 cap."""
        body = {
            "textQuery": q.text,
            "locationRestriction": cell.to_restriction(),
            "pageSize": PAGE_SIZE,
            "regionCode": "GB",
            "languageCode": "en-GB",
        }
        if q.included_type:
            body["includedType"] = q.included_type
            body["strictTypeFiltering"] = True
        out: list[dict] = []
        for page in range(MAX_PAGES):
            data = self._post(body)
            got = data.get("places") or []
            out.extend(got)
            token = data.get("nextPageToken")
            if not token or len(got) < PAGE_SIZE:
                return out, False
            body = {**body, "pageToken": token}
            time.sleep(self.pause)
        return out, True

    def sweep(
        self,
        queries: Iterable[Query],
        cells: list[Rect],
        on_places: Callable[[Query, list[dict]], None],
        log: Callable[[str], None] = print,
    ) -> SweepStats:
        for q in queries:
            stack = list(cells)
            found = 0
            while stack:
                cell = stack.pop()
                try:
                    places, saturated = self.search_cell(q, cell)
                except RuntimeError as e:
                    self.stats.errors.append(f"{q.text}: {e}")
                    log(f"  ! {e}")
                    continue
                self.stats.cells_searched += 1
                found += len(places)
                if places:
                    on_places(q, places)
                if saturated and cell.size_km() > MIN_CELL_KM:
                    self.stats.cells_split += 1
                    stack.extend(cell.split())
            log(f"  {q.text!r}: {found} results ({self.stats.requests} requests so far)")
        return self.stats


def estimate_requests(n_cells: int, n_queries: int) -> tuple[int, int]:
    """Rough (low, high) request count before splitting extra busy cells."""
    low = n_cells * n_queries
    return low, int(low * 1.8)
