// Stories, and the story editor.
// Plain scripts sharing one global scope, loaded in order by index.html; no build step.

/* ---------- stories ---------- */
function dateRange(a, b) {
  const d = x => { const [y, m, day] = x.split("-").map(Number); return new Date(y, m - 1, day); };
  const [s, e] = [d(a), d(b)], md = { month:"short", day:"numeric" };
  if (a === b) return s.toLocaleDateString(undefined, { ...md, year:"numeric" });
  if (s.getFullYear() !== e.getFullYear())
    return `${s.toLocaleDateString(undefined, { ...md, year:"numeric" })} – ${e.toLocaleDateString(undefined, { ...md, year:"numeric" })}`;
  const end = s.getMonth() === e.getMonth() ? e.getDate() : e.toLocaleDateString(undefined, md);
  return `${s.toLocaleDateString(undefined, md)}–${end}, ${e.getFullYear()}`;
}
function poster(x, acts = false) {
  const by = x.private ? "Private story" : { agent: `✨ by ${esc(x.agent || "an AI agent")}`, claude: "✨ by Claude", you: "✏️ by you" }[x.made_by];
  const year = x.kind === "year", next = +x.id + 1, id = urlSegment(x.id);
  const days = x.private ? (x.kept_day ? dateRange(x.kept_day, x.kept_day) + " · " : "") : x.kind === "trip" ? dateRange(x.start, x.end) + " · "
    : x.kind === "own" ? (x.start.slice(0, 4) === x.end.slice(0, 4) ? dateRange(x.start, x.end) : `${esc(x.start.slice(0, 4))}–${esc(x.end.slice(0, 4))}`) + " · " : "";
  return `<a class="poster ${year ? "year" : ""}" href="/review/${id}" target="_blank" rel="noopener" title="Play story">
    ${x.cover ? `<img loading="lazy" src="${assetUrl(mediaSrc("thumb", x.cover))}" alt="">` : ""}
    ${by && !year ? `<span class="by">${by}${x.edited ? ", edited" : ""}</span>` : ""}
    ${acts && SERVER.local ? `<span class="pacts">${x.made_by ? `<span data-export="/review/${id}?download=1" title="download, to send to family">⤓</span><span data-export="/book/${id}.pdf" title="a photo book to print (PDF)">📖</span>` : ""}${year ? `<span data-export="/calendar/${next}.pdf?from=${id}" title="a ${next} wall calendar to print (PDF): each month a photo from that month of ${id}">📅</span>` : ""}<span data-go="#edit/${id}" title="edit">✎</span></span>` : ""}
    <div class="pt"><h3>${esc(x.title)}</h3><small>${days}${x.photos.toLocaleString()} photos${by && year ? " · " + by : ""}</small></div>
  </a>`;
}
views.stories = async () => {
  const generation = IX.generation, epoch = memoryEpoch;
  const r = await loadStories.fresh();
  if (generation !== IX.generation || epoch !== memoryEpoch || tab !== "stories") return;
  const own = r.filter(x => x.kind === "own");
  const lead = own.find(x => x.cover) || r.find(x => x.cover);
  $("storylead").hidden = !lead;
  $("storylead").innerHTML = lead ? `<a href="/review/${urlSegment(lead.id)}" target="_blank" rel="noopener">
    <img src="${mediaSrc("thumb", lead.cover)}" alt="">
    <span>▶ Play ${esc(lead.title)}</span></a>` : "";
  $("ownsec").hidden = !own.length;
  $("own").innerHTML = own.map(x => poster(x, true)).join("");
  $("trips").innerHTML = r.filter(x => x.kind === "trip").map(x => poster(x, true)).join("") || `<p class="status">No trips found yet: they need photos with locations.</p>`;
  $("years").innerHTML = r.filter(x => x.kind === "year").map(x => poster(x, true)).join("");
};
loadStories.fresh = async () => (await api("/api/stories")).results;  // edits change titles and authors
// A poster action opens the editor or downloads a file created by an explicit POST.
document.addEventListener("click", async e => {
  const a = e.target.closest(".pacts [data-go], .pacts [data-export]"); if (!a) return;
  e.preventDefault(); e.stopPropagation();
  if (a.dataset.go) { location.hash = a.dataset.go; return; }
  if (a.getAttribute("aria-busy") === "true") return;
  a.setAttribute("aria-busy", "true");
  try {
    const res = await fetch(a.dataset.export, { method: "POST", headers: {"content-type": "application/json"}, body: "{}" });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || "The export could not be made.");
    const filename = res.headers.get("content-disposition")?.match(/filename="([\w.-]+)"/i)?.[1];
    const file = await res.blob(), link = document.createElement("a");
    const url = URL.createObjectURL(file);
    link.href = url;
    link.download = filename || (file.type === "application/pdf" ? "photosearch.pdf" : "photosearch.html");
    document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  } catch (e) { alert(e.message); }
  finally { a.removeAttribute("aria-busy"); }
}, true);

