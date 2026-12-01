"use strict";

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

let CONFIG, LEADS = [], VIEW = [], selected = null;
let map, cluster, markers = new Map();

function town(address) {
  if (!address) return "";
  const parts = address.split(",").map((s) => s.trim());
  // "1 High St, Gainsborough DN21 2DT, UK" → "Gainsborough"
  const p = parts.length >= 2 ? parts[parts.length - 2] : parts[0];
  return p.replace(/\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b/, "").trim();
}

async function init() {
  CONFIG = await (await fetch("/api/config")).json();
  initMap();
  for (const s of CONFIG.statuses) $("#status").add(new Option(cap(s), s));
  try {
    LEADS = await (await fetch("/api/leads")).json();
  } catch (e) {
    LEADS = [];
  }
  const cats = [...new Set(LEADS.map((l) => l.category).filter(Boolean))].sort();
  for (const c of cats) $("#category").add(new Option(cap(c), c));
  $("#scope").textContent = `${LEADS.length.toLocaleString("en-GB")} places within ${CONFIG.radius_miles} miles of ${CONFIG.postcode}`;
  for (const id of ["q", "category", "status", "dist", "hasPhone", "hasEmail", "hasAirbnb", "hideBnb", "sort"]) {
    $("#" + id).addEventListener("input", render);
  }
  $("#export").addEventListener("click", exportCsv);
  render();
}

const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);

function initMap() {
  const [lat, lng] = CONFIG.centre;
  map = L.map("map", { zoomControl: true }).setView([lat, lng], 8);
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 18,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
  }).addTo(map);

  // Distance rings every 20 miles, like contour lines out from the centre.
  const step = 20;
  for (let mi = step; mi <= CONFIG.radius_miles; mi += step) {
    const outer = mi === CONFIG.radius_miles;
    L.circle([lat, lng], {
      radius: mi * 1609.344, color: "#A8642A", weight: outer ? 2 : 1.2,
      dashArray: outer ? null : "6 6", fill: false, interactive: false,
    }).addTo(map);
    const north = lat + (mi * 1.609344) / 111.32;
    L.tooltip({ permanent: true, direction: "right", className: "ring-label", offset: [4, 0] })
      .setLatLng([north, lng]).setContent(`${mi} mi`).addTo(map);
  }
  L.marker([lat, lng], {
    icon: L.divIcon({ className: "", html: '<div class="centre-pin"></div>', iconSize: [16, 16] }),
    title: CONFIG.postcode, keyboard: false,
  }).addTo(map);

  cluster = L.markerClusterGroup({
    showCoverageOnHover: false, maxClusterRadius: 45,
    iconCreateFunction: (c) => {
      const n = c.getChildCount(), size = n < 10 ? 30 : n < 100 ? 36 : 44;
      return L.divIcon({ className: "", html: `<div class="clu" style="width:${size}px;height:${size}px">${n}</div>`, iconSize: [size, size] });
    },
  });
  map.addLayer(cluster);
  const dLat = CONFIG.radius_m / 111320, dLng = dLat / Math.cos(lat * Math.PI / 180);
  map.fitBounds([[lat - dLat, lng - dLng], [lat + dLat, lng + dLng]], { padding: [10, 10] });
}

function filtered() {
  const q = $("#q").value.trim().toLowerCase();
  const cat = $("#category").value, st = $("#status").value, dist = +$("#dist").value;
  const out = LEADS.filter((l) =>
    (!q || l.name.toLowerCase().includes(q) || (l.address || "").toLowerCase().includes(q)) &&
    (!cat || l.category === cat) &&
    (!st || l.status === st) &&
    l.distance_mi <= dist &&
    (!$("#hasPhone").checked || l.phone) &&
    (!$("#hasEmail").checked || l.emails.length) &&
    (!$("#hasAirbnb").checked || l.airbnb_urls.length) &&
    (!$("#hideBnb").checked || (l.category !== "B&B" && l.primary_type !== "bed_and_breakfast"))
  );
  const sort = $("#sort").value;
  const by = {
    distance: (a, b) => a.distance_mi - b.distance_mi,
    reviews: (a, b) => (b.review_count || 0) - (a.review_count || 0),
    rating: (a, b) => (b.rating || 0) - (a.rating || 0) || (b.review_count || 0) - (a.review_count || 0),
    name: (a, b) => a.name.localeCompare(b.name),
  }[sort];
  return out.sort(by);
}

function render() {
  $("#distOut").textContent = $("#dist").value;
  VIEW = filtered();
  $("#count").textContent = `${VIEW.length.toLocaleString("en-GB")} ${VIEW.length === 1 ? "lead" : "leads"}`;
  renderList();
  renderMarkers();
}

