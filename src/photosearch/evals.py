"""`photosearch eval`: does a change to the index change what searches find, and is the result better or worse?

A run compares two variants of the index on a random sample of it, over a fixed set of searches. It measures how
much their results agree, and makes one blind sheet per search (both variants' top photos, as rows X and Y in random
order) for a person or an agent to judge. The report then says which variant's photos fit the searches better.

  photosearch eval run tokens70 tokens=70        re-embed the sample at 70 vision tokens; compare with the index
  photosearch eval run short dims=256            the index's vectors cut to their first 256 numbers
  photosearch eval run binary bits=1             the index's vectors stored as 1 bit per number
  photosearch eval run other index=data-other    another index of the same library
  photosearch eval run jev search=check --a search   how search ranks the whole library: with Jev's check (✨)...
  photosearch eval run hubs search --a search=nohub  ...or without the penalty for photos that match everything
  photosearch eval run box search=rules --a search   ✨ smart search reading the box (keyword rules, or search=jev)
  photosearch eval run feedback search=refine:examples.json --a search --queries queries.txt
  photosearch eval score tokens70 7 --x 1,2,4 --y 1,3 --first x
  photosearch eval report tokens70

Everything is written to eval/<name>/ in the data folder: run.json, sheets/, judgments.json and report.md.
Sheets can also be judged in the web page (Play → Judge a test) or by an AI agent (MCP), each judge under their own name.
"""
import json, random, re, sqlite3, sys, time
from contextlib import closing
from pathlib import Path

import numpy as np

from . import embed
from .config import DATA
from .images import indexed_preview, open_image, save_jpeg
from .shared import atomic_write, held, managed_path, private_directory, write_json
from .search import SEASONS as SEARCH_SEASONS
from .store import db

EVALS = DATA / "eval"
QUERIES = Path(__file__).with_name("eval_queries.txt")
TOP = 24  # results kept per search: one page


def sample(con, n, seed):
    """The same random photos for the same index and seed. Only photos whose local preview is still on disk, so a
    variant can embed them again."""
    rows = [(u, path, vec) for u, src, revision, vec in con.execute("select uuid, src, revision, vec from photos")
            if (path := indexed_preview(src, revision))]
    random.Random(seed).shuffle(rows)
    return rows[:n]


def unit(M):
    return (M / np.linalg.norm(M, axis=-1, keepdims=True)).astype(np.float32)


def embed_images(paths, tokens, batch=16):
    """Vectors for these images at `tokens` vision tokens, and the seconds the model took."""
    m = embed.model()
    embed.set_vision_tokens(m, tokens)
    vecs, secs = [], 0.0
    try:
        for i in range(0, len(paths), batch):
            ims = [open_image(p) for p in paths[i:i + batch]]
            t = time.time()
            vecs.append(m.encode([{"image": im} for im in ims], batch_size=len(ims), normalize_embeddings=True))
            secs += time.time() - t
            print(f"\r  {tokens} tokens: {i + len(ims)}/{len(paths)}", end="", flush=True)
    finally:
        embed.set_vision_tokens(m, embed.VISION_TOKENS)
    print()
    return np.concatenate(vecs).astype(np.float32), secs


