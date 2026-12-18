// The one search box (filters as chips, suggestions as you type) and the results.
// Plain scripts sharing one global scope, loaded in order by index.html; no build step.

/* ---------- the search box: filters as chips, suggestions as you type, and what ↵ does depends on the mode ---------- */
const FIELDS = ["person", "place", "after", "before", "season", "kind", "exclude"];
const F = Object.fromEntries(FIELDS.map(k => [k, ""]));
let AUTO = new Set();  // filters read out of the description: dropped again on the next search
const SMART = { enabled: false, jev: false };
$("smartlocal").checked = store.get("smartLocalOnly", false);
function showSmartProvider() {
  $("smartbox").hidden = $("smartprovider").hidden = !SMART.enabled;
  $("smartlocal-option").hidden = !SMART.jev;
  $("smartprovider").textContent = !$("smart").checked ? "Smart search off"
    : SMART.jev && !$("smartlocal").checked
    ? "TypeSafe Jev receives the unquoted part of your query with indexed names masked and text descriptions of the top photos."
    : "On this Mac · Smart search sends no data to Jev.";
}
function smartSearchChanged() {
  showSmartProvider();
  if (tab === "search" && RF.open) views.search(routeArg, {refresh: true});
}
$("smart").onchange = smartSearchChanged;
$("smartlocal").onchange = () => {
  store.set("smartLocalOnly", $("smartlocal").checked);
  smartSearchChanged();
};
const smartPrivacy = () => $("smartlocal").checked ? { local_only: 1 } : {};
function smartResultOptions(q, like) {
  return q && !like && SMART.jev && $("smart").checked && !$("smartlocal").checked ? { check: 1 } : smartPrivacy();
}
api("/api/parse").then(r => {
  Object.assign(SMART, r.results);
  showSmartProvider();
}).catch(() => {});
const CHIP = { person: v => "👤 " + v, place: v => "📍 " + v, after: v => "after " + v, before: v => "before " + v,
               season: v => ({ spring:"🌱", summer:"☀️", autumn:"🍂", winter:"❄️" }[v] || "") + " " + v, kind: v => v === "video" ? "🎞 videos" : "📷 photos only",
               exclude: v => "− " + v };
function renderChips() {
  const day = F.after && F.before && nextDay(F.after) === F.before;  // one day: one chip, not "after" and "before"
  $("fchips").innerHTML = $("rchips").innerHTML = (day ? `<span class="fchip">📅 ${esc(longDate(F.after, { month:"short", day:"numeric", year:"numeric" }))}<button type="button" data-k="after,before" aria-label="remove">✕</button></span>` : "") +
    FIELDS.filter(k => F[k] && !(day && (k === "after" || k === "before"))).map(k =>
    `<span class="fchip ${AUTO.has(k) ? "auto" : ""}" title="${AUTO.has(k) ? "✨ read from your words" : k}">${esc(CHIP[k](F[k]))}<button type="button" data-k="${k}" aria-label="remove">✕</button></span>`).join("");
  $("ftoggle").classList.toggle("set", FIELDS.some(k => F[k]));
}
$("fchips").onclick = $("rchips").onclick = e => {
  const k = e.target.dataset.k; if (!k) return;
  for (const f of k.split(",")) { F[f] = ""; AUTO.delete(f); }
  renderChips();
  if (tab === "search") searchFor($("q").value.trim(), {}, true);
};
function openPanel() {
  for (const k of FIELDS) $("f" + k).value = F[k];
  closeSugg(); $("fpanel").classList.add("on"); $("ftoggle").setAttribute("aria-expanded", true);
  loadOverview().catch(() => {});
}
function closePanel(restoreFocus = false) {
  $("fpanel").classList.remove("on"); $("ftoggle").setAttribute("aria-expanded", false);
  if (restoreFocus) $("ftoggle").focus({preventScroll: true});
}
$("ftoggle").onclick = e => {
  if ($("fpanel").classList.contains("on")) closePanel(true);
  else {
    openPanel();
    if (e.detail === 0) $("fperson").focus({preventScroll: true});
  }
};
$("fapply").onclick = () => {
  for (const k of FIELDS) { const v = $("f" + k).value.trim(); if (v !== F[k]) AUTO.delete(k); F[k] = v; }
  closePanel(true); renderChips(); submit();
};
$("fclear").onclick = () => { for (const k of FIELDS) $("f" + k).value = ""; };
$("fpanel").addEventListener("keydown", e => {
  if (!composingKey(e) && e.key === "Enter" && e.target.tagName === "INPUT") { e.preventDefault(); $("fapply").click(); }
});
$("omni").addEventListener("keydown", e => {
  if (!composingKey(e) && e.key === "Escape" && $("fpanel").classList.contains("on")) {
    e.preventDefault(); e.stopPropagation(); closePanel(true);
  }
});
document.addEventListener("pointerdown", e => { if (!$("omni").contains(e.target)) { closeSugg(); closePanel(); } });
document.addEventListener("focusin", e => { if (e.target !== $("q")) closeSugg(); });

