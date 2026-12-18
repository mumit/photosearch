"""`serve --lan`: phones and tablets on the home Wi-Fi, with a family passcode."""
import hashlib, hmac, io, json, os, re, secrets, socket, threading, time
from collections import OrderedDict
from urllib.parse import urlencode

from .config import DATA
from .shared import open_private, updating

LAN_FILE = DATA / "lan.json"
WORDS = ("maple river otter cedar harbor meadow pebble lantern comet willow ember canyon falcon juniper orchard summit "
         "kettle marble sparrow tulip garnet breeze acorn island apple apricot aspen birch blossom brook cloud clover "
         "copper coral daisy dawn dune fern finch frost grove hazel honey iris ivy lake lemon lilac lotus mint moss "
         "olive opal palm peach plum pond rain rose ruby sage shell snow spruce stone").split()
SESSION_AGE = 365 * 24 * 60 * 60
SESSION_LIMIT = 128
TOKEN = re.compile(r"[A-Za-z0-9_-]{32}")
PASSCODE = re.compile(r"(?:[a-z]+-){4}[0-9]{3}")

def lan_ip():
    """This Mac's address on the home network (a UDP "connect" sends nothing; it only picks the route)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1)); return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def album_grant(aid, identity):
    """The persisted mode and selection for this creation of a smart album, if available."""
    try:
        with open_private(LAN_FILE, os.O_RDONLY, "r") as f:
            st = json.load(f)
        scope = st.get("scope") or []
        if scope[:3] == ["album", aid, identity] and len(scope) == 4:
            return scope[-1], st.get("members") or []
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    return None, []


class LanAccess:
    """`serve --lan`: phones and tablets on the home network may use the page after typing the family passcode once;
    each device then keeps a cookie that `serve --lan --new-passcode` revokes. Wrong guesses lock that device out,
    for longer each time."""
    def __init__(self, port, new=False, scope=None, *, fixed=False, refresh=False):
        scope = list(scope) if scope else None
        with updating(LAN_FILE) as st:
            changed = st.get("scope") != scope
            members = None if changed or refresh else st.get("members")
            if (new or changed or refresh or not st.get("generation")
                    or not isinstance(st.get("sessions"), dict)
                    or not PASSCODE.fullmatch(str(st.get("passcode", "")))):
                previous = st.get("passcode")
                code = previous
                while code == previous:
                    code = "-".join([*(secrets.choice(WORDS) for _ in range(4)), f"{secrets.randbelow(1000):03d}"])
                st.clear()
                st.update(passcode=code, sessions={}, scope=scope, generation=secrets.token_urlsafe(24))
                if fixed:
                    st["members"] = members
        self.st, self.port, self.ip, self.fails, self.lock = st, port, lan_ip(), OrderedDict(), threading.Lock()
        name = socket.gethostname().lower().removesuffix(".local")
        self.hosts = {f"{h}:{port}" for h in (self.ip, name, name + ".local")}

    @property
    def url(self):
        return f"http://{self.ip}:{self.port}"

    def pairing_link(self):
        return f"{self.url}/login#{urlencode({'code': self.st['passcode']})}"

    def active_state(self):
        try:
            with open_private(LAN_FILE, os.O_RDONLY, "r") as f:
                st = json.load(f)
            if st.get("generation") == self.st["generation"]:
                return st
        except (OSError, ValueError, AttributeError):
            pass
        return {}

    def fixed_selection(self, capture):
        """Establish a fixed share during model startup. A restart reuses a finished selection."""
        if self.st.get("members") is not None:
            return self.st["members"]
        members = capture()
        with updating(LAN_FILE) as st:
            if st.get("generation") != self.st["generation"]:
                raise LookupError("sharing has changed")
            if st.get("members") is None:
                st["members"] = members
            return st["members"]

    def cookie_token(self, cookies):
        entries = [field.strip().partition("=")[2] for field in (cookies or "").split(";")
                   if field.strip().partition("=")[0] == "ps_session"]
        if len(entries) != 1 or not TOKEN.fullmatch(entries[0]):
            return None
        return entries[0]

    def signed_in(self, cookies):
        token = self.cookie_token(cookies)
        if token is None:
            return False
        sessions = self.active_state().get("sessions")
        expires = sessions.get(token_digest(token)) if isinstance(sessions, dict) else None
        return type(expires) is int and time.time() < expires

    def view_proof(self, cookies, view):
        """Bind a rendered guest page to this sharing grant and the cookie that opened it."""
        token = self.cookie_token(cookies)
        if token is None:
            return ""
        return hmac.digest(self.st["generation"].encode(), f"{token}:{view}".encode(), "sha256").hex()

    def sign_in(self, ip, code, validate=None, *, cookies=None):
        """A new session token, or raises PermissionError (wrong code, or locked out after too many)."""
        with self.lock:
            now = time.monotonic()
            n, until, last = self.fails.get(ip, (0, 0, now))
            if now < until:
                raise PermissionError(f"too many tries: wait {int(until - now) + 1} s")
            if now - last >= 86400:
                n = 0
            typed = "-".join(code.lower().split()) if isinstance(code, str) else ""
            if not hmac.compare_digest(typed.encode(), self.st["passcode"].encode()):
                n = min(n + 1, 11)
                self.fails[ip] = (n, now + min(3600, 60 * 2 ** (n - 5)) if n >= 5 else 0, now)
                self.fails.move_to_end(ip)
                if len(self.fails) > 1024:
                    self.fails.popitem(last=False)
                raise PermissionError("that's not it")
            if not self.active_state():
                raise PermissionError("sharing has changed. Ask for the current address and passcode.")
            if validate is not None:
                validate()
            self.fails.pop(ip, None)
            token = secrets.token_urlsafe(24)
            with updating(LAN_FILE) as st:
                if st.get("generation") != self.st["generation"]:
                    raise PermissionError("sharing has changed. Ask for the current address and passcode.")
                now = int(time.time())
                sessions = {key: expiry for key, expiry in st["sessions"].items() if type(expiry) is int and expiry > now}
                if previous := self.cookie_token(cookies):
                    sessions.pop(token_digest(previous), None)
                if len(sessions) >= SESSION_LIMIT:
                    sessions.pop(min(sessions, key=sessions.get))
                sessions[token_digest(token)] = now + SESSION_AGE
                st["sessions"] = sessions
            return token


def token_digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def pairing_qr(link):
    """Render the invitation on the Mac using Core Image and add the scanner's white border."""
    from PIL import Image, ImageOps
    from Quartz import CIContext, CIFilter, CGColorSpaceCreateDeviceRGB, kCIFormatRGBA8

    qr = CIFilter.filterWithName_("CIQRCodeGenerator")
    qr.setValue_forKey_(link.encode("ascii"), "inputMessage")
    ctx = CIContext.contextWithOptions_(None)
    raw = ctx.PNGRepresentationOfImage_format_colorSpace_options_(
        qr.outputImage(), kCIFormatRGBA8, CGColorSpaceCreateDeviceRGB(), {})
    with Image.open(io.BytesIO(bytes(raw))) as image:
        bordered = ImageOps.expand(image.convert("RGB"), border=4, fill="white")
    out = io.BytesIO()
    bordered.resize((bordered.width * 6, bordered.height * 6), Image.Resampling.NEAREST).save(out, "PNG")
    return out.getvalue()