def variant(spec, rows, con, speed):
    """(photo vectors, how a query vector changes to match them, notes) for a variant such as "tokens=70"."""
    kind, _, arg = spec.partition("=")
    base = np.stack([np.frombuffer(r[2], np.float32) for r in rows])
    same = lambda q: q
    if kind == "index" and not arg:
        return base, same, {}
    if kind == "index":
        other = Path(arg) / "index.sqlite"
        if not other.exists():
            sys.exit(f"no index at {other}")
        with closing(sqlite3.connect(other.resolve().as_uri() + "?mode=ro", uri=True)) as o:
            o.execute("pragma trusted_schema=off")
            vec = {u: v for u, v in o.execute("select uuid, vec from photos")}
        missing = [r[0] for r in rows if r[0] not in vec]
        if missing:
            sys.exit(f"{len(missing)} of the sample's photos aren't in {other}; index them there first")
        return np.stack([np.frombuffer(vec[r[0]], np.float32) for r in rows]), same, {}
    if kind == "tokens":
        n = int(arg)
        M, secs = embed_images([r[1] for r in rows], n)
        notes = {"photos_per_s": round(len(rows) / secs, 2)}
        if speed:  # the same photos at the index's own setting, for a fair comparison of speed
            have = int(dict(con.execute("select key, value from meta")).get("vision_tokens", embed.VISION_TOKENS))
            again, secs = embed_images([r[1] for r in rows[:speed]], have)
            notes |= {"speed_sample": speed, f"photos_per_s_at_{have}": round(speed / secs, 2),
                      f"photos_per_s_at_{n}": round(speed / embed_images([r[1] for r in rows[:speed]], n)[1], 2),
                      "index_reproduced_cos": round(float((again * base[:speed]).sum(1).mean()), 4)}
        return M, same, notes
    if kind == "dims":
        n = int(arg)
        return unit(base[:, :n]), lambda q: unit(q[:n]), {}
    if kind == "bits" and arg == "1":  # the sign of each number; the query stays as it is
        return np.sign(base).astype(np.float32) / np.sqrt(base.shape[1]), same, {}
    if kind == "bits" and arg == "8":  # each number rounded to one of 255 steps of its vector's largest
        scale = np.abs(base).max(1, keepdims=True) / 127
        return unit(np.round(base / scale) * scale), same, {}
    sys.exit(f"don't know the variant {spec!r}: use index, index=PATH, tokens=N, dims=N, bits=1 or bits=8")


SEARCH_RULES = ("", "nohub", "check", "rules", "jev", "refine")
SMART = ("search=rules", "search=jev")  # runs whose sheets show each photo's month and whether it's a video


def searcher(spec, con):
    """For a search=... variant: query -> its first TOP uuids over the whole library, ranked as the app ranks them.
    search: as it is; search=nohub: no penalty for photos that match everything; search=check: with Jev's check (✨);
    search=rules or search=jev: with the filters ✨ smart search reads out of the words (smartbox.py), by the keyword
    rules or by Jev, and no check. The filters each search got are kept in top.filters.
    search=refine:FILE reads a JSON object keyed by query with more and less lists of example UUIDs."""
    from . import search as s
    from .checks import CHECK_N, check
    from .smartbox import parse_query
    rule, _, options = spec.partition("=")[2].partition(":")
    if rule not in SEARCH_RULES or bool(options) != (rule == "refine"):
        sys.exit("search variants: search, search=nohub, search=check, search=rules, search=jev, search=refine:FILE")
    examples = {}
    if rule == "refine":
        try:
            examples = json.loads(Path(options).read_text())
            if not isinstance(examples, dict):
                raise ValueError("expected an object keyed by query")
        except (OSError, ValueError) as ex:
            sys.exit(f"couldn't read refinement examples: {ex}")

    def top(q):
        if rule == "nohub":
            res = s.rank(con, embed.embed_query(q), TOP, sounds=True)
        elif rule == "refine":
            group = examples.get(q)
            if not isinstance(group, dict) or group.keys() - {"more", "less"}:
                sys.exit(f"expected more and less example lists for {q!r}")
            try:
                res = s.refine(con, q, TOP, **group)
            except ValueError as ex:
                sys.exit(f"refinement examples for {q!r}: {ex}")
        elif rule in ("rules", "jev"):  # as the page searches once the box is read: the words, and the filters
            try:
                f, _ = parse_query(con, q, reader=rule)
            except Exception as ex:
                sys.exit(f"search=jev needs Jev: a TYPESAFE_API_KEY, and the network ({ex.__class__.__name__})")
            top.filters[q] = {k: v for k, v in f.items() if v}
            split = lambda v: [x.strip() for x in v.split(",") if x.strip()] or None
            res = s.search(con, q, TOP, split(f["exclude"]), person=split(f["person"]), after=f["after"] or None,
                           before=f["before"] or None, kind=f["kind"] or None, months=SEARCH_SEASONS.get(f["season"]))
        else:
            res = s.search(con, q, max(TOP, CHECK_N))
            if rule == "check":
                res, done = check(con, q, res)
                if not done:
                    sys.exit("search=check needs Jev: a TYPESAFE_API_KEY, and the network")
        return [r["uuid"] for r in res[:TOP]]
    top.filters = {}
    return top


