// Smart albums, and tidying up near-duplicates.
// Plain scripts sharing one global scope, loaded in order by index.html; no build step.

/* ---------- smart albums: a search that keeps itself up to date, taught by taking photos out ---------- */
const AL = { a: null, ranked: [], pinnedExtra: [], n: null, scored: true, timer: 0, isNew: false,
             del: false, pending: false, request: 0, preview: null };
const albumSummary = a => [a.q ? `“${esc(a.q)}”` : "", ...Object.entries(a.filters || {}).filter(([, v]) => v).map(([k, v]) => esc(CHIP[k] ? CHIP[k](v) : v))].filter(Boolean).join(" · ");
const albumItemCount = n => `${n.toLocaleString()} ${n === 1 ? "item" : "items"}`;
views.albums = async () => {
  $("albumgrid").innerHTML = skeleton(4, .75);
  try {
    const r = (await api("/api/albums")).results;
    $("albumgrid").innerHTML = r.map(x => `<a class="poster" href="#album/${urlSegment(x.id)}">
        ${x.cover ? `<img loading="lazy" src="${mediaSrc("thumb", x.cover)}" alt="">` : ""}
        ${x.new ? `<span class="by">+${x.new} new since copied to ${inPhotos("Photos", "a folder")}</span>` : ""}
        <div class="pt"><h3>${esc(x.name)}</h3><small>${albumItemCount(x.n)}${SERVER.local ? ` · ${albumSummary(x)}` : ""}</small></div></a>`).join("")
      + (SERVER.local ? `<a class="poster newalb" href="#album/new"><span>＋</span><div class="pt"><h3>New album</h3><small>from any search, person or place</small></div></a>` : "");
  } catch (e) { $("albumgrid").innerHTML = `<p class="status">${esc(e.message)}</p>`; }
  if (!SERVER.local) return;
  api("/api/dupes", { limit: 3 }).then(r => {
    const d = r.results;
    $("tidyn").textContent = `${d.total.toLocaleString()} groups · ${d.extra.toLocaleString()} extra photos`;
    $("tidyart").innerHTML = d.groups.flatMap(g => g.photos.slice(0, 1)).map(p => `<img src="${mediaSrc("thumb", p.uuid)}" alt="">`).join("");
  }).catch(() => {});
  api("/api/clutter").then(r => {
    const ks = r.results.kinds.filter(k => k.n);
    $("clutn").textContent = ks.length ? ks.map(k => `${k.n.toLocaleString()} ${k.few}`).join(" · ") : "none found";
    $("clutart").innerHTML = ks.filter(k => k.kind !== "ids").map(k => k.covers[0]).slice(0, 3).map(u => `<img src="${mediaSrc("thumb", u)}" alt="">`).join("");
  }).catch(() => {});
};
views.album = async arg => {
  const [id, ps] = (arg || "").split("?");
  if (!SERVER.local) return viewSharedAlbum(id);
  const request = ++AL.request;
  clearTimeout(AL.timer); AL.timer = 0; AL.del = false; $("albdel").textContent = "Delete album";
  $("albguest").hidden = true;
  AL.n = null;
  if (id === "new") {  // from a search: its words and filters
    const p = new URLSearchParams(ps || ""), q = p.get("q") || "";
    const filters = Object.fromEntries(FIELDS.filter(k => k !== "exclude" && p.get(k)).map(k => [k, p.get(k)]));
    AL.a = { name: q ? q[0].toUpperCase() + q.slice(1) : filters.person || filters.place || "", q, exclude: p.get("exclude") || "", filters, pinned: [], removed: [] };
    AL.isNew = true;
  } else {
    try {
      const r = (await api("/api/album", { id })).results;
      if (request !== AL.request || tab !== "album") return;
      AL.a = r.album;
    } catch (e) { $("albstatus").textContent = e.message; return; }
    AL.isNew = false;
  }
  $("albname").value = AL.a.name; $("albq").value = AL.a.q || "";
  const filters = Object.entries(AL.a.filters || {});
  const exclusions = Array.isArray(AL.a.exclude) ? AL.a.exclude.join(", ") : AL.a.exclude;
  if (exclusions) filters.push(["exclude", exclusions]);
  $("albchips").innerHTML = filters.map(([k, v]) => `<span class="fchip">${esc(CHIP[k] ? CHIP[k](v) : v)}</span>`).join("");
  $("albdel").hidden = AL.isNew; $("albphotos").hidden = AL.isNew || !SERVER.local;
  $("albshare").hidden = AL.isNew || !SERVER.local;
  $("albstatus").textContent = AL.isNew ? "" : "changes save as you go";
  albumRefresh(true);
};
async function viewSharedAlbum(id) {
  const request = ++AL.request;
  const grid = $("albgrid"), title = $("albtitle"), count = $("albcount"), show = $("albshow");
  grid._list = []; bindGrid(grid, [], () => skeleton(4));
  title.hidden = show.hidden = true;
  count.textContent = $("albstatus").textContent = "";
  try {
    const { album, photos } = (await api("/api/album", { id })).results;
    if (request !== AL.request || tab !== "album") return;
    title.textContent = album.name; title.hidden = false;
    count.textContent = albumItemCount(photos.length);
    grid._list = photos; bindGrid(grid, photos);
    show.hidden = !photos.length;
    show.onclick = () => openFrame({ list: photos, title: album.name });
  } catch (e) {
    if (request !== AL.request || tab !== "album") return;
    bindGrid(grid, []);
    $("albstatus").textContent = e.message;
  }
}
async function albumRefresh(first = false) {
  const a = AL.a;
  const request = ++AL.request;
  if (!a.q && !Object.values(a.filters || {}).some(Boolean) && !a.pinned.length) {
    $("albgrid").innerHTML = `<p class="status">Type what the album is of, e.g. “kids at the beach”.</p>`;
    $("albmiss").hidden = true; $("albcut").hidden = true; $("albcount").textContent = "";
    $("albsave").hidden = !AL.isNew; $("albsave").disabled = false; $("albsave").textContent = "Create album";
    return;
  }
  $("albcount").textContent = "…";
  let r;
  try { r = await post("/api/album_preview", a); }
  catch (e) { if (request === AL.request) $("albstatus").textContent = e.message; return; }
  if (request !== AL.request || tab !== "album") return;
  AL.preview = r;
  AL.ranked = r.ranked; AL.pinnedExtra = r.pinned; AL.scored = r.scored;
  if (first) AL.pending = !AL.isNew && r.scored && a.threshold == null;
  if (AL.n == null && r.scored && a.threshold == null) AL.n = r.suggested || null;
  if (AL.n != null) AL.n = Math.min(AL.n, r.ranked.length) || null;
  const savedN = r.ranked.filter(x => a.threshold != null && x.score >= a.threshold).length;
  $("albcut").hidden = !AL.scored || !r.ranked.length;
  Object.assign($("albn"), { min: 1, max: r.ranked.length, value: AL.n ?? (savedN || r.suggested) });
  $("albsave").hidden = !AL.isNew && !AL.pending;
  $("albsave").disabled = AL.pending && !r.ranked.length;
  $("albsave").textContent = AL.pending ? "Save reviewed matches" : "Create album";
  albumRender();
}
function albumMembers() {
  const threshold = AL.n == null ? AL.a.threshold : AL.ranked[AL.n - 1]?.score;
  const top = AL.scored ? AL.ranked.filter(x => threshold != null && x.score >= threshold) : AL.ranked;
  const have = new Set(top.map(x => x.uuid));
  return [...top, ...AL.ranked.filter(x => x.pinned && !have.has(x.uuid)), ...AL.pinnedExtra];
}
function albumRender() {
  const a = AL.a, members = albumMembers(), inSet = new Set(members.map(x => x.uuid));
  const miss = AL.scored ? AL.ranked.filter(x => !inSet.has(x.uuid)).slice(0, 36) : [];
  const proposed = AL.ranked[AL.n - 1]?.members;
  const total = AL.pending ? AL.preview.pinned_total : proposed ?? AL.preview.n;
  $("albcount").textContent = albumItemCount(total) + (AL.pending ? ` · ${albumItemCount(proposed ?? total)} after review`
    : total > members.length ? ` · ${albumItemCount(members.length)} shown` : "");
  $("albtaught").textContent = a.removed.length || a.pinned.length
    ? `taught by ${[a.removed.length && `${a.removed.length} taken out`, a.pinned.length && `${a.pinned.length} always in`].filter(Boolean).join(", ")}` : "";
  const acts = (x, inAlbum) => `<div class="tacts">${inAlbum ? `<button data-a="out" title="not this one: take it out, and find fewer like it">✕</button>` : ""}
    <button data-a="pin" class="${x.pinned ? "on" : ""}" title="${x.pinned ? "always in (tap to undo)" : "always keep this one in"}">${x.pinned ? "★" : inAlbum ? "☆" : "＋"}</button></div>`;
  const grid = (el, list, inAlbum) => {
    el._list = list;
    bindGrid(el, list, () => justify(el, list));
    el.querySelectorAll(".tile").forEach(t => t.insertAdjacentHTML("beforeend", acts(list[+t.dataset.i], inAlbum)));
    el.onclick = e => {
      const b = e.target.closest(".tacts button"), t = e.target.closest(".tile"); if (!t) return;
      const x = list[+t.dataset.i];
      if (!b) return lightbox(list, +t.dataset.i);
      if (b.dataset.a === "out") { a.removed.push(x.uuid); a.pinned = a.pinned.filter(u => u !== x.uuid); }
      else a.pinned = a.pinned.includes(x.uuid) ? a.pinned.filter(u => u !== x.uuid) : [...a.pinned, x.uuid];
      albumChanged(true);
    };
    const r = el._render; el._render = () => { const h = r(); setTimeout(() => el.querySelectorAll(".tile").forEach(t => { if (!t.querySelector(".tacts")) t.insertAdjacentHTML("beforeend", acts(list[+t.dataset.i], inAlbum)); })); return h; };
  };
  grid($("albgrid"), members, true);
  $("albmiss").hidden = !miss.length;
  if (miss.length) grid($("albmissgrid"), miss, false);
}
function albumChanged(rerank = false) {
  if (rerank) {
    if (AL.n == null && AL.scored && AL.a.threshold != null) {
      AL.n = AL.ranked.filter(x => x.score >= AL.a.threshold).length || null;
    }
    albumRefresh();
  } else albumRender();
  if (AL.isNew) return;
  $("albstatus").textContent = "saving…"; clearTimeout(AL.timer);
  AL.timer = setTimeout(albumSave, 800);
}
async function albumSave(confirmMatches = false) {
  clearTimeout(AL.timer); AL.timer = 0;
  const a = AL.a;
  try {
    const r = await post("/api/album", { ...a, name: $("albname").value.trim(), q: $("albq").value.trim(),
      n: AL.scored && (!AL.pending || confirmMatches) ? AL.n : undefined, confirm_matches: confirmMatches });
    if (AL.a !== a) return false;
    a.id = r.id; a.collection_id = r.collection_id;
    a.threshold = r.threshold;
    if (AL.isNew) { AL.isNew = false; location.replace("#album/" + r.id); }
    else {
      if (AL.preview) AL.preview.n = r.n;
      AL.pending = AL.scored && r.threshold == null;
      if (!AL.pending) AL.n = null;
      $("albsave").hidden = !AL.pending;
      $("albstatus").textContent = `saved ✓ · ${albumItemCount(r.n)}`;
      if (AL.preview) albumRender();
      if (!$("albguest").hidden) albumGuestPreview(AL.guestView);
    }
    return true;
  } catch (e) {
    if (AL.a === a) $("albstatus").textContent = "not saved: " + e.message;
    return false;
  }
}