/* ---------- story editor ---------- */
// E.story is the story being edited; every change snapshots it for undo, re-renders, and saves after a pause.
const E = { session: null, undo: [], typed: null, drag: null, pick: null, found: [],
            get story() { return this.session?.story; },
            set story(story) { this.session.story = story; } };
const shortDate = d => { const [y, m, day] = d.split("-").map(Number); return new Date(y, m - 1, day).toLocaleDateString(undefined, { month:"short", day:"numeric" }); };
const firstNames = p => (p.persons || []).slice(0, 3).map(n => n.split(" ")[0]).join(" & ");
const used = () => new Set(E.story.chapters.flatMap(c => c.photos.map(p => p.uuid)));

function storyEntryId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("");
}
function storyContents(s) {
  return { id: s.id, title: s.title, intro: s.intro || "", outro: s.outro || "",
           chapters: s.chapters.map(c => ({ id: c.id, title: c.title, text: c.text || "",
                                           photos: c.photos.map(p => ({ id: p.id, uuid: p.uuid, caption: p.caption || "" })) })) };
}
const storyItems = s => s.chapters.flatMap(c => c.photos);
const storyDraftPrefix = scope => `photosearch-story-draft:${scope}/`;
const sameStoryValue = (a, b) => JSON.stringify(a) === JSON.stringify(b);

function storyStatus(session, message) {
  if (E.session === session) $("edstatus").textContent = message;
}
function rememberStoryDraft(session) {
  try {
    localStorage.setItem(session.key, JSON.stringify({ at: Date.now(), revision: session.revision,
                                                       base: session.base, draft: storyContents(session.story) }));
    return true;
  } catch { return false; }
}
function readStoryDraft(key) {
  try { return JSON.parse(localStorage.getItem(key)); }
  catch { return null; }
}
function forgetStoryDraft(key) {
  try { localStorage.removeItem(key); }
  catch { /* The browser may disable local storage. */ }
}
function showStoryDrafts(session) {
  if (E.session !== session) return;
  const select = $("eddraftlist"), previous = select.value;
  select.replaceChildren();
  try {
    const keys = Object.keys(localStorage).filter(key => key.startsWith(storyDraftPrefix(session.scope)));
    const found = keys.map(key => [key, readStoryDraft(key)])
      .filter(([, d]) => d?.draft?.id === session.id)
      .sort((a, b) => b[1].at - a[1].at);
    for (const [key, d] of found) select.add(new Option(new Date(d.at).toLocaleString(), key));
  } catch { /* The browser may disable local storage. */ }
  if ([...select.options].some(o => o.value === previous)) select.value = previous;
  $("eddrafts").hidden = !select.options.length;
  $("edretry").hidden = !session.error;
  $("edrecoversave").hidden = !session.recovered;
}