function renderList() {
  const list = $("#list");
  if (!LEADS.length) {
    list.innerHTML = `<li class="empty"><strong>No leads yet</strong>Run <code>python -m finder.run --smoke</code> for a quick test, or <code>python -m finder.run --yes</code> for the full area, then reload this page.</li>`;
    return;
  }
  if (!VIEW.length) {
    list.innerHTML = `<li class="empty"><strong>No leads match these filters</strong>Widen the distance or untick a filter to see more.</li>`;
    return;
  }
  const rows = VIEW.slice(0, 400).map((l) => {
    const tags = [
      l.phone && `<span class="tag">Phone</span>`,
      l.emails.length && `<span class="tag">Email</span>`,
      l.airbnb_urls.length && `<span class="tag air">Airbnb</span>`,
      l.entity_type === "limited company" && `<span class="tag">Ltd</span>`,
    ].filter(Boolean).join("");
    return `<li><button type="button" data-id="${esc(l.place_id)}" ${selected === l.place_id ? 'aria-current="true"' : ""}>
      <span class="dot" data-s="${esc(l.status)}" title="${esc(cap(l.status))}"></span>
      <span class="lname">${esc(l.name)}</span>
      <span class="ldist">${l.distance_mi} mi</span>
      <span class="lmeta">${esc(cap(l.category || ""))}${town(l.address) ? ", " + esc(town(l.address)) : ""}</span>
      <span class="tags">${tags}</span>
    </button></li>`;
  });
  if (VIEW.length > 400) rows.push(`<li class="empty">Showing the first 400. Narrow the filters to see the rest.</li>`);
  list.innerHTML = rows.join("");
  list.querySelectorAll("button[data-id]").forEach((b) => b.addEventListener("click", () => open(b.dataset.id, true)));
}

function pinIcon(l) {
  return L.divIcon({ className: "", html: `<div class="pin${selected === l.place_id ? " sel" : ""}" data-s="${esc(l.status)}"></div>`, iconSize: [14, 14] });
}

function renderMarkers() {
  cluster.clearLayers();
  markers.clear();
  const ms = VIEW.filter((l) => l.lat != null).map((l) => {
    const m = L.marker([l.lat, l.lng], { icon: pinIcon(l), title: l.name });
    m.on("click", () => open(l.place_id, false));
    markers.set(l.place_id, m);
    return m;
  });
  cluster.addLayers(ms);
}