LOGIN = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Photosearch</title><link rel="manifest" href="/manifest.webmanifest"><link rel="apple-touch-icon" href="/apple-touch-icon.png">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="theme-color" content="#0f0e0c">
<style>body{margin:0;min-height:100dvh;display:grid;place-items:center;background:#0f0e0c;color:#f4efe6;font:16px -apple-system,system-ui,sans-serif}
form{display:flex;flex-direction:column;gap:14px;width:min(340px,calc(100% - 40px));text-align:center}
img{width:84px;height:84px;border-radius:20px;margin:0 auto 6px}h1{font:600 30px ui-serif,"New York",Georgia,serif;margin:0}
p{color:#a39c90;margin:0 0 6px}input{font:inherit;font-size:18px;padding:13px 16px;border-radius:14px;border:1px solid #2f2b27;background:#1d1b18;color:inherit;text-align:center}
button{font:inherit;font-weight:600;padding:13px;border-radius:999px;border:0;background:#f2b33d;color:#1a1408}#err{color:#ff8a7a;min-height:1.3em}</style>
<form id="f"><img src="/icon-192.png" alt=""><h1>Photosearch</h1><p>Type the family passcode. It's shown on the Mac running Photosearch.</p>
<input id="c" type="password" aria-label="Family passcode" maxlength="96" autocomplete="off" autocapitalize="none" spellcheck="false" autofocus><button>Open</button><div id="err" role="status"></div></form>
<script nonce="__PHOTOSEARCH_NONCE__">
async function go(code) {
  const err = document.getElementById("err");
  err.textContent = "";
  try {
    const r = await fetch("/login", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ code }) });
    if (r.ok) return location.replace("/");
    err.textContent = (await r.json()).error;
  } catch {
    err.textContent = "Couldn’t reach Photosearch. Check that the Mac is still sharing.";
  }
}
document.getElementById("f").onsubmit = e => { e.preventDefault(); go(document.getElementById("c").value); };
const code = new URLSearchParams(location.hash.slice(1)).get("code");
if (location.hash || location.search) history.replaceState(null, "", "/login");
if (code) go(code);
</script>"""
