"use strict";

const $ = (id) => document.getElementById(id);
const CROP = { alfalfa: "Жоңышқа", cotton: "Мақта", wheat: "Жаздық бидай", maize: "Жүгері" };
const num = (v) => Number(v).toLocaleString("ru-RU");
const shortDate = (iso) => `${iso.slice(8, 10)}.${iso.slice(5, 7)}`;
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

let polygon = null;
let current = null;
let method = "ndvi";
let pollTimer = null;
let authMode = "login";
const charts = {};

async function api(url, options) {
  const res = await fetch(url, { credentials: "same-origin", ...options });
  if (res.status === 401) {
    showAuth("Сессия аяқталды. Қайта кіріңіз.");
    const error = new Error("Жүйеге кіріңіз.");
    error.unauthorized = true;
    throw error;
  }
  return res;
}

const map = L.map("map").setView([43.5, 69.5], 6);
const ESRI = "https://server.arcgisonline.com/ArcGIS/rest/services";
// Esri imagery is missing above zoom 17 in much of rural Kazakhstan; enlarge level 17 instead.
const esri = (service, extra = {}) => L.tileLayer(`${ESRI}/${service}/MapServer/tile/{z}/{y}/{x}`, { maxZoom: 18, maxNativeZoom: 17, ...extra });
const OSM_CREDIT = "© <a href=\"https://www.openstreetmap.org/copyright\">OpenStreetMap</a> қатысушылары";
const baseLayers = {
  "Спутник": esri("World_Imagery", { attribution: "Tiles © Esri" }),
  "Карта (OSM)": L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 18, attribution: OSM_CREDIT }),
};

// Names of regions, districts, cities and villages, and region/district borders, drawn over the
// satellite image. The data is built from OpenStreetMap by tools/build_places.py.
map.createPane("borders").style.zIndex = 350;
map.createPane("names").style.zIndex = 450;
for (const pane of ["borders", "names"]) map.getPane(pane).style.pointerEvents = "none";
const bordersLayer = L.layerGroup([], { attribution: OSM_CREDIT });
const namesLayer = L.layerGroup([], { attribution: OSM_CREDIT });
let places = null;

// Smallest zoom at which each kind of name appears: regions, districts, city, town, village, hamlet.
const MIN_ZOOM = { region: 5, district: 8, 0: 5, 1: 8, 2: 10, 3: 12 };
const MAX_REGION_ZOOM = 9;

function placeLabels() {
  namesLayer.clearLayers();
  if (!places || !map.hasLayer(namesLayer)) return;
  const zoom = map.getZoom();
  const view = map.getBounds().pad(0.1);
  const candidates = [];
  if (zoom >= MIN_ZOOM.region && zoom <= MAX_REGION_ZOOM) {
    places.admin.filter((a) => a.l === 4).forEach((a) => candidates.push({ lat: a.lat, lon: a.lon, name: a.n, cls: "region" }));
  }
  if (zoom >= MIN_ZOOM.district) {
    places.admin.filter((a) => a.l === 6).forEach((a) => candidates.push({ lat: a.lat, lon: a.lon, name: a.n, cls: "district" }));
  }
  // places are sorted largest first, so cities win over villages when labels collide.
  for (const [lat, lon, type, name] of places.places) {
    if (zoom >= MIN_ZOOM[type]) candidates.push({ lat, lon, name, cls: `place p${type}` });
  }
  const taken = [];
  const size = map.getSize();
  for (const c of candidates) {
    if (!view.contains([c.lat, c.lon])) continue;
    const p = map.latLngToContainerPoint([c.lat, c.lon]);
    const big = c.cls === "region" || c.cls.endsWith("p0");
    const w = c.name.length * (big ? 8 : 6.5) + 10;
    const h = big ? 18 : 15;
    const box = [p.x - w / 2, p.y - h, p.x + w / 2, p.y + 4];
    if (box[2] < -50 || box[0] > size.x + 50 || box[3] < -50 || box[1] > size.y + 50) continue;
    if (taken.some((t) => box[0] < t[2] && box[2] > t[0] && box[1] < t[3] && box[3] > t[1])) continue;
    taken.push(box);
    if (taken.length > 400) break;
    L.marker([c.lat, c.lon], {
      pane: "names",
      interactive: false,
      keyboard: false,
      icon: L.divIcon({ className: "map-name-anchor", html: `<span class="map-name ${c.cls}"></span>`, iconSize: null }),
    }).addTo(namesLayer).getElement().firstChild.textContent = c.name;
  }
}

