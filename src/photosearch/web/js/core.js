// Helpers every view uses, routing (#mode/argument), photo tiles in justified rows, and the lightbox.
// Plain scripts sharing one global scope, loaded in order by index.html; no build step.

const appContent = document.getElementById("app-content");
// Keep the blank template for callbacks that finish after the guest view is removed.
const guestTemplate = SERVER.local ? null : appContent.cloneNode(true);
const $ = id => document.getElementById(id) ?? guestTemplate?.querySelector(`#${CSS.escape(id)}`);
let appAccess, routeTransition;
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;" }[c]));
// an index of a folder of photos (folders.py) has no Photos app: albums are folders of links, shown in Finder
const inPhotos = (photos, folder) => SERVER.folder ? folder : photos;
if (SERVER.folder) document.querySelectorAll("[data-folder]").forEach(el => { el.innerHTML = el.dataset.folder; });
if (!SERVER.local) document.querySelectorAll("[data-owner]").forEach(el => { el.hidden = true; });
const api = async (path, params = {}) => {
  if (!appContent.isConnected) throw new Error("Sharing is unavailable.");
  const res = await fetch(path + "?" + new URLSearchParams(params));
  if (res.status === 401) { appAccess?.deny(401); throw new Error("sign in first"); }
  const r = await res.json();
  if (!appContent.isConnected) throw new Error("Sharing is unavailable.");
  if (r.error) throw new Error(r.error);
  return r;
};
const post = async (path, body, {envelope = false} = {}) => {
  if (!appContent.isConnected) throw new Error("Sharing is unavailable.");
  const res = await fetch(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
  if (res.status === 401) { appAccess?.deny(401); throw new Error("sign in first"); }
  const r = await res.json();
  if (!appContent.isConnected) throw new Error("Sharing is unavailable.");
  if (r.error) throw new Error(r.error);
  return envelope ? r : r.results;
};
// A photo kept only in iCloud has a tiny local preview. Shown big, ask the server to fetch its full-size copy
// (~1 s, or longer when iCloud is slow) and swap that in, unless the view has moved on to another photo by then.
async function sharpen(img, uuid) {
  if (!SERVER.local) return;
  const still = () => img.isConnected && img.src.includes(mediaSrc("photo", uuid)) && (img.checkVisibility?.() ?? true);
  try {
    let st = (await post("/api/sharp", { uuids: [uuid] }))[uuid];
    if (st !== "fetching") return;
    for (let i = 0; i < 40 && st === "fetching" && still(); i++) {
      await new Promise(ok => setTimeout(ok, 1500));
      st = (await api("/api/sharp", { uuids: uuid })).results[uuid];
    }
    if (st === "sharp" && still()) img.src = `${mediaSrc("photo", uuid)}?sharp`;
  } catch {}  // the preview stays: fine
}
const preferenceStorage = key => !SERVER.local && ["who", "players"].includes(key) ? sessionStorage : localStorage;
const store = { get(k, d) { try { return JSON.parse(preferenceStorage(k).getItem(k)) ?? d; } catch { return d; } },
                set(k, v) { try { preferenceStorage(k).setItem(k, JSON.stringify(v)); } catch {} } };
const once = fn => {
  let p;
  const f = () => {
    if (!p) {
      const request = fn().catch(e => { if (p === request) p = null; throw e; });
      p = request;
    }
    return p;
  };
  f.reset = () => { p = null; };
  return f;
};
// someone's portrait, around their face where Photos knows it (people.py), else the whole thumbnail
const assetUrl = url => `${url}${url.includes("?") ? "&" : "?"}generation=${IX.generation}`;
const urlSegment = value => encodeURIComponent(value).replace(/[()']/g, char => "%" + char.charCodeAt(0).toString(16));
const mediaSrc = (kind, uuid, frame) => `/${kind}/${urlSegment(uuid)}${frame == null ? "" : `/${urlSegment(frame)}`}.jpg`;
const faceSrc = (uuid, who) => assetUrl(`${mediaSrc("face", uuid)}?who=${encodeURIComponent(who)}`);
const short = place => (place || "").split(",")[0];
const longDate = (d, opt = { weekday:"long", month:"long", day:"numeric", year:"numeric" }) => {
  const [y, m, day] = d.split("-").map(Number); return new Date(y, m - 1, day).toLocaleDateString(undefined, opt);
};
// A photo's date as sure as it is: dates from the date detective may be a month or a year
const photoDate = (x, opt) => x.undated ? "date unknown" : x.approx === "year" ? x.date.slice(0, 4)
  : x.approx === "month" ? longDate(x.date, { month: opt?.month || "long", year: "numeric" }) : longDate(x.date, opt);
const ago = n => !n ? "Earlier this year" : n === 1 ? "A year ago" : `${n} years ago`;
// the header's height, for the full-screen modes to fit under it
new ResizeObserver(([e]) => document.documentElement.style.setProperty("--hh", e.target.offsetHeight + "px")).observe(document.querySelector("header"));

/* ---------- routing: #mode or #mode/argument, so back and forward work everywhere ---------- */
const views = {}, leave = {};
const ownerViews = { edit: "stories", judge: "play", cleanup: "albums", clutter: "albums" };
let tab = null, routeArg = "", routeVersion = 0;
let modelStage = SERVER.startup.stage;
function route() {
  if (appContent.hidden) return;
  routeVersion++;
  const h = location.hash.slice(1) || "home", k = h.indexOf("/");
  let next = k < 0 ? h : h.slice(0, k), arg = k < 0 ? "" : h.slice(k + 1);
  if (!SERVER.local) {
    if (Object.hasOwn(ownerViews, next)) { next = ownerViews[next]; arg = ""; }
    if (next === "album" && arg.split("?", 1)[0] === "new") { next = "albums"; arg = ""; }
  }
  lbOff({restoreFocus: false}); closeSugg(); closePanel();
  if (tab && tab !== next) leave[tab]?.();
  tab = Object.hasOwn(views, next) ? next : "home";
  routeArg = arg;
  document.documentElement.dataset.view = tab;  // which view is on, for CSS, tests and agents driving the page
  document.querySelectorAll("#tabs a").forEach(a => a.classList.toggle("on", a.hash === "#" + ({ edit: "stories", math: "play", person: "home", album: "albums", cleanup: "albums", clutter: "albums", judge: "play" }[tab] || tab)));
  document.querySelectorAll("main section").forEach(s => s.classList.toggle("on", s.id === tab));
  $("q").placeholder = PLACEHOLDER[tab] || PLACEHOLDER.home;
  if (!["search", "galaxy", "time"].includes(tab)) $("q").value = "";
  if (tab !== "frame") { frameOff(); lastHash = "#" + h; }
  $("omni").classList.toggle("bare", tab === "galaxy" || tab === "time");
  if (tab !== "search" && FIELDS.some(k => F[k])) { for (const k of FIELDS) F[k] = ""; AUTO = new Set(); renderChips(); }  // chips describe the results on show
  if (modelStage === "ready") views[tab](arg);
}
function startRouting() {
  // Wait for all views to load before responding to a changed fragment.
  addEventListener("hashchange", () => {
    if (appContent.hidden) return;
    if (document.startViewTransition && !matchMedia("(prefers-reduced-motion: reduce)").matches)
      routeTransition = document.startViewTransition(route);
    else route();
  });
  renderChips(); route();
}
const go = h => { if (location.hash !== "#" + h) location.hash = h; else route(); };
const PLACEHOLDER = { home: "Search your photos… e.g. “kids in the snow”", galaxy: "Light up the galaxy… e.g. beach",
                      time: "Something that happens every year… e.g. birthday cake" };
const composingKey = e => e.isComposing || e.keyCode === 229;
const editingKey = e => composingKey(e) || e.target?.isContentEditable || e.target?.matches?.("input, textarea, select");
addEventListener("keydown", e => {  // "?": the shortcuts
  if (document.querySelector("dialog[open]") || editingKey(e)) return;
  if (e.key === "?" && !$("lb").classList.contains("on")) $("keys").hidden = !$("keys").hidden;
  else if (e.key === "Escape") $("keys").hidden = true;
});
$("keys").onclick = () => { $("keys").hidden = true; };
addEventListener("keydown", e => {  // "/" or ⌘K: to the search box from anywhere
  if (document.querySelector("dialog[open]") || editingKey(e)) return;
  if (e.key === "/" || ((e.metaKey || e.ctrlKey) && e.key === "k")) {
    e.preventDefault(); lbOff(); $("q").focus(); $("q").select();
  }
});

/* ---------- photo tiles ---------- */
const clampAr = ar => Math.min(2.4, Math.max(0.55, ar || 1));
document.addEventListener("load", e => { if (e.target.matches?.(".tile img")) e.target.classList.add("ok"); }, true);
const mmss = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
// A video found by a later moment (`photosearch videos`) shows that moment's frame, and says when, and whether it was heard.
const tileSrc = x => assetUrl(x.frame != null ? mediaSrc("frame", x.uuid, x.frame) : mediaSrc("thumb", x.uuid));
const vidLabel = x => x.at != null ? `${x.heard ? "🔊 heard" : "▶"} at ${mmss(x.at)}` : "▶ video";
const tileLabel = x => [x.kind === "video" ? `Open video preview${x.at != null ? ` at ${mmss(x.at)}` : ""}` : "Open photo",
                        photoDate(x), short(x.place), x.caption, ...(x.persons || []).slice(0, 2)].filter(Boolean).join(", ");
function tileHTML(x, i, { badge, caption = true } = {}) {
  return `<figure class="tile" data-i="${i}" data-photo="${esc(x.uuid)}" style="--ar:${clampAr(x.ar)}"${x.kind === "video" ? ` data-v="${esc(x.uuid)}"` : ""}>
    <img loading="lazy" src="${tileSrc(x)}" alt="">
    ${badge ? `<b class="badge">${esc(badge)}</b>` : ""}${x.kind === "video" ? `<span class="vid">${vidLabel(x)}</span>` : ""}
    ${caption ? `<figcaption><span>${esc(photoDate(x, { month:"short", day:"numeric", year:"numeric" }))}</span><span>${esc(short(x.place))}</span></figcaption>` : ""}
    <button type="button" class="tileopen" aria-label="${esc(tileLabel(x))}"></button></figure>`;
}
// Justified rows, like a photo book: each row fills the width and every photo keeps its shape.
const innerW = el => { const c = getComputedStyle(el); return el.clientWidth - parseFloat(c.paddingLeft) - parseFloat(c.paddingRight); };
function justify(el, items, base = 0) {
  const W = innerW(el), gap = 6, h = Math.max(110, Math.min(230, W / 2.8));
  if (!W) return "";
  let html = "", row = [], sum = 0;
  const flush = last => {
    if (!row.length) return;
    const rh = Math.min((W - gap * (row.length - 1)) / sum, last ? h * 1.1 : Infinity);
    const fill = !last || rh < h * 1.1;
    html += `<div class="jrow" style="height:${rh.toFixed(1)}px">` + row.map(([x, i]) =>
      tileHTML(x, i).replace('style="', `style="flex:${fill ? clampAr(x.ar) + " 1 0" : "none"};width:${(clampAr(x.ar) * rh).toFixed(1)}px;`)).join("") + "</div>";
    row = []; sum = 0;
  };
  items.forEach((x, i) => {
    row.push([x, base + i]); sum += clampAr(x.ar);
    if (sum * h + gap * (row.length - 1) >= W) flush(false);
  });
  flush(true);
  return html;
}
// A grid of photos: clicking one opens it big, and the layout redoes itself when the width changes.
function bindGrid(el, results, render = () => justify(el, results)) {
  el._render = render; el.innerHTML = render();
  el.onclick = e => openTile(e, el._list || results);
  if (!el._ro) { let w = el.clientWidth; el._ro = new ResizeObserver(() => { if (el.clientWidth !== w) { w = el.clientWidth; el.innerHTML = el._render(); } }); el._ro.observe(el); }
}
function bindShelf(el, list, badge) {
  el.innerHTML = list.map((x, i) => tileHTML(x, i, { badge: badge?.(x) })).join("");
  el.onclick = e => openTile(e, list);
}
function openTile(e, list) {
  const tile = e.target.closest(".tile");
  if (tile) lightbox(list, +tile.dataset.i, false, tile.querySelector(".tileopen"), e.currentTarget);
}
// Hovering over a video flips through its frames, a preview without the video file (which may be only in iCloud).
const framesOf = {};
const videoFrames = uuid => framesOf[uuid] ??= api("/api/frames", { uuid }).then(r => r.results).catch(() => []);
document.addEventListener("mouseover", async e => {
  const t = e.target.closest?.(".tile[data-v]");
  if (!t || t._flip || !matchMedia("(hover: hover)").matches) return;
  const img = t.querySelector("img"), back = img.src, fs = await videoFrames(t.dataset.v);
  if (!fs.length || !t.matches(":hover")) return;
  let k = 0;
  t._flip = setInterval(() => {
    if (t.isConnected) img.src = mediaSrc("frame", t.dataset.v, fs[k++ % fs.length]);
    else clearInterval(t._flip);
  }, 450);
  t.addEventListener("mouseleave", () => { clearInterval(t._flip); t._flip = 0; img.src = back; }, { once: true });
});
const skeleton = (n, w = 1.3) => Array.from({ length: n }, () => `<div class="tile skel" style="aspect-ratio:${w}"></div>`).join("");

/* ---------- lightbox ---------- */
const LB = { list: [], at: 0, trail: [], simsFor: null, timer: 0, inert: [] };
function lbControlVisible(el) {
  return el?.getClientRects().length && getComputedStyle(el).visibility !== "hidden";
}
function lbKeepFocus(previous) {
  if (!previous || lbControlVisible(previous) || document.querySelector("dialog[open]")) return;
  const alternate = previous === $("lbnext") ? $("lbprev") : previous === $("lbprev") ? $("lbnext") : null;
  (lbControlVisible(alternate) ? alternate : $("lbclose")).focus({preventScroll: true});
}
function lightbox(list, i, keepTrail = false, trigger = document.activeElement, container = null) {
  const x = list[i];
  if (!x) return;
  const viewer = $("lb"), opening = !viewer.classList.contains("on");
  const previous = viewer.contains(document.activeElement) ? document.activeElement : null;
  if (opening) LB.restore = { trigger, container, uuid: x.uuid };
  if (LB.aroundReturn?.results !== list) LB.aroundReturn = null;
  if (!keepTrail) LB.trail = [];
  if (tab === "search" && R.q && !R.like && (list === R.results || list === $("grid")._list)) LB.why = R.q;
  else if (opening || list !== LB.list) LB.why = "";
  LB.list = list; LB.at = i;
  $("lbmore").open = false;
  showViewerExamples();
  $("lbimg").alt = tileLabel(x).replace(/^Open /, "");
  if (x.frame != null) $("lbimg").src = tileSrc(x);  // the moment that matched; the poster is a tap away in the strip
  else { $("lbimg").src = mediaSrc("photo", x.uuid); sharpen($("lbimg"), x.uuid); }
  $("lbbg").style.backgroundImage = `url(${mediaSrc("thumb", x.uuid)})`;
  $("lbdate").textContent = x.undated ? "Date unknown" : photoDate(x);
  $("lbplace").innerHTML = x.place ? `<a href="#${esc(searchHash("", {place: short(x.place)}, new Set()))}">${esc(x.place)}</a>` : "";
  $("lbppl").innerHTML = (x.persons || []).map(p => `<a href="#person/${esc(encodeURIComponent(p))}">${esc(p)}</a>`).join("");
  $("lbaround").textContent = x.kind === "video" ? "Around this video" : "Around this photo";
  $("lbreturn").hidden = !LB.aroundReturn;
  $("lbday").hidden = !!(x.undated || x.approx);
  filmstrip(x);
  $("lbprev").style.visibility = i > 0 ? "" : "hidden"; $("lbnext").style.visibility = i < list.length - 1 ? "" : "hidden";
  $("lbpos").textContent = list.length > 1 ? `${i + 1} of ${list.length}` : "";
  $("lbtrail").innerHTML = LB.trail.map((t, k) =>
    `<button type="button" data-k="${k}" aria-label="${esc(`Go back to ${tileLabel(t).replace(/^Open /, "")}`)}"><img src="${mediaSrc("thumb", t.uuid)}" alt=""></button>`).join("");
  const wq = x.kind === "photo" ? whyQuery() : "";
  lovedShow(x);
  $("lbportrait").hidden = !SERVER.local || SERVER.demo || x.kind !== "photo" || !x.persons?.length;
  $("lbportrait").textContent = "👤 Portrait";
  $("lbwhy").hidden = !wq;
  if (WHY.on && wq) explainPhoto(x, wq); else whyClear();
  viewer.classList.add("on"); lbTop();
  if (opening) {
    $("keys").hidden = true;
    // Leave nested native dialogs available to viewer actions.
    for (const child of appContent.children) {
      if (child === viewer || child.matches("dialog, script") || child.inert) continue;
      child.inert = true; LB.inert.push(child);
    }
    $("lbclose").focus({preventScroll: true});
  } else lbKeepFocus(previous);
  clearTimeout(LB.timer); LB.timer = setTimeout(() => loadSims(x), 220);  // not on every arrow press while flicking through
}
LB.mode = store.get("wander", "like");
async function loadSims(x) {
  const key = x.uuid + LB.mode;
  document.querySelectorAll("#lbmode button").forEach(b => {
    b.classList.toggle("on", b.dataset.w === LB.mode);
    b.setAttribute("aria-pressed", b.dataset.w === LB.mode);
  });
  if (LB.simsFor === key) return;
  if ($("lbsims").contains(document.activeElement)) $("lbmode").querySelector(".on").focus({preventScroll: true});
  LB.simsFor = key; $("lbsims").innerHTML = "";
  if (LB.mode === "day" && x.undated) { $("lbsims").innerHTML = `<span class="status">no date on this one</span>`; return; }
  try {
    const q = LB.mode === "day" ? { after: x.date, before: nextDay(x.date), k: 60 } : { like: x.uuid, k: 16 };
    let r = (await api("/api/search", q)).results;
    if (LB.simsFor !== key) return;
    r = r.filter(s => s.uuid !== x.uuid);
    if (!r.length) { $("lbsims").innerHTML = `<span class="status">nothing else from that day</span>`; return; }
    LB.sims = r;
    $("lbsims").innerHTML = r.map((s, k) =>
      `<button type="button" data-k="${k}" aria-label="${esc(tileLabel(s))}"><img src="${mediaSrc("thumb", s.uuid)}" style="width:${(76 * clampAr(s.ar)).toFixed(0)}px" alt=""></button>`).join("");
  } catch {}
}
// A video's frames under it in the lightbox (phones can't hover): the moment that matched is marked, and tapping a frame shows it.
async function filmstrip(x) {
  const el = $("lbfilm"); el.innerHTML = ""; el.hidden = true;
  if (x.kind !== "video") return;
  const fs = await videoFrames(x.uuid);
  if (LB.list[LB.at] !== x || !fs.length) return;
  el.innerHTML = (x.at != null ? `<span>${vidLabel(x)}</span>` : "") +
    fs.map(t => `<button type="button" data-t="${t}" aria-label="Show frame at ${mmss(t)}" aria-pressed="${t === x.frame}"><img src="${mediaSrc("frame", x.uuid, t)}" alt=""></button>`).join("");
  el.hidden = false; lbTop();
}
// On a phone the info sits above the photo, and names, a filmstrip and the buttons can take several lines.
const lbTop = () => $("lb").style.setProperty("--lbtop", `${$("lbinfo").offsetHeight + 28}px`);
$("lbfilm").onclick = e => {
  const button = e.target.closest("button[data-t]"); if (!button) return;
  $("lbfilm").querySelectorAll("button").forEach(item => item.setAttribute("aria-pressed", item === button));
  $("lbimg").src = button.querySelector("img").src;
};
function lbOff({restoreFocus = true} = {}) {
  const opened = $("lb").classList.contains("on"), restore = LB.restore;
  $("arounddialog").close(); $("memorydialog").close(); LB.aroundReturn = null;
  $("lb").classList.remove("on"); LB.simsFor = null; WHY.on = false; whyClear(); $("lbwho").hidden = true;
  for (const child of LB.inert.splice(0)) child.inert = false;
  if (opened && restoreFocus && restore) {
    const replacement = restore.container?.querySelector(`[data-photo="${CSS.escape(restore.uuid)}"] .tileopen`);
    const trigger = restore.trigger !== document.body && lbControlVisible(restore.trigger) ? restore.trigger : replacement;
    if (lbControlVisible(trigger)) trigger.focus({preventScroll: true});
    if (document.activeElement !== trigger) $("q").focus({preventScroll: true});
  }
  LB.restore = null;
}

/* ---------- family picks: ♡ a photo under your own name (each device remembers who's picking) ---------- */
const picker = () => store.get("who", "");
async function lovedShow(x) {
  const b = $("lbpick"); b.textContent = "♡ Love"; b.classList.remove("on"); b.title = "love this one: the family's picks show on Home and in the photo frame";
  $("lbwho").hidden = true;
  try { lovedSet(x, (await api("/api/loved", { uuid: x.uuid })).results); } catch {}
}
function lovedSet(x, by) {
  if (LB.list[LB.at] !== x) return;
  const b = $("lbpick"), me = by.includes(picker());
  b.classList.toggle("on", me);
  b.textContent = by.length ? `♥ ${by.length > 2 ? `${by.slice(0, 2).join(", ")} +${by.length - 2}` : by.join(", ")}` : "♡ Love";
  b.title = by.length ? `loved by ${by.join(", ")}${me ? " (tap to undo yours)" : ""}` : b.title;
}
async function lovedToggle() {
  const x = LB.list[LB.at];
  if (!picker()) return askWho(lovedToggle);
  try { lovedSet(x, await post("/api/pick", { uuid: x.uuid, who: picker(), on: !$("lbpick").classList.contains("on") })); loadPicks(); }
  catch (e) { $("lbpick").textContent = e.message; }
}
// Who's picking: the names already used, or a new one. Asked once per device (and on Home, "change").
async function askWho(then) {
  const photo = LB.list[LB.at];
  const f = $("lbwho"); f.hidden = false; lbTop();
  LB.whoReturn = $("lbpick");
  let ppl = []; try { ppl = (await api("/api/picks")).results.people.map(p => p.who); } catch {}
  if (f.hidden || photo !== LB.list[LB.at]) return;
  f.innerHTML = `<span>Who's picking?</span>${ppl.map(w => `<button type="button" data-w="${esc(w)}">${esc(w)}</button>`).join("")}
    <input id="lbwhoi" aria-label="Your name" placeholder="${ppl.length ? "or a new name" : "your name"}" maxlength="24" autocomplete="off"><button>OK</button>`;
  const done = w => { w = w.trim(); if (!w) return; store.set("who", w); f.hidden = true; lbTop(); $("lbpick").focus(); then?.(); };
  f.onclick = e => { const w = e.target.dataset?.w; if (w) done(w); };
  f.onsubmit = e => { e.preventDefault(); done($("lbwhoi").value); };
  lbTop(); $("lbwhoi").focus();
}
$("lbpick").onclick = lovedToggle;

/* ---------- use as portrait: this photo stands for someone tagged in it, everywhere (on the Mac) ---------- */
async function portraitSet(x, name) {
  try { await post("/api/portrait", { name, uuid: x.uuid }); } catch (e) { $("lbportrait").textContent = e.message; return; }
  loadPeople.reset(); PV.name = null; shelvesDone = false;  // people's covers show it next time they're drawn
  if (LB.list[LB.at] === x) $("lbportrait").textContent = `✓ ${firstName(name)}'s portrait`;
}
$("lbportrait").onclick = () => {
  const x = LB.list[LB.at], ppl = x.persons || [];
  if (ppl.length === 1) return portraitSet(x, ppl[0]);
  const f = $("lbwho"); f.hidden = false; lbTop();
  LB.whoReturn = $("lbmore").querySelector("summary");
  f.innerHTML = `<span>Whose portrait?</span>${ppl.map(p => `<button type="button" data-w="${esc(p)}">${esc(firstName(p))}</button>`).join("")}`;
  f.onclick = e => { const w = e.target.dataset?.w; if (w) { f.hidden = true; lbTop(); $("lbmore").querySelector("summary").focus(); portraitSet(x, w); } };
  f.onsubmit = e => e.preventDefault();
  lbTop(); f.querySelector("button")?.focus();
};

/* ---------- why: which words of the search the photo fits, what the model sees in it, and where it matched ---------- */
const WHY = { on: false, key: null };
// The words behind the photos in the lightbox, when they came straight from a search (look-alikes have none)
const whyQuery = () => LB.why || "";
function whyClear() {
  WHY.key = null; $("whypanel").hidden = true; $("lbwhy").classList.remove("on");
  const s = $("lbimg").style; s.maskImage = s.webkitMaskImage = "";
}
async function explainPhoto(x, q) {
  const key = x.uuid + "|" + q; if (WHY.key === key) return;
  whyClear(); WHY.key = key; $("lbwhy").classList.add("on");
  const p = $("whypanel"), head = `<div class="wh">Why it matches “${esc(q)}”<button class="ibtn" id="whyx" title="close">✕</button></div>`;
  p.innerHTML = head + `<p class="wnote">looking…</p>`; p.hidden = false;
  let r;
  try { r = (await api("/api/why", { q, uuid: x.uuid })).results; }
  catch (e) { if (WHY.key === key) p.innerHTML = head + `<p class="wnote">${esc(e.message)}</p>`; return; }
  if (WHY.key !== key) return;
  const top = Math.max(1e-6, ...r.words.map(w => Math.abs(w.change)));
  p.innerHTML = head +
    (r.words.length ? `<div class="wsub">How much each word counts</div>` + r.words.map(w =>
      `<div class="wrow ${w.misfit ? "neg" : ""}"><span>${esc(w.word)}</span><i><b style="width:${(Math.abs(w.change) / top * 100).toFixed(0)}%"></b></i><em>${w.misfit ? "doesn’t fit" : ""}</em></div>`).join("") : "") +
    (r.sees.length ? `<div class="wsub">What the model sees</div><div class="wsees">${r.sees.map(s => `<span>${esc(s.toLowerCase())}</span>`).join("")}</div>` : "") +
    `<div class="wsub">Where</div><p class="wnote">${r.whole ? "The whole scene matches, not one part of it." : "Lit where it matches; the rest is dimmed."}</p>`;
  if (!r.whole) whyMask(r.heat);
}
// The heat map as a mask on the photo itself: one pixel per square of the model's grid, stretched smoothly over it
function whyMask(h) {
  const c = document.createElement("canvas"); c.width = h[0].length; c.height = h.length;
  const g = c.getContext("2d"), d = g.createImageData(c.width, c.height);
  h.flat().forEach((v, i) => { d.data[i * 4 + 3] = 255 * (0.3 + 0.7 * v ** 1.5); });
  g.putImageData(d, 0, 0);
  const s = $("lbimg").style;
  s.maskImage = s.webkitMaskImage = `url(${c.toDataURL()})`; s.maskSize = s.webkitMaskSize = "100% 100%";
}
$("lbwhy").onclick = () => { WHY.on = !WHY.on; WHY.on ? explainPhoto(LB.list[LB.at], whyQuery()) : whyClear(); };
$("whypanel").onclick = e => { if (e.target.id === "whyx") $("lbwhy").click(); };
$("lbclose").onclick = lbOff;
$("lbmode").onclick = e => {
  const w = e.target.dataset.w; if (!w || w === LB.mode) return;
  LB.mode = w; store.set("wander", w); loadSims(LB.list[LB.at]);
};
$("lbprev").onclick = () => LB.at > 0 && lightbox(LB.list, LB.at - 1, true);
$("lbnext").onclick = () => LB.at < LB.list.length - 1 && lightbox(LB.list, LB.at + 1, true);
$("lbstage").onclick = e => { if (e.target.id === "lbstage") lbOff(); };
$("lbsims").onclick = e => {  // wander: hop to a look-alike, leaving a trail back
  const k = e.target.closest("button[data-k]")?.dataset.k; if (k == null) return;
  LB.trail.push(LB.list[LB.at]); if (LB.trail.length > 12) LB.trail.shift();
  lightbox(LB.sims, +k, true);
};
$("lbtrail").onclick = e => {
  const k = e.target.closest("button[data-k]")?.dataset.k; if (k == null) return;
  const back = LB.trail[k]; LB.trail = LB.trail.slice(0, +k);
  lightbox([back], 0, true);
};
function lbFollowLink(e) {
  const link = e.target.closest("a[href]");
  if (link?.hash === location.hash && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) {
    e.preventDefault(); route();
  }
}
$("lbppl").onclick = $("lbplace").onclick = lbFollowLink;
$("lbshow").onclick = () => openFrame({ list: LB.list, start: LB.at, title: tab === "search" ? $("rtitle").textContent : "" });
$("lbday").onclick = () => go("home/" + LB.list[LB.at].date.slice(5));
$("lbmath").onclick = () => { setMathBase(LB.list[LB.at]); go("math"); };
$("lbopen").hidden = !SERVER.local || SERVER.demo;  // it opens Photos on the Mac's screen
$("lbopen").onclick = () => post("/api/open", { uuid: LB.list[LB.at].uuid }).catch(e => alert(e.message));
$("lbmoreactions").onclick = e => {
  const action = e.target.closest("button");
  if (!action || document.querySelector("dialog[open]")) return;
  const focused = document.activeElement === action;
  $("lbmore").open = false;
  if (focused) $("lbmore").querySelector("summary").focus();
};
addEventListener("keydown", e => {
  const viewer = $("lb");
  if (!viewer.classList.contains("on") || document.querySelector("dialog[open]") || composingKey(e)) return;
  if (e.key === "Tab") {
    const controls = [...viewer.querySelectorAll("button:not(:disabled), summary, input, a[href]")].filter(lbControlVisible);
    const at = controls.indexOf(document.activeElement);
    if (at < 0 || (e.shiftKey ? at === 0 : at === controls.length - 1)) {
      e.preventDefault(); controls.at(e.shiftKey ? -1 : 0)?.focus();
    }
    return;
  }
  if (e.key === "Escape" && !$("lbwho").hidden && $("lbwho").contains(e.target)) {
    e.preventDefault(); $("lbwho").hidden = true; lbTop(); LB.whoReturn?.focus({preventScroll: true});
    return;
  }
  if (editingKey(e)) return;
  if (e.key === "Escape") {
    if ($("lbmore").open) { $("lbmore").open = false; $("lbmore").querySelector("summary").focus(); }
    else lbOff();
  }
  if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
    e.preventDefault();
    $(e.key === "ArrowRight" ? "lbnext" : "lbprev").click();
  }
});
{ // swipe: sideways to browse, down to close
  let p0 = null;
  $("lbstage").addEventListener("pointerdown", e => { p0 = [e.clientX, e.clientY]; });
  $("lbstage").addEventListener("pointerup", e => {
    if (!p0) return; const dx = e.clientX - p0[0], dy = e.clientY - p0[1]; p0 = null;
    if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy)) (dx < 0 ? $("lbnext") : $("lbprev")).click();
    else if (dy > 90) lbOff();
  });
}

