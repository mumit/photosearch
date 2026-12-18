"""The smart search box: filters (photo or video, season, dates, no people, no selfies) read out of plain words. With a
TypeSafe key Jev can read them. Local-only mode and provider errors use keyword rules on this Mac. On 40 searches
their author never saw, the rules got 196 of 200 answers right and Jev 198 (FINDINGS.md, Smart search without Jev)."""
import json, os, re, urllib.request
from calendar import monthrange
from collections import defaultdict
from datetime import date, timedelta
from unicodedata import category, normalize

from .config import ROOT
from .search import SEASONS
from .text import split_quotes

JEV_URL = "https://api.typesafe.ai/v1/systemone"
JEV_RESPONSE_MAX = 256 * 1024
# Cut-offs picked on 20 labelled queries, then checked on 20 fresh ones (95/100 answers right).
NO_PEOPLE_P, NO_SELFIES_P, CHOICE_P = 0.7, 0.85, 0.6
JEV_QUESTIONS = {
    "kind": {"type": "choice", "instructions": "Does the user want photos, videos, or either?",
             "criteria": {"photo": "explicitly asks for photos/pictures only", "video": "asks for videos, clips or footage",
                          "either": "doesn't say"}},
    "season": {"type": "choice", "instructions": "Which season of the year does the search mention?",
               "criteria": {"none": "no season mentioned", "spring": "spring", "summer": "summer", "autumn": "fall or autumn",
                            "winter": "winter"}},
    "when": {"type": "choice", "instructions": "What time period does the search ask for?",
             "criteria": {"any": "no time period", "this year": "this year", "last year": "last year",
                          "a named year": "a specific year like 2019",
                          "recent": "recently, lately, the last few weeks or months",
                          "long ago": "years ago, when the kids were little, old photos"}},
    "no_people": {"type": "noul", "instructions": "Does the user want photos WITHOUT people in them?"},
    "no_selfies": {"type": "noul", "instructions": "Does the user want to EXCLUDE selfies?"},
}


def jev_key():
    """TYPESAFE_API_KEY from the environment, or from a .env file next to data/ (config.ROOT)."""
    if os.environ.get("TYPESAFE_API_KEY"):
        return os.environ["TYPESAFE_API_KEY"]
    f = ROOT / ".env"
    for line in f.read_text().splitlines() if f.exists() else []:
        if line.strip().startswith("TYPESAFE_API_KEY="):
            return line.split("=", 1)[1].strip().strip("'\"")
    return None


def local_only(requested=False):
    return requested or os.environ.get("PHOTOSEARCH_LOCAL_ONLY", "").strip().lower() in {"1", "true", "yes", "on"}


def jev_enabled(requested=False):
    return not local_only(requested) and bool(jev_key())


class NoJevRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise OSError("Jev returned a redirect")


def jev_request(state, questions):
    """Send only the given state and questions to the configured Jev endpoint."""
    key = None if local_only() else jev_key()
    if not key:
        raise ValueError("Jev is disabled or has no API key")
    req = urllib.request.Request(JEV_URL, method="POST", headers={"Authorization": f"Bearer {key}",
                                                                  "Content-Type": "application/json"},
                                 data=json.dumps(dict(model="jev-latest", state=state, questions=questions)).encode())
    with urllib.request.build_opener(NoJevRedirects()).open(req, timeout=4) as response:
        data = response.read(JEV_RESPONSE_MAX + 1)
    if len(data) > JEV_RESPONSE_MAX:
        raise ValueError("Jev response is too large")
    answers = json.loads(data)["answers"]
    return {name: check_answer(answers[name], question) for name, question in questions.items()}


def probability(value):
    if type(value) not in (int, float) or not 0 <= value <= 1:
        raise ValueError("Jev returned an invalid probability")
    return value


def check_answer(answer, question):
    if question["type"] == "noul":
        return {"noul": probability(answer["noul"])}
    choice = answer["choice"]
    if choice not in question["criteria"]:
        raise ValueError("Jev returned an unknown choice")
    return {"choice": choice, "confidence": probability(answer.get("confidence", 1))}


