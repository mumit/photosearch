// Suggestions can change while another tab is open. The server owns the rules.
const memoryMotion = matchMedia("(prefers-reduced-motion: reduce)");
let memoryState, memoryPoll, memoryEditor, memoryEpoch = 0, memoryWrites = 0;

function memoryAccept(next) {
  const prior = memoryState;
  memoryState = next;
  if (prior && prior.revision !== next.revision) {
    memoryEpoch++;
    dispatchEvent(new Event("memorychange"));
  }
  return next;
}
function memoryRefresh() {
  const writes = memoryWrites;
  return memoryPoll ??= api("/api/memory_status")
    .then(r => writes === memoryWrites ? memoryAccept(r.results) : memoryState)
    .catch(() => memoryState || {})
    .finally(() => { memoryPoll = null; });
}
memoryMotion.addEventListener("change", () => dispatchEvent(new Event("memorymotion")));
const memoryReady = () => memoryState ? Promise.resolve(memoryState) : memoryRefresh();
setInterval(memoryRefresh, 10000);
addEventListener("focus", memoryRefresh);
addEventListener("storage", e => {
  if (e.key === "memory-revision") memoryRefresh();
});

$("memorybar").hidden = $("lbmemory").hidden = !SERVER.local;
$("memoryopen").onclick = () => openMemory();
$("lbmemory").onclick = () => openMemory(LB.list[LB.at]);

async function openMemory(photo) {
  const editor = { photo };
  memoryEditor = editor;
  $("memorytitle").textContent = photo ? "Don’t bring this back" : "Memory preferences";
  $("memorystatus").textContent = "Loading…";
  $("memoryform").hidden = $("memoryquietrow").hidden = true;
  $("memoryrules").replaceChildren();
  const kinds = photo ? ["photo", "person", "place", "date"] : ["person", "place", "date"];
  const names = { photo: "This photo", person: "Person", place: "Place", date: "Date range" };
  $("memorykind").replaceChildren(...kinds.map(k => new Option(names[k], k)));
  memoryFields();
  $("memorydialog").showModal();
  try {
    const view = (await api("/api/memory")).results;
    if (memoryEditor !== editor) return;
    memoryRender(view);
    $("memorystatus").textContent = "";
    $("memoryform").hidden = false;
    $("memoryquietrow").hidden = !!photo;
  } catch (err) {
    if (memoryEditor === editor) $("memorystatus").textContent = err.message;
  }
}
$("memorydialog").addEventListener("close", () => { if (!$("memorydialog").open) memoryEditor = null; });
$("memorykind").onchange = memoryFields;
function memoryFields() {
  const kind = $("memorykind").value, photo = memoryEditor?.photo;
  const container = $("memoryvalue");
  if (kind === "photo") {
    container.textContent = "";
  } else if (kind === "date") {
    container.innerHTML = '<label>From <input id="memorystart" type="date" required></label><label>Through <input id="memoryend" type="date" required></label>';
    if (photo?.date && !photo?.undated && !photo?.approx) $("memorystart").value = $("memoryend").value = photo.date;
  } else if (kind === "person" && photo?.persons?.length) {
    container.innerHTML = '<label>Name <select id="memoryname"></select></label>';
    $("memoryname").replaceChildren(...photo.persons.map(person => new Option(person, person)));
  } else {
    const name = kind === "place" ? "Place name as shown on the photo" : "Exact name as tagged in Photos";
    container.innerHTML = `<label>${name} <input id="memoryname" maxlength="260" required></label>`;
    if (kind === "place" && photo?.place) $("memoryname").value = photo.place;
  }
}
function memoryRender(view) {
  $("memoryquiet").checked = view.quiet;
  const label = r => {
    if (r.kind === "date") return r.start === r.end ? longDate(r.start) : `${longDate(r.start)} through ${longDate(r.end)}`;
    return r.kind === "photo" ? r.label : r.value;
  };
  $("memoryrules").innerHTML = view.rules.length ? `<h3>Muted in memories</h3><ul>${view.rules.map(r => `<li>
      <span><small>${r.kind === "date" ? "Dates" : r.kind}</small> ${esc(label(r))}</span>
      <button type="button" class="ghost" data-unmute="${esc(r.id)}" aria-label="Unmute ${esc(label(r))}">Unmute</button></li>`).join("")}</ul>` : "";
}
async function memorySave(change, confirmation) {
  const editor = memoryEditor;
  if (!editor || editor.busy) return;
  editor.busy = true;
  $("memorystatus").textContent = "Saving…";
  try {
    const view = await post("/api/memory", change);
    memoryWrites++;
    memoryAccept({ revision: view.revision, quiet: view.quiet });
    store.set("memory-revision", view.revision);
    if (memoryEditor === editor) {
      memoryRender(view);
      $("memorystatus").textContent = confirmation;
    }
  } catch (err) {
    if (memoryEditor === editor) $("memorystatus").textContent = err.message;
  } finally {
    editor.busy = false;
  }
}
$("memoryform").onsubmit = e => {
  e.preventDefault();
  if (!memoryEditor) return;
  const kind = $("memorykind").value;
  const rule = kind === "date" ? { start: $("memorystart").value, end: $("memoryend").value }
    : { value: kind === "photo" ? memoryEditor.photo.uuid : $("memoryname").value };
  memorySave({ action: "add", kind, ...rule }, "Muted in memories.");
};
$("memoryquiet").onchange = () => memorySave({ action: "quiet", quiet: $("memoryquiet").checked }, "Home preference saved.");
$("memoryrules").onclick = e => {
  const id = e.target.closest("[data-unmute]")?.dataset.unmute;
  if (id) memorySave({ action: "remove", id }, "Restored to memories.");
};

addEventListener("memorychange", () => {
  loadStories.reset();
  refreshMemoryHome();
  refreshMemoryPlay();
  if (tab === "stories") {
    for (const el of ["storylead", "own", "trips", "years"]) $(el).replaceChildren();
    views.stories();
  }
  if (frameOn() && (FR.memoryAware || FR.picking)) resetFrameMemories();
});

memoryRefresh();
