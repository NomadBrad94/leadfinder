"""Fill demo.db with made-up sample leads so the dashboard can be tried without a Google key.

    python scripts/demo_data.py
    LEADS_DB=demo.db uvicorn web.app:app

Every name starts with "Sample" so it can't be mistaken for a real lead.
"""
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from finder import db as dbm  # noqa: E402
from finder.geo import KM_PER_MILE, haversine_km, miles  # noqa: E402

CENTRE = (53.40, -0.77)
TOWNS = ["Gainsborough", "Lincoln", "Market Rasen", "Retford", "Doncaster", "Louth", "Newark",
         "Scunthorpe", "Worksop", "Horncastle", "Selby", "Goole", "Brigg", "Southwell", "Bawtry"]
KINDS = [("holiday cottage", "cottage", "Cottage"), ("glamping", "lodging", "Shepherd's Hut"),
         ("self catering", "lodging", "Barn"), ("B&B", "bed_and_breakfast", "B&B"),
         ("lodge", "lodging", "Lodge"), ("serviced apartment", "lodging", "Apartment")]
WORDS = ["Willow", "Meadow", "Old Mill", "Orchard", "Wolds View", "Riverside", "Larkspur", "Holly",
         "Church Farm", "Ivy", "Hawthorn", "Stable", "Granary", "Moorland", "Beck Side"]


def main():
    path = Path(__file__).resolve().parent.parent / "demo.db"
    path.unlink(missing_ok=True)
    conn = dbm.connect(path)
    dbm.set_meta(conn, postcode="DN21 2DT", centre=list(CENTRE), radius_miles=80)
    rng = random.Random(7)
    for i in range(160):
        while True:
            lat = CENTRE[0] + rng.uniform(-1.15, 1.15)
            lng = CENTRE[1] + rng.uniform(-1.9, 1.9)
            dk = haversine_km(*CENTRE, lat, lng)
            if dk <= 80 * KM_PER_MILE and lng < 0.3:
                break
        cat, ptype, noun = rng.choice(KINDS)
        town = rng.choice(TOWNS)
        name = f"Sample {rng.choice(WORDS)} {noun}"
        slug = name.lower().replace(" ", "").replace("'", "")
        p = {
            "id": f"demo{i}", "displayName": {"text": name},
            "formattedAddress": f"{rng.randint(1, 60)} Example Lane, {town}, UK",
            "location": {"latitude": lat, "longitude": lng}, "primaryType": ptype, "types": [ptype],
            "nationalPhoneNumber": rng.random() < 0.8 and f"01632 {rng.randint(100000, 999999)}" or None,
            "websiteUri": rng.random() < 0.6 and f"https://{slug}.example" or None,
            "googleMapsUri": "https://maps.google.com/", "rating": round(rng.uniform(4.0, 5.0), 1),
            "userRatingCount": rng.randint(3, 240), "businessStatus": "OPERATIONAL", "photos": [],
        }
        dbm.upsert_place(conn, p, cat, miles(dk))
        if p["websiteUri"]:
            dbm.save_enrichment(conn, p["id"], {
                "emails": [f"stay@{slug}.example"] if rng.random() < 0.6 else [],
                "airbnb": [f"https://www.airbnb.co.uk/rooms/{rng.randint(10**7, 10**8)}"] if rng.random() < 0.4 else [],
                "booking": [], "vrbo": [],
                "socials": {"facebook": f"https://www.facebook.com/{slug}"} if rng.random() < 0.5 else {},
            })
        if rng.random() < 0.25:
            dbm.save_company(conn, p["id"], "limited company", name.upper() + " LTD", f"0{rng.randint(1000000, 9999999)}")
        if rng.random() < 0.2:
            dbm.set_outreach(conn, p["id"], rng.choice(dbm.STATUSES[1:]), "")
    conn.commit()
    print(f"Wrote 160 sample leads to {path}")


if __name__ == "__main__":
    main()