async function loadPlaces() {
  try {
    const [names, borders] = await Promise.all([
      fetch("/data/places-kz.json").then((r) => (r.ok ? r.json() : Promise.reject(r.status))),
      fetch("/data/boundaries-kz.json").then((r) => (r.ok ? r.json() : Promise.reject(r.status))),
    ]);
    places = names;
    L.geoJSON(borders, {
      pane: "borders",
      interactive: false,
      style: (f) => (f.properties.l === 4
        ? { color: "#ffffff", weight: 2, opacity: 0.85, fill: false }
        : { color: "#ffe28a", weight: 1, opacity: 0.7, dashArray: "4 4", fill: false }),
    }).addTo(bordersLayer);
    placeLabels();
  } catch {
    // Without the name files the map still works; only the labels are missing.
  }
}
map.on("moveend zoomend overlayadd", placeLabels);

const overlays = {
  "Атаулар": namesLayer,
  "Облыс және аудан шекаралары": bordersLayer,
  "Жолдар": esri("Reference/World_Transportation", { attribution: "Жолдар © Esri" }),
};
namesLayer.addTo(map);
bordersLayer.addTo(map);
loadPlaces();
let baseName = "Спутник";
try {
  const saved = localStorage.getItem("mapBase");
  if (saved && baseLayers[saved]) baseName = saved;
} catch { /* storage may be blocked; use the default */ }
baseLayers[baseName].addTo(map);
L.control.layers(baseLayers, overlays, { position: "bottomleft" }).addTo(map);
map.on("baselayerchange", (e) => {
  try { localStorage.setItem("mapBase", e.name); } catch { /* not essential */ }
});
const drawn = L.featureGroup().addTo(map);
const shape = { color: "#35e0ff", weight: 2, fillOpacity: 0.12 };
let draft = null;

// Place search (OpenStreetMap Nominatim, Kazakhstan only). Runs on submit, not per keystroke,
// to respect Nominatim's 1 request/second usage policy.
function showPlaceResults(items) {
  const list = $("place-results");
  list.replaceChildren();
  if (!items.length) {
    const li = document.createElement("li");
    li.className = "empty";
    li.textContent = "Ештеңе табылмады.";
    list.append(li);
  }
  items.forEach((item) => {
    const li = document.createElement("li");
    const btn = document.createElement("button");
    btn.type = "button";
    const [head, ...rest] = item.display_name.split(", ");
    btn.textContent = head;
    const small = document.createElement("small");
    small.textContent = rest.join(", ");
    btn.append(small);
    btn.addEventListener("click", () => goToPlace(item));
    li.append(btn);
    list.append(li);
  });
  list.hidden = false;
}

function goToPlace(item) {
  const [s, n, w, e] = item.boundingbox.map(Number);
  map.fitBounds([[s, w], [n, e]], { maxZoom: 14 });
  $("place").value = item.display_name.split(", ")[0];
  $("place-results").hidden = true;
}

$("place-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = $("place").value.trim();
  if (!q) return;
  $("place-go").disabled = true;
  try {
    const url = "https://nominatim.openstreetmap.org/search?" + new URLSearchParams({
      q, format: "jsonv2", countrycodes: "kz", limit: "6", "accept-language": "kk,ru",
    });
    const res = await fetch(url);
    if (!res.ok) throw new Error(res.status);
    const items = await res.json();
    if (items.length === 1) goToPlace(items[0]);
    else showPlaceResults(items);
  } catch {
    showPlaceResults([]);
    $("place-results").firstChild.textContent = "Іздеу қызметіне қосылу мүмкін болмады.";
  } finally {
    $("place-go").disabled = false;
  }
});

