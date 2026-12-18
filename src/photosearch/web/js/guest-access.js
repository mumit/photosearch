// Online guest pages share the same gate. A hidden page must recheck before showing anything again.
function watchGuestAccess({ proof, story, view, status, onShow, onHide, onRevoke }) {
  const params = story ? "?" + new URLSearchParams({ story }) : "";
  const message = status.querySelector("span");
  let request, timer, revoked = false, stopped = false;

  function cancel() {
    clearTimeout(timer);
    const pending = request;
    request = null;
    pending?.abort();
  }
  function mask() {
    const wasVisible = !view.hidden;
    view.hidden = true;
    status.hidden = false;
    if (wasVisible) onHide?.();
  }
  function deny(reason) {
    if (stopped) return;
    cancel();
    if (!revoked) {
      revoked = true;
      try { mask(); } finally { onRevoke(); }
    }
    status.hidden = false;
    stopped = [401, 403, 404].includes(reason);
    message.textContent = reason === 401 ? "Sign in to see shared photos."
      : reason === "paused" ? "Sharing is paused while the Mac checks the library."
        : stopped ? "This share has changed or is no longer available."
          : "Can’t verify access to shared photos.";
    if (reason === 401) location.replace("/login");
    if (!stopped && !document.hidden) timer = setTimeout(check, 5000);
  }
  async function check() {
    cancel();
    if (stopped || document.hidden) return;
    const pending = request = new AbortController();
    const timeout = setTimeout(() => pending.abort(), 4000);
    try {
      const response = await fetch("/api/guest_access" + params, {
        cache: "no-store", redirect: "error", signal: pending.signal, headers: { "X-Photosearch-View": proof },
      });
      if (!response.ok) {
        if (request === pending) deny(response.status);
        return;
      }
      const { results } = await response.json();
      if (request !== pending || document.hidden) return;
      if (results !== true) return deny(results === "paused" ? "paused" : 0);
      if (revoked) {
        location.reload();
        return;
      }
      status.hidden = true;
      if (view.hidden) {
        view.hidden = false;
        onShow();
      }
      timer = setTimeout(check, 5000);
    } catch {
      if (request === pending) deny(0);
    } finally {
      clearTimeout(timeout);
    }
  }
  function hide() {
    cancel();
    if (revoked) return;
    mask();
    message.textContent = "Checking access to shared photos…";
  }
  addEventListener("pagehide", hide);
  addEventListener("pageshow", event => { if (event.persisted) { hide(); check(); } });
  document.addEventListener("visibilitychange", () => { if (document.hidden) hide(); else check(); });
  addEventListener("offline", () => deny(0));
  addEventListener("online", check);
  status.hidden = false;
  check();
  return { deny };
}
