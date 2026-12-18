// Keep a private story without leaving the open photo or changing its search.
let keepDay;

function keepDayScreen(screen) {
  for (const name of ["edit", "preview", "saved"]) $("keepday" + name).hidden = screen !== name;
}
function keepDayPhotoLabel(photo) {
  const when = photo.undated || photo.approx ? "Date unknown" : photoDate(photo);
  return [photo.place, when].filter(Boolean).join(" · ");
}
function keepDayTile(photo, actions = "", caption = "") {
  return `<figure><img src="${tileSrc(photo)}" alt="" loading="lazy">
    <figcaption>${esc(keepDayPhotoLabel(photo))}${caption ? `<p>${esc(caption)}</p>` : ""}</figcaption>${actions}</figure>`;
}
function keepDayRender() {
  const { anchor, picks, choices, ending, limit, day } = keepDay;
  $("keepdaypicks").innerHTML = picks.map((p, i) => {
    const label = esc(keepDayPhotoLabel(p));
    const remove = p.uuid === anchor ? '<small>Original photo</small>'
      : `<button type="button" class="ghost" data-remove="${i}" aria-label="Remove ${label}">Remove</button>`;
    const order = day ? "" : `<button type="button" class="ghost" data-move="-1" data-at="${i}" aria-label="Move ${label} earlier" ${i ? "" : "disabled"}>↑</button>
      <button type="button" class="ghost" data-move="1" data-at="${i}" aria-label="Move ${label} later" ${i < picks.length - 1 ? "" : "disabled"}>↓</button>`;
    return keepDayTile(p, `<div class="keepactions">${remove}${order}</div>`);
  }).join("");
  const selected = new Set(picks.map(p => p.uuid));
  const room = picks.length < limit;
  $("keepdaystatus").textContent = `${picks.length} of ${limit} photos selected${day ? "" : " · choose photos to go with the original"}`;
  $("keepdayending").hidden = !ending || selected.has(ending.uuid);
  $("keepdayending").disabled = !room;
  $("keepdayfound").innerHTML = choices.map(p => {
    const label = esc(keepDayPhotoLabel(p));
    return `<button type="button" data-keep-photo="${esc(p.uuid)}" ${room && !selected.has(p.uuid) ? "" : "disabled"} aria-label="Add ${label}">
      <img src="${tileSrc(p)}" loading="lazy" alt=""><span>${label}</span></button>`;
  }).join("");
}
function keepDayClose() {
  keepDay = null;
  $("keepday").hidden = true;
  $("aroundbrowse").hidden = false;
  $("aroundtitle").textContent = $("lbaround").textContent;
}
$("arounddialog").addEventListener("close", keepDayClose);
$("keepdayback").onclick = () => { keepDayClose(); $("keepdayopen").focus(); };

$("keepdayopen").onclick = async () => {
  const anchor = LB.list[LB.at]?.uuid;
  if (!anchor || !SERVER.local) return;
  const state = { anchor, token: storyEntryId() };
  keepDay = state;
  $("aroundbrowse").hidden = true;
  $("keepday").hidden = false;
  $("aroundtitle").textContent = "Keep this day";
  $("keepdayback").focus({ preventScroll: true });
  $("keepdayfind").reset();
  $("keepdaychoices").open = false;
  keepDayScreen("");
  $("keepdayedit").inert = false;
  $("keepdaystatus").textContent = "Finding moments from this day…";
  try {
    const { results } = await api("/api/keep_day", { uuid: anchor });
    if (keepDay !== state) return;
    Object.assign(state, results);
    state.automatic = new Set(state.picks.map(p => p.uuid));
    $("keepdaytitle").value = state.title;
    $("keepdaycaption").value = "";
    $("keepdaychoices").open = !state.day;
    keepDayRender(); keepDayScreen("edit");
  } catch (e) {
    if (keepDay === state) $("keepdaystatus").textContent = e.message;
  }
};

