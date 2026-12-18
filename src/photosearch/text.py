"""The words in photos (signs, pages, receipts, shirts), read on this Mac by Apple's Vision framework, so a search
can find what the model only sees as shapes. Kept in this index, never in Photos."""
import json, os, re, selectors, subprocess, sys, time
from datetime import datetime
from pathlib import Path
from unicodedata import category

from .images import indexed_preview
from .shared import managed_path
from .store import bump_generation, media_root

MIN_CONF = 0.5  # Vision's confidence in a line; below it, most lines are a guess at a texture
READER = [sys.executable, "-m", "photosearch", "read-text"]
BATCH = 200  # photos per reading process
WAIT = 30  # seconds for one photo before the reader is taken to be stuck (it takes ~0.05 s)
STUCK = 3  # stuck readers in a row before giving up for this run


def read(path):
    """The lines Vision finds, in reading order, or None if recognition failed."""
    import Vision
    from Foundation import NSURL
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)  # 0.05 s a photo; the fast level misreads most
    h = Vision.VNImageRequestHandler.alloc().initWithURL_options_(NSURL.fileURLWithPath_(str(path)), None)
    ok, _ = h.performRequests_error_([req], None)
    if not ok:
        return None
    lines = []
    for o in req.results() or []:
        c = o.topCandidates_(1)
        if c and c[0].confidence() >= MIN_CONF:
            lines.append(str(c[0].string()))
    return lines