async function albumGuestPreview(view, append = false) {
  const a = AL.a;
  const request = AL.guestRequest = (AL.guestRequest || 0) + 1;
  const offset = append ? AL.guestPhotos.length : 0;
  AL.guestView = view;
  const status = $("albgueststatus"), more = $("albguestmore");
  status.textContent = "Loading guest preview…";
  more.hidden = true;
  try {
    const {results: r} = await api("/api/album_share_preview", {id: a.id, view, offset});
    if (request !== AL.guestRequest || AL.a !== a || $("albguest").hidden) return;
    AL.guestPhotos = [...(append ? AL.guestPhotos : []), ...r.items];
    const mode = r.mode === "fixed" ? "Fixed selection" : r.mode === "live" ? "Includes new matches" : "No active share for this album";
    status.textContent = r.totals[view] ? mode : mode + " · No items in this view";
    const labels = { candidate: "Proposed selection", current: "Currently shared", added: "Would add", removed: "Would remove" };
    const views = r.mode === "fixed" ? Object.keys(labels) : r.mode === "live" ? ["candidate", "current"] : ["candidate"];
    $("albguesttabs").innerHTML = views.map(key => `<button class="ghost" data-view="${key}" aria-pressed="${key === view}">${labels[key]} · ${r.totals[key].toLocaleString()}</button>`).join(" ");
    const command = `photosearch serve --lan --share-album ${a.id}${SERVER.lan?.pause_when_stale ? " --pause-lan-when-stale" : ""}`;
    const fixedAction = r.mode === "fixed" ? "To replace the shared selection" : "To start a fixed share";
    $("albguestcommand").innerHTML = `${fixedAction}, restart with <code>${esc(command + (r.mode === "fixed" ? " --refresh-share" : ""))}</code>.
      The fixed selection uses the matches at startup, which can change after this preview.
      To include new matches automatically after reviewing the changes, use <code>${esc(command + " --include-new-matches")}</code>.`;
    bindGrid($("albguestgrid"), AL.guestPhotos);
    more.hidden = !r.more;
  } catch (e) {
    if (request === AL.guestRequest && AL.a === a) status.textContent = e.message;
  }
}