views.edit = async id => {
  if (E.session?.id === id) return;
  leaveEdit();
  const session = { id };
  E.session = session;
  E.undo = []; E.typed = null; E.drag = null;
  $("edstatus").textContent = "Loading…"; $("edchapters").innerHTML = "";
  $("edform").disabled = true; $("edplay").removeAttribute("href");
  $("eddrafts").hidden = true;
  $("edretry").hidden = true;
  $("edrecoversave").hidden = true;
  for (const f of ["title", "intro", "outro"]) $("ed" + f).value = "";
  try {
    const story = (await api("/api/story", { id })).results;
    if (E.session !== session) return;
    session.story = story;
    session.base = storyContents(story);
    session.revision = story.revision;
    session.scope = story.draft_scope;
    session.key = storyDraftPrefix(session.scope) + storyEntryId();
  } catch (e) {
    storyStatus(session, e.message);
    if (E.session === session) E.session = null;
    return;
  }
  $("edform").disabled = false;
  renderEdit(); storyStatus(session, "");
  showStoryDrafts(session);
};
function leaveEdit() {
  closePick();
  const session = E.session;
  E.session = null;
  if (session?.pending && !session.blocked && !session.recovered) saveStory(session, true);
}
addEventListener("pagehide", () => {
  if (E.session?.pending && !E.session.blocked && !E.session.recovered) saveStory(E.session, true);
});

function renderEdit() {
  const s = E.story;
  for (const f of ["title", "intro", "outro"]) $("ed" + f).value = s[f] || "";
  $("edplay").href = `/review/${urlSegment(s.id)}`;
  $("edundo").disabled = !E.undo.length;
  $("edchapters").innerHTML = s.chapters.map((c, ci) => `
    <div class="ch" data-ch="${ci}">
      <div class="chhead">
        <input data-f="title" value="${esc(c.title)}" placeholder="Chapter title">
        <button class="ghost tiny" data-a="up" title="move chapter up" ${ci ? "" : "disabled"}>↑</button>
        <button class="ghost tiny" data-a="down" title="move chapter down" ${ci < s.chapters.length - 1 ? "" : "disabled"}>↓</button>
        <button class="ghost tiny" data-a="drop" title="delete chapter and its photos (undo brings it back)">✕</button>
      </div>
      <input data-f="text" value="${esc(c.text || "")}" placeholder="A line for the chapter card (optional)">
      <div class="strip">
        ${c.photos.map((p, i) => `
          <figure draggable="true" data-i="${i}">
            <img src="${mediaSrc("thumb", p.uuid)}" loading="lazy" alt="" draggable="false">
            <div class="tools"><button data-a="left" title="earlier">←</button><span class="sp"></span>
              <button data-a="swap" title="swap for a similar photo">↻</button><button data-a="del" title="remove">✕</button>
              <span class="sp"></span><button data-a="right" title="later">→</button></div>
            <textarea data-f="caption" rows="3" placeholder="caption">${esc(p.caption)}</textarea>
            <small>${shortDate(p.date)}${p.place ? " · " + esc(p.place.split(",")[0]) : ""}</small>
          </figure>`).join("") || `<span class="empty">No photos yet: drag some here, or add them →</span>`}
        <button class="ghost add" data-a="add">+ Add photos</button>
      </div>
    </div>`).join("");
}

function snapshot() {
  E.undo.push(JSON.stringify(E.story));
  if (E.undo.length > 100) E.undo.shift();
}
function changed(rerender = true) {
  if (rerender) renderEdit();
  $("edundo").disabled = !E.undo.length;
  const session = E.session;
  session.pending = true; session.error = false;
  const kept = rememberStoryDraft(session);
  const message = session.blocked ? "This story changed. Review your draft to recover the edits."
    : session.recovered ? "Review your recovered edits, then save them." : "Editing…";
  storyStatus(session, kept ? message : "Browser storage is unavailable. Keep this tab open until saved.");
  clearTimeout(session.timer);
  if (!session.blocked && !session.recovered) session.timer = setTimeout(() => saveStory(session), 700);
}

