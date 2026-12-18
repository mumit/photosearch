// Home: on this day as a slow slideshow, then shelves.
// Plain scripts sharing one global scope, loaded in order by index.html; no build step.

/* ---------- home: on this day as a slow slideshow, then shelves ---------- */
const HOME = { day: null, slides: [], at: 0, timer: 0, data: null, paused: null };
const md = d => `${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const shiftDay = (day, n) => { const [m, d] = day.split("-").map(Number); return md(new Date(2000, m - 1, d + n)); };  // 2000: has Feb 29
const dayName = day => { const [m, d] = day.split("-").map(Number); return new Date(2000, m - 1, d).toLocaleDateString(undefined, { month:"long", day:"numeric" }); };
const HERO_MS = 7000;
function invalidateHome() {
  HOME.day = null; HOME.slides = []; clearTimeout(HOME.timer);
  shelvesDone = false; CAL.years = [];
}
views.home = async arg => {
  const routeHash = location.hash, generation = IX.generation, epoch = memoryEpoch;
  const { quiet } = await memoryReady();
  if (tab !== "home" || location.hash !== routeHash || generation !== IX.generation || epoch !== memoryEpoch) return;
  $("homefeatures").hidden = !!quiet;
  if (quiet) return;
  if (HOME.paused === null) HOME.paused = memoryMotion.matches;
  const day = /^\d{2}-\d{2}$/.test(arg) ? arg : md(new Date());
  if (day !== HOME.day) loadHero(day); else heroShow(HOME.at);
  loadShelves(); loadPicks();
};
leave.home = () => clearTimeout(HOME.timer);

function refreshMemoryHome() {
  invalidateHome();
  for (const id of ["hslides", "hago", "hsub", "hdots", "todayshelf", "rediscover", "pickshelf", "peopleshelf",
                    "tripshelf", "yearshelf", "cal", "caltip"]) $(id).replaceChildren();
  $("hphoto").hidden = $("hopen").hidden = $("caltip").hidden = $("hpause").hidden = true;
  CAL.year = null; CAL.by = new Map();
  if (tab === "home") views.home(location.hash.slice(6));
}

async function loadHero(day) {
  const generation = IX.generation, epoch = memoryEpoch;
  const current = () => HOME.day === day && generation === IX.generation && epoch === memoryEpoch && tab === "home";
  HOME.day = day; clearTimeout(HOME.timer);
  const isToday = day === md(new Date());
  $("hday").innerHTML = isToday ? "" : `<a href="#home">back to today</a>`;
  $("hprev").onclick = e => { e.stopPropagation(); go("home/" + shiftDay(day, -1)); };
  $("hnext").onclick = e => { e.stopPropagation(); go("home/" + shiftDay(day, 1)); };
  let r;
  try { r = (await api("/api/today", { day })).results; } catch (e) { if (current()) $("hago").textContent = e.message; return; }
  if (!current()) return;
  // each year's best photo first (the most striking year leading), then the next best of each, and so on
  const byYear = r.years.map(y => y.photos.map(p => ({ ...p, ago: y.ago, year: y.year, trip: y.trip })));
  const per = byYear.map(ps => [...ps].sort((a, b) => b.interest - a.interest)).sort((a, b) => b[0].interest - a[0].interest);
  let slides = [];
  for (let k = 0; per.some(p => p[k]); k++) per.forEach(p => p[k] && slides.push(p[k]));
  const empty = !slides.length;
  if (empty) {
    try { slides = (await api("/api/rediscover", { n: 8 })).results; }
    catch { slides = []; }
  }
  if (!current()) return;
  HOME.empty = empty;
  HOME.slides = slides.slice(0, 16);
  $("hkick").textContent = HOME.empty ? "From your library" : `${isToday ? "On this day" : dayName(day)}${r.window ? " · the week around it" : ""}`;
  $("hslides").innerHTML = HOME.slides.map((x, k) => `<div class="hs" data-k="${k}" style="--kx:${(k % 3 - 1) * 2}%;--ky:${(k % 2 ? -1 : 1) * 1.5}%">
    <div class="hb"></div><img alt="" class="${x.ar < 1.15 && innerWidth > 760 ? "contain" : ""}"></div>`).join("");
  $("hdots").innerHTML = HOME.slides.length > 1 ? HOME.slides.map((_, k) => `<i data-k="${k}"></i>`).join("") : "";
  $("hdots").style.setProperty("--hd", HERO_MS + "ms");
  if (HOME.slides.length) heroShow(0);
  else {
    $("hago").textContent = "Your photos appear here once they’re indexed.";
    $("hsub").textContent = "";
    $("hcount").textContent = "";
    $("hphoto").hidden = $("hopen").hidden = $("hpause").hidden = true;
  }
  // the rest of the day's photos, by year
  const all = byYear.flat();
  $("hmore").hidden = all.length <= 1;
  $("hmoreh").textContent = isToday ? "More from this day" : `More from ${dayName(day)}`;
  $("hmorep").textContent = r.years.length ? `${r.years.length} year${r.years.length > 1 ? "s" : ""}, newest first` : "";
  bindShelf($("todayshelf"), all, x => x.year);
}
function heroShow(k) {
  const n = HOME.slides.length; if (!n) return;
  HOME.at = k = (k + n) % n;
  const x = HOME.slides[k], el = $("hslides").children[k];
  const img = el.querySelector("img");
  if (!img.getAttribute("src")) {
    img.src = assetUrl(mediaSrc("thumb", x.uuid));
    el.querySelector(".hb").style.backgroundImage = `url(${img.src})`;
  }
  [...$("hslides").children].forEach((s, j) => s.classList.toggle("on", j === k));
  [...$("hdots").children].forEach((d, j) => d.classList.toggle("on", j === k));
  $("hcount").textContent = n > 1 ? `${k + 1} / ${n}` : "";
  if (HOME.empty) {
    $("hago").textContent = x.place ? `A day in ${short(x.place)}` : x.undated ? "From the archive" : longDate(x.date);
    $("hsub").textContent = !x.undated && x.place ? longDate(x.date) : "";
  } else {
    $("hago").textContent = ago(x.ago);
    $("hsub").innerHTML = `${longDate(x.date)}${x.place ? " · " + esc(short(x.place)) : ""}`
      + (x.trip ? ` · on the <a href="/review/${x.trip.id}" target="_blank">${esc(x.trip.name)} trip ▶</a>` : "")
      + (x.persons?.length ? `<br>${esc(x.persons.slice(0, 4).join(", "))}` : "");
  }
  clearTimeout(HOME.timer);
  $("hphoto").hidden = false;
  $("hopen").hidden = !!(x.undated || x.approx);
  if (!$("hopen").hidden) $("hopen").href = `#${searchHash("", { after:x.date, before:nextDay(x.date) }, new Set())}`;
  $("hpause").hidden = n < 2;
  $("hpause").textContent = HOME.paused ? "▶" : "❚❚";
  $("hpause").setAttribute("aria-label", HOME.paused ? "Resume memories" : "Pause memories");
  $("hero").classList.toggle("paused", HOME.paused);
  if (n > 1 && tab === "home" && !HOME.paused) HOME.timer = setTimeout(() => heroShow(HOME.at + 1), HERO_MS);
}
$("hdots").onclick = e => { e.stopPropagation(); const k = e.target.dataset.k; if (k != null) heroShow(+k); };
$("hpause").onclick = () => { HOME.paused = !HOME.paused; heroShow(HOME.at); };
$("hphoto").onclick = () => { if (HOME.slides.length) lightbox(HOME.slides, HOME.at); };
$("hero").onclick = e => { if (!e.target.closest("a, button, #hdots")) $("hphoto").click(); };
addEventListener("memorymotion", () => {
  HOME.paused = memoryMotion.matches;
  if (tab === "home" && HOME.slides.length) heroShow(HOME.at);
});