/* ---------- photos and videos taken around the open item ---------- */
let aroundRequest;
let aroundList = [];
async function loadAround(window) {
  const x = LB.list[LB.at], dialog = $("arounddialog"), status = $("aroundstatus"), results = $("aroundresults");
  const request = {}; aroundRequest = request;
  aroundList = [];
  results.replaceChildren();
  for (const button of $("aroundranges").querySelectorAll("button")) {
    button.setAttribute("aria-pressed", button.dataset.window === window);
  }
  status.textContent = "Loading nearby photos and videos…";
  try {
    const { results: nearby } = await api("/api/around", { uuid: x.uuid, window });
    if (!dialog.open || aroundRequest !== request) return;
    if (nearby.status === "undated") {
      $("aroundranges").hidden = true;
      status.textContent = "This item needs a known date to find what was taken around it.";
      return;
    }
    const headings = { before: "Before", same: "At the same time", after: "After" };
    results.innerHTML = Object.entries(headings).map(([side, title]) => {
      const { items, more } = nearby[side];
      if (!items.length) return "";
      const tiles = items.map(item => {
        const date = photoDate(item, { month: "short", day: "numeric", year: "numeric" });
        const time = item.taken.slice(11, 16), kind = item.kind === "video" ? "Video" : "Photo";
        const index = aroundList.push(item) - 1;
        return `<button type="button" data-neighbor="${index}" aria-label="${kind}, ${esc(date)} ${esc(time)}">
          <img src="${tileSrc(item)}" alt="" loading="lazy">
          <span>${item.kind === "video" ? "▶ " : ""}${esc(date)} ${esc(time)}</span>
        </button>`;
      }).join("");
      return `<div><h3>${title}</h3><div class="aroundtiles">${tiles}</div>
        ${more ? '<p class="status">Showing the closest 24.</p>' : ""}</div>`;
    }).join("");
    status.textContent = aroundList.length ? `${aroundList.length} nearby ${aroundList.length === 1 ? "item" : "items"}`
      : "No other photos or videos in this time range.";
  } catch (e) {
    if (dialog.open && aroundRequest === request) status.textContent = e.message;
  }
}
$("lbaround").onclick = () => {
  $("aroundtitle").textContent = $("lbaround").textContent;
  $("arounddate").textContent = $("lbdate").textContent;
  $("aroundranges").hidden = false;
  $("keepdayopen").hidden = !SERVER.local || LB.list[LB.at]?.kind !== "photo";
  $("arounddialog").showModal();
  loadAround("2h");
};
$("aroundranges").onclick = e => {
  const window = e.target.dataset.window;
  if (window) loadAround(window);
};
$("aroundresults").onclick = e => {
  const index = e.target.closest("[data-neighbor]")?.dataset.neighbor;
  if (index == null) return;
  LB.aroundReturn = { ...(LB.aroundReturn || { list: LB.list, at: LB.at, trail: [...LB.trail] }), results: aroundList };
  $("arounddialog").close();
  lightbox(aroundList, Number(index));
  $("lbreturn").focus({ preventScroll: true });
};
$("lbreturn").onclick = () => {
  const original = LB.aroundReturn;
  LB.trail = original.trail;
  lightbox(original.list, original.at, true);
  $("lbaround").focus({ preventScroll: true });
};