async function saveStory(session, leaving = false) {
  clearTimeout(session.timer); session.timer = 0;
  if (session.saving || !session.pending || session.blocked || session.recovered) return;
  const draft = storyContents(session.story), base = session.base;
  const ids = new Set(storyItems(draft).map(p => p.id));
  const chapters = new Set(draft.chapters.map(c => c.id));
  const body = { ...draft, revision: session.revision, draft_scope: session.scope,
                 removed_photos: storyItems(base).filter(p => !ids.has(p.id)).map(p => p.id),
                 removed_chapters: base.chapters.filter(c => !chapters.has(c.id)).map(c => c.id) };
  session.saving = true; session.pending = false;
  storyStatus(session, "Saving…");
  try {
    const r = await fetch("/api/story", { method: "POST", headers: { "content-type": "application/json" },
                                          body: JSON.stringify(body), keepalive: leaving });
    const j = await r.json();
    if (!r.ok || j.error) {
      session.blocked = r.status === 409;
      throw new Error(j.error || r.statusText);
    }
    session.revision = j.results.revision;
    session.base = draft;
    if (session.pending) rememberStoryDraft(session);
    else {
      forgetStoryDraft(session.key);
      if (session.recoveredFrom) {
        const { key, data } = session.recoveredFrom;
        if (sameStoryValue(readStoryDraft(key), data)) forgetStoryDraft(key);
        session.recoveredFrom = null;
      }
      storyStatus(session, "saved ✓");
    }
  } catch (e) {
    session.pending = true;
    session.error = !session.blocked;
    clearTimeout(session.timer); session.timer = 0;
    rememberStoryDraft(session);
    storyStatus(session, session.blocked ? "This story changed. Review your draft to recover the edits." : "Couldn’t save. " + e.message);
  } finally {
    session.saving = false;
    showStoryDrafts(session);
    if (session.pending && !session.error && !session.timer && !session.blocked) saveStory(session, leaving || E.session !== session);
  }
}

const storyShape = s => s.chapters.map(c => [c.id, c.photos.map(p => p.id)]);
async function mergeStoryDraft(latest, { base, draft }) {
  const original = storyShape(base), edited = storyShape(draft), current = storyShape(latest);
  if (!sameStoryValue(edited, original) && !sameStoryValue(current, original) && !sameStoryValue(current, edited)) {
    throw new Error("The chapter or photo order changed in both versions.");
  }
  const useDraftOrder = !sameStoryValue(edited, original);
  function mergeFields(fields, before, desired, fresh) {
    const out = { ...fresh };
    for (const field of fields) {
      if (before?.[field] === desired?.[field]) continue;
      if (!fresh || fresh[field] === before?.[field] || fresh[field] === desired?.[field]) out[field] = desired?.[field];
      else throw new Error("The same text changed in both versions.");
    }
    return out;
  }
  async function mergeList(before, desired, fresh, make) {
    const map = rows => new Map(rows.map(x => [x.id, x]));
    const b = map(before), d = map(desired), f = map(fresh);
    for (const item of desired) {
      if (b.has(item.id) && !f.has(item.id) && !sameStoryValue(item, b.get(item.id))) {
        throw new Error("A changed photo or chapter is no longer available.");
      }
    }
    return Promise.all((useDraftOrder ? desired : fresh).map(x => make(x.id, b.get(x.id), d.get(x.id), f.get(x.id))));
  }
  const merged = mergeFields(["title", "intro", "outro"], base, draft, storyContents(latest));
  const photos = new Map(storyItems(latest).map(p => [p.id, p]));
  const basePhotos = new Map(storyItems(base).map(p => [p.id, p]));
  const draftPhotos = new Map(storyItems(draft).map(p => [p.id, p]));
  const latestChapters = new Map(latest.chapters.map(c => [c.id, c]));
  const desiredChapterIds = new Set(draft.chapters.map(c => c.id));
  for (const c of base.chapters) {
    const fresh = latestChapters.get(c.id);
    if (!desiredChapterIds.has(c.id) && fresh && (fresh.title !== c.title || (fresh.text || "") !== c.text)) {
      throw new Error("A chapter you removed was edited in the saved story.");
    }
  }
  for (const [id, p] of basePhotos) {
    if (!draftPhotos.has(id) && photos.has(id) && photos.get(id).caption !== p.caption) {
      throw new Error("A photo you removed was edited in the saved story.");
    }
  }
  async function chapter(id, before, desired, fresh) {
    const c = mergeFields(["title", "text"], before, desired || before, fresh);
    c.id = id;
    const ordered = (useDraftOrder ? desired : fresh).photos;
    c.photos = await Promise.all(ordered.map(async ({ id: itemId }) => {
      const old = basePhotos.get(itemId), changed = draftPhotos.get(itemId) || old;
      const now = photos.get(itemId);
      if (now) return mergeFields(["caption"], old, changed, now);
      const uuid = changed.uuid;
      try {
        const info = (await api("/api/info", { uuid })).results;
        return { ...info, id: itemId, uuid, taken: info.date, caption: changed.caption };
      } catch { throw new Error("A photo in the draft is no longer available."); }
    }));
    return c;
  }
  // A draft that only changes text can be applied over later moves. Missing changed photos
  // cannot be recovered in place, but the draft can still be downloaded.
  if (!useDraftOrder) {
    for (const [id, p] of draftPhotos) {
      if (!photos.has(id) && p.caption !== basePhotos.get(id)?.caption) throw new Error("A photo in the draft is no longer available.");
    }
  }
  const fresh = latest.chapters.map(c => ({ ...c, text: c.text || "" }));
  const result = await mergeList(base.chapters, draft.chapters, fresh, chapter);
  return { ...latest, ...merged, chapters: result };
}

