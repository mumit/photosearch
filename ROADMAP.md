# Roadmap

What to build next, in order. Move an item to **Done** when it ships, with its commit. New ideas go under **Later**.

## Next

**Before 0.4.0** — Review [security and privacy](docs/security.md) against the release build. Exercise
pairing, revocation, guest permissions and local-only search with a synthetic library.

**Next release after 0.4.0** — Prioritize encrypted family sharing. Make it easy to verify the Mac's
identity when pairing a phone. Test certificate renewal, device revocation and recovery on real phones
with a demo library. Keep sharing opt-in and make connection security visible on both devices.

### 1. Recreate this

**Built, waiting on a real recreation:** Play → Recreate This (`recreate.py`). Ideas are old posed photos of one or
two named people; picks go on a list in this index; a newer photo of the same person that looks alike (0.80) is
offered as the new shot to confirm. The 0.80 is a guess until a real recreation is matched.

**Done when:** a photo I took again is found and shown with the old one.

### 2. Finding a photo from memory

Compare the time it takes to open a particular photo or video moment, including searches where the first
page misses. Record query changes and whether refinement helped. Use the [paired trial](docs/known-item-evaluation.md).
The thumbnail-informed pilot and synthetic timings answer different questions.

## Later

- Try an image from outside the library or a selected region as an example. Evaluate both against whole-photo refinement.

**Experiments with the model** (measure each with `photosearch eval`):
- **Learn from ✕ and ☆:** train a small adjustment applied to every search from smart-album feedback.

## Done

- Refine a word search with positive and negative examples, undo a choice or restore the original results.
  When filters leave no matches, relax one and use Back to restore it.