$("place").addEventListener("keydown", (e) => {
  if (e.key === "Escape") $("place-results").hidden = true;
});
document.addEventListener("click", (e) => {
  if (!$("place-form").contains(e.target)) $("place-results").hidden = true;
});

function areaHa(points) {
  const R = 6378137;
  const rad = Math.PI / 180;
  let sum = 0;
  points.forEach((a, i) => {
    const b = points[(i + 1) % points.length];
    sum += (b.lng - a.lng) * rad * (2 + Math.sin(a.lat * rad) + Math.sin(b.lat * rad));
  });
  return Math.abs(sum * R * R / 2) / 10000;
}

function selfIntersects(points) {
  const side = (a, b, c) => Math.sign((b.lng - a.lng) * (c.lat - a.lat) - (b.lat - a.lat) * (c.lng - a.lng));
  const n = points.length;
  for (let i = 0; i < n; i++) {
    for (let j = i + 2; j < n; j++) {
      if (i === 0 && j === n - 1) continue;
      const [a, b, c, d] = [points[i], points[(i + 1) % n], points[j], points[(j + 1) % n]];
      if (side(a, b, c) !== side(a, b, d) && side(c, d, a) !== side(c, d, b)) return true;
    }
  }
  return false;
}

function setPolygon(layer, fit = true) {
  stopDrawing();
  drawn.clearLayers();
  polygon = layer;
  drawn.addLayer(layer);
  if (fit) map.fitBounds(layer.getBounds(), { padding: [40, 40], maxZoom: 16 });
  updateFieldHint();
}

function updateFieldHint() {
  $("clear").disabled = !polygon;
  if (draft) {
    $("field-hint").textContent = `Егістік шетін бойлай картаны басыңыз. Нүкте: ${draft.points.length}`;
  } else if (polygon) {
    $("field-hint").textContent = `Егістік белгіленді: ${areaHa(polygon.getLatLngs()[0]).toFixed(2)} га`;
  } else {
    $("field-hint").textContent = "Картадағы «Егістікті сызу» батырмасын басыңыз.";
  }
}

function showGeometry(geometry) {
  const layer = L.geoJSON(geometry, { style: shape }).getLayers()[0];
  setPolygon(new L.Polygon(layer.getLatLngs(), shape));
}

function syncDrawTools() {
  const active = Boolean(draft);
  $("draw").hidden = active;
  ["undo", "finish", "cancel"].forEach((id) => { $(id).hidden = !active; });
  $("undo").disabled = !active || !draft.points.length;
  $("finish").disabled = !active || draft.points.length < 3;
  $("map").classList.toggle("drawing", active);
  updateFieldHint();
}

function renderDraft() {
  draft.layer.clearLayers();
  const pts = draft.points;
  if (pts.length > 1) L.polyline(pts, { ...shape, dashArray: "6 5", interactive: false }).addTo(draft.layer);
  pts.forEach((p) => L.circleMarker(p, { radius: 5, color: "#fff", weight: 2, fillColor: shape.color, fillOpacity: 1, interactive: false }).addTo(draft.layer));
  syncDrawTools();
}

function stopDrawing() {
  if (!draft) return;
  map.removeLayer(draft.layer);
  draft = null;
  map.doubleClickZoom.enable();
  syncDrawTools();
}

$("draw").addEventListener("click", () => {
  drawn.clearLayers();
  polygon = null;
  draft = { points: [], layer: L.layerGroup().addTo(map) };
  map.doubleClickZoom.disable();
  if (map.getZoom() < 13) setStatus("Егістікті дәл сызу үшін картаны жақындатыңыз.");
  renderDraft();
});

map.on("click", (e) => {
  if (!draft) return;
  draft.points.push(e.latlng);
  renderDraft();
});

$("undo").addEventListener("click", () => {
  draft.points.pop();
  renderDraft();
});

$("cancel").addEventListener("click", stopDrawing);