/* ---------- indexing: how far a first index has got, while `serve` runs it (watch.py) ---------- */
// The server reports index progress, source verification and the published generation independently.
const IX = { timer: 0, request: 0, stage: null, generation: SERVER.generation || 0, photos: null };
const IX_EMPTY = ["empty", "blocked", "starting"];
async function visibleFrom(ids) {
  const visible = new Set();
  const unique = [...new Set(ids)];
  for (let i = 0; i < unique.length; i += 100) {
    const r = (await api("/api/visible", { uuids: unique.slice(i, i + 100).join(",") })).results;
    r.forEach(u => visible.add(u));
  }
  return visible;
}
async function refreshExistingMedia(container, generation) {
  const media = [...container.querySelectorAll("img[src], img[data-library-src]")].flatMap(img => {
    const url = new URL(img.getAttribute("src") || img.dataset.librarySrc, location.origin);
    const match = url.pathname.match(/^\/(?:thumb|photo|frame|face)\/([0-9A-F-]{36})(?:\/|\.jpg$)/i);
    if (url.origin !== location.origin || !match) return [];
    url.searchParams.delete("generation");
    return [{ img, uuid: match[1], source: url.pathname + url.search }];
  });
  if (!media.length) return;
  const visible = await visibleFrom(media.map(x => x.uuid));
  if (generation !== IX.generation) return;
  for (const {img, uuid, source} of media) {
    img.dataset.librarySrc = source;
    if (visible.has(uuid)) img.src = assetUrl(source);
    else { img.removeAttribute("src"); img.alt = "Photo unavailable"; }
  }
}
async function refreshViewer(generation) {
  if (!$("lb").classList.contains("on")) return;
  const list = LB.list, current = list[LB.at];
  const visible = await visibleFrom(list.map(x => x.uuid));
  if (generation !== IX.generation || list !== LB.list || current !== LB.list[LB.at] || !$("lb").classList.contains("on")) return;
  if (!visible.has(current.uuid)) {
    lbOff(); $("lbimg").removeAttribute("src"); $("lbbg").style.backgroundImage = "";
    return;
  }
  LB.list = list.filter(x => visible.has(x.uuid));
  const previous = $("lb").contains(document.activeElement) ? document.activeElement : null;
  LB.at = LB.list.indexOf(current);
  showViewerExamples();
  LB.trail = []; LB.aroundReturn = null;
  WHY.on = false; whyClear();
  $("lbtrail").replaceChildren(); $("lbreturn").hidden = true;
  $("lbprev").style.visibility = LB.at > 0 ? "" : "hidden";
  $("lbnext").style.visibility = LB.at < LB.list.length - 1 ? "" : "hidden";
  $("lbpos").textContent = LB.list.length > 1 ? `${LB.at + 1} of ${LB.list.length}` : "";
  $("lbimg").src = assetUrl(mediaSrc("photo", current.uuid));
  $("lbbg").style.backgroundImage = `url(${assetUrl(mediaSrc("thumb", current.uuid))})`;
  if ($("arounddialog").open) refreshExistingMedia($("arounddialog"), generation).catch(() => {});
  LB.simsFor = null; loadSims(current); filmstrip(current);
  lbKeepFocus(previous);
}
function refreshLibrary() {
  const generation = IX.generation;
  invalidateHome(); loadPeople.reset(); loadStories.reset(); loadOverview.reset(); loadCollage.reset();
  PV.name = null; Object.keys(framesOf).forEach(u => delete framesOf[u]);
  if ($("sugg").classList.contains("on")) loadOverview().then(() => { if ($("sugg").classList.contains("on")) suggest(); }, closeSugg);
  else Object.assign(OV, { people: [], places: [], years: [], stories: [] });
  if (frameOn()) refreshFrame(generation).catch(() => {});
  refreshViewer(generation).catch(() => {});
  if (modelStage !== "ready") return;
  if (["home", "search", "person", "stories", "albums"].includes(tab)) {
    Promise.resolve(views[tab](routeArg, {refresh: true})).catch(() => {});
  } else if (tab && $(tab)) {
    refreshExistingMedia($(tab), generation).catch(() => {});
    if (tab === "edit") refreshExistingMedia($("edpick"), generation).catch(() => {});
  }
}
async function indexing() {
  clearTimeout(IX.timer);
  const request = ++IX.request;
  let r;
  try {
    r = (await api("/api/indexing")).results;
    if (!r?.stage || !r.video || !Number.isFinite(r.photos)) throw new Error("Invalid index status.");
  } catch {
    if (request !== IX.request) return;
    if (appAccess) return appAccess.deny(0);
    IX.timer = setTimeout(indexing, 15000); return;
  }
  if (request !== IX.request) return;
  if (r.guest_paused) return appAccess?.deny("paused");
  const st = r.stage, said = r.error ? ` It said: <code>${esc(r.error)}</code>` : "";
  document.body.classList.toggle("noindex", IX_EMPTY.includes(st));
  const stale = r.source?.state !== "verified";
  $("indexing").hidden = st === "ready" && !stale;
  $("indexing").querySelector(".ixbar").hidden = st === "ready";
  $("indexing").classList.toggle("wait", st === "starting");
  const of = r.library ? ` of ${r.library.toLocaleString()}` : "", n = r.photos.toLocaleString();
  if (st === "starting")
    [$("ixhead").textContent, $("ixsub").textContent] = ["Getting ready to index your library.",
      "Photos appear here as they're read, newest first."];
  else if (st === "first")
    [$("ixhead").textContent, $("ixsub").textContent] = [`Indexing your library: ${n}${of} photos so far, newest first.`,
      "Search works on those already, and the rest join as they're read. Later, they're redone at full quality, in the background."];
  else if (st === "partial")
    [$("ixhead").textContent, $("ixsub").innerHTML] = [`${n}${of} photos indexed so far.`,
      "The first index stopped part way. It carries on by itself within a minute, and search works on these already." + said];
  else if (st === "blocked") {
    $("ixhead").textContent = "Couldn't index your library.";
    $("ixsub").innerHTML = (r.hint === "access" ? "photosearch can't read the Photos library yet. Give the app you run it from (Terminal, say) "
      + "Full Disk Access, in System Settings → Privacy &amp; Security → Full Disk Access. It tries again within a minute. " : "") + said.trim();
  } else if (st === "empty")
    [$("ixhead").textContent, $("ixsub").innerHTML] = ["Nothing is indexed yet.",
      "Run <code>photosearch index</code> in a terminal, or start <code>photosearch serve</code> without <code>--no-index</code>, and it indexes the library itself."];
  else if (stale) {
    const state = r.source?.state;
    const checked = r.source?.last_checked ? `Last checked ${new Date(r.source.last_checked).toLocaleString()}. ` : "";
    $("ixhead").textContent = state === "pending" ? "The library has changed." : state === "unavailable"
      ? inPhotos("Can’t reach Photos.", "Can’t reach the photo folder.") : "The source library hasn’t been verified.";
    $("ixsub").textContent = checked + "Search uses the current index. "
      + (r.lan_policy === "pause" ? "Guest access is paused until the index is verified." : r.lan_policy === "serve"
        ? "Guest access uses the current index." : "Run photosearch index when the source is available.");
  }
  $("ixfill").style.width = r.library ? `${Math.min(100, 100 * r.photos / r.library)}%` : "0";
  const changed = IX.generation !== r.generation || (IX.photos !== null && IX.photos !== r.photos);
  Object.assign(IX, { generation: r.generation, photos: r.photos, stage: st });
  if (changed) refreshLibrary();
  const v = r.video;
  const videoMessage = v.stage === "reading"
    ? `Reading local videos for sound and later frames. ${v.read.toLocaleString()} of ${v.total.toLocaleString()} videos read.`
    : v.stage === "missing-ffmpeg" && SERVER.local
      ? "Install ffmpeg (brew install ffmpeg) on this Mac to search the remaining videos by sound and later frames."
      : "";
  $("videostatus").hidden = !videoMessage;
  $("videostatus").textContent = videoMessage;
  IX.timer = setTimeout(indexing, st === "ready" && v.stage !== "reading" ? 30000 : 5000);
}