- Surprise me opens one memory from Rediscover while respecting muted suggestions.
- Search suggestions expose keyboard selection. The viewer keeps keyboard focus while open and restores it on exit.
- [Search timing](FINDINGS.md#end-to-end-search-latency) covers form submission to the first visible row.
  A search with no video moments skips the sound baseline calculations.
- Test servers and headless Chrome bind OS-assigned ports. A synthetic 0.3.0 library checks upgrades across
  database connections and restarts.

- SQLite uses compact indexes for quick-vector counts, date ranges and placeholder dates. Existing databases
  migrate when opened. [Synthetic benchmark](FINDINGS.md#sqlite-indexes-for-dates-and-quick-vectors).

- Search caches follow SQLite revisions and stay current after in-place edits or rebuilds. Result cards look up
  placeholder dates through the date index. [Synthetic benchmark](FINDINGS.md#vector-cache-revisions-and-photo-details).

- Tidy up refreshes duplicate groups when a date or thumbnail changes. On 100,000 synthetic photo vectors,
  the [cold scan](FINDINGS.md#cold-duplicate-scans) took 49% less time and used 57% less peak memory.

- After a successful scan, Hidden and Recently Deleted items leave the index and media cache for the owner and
  signed-in guests. Restoring an item brings back its saved choices after indexing.

- Scoped family sharing: share one Apple Photos album, Photosearch smart album, or saved story on home Wi-Fi.
  Guests browse, search, and love photos in that collection. A share survives ordinary edits. Sharing a replacement
  collection requires a fresh passcode, even when it has the same name.
  Smart album shares keep a fixed selection by default. The Mac can preview the exact selection and see what would
  change before enabling live matches. Smart album criteria use the search evaluator for quoted text, exclusions
  and video moments.

- While serving, local videos get searchable sound and later frames in low-priority batches. Completed batches survive a restart, status reports coverage and missing ffmpeg, and iCloud downloads still need an explicit command.

- Folder libraries use whole-file hashes to distinguish files with matching prefixes and suffixes. Copies and
  moves keep their ID, and old IDs are kept when their original file can be identified.

- `photosearch index --rebuild` checks for a complete scan and re-reads previously searchable text before publishing.
  It keeps saved dates, stories, picks and other choices. `photosearch thumbs` repairs missing and corrupt JPEGs,
  and the watcher retries skipped previews in small batches.

- The page opens during model startup and label preparation. Startup progress and failures are visible on the page, in `status`, and through MCP. Retry from the Mac's page.

- Around this photo: from the large view on desktop or phone, browse photos and videos before, after, or at the
  same capture time. Widen the window and return to the original photo without moving the search results.
- Memory preferences: mute a photo, person, place or date range from suggestions, restore any rule and start with quiet Home.
- Keep this day: turn the open photo into a short editable private story from Around, with manual picking for unknown
  dates, a guest selection preview, and a return to the original photo.

- Photos automation and PhotoKit operations share per-user locks across indexes. Registry updates lock beside the shared registry file.

- Edits and crops refresh the search index and cached media under the same photo ID. Names and file moves update source paths, and an interrupted refresh carries on at the next index run.

- Known-item search evaluation: `photosearch eval known-items` reports exact photo and video-moment rank and
  success@10. Its paired trial report compares time to open and reformulations across tools. The repo tests use
  synthetic targets and observations. The [demo pilot](FINDINGS.md#known-item-search-pilot) found all eight
  targets in the top ten. [Timed comparisons](docs/known-item-evaluation.md) with people searching from memory remain open.

- Folders of photos, not just Apple Photos: `photosearch index --library FOLDER` indexes every photo and video under a folder, read like Photos (`folders.py`): EXIF dates, time zones and GPS, places named on the Mac from GeoNames (`geonames.py`), labels from Apple's Vision, albums from subfolders, RAW through ImageIO. Albums and Tidy up make folders of links, and the page hides what needs names. Measured against Photos on the demo: the same town for 87% of photos, about as many labels, and search as good, judged blind (FINDINGS.md, Folders of photos).

- A first run without waiting: on a fresh install, `serve` starts the first index itself (quick, newest first), the page shows how far it has got and searches what's read so far, and says why if it can't read Photos. Quick photos are then redone at full quality while serving. An `index` that `serve` started now stops when `serve` does, even if `serve` is killed.

- Story revisions keep concurrent edits recoverable and preserve hidden photos and captions through edits to the visible story.

- Gifts an AI agent makes: a story of any photos from any years (`story-grandma-at-80`, under Your stories), printed as a photo book by the agent (`make_book`, into `~/Downloads`), and wall calendars of a photo a month (`photosearch calendar`, 📅 on a year, `make_calendar`), each month's photo from that month a year earlier unless the agent picks.

- Photo book: 📖 on a story, or `photosearch book`, makes a print-ready PDF (`book.py`): 300 dpi, A4 or Letter landscape, a cover, chapters opening on their first photo and the rest two to a page, photos fitted not cropped, soft photos listed, an optional bleed.
- ✨ local-only smart search keeps both steps on the Mac with a key present. The filters identify the provider and disclose what Jev receives.
- ✨ smart search without a key: keyword rules read the search box on the Mac when there's no Jev key, close to Jev on searches they never saw (FINDINGS.md); `photosearch eval` compares them (`search=rules`, `search=jev`).
- Search filters handle Unicode names and places, keep quoted words out of smart filter inference, and use
  completed seasons for “last winter.” Search results and Photo Frame show when a selection is empty. Open a photo
  from the grid by keyboard and return focus to its tile when you close it.
- `serve` indexes new photos while it runs (`watch.py`): it looks a minute after starting and every 15 minutes, and indexes what's new in its own low-priority process, so new photos are in searches without running `index`.
- Open Home, search, people and story lists follow published index changes without reloading the page. Source
  verification status stays visible when search uses the last index. `--pause-lan-when-stale` pauses guest access during that gap.
- CI on GitHub Actions: the fast tests on every push to main and pull request (`.github/workflows/tests.yml`).
- First run: `status` says which data folder is used, and copies on one Mac note their indexes (`indexes.json`), so a first `index` points to an existing index of the same library instead of starting over. A first full index says how long it takes and suggests `--quick`.
- A one-command install: `uv tool install photosearch`, from PyPI (0.1.0 on Oct 29), and `photosearch update` for new releases. An installed copy keeps its index in `~/Library/Application Support/photosearch/`.
- Use as portrait: 👤 Portrait in the big photo view (on the Mac) makes a photo someone's portrait everywhere. Every portrait, picked or chosen, is now cropped around that person's face, from where Photos says it is (`index` reads it; `people.py`).
- Judge a test: Play → Judge a Test shows an experiment's blind sheets on any device, one search at a time, each judge under their own name, with the results once every search is judged and how often two judges agree. Claude judges through MCP (`eval_sheet`, `score_eval_sheet`). `photosearch eval` also compares rules for ranking over the whole library (`search`, `search=nohub`, `search=check`).
- ✨ smart search checks the first photos: Jev, given each of the first 40 photos described in words (labels, what the model sees, time, people count, brightness and colour; never the photo or a name), nudges their order. Judged blind, the first 10s of 16 weak searches held 136 fitting photos of 160, not 121; 8 of 20 everyday searches got better and 2 worse. About 0.35 s a search (`checks.py`, FINDINGS.md).
- Words in photos: `photosearch text` (and each `index` run) reads the words in every photo with Apple's Vision, in 14 minutes for 16,200 photos. Words in "quotes" in a search must be written in the photo. Measured first: the model already reads big, clear text, and a boost for read words made 34 word searches and 115 everyday ones worse, judged blind, but the model misses most small print (FINDINGS.md).
- Where search breaks down, measured: 65 searches in 10 groups judged by eye (84% fit). Searches for how a photo looks (close-up, black and white, dusk) and printed pages did worst, mostly from accidental shots and plain textures that match everything. Those now count for a little less in searches by words (`hub_penalty`), which judged blind made the first 10 better on 115 searches (FINDINGS.md).
- Family picks: ♡ Love in the big photo view, from the Mac or a phone with `serve --lan`, under the name each device gives. Home shows the family's picks, most loved first, and the photo frame plays everyone's or one person's, saying who loved each (`picks.py`). The frame's place and people line, hidden since a filter box took its id, shows again.
- Quick first index: `photosearch index --quick` indexes at 70 vision tokens (about 4× faster), and the next plain `index` redoes those photos at 280, newest first. Quick vectors are moved back along the words' direction so a half-redone index ranks fairly.
- Other languages, measured: searches in Spanish, French, Hindi, Chinese, Arabic and Bengali fit about as well as English, judged blind (88 to 104 of 120 photos, English 94). Nothing to build; the README says so.
- Shorter or compressed vectors, measured: int8 changes almost nothing, 256 numbers or 1 bit change a lot, and none is needed at 17,000 photos (52 MB, 0.6 ms a search).
- Why did this match: **? Why** on a photo from a search, and `photosearch why`, show how much each word counts, what the model sees (Photos' labels as words) and where in the photo it matched (`why.py`). The map comes from the model's own squares in one pass (0.5 s), not by covering parts one at a time (16 s), and passed the same cover test better. A match on the whole scene is said, not drawn. Small things in busy photos light up weakly.
- Then and Now: Play → Then and Now shows two photos years apart (`thennow.py`). *Same spot* needs GPS on both (within 150 m), so only photos from 2016 on take part: matching old scans by look alone found different places that look alike. Often it's a younger sibling in the same spot years later. *Same person* pairs photos where Photos names the same person, back to 2009. Not built: same-spot pairs with an old scan (they'd need a place).
- Date detective: Play → Date Detective and `photosearch dates` date the photos with a placeholder date, a group at a time, from album names, album series, people and look-alikes. 851 of 1,042 are dated (the rest are small loose groups). Look-alikes turned out a weak clue (25 of 105 years right when the whole event is hidden). Not built: Apple's labels as a month clue.
- Real video search: `photosearch videos` embeds each video's sound (10 s pieces) and a frame every 3 s, and a search ranks a video by its best moment ("🔊 heard at 0:10"). Hovering flips through the frames. Sound matches were judged by ear to set `SOUND_AT`: Happy Birthday, laughing, clapping and music come up by sound; "a dog barking" finds kids shouting.
- Warm search ranks the first page about 3.7× faster on 100,000 synthetic items, with identical results in the
  [ranking benchmark](FINDINGS.md#warm-search-ranking).
- Compact SQLite indexes speed up person and place filtering, Smart Search name masking, and indexing progress.
  The [synthetic comparison](FINDINGS.md#sqlite-metadata-reads) includes a separate vector table.
- Clutter and sensitive-photo sweep: Albums → Tidy up → Clutter and private photos lists IDs and cards, screenshots, receipts and papers, and accidental shots, and sends a kind to its own album in Photos. Accidental shots turned out hard: blur and darkness also find dim family photos, so only the clearest (floors, black frames) count. Sending isn't tried on my library yet (bd7a318).
- `photosearch eval`: compares two variants of the index (vision tokens, shorter or compressed vectors, another index), with blind sheets to judge. It reproduced the vision-token numbers (de6e9da).
- Vision tokens judged by eye: 70 is 4.7× faster and only slightly worse (552f91d).
- Writing to the main library tested: `album` from the terminal, `make_album` through Claude, Copy to Photos and Send the extras.
- A first full-quality MPS index publishes its first four photos in a smaller batch. The synthetic M3 Pro run
  reproduced the same stored vectors and search results. [Benchmark](FINDINGS.md#first-full-quality-index-on-mps).