$("edrecover").onclick = async () => {
  const session = E.session, key = $("eddraftlist").value, data = readStoryDraft(key);
  if (!session || !data || session.saving || (session.pending && !session.blocked)) return;
  $("edform").disabled = true;
  try {
    const latest = (await api("/api/story", { id: session.id })).results;
    if (latest.draft_scope !== session.scope) throw new Error("This story was replaced after the draft was made.");
    const merged = await mergeStoryDraft(latest, data);
    if (E.session !== session) return;
    session.story = merged;
    session.revision = latest.revision; session.base = storyContents(latest);
    if (key !== session.key) session.recoveredFrom = { key, data };
    session.blocked = false; session.recovered = true;
    E.undo = [JSON.stringify(latest)]; E.typed = null;
    changed();
  } catch (e) {
    storyStatus(session, `${e.message} Download the draft to keep a copy and reapply its edits manually.`);
  } finally {
    if (E.session === session) { $("edform").disabled = false; showStoryDrafts(session); }
  }
};
$("eddraftdownload").onclick = () => {
  const data = readStoryDraft($("eddraftlist").value);
  if (!data) return;
  const url = URL.createObjectURL(new Blob([JSON.stringify(data.draft, null, 2)], { type: "application/json" }));
  const link = document.createElement("a");
  link.href = url; link.download = `${data.draft.id}-draft.json`; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};
$("eddraftdiscard").onclick = () => {
  const session = E.session, key = $("eddraftlist").value;
  if (!session || (key === session.key && session.saving)) return;
  forgetStoryDraft(key);
  if (key === session.key) {
    E.session = null;
    views.edit(session.id);
  } else showStoryDrafts(session);
};
$("edretry").onclick = () => saveStory(E.session);
$("edrecoversave").onclick = () => {
  E.session.recovered = false;
  $("edrecoversave").hidden = true;
  saveStory(E.session);
};
$("edundo").onclick = () => {
  if (!E.undo.length) return;
  E.story = JSON.parse(E.undo.pop()); E.typed = null; changed();
};
addEventListener("keydown", e => {  // ⌘Z / Ctrl-Z undoes story changes; inside a text box it stays the box's own undo
  if (location.hash.startsWith("#edit/") && (e.metaKey || e.ctrlKey) && e.key === "z" && !e.shiftKey
      && !/INPUT|TEXTAREA/.test(document.activeElement?.tagName)) { e.preventDefault(); $("edundo").click(); }
});

// typing: one undo step per field visit, and no re-render (it would steal the cursor)
$("ed").addEventListener("focusin", e => { if (e.target.dataset.f) E.typed = null; });
$("ed").addEventListener("input", e => {
  const f = e.target.dataset.f; if (!f) return;
  if (E.typed !== e.target) { snapshot(); E.typed = e.target; }
  const ch = e.target.closest(".ch"), fig = e.target.closest("figure");
  const c = ch && E.story.chapters[ch.dataset.ch];
  if (fig) c.photos[fig.dataset.i].caption = e.target.value;
  else if (c) c[f] = e.target.value;
  else E.story[f] = e.target.value;
  changed(false);
});

