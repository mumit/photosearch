// On your phone: the address and passcode as a QR code (shown on the Mac only).
// Plain scripts sharing one global scope, loaded in order by index.html; no build step.

/* ---------- on your phone: the address and passcode as a QR code (shown on the Mac only) ---------- */
$("phonebtn").hidden = !SERVER.local || SERVER.demo;  // presenter mode: no addresses or passcodes on screen
let pairingRequest = 0;
$("phonebtn").onclick = async () => {
  const request = ++pairingRequest;
  const lan = SERVER.lan;
  const scope = lan?.share;
  const command = `photosearch serve --lan${scope ? ` --share-${scope.kind} ${scope.id}` : ""}${lan?.pause_when_stale ? " --pause-lan-when-stale" : ""}`;
  const restart = command + (scope?.mode === "live" ? " --include-new-matches" : "") + " --new-passcode";
  $("phonebody").innerHTML = lan ? `<div class="kick">On your phone or iPad</div><h2>Scan to open Photosearch</h2>
      <p>${lan.pause_when_stale ? "Guest access pauses when the source can’t be verified. It resumes after the Mac can confirm the index is current." :
        "Guests can keep browsing the current index if the source can’t be verified. Add <code>--pause-lan-when-stale</code> when starting the server to pause access until verification succeeds."}</p>
      <div id="qr" hidden></div>
      <p id="pairingDetails" role="status">Loading the family passcode…</p>
      <p>${scope ? "Guests can browse, search and love items in the selected collection." : "Guests can open the full library."}</p>
      ${scope?.error ? `<p class="status">${esc(scope.error)}</p>` : ""}
      ${scope?.mode === "live" ? `<p>This share includes new matches as they arrive.</p>` : scope?.mode === "fixed"
        ? `<p>This share has a fixed selection. Preview it on the album page. To share the album’s current matches, restart with <code>${esc(command + " --refresh-share")}</code>.</p>` : ""}
      <p class="status">On the same Wi-Fi, use <b>Share → Add to Home Screen</b> to keep it as an app.
        To sign every device out, restart with <code>${esc(restart)}</code>.</p>`
    : `<div class="kick">On your phone or iPad</div><h2>Turn on home Wi-Fi access</h2>
      <p>Right now only this Mac can open Photosearch. To share one collection, stop the server (Ctrl-C) and start it with
        <code>uv run photosearch serve --lan --share-story STORY_ID</code>,
        <code>--share-album ID</code>, or <code>--share-photos-album UUID</code>. Use <code>photosearch library --albums</code> to find a Photos album’s UUID.</p>
      <p>To give guests full-library access, use <code>uv run photosearch serve --lan</code> on its own.</p>
      <p>Add <code>--pause-lan-when-stale</code> to pause guest access whenever the source can’t be verified.</p>
      <p class="status">Then come back here: this button shows a QR code to scan.</p>`;
  $("phone").hidden = false;
  if (lan) {
    try {
      const {url, code, qr} = await post("/api/lan_pairing", {});
      if (request !== pairingRequest) return;
      $("pairingDetails").innerHTML = `${qr ? "Or open" : "Open"} <b>${esc(url)}</b> and type the passcode <b class="code">${esc(code)}</b>`;
      if (qr) {
        const image = document.createElement("img");
        image.width = image.height = 220;
        image.alt = "Scan this code to sign in to Photosearch";
        image.src = `data:image/png;base64,${qr}`;
        $("qr").append(image);
        $("qr").hidden = false;
      } else {
        $("phonebody").querySelector("h2").textContent = "Open Photosearch on your phone";
      }
    } catch (error) {
      if (request === pairingRequest) $("pairingDetails").textContent = error.message;
    }
  }
};
$("phonex").onclick = () => {
  ++pairingRequest;
  $("phone").hidden = true;
  $("phonebody").replaceChildren();
};
$("phone").onclick = e => { if (e.target.id === "phone") $("phonex").click(); };