// search: the hash carries the words and the filters, so results survive back/forward and a reload
function searchHash(q, f = F, auto = AUTO) {
  const p = new URLSearchParams(Object.entries(f).filter(([k, v]) => v && FIELDS.includes(k)));
  const a = [...auto].filter(k => f[k]); if (a.length) p.set("auto", a.join(","));
  return "search/" + encodeURIComponent(q) + (p.size ? "?" + p : "");
}
const only = f => Object.fromEntries(FIELDS.map(k => [k, f[k] || ""]));
function searchFor(q, extra = {}, keep = false) {
  if (!keep) { for (const k of AUTO) F[k] = ""; AUTO = new Set(); }
  Object.assign(F, extra); renderChips();
  go(searchHash(q));
}
let submits = 0;  // the newest submit: an older one still waiting on ✨ drops its answer
async function submit(how) {
  const q = $("q").value.trim(), seq = ++submits, from = location.hash, version = routeVersion;
  const sameRoute = () => routeVersion === version && location.hash === from;
  const current = () => seq === submits && sameRoute() && $("q").value.trim() === q;
  closeSugg(); closePanel(); $("f").classList.remove("busy");
  how ||= { galaxy: "galaxy", time: "time" }[tab] || "search";
  if (how === "galaxy") return go("galaxy/" + encodeURIComponent(q));
  if (how === "time") return q && go("time/" + encodeURIComponent(q));
  for (const k of AUTO) F[k] = ""; AUTO = new Set();
  if (!q && !FIELDS.some(k => F[k])) return go("home");
  if (q && SMART.enabled && $("smart").checked) {
    if (tab === "search") {
      R.request++; R.key = null; R.loading = false;
      discardRefinement();
      clearSearchResults(); $("status").textContent = "understanding…";
      $("grid").removeAttribute("aria-busy"); $("grid").style.minHeight = "";
    }
    $("f").classList.add("busy");
    try {
      const r = (await api("/api/parse", { q, ...smartPrivacy() })).results;
      if (!current()) return;
      for (const [k, v] of Object.entries(r.filters || {})) if (v && FIELDS.includes(k) && !F[k]) { F[k] = v; AUTO.add(k); }
    } catch {}  // search still works without it
    finally {
      if (seq === submits) {
        $("f").classList.remove("busy");
        if (!current() && sameRoute() && tab === "search") views.search(routeArg, {refresh: true});
      }
    }
  }
  if (!current()) return;
  renderChips(); go(searchHash(q));
}
$("f").onsubmit = e => {
  e.preventDefault();
  const cur = $("sugg").querySelector("a.cur");
  if ($("sugg").classList.contains("on") && cur) return cur.click();
  submit();
};

