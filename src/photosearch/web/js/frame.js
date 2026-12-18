// Photo frame: a slow, endless slideshow for a spare screen, and what to show in it.
// Plain scripts sharing one global scope, loaded in order by index.html; no build step.

/* ---------- photo frame: a slow, endless slideshow for a spare screen (or of any set of photos) ---------- */
const FR = { list: [], at: -1, timer: 0, ambient: false, paused: false, lock: null, hide: 0, request: 0, slide: 0 };
const FRAME_MS = 9000;
async function openFrame({ list = null, title = "", start = 0, ambient = false, memoryAware = false, refresh = false } = {}) {
  const trigger = refresh ? FR.trigger : tab === "frame" ? null : document.activeElement;
  if (!refresh) lbOff({restoreFocus: false});
  const paused = refresh ? FR.paused : memoryMotion.matches;
  frameOff({keepScreen: refresh});
  FR.memoryAware = memoryAware || !list;
  if (list && !list.length) return showFrameMessage("No photos match this photo frame.", title, trigger, refresh);
  const request = ++FR.request;
  FR.trigger = trigger;
  $("frame").classList.toggle("amb", ambient || !list); $("fpick").hidden = true; FR.picking = false;
  FR.ambient = !list; FR.list = list ? [...list] : []; FR.at = start - 1; FR.title = title;
  framePause(paused, false);
  $("frame").classList.add("on"); $("fslides").innerHTML = "";
  $("fempty").hidden = true;
  $("ftitle").textContent = title || "Photo frame";
  let lock = FR.lock;
  if (!lock) {
    try { lock = await navigator.wakeLock?.request("screen"); } catch {}  // keep the screen on
  }
  if (!frameOn() || request !== FR.request) { lock?.release?.().catch(() => {}); return; }
  FR.lock = lock;
  if (!document.fullscreenElement) document.documentElement.requestFullscreen?.().catch(() => {});
  tick(); frameNext(); frameUI();
  if (!refresh) $("fclose").focus({preventScroll: true});
}
const frameOn = () => $("frame").classList.contains("on");
function closeFrame() {
  if (!frameOn()) return;
  const trigger = FR.trigger;
  frameOff();
  if (tab === "frame") location.hash = lastHash;
  else if (trigger?.isConnected && trigger.getClientRects().length) trigger.focus({preventScroll: true});
}
function frameOff({keepScreen = false} = {}) {  // every way out of the frame (✕, Escape, back, another view) ends here
  FR.request++;
  FR.picking = false;
  if (!frameOn()) return;
  $("frame").classList.remove("on", "message"); clearTimeout(FR.timer); clearInterval(FR.clock);
  FR.timer = 0;
  if (!keepScreen) {
    FR.lock?.release?.().catch(() => {}); FR.lock = null;
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  }
}
function showFrameMessage(message, title = "", trigger = FR.trigger, refresh = false) {
  frameOff({keepScreen: refresh});
  FR.list = []; FR.trigger = trigger; FR.ambient = false;
  $("frame").classList.add("on", "message");
  $("fslides").replaceChildren(); $("fpick").hidden = true;
  $("ftitle").textContent = title || "Photo frame"; $("fpos").textContent = "";
  $("fempty").textContent = message; $("fempty").hidden = false;
  if (!refresh) $("fclose").focus({preventScroll: true});
}
async function frameNext(step = 1) {
  if (!frameOn() || $("frame").classList.contains("message")) return;
  const list = FR.list, request = FR.request, slide = ++FR.slide;
  const generation = IX.generation, epoch = memoryEpoch;
  const current = () => frameOn() && FR.request === request && FR.slide === slide && FR.list === list
    && generation === IX.generation && (!FR.memoryAware || epoch === memoryEpoch);
  clearTimeout(FR.timer);
  FR.timer = 0;
  if (FR.ambient && FR.at + step >= FR.list.length - 2) {  // the frame never runs out: fetch more
    try {
      const { results } = await api("/api/rediscover", { n: 30 });
      if (current()) list.push(...results);
    } catch {}
  }
  if (!current()) return;
  const n = FR.list.length; if (!n) return showFrameMessage("No photos are available for this photo frame.", FR.title);
  FR.at = FR.ambient ? Math.min(n - 1, Math.max(0, FR.at + step)) : (FR.at + step + n) % n;
  const x = FR.list[FR.at];
  const el = document.createElement("div");
  const k = FR.at % 4;
  el.className = "fs"; el.style.cssText = `--kx:${[2, -2, 1.5, -1.5][k]}%;--ky:${[1.5, -1, -1.5, 1][k]}%`;
  el.innerHTML = `<div class="hb" style="background-image:url(${assetUrl(mediaSrc("thumb", x.uuid))})"></div><img alt="" class="${(x.ar || 1) < 1.15 && innerWidth > innerHeight ? "contain" : ""}">`;
  const img = el.querySelector("img");
  img.onload = () => {
    if (!current()) return;
    $("fslides").append(el);
    requestAnimationFrame(() => { el.classList.add("on"); });
    setTimeout(() => {
      if (current()) [...$("fslides").children].slice(0, -1).forEach(o => o.remove());
    }, memoryMotion.matches ? 0 : 1800);
    $("fdate").textContent = x.undated ? "" : longDate(x.date, { month:"long", day:"numeric", year:"numeric" });
    $("fwhere").textContent = [short(x.place), (x.persons || []).slice(0, 3).join(", ")].filter(Boolean).join(" · ");
    $("fby").textContent = x.by?.length ? `♥ ${x.by.join(", ")}` : "";
    $("fpos").textContent = FR.ambient ? "" : `${FR.at + 1} / ${n}`;
    sharpen(img, x.uuid);
  };
  img.src = assetUrl(mediaSrc("photo", x.uuid));
  const nx = FR.list[FR.at + 1]; if (nx) new Image().src = assetUrl(mediaSrc("photo", nx.uuid));
  if (!FR.paused) FR.timer = setTimeout(() => frameNext(), FRAME_MS);
}
async function refreshFrame(generation) {
  if ($("frame").classList.contains("message")) {
    if (tab === "frame") views.frame(routeArg, {refresh: true});
    return;
  }
  const list = FR.list, request = FR.request, epoch = memoryEpoch;
  const visible = await visibleFrom(list.map(x => x.uuid));
  if (generation !== IX.generation || FR.list !== list || !frameOn() || request !== FR.request
      || (FR.memoryAware && epoch !== memoryEpoch)) return;
  const current = FR.list[FR.at];
  FR.list = list.filter(x => visible.has(x.uuid));
  FR.at = Math.max(0, FR.list.indexOf(current));
  $("fslides").replaceChildren();
  if (!FR.list.length && !FR.ambient) return showFrameMessage("No photos match this photo frame.", FR.title);
  frameNext(0);
  if (FR.picking) framePick();
}
function tick() {
  const t = () => { const d = new Date(); $("fclock").textContent = d.toLocaleTimeString(undefined, { hour:"numeric", minute:"2-digit" });
                    $("fday").textContent = d.toLocaleDateString(undefined, { weekday:"long", month:"long", day:"numeric" }); };
  t(); clearInterval(FR.clock); FR.clock = setInterval(t, 10000);
}
function frameUI() {  // the controls show on a touch or mouse move, then fade away
  $("frame").classList.add("ui"); clearTimeout(FR.hide);
  FR.hide = setTimeout(() => { if (!FR.picking) $("frame").classList.remove("ui"); }, 2800);
}
function framePause(p = !FR.paused, schedule = true) {
  FR.paused = p; $("fpp").textContent = p ? "▶" : "❚❚";
  $("fpp").setAttribute("aria-label", p ? "Resume frame" : "Pause frame");
  $("frame").classList.toggle("paused", p);
  clearTimeout(FR.timer);
  FR.timer = !p && schedule ? setTimeout(() => frameNext(), FRAME_MS) : 0;
}
$("frame").addEventListener("pointermove", frameUI);
$("frame").addEventListener("pointerdown", frameUI);
$("fclose").onclick = closeFrame;
$("fsrc").onclick = e => { e.stopPropagation(); framePick(); };
$("fpp").onclick = () => framePause();
$("fprev").onclick = () => frameNext(-1);
$("fnext").onclick = () => frameNext(1);
$("finfo").onclick = () => { const x = FR.list[FR.at]; if (x) { framePause(true); lightbox(FR.list, FR.at); } };
addEventListener("keydown", e => {
  if (!frameOn() || $("lb").classList.contains("on") || editingKey(e) || document.querySelector("dialog[open]")) return;
  if (e.key === "Escape") return FR.picking ? framePickOff() : closeFrame();
  if (FR.picking || $("frame").classList.contains("message")) return;
  if (e.key === " ") { e.preventDefault(); framePause(); }
  if (e.key === "ArrowRight") frameNext(1);
  if (e.key === "ArrowLeft") frameNext(-1);
  frameUI();
});

