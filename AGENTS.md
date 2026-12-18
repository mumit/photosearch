# Notes for coding agents

Read this before working on photosearch. [README.md](README.md) covers what the app does and how to use it. This file covers how I'd like you to work on it.

## Rules

- **Never write to my real Photos library** unless I ask for that specific change. Anything that adds to an album, imports or deletes goes to a demo library, or waits for me.
- **Never capture the whole screen.** A full-screen capture once showed my mail and calendar. Record one window (`screencapture -v -l<window id>`) or a headless browser page.
- **Nothing goes public without my yes.** This includes pushing, posting, publishing and sharing. I post on social media myself.
- **Keep secrets out of output and git.** My TypeSafe Jev key is `TYPESAFE_API_KEY`, in the environment or a git-ignored `.env`. Don't print it.
- **Photos shown in public come from the demo library only,** and every one is checked by eye at full size first. See [demo/README.md](demo/README.md).
- **No login items or background services** (launchd) unless I ask.
- Commit only when I ask, in conventional-commit style (`feat(galaxy): …`, `fix(mcp): …`).

## Layout

| Path | What it is |
|---|---|
| `src/photosearch/` | The package. `cli.py` has the commands, `server.py` the web app, `mcp_server.py` the tools AI agents use, `embed.py` the model. |
| `src/photosearch/evals.py` | `photosearch eval`: measures a change to the index (vision tokens, shorter or compressed vectors) or to how search ranks (`search=...`), judged blind (Play → Judge a Test, MCP, or the terminal). Use it for any experiment with the model. |
| `src/photosearch/web/` | The page: `index.html`, `app.css`, `js/*.js`. Re-read on every request, so no build step. |
| `FINDINGS.md` | What experiments found and how each setting was chosen. Add a section for each new one. |
| `tests/` | pytest, on a made-up library with a fake model. GitHub runs the fast ones on every push to main and every pull request (`.github/workflows/tests.yml`). |
| `demo/` | The launch video as a [reshoot](https://github.com/mumit/reshoot) project: `reshoot run reshoot.toml`, then `sh finish.sh RUN` for the Photos window. Its README is the step-by-step guide. |
| `data/` | My index, thumbnails and logs. Git-ignored and personal. |
| `data-demo/` | The demo library's index and launch takes. Git-ignored. |

`PHOTOSEARCH_DATA` points the app at another data folder, such as `data-demo`.

## Commands

```bash
uv run pytest                 # fast synthetic tests
uv run pytest -m browser      # headless-Chrome tours of the page (slow)
uv run photosearch serve      # the web app on localhost:8765
PHOTOSEARCH_DATA=data-demo uv run photosearch serve --demo --port 8766   # presenter mode on the demo index
```

## State machines

Things that several parties move (an index job, what the page says about the index, a fetch, a recreation, a
story's author) each have a machine (`states.Machine`) in the module that moves them: `watch.INDEX_JOB` and
`watch.STAGE`, `startup.STARTUP`, `photos_app.FETCH`, `recreate.RECREATE`, `stories.AUTHOR`. `photosearch states` prints them all.
A game in the page has its own, `GAME` in play.js.

- **Move a state with its machine** (`Machine.next(state, event)`), not by writing the new value: a move the machine
  doesn't have raises ValueError saying what it can do instead, which the page shows (a 400) and an agent reads.
- **Declare a machine only where the code moves it through one.** A machine nothing checks is a comment that
  drifts. Add it to `states.machines()`; `tests/test_states.py` checks each is whole and its `where` exists.
- **The page doesn't work out a state itself** when the server can: `/api/indexing` sends the index stage, and the
  banner only shows it. Agents get the same stage from `library_overview`.

## Pitfalls

- **Photos and AppleScript hang when called from a worker thread** (the MCP server, the web server). Run them in a subprocess: `make_album` calls `photosearch add-to-album`, and full-size fetches call `photosearch fetch`. A regression once made `make_album` hang for 120 s.
- **Tests must not start Photos-touching subprocesses.** The subprocess escapes the tests' fakes and reaches the real library. `serve` starts `photosearch index` for new photos (`watch.py`): the tests replace `watch.start`, and start servers with `make_server`, not `cmd_serve`.
- **Two scripts driving Photos at once can stall it** until it's force-quit. Album adds and Spotlight hold the
  `photos-app` lock and PhotoKit work holds `photokit` (`shared.user_held`), across processes and data folders. Take a lock
  before starting a time limit, in the parent, as `fetch_in_subprocess` does: waiting for it isn't the child's time.
- **`serve`, `photosearch-mcp` and the commands write the same files.** Change a JSON file in `data/` with
  `shared.updating` (read, change, write back, under a lock) or `shared.write_json`, never `write_text`.
- **Torch on MPS crashes the process if two threads encode at once.** Model startup and `embed.encoding` hold the same lock.
- **My dates for undated photos live in the `redated` table.** `photosearch index` rewrites `photos.date` from Photos, then `dates.apply` puts mine back. Anything else that rewrites dates must do the same.
- **`index` also reads new videos on the Mac** (videos.py), which loads the model's audio encoder. `--no-videos` skips that; `--limit` trials skip it too.
- **`serve` reads local videos in its own low-priority process.** The watcher gives photo indexing priority. The worker holds the index lock, commits each video separately, and leaves iCloud downloads to `photosearch videos --icloud`.
- **PhotoKit crashes (SIGSEGV, in pyobjc) exporting an edited video.** `videos --icloud` downloads originals, in a `photosearch download-videos` process, so a crash costs one video, not the run.
- **Apple's Vision can stop answering mid-run,** inside its text recognizer, where even ^C can't reach. `text` reads in
  `photosearch read-text` processes and stops one that takes over 30 s on a photo, so a hang costs one photo.
- **PhotoKit downloads stay in the Photos library.** `fetch` and `videos --icloud` leave each original on disk in Photos until it frees space, so a big run uses many GB.
- **Vectors from different settings don't mix.** The index records its model and vision tokens and refuses others.
  Use `index --rebuild` to switch settings while keeping the old index live and preserving authored data.
- **The page's scripts share one global scope.** A name declared in two of them (`go` in core.js and play.js, once)
  stops the second script entirely; a fast test (`test_the_pages_scripts_dont_declare_a_name_twice`) catches it.
- **Headless Chrome won't go below a 500 px window.** For phone layouts, use `Emulation.setDeviceMetricsOverride` and check that `innerWidth` equals the target width.
- **VHS throws away the whole recording when a `Wait` times out,** so the Claude take uses a fixed `Sleep`.
- **The Jev model's yes/no answers need cut-offs of 0.7 to 0.85, not 0.5.** Measure on labelled examples before relying on a new question.

## Direction

I want it fun first: for me now, maybe for my family later. Keep the page usable on phones. LAN sharing (`serve --lan`) is opt-in and stays off by default. For yes/no or pick-one decisions, I prefer cheap decision models (Jev) to a generative LLM, measured first.

What to build next is in [ROADMAP.md](ROADMAP.md). Keep it current: move items to Done when they ship.

## Open work

Update this section when something finishes or starts.

- **Security review:** local hardening and regression tests on `fix/security-review`. Use synthetic data.
  Cover nested OCR quotes, metadata in older cached images and guest access after restoring a tab.
  Verify guest access, session rotation, offline maps, provider payloads and packaged assets before release.
  See [Security and privacy](docs/security.md).
- **Refine search:** examples belong to the current search only. Keep them out of URLs, albums and remote checks.
- **Rediscover:** Surprise me respects memory preferences. Test empty selections and repeat behavior on synthetic photos.
- **Keyboard and phone access:** test suggestion selection, filter dismissal and viewer focus on desktop and
  phone in headless Chrome. VoiceOver and real-device checks remain open.
- **Search latency:** the [end-to-end benchmark](FINDINGS.md#end-to-end-search-latency) uses generated thumbnails
  and an optional offline query encoder. An empty clip index skips sound baselines.
- **SQLite date and quick indexes:** built. Existing indexes migrate at open. Date-filtered ranking keeps row
  order for equal scores. See the [synthetic benchmark](FINDINGS.md#sqlite-indexes-for-dates-and-quick-vectors).
- **Search cache revisions:** built. SQLite updates cache revisions with photo, corrected-date and video moment
  writes. Regression tests cover rollbacks, separate readers and rebuilds. See the [synthetic timings](FINDINGS.md#vector-cache-revisions-and-photo-details).
- **Duplicate review:** built. Corrected dates and replaced thumbnails invalidate cached groups. See the
  [synthetic scan benchmark](FINDINGS.md#cold-duplicate-scans) for timings and peak memory at 17k and 100k photos.
- **Safe rebuilds:** built. Use `store.media_root(con)` for derived media so readers follow the active index
  after a rebuild. Keep saved choices in the data folder.
- **Scoped family sharing:** built and tested on synthetic collections. `serve --lan` can limit guests to one Apple
  Photos album, smart album, or saved story while the Mac keeps its normal views. A collection keeps its creation ID
  through edits. A replacement requires resharing. Smart albums use the search evaluator and share a fixed selection
  unless the owner opts into live matches. An uncalibrated semantic album keeps only its visible pins until reviewed.

- **Local video indexing while serving:** built. The page, CLI and MCP report coverage and missing ffmpeg. Tested with synthetic videos.
- **Search startup progress:** built. Serve answers while it loads the model and prepares labels, with status and a local Retry.

- **Around this photo:** built and tested on synthetic photos and videos. The large view shows the closest photos by capture time and keeps the original search in place.
- **Memory preferences:** built. Owner-only settings in `memory.json` filter automatic suggestions across views.
  Deliberate search and saved stories stay available. Quiet Home and reduced-motion playback work in headless Chrome.
- **Keep this day:** built and tested with synthetic photos. Around on the Mac can turn an anchor into a private
  story with a guest preview and manual search for uncertain dates. Saving does not fetch or share.

- **Photos automation locks:** built. Demo and real indexes, checkouts and installed copies share the same macOS user locks.


- **Known-item search evaluation:** built. The [demo pilot](FINDINGS.md#known-item-search-pilot) used thumbnail-informed
  queries. A human trial using the [paired comparison protocol](docs/known-item-evaluation.md) has yet to run.
- **Launch posts:** Highlight important changes so I can post those to X/LinkedIn. The 0.4.0 posts and media
  (`demo/whats-new-0.4.0.toml`, run accepted Dec 18) are in my launch folder (`release-0.4.0.md`), not posted yet.
- **PyPI package:** done. 0.4.0 is on PyPI (tag `v0.4.0`, Dec 18; 0.1.0 was the first); `uv tool install photosearch`, then `photosearch update`. An installed copy keeps its index in `~/Library/Application Support/photosearch/`. Each release: README → Releasing (the upgrade test uses synthetic files from the last tag; keep real libraries out of rehearsals), with the token in `.env` (`UV_PUBLISH_TOKEN`; don't print it).
- **Launch video with reshoot:** done. `demo/` records the Oct 15 video again, with ? Why and Then and Now added, and replaces `tools/launch` and `tools/director`. I accepted the final on Oct 28. Posts for it and the short cut of what's new are drafted in my launch folder (`whats-new.md`), not posted yet.
- **Demo leftovers:** the demo Photos library, its import folder, `data-demo/` and a separate Claude config folder for the demo takes are still on disk. I haven't decided whether to keep them. Before the demo library is deleted, Photos must be switched back to my library (hold Option while opening Photos).
- **Date detective:** done. 851 of 1,042 undated photos are dated; the rest are small loose groups.
- **Then and now:** done (Play → Then and Now, `thennow.py`): same spot and same person.
- **Recreate this:** built (Play → Recreate This, `recreate.py`, ROADMAP item 1). Waiting on me to take one again, so the match cut-off can be checked.
- **Video search:** done. All 752 videos are read; `index` reads new local ones, and `videos --icloud` the rest. `SOUND_AT` was set from my marks by ear (`data/sound-marks.json`, README → Videos).
- **Clutter sweep:** built (Albums → Tidy up → Clutter and private photos). Sending a kind to Photos isn't tried on my library yet. Screenshots now come from Photos' own marks (163).
- **Why did this match:** done (? Why in the big photo view, `photosearch why`, `why.py`). A post is drafted.
- **Family picks:** built (♡ Love in the big photo view, `picks.py`). Not tried by the family on phones yet.
- **Quick first index:** done (`index --quick`, about 4× faster; the next `index` redoes those photos at full quality, newest first).
- **Jev checks results:** done (`checks.py`, part of ✨ smart search). Judged by Claude alone; worth a second judge.
- **Photo book:** built (📖 on a story, `photosearch book`, `book.py`). Not printed yet: worth one real print before trusting the layout and the 150 dpi cut-off.
- **Story revisions:** built. Generated previews are read-only, and web and agent saves use the same per-story
  lock. A stale browser edit stays in that browser for recovery. Hidden story entries keep their slots and captions.
- **Gifts an agent makes:** built. Stories of any photos (`story-…`), `make_book` and `make_calendar` for agents, and
  calendars (`photosearch calendar`, 📅 on a year). Not tried with an agent on my library or printed yet.
- **Index recovery:** built. A failed OCR request leaves the item eligible for retry. A rebuild must preserve prior
  OCR coverage. Broken media links allow incremental indexing but defer removals until a complete scan.
- **Folder identity:** built. Whole-file hashes distinguish near-identical files. The first scan of an older
  folder index reads each file once and keeps legacy IDs when the source can be identified.
- **Folders of photos:** done (`folders.py`, `geonames.py`): `index --library FOLDER` indexes a folder not in Photos,
  measured against Photos on the demo library (FINDINGS.md). Not tried on a real folder of scans or RAW files yet.
- **New photos while serving:** done (`watch.py`): `serve` indexes them by itself, and on a fresh install starts the
  first index itself, with progress on the page, and carries on one that stopped part way. Tried end to end on the
  demo library, not yet on a fresh Mac. The published index generation refreshes open pages. Source verification
  is reported separately, and `--pause-lan-when-stale` can pause guests while verification is pending.
- **Library visibility:** built. The index removes Hidden and Recently Deleted items and their cached media after
  a successful scan. The watcher checks for removals and indexes restored items. Tested with synthetic libraries.
- **Edited assets:** built. Indexing detects a new revision, clears the photo's derived media and re-indexes it under
  the same ID. Tested with synthetic Photos assets, including an interrupted refresh.
- **Explicit state machines:** done (`states.py`, `photosearch states`). The index job, recreation, story author and
  game are moved only through their machines; the index stage and fetches are checked by name.
- **Local-only smart search:** built. The browser, `serve --local-only` and `PHOTOSEARCH_LOCAL_ONLY=1` can use keyword rules and skip Jev checks with a key present.
- **Warm search ranking:** measured. Cached video frame lookups and photo penalties speed up the
  [synthetic ranking benchmark](FINDINGS.md#warm-search-ranking). The dense tests compare scores, order and moments.
- **Smart search without a key:** done. Keyword rules read the search box on the Mac when there's no Jev key, close
  to Jev (FINDINGS.md, Smart search without Jev); Jev still reads it with a key, and checking the results still
  needs Jev. Never train a model on Jev's answers (TypeSafe's terms). The `box` and `box-jev` evals in `data/eval/`
  wait for me as a second judge. Quoted OCR terms stay local. Person and place filters use normalized literal
  substrings, and `PHOTOSEARCH_HEMISPHERE=south` shifts the seasons.
- **Metadata reads:** measured. Compact indexes serve person and place filters, the tag lists Smart Search masks,
  and video totals. The [storage benchmark](FINDINGS.md#sqlite-metadata-reads) compares them with split vectors.
- **Use as portrait:** done (👤 Portrait, `people.py`). Face crops need `index` to have run once since (it reads where each face is).
- **Judge a test:** built (Play → Judge a Test). The `jev` and `hubs` tests in `data/eval/` wait for me as a second judge.
- **Words in photos:** done (`text.py`, searches in "quotes"). An automatic boost was measured and made search worse (FINDINGS.md).
- **Vision tokens:** done. 70 tokens is 4.7× faster, changes the first result in more than half of searches, but is only slightly worse when judged by eye (see FINDINGS.md). 280 stays the default.
- **First full-quality MPS index:** built. A first index at 280 tokens publishes every four photos by default.
  [Synthetic benchmark](FINDINGS.md#first-full-quality-index-on-mps).