function open(id, fly) {
  const l = LEADS.find((x) => x.place_id === id);
  if (!l) return;
  selected = id;
  let photoIdx = 0;
  const d = $("#detail");
  const emailsOk = l.entity_type === "limited company";
  const link = (href, text) => `<a href="${esc(href)}" target="_blank" rel="noopener">${esc(text)}</a>`;
  const row = (k, v) => `<div><dt>${k}</dt><dd>${v || '<span class="none">Not found</span>'}</dd></div>`;
  const short = (u) => u.replace(/^https?:\/\/(www\.)?/, "").replace(/\/$/, "");

  d.innerHTML = `
    <div class="dhead"><button class="back" type="button">Back to list</button></div>
    <div class="gallery" id="gal"></div>
    <div class="credit" id="credit"></div>
    <div class="dbody">
      <div>
        <h2>${esc(l.name)}</h2>
        <div class="sub">${esc(cap(l.category || ""))}, ${l.distance_mi} miles away${l.rating ? `, rated ${l.rating} from ${l.review_count} reviews` : ""}</div>
        <div class="sub">${esc(l.address || "")}</div>
      </div>
      <dl class="contacts">
        ${row("Phone", l.phone && `<a href="tel:${esc(l.phone_intl || l.phone)}">${esc(l.phone)}</a>`)}
        ${row("Email", l.emails.map((e) => `<a href="mailto:${esc(e)}">${esc(e)}</a>`).join("<br>"))}
        ${row("Website", l.website && link(l.website, short(l.website)))}
        ${row("Airbnb", l.airbnb_urls.map((u) => link(u, short(u))).join("<br>"))}
        ${l.booking_urls.length ? row("Booking.com", l.booking_urls.map((u) => link(u, short(u))).join("<br>")) : ""}
        ${l.vrbo_urls.length ? row("Vrbo", l.vrbo_urls.map((u) => link(u, short(u))).join("<br>")) : ""}
        ${row("Social", [l.socials.facebook && link(l.socials.facebook, "Facebook"), l.socials.instagram && link(l.socials.instagram, "Instagram")].filter(Boolean).join(", "))}
        ${row("Google", l.maps_url && link(l.maps_url, "Open in Google Maps"))}
      </dl>
      ${l.emails.length ? (emailsOk
        ? `<div class="flag ok">${esc(l.company_name || "Limited company")} (${esc(l.company_number || "")}). You can email them as long as you include an opt-out.</div>`
        : `<div class="flag">Not confirmed as a limited company. If they're a sole trader, UK rules need their consent before you send marketing emails. Calling or a contact form is safer.</div>`) : ""}
      <div class="status">
        <label>Status
          <select id="dStatus">${CONFIG.statuses.map((s) => `<option value="${s}" ${s === l.status ? "selected" : ""}>${cap(s)}</option>`).join("")}</select>
        </label>
        <label style="margin-top:10px">Notes
          <textarea id="dNotes" placeholder="Who you spoke to, what they said, when to follow up">${esc(l.notes)}</textarea>
        </label>
        <div class="saved" id="saved" role="status"></div>
      </div>
    </div>`;
  d.hidden = false;
  d.scrollTop = 0;

  const gal = $("#gal"), credit = $("#credit");
  function showPhoto() {
    if (!l.photos.length) {
      gal.innerHTML = `<div class="noimg">No photos on Google for this place</div>`;
      credit.innerHTML = "";
      return;
    }
    const p = l.photos[photoIdx];
    const by = (p.attribution || []).map((a) => a.uri ? `<a href="${esc(a.uri)}" target="_blank" rel="noopener">${esc(a.displayName)}</a>` : esc(a.displayName)).join(", ");
    gal.innerHTML = `<img src="/api/photo?name=${encodeURIComponent(p.name)}&w=900" alt="Photo of ${esc(l.name)}">` +
      (l.photos.length > 1 ? `<button class="nav prev" type="button" aria-label="Previous photo">‹</button><button class="nav next" type="button" aria-label="Next photo">›</button>` : "");
    credit.innerHTML = `<span>${by ? "Photo by " + by + " on Google" : "Photo from Google"}</span><span>${photoIdx + 1} of ${l.photos.length}</span>`;
    gal.querySelector("img").addEventListener("error", () => {
      gal.querySelector("img").replaceWith(Object.assign(document.createElement("div"), {
        className: "noimg", textContent: "This photo couldn't be loaded. Check GOOGLE_MAPS_API_KEY is set on the server.",
      }));
    });
    gal.querySelector(".prev")?.addEventListener("click", () => { photoIdx = (photoIdx - 1 + l.photos.length) % l.photos.length; showPhoto(); });
    gal.querySelector(".next")?.addEventListener("click", () => { photoIdx = (photoIdx + 1) % l.photos.length; showPhoto(); });
  }
  showPhoto();

  d.querySelector(".back").addEventListener("click", close);
  d.querySelector(".back").focus();
  $("#dStatus").addEventListener("change", (e) => save(l, { status: e.target.value }));
  $("#dNotes").addEventListener("blur", (e) => { if (e.target.value !== l.notes) save(l, { notes: e.target.value }); });

  if (fly && l.lat != null) cluster.zoomToShowLayer(markers.get(id), () => map.panTo([l.lat, l.lng]));
  refreshPin(l);
}

function close() {
  const prev = selected;
  selected = null;
  $("#detail").hidden = true;
  const l = LEADS.find((x) => x.place_id === prev);
  if (l) refreshPin(l);
  renderList();
  $(`#list button[data-id="${CSS.escape(prev || "")}"]`)?.focus();
}

function refreshPin(l) {
  markers.forEach((m, id) => m.setIcon(pinIcon(LEADS.find((x) => x.place_id === id))));
}

async function save(l, patch) {
  const msg = $("#saved");
  msg.textContent = "Saving…";
  const r = await fetch(`/api/leads/${encodeURIComponent(l.place_id)}`, {
    method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(patch),
  });
  if (!r.ok) { msg.textContent = "Not saved. Check the server is still running, then try again."; return; }
  Object.assign(l, patch);
  msg.textContent = patch.status ? `Marked as ${patch.status}` : "Notes saved";
  refreshPin(l);
}

async function exportCsv() {
  const rows = VIEW.filter((l) => l.status !== "do not contact");
  if (!rows.length) { alert("No leads to export. Change the filters and try again."); return; }
  const risky = rows.filter((l) => l.emails.length && l.entity_type !== "limited company").length;
  let includeAll = false;
  if (risky) {
    $("#pecrText").textContent = `${risky} of the ${rows.length} leads you're exporting have an email address but aren't confirmed as limited companies.`;
    const dlg = $("#pecr");
    dlg.showModal();
    const choice = await new Promise((res) => dlg.addEventListener("close", () => res(dlg.returnValue), { once: true }));
    if (choice === "cancel" || !choice) return;
    includeAll = choice === "with";
  }
  const r = await fetch("/api/export.csv", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ place_ids: rows.map((l) => l.place_id), include_sole_trader_emails: includeAll }),
  });
  const blob = await r.blob();
  const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: "holiday-let-leads.csv" });
  a.click();
  URL.revokeObjectURL(a.href);
}

document.addEventListener("keydown", (e) => { if (e.key === "Escape" && selected && !$("#pecr").open) close(); });
init();
