"""Command line: find holiday-let leads, then enrich them.

    python -m finder.run --dry-run              # show grid + cost estimate, no API calls
    python -m finder.run --smoke                # one cell around the centre, 2 searches
    python -m finder.run --yes                  # full sweep + enrichment
    python -m finder.run --enrich-only          # re-read host websites only
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

from . import db as dbm
from .geo import KM_PER_MILE, Rect, build_grid, haversine_km, lookup_postcode, miles
from .places import DEFAULT_QUERIES, PlacesClient, estimate_requests

ROOT = Path(__file__).resolve().parent.parent
# Google's Text Search Enterprise SKU list price, USD per 1,000 requests (check current pricing).
USD_PER_1000 = 35.0


def load_env(path: Path = ROOT / ".env") -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def main(argv: list[str] | None = None) -> int:
    load_env()
    ap = argparse.ArgumentParser(description="Holiday-let lead finder")
    ap.add_argument("--postcode", default=os.getenv("CENTRE_POSTCODE", "DN21 2DT"))
    ap.add_argument("--centre", default=os.getenv("CENTRE_LATLNG"),
                    help="'lat,lng' to skip the postcode lookup")
    ap.add_argument("--miles", type=float, default=float(os.getenv("RADIUS_MILES", 80)))
    ap.add_argument("--cell-km", type=float, default=30.0, help="starting grid cell size")
    ap.add_argument("--db", default=os.getenv("LEADS_DB", str(ROOT / "leads.db")))
    ap.add_argument("--dry-run", action="store_true", help="show grid and cost; no Google calls")
    ap.add_argument("--smoke", action="store_true", help="tiny test around the centre")
    ap.add_argument("--yes", action="store_true", help="confirm a full sweep")
    ap.add_argument("--queries", help="comma list of query texts to run (default: all)")
    ap.add_argument("--skip-enrich", action="store_true")
    ap.add_argument("--enrich-only", action="store_true")
    ap.add_argument("--re-enrich", action="store_true", help="also re-read sites already done")
    ap.add_argument("--companies", action="store_true", help="match Companies House (needs key)")
    args = ap.parse_args(argv)

    key = os.getenv("GOOGLE_MAPS_API_KEY")
    conn = dbm.connect(args.db)

    if not args.enrich_only:
        if not args.dry_run and not key:
            print("Set GOOGLE_MAPS_API_KEY in .env first (see .env.example).")
            return 2
        if args.centre:
            lat, lng = (float(x) for x in args.centre.split(","))
        else:
            lat, lng = lookup_postcode(args.postcode, key)
        radius_km = args.miles * KM_PER_MILE
        if not args.dry_run:
            dbm.set_meta(conn, postcode=args.postcode, centre=[lat, lng], radius_miles=args.miles)
        queries = DEFAULT_QUERIES
        if args.queries:
            wanted = {q.strip().lower() for q in args.queries.split(",")}
            queries = [q for q in queries if q.text.lower() in wanted]
        if args.smoke:
            d = 3.0 / 111.32
            cells = [Rect(lat - d, lng - 2 * d, lat + d, lng + 2 * d)]
            queries = queries[:2]
        else:
            cells = build_grid(lat, lng, radius_km, args.cell_km)

        low, high = estimate_requests(len(cells), len(queries))
        print(f"Centre {args.postcode} = {lat:.4f}, {lng:.4f}; radius {args.miles:g} mi")
        print(f"{len(cells)} grid cells x {len(queries)} searches")
        print(f"Estimated {low:,}-{high:,} requests, about ${low*USD_PER_1000/1000:,.0f}-"
              f"${high*USD_PER_1000/1000:,.0f} at list price before Google's free monthly allowance")
        if args.dry_run:
            return 0
        if not args.smoke and not args.yes:
            print("Add --yes to run the full sweep.")
            return 1

        client = PlacesClient(key)
        counts = {"new": 0, "seen": 0, "outside": 0}

        def on_places(q, places):
            for p in places:
                loc = p.get("location") or {}
                if "latitude" not in loc:
                    continue
                dk = haversine_km(lat, lng, loc["latitude"], loc["longitude"])
                if dk > radius_km:
                    counts["outside"] += 1
                    continue
                if dbm.upsert_place(conn, p, q.category, miles(dk)):
                    counts["new"] += 1
                else:
                    counts["seen"] += 1
            conn.commit()

        stats = client.sweep(queries, cells, on_places)
        print(f"Sweep done: {stats.requests:,} requests, {stats.cells_split} cells split, "
              f"{counts['new']} new leads, {len(stats.errors)} errors")

    if not args.skip_enrich:
        where = "website IS NOT NULL" + ("" if args.re_enrich else " AND enriched_at IS NULL")
        todo = [(r["place_id"], r["website"]) for r in conn.execute(f"SELECT place_id, website FROM leads WHERE {where}")]
        print(f"Reading {len(todo)} host websites for emails and listing links...")

        def on_result(pid, data):
            dbm.save_enrichment(conn, pid, data)
            conn.commit()

        asyncio.run(enrich_many_wrapper(todo, on_result))

    if args.companies:
        ch_key = os.getenv("COMPANIES_HOUSE_KEY")
        if not ch_key:
            print("Set COMPANIES_HOUSE_KEY to use --companies.")
        else:
            from .companies import CompaniesHouse
            ch = CompaniesHouse(ch_key)
            rows = conn.execute("SELECT place_id, name, address FROM leads WHERE company_number IS NULL").fetchall()
            print(f"Checking {len(rows)} names against Companies House...")
            for r in rows:
                dbm.save_company(conn, r["place_id"], *ch.match(r["name"], r["address"]))
            conn.commit()

    summarise(conn)
    return 0


async def enrich_many_wrapper(todo, on_result):
    from .enrich import enrich_many
    await enrich_many(todo, on_result)


def summarise(conn) -> None:
    leads = dbm.all_leads(conn)
    n = len(leads) or 1
    def pct(f):
        return f"{100 * sum(1 for l in leads if f(l)) / n:.0f}%"
    print(f"\n{len(leads)} open leads in the database")
    print(f"  with phone:        {pct(lambda l: l['phone'])}")
    print(f"  with website:      {pct(lambda l: l['website'])}")
    print(f"  with email:        {pct(lambda l: l['emails'])}")
    print(f"  with Airbnb link:  {pct(lambda l: l['airbnb_urls'])}")
    print(f"  with photos:       {pct(lambda l: l['photos'])}")


if __name__ == "__main__":
    sys.exit(main())
