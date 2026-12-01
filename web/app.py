"""Dashboard server.  Run:  uvicorn web.app:app --reload  then open http://127.0.0.1:8000"""
from __future__ import annotations

import csv
import io
import os
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from finder import db as dbm
from finder.geo import KM_PER_MILE
from finder.run import ROOT, load_env

load_env()
DB_PATH = os.getenv("LEADS_DB", str(ROOT / "leads.db"))
STATIC = Path(__file__).parent / "static"

app = FastAPI(title="Holiday let leads")
app.mount("/static", StaticFiles(directory=STATIC), name="static")
conn = dbm.connect(DB_PATH)
_http = httpx.Client(timeout=20, follow_redirects=True)
_photo_cache: dict[str, tuple[bytes, str]] = {}  # in-memory only, per Google's terms


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/config")
def config():
    meta = dbm.get_meta(conn)
    centre = meta.get("centre") or [float(x) for x in os.getenv("CENTRE_LATLNG", "53.40,-0.77").split(",")]
    radius = float(meta.get("radius_miles") or os.getenv("RADIUS_MILES", 80))
    return {
        "postcode": meta.get("postcode") or os.getenv("CENTRE_POSTCODE", "DN21 2DT"),
        "centre": centre,
        "radius_miles": radius,
        "radius_m": radius * KM_PER_MILE * 1000,
        "statuses": dbm.STATUSES,
    }


@app.get("/api/leads")
def leads():
    return dbm.all_leads(conn)


class OutreachUpdate(BaseModel):
    status: str | None = None
    notes: str | None = None


@app.patch("/api/leads/{place_id}")
def update_lead(place_id: str, body: OutreachUpdate):
    if not conn.execute("SELECT 1 FROM leads WHERE place_id=?", (place_id,)).fetchone():
        raise HTTPException(404, "No lead with that ID")
    try:
        dbm.set_outreach(conn, place_id, body.status, body.notes)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.get("/api/photo")
def photo(name: str = Query(..., pattern=r"^places/[^/]+/photos/[^/]+$"), w: int = 800):
    """Fetch a current Google photo server-side so the API key never reaches the browser."""
    key = os.getenv("GOOGLE_MAPS_API_KEY")
    if not key:
        raise HTTPException(503, "GOOGLE_MAPS_API_KEY is not set")
    w = max(100, min(w, 1600))
    ck = f"{name}@{w}"
    if ck not in _photo_cache:
        r = _http.get(
            f"https://places.googleapis.com/v1/{name}/media",
            params={"maxWidthPx": w, "key": key},
        )
        if r.status_code != 200:
            raise HTTPException(502, "Google did not return this photo. It may have been replaced; refresh the leads.")
        if len(_photo_cache) > 500:
            _photo_cache.clear()
        _photo_cache[ck] = (r.content, r.headers.get("content-type", "image/jpeg"))
    data, ctype = _photo_cache[ck]
    return Response(data, media_type=ctype, headers={"Cache-Control": "private, max-age=3600"})


class ExportRequest(BaseModel):
    place_ids: list[str]
    include_sole_trader_emails: bool = False


EXPORT_COLS = [
    "name", "category", "address", "distance_mi", "phone", "website", "email",
    "airbnb_url", "booking_url", "facebook", "instagram", "rating", "review_count",
    "entity_type", "company_number", "status", "notes", "maps_url",
]


@app.post("/api/export.csv")
def export(req: ExportRequest):
    wanted = set(req.place_ids)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=EXPORT_COLS)
    w.writeheader()
    for l in dbm.all_leads(conn):
        if l["place_id"] not in wanted or l["status"] == "do not contact":
            continue
        email_ok = l["entity_type"] == "limited company" or req.include_sole_trader_emails
        w.writerow({
            **{k: l.get(k) for k in EXPORT_COLS if k in l},
            "email": ", ".join(l["emails"]) if email_ok else "",
            "airbnb_url": ", ".join(l["airbnb_urls"]),
            "booking_url": ", ".join(l["booking_urls"]),
            "facebook": l["socials"].get("facebook", ""),
            "instagram": l["socials"].get("instagram", ""),
        })
    return StreamingResponse(
        iter([buf.getvalue()]), media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="holiday-let-leads.csv"'},
    )
