# Lead finder: holiday lets

Finds holiday cottages, lodges, glamping, serviced apartments and other short-term lets within 80 miles of DN21 2DT. For each place it collects:

- phone number, website, Google rating and current Google photos
- business email addresses, plus any Airbnb, Booking.com and Vrbo listings, found on the host's own website
- whether the host is a registered limited company (optional, via Companies House)

You browse and work the leads in a dashboard with a map, filters, a photo viewer, status tracking, notes and CSV export.

## How it finds places

Places are found with the **Google Places API**, not by scraping Airbnb: Airbnb's terms forbid scraping, and it hides host contact details anyway. The trade-off is that hosts who are only on Airbnb, with no Google listing, won't appear. Airbnb links come from hosts who link to their own listing on their website.

Google caps each search at 60 results, so the area is divided into a grid, and any square that hits the cap is split into four and searched again.

## Setup (one time)

You need Python 3.11 or newer.

```bash
git clone https://github.com/NomadBrad94/leadfinder
```

```bash
cd leadfinder
```

```bash
python3 -m venv .venv
```

```bash
source .venv/bin/activate
```

```bash
pip install -r requirements.txt
```

```bash
cp .env.example .env
```

Then open `.env` and paste your Google key after `GOOGLE_MAPS_API_KEY=`.

### Getting a Google Maps API key
1. Go to https://console.cloud.google.com and create a project.
2. Turn on billing. Google asks for a card, and there's a monthly free allowance.
3. Under **APIs & Services → Library**, enable **Places API (New)**.
4. Under **APIs & Services → Credentials**, click **Create credentials → API key**. Restrict it to Places API (New).
5. Optional but recommended: under **Billing → Budgets & alerts**, set a budget of about £150 so you get an email before anything unexpected.

## Finding leads

See the area and estimated cost without spending anything:

```bash
python -m finder.run --dry-run
```

Do a small test around Gainsborough (a handful of requests, pennies):

```bash
python -m finder.run --smoke
```

Run the full 80-mile sweep, then read host websites. Expect roughly $40–$65 of Google usage before the free allowance:

```bash
python -m finder.run --yes
```

Also check names against Companies House (needs `COMPANIES_HOUSE_KEY` in `.env`):

```bash
python -m finder.run --enrich-only --companies
```

Running `--yes` again later refreshes existing places and adds new ones. Your statuses and notes are kept.

## Using the dashboard

```bash
uvicorn web.app:app
```

Then open http://127.0.0.1:8000.

- Click a lead in the list or on the map to see its photos, contact details and links.
- Set its status: new, contacted, interested, not interested, or do not contact. Notes save when you click away.
- **Export CSV** exports whatever the filters currently show. Leads marked *do not contact* are never exported.

To try the dashboard with made-up data first:

```bash
python scripts/demo_data.py
```

```bash
LEADS_DB=demo.db uvicorn web.app:app
```

## Contacting hosts: UK rules

- **Email:** under PECR you may send marketing emails to **limited companies** as long as every email has an opt-out. **Sole traders and partnerships** count as individuals and must have agreed first. The dashboard marks confirmed limited companies and warns before exporting other emails.
- **Phone:** check numbers against the Telephone Preference Service (TPS) before cold calling.
- **Storing contacts:** you're relying on *legitimate interests* under UK GDPR. Keep only business contact details, honour opt-outs straight away (mark them *do not contact*), and delete leads you no longer need.
- **Google data:** Google's terms let you keep place IDs indefinitely, but other details should be refreshed at least every 30 days. Photos are loaded live and not saved. Keep the photo credits that the dashboard shows.

## Project layout

```
finder/geo.py        postcode lookup, distances, search grid
finder/places.py     Google Places searches and the search list
finder/enrich.py     reads host websites for emails and listing links
finder/companies.py  Companies House matching
finder/db.py         SQLite storage (leads.db)
finder/run.py        command line
web/app.py           dashboard server
web/static/          dashboard page (Leaflet map bundled in vendor/)
tests/               run with: python -m pytest
```

To change the search terms, edit `DEFAULT_QUERIES` in `finder/places.py`. To change the area, edit `CENTRE_POSTCODE` and `RADIUS_MILES` in `.env`.