/* ---------- photo frame: what to show ---------- */
let lastHash = "#home";
const shuffled = a => { a = [...a]; for (let k = a.length - 1; k > 0; k--) { const j = Math.floor(Math.random() * (k + 1)); [a[k], a[j]] = [a[j], a[k]]; } return a; };
views.frame = async (arg, {refresh = false} = {}) => {
  const p = new URLSearchParams((arg || "").replace(/^\?/, "")), at = location.hash;
  const generation = IX.generation, epoch = memoryEpoch;
  const filtered = ["person", "q", "picks", "day"].some(key => p.has(key));
  if (!filtered) return openFrame({ambient: true, refresh});
  if (!refresh) framePause(memoryMotion.matches, false);
  FR.memoryAware = true;
  showFrameMessage("Finding photos…", "", null, refresh);
  const request = FR.request;
  const current = () => request === FR.request && location.hash === at && generation === IX.generation && epoch === memoryEpoch;
  let list = [], title = "";
  try {
    if (p.get("person")) { title = p.get("person"); list = shuffled((await api("/api/search", { person: title, k: 240, memories: 1 })).results); }
    else if (p.get("q")) { title = `“${p.get("q")}”`; list = shuffled((await api("/api/search", { q: p.get("q"), k: 160, memories: 1 })).results); }
    else if (p.get("picks")) {  // the family's picks, everyone's or one person's
      title = p.get("who") ? `${p.get("who")}'s picks` : "Family picks";
      list = shuffled((await api("/api/picks", { who: p.get("who") || "", memories: 1 })).results.photos);
    }
    else if (p.get("day")) { title = "On this day"; list = (await api("/api/today", {})).results.years.flatMap(y => y.photos); }
  } catch (e) {
    if (current()) showFrameMessage(`Couldn’t load this photo frame. ${e.message}`, title, null, refresh);
    return;
  }
  if (current()) openFrame({ list, title, ambient: true, memoryAware: true, refresh });
};
async function framePick() {
  if (!FR.picking) FR.pausedBeforePicking = FR.paused;
  FR.picking = true; frameUI(); framePause(true);
  const request = FR.request, generation = IX.generation, epoch = memoryEpoch;
  const [ppl, fam] = await Promise.all([
    api("/api/people", { memories: 1 }).then(r => r.results).catch(() => []),
    api("/api/picks", { memories: 1 }).then(r => r.results.people).catch(() => []),
  ]);
  if (!FR.picking || !frameOn() || request !== FR.request || generation !== IX.generation || epoch !== memoryEpoch) return;
  $("fpick").innerHTML = `<div class="kick">Show in the frame</div>
    <div class="fopts"><a href="#frame">✨ The best of everything</a><a href="#frame/?day=today">📅 On this day</a>${fam.length ? `<a href="#frame/?picks=1">♥ Family picks</a>` : ""}${fam.length > 1 ? fam.map(f => `<a href="#frame/?picks=1&who=${encodeURIComponent(f.who)}">♥ ${esc(f.who)}'s</a>`).join("") : ""}</div>
    <div class="favs">${ppl.slice(0, 10).map(p => `<a href="#frame/?person=${encodeURIComponent(p.name)}"><img src="${faceSrc(p.cover, p.name)}" alt=""><span>${esc(firstName(p.name))}</span></a>`).join("")}</div>
    <form id="fq"><input id="fqi" placeholder="or anything… e.g. sunsets at the beach"><button>Show</button></form>
    <button class="ibtn" id="fpickx" title="close">✕</button>`;
  $("fpick").hidden = false;
  $("fq").onsubmit = e => { e.preventDefault(); const q = $("fqi").value.trim(); if (q) location.hash = "frame/?q=" + encodeURIComponent(q); };
  $("fpickx").onclick = framePickOff;
  $("fpick").onclick = e => { if (e.target.closest("a")) framePickOff(); };
}
function framePickOff() {
  FR.picking = false; $("fpick").hidden = true; framePause(memoryMotion.matches || FR.pausedBeforePicking); frameUI();
}
function resetFrameMemories() {
  if (tab === "frame") views.frame(routeArg, {refresh: true});
  else if (FR.picking) {
    $("fpick").hidden = true;
    framePick();
  }
}
addEventListener("memorymotion", () => { if (frameOn() && memoryMotion.matches) framePause(true); });