def ask_jev(text):
    text = provider_text(text)
    if not text:
        raise ValueError("Jev needs unquoted search words with unambiguous quotation marks")
    return jev_request(text, JEV_QUESTIONS)


# The keyword rules (experiments/smart-search/ has the first version, as measured). Change them only with a new set of
# fresh searches to check them on: the ones they were measured on have been seen.
NOT = r"\b(no|not|without|minus|skip|but not|except)( the| any)? "
LAST_SEASON = re.compile(r"\blast (spring|summer|fall|autumn|winter)\b", re.I)


def _kind(q):
    if re.search(r"\b(only|just) (the )?(photos?|pictures?|pics?|stills?)\b|\bphotos? only\b|" + NOT + r"(videos?|clips?|movies?)\b", q, re.I):
        return "photo"
    if re.search(r"\b(only|just) (the )?(videos?|clips?)\b|\bvideos? only\b|" + NOT + r"(photos?|pictures?|pics?)\b", q, re.I):
        return "video"
    q = re.sub(r"\bvideo ?games?\b|\bmovie (night|theat(er|re)|poster|tickets?)\b|\bat the movies\b", "", q, flags=re.I)
    if re.search(r"\b(videos?|vids?|clips?|footage|movies?|filmed|filming|recordings?|recorded)\b", q, re.I):
        return "video"
    return "either"


def _season(q):
    for s, pat in (("spring", r"\bspring(time)?\b(?! (roll|water|onion))"), ("summer", r"\bsummer(time|s)?\b"),
                   ("autumn", r"\bautumn\b|\bfall\b(?! (down|over|off|asleep))"), ("winter", r"\bwinter(time|s)?\b")):
        if re.search(pat, q, re.I):
            return s
    return "none"


def _when(q, today):
    if re.search(r"\bthis (year|spring|summer|fall|autumn|winter)\b", q, re.I):
        return "this year"
    if re.search(r"\blast (year|yr)\b|\ba year ago\b", q, re.I):
        return "last year"
    if m := LAST_SEASON.search(q):
        _, before = last_two(m.group(1).lower(), today)
        return "this year" if date.fromisoformat(before).year == today.year else "last year"
    if re.search(r"\b(recent(ly)?|lately|latest|newest|this (month|week)|(last|past) (few |couple( of)? )?(days|weeks?|months?))\b",
                 q, re.I):
        return "recent"
    if re.search(r"\b(years ago|long ago|ages ago|back in the day|old (photos?|pictures?|pics?|videos?)|"
                 r"when (the )?(kids|someone|we|i|they|he|she) (were|was) (a )?(little|young|small|tiny|bab(y|ies)|toddlers?|kids?))\b",
                 q, re.I):
        return "long ago"
    return "any"


def _no_people(q):
    return bool(re.search(r"\b(no|without|w/o|minus|free of|zero) (any )?(people|persons?|humans?|anyone|anybody|crowds?|faces?|"
                          r"one in (it|them))\b|\bnobody\b|\bno one\b|\bpeople-?free\b|\bempty\b|\bdeserted\b|"
                          r"\bjust (the )?(scenery|landscapes?|views?)\b", q, re.I))


def _no_selfies(q):
    return bool(re.search(r"\b(no|without|not|skip|exclude|excluding|minus|except|but no|leave out|other than) "
                          r"(the |any |my )?(selfies?|self[- ]portraits?)\b", q, re.I))


def read_words(text, today=None):
    """JEV_QUESTIONS answered by the keyword rules, in Jev's shape (choices are sure, yes/no is 1 or 0)."""
    choice = lambda c: dict(choice=c, confidence=1.0)
    return dict(kind=choice(_kind(text)), season=choice(_season(text)), when=choice(_when(text, today or date.today())),
                no_people=dict(noul=float(_no_people(text))), no_selfies=dict(noul=float(_no_selfies(text))))


def name_normalize(value):
    value = normalize("NFKC", value).translate(str.maketrans("’‘‐‑", "''--"))
    return " ".join("".join(c for c in value if category(c) != "Cf").split())


