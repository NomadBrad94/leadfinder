"""Read a host's own website for business emails and the listing links they publish."""
from __future__ import annotations

import asyncio
import re
from collections import defaultdict
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx

USER_AGENT = "Mozilla/5.0 (compatible; HolidayLetLeadFinder/1.0)"
EXTRA_PATHS = ["/contact", "/contact-us", "/about", "/book", "/booking"]
MAX_PAGES_PER_SITE = 5
MAX_BYTES = 1_500_000

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}")
MAILTO_RE = re.compile(r"mailto:([^\"'?>\s]+)", re.I)
AIRBNB_RE = re.compile(r"https?://(?:www\.)?airbnb\.[a-z.]+/(?:rooms|h)/[A-Za-z0-9_-]+", re.I)
BOOKING_RE = re.compile(r"https?://(?:www\.)?booking\.com/hotel/[a-z]{2}/[A-Za-z0-9_.-]+", re.I)
VRBO_RE = re.compile(r"https?://(?:www\.)?vrbo\.com/[0-9]+[a-z]*", re.I)
FACEBOOK_RE = re.compile(r"https?://(?:www\.|m\.)?facebook\.com/(?!sharer|share|plugins|tr\b|dialog)[A-Za-z0-9_.\-/]+", re.I)
INSTAGRAM_RE = re.compile(r"https?://(?:www\.)?instagram\.com/(?!p/|explore|reel)[A-Za-z0-9_.]+", re.I)
CONTACT_LINK_RE = re.compile(r"href=[\"']([^\"'#]*(?:contact|enquir|book)[^\"'#]*)[\"']", re.I)

BAD_EMAIL_SUFFIX = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".js", ".css")
BAD_EMAIL_DOMAINS = (
    "sentry.io", "sentry-next.wixpress.com", "wixpress.com", "example.com", "domain.com",
    "email.com", "yourdomain.com", "godaddy.com", "squarespace.com",
)


def clean_email(e: str) -> str | None:
    e = e.strip().strip(".").lower()
    if e.endswith(BAD_EMAIL_SUFFIX) or "@" not in e:
        return None
    domain = e.split("@", 1)[1]
    if any(domain == d or domain.endswith("." + d) for d in BAD_EMAIL_DOMAINS):
        return None
    if re.match(r"^[0-9a-f]{16,}@", e):  # tracking hashes
        return None
    return e


def _uniq(items) -> list[str]:
    seen, out = set(), []
    for i in items:
        k = i.rstrip("/").lower()
        if k not in seen:
            seen.add(k)
            out.append(i.rstrip("/"))
    return out


def extract(html: str) -> dict:
    """Pull emails, listing links and socials out of one page of HTML."""
    raw_emails = MAILTO_RE.findall(html) + EMAIL_RE.findall(html)
    emails = _uniq(filter(None, (clean_email(e) for e in raw_emails)))
    return {
        "emails": emails,
        "airbnb": _uniq(AIRBNB_RE.findall(html)),
        "booking": _uniq(BOOKING_RE.findall(html)),
        "vrbo": _uniq(VRBO_RE.findall(html)),
        "facebook": _uniq(FACEBOOK_RE.findall(html)),
        "instagram": _uniq(INSTAGRAM_RE.findall(html)),
    }


def merge(results: list[dict]) -> dict:
    out: dict[str, list[str]] = defaultdict(list)
    for r in results:
        for k, v in r.items():
            out[k].extend(v)
    merged = {k: _uniq(v) for k, v in out.items()}
    return {
        "emails": merged.get("emails", [])[:5],
        "airbnb": merged.get("airbnb", [])[:10],
        "booking": merged.get("booking", [])[:5],
        "vrbo": merged.get("vrbo", [])[:5],
        "socials": {
            k: merged[k][0] for k in ("facebook", "instagram") if merged.get(k)
        },
    }


class SiteReader:
    def __init__(self, concurrency: int = 8):
        self.sem = asyncio.Semaphore(concurrency)
        self.client = httpx.AsyncClient(
            timeout=12, follow_redirects=True, headers={"User-Agent": USER_AGENT}
        )

    async def close(self):
        await self.client.aclose()

    async def _get(self, url: str) -> str | None:
        try:
            r = await self.client.get(url)
        except (httpx.HTTPError, ValueError):
            return None
        ctype = r.headers.get("content-type", "")
        if r.status_code != 200 or "html" not in ctype:
            return None
        return r.text[:MAX_BYTES]

    async def _robots(self, base: str) -> RobotFileParser:
        rp = RobotFileParser()
        try:
            r = await self.client.get(urljoin(base, "/robots.txt"))
            rp.parse(r.text.splitlines() if r.status_code == 200 else [])
        except httpx.HTTPError:
            rp.parse([])
        return rp

    async def read_site(self, website: str) -> dict:
        async with self.sem:
            parsed = urlparse(website)
            if parsed.scheme not in ("http", "https"):
                return merge([])
            host = parsed.netloc.lower()
            # Hosts who link to their Airbnb/Facebook page as their "website".
            if any(d in host for d in ("airbnb.", "facebook.com", "booking.com", "instagram.com")):
                return merge([extract(website)])
            base = f"{parsed.scheme}://{parsed.netloc}"
            robots = await self._robots(base)
            home = await self._get(website) if robots.can_fetch(USER_AGENT, website) else None
            if home is None:
                return merge([])
            pages = [extract(home)]
            candidates = [urljoin(website, h) for h in CONTACT_LINK_RE.findall(home)]
            candidates += [urljoin(base, p) for p in EXTRA_PATHS]
            seen = {website.rstrip("/")}
            for url in candidates:
                if len(pages) >= MAX_PAGES_PER_SITE:
                    break
                u = urlparse(url)
                if u.netloc.lower() != host or url.rstrip("/") in seen:
                    continue
                seen.add(url.rstrip("/"))
                if not robots.can_fetch(USER_AGENT, url):
                    continue
                await asyncio.sleep(0.5)  # be polite to small sites
                html = await self._get(url)
                if html:
                    pages.append(extract(html))
            return merge(pages)


async def enrich_many(items: list[tuple[str, str]], on_result, concurrency: int = 8) -> int:
    """items: (place_id, website). on_result(place_id, data) is called for each."""
    reader = SiteReader(concurrency)
    done = 0

    async def one(pid: str, site: str):
        nonlocal done
        try:
            data = await asyncio.wait_for(reader.read_site(site), timeout=60)
        except Exception:  # one bad site must not stop the run
            data = merge([])
        on_result(pid, data)
        done += 1
        if done % 50 == 0:
            print(f"  enriched {done}/{len(items)}")

    try:
        await asyncio.gather(*(one(p, s) for p, s in items))
    finally:
        await reader.close()
    return done
