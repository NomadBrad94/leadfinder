"""Optional Companies House lookup: is this host a limited company?

This matters for UK PECR: marketing emails to limited companies are allowed with an
opt-out, but sole traders and partnerships are treated like individuals and need consent.
"""
from __future__ import annotations

import re
import time
from difflib import SequenceMatcher

import httpx

SEARCH_URL = "https://api.company-information.service.gov.uk/search/companies"
SUFFIX_RE = re.compile(r"\b(ltd|limited|llp|plc|t/a|the)\b\.?", re.I)


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", SUFFIX_RE.sub("", name.lower())).strip()


def postcode_of(address: str | None) -> str | None:
    if not address:
        return None
    m = re.search(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})\b", address.upper())
    return f"{m.group(1)} {m.group(2)}" if m else None


class CompaniesHouse:
    def __init__(self, api_key: str):
        self.client = httpx.Client(auth=(api_key, ""), timeout=15)

    def match(self, name: str, address: str | None) -> tuple[str, str | None, str | None]:
        """Return (entity_type, company_name, company_number)."""
        for attempt in range(3):
            r = self.client.get(SEARCH_URL, params={"q": name, "items_per_page": 10})
            if r.status_code == 429:
                time.sleep(60)  # 600 requests / 5 min limit
                continue
            break
        if r.status_code != 200:
            return "unknown", None, None
        target = norm(name)
        pc = postcode_of(address)
        best = None
        for item in r.json().get("items", []):
            if item.get("company_status") != "active":
                continue
            score = SequenceMatcher(None, target, norm(item.get("title", ""))).ratio()
            item_pc = (item.get("address") or {}).get("postal_code", "").upper()
            if pc and item_pc.replace(" ", "") == pc.replace(" ", ""):
                score += 0.2
            if score >= 0.88 and (best is None or score > best[0]):
                best = (score, item)
        if not best:
            return "unknown", None, None
        item = best[1]
        return "limited company", item.get("title"), item.get("company_number")