function movePhoto(from, to) {  // from/to: [chapter, index]; to's index is counted before removing
  const [fc, fi] = from, [tc, ti] = to, src = E.story.chapters[fc].photos, dst = E.story.chapters[tc].photos;
  const [p] = src.splice(fi, 1);
  dst.splice(fc === tc && ti > fi ? ti - 1 : ti, 0, p);
}
$("edchapters").onclick = e => {
  const b = e.target.closest("[data-a]"); if (!b) return;
  const cs = E.story.chapters, ci = +b.closest(".ch").dataset.ch, c = cs[ci];
  const i = b.closest("figure") ? +b.closest("figure").dataset.i : -1;
  const a = b.dataset.a;
  if (a === "add") return openPick("add", ci);
  if (a === "swap") return openPick("swap", ci, i);
  snapshot();
  if (a === "del") c.photos.splice(i, 1);
  if (a === "left") i > 0 ? movePhoto([ci, i], [ci, i - 1]) : ci > 0 && movePhoto([ci, i], [ci - 1, cs[ci - 1].photos.length]);
  if (a === "right") i < c.photos.length - 1 ? movePhoto([ci, i], [ci, i + 2]) : ci < cs.length - 1 && movePhoto([ci, i], [ci + 1, 0]);
  if (a === "up" || a === "down") { const j = a === "up" ? ci - 1 : ci + 1; [cs[ci], cs[j]] = [cs[j], cs[ci]]; }
  if (a === "drop") cs.splice(ci, 1);
  changed();
};
$("edaddch").onclick = () => { snapshot(); E.story.chapters.push({ id: storyEntryId(), title: "New chapter", text: "", photos: [] }); changed(); };

// drag and drop: onto a photo puts it before that photo; onto the rest of a strip puts it at the end
$("edchapters").addEventListener("dragstart", e => {
  const fig = e.target.closest?.("figure"); if (!fig) return;
  E.drag = [+fig.closest(".ch").dataset.ch, +fig.dataset.i];
  e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", "");
  fig.classList.add("drag");
});
$("edchapters").addEventListener("dragend", () => {
  E.drag = null; document.querySelectorAll("#edchapters .drag, #edchapters .over").forEach(x => x.classList.remove("drag", "over"));
});
$("edchapters").addEventListener("dragover", e => {
  if (!E.drag) return;
  const strip = e.target.closest(".strip"); if (!strip) return;
  e.preventDefault();
  const fig = e.target.closest("figure");
  document.querySelectorAll("#edchapters .over").forEach(x => x.classList.remove("over"));
  (fig || strip).classList.add("over");
});
$("edchapters").addEventListener("drop", e => { if (E.drag && e.target.closest(".strip")) { e.preventDefault(); dropOn(e.target); } });
function dropOn(el) {
  const strip = el?.closest?.(".strip"); if (!E.drag || !strip) return;
  const tc = +strip.closest(".ch").dataset.ch, fig = el.closest("figure");
  const to = [tc, fig ? +fig.dataset.i : E.story.chapters[tc].photos.length];
  if (to[0] !== E.drag[0] || (to[1] !== E.drag[1] && to[1] !== E.drag[1] + 1)) { snapshot(); movePhoto(E.drag, to); changed(); }
}
// touch: press and hold a photo to pick it up, drag it, let go to drop it (the same rules as the mouse)
const TD = { timer: 0, on: false, ghost: null, x: 0, y: 0 };
$("edchapters").addEventListener("pointerdown", e => {
  if (e.pointerType === "mouse") return;
  const fig = e.target.closest(".strip figure"); if (!fig || e.target.closest("button, textarea")) return;
  TD.x = e.clientX; TD.y = e.clientY; clearTimeout(TD.timer);
  TD.timer = setTimeout(() => {
    TD.on = true; E.drag = [+fig.closest(".ch").dataset.ch, +fig.dataset.i]; fig.classList.add("drag");
    TD.ghost = fig.querySelector("img").cloneNode(); TD.ghost.className = "tghost"; document.body.append(TD.ghost);
    moveGhost(TD.x, TD.y); navigator.vibrate?.(12);
  }, 380);
});
const moveGhost = (x, y) => { TD.ghost.style.transform = `translate(${x - 50}px, ${y - 50}px) rotate(-4deg)`; };
addEventListener("pointermove", e => {
  if (!TD.on) { if (TD.timer && Math.hypot(e.clientX - TD.x, e.clientY - TD.y) > 8) { clearTimeout(TD.timer); TD.timer = 0; } return; }
  moveGhost(e.clientX, e.clientY);
  const el = document.elementFromPoint(e.clientX, e.clientY);
  document.querySelectorAll("#edchapters .over").forEach(x => x.classList.remove("over"));
  const strip = el?.closest(".strip"); if (strip) (el.closest("figure") || strip).classList.add("over");
  if (e.clientY < 90) scrollBy(0, -14); else if (e.clientY > innerHeight - 90) scrollBy(0, 14);  // to reach other chapters
});
addEventListener("touchmove", e => { if (TD.on) e.preventDefault(); }, { passive: false });  // no scrolling while carrying a photo
function touchDrop(e, drop) {
  clearTimeout(TD.timer); TD.timer = 0; if (!TD.on) return;
  TD.on = false; TD.ghost.remove();
  if (drop) dropOn(document.elementFromPoint(e.clientX, e.clientY));
  E.drag = null; document.querySelectorAll("#edchapters .drag, #edchapters .over").forEach(x => x.classList.remove("drag", "over"));
}
addEventListener("pointerup", e => touchDrop(e, true));
addEventListener("pointercancel", e => touchDrop(e, false));