// suggestions: people, places, trips and years from the library, plus the other modes for the same words
const loadOverview = once(async () => {
  const generation = IX.generation;
  const [o, s] = await Promise.all([api("/api/overview"), loadStories()]);
  if (generation !== IX.generation) return;
  Object.assign(OV, o.results, { stories: s });
  $("people").innerHTML = OV.people.map(([p]) => `<option value="${esc(p)}">`).join("");
  $("places").innerHTML = OV.places.map(([p]) => `<option value="${esc(p)}">`).join("");
});
const OV = { people: [], places: [], years: [], stories: [] };
const fold = s => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
const wordStart = (name, t) => fold(name).split(/[\s,·&-]+/).some(w => w.startsWith(t)) || fold(name).startsWith(t);
function suggest() {
  const raw = $("q").value.trim(), t = fold(raw);
  if (!raw || document.activeElement !== $("q")) return closeSugg();
  const rows = [], add = (sec, html, act) => rows.push({ sec, html, act });
  const enc = encodeURIComponent(raw);
  const mode = { galaxy: "galaxy", time: "time" }[tab] || "search";
  const MODES = { search: ["🔍", `Search for <b>“${esc(raw)}”</b>`, "Search"], time: ["⏳", `<b>“${esc(raw)}”</b> through the years`, "Time Machine"],
                  galaxy: ["✦", `Light up <b>“${esc(raw)}”</b> in the galaxy`, "Galaxy"] };
  [mode, ...Object.keys(MODES).filter(m => m !== mode)].forEach((m, k) => {
    const [g, h, name] = MODES[m]; add("", `<span class="g">${g}</span><span>${h}</span><small>${k ? name : "↵"}</small>`, () => submit(m));
  });
  if (t.length >= 2) {
    OV.people.filter(([p]) => wordStart(p, t)).slice(0, 4).forEach(([p, n]) =>
      add("People", `<span class="g">👤</span><span>${esc(p)}</span><small>${n.toLocaleString()} photos</small>`, () => { $("q").value = ""; go("person/" + encodeURIComponent(p)); }));
    OV.places.filter(([p]) => wordStart(p, t)).slice(0, 3).forEach(([p, n]) =>
      add("Places", `<span class="g">📍</span><span>${esc(p)}</span><small>${n.toLocaleString()} photos</small>`, () => { $("q").value = ""; searchFor("", only({ place: p })); }));
    OV.stories.filter(s => wordStart(s.title || "", t) || (/^\d{4}$/.test(raw) && s.id === raw) || (s.kind === "trip" && s.start.startsWith(raw)))
      .slice(0, 4).forEach(s => add("Stories", `${s.cover ? `<img src="${mediaSrc("thumb", s.cover)}" alt="">` : `<span class="g">▶</span>`}<span>${esc(s.title)}${s.kind === "trip" ? " trip" : " · year in review"}</span><small>${s.kind === "trip" ? dateRange(s.start, s.end) : s.photos.toLocaleString() + " photos"} ▶</small>`,
        () => open(`/review/${urlSegment(s.id)}`, "_blank", "noopener")));
  }
  if (/^\d{4}$/.test(raw) && OV.years.some(([y]) => y === raw))
    add("Years", `<span class="g">📅</span><span>Best of ${raw}</span>`, () => { $("q").value = ""; searchFor("", only({ after: `${raw}-01-01`, before: `${+raw + 1}-01-01` })); });
  let last = null;
  const active = $("sugg").classList.contains("on") ? Number($("sugg").querySelector(".cur")?.dataset.k) || 0 : 0;
  $("sugg").innerHTML = rows.map((r, k) => {
    const h = r.sec && r.sec !== last ? `<div class="sh" aria-hidden="true">${r.sec}</div>` : "";
    last = r.sec;
    return h + `<a id="sugg-${k}" role="option" data-k="${k}">${r.html}</a>`;
  }).join("");
  $("sugg")._rows = rows; $("sugg").classList.add("on");
  $("q").setAttribute("aria-expanded", true);
  selectSuggestion($("sugg").querySelectorAll("[role=option]"), Math.min(active, rows.length - 1));
}
function selectSuggestion(items, selected) {
  items.forEach((item, k) => {
    item.classList.toggle("cur", k === selected);
    item.setAttribute("aria-selected", k === selected);
  });
  $("q").setAttribute("aria-activedescendant", items[selected].id);
}
function closeSugg() {
  $("sugg").classList.remove("on");
  $("q").setAttribute("aria-expanded", false);
  $("q").removeAttribute("aria-activedescendant");
}
$("q").addEventListener("input", () => {
  closePanel(); closeSugg(); suggest();
  loadOverview().then(() => { if ($("sugg").classList.contains("on")) suggest(); }, () => {});
});
$("q").addEventListener("focus", () => loadOverview().catch(() => {}));
$("q").addEventListener("keydown", e => {
  const s = $("sugg"); if (composingKey(e)) return;
  const expanded = s.classList.contains("on");
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    if (!expanded) suggest();
    if (!s.classList.contains("on")) return;
    e.preventDefault();
    const items = [...s.querySelectorAll("[role=option]")];
    const k = expanded ? items.findIndex(a => a.classList.contains("cur")) : -1;
    const down = e.key === "ArrowDown";
    const selected = k < 0 ? (down ? 0 : items.length - 1) : (k + (down ? 1 : -1) + items.length) % items.length;
    selectSuggestion(items, selected);
    items[selected].scrollIntoView({block: "nearest"});
  }
  if (e.key === "Escape" && expanded) {
    e.preventDefault(); e.stopPropagation(); closeSugg();
  }
});
$("sugg").onclick = e => { const a = e.target.closest("a[data-k]"); if (a) { closeSugg(); $("sugg")._rows[a.dataset.k].act(); } };