$("finish").addEventListener("click", () => {
  if (selfIntersects(draft.points)) return setStatus("Полигон сызықтары қиылыспауы керек. Соңғы нүктені алып, қайта қойыңыз.", true);
  setStatus("");
  setPolygon(L.polygon(draft.points, shape), false);
});

["draw", "undo", "finish", "cancel"].forEach((id) => L.DomEvent.disableClickPropagation($(id)));

$("clear").addEventListener("click", () => {
  stopDrawing();
  drawn.clearLayers();
  polygon = null;
  updateFieldHint();
});

$("sample").addEventListener("click", async () => {
  try {
    const res = await api("/api/sample-field");
    if (!res.ok) throw new Error();
    showGeometry(await res.json());
    $("name").value = "Үлгі: мақта егістігі";
    $("crop").value = "cotton";
    $("sowing").value = "2026-04-15";
    $("soil").value = "silt_loam";
    $("method").value = "furrow";
    $("cuts").value = "";
    $("asof").value = "2026-07-15";
    $("log").value = "";
    syncCrop();
  } catch {
    setStatus("Үлгі егістікті ашу мүмкін болмады.", true);
  }
});

function syncCrop() {
  $("cuts-wrap").hidden = $("crop").value !== "alfalfa";
}
$("crop").addEventListener("change", () => {
  if ($("crop").value !== "alfalfa") $("cuts").value = "";
  syncCrop();
});

function setStatus(text, isError = false) {
  $("status").textContent = text;
  $("status").classList.toggle("error", isError);
}

function setBusy(busy) {
  $("run").disabled = busy;
  $("run").textContent = busy ? "Есептелуде..." : "Есептеу";
}

function parseCuts() {
  if ($("crop").value !== "alfalfa") return [];
  const parts = $("cuts").value.split(/[,;\s]+/).filter(Boolean);
  if (parts.some((p) => !/^\d{4}-\d{2}-\d{2}$/.test(p))) throw new Error("Ору күнін ЖЖЖЖ-АА-КК пішімінде жазыңыз.");
  return parts;
}

function parseLog() {
  return $("log").value.split(/[,;\s]+/).filter(Boolean).map((part) => {
    const match = part.match(/^(\d{4}-\d{2}-\d{2})(?::(\d+(?:\.\d+)?))?$/);
    if (!match) throw new Error("Нақты суаруды ЖЖЖЖ-АА-КК немесе ЖЖЖЖ-АА-КК:м³/га пішімінде жазыңыз.");
    return { date: match[1], gross_m3_ha: match[2] ? Number(match[2]) : null };
  });
}

function localToday() {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
}

$("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!polygon) return setStatus("Алдымен картада егістікті сызыңыз.", true);
  let cuts;
  let irrigationLog;
  try {
    cuts = parseCuts();
    irrigationLog = parseLog();
  } catch (err) {
    return setStatus(err.message, true);
  }
  if (!$("sowing").value) return setStatus("Егу күнін енгізіңіз.", true);

  setBusy(true);
  setStatus("Спутниктік суреттер мен ауа райы жүктелуде. Алғашқы есеп бірнеше минутқа созылуы мүмкін.");
  try {
    const res = await api("/api/analyses", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: $("name").value.trim() || "Егістік",
        geometry: polygon.toGeoJSON().geometry,
        crop: $("crop").value,
        sowing: $("sowing").value,
        soil: $("soil").value,
        method: $("method").value,
        cuts,
        as_of: $("asof").value || null,
        irrigation_log: irrigationLog,
      }),
    });
    const body = await res.json();
    if (!res.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Енгізілген деректерді тексеріңіз.");
    loadSaved();
    poll(body.id);
  } catch (err) {
    setBusy(false);
    setStatus(err.message || "Серверге қосылу мүмкін болмады.", true);
  }
});

function poll(id) {
  clearTimeout(pollTimer);
  pollTimer = setTimeout(async () => {
    try {
      const res = await api(`/api/analyses/${id}`);
      if (!res.ok) throw new Error();
      const job = await res.json();
      if (job.status === "running") return poll(id);
      setBusy(false);
      loadSaved();
      if (job.status === "failed") return setStatus(job.error, true);
      setStatus("Дайын.");
      render(job);
    } catch (err) {
      if (!err.unauthorized) poll(id);
    }
  }, 2500);
}