function keepDayAdd(p) {
  const { day, picks, limit } = keepDay;
  if (!p || picks.length >= limit || picks.some(x => x.uuid === p.uuid)) return;
  const time = x => Date.parse(x.taken || x.date);
  const index = day ? picks.findIndex(x => time(x) > time(p)) : -1;
  keepDay.automatic.delete(p.uuid);
  picks.splice(index < 0 ? picks.length : index, 0, p);
  keepDayRender();
}
$("keepdaypicks").onclick = e => {
  const remove = e.target.closest("[data-remove]");
  const move = e.target.closest("[data-move]");
  if (!remove && !move) return;
  if (remove) {
    const [p] = keepDay.picks.splice(+remove.dataset.remove, 1);
    keepDay.automatic.delete(p.uuid);
    if (!keepDay.choices.some(x => x.uuid === p.uuid) && p.uuid !== keepDay.ending?.uuid) keepDay.choices.unshift(p);
  } else {
    const at = +move.dataset.at, to = at + +move.dataset.move;
    [keepDay.picks[at], keepDay.picks[to]] = [keepDay.picks[to], keepDay.picks[at]];
  }
  keepDayRender();
};
$("keepdayfound").onclick = e => {
  const uuid = e.target.closest("[data-keep-photo]")?.dataset.keepPhoto;
  if (uuid) keepDayAdd(keepDay.choices.find(p => p.uuid === uuid));
};
$("keepdayending").onclick = () => keepDayAdd(keepDay.ending);
$("keepdayfind").onsubmit = async e => {
  e.preventDefault();
  const state = keepDay, q = $("keepdayquery").value.trim(), request = {};
  state.query = request;
  $("keepdaystatus").textContent = "Finding photos…";
  try {
    const { results } = await api("/api/keep_day", { uuid: state.anchor, q });
    if (keepDay !== state || state.query !== request) return;
    state.choices = results.choices;
    keepDayRender();
    if (!state.choices.length) $("keepdaystatus").textContent = "No photos found. Try a different search.";
  } catch (err) {
    if (keepDay === state && state.query === request) $("keepdaystatus").textContent = err.message;
  }
};
$("keepdayguest").onclick = () => {
  const title = $("keepdaytitle").value.trim() || keepDay.title;
  const caption = $("keepdaycaption").value.trim();
  $("keepdaypreviewtitle").textContent = title;
  $("keepdayguesttiles").innerHTML = keepDay.picks.map(p => `<figure>
    <img src="${tileSrc(p)}" alt="" loading="lazy">${p.uuid === keepDay.anchor && caption ? `<figcaption>${esc(caption)}</figcaption>` : ""}
  </figure>`).join("");
  keepDayScreen("preview");
  $("keepdayrevise").focus({ preventScroll: true });
};
$("keepdayrevise").onclick = () => { keepDayScreen("edit"); $("keepdayguest").focus({ preventScroll: true }); };
$("keepdaysave").onclick = async () => {
  const state = keepDay;
  $("keepdayedit").inert = true;
  $("keepdaystatus").textContent = "Saving your story…";
  try {
    const saved = await post("/api/keep_day", { token: state.token, anchor: state.anchor, photos: state.picks.map(p => p.uuid),
                                              title: $("keepdaytitle").value, caption: $("keepdaycaption").value });
    if (keepDay !== state) return;
    $("keepdaystatus").textContent = "Saved to Your stories. Only this Mac can open the story unless you share it.";
    $("keepdaystory").href = "#edit/" + saved.id;
    keepDayScreen("saved");
    $("keepdaystory").focus({ preventScroll: true });
  } catch (e) {
    if (keepDay === state) $("keepdaystatus").textContent = e.message;
  } finally {
    if (keepDay === state) $("keepdayedit").inert = false;
  }
};


addEventListener("memorychange", async () => {
  const state = keepDay, epoch = memoryEpoch;
  if (!state?.automatic || $("keepdayedit").inert || !$("keepdaysaved").hidden) return;
  const showingPreview = !$("keepdaypreview").hidden;
  $("keepdayguesttiles").replaceChildren();
  if (showingPreview) keepDayScreen("edit");
  state.picks = state.picks.filter(p => p.uuid === state.anchor || !state.automatic.has(p.uuid));
  const automatic = state.automatic;
  const prior = state.picks;
  if (!state.query) state.choices = [];
  state.ending = null;
  keepDayRender();
  try {
    const { results } = await api("/api/keep_day", { uuid: state.anchor });
    if (keepDay !== state || epoch !== memoryEpoch || state.picks !== prior) return;
    const manual = new Set(prior.map(p => p.uuid));
    for (const p of results.picks) {
      if (automatic.has(p.uuid) && !manual.has(p.uuid) && state.picks.length < state.limit) {
        keepDayAdd(p);
        automatic.add(p.uuid);
      }
    }
    if (!state.query) state.choices = results.choices;
    state.ending = results.ending;
    keepDayRender();
  } catch (e) {
    if (keepDay === state && epoch === memoryEpoch) $("keepdaystatus").textContent = e.message;
  }
});