/* ---------- search results ---------- */
const R = { key: null, results: [], sort: store.get("sort", "best"), k: 48, request: 0, loading: false };
const RF = { open: false, examples: [], undo: [], base: null };

function discardRefinement() {
  Object.assign(RF, { open: false, examples: [], undo: [], base: null });
  $("rfstatus").textContent = "";
}

function showRefinement() {
  $("rrefine").hidden = !RF.open;
  const toggle = $("rftoggle");
  if (toggle) {
    toggle.textContent = !RF.open ? "Refine results" : RF.examples.length ? "Exit and reset" : "Exit refinement";
    toggle.setAttribute("aria-expanded", RF.open);
    toggle.disabled = R.loading;
  }
  $("rfchips").hidden = !RF.examples.length;
  $("rfchips").innerHTML = RF.examples.map(({photo, sign}, i) => {
    const action = sign === "more" ? "More like this" : "Less like this";
    const label = `Remove example: ${action}, ${tileLabel(photo).replace(/^Open /, "")}`;
    return `<button class="rfchip" type="button" data-example="${i}" aria-label="${esc(label)}" title="${esc(label)}"${R.loading ? " disabled" : ""}>
      <img src="${esc(tileSrc(photo))}" alt=""><span class="rfsign" aria-hidden="true">${sign === "more" ? "+" : "−"}</span><span class="rfremove" aria-hidden="true">✕</span></button>`;
  }).join("");
  $("rfactions").hidden = !RF.undo.length && !RF.examples.length;
  $("rfundo").disabled = R.loading || !RF.undo.length;
  $("rfreset").disabled = R.loading || !RF.examples.length;
  showViewerExamples();
}

function showViewerExamples() {
  const photo = LB.list[LB.at];
  const eligible = RF.open && !R.loading && tab === "search" && R.hash === location.hash &&
    LB.list === $("grid")._list && photo?.kind === "photo";
  $("lbrefine").hidden = !eligible;
  if (!eligible) return;
  const picked = RF.examples.find(e => e.photo.uuid === photo.uuid);
  for (const [id, sign] of [["lbrefplus", "more"], ["lbrefminus", "less"]]) {
    $(id).disabled = !picked && RF.examples.length >= R.meta.refine_max;
    $(id).setAttribute("aria-pressed", picked?.sign === sign);
  }
}

async function refinedResults(examples, k) {
  const ids = sign => examples.filter(e => e.sign === sign).map(e => e.photo.uuid);
  const r = await post("/api/refine", { search: R.params, generation: IX.generation, k,
    more: ids("more"), less: ids("less") }, {envelope: true});
  return { ...R.meta, ...r, checked: false };
}