def agreement_top(a, b):
    """agreement() for two first pages, when only those are known. A page can be empty: filters can match nothing."""
    return dict(first_same=a[:1] == b[:1], a_first_rank_in_b=b.index(a[0]) + 1 if a and a[0] in b else TOP + 1,
                overlap10=len(set(a[:10]) & set(b[:10])), overlap24=len(set(a) & set(b)))


def agreement(a, b):
    """How alike two rankings (indexes into the sample, best first) are."""
    pos = np.empty(len(b), int); pos[b] = np.arange(len(b))
    return dict(first_same=bool(a[0] == b[0]), a_first_rank_in_b=int(pos[a[0]]) + 1,
                overlap10=len(set(a[:10]) & set(b[:10])), overlap24=len(set(a[:TOP]) & set(b[:TOP])))


def run_directory(name):
    name = str(name)
    if not re.fullmatch(r"[\w-][\w.-]*", name):
        raise ValueError("eval name must start with a letter, number, underscore or hyphen and contain no spaces or slashes")
    return managed_path(EVALS.parent, EVALS.name, name)


def run(name, b, a="index", n=2000, seed=7, k=5, queries=None, speed=0):
    out = run_directory(name)
    if managed_path(out, "judgments.json").exists():
        sys.exit(f"{out} has been judged already; pick another name")
    con = db()
    qs = [q.strip() for q in Path(queries or QUERIES).read_text().splitlines() if q.strip()]
    rng, per = random.Random(seed + 1), []
    whole = [spec.split("=")[0] == "search" for spec in (a, b)]
    if any(whole) and not all(whole):
        sys.exit("compare a search=... variant with another one (e.g. --a search), not with a sample of the index")
    if all(whole):  # rules for ranking: over the whole library, as the app searches
        rows, na, nb, MA, MB = [None] * con.execute("select count(*) from photos").fetchone()[0], {}, {}, None, None
        sa, sb = searcher(a, con), searcher(b, con)
        for q in qs:
            ta, tb = sa(q), sb(q)
            fs = {side: f[q] for side, f in (("filtersA", sa.filters), ("filtersB", sb.filters)) if q in f}
            per.append(dict(q=q, A=ta, B=tb, x=rng.choice("AB"), **fs, **agreement_top(ta, tb)))
    else:
        rows = sample(con, n, seed)
        if not rows:
            sys.exit("the index has no photos whose preview is on disk")
        (MA, qa, na), (MB, qb, nb) = variant(a, rows, con, speed), variant(b, rows, con, speed)
        for q in qs:
            v = embed.embed_query(q)
            ra, rb = np.argsort(-(MA @ qa(v))), np.argsort(-(MB @ qb(v)))
            per.append(dict(q=q, A=[rows[i][0] for i in ra[:TOP]], B=[rows[i][0] for i in rb[:TOP]], x=rng.choice("AB"),
                            **agreement(ra, rb)))
    summary = dict(searches=len(per), first_same=sum(p["first_same"] for p in per),
                   a_first_in_b_top5=sum(p["a_first_rank_in_b"] <= 5 for p in per),
                   overlap10=round(sum(p["overlap10"] for p in per) / len(per), 2),
                   overlap24=round(sum(p["overlap24"] for p in per) / len(per), 2))
    if MA is not None and MA.shape == MB.shape:
        cos = (MA * MB).sum(1)
        summary["cos"] = dict(mean=round(float(cos.mean()), 4), p5=round(float(np.percentile(cos, 5)), 4),
                              min=round(float(cos.min()), 4))
    private_directory(out.parent, restrict_existing=True)
    private_directory(out, restrict_existing=True)
    meta = dict(con.execute("select key, value from meta"))
    captions = a in SMART or b in SMART  # the filters are about when and what kind: judges need to see both
    write_json(managed_path(out, "run.json"), dict(a=a, b=b, photos=len(rows), whole=all(whole), seed=seed, k=k, index=meta,
                                                  notes={a: na, b: nb}, captions=captions, summary=summary, searches=per), indent=1)
    sheets(out, per, k, con, captions=captions)
    print(report(name))