// the picker: photos from the story's days, to add to a chapter or to swap in
function openPick(mode, ci, i) {
  E.pick = { mode, ci, i };
  const c = E.story.chapters[ci];
  $("pickt").textContent = mode === "swap" ? "Swap for a similar photo" : `Add to “${c.title}”`;
  $("pickq").value = "";
  $("edpick").classList.add("on");
  loadPick(mode === "swap" ? { like: c.photos[i].uuid } : {});
}
function closePick() { $("edpick").classList.remove("on"); E.pick = null; }
$("pickclose").onclick = closePick;
$("pickf").onsubmit = e => {
  e.preventDefault();
  const q = $("pickq").value.trim(), p = E.pick;
  loadPick(q ? { q } : p.mode === "swap" ? { like: E.story.chapters[p.ci].photos[p.i].uuid } : {});
};
async function loadPick(params) {
  const session = E.session, pick = E.pick, request = {};
  pick.request = request;
  const current = () => E.session === session && E.pick === pick && pick.request === request;
  const what = params.q ? `matches for “${params.q}”` : params.like ? "look-alikes" : "photos";
  $("pickstatus").textContent = `finding ${what} ${E.story.kind === "own" ? "in the library" : "from these days"}…`; $("pickgrid").innerHTML = "";
  try {
    const found = (await api("/api/story_photos", { id: session.id, ...params })).results;
    if (current()) { E.found = found; renderPick(what); }
  } catch (e) { if (current()) $("pickstatus").textContent = e.message; }
}
function renderPick(what) {
  const have = used();
  $("pickstatus").textContent = E.found.length ? `${E.found.length} ${what} · dimmed ones are already in the story` : `no ${what}`;
  $("pickgrid").innerHTML = E.found.map((p, k) => `<figure data-k="${k}" class="${have.has(p.uuid) ? "used" : ""}">
    <img src="${mediaSrc("thumb", p.uuid)}" loading="lazy" alt=""><small>${shortDate(p.date)}${p.place ? " · " + esc(p.place.split(",")[0]) : ""}</small></figure>`).join("");
}
$("pickgrid").onclick = e => {
  const fig = e.target.closest("figure"); if (!fig || fig.classList.contains("used") || !E.pick) return;
  const p = E.found[fig.dataset.k], { mode, ci, i } = E.pick, photos = E.story.chapters[ci].photos;
  snapshot();
  if (mode === "swap") {  // keep the caption: a look-alike is usually the same moment
    photos[i] = { ...p, id: storyEntryId(), caption: photos[i].caption };
    closePick();
  } else {  // slot it in by time, and stay open to add more
    const at = photos.findIndex(x => x.taken > p.taken);
    photos.splice(at < 0 ? photos.length : at, 0, { ...p, id: storyEntryId(), caption: firstNames(p) });
    fig.classList.add("used");
  }
  changed();
};
leave.edit = leaveEdit;