$("albshare").onclick = () => {
  $("albguest").hidden = !$("albguest").hidden;
  if (!$("albguest").hidden) albumGuestPreview("candidate");
};
$("albguesttabs").onclick = e => {
  if (e.target.dataset.view) albumGuestPreview(e.target.dataset.view);
};
$("albguestmore").onclick = () => albumGuestPreview(AL.guestView, true);

$("albn").oninput = () => { AL.n = +$("albn").value; if (AL.pending) albumRender(); else albumChanged(); };
$("albname").oninput = () => { AL.a.name = $("albname").value; if (!AL.isNew) albumChanged(); };
$("albq").onchange = () => { AL.a.q = $("albq").value.trim(); AL.a.threshold = null; AL.n = null; albumChanged(true); };  // new words: start from the default size
$("albsave").onclick = () => { if (!$("albname").value.trim()) { $("albname").focus(); $("albstatus").textContent = "give it a name first"; return; } albumSave(AL.pending); };
$("albshow").onclick = () => {
  const list = albumMembers().filter(x => !AL.pending || x.pinned || AL.pinnedExtra.some(p => p.uuid === x.uuid));
  if (list.length) openFrame({ list, title: AL.a.name });
};
$("albphotos").onclick = async () => {
  const a = AL.a;
  $("albphotos").disabled = true; $("albstatus").textContent = inPhotos("copying into Photos…", "making links…");
  try {
    if (!await albumSave()) return;
    const r = await post("/api/album_photos", { id: a.id, collection_id: a.collection_id });
    if (AL.a === a) $("albstatus").textContent = `${inPhotos("Photos now has", "Photosearch albums has")} “${a.name}”: ${r.added ? `${r.added} added` : "already up to date"} (${r.total} in all)`;
  }
  catch (e) { $("albstatus").textContent = e.message; }
  finally { $("albphotos").disabled = false; }
};
$("albdel").onclick = async () => {  // two taps, no browser dialog
  if (!AL.del) { AL.del = true; $("albdel").textContent = `Tap again to delete (${inPhotos("Photos", "the folder of links")} keeps any copy)`; return; }
  try { await post("/api/album_delete", { id: AL.a.id, collection_id: AL.a.collection_id }); go("albums"); }
  catch (e) { $("albstatus").textContent = e.message; }
};
leave.album = () => { if (AL.timer && !AL.isNew) albumSave(); };  // a new album is saved only by its Save button