def caption(info):
    """Under a photo on a smart search sheet: its month, and whether it's a video."""
    return (info["date"][:7] if info.get("date") else "no date") + (" · video" if info.get("kind") == "video" else "")


def sheets(out, per, k, con, cell=220, *, captions=False):
    """One JPEG per search: row X and row Y, each that variant's top k numbered 1..k. Which is which is in run.json.
    With captions, each photo has its month and whether it's a video under it."""
    from PIL import Image, ImageDraw, ImageFont
    from .store import media_root, photo_info
    thumbs = managed_path(media_root(con), "thumbs")
    d = managed_path(out, "sheets")
    private_directory(d, restrict_existing=True)
    font, small = ImageFont.load_default(size=24), ImageFont.load_default(size=18)
    below = 26 if captions else 0
    for i, p in enumerate(per, 1):
        info = photo_info(con, p["A"][:k] + p["B"][:k]) if captions else {}
        sheet = Image.new("RGB", (50 + k * (cell + 6), 44 + 2 * (cell + 6 + below)), "white")
        draw = ImageDraw.Draw(sheet)
        draw.text((8, 8), f"{i}. {p['q']}", fill="black", font=font)
        for r, row in enumerate("XY"):
            y = 44 + r * (cell + 6 + below)
            draw.text((14, y + cell // 2 - 12), row, fill="black", font=font)
            side = p["x"] if row == "X" else "AB".replace(p["x"], "")
            for c, u in enumerate(p[side][:k]):
                x = 50 + c * (cell + 6)
                im = open_image(managed_path(thumbs, f"{u}.jpg"), cell)
                sheet.paste(im, (x + (cell - im.width) // 2, y + (cell - im.height) // 2))
                draw.rectangle((x, y, x + 26, y + 24), fill="black")
                draw.text((x + 7, y + 2), str(c + 1), fill="white", font=small)
                if captions:
                    draw.text((x + 4, y + cell + 4), caption(info.get(u, {})), fill="black", font=small)
        save_jpeg(sheet, managed_path(d, f"{i:02d}.jpg"), quality=80)


def load(name):
    try:
        out = run_directory(name)
        run_file = managed_path(out, "run.json")
        j = managed_path(out, "judgments.json")
    except ValueError as ex:
        raise LookupError(f"no eval called {name!r}") from ex
    if not run_file.is_file():
        raise LookupError(f"no eval called {name!r}; start one with `photosearch eval run NAME VARIANT`")
    run_ = json.loads(run_file.read_text())
    return out, run_, json.loads(j.read_text()) if j.exists() else {}


def positions(s, k):
    got = sorted({int(x) for x in s.split(",") if x.strip()}) if s else []
    if any(not 1 <= x <= k for x in got):
        sys.exit(f"photo numbers go from 1 to {k}")
    return got


JUDGE_MAX = 24  # a first name, as for family picks
judge_key = lambda judge: " ".join(str(judge or "").split())[:JUDGE_MAX]  # how a judge's name is kept and looked up


def record(name, n, judge, x, y, first):
    """Save one judge's verdict on sheet n: the numbers (1..k) of the photos that fit in rows X and Y, and whose
    first photo fits better. Returns how many sheets this judge has left. Raises ValueError for a bad verdict."""
    judge = judge_key(judge)
    if not judge:
        raise ValueError("say who's judging")
    out, run_, judged = load(name)
    k = run_["k"]
    if not 1 <= n <= len(run_["searches"]):
        raise ValueError(f"sheets go from 1 to {len(run_['searches'])}")
    if first not in ("x", "y", "same"):
        raise ValueError("first is x, y or same")
    x, y = (sorted({int(i) for i in row}) for row in (x, y))
    if any(not 1 <= i <= k for i in x + y):
        raise ValueError(f"photo numbers go from 1 to {k}")
    with held("judgments"):  # read again: the page and an agent may be judging at once
        judged = load(name)[2]
        judged.setdefault(judge, {})[str(n)] = dict(x=x, y=y, first=first)
        write_json(out / "judgments.json", judged, indent=1)
    return sum(str(i) not in judged[judge] for i in range(1, len(run_["searches"]) + 1))


def score(name, n, x="", y="", first="same", judge="me"):
    """Record which of sheet n's photos fit its search, in each row, and which row's first photo fits better."""
    out, run_, _ = load(name)
    try:
        left = record(name, n, judge, positions(x, run_["k"]), positions(y, run_["k"]), first)
    except ValueError as ex:
        sys.exit(str(ex))
    nxt = next((i for i in range(1, len(run_["searches"]) + 1) if str(i) not in load(name)[2][judge]), None)
    print(f"sheet {n} scored; {left} to go" + (f", next: {out / 'sheets' / f'{nxt:02d}.jpg'}" if nxt else ""))


def runs():
    """Every eval in the data folder, newest first: [{name, searches, k, judges: {judge: sheets judged}}]. Which
    variants they compare stays out until a judge is done, so the judging stays blind."""
    out = []
    for d in sorted(EVALS.glob("*/run.json"), key=lambda f: -f.stat().st_mtime) if EVALS.exists() else []:
        try:
            _, run_, judged = load(d.parent.name)
        except LookupError:
            continue
        out.append(dict(name=d.parent.name, searches=len(run_["searches"]), k=run_["k"],
                        judges={j: len(sc) for j, sc in judged.items()}))
    return out


def rows(p, k):
    """A search's two rows as a judge sees them: {"x": uuids, "y": uuids}."""
    return {"x": p[p["x"]][:k], "y": p["AB".replace(p["x"], "")][:k]}


def sheet(name, n=None, judge=""):
    """Sheet n (or this judge's next one) for judging: the search and rows X and Y, k photos each, with no sign of
    which variant is which; and this judge's verdict, if any."""
    _, run_, judged = load(name)
    per, k, mine = run_["searches"], run_["k"], judged.get(judge_key(judge), {})
    if n is None:
        n = next((i for i in range(1, len(per) + 1) if str(i) not in mine), None)
        if n is None:
            return dict(name=name, done=True, total=len(per))
    if not 1 <= n <= len(per):
        raise LookupError(f"sheets go from 1 to {len(per)}")
    p, r = per[n - 1], rows(per[n - 1], k)
    return dict(name=name, n=n, total=len(per), k=k, q=p["q"], x=r["x"], y=r["y"], captions=run_.get("captions", False),
                verdict=mine.get(str(n)), left=sum(str(i) not in mine for i in range(1, len(per) + 1)))


def tally(run_, scores):
    """One judge's scores, unblinded: {fit: {A, B}, better: {A, B, same}, differ, sheets}."""
    per = run_["searches"]
    fit, better, differ = {"A": 0, "B": 0}, {"A": 0, "B": 0, "same": 0}, 0
    for n, sc in scores.items():
        p = per[int(n) - 1]
        side = {"x": p["x"], "y": "AB".replace(p["x"], ""), "same": "same"}
        for row in "xy":
            fit[side[row]] += len(sc[row])
        if not p["first_same"]:
            differ += 1
            better[side[sc["first"]]] += 1
    return dict(fit=fit, better=better, differ=differ, sheets=len(scores))


def agree(run_, one, two):
    """How two judges compare on the sheets both judged: photos both looked at (a photo in both rows counts once
    per row), and how many they called the same way."""
    k, both, same = run_["k"], 0, 0
    for n in set(one) & set(two):
        for row, shown in rows(run_["searches"][int(n) - 1], k).items():
            both += len(shown); same += len(shown) - len(set(one[n][row]) ^ set(two[n][row]))
    return dict(sheets=len(set(one) & set(two)), photos=both, same=same)


def results(name, judge):
    """The unblinded results, for a judge who has judged every sheet (or anyone, once every judge has finished one)."""
    _, run_, judged = load(name)
    mine = judged.get(judge, {})
    if len(mine) < len(run_["searches"]):
        raise LookupError("judge every sheet first: the results would give away which row is which")
    others = {j: agree(run_, mine, sc) for j, sc in judged.items() if j != judge}
    return dict(name=name, a=run_["a"], b=run_["b"], k=run_["k"], searches=len(run_["searches"]),
                judges={j: tally(run_, sc) for j, sc in judged.items()}, agree=others)


def report(name):
    """What the run found, unblinded, as Markdown. Also written to report.md."""
    out, run_, judged = load(name)
    a, b, s, per, k = run_["a"], run_["b"], run_["summary"], run_["searches"], run_["k"]
    lines = [f"# {name}: {a} vs {b}", "",
             (f"The whole library ({run_['photos']:,} items), {s['searches']} searches." if run_.get("whole") else
              f"{run_['photos']} random photos (seed {run_['seed']}), {s['searches']} searches."), "",
             f"| {a} vs {b} | Result |", "|---|---|",
             f"| Same photo first | {s['first_same']} of {s['searches']} searches |",
             f"| {a}'s first photo in {b}'s top 5 | {s['a_first_in_b_top5']} of {s['searches']} |",
             f"| Top 10 in common | {s['overlap10']} on average |",
             f"| First {TOP} in common | {s['overlap24']} on average |"]
    if "cos" in s:
        c = s["cos"]
        lines.append(f"| Cosine between their vectors | {c['mean']} on average (5% below {c['p5']}, lowest {c['min']}) |")
    for spec, notes in run_["notes"].items():
        if notes:
            lines.append(f"| {spec} | " + ", ".join(f"{key}: {v}" for key, v in notes.items()) + " |")
    for judge, scores in judged.items():
        t = tally(run_, scores)
        fit, better, differ = t["fit"], t["better"], t["differ"]
        lines += ["", f"Judged blind by {judge}: {len(scores)} of {len(per)} searches.", "",
                  f"| | {a} | {b} |", "|---|---|---|",
                  f"| Top-{k} photos that fit the search (of {len(scores) * k}) | {fit['A']} | {fit['B']} |",
                  f"| Better first photo, of the {differ} searches where it differs | {better['A']} | {better['B']} |",
                  f"| About as good | {better['same']} | |"]
    names = list(judged)
    for i, j1 in enumerate(names):
        for j2 in names[i + 1:]:
            g = agree(run_, judged[j1], judged[j2])
            if g["sheets"]:
                lines += ["", f"{j1} and {j2} both judged {g['sheets']} sheets and called {g['same']} of "
                              f"{g['photos']} photos the same way ({g['same'] / g['photos']:.0%})."]
    text = "\n".join(lines) + "\n"
    with atomic_write(managed_path(out, "report.md"), "w") as f:
        f.write(text)
    return text


def cmd_eval(a):
    if a.what == "run":
        try:
            run(a.name, a.b, a.a, a.photos, a.seed, a.k, a.queries, a.speed)
        except ValueError as ex:
            sys.exit(str(ex))
    elif a.what == "known-items":
        from . import known_items
        try:
            print(json.dumps(known_items.report(a.tasks, a.trials, a.depth), indent=2))
        except (OSError, ValueError) as ex:
            sys.exit(str(ex))
    elif a.what == "score":
        score(a.name, a.n, a.x, a.y, a.first, a.judge)
    else:
        print(report(a.name), end="")