async function applyRefinement(examples, undo) {
  if (R.loading || !RF.open || R.hash !== location.hash) return;
  $("rfsummary").focus();
  if (!examples.length) {
    const base = RF.base;
    RF.base = null; RF.examples = examples; RF.undo = undo;
    if (base) { R.meta = base.meta; R.results = R.meta.results; R.k = base.k; }
    $("rfstatus").textContent = "Original matches restored.";
    showResults();
    return;
  }
  const base = RF.base || { meta: R.meta, k: R.k };
  const request = ++R.request, hash = location.hash, generation = IX.generation;
  const current = () => tab === "search" && location.hash === hash && IX.generation === generation && R.request === request;
  R.loading = true;
  $("grid").setAttribute("aria-busy", "true");
  $("rfstatus").textContent = "Updating matches…";
  showRefinement();
  try {
    const r = await refinedResults(examples, R.k);
    if (!current()) return;
    Object.assign(RF, { base, examples, undo });
    R.results = r.results; R.meta = r;
    const n = examples.length;
    $("rfstatus").textContent = n === r.refine_max ? `${n} examples applied. Remove one to add another.`
      : `${n} ${n === 1 ? "example" : "examples"} applied.`;
    showResults();
  } catch (e) { if (current()) $("rfstatus").textContent = e.message; }
  finally {
    if (current()) {
      R.loading = false;
      $("grid").removeAttribute("aria-busy");
      showRefinement();
    }
  }
}

function editRefinement(examples) {
  applyRefinement(examples, [...RF.undo.slice(-19), RF.examples]);
}

function markExample(sign) {
  showViewerExamples();
  if ($("lbrefine").hidden || !$("lb").classList.contains("on")) return;
  const photo = LB.list[LB.at], prior = RF.examples.find(e => e.photo.uuid === photo.uuid);
  if (!prior && RF.examples.length >= R.meta.refine_max) return;
  const next = RF.examples.filter(e => e !== prior);
  if (prior?.sign !== sign) next.push({photo, sign});
  lbOff({restoreFocus: false});
  editRefinement(next);
}

$("lbrefplus").onclick = () => markExample("more");
$("lbrefminus").onclick = () => markExample("less");
$("rfchips").onclick = e => {
  const chip = e.target.closest("[data-example]");
  if (chip) editRefinement(RF.examples.filter((_, i) => i !== Number(chip.dataset.example)));
};
$("rfundo").onclick = () => applyRefinement(RF.undo.at(-1), RF.undo.slice(0, -1));
$("rfreset").onclick = () => applyRefinement([], []);