def name_mask(con):
    """Prepare a mask for tagged names and first names in this library."""
    people = sorted({p for (j,) in con.execute("select distinct persons from photos") for p in json.loads(j) if p.split()},
                    key=lambda name: (-len(name), name))
    aliases = defaultdict(set)
    for person in people:
        if name := name_normalize(person).casefold():
            aliases[name].add(person)
            aliases[name.split()[0]].add(person)
    if not aliases:
        return lambda text: ([], text)
    names = sorted(aliases, key=lambda name: (-len(name), name))
    pattern = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, names)) + r")(?!\w)")

    def redact(text):
        text = name_normalize(text)
        offsets = [i for i, c in enumerate(text) for _ in c.casefold()] + [len(text)]
        found, parts, start = set(), [], 0
        for match in pattern.finditer(text.casefold()):
            matches = aliases[match[0]]
            if len(matches) == 1:
                found.update(matches)
            parts.extend((text[start:offsets[match.start()]], "someone"))
            start = offsets[match.end()]
        parts.append(text[start:])
        return [p for p in people if p in found], "".join(parts)

    return redact


def mask(con, text):
    """Mask names and return the people identified unambiguously for local filtering."""
    return name_mask(con)(text)


def provider_text(text):
    """Use only unquoted words from a query whose quotation marks are unambiguous."""
    _, words, safe = split_quotes(text)
    return words if safe else ""


def last_two(season, today):
    """(after, before) for "last summer": in November that's this year's summer to some and last year's to others,
    so both, the latest one that's over and the one before it. A winter runs from December into the next year."""
    months = SEASONS["autumn" if season == "fall" else season]
    end_month = months[-1] % 12 + 1
    before = date(today.year, end_month, 1)
    if today < before:
        before = before.replace(year=before.year - 1)
    after = date(before.year - 1 - (months[0] >= end_month), months[0], 1)
    return after.isoformat(), before.isoformat()


def parse_query(con, text, today=None, reader="auto", local=False):
    """Turn "Sam at the beach last summer, no selfies" into search filters, and who read them ("jev" or "rules").
    Names and years are found locally. Jev can read the query with indexed names masked. The rules handle local
    searches and provider errors. reader="rules" or "jev" selects a provider for evals, where a disabled or failed
    Jev raises an error."""
    today = today or date.today()
    _, text, safe = split_quotes(text)
    found, masked = mask(con, text) if text else ([], "")
    a, by = None, "rules"
    if reader == "jev":
        if not jev_enabled(local):
            raise ValueError("Jev is disabled or has no API key")
        if masked and safe:
            a, by = ask_jev(masked), "jev"
    elif masked and safe and reader == "auto" and jev_enabled(local):
        try:
            a, by = ask_jev(masked), "jev"
        except Exception:  # offline, a bad key, a rate limit: the rules still read it
            pass
    a = a or read_words(masked, today)
    pick = lambda k: a[k]["choice"] if a[k].get("confidence", 1) >= CHOICE_P else None
    f = dict(person=", ".join(found), kind="", after="", before="", season="", exclude="")
    if pick("kind") in ("photo", "video"):
        f["kind"] = pick("kind")
    if pick("season") in SEASONS:
        f["season"] = pick("season")
    year = re.search(r"\b(19[5-9]\d|20\d\d)\b", text)
    last = LAST_SEASON.search(text)
    when = "a named year" if year else pick("when")
    y = int(year.group(1)) if year else {"this year": today.year, "last year": today.year - 1}.get(when)
    if last and not year:  # either of the two readings, whoever read the words
        f["after"], f["before"] = last_two(last.group(1).lower(), today)
        f["season"] = f["season"] or ("autumn" if last.group(1).lower() == "fall" else last.group(1).lower())
    elif y:
        f["after"], f["before"] = f"{y}-01-01", f"{y + 1}-01-01"
        if when == "this year":
            f["before"] = ""
    elif when == "recent":
        f["after"] = (today - timedelta(days=120)).isoformat()
    elif when == "long ago":
        year = today.year - 5
        f["before"] = today.replace(year=year, day=min(today.day, monthrange(year, today.month)[1])).isoformat()
    f["exclude"] = ", ".join(x for x, q, p in (("people", "no_people", NO_PEOPLE_P), ("a selfie", "no_selfies", NO_SELFIES_P))
                             if a[q]["noul"] > p)
    return f, by
