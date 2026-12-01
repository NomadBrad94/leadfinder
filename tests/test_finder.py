import math
import random

from finder import db as dbm
from finder.enrich import clean_email, extract, merge
from finder.geo import KM_PER_MILE, Rect, build_grid, haversine_km
from finder.places import PlacesClient, Query

CENTRE = (53.40, -0.77)
RADIUS_KM = 80 * KM_PER_MILE


def test_haversine_known_distance():
    # Lincoln Cathedral to York Minster is about 92 km as the crow flies.
    d = haversine_km(53.2343, -0.5361, 53.9621, -1.0819)
    assert 85 < d < 95


def test_grid_covers_every_point_in_radius():
    cells = build_grid(*CENTRE, RADIUS_KM, 30)
    rng = random.Random(1)
    for _ in range(3000):
        r = RADIUS_KM * math.sqrt(rng.random())
        t = rng.random() * 2 * math.pi
        lat = CENTRE[0] + (r * math.cos(t)) / 111.32
        lng = CENTRE[1] + (r * math.sin(t)) / (111.32 * math.cos(math.radians(CENTRE[0])))
        if haversine_km(*CENTRE, lat, lng) > RADIUS_KM:
            continue
        assert any(c.contains(lat, lng) for c in cells), (lat, lng)


def test_grid_drops_cells_outside_circle():
    cells = build_grid(*CENTRE, RADIUS_KM, 30)
    assert all(c.intersects_circle(*CENTRE, RADIUS_KM) for c in cells)
    full_square = math.ceil(2 * RADIUS_KM / 30) ** 2
    assert len(cells) < full_square


def test_split_makes_four_quarters():
    r = Rect(53.0, -1.0, 54.0, 0.0)
    parts = r.split()
    assert len(parts) == 4
    assert {(p.south, p.west) for p in parts} == {(53.0, -1.0), (53.0, -0.5), (53.5, -1.0), (53.5, -0.5)}


HTML = """
<a href="mailto:stay@lakesidecottage.co.uk?subject=Booking">Email us</a>
<p>Or write to Info@LakesideCottage.co.uk.</p>
<img src="logo@2x.png"> <script>var s="abc123@sentry.wixpress.com"</script>
<a href="https://www.airbnb.co.uk/rooms/12345678?adults=2">Book on Airbnb</a>
<a href="https://airbnb.com/h/lakeside-hut">Our hut</a>
<a href="https://www.booking.com/hotel/gb/lakeside-cottage.en-gb.html">Booking.com</a>
<a href="https://www.facebook.com/LakesideCottageLincs">Facebook</a>
<a href="https://www.facebook.com/sharer/sharer.php?u=x">Share</a>
<a href="https://instagram.com/lakeside_cottage">Insta</a>
"""


def test_extract_finds_contacts_and_listings():
    got = merge([extract(HTML)])
    assert got["emails"] == ["stay@lakesidecottage.co.uk", "info@lakesidecottage.co.uk"]
    assert got["airbnb"] == ["https://www.airbnb.co.uk/rooms/12345678", "https://airbnb.com/h/lakeside-hut"]
    assert got["booking"] == ["https://www.booking.com/hotel/gb/lakeside-cottage.en-gb.html"]
    assert got["socials"]["facebook"] == "https://www.facebook.com/LakesideCottageLincs"
    assert got["socials"]["instagram"] == "https://instagram.com/lakeside_cottage"


def test_clean_email_rejects_junk():
    assert clean_email("logo@2x.png") is None
    assert clean_email("x@sentry.wixpress.com") is None
    assert clean_email("you@example.com") is None
    assert clean_email("Hello@Farm.co.uk.") == "hello@farm.co.uk"


def place(pid, name="Lakeside Cottage", lat=53.41, lng=-0.75, phone="01427 000000"):
    return {
        "id": pid, "displayName": {"text": name}, "formattedAddress": "Lea, Gainsborough DN21 5AA, UK",
        "location": {"latitude": lat, "longitude": lng}, "types": ["cottage", "lodging"],
        "primaryType": "cottage", "nationalPhoneNumber": phone, "websiteUri": "https://lakeside.example",
        "googleMapsUri": "https://maps.google.com/?cid=1", "rating": 4.8, "userRatingCount": 31,
        "businessStatus": "OPERATIONAL",
        "photos": [{"name": f"places/{pid}/photos/a", "widthPx": 800, "heightPx": 600,
                    "authorAttributions": [{"displayName": "Jo"}]}],
    }


def test_upsert_dedupes_and_keeps_outreach(tmp_path):
    conn = dbm.connect(tmp_path / "t.db")
    assert dbm.upsert_place(conn, place("p1"), "holiday cottage", 1.2) is True
    dbm.set_outreach(conn, "p1", "contacted", "Spoke to Sam")
    assert dbm.upsert_place(conn, place("p1", phone="01427 111111"), "B&B", 1.2) is False
    leads = dbm.all_leads(conn)
    assert len(leads) == 1
    l = leads[0]
    assert l["phone"] == "01427 111111"          # refreshed
    assert l["category"] == "holiday cottage"    # first category kept
    assert l["status"] == "contacted" and l["notes"] == "Spoke to Sam"
    assert l["photos"][0]["name"] == "places/p1/photos/a"


class FakeClient(PlacesClient):
    """Pretends one dense area has 100 places; everything else has 3."""

    def __init__(self):
        super().__init__("test-key")
        self.dense = (53.40, -0.77)

    def search_cell(self, q, cell):
        self.stats.requests += 1
        n = 100 if cell.contains(*self.dense) and cell.size_km() > 5 else 3
        return [place(f"{cell}-{i}") for i in range(min(n, 60))], n >= 60


def test_sweep_splits_saturated_cells():
    c = FakeClient()
    cells = build_grid(*CENTRE, 50, 30)
    seen = []
    stats = c.sweep([Query("holiday cottage")], cells, lambda q, ps: seen.extend(ps), log=lambda *_: None)
    assert stats.cells_split >= 2
    assert stats.cells_searched > len(cells)