/* ---------- tidy up: near-duplicates, the sharpest kept, the rest offered to an album in Photos ---------- */
const CL = { level: store.get("cllevel", "same"), groups: [], total: 0, extra: 0, offset: 0, sending: false };
views.cleanup = () => { CL.offset = 0; CL.groups = []; cleanupLoad(); };
async function cleanupLoad() {
  document.querySelectorAll("#cllevel button").forEach(b => b.classList.toggle("on", b.dataset.l === CL.level));
  if (!CL.offset) { $("clgroups").innerHTML = `<p class="status">finding near-duplicates… (the first time, it checks which shots are sharpest)</p>`; }
  let r;
  try { r = (await api("/api/dupes", { level: CL.level, offset: CL.offset, limit: 24 })).results; }
  catch (e) { $("clgroups").innerHTML = `<p class="status">${esc(e.message)}</p>`; return; }
  if (!CL.offset) $("clgroups").innerHTML = "";
  CL.total = r.total; CL.extra = r.extra; CL.album = r.album;
  CL.groups.push(...r.groups); CL.offset += r.groups.length;
  $("clgroups").insertAdjacentHTML("beforeend", r.groups.map(cleanupGroup).join(""));
  cleanupStats(r.sent);
  $("clmore").innerHTML = CL.offset < CL.total ? `<button class="ghost" id="clmorebtn">Show more</button>` : "";
  if ($("clmorebtn")) $("clmorebtn").onclick = cleanupLoad;
}
function cleanupStats(sent) {
  $("clstats").textContent = CL.total ? `${CL.total.toLocaleString()} groups · ${CL.extra.toLocaleString()} extra photos${sent ? ` · ${sent.toLocaleString()} already in “${CL.album}”` : ""}` : "no near-duplicates found";
  $("clsend").hidden = !SERVER.local || !CL.total;
  $("clsend").textContent = `Send the extras to “${CL.album}”${inPhotos(" in Photos", ", a folder of links")}`; CL.sending = false;
  $("clphone").hidden = SERVER.local;
}
function cleanupGroup(g) {
  const p0 = g.photos[0];
  return `<div class="clg" data-key="${esc(g.key)}">
    <div class="clh"><b>${p0.undated ? "" : longDate(p0.date, { month:"short", day:"numeric", year:"numeric" })}${p0.place ? " · " + esc(short(p0.place)) : ""}</b>
      <small>${g.kind === "copy" ? "the same picture, saved more than once" : `${g.photos.length} shots in a row`}</small><span class="sp"></span>
      <button class="ghost tiny" data-a="nope" title="they're different: stop suggesting this group">Not duplicates</button></div>
    <div class="clrow">${g.photos.map((p, i) => `<figure data-i="${i}" class="${p.uuid === g.keep ? "keep" : ""} ${p.sent ? "sent" : ""}" style="--ar:${clampAr(p.ar)}">
      <img loading="lazy" src="${mediaSrc("thumb", p.uuid)}" alt=""><button class="zoom" data-a="zoom" title="see it big">⤢</button>
      <figcaption>${p.uuid === g.keep ? (p.sent ? `✓ keep · it's in maybe delete: take it out ${inPhotos("in Photos", "of that folder")}` : `✓ keep · ${esc(g.why)}`) : p.sent ? "in maybe delete" : "tap to keep this one"}</figcaption></figure>`).join("")}</div></div>`;
}
$("clgroups").onclick = async e => {
  const card = e.target.closest(".clg"); if (!card) return;
  const g = CL.groups.find(x => x.key === card.dataset.key); if (!g) return;
  const b = e.target.closest("[data-a]"), fig = e.target.closest("figure");
  if (b?.dataset.a === "zoom") return lightbox(g.photos, +fig.dataset.i);
  if (b?.dataset.a === "nope") {
    try { await post("/api/dupes", { action: "nope", key: g.key }); } catch (err) { return; }
    card.remove(); CL.total--; CL.extra -= g.photos.length - 1; cleanupStats(); return;
  }
  if (fig && g.photos[+fig.dataset.i].uuid !== g.keep) {
    const u = g.photos[+fig.dataset.i].uuid;
    try { await post("/api/dupes", { action: "keep", key: g.key, uuid: u }); } catch (err) { return; }
    g.keep = u; g.why = "your pick"; card.outerHTML = cleanupGroup(g);
  }
};
$("cllevel").onclick = e => { const l = e.target.dataset.l; if (!l || l === CL.level) return; CL.level = l; store.set("cllevel", l); views.cleanup(); };
/* ---------- tidy up: clutter, by kind, each offered to its own album in Photos ---------- */
const CU = { kind: store.get("clukind", "screenshots"), photos: [], total: 0, offset: 0, sending: false, kinds: [] };
views.clutter = () => { CU.offset = 0; CU.photos = []; clutterLoad(); };
async function clutterLoad() {
  if (!CU.offset) $("clugrid").innerHTML = `<p class="status">looking…</p>`;
  let r;
  try { r = (await api("/api/clutter", { kind: CU.kind, offset: CU.offset, limit: 60 })).results; }
  catch (e) { $("clugrid").innerHTML = `<p class="status">${esc(e.message)}</p>`; return; }
  CU.kinds = r.kinds; CU.total = r.total;
  $("clukinds").innerHTML = r.kinds.map(k => `<button data-k="${k.kind}" class="${k.kind === CU.kind ? "on" : ""}">${esc(k.name)} <small>${k.n.toLocaleString()}</small></button>`).join("");
  if (!CU.offset) $("clugrid").innerHTML = "";
  const at = CU.photos.length; CU.photos.push(...r.photos); CU.offset += r.photos.length;
  $("clugrid").insertAdjacentHTML("beforeend", r.photos.map((p, i) => `<figure data-i="${at + i}" class="${p.sent ? "sent" : ""}">
    <img loading="lazy" src="${mediaSrc("thumb", p.uuid)}" alt=""><button class="zoom" data-a="zoom" title="see it big">⤢</button>
    <button class="cluno" data-a="not" title="not clutter: stop suggesting it">✕</button>
    ${p.sent ? `<figcaption>in the album</figcaption>` : ""}</figure>`).join(""));
  if (!CU.total) $("clugrid").innerHTML = `<p class="status">None found.</p>`;
  $("clumore").innerHTML = CU.offset < CU.total ? `<button class="ghost" id="clumorebtn">Show more</button>` : "";
  if ($("clumorebtn")) $("clumorebtn").onclick = clutterLoad;
  clutterStats();
}
function clutterStats() {
  const k = CU.kinds.find(x => x.kind === CU.kind); if (!k) return;
  const todo = CU.total - k.sent;
  $("clustats").textContent = `${CU.total.toLocaleString()} photos${k.sent ? ` · ${k.sent.toLocaleString()} already in “${k.album}”` : ""}`;
  $("clusend").hidden = !SERVER.local || !todo; CU.sending = false;
  $("clusend").textContent = `Send ${todo.toLocaleString()} to “${k.album}”${inPhotos(" in Photos", ", a folder of links")}`;
  $("cluphone").hidden = SERVER.local;
}
$("clukinds").onclick = e => { const b = e.target.closest("[data-k]"); if (!b || b.dataset.k === CU.kind) return; CU.kind = b.dataset.k; store.set("clukind", CU.kind); views.clutter(); };
$("clugrid").onclick = async e => {
  const fig = e.target.closest("figure"); if (!fig) return;
  const b = e.target.closest("[data-a]"), p = CU.photos[+fig.dataset.i];
  if (b?.dataset.a === "not") {
    try { await post("/api/clutter", { action: "not", uuid: p.uuid }); } catch (err) { return; }
    fig.remove(); CU.total--; const k = CU.kinds.find(x => x.kind === CU.kind); k.n--; if (p.sent) k.sent--;
    $("clukinds").querySelector(".on small").textContent = k.n.toLocaleString(); clutterStats(); return;
  }
  lightbox(CU.photos, +fig.dataset.i);
};
$("clusend").onclick = async () => {  // two taps, no browser dialog
  const k = CU.kinds.find(x => x.kind === CU.kind);
  if (!CU.sending) { CU.sending = true; $("clusend").textContent = `Tap again: add them to “${k.album}” (nothing gets deleted)`; return; }
  CU.sending = false; $("clusend").disabled = true; $("clustats").textContent = inPhotos("adding them in Photos…", "making links…");
  try { const r = await post("/api/clutter_send", { kind: CU.kind });
        $("clustats").textContent = `Done: ${r.added.toLocaleString()} photos are in “${r.album}”. Look through it in ${inPhotos("Photos", "Finder, in ~/Pictures/Photosearch albums")}.`;
        $("clusend").hidden = true; }
  catch (err) { $("clustats").textContent = err.message; }
  $("clusend").disabled = false;
};

$("clsend").onclick = async () => {  // two taps, no browser dialog
  if (!CL.sending) { CL.sending = true; $("clsend").textContent = `Tap again: add ${CL.extra.toLocaleString()} extras to “${CL.album}” (nothing gets deleted)`; return; }
  CL.sending = false; $("clsend").disabled = true; $("clstats").textContent = inPhotos("adding them in Photos… (a minute or two for thousands)", "making links…");
  try { const r = await post("/api/dupes_send", { level: CL.level });
        $("clstats").textContent = `Done: ${r.added.toLocaleString()} photos are in “${r.album}”. ${inPhotos("Look through it in Photos and delete what you don't want there.", "Look through it in Finder, in ~/Pictures/Photosearch albums: deleting a link there leaves the photo.")}`
          + (r.kept_but_sent ? ` ${r.kept_but_sent.toLocaleString()} groups were left out, so every copy can't end up there: the one you keep is already in “${r.album}”.` : ""); }
  catch (err) { $("clstats").textContent = err.message; }
  $("clsend").disabled = false;
};