const loadStories = once(async () => (await api("/api/stories")).results);
const ASKS = ["birthday cake with candles", "sunset at the beach", "kids playing in the snow", "dinner with family", "mountains and a lake",
              "a dog", "halloween costumes", "fireworks", "first day of school", "a picnic in the park", "a selfie with friends", "an old photo"];
let shelvesDone = false;
async function loadShelves() {
  if (shelvesDone) return; shelvesDone = true;
  const generation = IX.generation, epoch = memoryEpoch;
  const current = () => generation === IX.generation && epoch === memoryEpoch;
  $("asks").innerHTML = ASKS.map(a => `<a class="pill" href="#${searchHash(a, {}, new Set())}">${esc(a)}</a>`).join("");
  $("rediscover").innerHTML = skeleton(8); $("tripshelf").innerHTML = skeleton(6, .75); $("yearshelf").innerHTML = skeleton(8, 1);
  shuffle();
  api("/api/people", { memories:1 }).then(({ results:p }) => {
    if (!current()) return;
    $("peopleshelf").innerHTML = p.map(x => avatar(x)).join(""); $("peopleshelf").closest(".hsec").hidden = !p.length;
  }).catch(() => {});
  showCal(CAL.year).catch(() => {});
  try {
    const s = (await api("/api/stories", { memories:1 })).results;
    if (!current()) return;
    $("tripshelf").innerHTML = s.filter(x => x.kind === "trip").map(x => poster(x)).join("") || `<p class="status">No trips found yet: they need photos with locations.</p>`;
    $("yearshelf").innerHTML = s.filter(x => x.kind === "year").map(x => poster(x)).join("");
    const n = s.filter(x => x.kind === "year").reduce((a, x) => a + x.photos, 0);
    $("hfoot").textContent = `${n.toLocaleString()} dated photos across ${s.filter(x => x.kind === "year").length} years and ${s.filter(x => x.kind === "trip").length} trips · press / to search from anywhere, ? for all shortcuts`;
  } catch (e) { if (current()) $("tripshelf").innerHTML = `<p class="status">${esc(e.message)}</p>`; }
}
// Family picks: the photos anyone loved (♡ in the big photo view), most loved first
async function loadPicks() {
  const generation = IX.generation, epoch = memoryEpoch;
  let r; try { r = (await api("/api/picks", { memories:1 })).results; } catch { return; }
  if (generation !== IX.generation || epoch !== memoryEpoch) return;
  $("pickbox").hidden = !r.photos.length;
  if (!r.photos.length) { $("pickshelf").replaceChildren(); return; }
  const me = picker();
  $("pickp").innerHTML = `${r.photos.length} photo${r.photos.length > 1 ? "s" : ""} loved by ${r.people.map(p => esc(p.who)).join(", ")}` +
    (me ? ` · picking as ${esc(me)} <a href="" id="pickme">change</a>` : "");
  bindShelf($("pickshelf"), r.photos.slice(0, 40), x => "♥" + (x.by.length > 1 ? " " + x.by.length : ""));
  if ($("pickme")) $("pickme").onclick = e => { e.preventDefault(); store.set("who", ""); loadPicks(); };
}
async function shuffle() {
  const generation = IX.generation, epoch = memoryEpoch;
  const current = () => generation === IX.generation && epoch === memoryEpoch;
  try {
    const r = (await api("/api/rediscover", { n: 24 })).results;
    if (current()) bindShelf($("rediscover"), r, x => x.date.slice(0, 4));
  } catch (e) { if (current()) $("rediscover").innerHTML = `<p class="status">${esc(e.message)}</p>`; }
}
$("shuffle").onclick = shuffle;

