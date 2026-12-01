"""SQLite storage. Leads are keyed on Google's place_id."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    place_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT,
    primary_type TEXT,
    types TEXT,
    address TEXT,
    lat REAL, lng REAL,
    distance_mi REAL,
    phone TEXT,
    phone_intl TEXT,
    website TEXT,
    emails TEXT,          -- JSON list
    airbnb_urls TEXT,     -- JSON list
    booking_urls TEXT,    -- JSON list
    vrbo_urls TEXT,       -- JSON list
    socials TEXT,         -- JSON object
    rating REAL,
    review_count INTEGER,
    business_status TEXT,
    maps_url TEXT,
    entity_type TEXT DEFAULT 'unknown',
    company_name TEXT,
    company_number TEXT,
    enriched_at TEXT,
    first_seen TEXT,
    last_refreshed TEXT
);
CREATE TABLE IF NOT EXISTS photos (
    place_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    name TEXT NOT NULL,
    width INTEGER, height INTEGER,
    attribution TEXT,     -- JSON list of {displayName, uri}
    PRIMARY KEY (place_id, idx)
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS outreach (
    place_id TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'new',
    notes TEXT DEFAULT '',
    updated_at TEXT
);
"""

STATUSES = ["new", "contacted", "interested", "not interested", "do not contact"]


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def upsert_place(conn: sqlite3.Connection, p: dict, category: str, distance_mi: float) -> bool:
    """Insert or refresh a place from a Places API result. Returns True if new."""
    pid = p["id"]
    loc = p.get("location") or {}
    existing = conn.execute("SELECT category FROM leads WHERE place_id=?", (pid,)).fetchone()
    ts = now()
    row = dict(
        place_id=pid,
        name=(p.get("displayName") or {}).get("text") or "Unnamed",
        primary_type=p.get("primaryType"),
        types=json.dumps(p.get("types") or []),
        address=p.get("formattedAddress"),
        lat=loc.get("latitude"), lng=loc.get("longitude"),
        distance_mi=round(distance_mi, 1),
        phone=p.get("nationalPhoneNumber"),
        phone_intl=p.get("internationalPhoneNumber"),
        website=p.get("websiteUri"),
        rating=p.get("rating"),
        review_count=p.get("userRatingCount"),
        business_status=p.get("businessStatus"),
        maps_url=p.get("googleMapsUri"),
        last_refreshed=ts,
    )
    if existing:
        sets = ", ".join(f"{k}=:{k}" for k in row if k != "place_id")
        conn.execute(f"UPDATE leads SET {sets} WHERE place_id=:place_id", row)
    else:
        row.update(category=category, first_seen=ts)
        cols = ", ".join(row)
        conn.execute(f"INSERT INTO leads ({cols}) VALUES ({', '.join(':' + k for k in row)})", row)
        conn.execute("INSERT OR IGNORE INTO outreach (place_id, updated_at) VALUES (?, ?)", (pid, ts))
    conn.execute("DELETE FROM photos WHERE place_id=?", (pid,))
    for i, ph in enumerate((p.get("photos") or [])[:10]):
        conn.execute(
            "INSERT INTO photos (place_id, idx, name, width, height, attribution) VALUES (?,?,?,?,?,?)",
            (pid, i, ph["name"], ph.get("widthPx"), ph.get("heightPx"),
             json.dumps(ph.get("authorAttributions") or [])),
        )
    return existing is None


def save_enrichment(conn: sqlite3.Connection, place_id: str, data: dict) -> None:
    conn.execute(
        """UPDATE leads SET emails=?, airbnb_urls=?, booking_urls=?, vrbo_urls=?, socials=?, enriched_at=?
           WHERE place_id=?""",
        (json.dumps(data.get("emails", [])), json.dumps(data.get("airbnb", [])),
         json.dumps(data.get("booking", [])), json.dumps(data.get("vrbo", [])),
         json.dumps(data.get("socials", {})), now(), place_id),
    )


def save_company(conn: sqlite3.Connection, place_id: str, entity_type: str,
                 name: str | None, number: str | None) -> None:
    conn.execute(
        "UPDATE leads SET entity_type=?, company_name=?, company_number=? WHERE place_id=?",
        (entity_type, name, number, place_id),
    )


def set_outreach(conn: sqlite3.Connection, place_id: str, status: str | None, notes: str | None) -> None:
    if status is not None and status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    conn.execute("INSERT OR IGNORE INTO outreach (place_id) VALUES (?)", (place_id,))
    if status is not None:
        conn.execute("UPDATE outreach SET status=? WHERE place_id=?", (status, place_id))
    if notes is not None:
        conn.execute("UPDATE outreach SET notes=? WHERE place_id=?", (notes, place_id))
    conn.execute("UPDATE outreach SET updated_at=? WHERE place_id=?", (now(), place_id))
    conn.commit()


JSON_COLS = ("types", "emails", "airbnb_urls", "booking_urls", "vrbo_urls", "socials")


def all_leads(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT l.*, COALESCE(o.status,'new') AS status, COALESCE(o.notes,'') AS notes
           FROM leads l LEFT JOIN outreach o USING (place_id)
           WHERE COALESCE(l.business_status,'') != 'CLOSED_PERMANENTLY'
           ORDER BY l.distance_mi"""
    ).fetchall()
    photos: dict[str, list[dict]] = {}
    for ph in conn.execute("SELECT * FROM photos ORDER BY place_id, idx"):
        photos.setdefault(ph["place_id"], []).append(
            {"name": ph["name"], "width": ph["width"], "height": ph["height"],
             "attribution": json.loads(ph["attribution"] or "[]")}
        )
    out = []
    for r in rows:
        d = dict(r)
        for c in JSON_COLS:
            d[c] = json.loads(d[c]) if d[c] else ({} if c == "socials" else [])
        d["photos"] = photos.get(d["place_id"], [])
        out.append(d)
    return out


def set_meta(conn: sqlite3.Connection, **kv) -> None:
    for k, v in kv.items():
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (k, json.dumps(v)))
    conn.commit()


def get_meta(conn: sqlite3.Connection) -> dict:
    return {r["key"]: json.loads(r["value"]) for r in conn.execute("SELECT key, value FROM meta")}