async function loadSaved() {
  try {
    const items = await (await api("/api/analyses")).json();
    $("saved-block").hidden = !items.length;
    $("saved").replaceChildren(...items.map((item) => {
      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.append(item.name);
      const small = document.createElement("small");
      const state = item.status === "running" ? " · есептелуде" : item.status === "failed" ? " · қате" : "";
      small.textContent = `${CROP[item.crop]} · ${item.area_ha} га · ${item.sowing.slice(0, 4)}${state}`;
      btn.append(small);
      btn.addEventListener("click", () => openSaved(item.id));
      li.append(btn);
      return li;
    }));
  } catch { /* the list is optional */ }
}

async function openSaved(id) {
  try {
    const res = await api(`/api/analyses/${id}`);
    if (!res.ok) throw new Error();
    const job = await res.json();
    showGeometry(job.params.geometry);
    $("name").value = job.name;
    $("crop").value = job.params.crop;
    $("sowing").value = job.params.sowing;
    $("soil").value = job.params.soil;
    $("method").value = job.params.method;
    $("cuts").value = job.params.cuts.join(", ");
    $("asof").value = job.params.as_of || localToday();
    $("log").value = (job.params.irrigation_log || [])
      .map((e) => (e.gross_m3_ha ? `${e.date}:${e.gross_m3_ha}` : e.date)).join(", ");
    syncCrop();
    if (job.status === "done") {
      setStatus("");
      render(job);
    } else if (job.status === "running") {
      setBusy(true);
      setStatus("Есептелуде...");
      poll(id);
    } else {
      setStatus(job.error, true);
    }
  } catch {
    setStatus("Талдауды ашу мүмкін болмады.", true);
  }
}