const surpriseHistory = [];
$("surprise").onclick = async () => {
  const button = $("surprise"), status = $("surprise-status");
  if (button.hasAttribute("aria-busy") || $("homefeatures").hidden) return;
  const route = routeVersion, generation = IX.generation, epoch = memoryEpoch;
  const current = () => tab === "home" && route === routeVersion && generation === IX.generation && epoch === memoryEpoch
    && !$("homefeatures").hidden && !$("lb").classList.contains("on");
  button.setAttribute("aria-busy", "true");
  button.setAttribute("aria-disabled", "true");
  status.textContent = "Finding a photo…";
  try {
    for (let attempt = 0; attempt < 2; attempt++) {
      const { results: photo } = await api("/api/surprise", { recent: surpriseHistory.join(",") });
      if (!current()) return;
      if (!photo) break;
      const visible = await visibleFrom([photo.uuid]);
      if (!current()) return;
      if (!visible.has(photo.uuid)) continue;
      surpriseHistory.unshift(photo.uuid);
      const repeats = surpriseHistory.indexOf(photo.uuid, 1);
      if (repeats >= 0) surpriseHistory.splice(repeats, 1);
      if (surpriseHistory.length > 12) surpriseHistory.pop();
      status.textContent = "";
      lightbox([photo], 0, false, button);
      return;
    }
    status.textContent = "No older photos to rediscover yet.";
  } catch (e) {
    if (current()) status.textContent = e.message;
  } finally {
    if (status.textContent === "Finding a photo…") status.textContent = "";
    button.removeAttribute("aria-busy");
    button.removeAttribute("aria-disabled");
  }
};