def readings(jobs):
    """Yields (uuid, lines, or None if it wasn't read) for each (uuid, image file), read by `photosearch read-text`
    processes. Vision once stopped answering mid-run (inside Apple's text recognizer, where even ^C can't reach),
    so a photo that takes over WAIT seconds stops its reader, is left for next time, and a new reader goes on with the
    rest. Raises TimeoutError after STUCK stuck readers in a row: Vision isn't answering anyone."""
    queue, stuck = list(jobs), 0
    while queue:
        batch, queue = queue[:BATCH], queue[BATCH:]
        proc = subprocess.Popen([*READER, "--", *(str(f) for _, f in batch)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        sel, buf, done = selectors.DefaultSelector(), b"", 0
        sel.register(proc.stdout, selectors.EVENT_READ)
        try:
            while done < len(batch):
                while b"\n" not in buf:
                    if not sel.select(WAIT) or not (chunk := os.read(proc.stdout.fileno(), 1 << 16)):
                        break  # stuck, or it stopped
                    buf += chunk
                if b"\n" not in buf:
                    break
                line, buf = buf.split(b"\n", 1)
                yield batch[done][0], json.loads(line)
                done, stuck = done + 1, 0
        finally:
            proc.kill(); proc.wait(); sel.close()
        if done < len(batch):
            yield batch[done][0], None
            if (stuck := stuck + 1) >= STUCK:
                raise TimeoutError
            queue = batch[done + 1:] + queue


def read_all(con, limit=None, *, uuids=None):
    """Read pending photos, newest first, optionally restricted to the supplied IDs."""
    todo = con.execute("select uuid, src, revision from photos where kind='photo' and uuid not in (select uuid from texts) "
                       "order by date desc, rowid").fetchall()
    if uuids is not None:
        todo = [row for row in todo if row[0] in uuids]
    todo = todo[:limit] if limit else todo
    print(f"text: {con.execute('select count(*) from texts').fetchone()[0]} read, {len(todo)} to go", flush=True)
    t0, n, found, searchable = time.time(), 0, 0, False
    thumbs = managed_path(media_root(con), "thumbs")
    jobs = []
    for u, src, revision in todo:
        path = Path(src).resolve() if indexed_preview(src, revision) else managed_path(thumbs, f"{u}.jpg")
        if path.is_file():
            jobs.append((u, path))
    if missing := len(todo) - len(jobs):
        print(f"text: no local image for {missing:,} photos; `photosearch text` will retry them")
    try:
        for u, lines in readings(jobs):
            if lines is None:  # Vision couldn't open it, or got stuck on it: next time
                print(f"\n  couldn't read {u}; it's tried again next time"); continue
            con.execute("insert or replace into texts values(?,?,?)", (u, "\n".join(lines), datetime.now().isoformat()))
            n += 1; found += bool(lines)
            searchable |= bool(lines)
            if n % 50 == 0 or n == len(jobs):
                if searchable:
                    bump_generation(con)
                    searchable = False
                con.commit()
                rate = n / (time.time() - t0)
                print(f"\r{n}/{len(jobs)}  {rate:.0f}/s  eta {(len(jobs) - n) / rate / 60:.0f} min  with text {found}   ",
                      end="", flush=True)
    except TimeoutError:
        print(f"\ntext: Apple's Vision stopped answering; `photosearch text` reads the other {len(jobs) - n} later")
    if searchable:
        bump_generation(con)
    con.commit()
    if todo:
        print(f"\ntext: read {n} in {(time.time() - t0) / 60:.1f} min, {found} with words in them")


def cmd_read_text(a):
    """For `readings`: each image's lines as a JSON list, one line per image, in order (null if Vision couldn't)."""
    for f in a.files:
        try:
            lines = read(f)
        except Exception:
            lines = None
        print(json.dumps(lines), flush=True)


def cmd_text(a):
    from .shared import held
    from .store import db
    with held("index"):
        read_all(db(), a.limit)


def words(s):
    """Lowercase words, a plural folded into its singular."""
    out = []
    for w in re.findall(r"\w+", s.lower()):
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append(w)
    return out


_texts = (None, {})

def written(con):
    """{uuid: the set of words written in it}, reloaded when more photos are read."""
    global _texts
    stamp = con.execute("select count(*), max(rowid), (select value from meta where key='visibility') from texts").fetchone()
    cached = _texts
    if cached[0] != stamp:
        cached = _texts = (stamp, {u: set(words(t)) for u, t in con.execute(
            "select uuid, text from texts join photos using(uuid) where text != ''")})
    return cached[1]


QUOTE_PAIRS = {
    '"': '"', "“": "”", "„": "“”", "‟": "”", "＂": "＂",
    "'": "'", "‘": "’", "‚": "‘’", "‛": "’", "＇": "＇",
    "«": "»", "»": "«", "‹": "›", "›": "‹",
    "「": "」", "『": "』", "《": "》", "〈": "〉", "〝": "〞〟", "｢": "｣",
    "﹁": "﹂", "﹃": "﹄", "︽": "︾", "︿": "﹀", "❛": "❜", "❝": "❞",
}
QUOTE_CLOSERS = set("".join(QUOTE_PAIRS.values()))
QUOTE_MARKS = set(QUOTE_PAIRS) | QUOTE_CLOSERS | set("`❟❠❮❯⹂🙶🙷🙸\U000e0022")
APOSTROPHES = "'’＇"


def _word_character(char):
    return bool(char) and (char.isalnum() or category(char).startswith("M"))


def split_quotes(query):
    """Return OCR phrases, other words, and whether the split is safe for a remote reader."""
    phrases, parts = [], []
    start, opening = 0, None
    safe = True
    padded_pairs = {}
    for i, mark in enumerate(query):
        if mark not in QUOTE_MARKS and category(mark) not in {"Pi", "Pf"}:
            continue
        before = query[i - 1] if i else ""
        after = query[i + 1:i + 2]
        if mark in APOSTROPHES and _word_character(before) and _word_character(after):
            continue
        if before == "\\":
            break
        if opening is None:
            if mark not in QUOTE_PAIRS:
                break
            if mark in QUOTE_CLOSERS and _word_character(before):
                safe = False
            parts.append(query[start:i])
            opening = i
        else:
            opener = query[opening]
            if mark not in QUOTE_PAIRS[opener]:
                break
            if phrase := query[opening + 1:i].strip():
                phrases.append(phrase)
            else:
                safe = False
            if mark in QUOTE_PAIRS:
                if _word_character(after) or after in QUOTE_PAIRS:
                    safe = False
                if opener in QUOTE_PAIRS[mark]:
                    # Repeated pairs with internal padding can also be read as a nested pair.
                    pair = frozenset((opener, mark))
                    padded = query[opening + 1:opening + 2].isspace() or before.isspace()
                    if pair in padded_pairs and (padded or padded_pairs[pair]):
                        safe = False
                    padded_pairs[pair] = padded
            start, opening = i + 1, None
    else:
        if opening is None:
            parts.append(query[start:])
            return phrases, " ".join(" ".join(parts).split()), safe

    # An unmatched or nested delimiter leaves no defensible split. Keep the full query for local search.
    return [], " ".join(query.split()), False


def quoted(query):
    """(the phrases in quotes, the rest of the search)."""
    phrases, text, _ = split_quotes(query)
    return phrases, text


def written_in(con, phrases):
    """The photos with every word of the phrases written in them."""
    need = {w for p in phrases for w in words(p)}
    return {u for u, ws in written(con).items() if need <= ws} if need else set()