leave.search = () => {
  if (R.loading || RF.examples.length) { R.request++; R.key = null; R.loading = false; }
  discardRefinement();
  $("grid").removeAttribute("aria-busy");
  $("grid").style.minHeight = "";
};
function clearSearchResults() {
  R.results = []; R.meta = null;
  const grid = $("grid");
  grid._list = []; grid._render = () => ""; grid.onclick = null; grid.replaceChildren();
  $("racts").replaceChildren(); $("more").replaceChildren();
  showRefinement();
}
views.search = async (arg, {refresh = false} = {}) => {
  if (refresh && $("f").classList.contains("busy")) return;
  const [qs, ps] = arg.split("?"), q = decodeURIComponent(qs || ""), p = new URLSearchParams(ps || "");
  for (const k of FIELDS) F[k] = p.get(k) || "";
  AUTO = new Set((p.get("auto") || "").split(",").filter(k => F[k]));
  if (!refresh) { $("q").value = q; renderChips(); }
  const like = p.get("like"), key = JSON.stringify([arg, $("smartlocal").checked, $("smart").checked, IX.generation]);
  if (key === R.key) { if (!R.loading) showResults(); return; }
  const request = ++R.request, hash = location.hash;
  const current = () => tab === "search" && location.hash === hash && R.request === request;
  discardRefinement();
  R.key = key; R.q = q; R.like = like; R.loading = true; R.hash = hash;
  if (!refresh) R.k = 48;
  const params = R.params = { ...(like ? { like } : { q }), ...Object.fromEntries(FIELDS.filter(k => F[k]).map(k => [k, F[k]])) };
  const grid = $("grid"), active = document.activeElement;
  const focused = refresh && grid.contains(active) && active.closest("[data-photo]")?.dataset.photo;
  if (refresh) grid.style.minHeight = `${grid.offsetHeight}px`;
  clearSearchResults();
  $("rtitle").innerHTML = title(); $("status").textContent = "searching…";
  $("grid").setAttribute("aria-busy", "true");  // until these results, or an error, are on show
  try {
    const r = await api("/api/search", { ...params, ...(R.k === 48 ? {} : { k: R.k }), ...smartResultOptions(q, like) });
    if (!current()) return;
    R.results = r.results; R.meta = r;
    showResults();
    if (!refresh) scrollTo(0, 0);
    if (focused && document.activeElement === document.body) {
      (grid.querySelector(`[data-photo="${CSS.escape(focused)}"] .tileopen`) || $("q")).focus({preventScroll: true});
    }
  } catch (e) { if (current()) { R.key = null; $("status").textContent = e.message; } return; }
  finally { if (current()) { R.loading = false; $("grid").removeAttribute("aria-busy"); $("grid").style.minHeight = ""; showRefinement(); } }
};
async function moreResults() {
  if (R.loading) return;
  const request = ++R.request, hash = location.hash, generation = IX.generation, count = R.k + 48;
  const current = () => tab === "search" && location.hash === hash && IX.generation === generation && R.request === request;
  R.loading = true;
  showRefinement();
  $("more").innerHTML = `<span class="status">finding more…</span>`;
  try {
    const r = RF.examples.length ? await refinedResults(RF.examples, count)
      : await api("/api/search", { ...R.params, k: count, ...smartResultOptions(R.q, R.like) });
    if (!current()) return;
    R.k = count; R.results = r.results; R.meta = r;
  }
  catch (e) { if (current()) $("more").innerHTML = `<span class="status">${esc(e.message)}</span>`; return; }
  finally { if (current()) { R.loading = false; showRefinement(); } }
  showResults();
}
function title() {
  if (R.like) return `<img src="${mediaSrc("thumb", R.like)}" alt="">Look-alikes`;
  if (R.q) return `“${esc(R.q)}”`;
  if (F.person) return esc(F.person.split(",").join(" & "));
  if (F.place) return esc(F.place);
  if (F.after && F.before && nextDay(F.after) === F.before) return longDate(F.after);
  if (F.after && F.before && F.after.endsWith("-01-01") && F.before.endsWith("-01-01") && +F.before.slice(0, 4) === +F.after.slice(0, 4) + 1) return "Best of " + F.after.slice(0, 4);
  return "Your best photos";
}
const RELAX_FILTER = {
  person: "Remove person filter", place: "Remove place filter",
  after: "Remove start date", before: "Remove end date", season: "Remove season filter",
  kind: "Include photos and videos", exclude: "Remove exclusion",
};
function relaxedSearchHash(key) {
  const [query, filters] = routeArg.split("?");
  const params = new URLSearchParams(filters);
  params.delete(key);
  const auto = params.get("auto")?.split(",").filter(field => field !== key);
  if (auto?.length) params.set("auto", auto.join(","));
  else params.delete("auto");
  return `#search/${query}${params.size ? "?" + params : ""}`;
}
function emptySearch(r) {
  const grid = $("grid");
  const filters = FIELDS.filter(key => F[key]);
  const quoted = /["“”]/.test(R.q || "");
  const message = r.total === 0 ? "Search will find photos as they’re indexed."
    : quoted ? `No photos matched the quoted words${filters.length ? " with these filters" : ""}.`
    : filters.length ? "Nothing found with these filters." : "Nothing found for this search.";
  grid._list = [];
  grid._render = () => `<p class="status">${message}</p>` + (r.total === 0 ? "" :
    `<div class="search-recovery">${filters.map(key =>
      `<a class="pill" href="${esc(relaxedSearchHash(key))}" data-relax-filter="${key}">${RELAX_FILTER[key]}</a>`).join("")}
      <button class="pill" type="button" data-edit-search>Edit search</button></div>`);
  grid.innerHTML = grid._render();
  grid.onclick = event => {
    if (event.target.closest("[data-edit-search]")) { $("q").focus(); $("q").select(); }
    else if (event.target.closest("[data-relax-filter]") && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
      $("rtitle").tabIndex = -1;
      $("rtitle").focus({ preventScroll: true });
    }
  };
  $("racts").replaceChildren(); $("more").replaceChildren();
}
function showResults() {
  const r = R.meta; if (!r) return;
  const auto = [...AUTO].map(k => CHIP[k](F[k])).join(" · ");
  $("rtitle").innerHTML = title();
  const oneDay = !R.q && !R.like && F.after && nextDay(F.after) === F.before;
  const n = r.results.length;
  $("status").textContent = `${n} ${R.q || R.like ? `best ${n === 1 ? "match" : "matches"}` : oneDay ? `${n === 1 ? "photo" : "photos"} from this day` : "favourites, by how interesting they look"} · from ${r.total.toLocaleString()} photos · ${r.ms} ms`
    + (auto ? ` · ✨ ${auto}` : "") + (r.checked ? " · Checked by Jev for this search only. Albums use the local ranking." : "");
  const refined = RF.examples.length > 0, sort = refined ? "best" : R.sort;
  const el = $("grid");
  if (!n) return emptySearch(r);
  const albumHash = "#album/new?" + new URLSearchParams({ ...(R.q ? { q: R.q } : {}), ...Object.fromEntries(FIELDS.filter(k => F[k]).map(k => [k, F[k]])) });
  $("racts").innerHTML = `${!SERVER.local || R.like || refined ? "" : `<a class="pill" href="${albumHash}" title="save as an album that keeps itself up to date">＋ Album</a>`}<button class="pill" id="rshow">▶ Slideshow</button>${F.person && !F.person.includes(",") ? `<a class="pill" href="#person/${encodeURIComponent(F.person)}">👤 ${esc(firstName(F.person))}'s page</a>` : ""}${R.q ? `<a class="pill" href="#time/${encodeURIComponent(R.q)}">⏳ Through the years</a><a class="pill" href="#galaxy/${encodeURIComponent(R.q)}">✦ In the galaxy</a>` : ""}
    ${refined ? "" : `<div class="seg"><button data-s="best" class="${sort === "best" ? "on" : ""}">Best match</button><button data-s="date" class="${sort === "date" ? "on" : ""}">By date</button></div>`}
    ${r.refine_max && (RF.open || r.results.some(x => x.kind === "photo")) ? '<button class="pill" id="rftoggle" aria-controls="rrefine">Refine results</button>' : ""}`;
  $("rshow").onclick = () => { if (el._list.length) openFrame({ list: el._list, title: $("rtitle").textContent }); };
  $("more").innerHTML = r.results.length >= R.k && R.k < 480 ? `<button class="ghost" id="morebtn">Show ${Math.min(48, 480 - R.k)} more</button>` : "";
  if ($("morebtn")) $("morebtn").onclick = moreResults;
  const seg = $("racts").querySelector(".seg");
  if (seg) seg.onclick = e => { const s = e.target.dataset.s; if (s) { R.sort = s; store.set("sort", s); showResults(); } };
  if ($("rftoggle")) $("rftoggle").onclick = () => {
    if (RF.open) {
      if (RF.examples.length) applyRefinement([], []);
      discardRefinement();
      $("rftoggle").focus({preventScroll: true});
    } else RF.open = true;
    showRefinement();
    if (RF.open) $("rfsummary").focus({preventScroll: true});
  };
  if (sort === "best") {
    el._list = r.results;
    bindGrid(el, r.results);
    showRefinement();
    return;
  }
  // by date: newest first, in years
  const sorted = [...r.results].sort((a, b) => (a.undated - b.undated) || b.date.localeCompare(a.date));
  el._list = sorted;
  const groups = [];
  sorted.forEach((x, i) => { const y = x.undated ? "Undated" : x.date.slice(0, 4); if (groups.at(-1)?.y !== y) groups.push({ y, at: i, items: [] }); groups.at(-1).items.push(x); });
  bindGrid(el, sorted, () => groups.map(g =>
    `<div class="ygroup"><h2>${g.y}<small>${g.items.length} photo${g.items.length > 1 ? "s" : ""}</small></h2>${justify(el, g.items, g.at)}</div>`).join(""));
  showRefinement();
}