let startupTimer;
function showStartup(s) {
  const wasReady = modelStage === "ready";
  modelStage = s.stage;
  $("startup").hidden = modelStage === "ready";
  $("startretry").hidden = modelStage !== "failed" || !SERVER.local;
  $("starthead").textContent = {
    loading: "Loading the search model.",
    labels: "Preparing search labels.",
    failed: "Search couldn't start.",
  }[modelStage] || "Getting search ready.";
  $("startdetail").textContent = s.error ? s.error + (SERVER.local ? "" : " Retry on the Mac running Photosearch.")
    : modelStage === "loading" ? "The first run downloads about 1.5 GB." : "";
  if (modelStage === "ready" && !wasReady) {
    const draft = $("q").value;
    route();
    if (document.activeElement === $("q") && draft) $("q").value = draft;
    indexing();
  }
}
async function pollStartup() {
  try { showStartup((await api("/api/startup")).results); } catch {}
  if (modelStage !== "ready") startupTimer = setTimeout(pollStartup, 2000);
}
$("startretry").onclick = async () => {
  clearTimeout(startupTimer);
  $("startretry").disabled = true;
  try { showStartup(await post("/api/startup", {})); }
  catch (e) { $("startdetail").textContent = e.message; }
  finally { $("startretry").disabled = false; }
  if (modelStage !== "ready") startupTimer = setTimeout(pollStartup, 1000);
};
function startPage() {
  const start = () => {
    startRouting();
    showStartup(SERVER.startup);
    indexing();
    if (modelStage !== "ready") startupTimer = setTimeout(pollStartup, 1000);
  };
  if (SERVER.local) return start();
  let started = false, hiddenHash, hiddenStage, resumeFrame;
  appAccess = watchGuestAccess({
    proof: SERVER.guest_view, view: appContent, status: $("guest-status"),
    onShow() {
      if (!started) { started = true; start(); }
      else if (location.hash !== hiddenHash || modelStage !== hiddenStage) route();
      if (resumeFrame && frameOn()) framePause(false);
    },
    onHide() {
      hiddenHash = location.hash;
      hiddenStage = modelStage;
      routeTransition?.skipTransition();
      appContent.querySelectorAll("dialog[open]").forEach(dialog => dialog.close());
      resumeFrame = frameOn() && !FR.paused;
      if (frameOn()) framePause(true, false);
    },
    onRevoke() {
      clearTimeout(IX.timer); IX.request++;
      clearTimeout(startupTimer); clearTimeout(LB.timer);
      try {
        leave[tab]?.(); lbOff({restoreFocus: false}); frameOff();
      } finally {
        appContent.replaceChildren();
        appContent.remove();
        document.title = "Photosearch";
        history.replaceState(null, "", "/");
      }
    },
  });
}