function render(job) {
  current = job;
  const r = job.result;
  const ndviButton = document.querySelector('.toggle [data-method="ndvi"]');
  ndviButton.disabled = !r.methods.ndvi;
  if (!r.methods.ndvi) method = "table";
  $("results").hidden = false;
  $("r-title").textContent = job.name;
  $("r-meta").textContent = `${CROP[job.params.crop]} · ${r.field.area_ha} га · ${shortDate(r.season.start)}–${shortDate(r.season.end)}.${r.season.end.slice(0, 4)} · ET₀ ${num(r.weather.et0_mm)} мм · жауын ${num(r.weather.precip_mm)} мм · ${r.ndvi_obs.length} спутник бақылауы`;
  renderMethod();
  renderNdvi();
  renderCumulative();
  renderSoil();
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function renderAdvice() {
  const box = $("advice");
  const advice = current.result.advice;
  if (!advice || advice.status !== "ok") {
    box.className = "advice";
    box.replaceChildren(
      el("div", "kicker", advice ? `Кеңес күні: ${shortDate(advice.as_of)}.${advice.as_of.slice(0, 4)}` : "Ескі талдау"),
      el("h3", "", advice ? "Маусым аяқталды" : "Кеңес жоқ"),
      el("p", "hint", advice ? "Бұл күнге суару кеңесі берілмейді. Төменде маусым қорытындысы көрсетілген." : "Кеңес алу үшін есептеуді қайта іске қосыңыз."),
    );
    return;
  }
  const a = advice.methods[method] || advice.methods.table;
  const usedFallback = !advice.methods[method];
  const tone = ["today", "tomorrow", "in_days"].includes(a.action) ? "irrigate" : a.action === "wait" ? "ok" : "hold";
  box.className = `advice ${tone}`;

  const top = el("div", "advice-top");
  const head = el("div");
  head.append(
    el("div", "kicker", `Кеңес күні: ${shortDate(advice.as_of)}.${advice.as_of.slice(0, 4)}`),
    el("h3", "", a.title),
    el("p", "hint", a.detail),
  );
  top.append(head);
  if (a.due_date) {
    const amount = el("div", "advice-amount");
    amount.append(el("b", "", `${num(a.gross_m3_ha)} м³/га`), el("span", "", `бүкіл егістікке ${num(a.gross_m3_field)} м³ · таза ${a.net_mm} мм`));
    top.append(amount);
  }

  const pct = Math.min(a.water_used_pct, 100);
  const meter = el("div", "meter");
  const track = el("div", "meter-track");
  const fill = el("div", `meter-fill${a.water_used_pct >= 100 ? " full" : ""}`);
  fill.style.width = `${pct}%`;
  track.append(fill);
  meter.append(el("span", "", `Суару шегіне дейін пайдаланылған су: ${a.water_used_pct}% (${a.depletion_mm} / ${a.raw_mm} мм)`), track);

  const days = el("div", "days");
  a.days.forEach((d) => {
    const day = el("div", `day${d.date === a.due_date ? " due" : ""}`);
    day.append(el("b", "", shortDate(d.date)), el("span", "", `жауын ${d.rain_mm}`), el("span", "", `ET₀ ${d.et0_mm}`));
    days.append(day);
  });

  const notes = [];
  if (advice.replay) notes.push("Өткен күнге есептелді: алдағы күндерге болжам емес, сол күндердің нақты ауа райы қолданылды.");
  else notes.push("Алдағы күндер ауа райы болжамына негізделген.");
  if (usedFallback) notes.push("Спутник суреттері жеткіліксіз, сондықтан FAO кестесі қолданылды.");
  else if (method === "ndvi" && advice.last_ndvi_date) notes.push(`Соңғы бұлтсыз спутник суреті: ${shortDate(advice.last_ndvi_date)}.`);
  notes.push(advice.uses_log ? "Сіз енгізген нақты суарулар есепке алынды." : "Нақты суарулар енгізілмеген: егістік кеңес бойынша суарылды деп алынды.");

  box.replaceChildren(top, meter, days, el("p", "hint", notes.join(" ")));
}

function renderMethod() {
  const m = current.result.methods[method];
  document.querySelectorAll(".toggle button").forEach((b) => b.classList.toggle("on", b.dataset.method === method));
  renderAdvice();
  const stats = [
    [m.summary.irrigations, "суару саны"],
    [`${num(m.summary.net_mm)} мм`, "таза су"],
    [`${num(m.summary.gross_m3_ha)} м³`, "жалпы су, 1 га"],
    [`${num(m.summary.gross_m3_field)} м³`, "жалпы су, бүкіл егістік"],
  ];
  $("stats").replaceChildren(...stats.map(([value, label]) => {
    const box = document.createElement("div");
    box.className = "stat";
    const b = document.createElement("b");
    b.textContent = value;
    const span = document.createElement("span");
    span.textContent = label;
    box.append(b, span);
    return box;
  }));
  $("schedule").replaceChildren(...m.schedule.map((e) => {
    const tr = document.createElement("tr");
    [shortDate(e.date), e.kc.toFixed(2), e.net_mm, num(e.gross_m3_ha)].forEach((v) => {
      const td = document.createElement("td");
      td.textContent = v;
      tr.append(td);
    });
    return tr;
  }));
  renderWater();
}

function chartOptions(yTitle, extra = {}) {
  const color = css("--muted");
  const grid = css("--grid");
  return {
    responsive: true,
    maintainAspectRatio: false,
    animation: false,
    interaction: { mode: "index", intersect: false },
    elements: { point: { radius: 0 } },
    plugins: { legend: { position: "bottom", labels: { color, boxWidth: 14, font: { size: 11 } } } },
    scales: {
      x: { ticks: { color, maxTicksLimit: 8, maxRotation: 0 }, grid: { display: false } },
      y: { title: { display: true, text: yTitle, color }, ticks: { color }, grid: { color: grid }, ...extra },
    },
  };
}

function draw(key, config) {
  charts[key]?.destroy();
  charts[key] = new Chart($(key), config);
}

function renderWater() {
  const r = current.result;
  const d = r.methods[method].daily;
  draw("c-water", {
    type: "line",
    data: {
      labels: r.dates.map(shortDate),
      datasets: [
        { label: "Су тапшылығы", data: d.depletion, borderColor: css("--soil"), borderWidth: 2 },
        { label: "Суару шегі", data: d.raw, borderColor: css("--water"), borderWidth: 1.5, borderDash: [6, 4] },
      ],
    },
    options: chartOptions("мм (жоғары: құрғақ)", { beginAtZero: true }),
  });
}

function renderNdvi() {
  const r = current.result;
  const index = new Map(r.dates.map((d, i) => [d, i]));
  const points = Array(r.dates.length).fill(null);
  r.ndvi_obs.forEach((o) => { if (index.has(o.date)) points[index.get(o.date)] = o.ndvi; });
  draw("c-ndvi", {
    type: "line",
    data: {
      labels: r.dates.map(shortDate),
      datasets: [
        { label: "Тегістелген NDVI", data: r.ndvi_daily, borderColor: css("--accent"), borderWidth: 2 },
        { label: "Спутник бақылауы", data: points, showLine: false, pointRadius: 2.5, borderColor: css("--accent"), backgroundColor: css("--accent") },
      ],
    },
    options: chartOptions("NDVI", { min: 0, max: 1 }),
  });
}

function renderCumulative() {
  const r = current.result;
  draw("c-cum", {
    type: "line",
    data: {
      labels: r.dates.map(shortDate),
      datasets: [
        { label: "Спутник (NDVI)", data: r.methods.ndvi?.daily.cumulative ?? [], borderColor: css("--water"), borderWidth: 2, stepped: true },
        { label: "FAO кестесі", data: r.methods.table.daily.cumulative, borderColor: css("--muted"), borderWidth: 1.5, borderDash: [6, 4], stepped: true },
      ],
    },
    options: chartOptions("мм", { beginAtZero: true }),
  });
}

function renderSoil() {
  const card = $("soil-card");
  const s = current.result.soil_moisture;
  // Analyses saved before the ML forecast existed have no soil_moisture at all.
  card.hidden = !s;
  if (!s) return;
  const wrap = $("soil-chart-wrap");
  if (s.status !== "ok") {
    wrap.hidden = true;
    charts["c-soil"]?.destroy();
    delete charts["c-soil"];
    $("soil-summary").textContent = {
      out_of_season: "Модель сәуір–қазан айларына үйретілген. Кеңес күні осы кезеңде болса, болжам көрсетіледі.",
      no_data: "Бұл күнге ERA5-Land деректері әлі жоқ.",
    }[s.status] ?? "Болжам сервисі қазір қолжетімсіз.";
    return;
  }
  wrap.hidden = false;
  const asOf = current.result.advice?.as_of;
  const summary = [];
  if (s.as_of_mm !== null && asOf) {
    summary.push(`${shortDate(asOf)} күнгі ылғал қоры: ${num(s.as_of_mm)} мм (ауданның әдеттегі ауқымының ${Math.round(s.as_of_relative * 100)}%).`);
  }
  summary.push(`Соңғы нақты ERA5-Land мәні: ${shortDate(s.anchor)}. Одан кейінгі күндер — ${s.forecast.length} күндік болжам.`);
  $("soil-summary").textContent = summary.join(" ");

  const dates = [...s.history.map((h) => h.date), ...s.forecast.map((f) => f.date)];
  const pad = (values, before) => [...Array(before).fill(null), ...values];
  const lastHistory = s.history[s.history.length - 1].mm;
  const n = s.history.length - 1;
  const checks = s.forecast.map((f) => f.era5_mm);
  const datasets = [
    { label: "ERA5-Land (нақты)", data: [...s.history.map((h) => h.mm), ...checks], borderColor: css("--text"), borderWidth: 2, spanGaps: false },
    { label: "ML болжамы", data: pad([lastHistory, ...s.forecast.map((f) => f.ml_mm)], n), borderColor: css("--accent"), borderWidth: 2, borderDash: [5, 3] },
    { label: "FAO-56 болжамы", data: pad([lastHistory, ...s.forecast.map((f) => f.fao56_mm)], n), borderColor: css("--soil"), borderWidth: 1.5, borderDash: [2, 3] },
    { label: "Ылғалдың әдеттегі жоғарғы шегі", data: dates.map(() => s.fc_mm), borderColor: css("--water"), borderWidth: 1, borderDash: [8, 4] },
    { label: "Ылғалдың әдеттегі төменгі шегі", data: dates.map(() => s.wp_mm), borderColor: css("--muted"), borderWidth: 1, borderDash: [8, 4] },
  ];
  draw("c-soil", {
    type: "line",
    data: { labels: dates.map(shortDate), datasets },
    options: chartOptions("0–100 см қабатындағы су, мм"),
  });
}

document.querySelectorAll(".toggle button").forEach((button) => {
  button.addEventListener("click", () => {
    method = button.dataset.method;
    if (current) renderMethod();
  });
});

function resetWorkspace() {
  clearTimeout(pollTimer);
  stopDrawing();
  drawn.clearLayers();
  polygon = null;
  current = null;
  method = "ndvi";
  Object.keys(charts).forEach((key) => { charts[key].destroy(); delete charts[key]; });
  $("results").hidden = true;
  $("saved-block").hidden = true;
  $("saved").replaceChildren();
  $("log").value = "";
  $("asof").value = localToday();
  setBusy(false);
  setStatus("");
  updateFieldHint();
}

function showAuth(message = "") {
  resetWorkspace();
  $("app").hidden = true;
  $("account").hidden = true;
  $("auth").hidden = false;
  $("auth-password").value = "";
  setAuthStatus(message);
}

function showApp(user) {
  $("auth").hidden = true;
  $("app").hidden = false;
  $("account").hidden = false;
  $("account-name").textContent = user.name;
  $("auth-password").value = "";
  setAuthStatus("");
  map.invalidateSize();
  loadSaved();
}

function setAuthStatus(text) {
  $("auth-status").textContent = text;
  $("auth-status").classList.toggle("error", Boolean(text));
}

function setAuthMode(mode) {
  authMode = mode;
  const registering = mode === "register";
  document.querySelectorAll("[data-auth]").forEach((b) => b.classList.toggle("on", b.dataset.auth === mode));
  $("auth-title").textContent = registering ? "Жаңа аккаунт" : "Жүйеге кіру";
  $("auth-submit").textContent = registering ? "Тіркелу" : "Кіру";
  $("auth-name-wrap").hidden = !registering;
  $("auth-password-hint").hidden = !registering;
  $("auth-password").autocomplete = registering ? "new-password" : "current-password";
  setAuthStatus("");
}

document.querySelectorAll("[data-auth]").forEach((button) => {
  button.addEventListener("click", () => setAuthMode(button.dataset.auth));
});

$("auth-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const payload = { phone: $("auth-phone").value.trim(), password: $("auth-password").value };
  if (authMode === "register") payload.name = $("auth-name").value.trim();
  if (!payload.phone || !payload.password || (authMode === "register" && !payload.name)) {
    return setAuthStatus("Барлық өрісті толтырыңыз.");
  }
  $("auth-submit").disabled = true;
  try {
    const res = await fetch(`/api/auth/${authMode}`, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const body = await res.json();
    if (!res.ok) return setAuthStatus(typeof body.detail === "string" ? body.detail : "Деректерді тексеріңіз.");
    showApp(body.user);
  } catch {
    setAuthStatus("Серверге қосылу мүмкін болмады.");
  } finally {
    $("auth-submit").disabled = false;
  }
});

$("logout").addEventListener("click", async () => {
  try {
    await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  } finally {
    showAuth();
  }
});

async function boot() {
  $("asof").value = localToday();
  syncCrop();
  try {
    const { user } = await (await fetch("/api/auth/me", { credentials: "same-origin" })).json();
    if (user) showApp(user);
    else showAuth();
  } catch {
    showAuth("Серверге қосылу мүмкін болмады.");
  }
}

boot();
