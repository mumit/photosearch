# photosearch

[![tests](https://github.com/mumit/photosearch/actions/workflows/tests.yml/badge.svg)](https://github.com/mumit/photosearch/actions/workflows/tests.yml)

Search your Apple Photos library by describing what's in a picture ("kids on a red slide at sunset"),
or find photos that look like one you pick. Photosearch builds and searches the index on your Mac using Google's
[EmbeddingGemma 2](https://huggingface.co/google/embeddinggemma-2) model. Use `photosearch serve --local-only`
to keep smart search on the Mac even when a Jev key is configured.

[What's new in 0.4.0 and how to upgrade](CHANGELOG.md) · [Security and privacy](docs/security.md)

![A search, ? Why, the Galaxy growing and lit up by a search, Photo Math, the map and Then and Now](docs/photosearch.gif)

- **Search** by description, in most languages, or by a sound in a video ("people singing Happy Birthday").
- **Explore:** open a photo to see what happened just before or after it, browse a map or the Galaxy, or revisit a trip.
- **[Share with family](#on-your-phone-and-ipad)** over Wi-Fi. Choose one album or saved story for guests to browse, search and love.
- **Play:** guessing games, Photo Math, Then and Now, and old photos worth taking again.
- **Tidy up:** near-duplicates, screenshots, receipts and IDs, sent to albums in Photos for you to look through.
- **Ask an AI agent:** it's an MCP server, so Claude Code or another agent can search, look at each photo and make
  albums.

It works with iCloud Photos and **"Optimize Mac Storage"**: it uses the previews Photos already keeps on the Mac, so
nothing is downloaded to index or search. A learning project, not a product: [FINDINGS.md](FINDINGS.md) has what
the experiments found.

---

## 1. Requirements

| | |
|---|---|
| **Mac** | Apple Silicon (M1 or later). Intel Macs work but are much slower (CPU only). |
| **macOS** | A recent version with the Photos app and a Photos library (iCloud or local). |
| **Memory** | 16 GB recommended; 8 GB works for small batches. |
| **Disk** | About **3 GB** for software + model, plus about **30 KB per photo** for the index (about 500 MB for 17,000 photos). |
| **Network** | Needed once, to download Python packages (about 1 GB) and the model (about 1.5 GB). Not needed after that. |

### What gets installed

| Component | What it is | Size | Where it goes |
|---|---|---|---|
| [uv](https://docs.astral.sh/uv/) | Python package/environment manager | ~40 MB | `~/.local/bin/uv` |
| Python 3.12 | Installed automatically by uv if missing | ~60 MB | uv's own folder |
| Python packages | PyTorch, sentence-transformers, transformers, osxphotos, Pillow, pillow-heif, NumPy | ~1 GB | uv's tools folder (package) or `.venv/` (clone), backed by `~/.cache/uv` |
| **Model: `google/embeddinggemma-2`** | Multimodal embedding model (text + images in one vector space). Apache 2.0, not gated, no account or token needed. `index` and search load only the text and vision parts (440M of 740M parameters); `photosearch videos` also loads the audio encoder. | ~1.5 GB | `~/.cache/huggingface/hub/` |
| [ffmpeg](https://ffmpeg.org) (optional) | Reads videos' sound and frames. Without it, videos are found by their poster frame only. `brew install ffmpeg` | ~100 MB | Homebrew |

No other models are needed. The repo doesn't use any API keys or cloud services.

---

## 2. Install

There are two ways. **Install the package** to use it: one command, and `photosearch update` keeps it current.
**Clone the repo** to change the code.

### Step 1: Install uv

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

(or, with Homebrew: `brew install uv`). Open a new Terminal window afterwards so `uv` is on your PATH, and check:

```bash
uv --version
```

### Step 2: Install photosearch

**As a package:**

```bash
uv tool install photosearch
```

This puts `photosearch` and `photosearch-mcp` in `~/.local/bin`, with Python 3.12 and the packages in a folder of
uv's own. Your index and settings go in `~/Library/Application Support/photosearch/`. This README writes commands as
`uv run photosearch ...`, for a clone; with the package, leave out `uv run`. To update later:

```bash
photosearch update
```

**Or from a clone:**

```bash
git clone https://github.com/mumit/photosearch.git
```
```bash
cd photosearch
```
```bash
uv sync
```

This creates `.venv/` with the exact versions pinned in `uv.lock`, and installs Python 3.12 first if you don't have it.
Your index and settings go in `data/` and `.env` at the top of the clone. To update later: `git pull`, then `uv sync`.

### Step 3: Download the model (optional; otherwise it downloads on first run)

```bash
uvx --from huggingface_hub hf download google/embeddinggemma-2
```

You may see a warning about "unauthenticated requests". That's harmless: the model is public.

### Step 4: Let your terminal read the Photos library

macOS protects the Photos library. If the next step fails with **"Operation not permitted"**, give your terminal
app Full Disk Access:

1. Open **System Settings → Privacy & Security → Full Disk Access**.
2. Turn on the app you run commands from (Terminal, iTerm, VS Code, …). Use **+** to add it if it isn't listed.
3. Quit and reopen that app.

Check that it works. This prints your library path and how many items it has:

```bash
uv run photosearch library
```

If you have more than one library, this shows the one Photos currently uses as the **System Photo Library**.
To index a different one, pass `--library "/path/to/Other Library.photoslibrary"` to `index`.

---

## 3. Run

### Build the index

Start with a small trial to check speed on your Mac:

```bash
uv run photosearch index --limit 500
```

It prints progress, photos per second and an estimated time remaining. Then index everything:

```bash
uv run photosearch index
```

On Macs using MPS, a first full-quality index commits photos four at a time so the newest ones are searchable
sooner. Use `--batch N` to choose the batch size. When `serve` starts with an empty index, it builds the quick
index automatically. [First full-quality index measurements](FINDINGS.md#first-full-quality-index-on-mps).

**Photos not in Apple Photos?** Index a folder instead (and the folders in it): a drive of scans, Lightroom's
folders, a Google Photos export. Give it its own data folder, so it doesn't mix with your Photos index:

```bash
PHOTOSEARCH_DATA=~/photosearch-scans uv run photosearch index --library ~/Pictures/Scans
```

Dates and time zones come from each file's EXIF (a video's from its own tags), places from its GPS, named on the
Mac from GeoNames' list of towns (downloaded once, 11 MB; [CC BY](https://www.geonames.org)), albums from the
folder a photo is in, and what's in it from Apple's Vision. RAW files are read through Apple's ImageIO. Moving or
renaming a file keeps its ID, and byte-for-byte copies count once. After upgrading an older folder index,
the first scan reads each entire file once. If two different files shared an old ID, Photosearch keeps that ID
only when it can identify which file was indexed. Saved choices for an ambiguous ID stay in the data folder.
People's names aren't in a folder, so the people features stay empty (and
Recreate This is hidden). Where the page would send photos to an album in Photos (Copy to Photos, Tidy up, an agent's
`make_album`), it makes a folder of links in `~/Pictures/Photosearch albums` instead, and **Open in Photos** shows the
file in Finder. Nothing in the photo folder is changed.

**In a hurry?** `--quick` indexes about 4× faster (around half an hour for 17,000 photos on an M3, not two and a
half hours) at slightly lower quality, so you can start searching sooner:

```bash
uv run photosearch index --quick
```

The next plain `photosearch index` redoes those photos at full quality, newest first, and you can stop and restart it
like any other run. Search keeps working throughout: photos still waiting are adjusted so they don't crowd out the
redone ones (see [FINDINGS.md](FINDINGS.md)). For sound and later frames, use `photosearch videos` or leave `serve` running.

- Indexing is **incremental**: you can stop it (Ctrl-C) and re-run it later, and it continues where it left off.
  Run it again any time to add new photos, or leave `serve` running: it adds them by itself (see below).
- Newest photos are indexed first. Each run also refreshes people, albums and places. After a successful scan,
  Hidden and Recently Deleted items disappear from search, stories, agent tools and cached media for everyone,
  even if the library is now empty. If the library is unavailable, the last successful index stays accessible.
  Saved choices reappear when a restored or unhidden photo is indexed again.
- Each run also reads the words in new photos (signs, receipts, documents) with the Mac's own text reader, about 20
  photos a second, so a search can ask for words in quotes. The first run on an older index reads every photo once
  (about 15 minutes for 16,000). `photosearch text` does only that step.
- Expect the Mac to run warm while it works; it's using the GPU.
- `photosearch status` says what search can't find yet, and the command that fixes each: photos new in Photos since
  the last index, photos with no preview on the Mac, quick first vectors, videos not read, words not read. An AI agent
  sees the same in `library_overview`.

**Speed vs. quality:** each image is given to the model as a number of "vision tokens" (default 280).
`--vision-tokens 70` is about 4× faster, but changes which photos come first (see [FINDINGS.md](FINDINGS.md)):

```bash
uv run photosearch index --vision-tokens 70
```

Use one setting for the whole index. To switch, run `photosearch index --rebuild --vision-tokens N` with the new value.

### Videos: what's heard in them, and later moments

A video's poster frame is indexed like a photo. Photosearch also indexes its sound, in 10-second pieces, and a frame
every 3 seconds. Then "people singing Happy Birthday" or "a crowd cheering" finds videos by what's heard, and a search
can find something that happens halfway through. A video found this way shows that moment and says when, such as
**🔊 heard at 0:10** or **▶ at 0:42**. Hover over a video to flip through its frames.

`index` reads new videos that are already on this Mac. While `serve` is running, it reads local videos in small
batches in a low-priority process after the photo index is current. Completed videos stay searchable if you stop
`serve`. The page, `photosearch status` and MCP report coverage. With "Optimize Mac Storage", videos whose source
is available only in iCloud need an explicit command:

```bash
uv run photosearch videos --icloud    # download the videos only in iCloud, and read them
```

It needs ffmpeg (`brew install ffmpeg`) and takes about 8 s a video. Photos keeps each downloaded video in its library
until it needs the space, which can be many GB (38 GB for 750 videos). A video that couldn't be read is tried again on
the next run.

**What it hears well:** Happy Birthday, laughing, clapping, cheering and music. It hears the kind of sound more than
its source, so "a dog barking" can find kids shouting. How sound is scored against photos, and how that was set by
ear, is in [FINDINGS.md](FINDINGS.md#sound-in-videos-sound_base-and-sound_at).

### Search and play in the browser

This doesn't need an AI agent. From the `photosearch` folder, in any terminal:

```bash
uv run photosearch serve
```

Open **http://localhost:8765**. The page opens while the search model loads or downloads (about 1.5 GB on the first
run), then shows when it is preparing search labels. If startup fails, the page says which step failed and offers
**Retry** on the Mac running Photosearch. `photosearch status` and the agent's `library_overview` report the same
startup state. Search works while `index` is still running, and picks up new photos as they're added.

**No index yet?** You can skip `photosearch index` and start with `serve`: with nothing indexed, it starts the first
index itself once the model is ready, quick (`--quick`) and newest first. The page says how far it has got ("1,200 of 17,000 photos
so far"), searches work on the photos read so far, and the page fills in when it's done. If it can't read Photos, the
page says so (usually Full Disk Access, step 4 above). A first index that stops part way (the model's download failed,
say, or `serve` was stopped) is carried on, still quick, the next time `serve` runs.

While it runs, it checks for additions and removals a minute after it starts, then every 15 minutes. An older
index gets its first visibility check at startup. If a scan cannot finish, the last successful index stays available
and the next check tries again. The page and `library_overview` report when the source was last checked.
Open Home, search, and story lists refresh as the index changes, including while you type. For an older index
whose source cannot be determined, run
`photosearch index --library PATH` with its original library. The details go to `data/index.log`. Once the index is
current, photos from a `--quick` index are redone at full quality. Local videos' sound and frames are read in
the background as well, with logs in `data/videos.log`. `serve --no-index` turns off both kinds of indexing.
Indexing processes stop when `serve` stops.
Stop the server with Ctrl-C; it runs only while that terminal window is open.

One search box at the top works everywhere (press **/** or **⌘K** to jump to it). As you type, it suggests the
people, places, trips and years that match, and offers the same words in the other modes ("through the years",
"light up in the galaxy"). Filters (who, where, when, season, photos or videos, *without…*) sit behind the ☰ button
and show as chips you can remove. On a phone, the modes move to a dock at the bottom.

| Mode | What it does |
|---|---|
| **Home** | Opens on **On this day**: a slow slideshow of today's date in earlier years, most striking first, which trip you were on (with a link to its story), and ‹ › to step through other days (`photosearch today` does the same in the terminal). Below it are shelves: *Rediscover* (random photos worth another look, ↻ to shuffle), the people you've tagged, your trips, ideas to search for, the other modes, *Day by day* (a calendar of the year, each day coloured by how many photos it has; hover for its best photo, click for the day) and your years. Photos that look like documents, screenshots or ID cards are left out. |
| **Search** | Describe a photo (in English or most other languages: *une plage au coucher du soleil* works), or a sound in a video (see [Videos](#videos-whats-heard-in-them-and-later-moments)). Results keep their shape, in rows like a photo book, sorted by best match or by date. Picking a person or place from the suggestions shows their most interesting photos. Put what you *don't* want in **without…** (e.g. "selfies"): the model is weak at "no …" inside the description. Put words in "quotes" to find them written in the photo: *"Costco" receipt*. The model reads big, clear text by itself, so quotes are for exact words and small print. Every search has its own address, so back and forward work. |
| **People** | A page per person tagged in Photos: their best photo from every year (**▶ through the years** plays them in turn), who they're most often photographed with, their places and favourite photos. Portraits are picked by the search model as the closest thing to a close-up of a face, and shown cropped around the person's face where Photos knows it. To choose one yourself, open a photo they're tagged in and tap **👤 Portrait** (on the Mac): it's used everywhere they appear. Names anywhere (suggestions, the big photo view) lead here. |
| **Map** | Everywhere you've been, each place as a pin showing its best photo and how many were taken there. It opens on home; chips along the bottom fly to the other regions (named like trips: "Lisbon", "Sintra & Cascais") or show everywhere. Nearby places merge until you zoom in. Tap a pin for that place's best photos, or **▶ Slideshow** them. Pins work offline. Enabling the OpenStreetMap background shares the viewed area and server address with the tile provider. |
| **Galaxy** | Your whole library on one zoomable map, with similar photos next to each other and colored by year. Scroll to zoom, drag to pan, hover to peek. Type in the search box to see where, say, "beach" lives, and the map glides there; the faces along the bottom light up everyone's photos of one person. **▶** plays the years: the library grows from the first photo, each year's new ones standing out. The first visit takes a minute to lay out the map. |
| **Time Machine** | Pick something that happens every year ("birthday cake", "christmas tree") and flip through the best match from each year, or follow one person (👤): their best photo each year, or just their birthdays. ▶ or space plays them in turn, slowly dissolving or as a quick **Flipbook**. |
| **Play** | *Guess the Year*, *Guess the Place* and *Which Came First?* (two photos: tap the older one). Play alone (10 rounds, best scores kept) or add players to pass the phone around: everyone gets 5 turns and the end shows who won. **Photo Math** lives here too: start from a photo or words, then add and take away ideas, *this photo + snow − summer*. **Date Detective** asks when photos without a real date were taken, and your answer becomes their date (see [Date the undated photos](#date-the-undated-photos)). **Then and Now** shows two photos at least 4 years apart, side by side: *Same spot* (GPS within 150 m) or *Same person* (named in Photos, so it reaches back before GPS). **Judge a Test** lets you judge an experiment's blind sheets (see [Experiments](#experiments-photosearch-eval)). **Recreate This** suggests old photos worth taking again, and shows the new one beside the old (see [Recreate an old photo](#recreate-an-old-photo)). |
| **Albums** | Smart albums: **＋ Album** on any search (words, a person, a place, dates) saves it as an album that keeps itself up to date: new photos that match as well as the ones in it join by themselves. A slider sets how strict it is. ✕ takes a photo out *and teaches the album* to find fewer like it; ☆ keeps one in for good (both nudge what the album looks for). **Copy to Photos** (on the Mac) makes or updates an album of the same name in the Photos app, adding only what's new. Kept in `data/albums/`. |
| **Tidy up** | Under Albums: near-duplicates, as groups of bursts and copies of the same picture. Each group has a suggested keeper (the sharpest, judged from the detail in its thumbnail); tap another to keep that instead, or **Not duplicates** to stop suggesting the group. **Send the extras** adds every non-keeper to an album in Photos called *Photosearch · maybe delete*, so you can look through it and delete there. Nothing is ever deleted by Photosearch. *Near-identical* is the default; *Also similar shots* includes shots of the same moment that differ a little more. Receipts, ID cards and screenshots get an extra pixel comparison. Review the suggestions before deleting anything in Photos. Correcting a date or replacing a thumbnail refreshes the affected suggestions. |
| **Clutter** | Also under Tidy up: photos that are probably not memories, in four kinds: *IDs and cards*, *Screenshots*, *Receipts and papers* and *Accidental shots* (floors, black frames). Tap ✕ on any that don't belong. **Send** adds a kind to its own album in Photos (*Photosearch · screenshots* and so on) to look through there. IDs are worth moving to Photos' locked Hidden album. Nothing is deleted. Screenshots are the ones Photos marks as screenshots; run `photosearch index` once to read those marks (until then, they're found by their phone-screen shape). The other kinds come from the search model, with cut-offs set by eye on a 17,000-photo library (`clutter.py` says how). |
| **Photo frame** | `#frame`, or from Home: a slow, endless full-screen slideshow of your best photos with the time and date, for a spare iPad or TV. It keeps the screen awake. **⚙ What to show** picks everything, on this day, one person, or any search (`#frame/?person=…`, `#frame/?q=…`). **▶ Slideshow** on any search, place or open photo plays just those. |
| **Stories** | Every trip (found automatically from where photos were taken) and every year as a slideshow of its best, most varied moments, with chapters and captions, and stories of any photos an AI agent made for you. **⤓** saves one as a single HTML file (photos included) you can send to family; **📖** makes it a photo book to print (a PDF, or `photosearch book 2025`; see below); **📅** on a year makes a calendar for the next; **✎** edits it. |

**Refine a search.** Try “children on the beach”. Choose **Refine results**, open a photo from the results, then
choose **More like this** for the right kind of beach or **Less like this** for a scene you want to avoid.
Choose up to six examples. Tap a thumbnail above the results to remove it. **Undo** takes back one choice.
The refined view keeps the original words and filters, sorts by best match and leaves video scores and moments
unchanged. **Reset** restores your original page. Choose **Exit and reset** before saving the original search
as an album. Examples apply only to this search and stay out of saved albums, URLs and Jev requests.
Refinement needs descriptive words and a still photo. It's unavailable to guests sharing only one collection.

If nothing matches, try removing one filter at a time. Use the browser's Back button to return to the earlier search.

Open a photo or video and choose **Around this photo** or **Around this video** to see other items taken before,
after, or at the same time. The view starts within two hours on either side. Widen it to 24 hours or seven days
if the moment is sparse. Tap a nearby item to open it, then choose **Back to original** to return to where you
started. Closing the large view leaves the original search and scroll position in place. This uses capture times
from the index, so items whose dates are missing or known only to the month or year are left out.

On the Mac, choose **Keep this day** in Around to review a short sequence from the photo’s calendar day. The original
stays in the selection. Use **Add or swap photos** to choose replacements, or find photos by hand when the date is
uncertain. Optionally add your own caption or a matching **Then and Now** ending. **Preview as guest** shows the exact
selected photos and caption. **Save private story** adds it to **Your stories** without fetching originals or starting a
share. **Back to photo** returns to the same photo and search.

Private stories can be opened or edited on the Mac, including through the CLI or MCP. A full-library LAN guest can
still browse the original photos, but the private title, selection and captions are available to guests only when
you explicitly share that story.

**Surprise me.** From Rediscover on Home, open a photo more than 365 days old. Each pick favors a different
day and different people, skips muted photos and detected clutter, and avoids the last 12 picks while it can.
That short history clears on reload. Use **Around this photo** to see what else happened that day.

**Memory preferences.** On the Mac, open **Memory preferences** on Home or **Don’t bring this back** in the photo
viewer. Mute one photo, an exact tagged name, a place, or an inclusive range of dates. Choose a full place such as
“Portland, Oregon, USA” for that place alone. A city name by itself applies to tagged places with that city name.
Each rule has an **Unmute** action. **Quiet Home** starts with the search box and the preference control.

These rules affect suggested photos and covers on Home, Stories, Play, the photo frame and **Keep this day**.
Search, photos opened deliberately and the contents of saved stories stay available. Rules live in the index’s
`memory.json` on the Mac and don’t modify Apple Photos. The Home and frame slideshows pause by default when your
system requests reduced motion. Home previews use existing thumbnails.

**📖 Photo books.** Any story becomes a PDF to print: landscape A4 (or `--size letter`), 300 dpi, a cover from its
first photos, then each chapter opening on its title and words, and the rest two to a page with their captions, dates
and places. Photos are fitted, never cropped, except on the cover; videos are left out. Full-size copies are fetched
from iCloud first, and any photo that would still print soft (under 150 dpi) is listed, so you can swap it in the
editor. `photosearch book trip-2024-05-02 --bleed` adds the 3 mm margin a print shop trims off.

**📅 Calendars.** `photosearch calendar` makes next year's wall calendar to print: portrait A4 (weeks from Monday) or
`--size letter` (from Sunday), a cover, then each month's photo above its days. Each month shows the best photo from
that month a year earlier, so the seasons match (`--photos-from 2019` for another year). 📅 on a year's card does the
same, and an AI agent can pick the twelve photos itself (*"make a 2027 calendar of the kids, one photo a month that
suits the season"*).

**✨ Smart search.** The search box fills in the filters from your description: *"videos of Sam in the snow last
year, no people"* becomes person Sam, videos only, last year, without people. The chips it adds are amber, so you
can see and remove what it understood. It reads photos or videos, a season, a time (this year, last year, a year,
recently, long ago), no people and no selfies, with keyword rules on the Mac. Person and place filters match
literal substrings across capitalization and Unicode spellings. “Last winter” searches the two latest completed
winters. Set `PHOTOSEARCH_HEMISPHERE=south` for Southern Hemisphere seasons, including the season filter.

With a [TypeSafe](https://typesafe.ai) API key, Jev reads the box instead, which catches a few more ways of saying
things (on 40 searches, 198 of 200 answers right against the rules' 196; see
[FINDINGS.md](FINDINGS.md#smart-search-without-jev-keyword-rules-and-laya)). With a key it also checks the first 40
photos: each is described in words (when it was taken, Photos' labels, what the model sees, how many named people,
how bright and colourful it is) and Jev says which look right, which nudges their order. That helps most with how a
photo looks ("black and white", "a storm"), adds about a third of a second, and says when the current search was checked.
Albums use the local ranking. TypeSafe receives the unquoted part of the query in both steps, with indexed names
and tagged first names replaced by "someone". Place names and unrecognized names outside quotes can still be
sent. Use double quotes to match text found in photos. For example, in `museum "admit one"` the phrase
`admit one` stays on the Mac. If quotes are nested or incomplete, both smart search steps stay local.
The result descriptions include the month and time of day,
Photos labels, model labels, the count of named people, image properties and flags. Photo files, stored location
fields, stored names and text extracted by OCR are omitted from the descriptions. See [FINDINGS.md](FINDINGS.md#checking-the-first-results-with-jev).

The filters show which provider is selected. Tick **Local only** to keep keyword filters on the Mac and skip Jev's
result check, even with a key. The choice is saved in that browser. Use `photosearch serve --local-only` for every
browser on that server, or set `PHOTOSEARCH_LOCAL_ONLY=1` in the process environment to disable both Jev stages
including Jev-specific CLI evaluations. Ordinary CLI and MCP searches already run locally. If Jev can't answer, the
rules still read the box. Untick ✨ to turn smart search off. Put the optional key in a `.env` file next to `data/`
(at the top of the checkout, where it's git-ignored) or in the environment.

```
TYPESAFE_API_KEY=...
```

Clicking any photo opens it large, on a blur of its own colours. Along the bottom is a row of look-alikes (or, with
**📅 Same day**, the other photos from that day): tap one to wander, with a trail of dots to go back. Names and the place are links to more
of them; **📅 This day** shows the same date in other years; **∑ Math** starts Photo Math from it; **Open in Photos**
shows it in the Photos app (the first time, macOS asks whether your terminal may control Photos; click OK).
← → or a swipe browse; Esc or a swipe down closes. Press **?** anywhere for all the shortcuts.

**? Why** (on a photo opened from a search) says why it matched. *How much each word counts*: each word is left out
of the search in turn, and a word the photo doesn't fit is marked: "a red balloon in the sky" matched a red sun in
wildfire smoke, and *balloon* doesn't fit. *What the model sees*: the words from Photos' own labels that are closest
to the photo (a "pumpkin" match that sees *mask, helmet, cloak* is a Halloween costume). *Where*: the part of the
photo that matched stays lit and the rest dims, or, for a match on the whole scene (a backyard, a pool), it says so.
It stays open as you step through the results. The first `serve` after an update reads Photos' labels once (about
30 s).

### On your phone and iPad

By default only this Mac can open the page. To share one collection with phones and iPads on the same Wi-Fi, start
the server with one of these options:

```bash
uv run photosearch serve --lan --share-photos-album ALBUM_UUID
uv run photosearch serve --lan --share-album summer-photos
uv run photosearch serve --lan --share-story story-grandma-at-80
```

`photosearch library --albums` lists Apple Photos album UUIDs with their folder and album names. The UUID selects an
album in the Apple Photos library bound to this index, even when several albums have the same name. For a saved
Photosearch smart album, use the ID after `#album/` in its web address. For a story, use the ID after `#edit/` in its
editor address. Save the story before sharing it.

Guests can browse the chosen collection, search within it, and love photos. The Mac running the server still has
its full Photosearch interface. Apple Photos albums and saved stories follow edits. An item removed from the index
or explicitly removed from a smart album becomes unavailable on the next guest request.

For a smart album, open **Guest preview** on the Mac to see the saved album's proposed guest selection. By default
`--share-album` shares the selection at the start of the grant and keeps it across restarts. Use `--refresh-share`
to replace it with the current selection and issue a new passcode. To keep a share up to date automatically, review
**Would add** and **Would remove** in Guest preview for the fixed share, then restart with `--include-new-matches`.
That option lets future matches join and signs guests out when switching from fixed sharing. For full-library access
from a phone, use `photosearch serve --lan` without a collection flag.

Search and smart albums use the same quoted words, exclusions and video moments. A search with only quoted words
keeps every literal match, plus any photos pinned by hand. A semantic album saved with zero candidates holds only
its pins until you choose **Save reviewed matches** in the album. Existing semantic cutoffs are kept on upgrade.
The updated scoring can change which items reach them, so check Guest preview before granting access again.

On the Mac, open the localhost address printed by the server. The Wi-Fi address always opens the guest view.
Choose 📱 to see the address, family passcode and QR code. Treat the QR code like a password.
Scan it with a phone camera to sign in. Or open the address and type the passcode.
Restarting with a different collection, switching between scoped and full-library
access, or adding `--new-passcode` to your serve command makes a new passcode and signs every device out. Deleting a
shared collection closes guest access to it. To share a replacement, start the server again with that collection
selected and use the new passcode, even if its name and address stayed the same.
The first LAN start after upgrading from 0.3.0 replaces the old passcode and signs devices out.
A new sign-in lasts up to a year. Smart albums shared with the same
command after upgrading start with a fixed selection. Five wrong guesses lock an address out for a minute, then longer each time.

Guests can browse and love photos in their share. Searches from a guest stay local to Photosearch. Editing
stories and albums, requesting originals, exporting books and judging search tests require the owner view.
Open a story from the owner view to request sharper copies automatically. A bookmarked player uses local copies.
A full-library share can reveal names, dates and locations. Choose a single collection when possible.

In Safari, **Share → Add to Home Screen** keeps it as an app with its own icon, full screen. With full-library access,
a spare iPad makes a good photo frame: open 🖼 Photo frame and pick what it shows. *Open in Photos* only appears on the
Mac, since it opens Photos there.

Add `--pause-lan-when-stale` to pause guest access if the library is unavailable, has changed since indexing, or has
yet to be verified. The Mac can keep searching the current index. Restore access to the source and let indexing
finish, or run `photosearch index`, to resume guest access. The Phone panel shows the policy in use. By default,
guests can continue browsing items in the current index within their sharing scope.

**Family picks.** Anyone can tap **♡ Love** on a photo in the big view. The first time, a device asks who's picking
(a name already used, or a new one) and remembers it. Loved photos show on Home under *Family picks*, most loved first,
and in the photo frame (⚙ What to show → ♥ Family picks, everyone's or one person's), with who loved each one. Picks
are kept in this index (table `picks`), not in Photos, so a phone can add them. Names aren't checked: it's for a family
that trusts each other. On Home, *change* next to your name lets the next person pick on the same device.

**Use a trusted private network only.** Plain HTTP carries the passcode, cookies and pictures without transport
encryption. Never expose this port to the internet or run behind a proxy that forwards requests to localhost.
The first time, macOS may ask whether Python may
accept incoming connections: allow it. Without `--lan`, the server only answers on this Mac.

### Search from the command line

```bash
uv run photosearch search "dog on a beach at sunset"
```
```bash
uv run photosearch search "birthday cake" --person Sam --after 2022-01-01 --before 2023-01-01 -k 50
```
```bash
uv run photosearch search "group photos at a party" --exclude "a selfie" --place Portland
```
```bash
uv run photosearch search 'a receipt "Costco"'
```
```bash
uv run photosearch similar <uuid>
```

Each result line shows score, date, photo/video, the photo's ID (uuid), place and people.

```bash
uv run photosearch why "a red balloon in the sky" 1A2B3C4D
```

Why a photo matches (its uuid, or the first few characters): how much each word counts, what the model sees, and
`why-1A2B3C4D.jpg`, a copy with the part that matched lit.

### Ask an AI agent about your photos (MCP)

`photosearch-mcp` is an MCP server, so an AI agent can use the index. Only Claude Code has been tried so far. With
Claude Code, register it once, with the package:

```bash
claude mcp add --scope user photosearch -- "$(which photosearch-mcp)"
```

or from the clone's folder:

```bash
claude mcp add --scope user photosearch -- uv run --directory "$PWD" photosearch-mcp
```

Then, in a new Claude Code session, ask things like *"find photos of Sam at the beach, no selfies, and make an
album"*. The agent searches, **looks at the results** on a numbered contact sheet, drops the wrong ones, and only then
answers or builds the album. Tools: `search_photos` (with `exclude`, people, place, date and kind filters),
`similar_photos`, `best_per_year`, `view_photos`, `library_overview`, `on_this_day`, `list_stories`, `story_highlights`, `save_story`,
`make_album` (adds only, never removes), `make_book` and `make_calendar` (a PDF to print, written to `exports/` inside the data folder),
and `eval_sheet` and `score_eval_sheet` for judging experiments.

Set `PHOTOSEARCH_EXPORT_DIR` for the MCP server to choose a different export directory. Use a dedicated private
folder. An agent has owner access and may forward pictures and text to its provider. Check the agent's permissions
and data settings before connecting it.

**Another agent** can use it if it:

- **starts local servers** (stdio), on this Mac. Agents that only reach servers over the internet can't.
- **passes images to a model that can see them.** Four tools return contact sheets, and looking at them is how the
  agent drops wrong matches. Without that, it answers blind.
- **reads the server's instructions** on how to search. If it doesn't, copy them from the top of `mcp_server.py` into
  the agent's own rules.

Most agents take an entry like this in their MCP settings, with the full path from `which photosearch-mcp` (apps
opened from the Dock don't see your terminal's PATH):

```json
{ "mcpServers": { "photosearch": { "command": "/Users/you/.local/bin/photosearch-mcp" } } }
```

From a clone, use `"command": "uv"` and `"args": ["run", "--directory", "/path/to/photosearch", "photosearch-mcp"]`.
To check the images get through, ask it to *"search my photos for a beach, view the results and describe photo 1"*.
Stories it saves are marked with the name the agent gives, and its verdicts in a test are kept under that name.

An agent with a model in the cloud sends the contact sheets it looks at to that company. A local vision model (in
LM Studio, for example) keeps them on the Mac.

### Stories: trips, years and anything else

A **trip** is a run of days when most photos were taken 75+ km from home (home is worked out per year, from where
you take photos on the most days). Trips are named from Photos' place data (*Lisbon*, *Minneapolis & Saint Paul*) and
need 20+ photos. `uv run photosearch trips` lists them.

Every trip and year gets a fresh automatic preview when you play it before editing: highlights by day for a trip, by month for a
year, captioned with who's in them. For a nicer one, ask an AI agent (with the MCP server set up) *"make a story of our
Lisbon trip"* or *"make a year in review for 2025"*. It looks through the highlights and searches for anything
missing (food, streets), keeps the best ~24 (skipping repeats, blurry shots and too many selfies), and writes
chapters and captions. Captions stick to what's in the photo and the names tagged in Photos. Trip stories leave out
photos taken near home (the morning you left).

**Stories of any photos.** An agent can also make a story from any photos, from any years: *"make a photo book of
Grandma for her 80th, a chapter a decade"*, *"Lily's first year"*, *"every time we went to the cabin"*. It searches the
whole library, looks at what it finds, saves the story (under **Your stories**, with an id like
`story-grandma-at-80`) and can print it as a photo book (`make_book`), in the exports folder. Its days run from its first
photo to its last, and **+ Add photos** in the editor searches the whole library.

**✎** on a story's card opens the editor: drag photos to reorder them or move them between chapters, ↻ swap one
for a look-alike from the same days, ✕ remove, **+ Add photos** (that story's highlights, or search within its days),
and edit the title, chapter titles and captions. Changes save as you go, with undo (⌘Z). Hidden or unavailable
photos keep their places and captions in the saved story and reappear when indexed again.

If another tab or an agent saves first, the editor keeps your unsaved changes in this browser. Reopen the story in
the same browser and choose **Review draft**, then **Save recovered edits**. If both versions changed the same text
or their chapter and photo order conflicts, **Download** keeps the draft so you can reapply the edits yourself.
Drafts survive a reload or server restart at the same address and are scoped to the index and story.

```bash
uv run photosearch review trip-2024-05-02 --export lisbon.html   # or a year: review 2025
```

writes the slideshow as a single file you can AirDrop, email or put on a USB stick. It contains the photos, so share
it only with people who should see them.

Highlights are picked locally: the most interesting-looking photos (family photos count a little extra), with
near-duplicates removed and picks spread across events (runs of photos without a day-long gap).

### Save results as a Photos album

```bash
uv run photosearch album "Sunsets" "sunset over water" -k 60
```

This creates (or adds to) an album called "Sunsets" in Photos with the top 60 matches. Like everything in
photosearch that writes to Photos (Copy to Photos, Send the extras, the agent's `make_album`), it only adds to albums.
Nothing is ever deleted or edited. Try a small album first on a new library.

---

### Date the undated photos

Scans and cameras with a reset clock give many photos the same placeholder date (here 1,042 photos say
2002-01-01). The year-based features leave those out: On this day, Time Machine, stories, the games, the galaxy's
years. **Play → Date Detective** dates them a group at a time:

- **An album of them** goes together. Albums that mostly hold other albums' photos (a "Roll 1" across every scan),
  or that also hold dated photos, are skipped.
- **A loose photo** comes with its closest loose look-alikes. Tap any that don't belong to leave them out.

Each group shows its clues and a guess:

- **A date in the album's name** ("Lisbon March 2025"). These groups come first.
- **An album series named by weeks** ("Baby weeks 4-6"): once one is dated, the others are worked out from it.
- **Who's in it,** and the years they appear in dated photos.
- **Dated photos it looks like.** This is a weak clue. Hiding each dated album's whole event and guessing its year
  from the rest got 25 of 105 right, and 58 within a year.

Pick the year and the month (or *don't know*), then **Date these photos**. Captions then say "March 2025" or "2025"
instead of a day, and On this day leaves out photos with only a month or a year.

The dates go in photosearch's index, **never in Photos**, and `photosearch index` keeps them when it refreshes what
Photos says. From the terminal:

```bash
uv run photosearch dates                                    # the groups, with their guesses
uv run photosearch dates set "Lisbon March 2025" 2025-03    # or 2025, or 2025-03-14
uv run photosearch dates undo "Lisbon March 2025"           # or: undo all
```

Dates can only be set on the Mac, not from a phone on the Wi-Fi.

---

### Recreate an old photo

**Play → Recreate This** helps you take an old photo again, years later, and shows the two side by side.

1. **Pick (💡 Ideas).** Old photos (5 years or more) of one or two named people that look posed: kid portraits, a
   parent holding a baby. Tap a photo to see it big, **＋** to add it to your list, **More ideas** for more.
2. **Take it again** with your phone's camera, after picking it. Match the spot, pose and framing, and props if you
   still have them. The match compares the whole scene, so the background and pose count as much as the person.
3. **Bring it in.** Once the photo has synced to Photos on the Mac, run `uv run photosearch index` (quick: it only
   reads what's new).
4. **Confirm (📋 To do).** A ✨ on the tab means a new photo was found. It's shown beside the old one: **Yes** makes
   them a pair; **No** means that photo isn't offered again. A photo whose face Photos hasn't named yet counts too.
   **Remove** takes a photo off the list.
5. **See them (✅ Done)**, side by side with the years between. **Not a match** sends a pair back to To do.

The list lives in photosearch's index, never in Photos. Choose and confirm recreations on the Mac.

If the new photo doesn't show up: check it's in Photos on the Mac and `index` has run since. Otherwise it may not
look alike enough: a new shot needs 0.80 (`MATCH_AT` in `recreate.py`), a first guess until a real recreation is
matched.

---

### Photo quality

To rebuild the index or change its vision-token settings, run `photosearch index --rebuild`, with
`--vision-tokens N` if needed. The app keeps serving from the current index while it builds and checks the
replacement. Saved dates, stories, picks, and album and cleanup choices stay in the data folder. The rebuild
needs space for the replacement alongside the current index and access to the media already indexed. If it
stops before publishing, including when Vision cannot reread a photo with searchable text, search keeps using
the current index. Run the rebuild again once the source and Vision are available.

`photosearch index` refreshes edited and cropped assets under the same photo ID. It rebuilds the search vector,
thumbnail, recognized text, and any local video moments, and clears older full-size images and face crops.
While `serve` runs, the watcher refreshes changed posters and reads local video moments in background batches.
Run `photosearch videos` to process them immediately. An edited video needs its rendered version on this Mac.
The watcher retries unavailable previews in batches of up to 12 after each preview has had at least an hour to
become available. Run `photosearch index --retry-skipped` to retry immediately, including images that could not
be decoded. `photosearch status` lists the reasons items were skipped.

Folder indexes follow media-file symlinks to regular files and skip linked directories. If a media link is
broken, the scan reports its path and indexes readable files. Restore the target or remove the link to complete
the scan and reconcile removals. A rebuild requires a complete scan.

With *Optimize Mac Storage*, Photos keeps only a small preview of most photos on the Mac (here 60% are 256–511 px;
the rest about 2048 px). That's plenty for the model and for the grid, but blurry full screen. So:

- **Opening a photo** (search, Time Machine, the games) shows the preview at once, then asks Photos for the full-size
  version and swaps it in (about 1 s; longer if iCloud is slow).
- **Stories** fetch theirs when you play one, edit a saved one, or an agent saves one; **⬇ Download** and `review --export`
  wait for any still missing, so the file you send is sharp (1600 px, ~0.5 MB a photo).
- `uv run photosearch fetch trip-2024-05-02` (or `2025`, or photo uuids) fetches ahead of time, e.g. before
  showing a story offline. `uv run photosearch thumbs` resizes thumbnails and repairs missing or corrupt JPEGs
  in the active index. It reports any thumbnails it could not repair.

Fetching uses Photos' own API (PhotoKit), in a separate process, and doesn't change the library. The first time,
macOS may ask to let your terminal access Photos. To have everything sharp without fetching, turn on **Photos →
Settings → iCloud → Download Originals to this Mac** (this needs disk space for the whole library).

## 4. Files and cleanup

| Path | Contents |
|---|---|
| `src/photosearch/` | The code (see [Code layout](#code-layout)) |
| `src/photosearch/web/` | The web page: `index.html`, `app.css`, one script per view in `js/`, and `review.html`, the story player (also used for the one-file export) |
| `tests/` | The tests and the made-up library they run on (see [Tests](#tests)) |
| `demo/` | The launch video as a [reshoot](https://github.com/mumit/reshoot) project, on a separate demo library (see [Demo videos](#demo-videos)) |
| `AGENTS.md`, `CLAUDE.md` | Notes for coding agents working on photosearch |
| `ROADMAP.md` | What to build next, in order |
| `FINDINGS.md` | What the experiments found, and how each setting was chosen |
| `data/reviews/` | Saved story picks and captions, one JSON file per year (`2025.json`) or trip (`trip-2024-05-02.json`) |
| `.env` | Optional `TYPESAFE_API_KEY` for the two smart search stages (git-ignored). Set `PHOTOSEARCH_LOCAL_ONLY=1` in the process environment to disable Jev with a key present. |
| `data/index.sqlite` | One row per photo: date, place, GPS, people, albums, Apple's labels, and its 768-number vector. Also the dates you gave photos without a real one (table `redated`, with the date Photos has), and a vector for each video's frames and pieces of sound (table `clips`) |
| `data/thumbs/` | Small JPEG previews for the web page (512 px) |
| `data/frames/` | A frame every 3 s of each video (512 px), for showing the moment a search found |
| `data/large/` | Full-size copies (up to 2560 px) of photos shown big whose local preview was small, fetched from iCloud. Safe to delete; they come back when needed |
| `data/albums/` | Smart albums, one JSON file each: the words and filters, the threshold, what's been pinned or taken out |
| `data/cleanup.json` | Tidy-up choices, including keepers, dismissed groups and what went to each cleanup album |
| `data/sharpness.json` | Cached thumbnail sharpness scores for suggested keepers |
| `data/lan.json` | With `serve --lan`: the selected collection, passcode and signed-in devices (readable only by you) |
| `data/galaxy.json` | The Galaxy map layout (rebuilt automatically when the index grows by 10%) |

After `index --rebuild`, look for `thumbs/`, `frames/`, `large/` and `sharpness.json` inside
`data/.index-media-<id>/`. The index switches to the new media directory when validation succeeds.
Saved choices stay in `data/`.

`data/` holds previews of your photos, so treat it as private. It's in `.gitignore` and never committed. In a
checkout, `data/` and `.env` are at its top. Installed as a package, they're in `~/Library/Application
Support/photosearch/` instead, so an upgrade never touches them. `PHOTOSEARCH_DATA` moves `data/` anywhere.
`photosearch status` says which data folder it's using. Each copy on this Mac notes its index in
`~/Library/Application Support/photosearch/indexes.json`, so if you have a checkout and an installed copy, a first
`index` in one says where the other's index of the same library already is, instead of spending hours starting
over (`--here` starts over anyway). Registry writes lock beside that file. Album adds and **Open in Photos** share an
automation lock in `~/Library/Application Support/photosearch/locks/`, and iCloud photo and video fetches share a
PhotoKit lock there. Copies with separate data folders wait for the same macOS user resources.

To remove everything, with the package:

```bash
uv tool uninstall photosearch && rm -rf ~/Library/Application\ Support/photosearch
```

or in the clone's folder:

```bash
rm -rf data .venv
```

Then the model, for both:

```bash
uvx --from huggingface_hub hf cache rm model/google/embeddinggemma-2
```

(or delete `~/.cache/huggingface/hub/models--google--embeddinggemma-2`). `uv cache clean` frees the shared
package cache, but it affects all uv projects on the Mac.

---

## 5. Troubleshooting

| Problem | Fix |
|---|---|
| `Operation not permitted` / can't open library | Full Disk Access for your terminal (Step 4), then restart the terminal. |
| `uv: command not found` | Open a new Terminal window after installing uv, or run `source ~/.zshrc`. |
| Very slow (under 1 photo/s) | Check the Mac is Apple Silicon. Try `--vision-tokens 70`, and close other heavy apps. |
| Out of memory | Lower the batch size: `index --batch 4`. |
| Some photos "skipped" | They have no local preview yet (e.g. just synced). Re-run `index` later. |
| Opened photos stay blurry | The full-size fetch failed: offline, iCloud slow, or Photos access not allowed for your terminal (**System Settings → Privacy & Security → Photos**). Try `uv run photosearch fetch <uuid>` to see the error. |
| Clicking a photo doesn't open Photos | Allow it in **System Settings → Privacy & Security → Automation**. |
| `Could not get path to photo library database` | osxphotos couldn't work out the system library. It falls back to `~/Pictures/Photos Library.photoslibrary`; for another location pass `--library`. |
| `index was built with vision_tokens=…` | The index remembers its settings so vectors don't get mixed. Use the same `--vision-tokens`, or run `photosearch index --rebuild --vision-tokens N` with the new value. |

Don't switch the model to float16: it produces broken vectors (NaNs). The code uses bfloat16 on the GPU, which is safe.

---

## 6. How it works

1. **osxphotos** reads the Photos database (dates, places, people, albums) and finds each item's largest
   on-disk preview. For videos, that's the poster frame.
2. **EmbeddingGemma 2** turns each preview into a 768-number vector, and turns your search text into a vector
   in the same space (with the prefix `task: search result | query:`).
3. Search ranks every photo by cosine similarity to the query vector. At this scale that's a few
   milliseconds in NumPy, so no vector database is needed. Photos that come up for almost any words (accidental
   shots, close textures) count for a little less (see [FINDINGS.md](FINDINGS.md#where-search-breaks-down)).
4. A video ranks by its best moment: its poster, a later frame, or a piece of its sound.
   Sounds land in the same space as text, but are scored by how much closer they are to the search than to everyday
   home-video sounds (talking, background noise). Otherwise a loud clip matches every search.
5. Apple's **Vision** framework reads the words in each photo once, on the Mac. Words in "quotes" in a search must be
   among them, and the model ranks the photos that have them. Read words don't change other searches: that made them
   worse (see [FINDINGS.md](FINDINGS.md#words-in-photos-textpy)).

---

## Development notes

### Code layout

`photosearch` (the command) is `src/photosearch/cli.py`; `photosearch-mcp` is `mcp_server.py`. Each module is one
thing, and they only import downwards in this list:

| Module | What it does |
|---|---|
| `config.py` | Where things live (`data/` in a checkout, Application Support once installed, or `PHOTOSEARCH_DATA`), sizes |
| `states.py` | State machines: a thing's states and the moves between them, refusing others; each lives in the module that moves it (`photosearch states` prints them) |
| `store.py` | The index in `data/index.sqlite`: vectors in memory, photo details |
| `embed.py` | The search model |
| `images.py` | Reading photos, writing JPEGs, contact sheets |
| `index.py` | `photosearch index` (and its `--quick` first pass) and `thumbs` |
| `folders.py`, `geonames.py` | A folder of photos as a library, read like Photos; places named offline |
| `watch.py` | While `serve` runs, the library is indexed by itself: the first index, new photos, quick ones redone |
| `book.py` | A story as a print-ready photo book, and a wall calendar (PDFs) |
| `videos.py` | `photosearch videos`: each video's sound and frames, and its best moment for a search |
| `text.py` | `photosearch text`: the words in photos, read by Apple's Vision, for searches in "quotes" |
| `search.py` | Search, look-alikes, filters, how interesting a photo looks |
| `smartbox.py` | The ✨ smart search box: keyword rules, or Jev with a key |
| `places.py` | Home, trips, the map |
| `people.py` | People and their portraits: the one picked, the one you chose, and the crop around their face |
| `stories.py` | Stories: making, editing, the slideshow page |
| `explore.py` | Galaxy, time machine, rediscover, calendar, games, photo math, on this day |
| `photos_app.py` | Everything that talks to the Photos app or iCloud (in a separate process) |
| `shared.py` | Files and locks shared by the processes: JSON written whole, read-and-write-back under a lock, one process driving Photos at a time |
| `albums.py`, `dupes.py`, `clutter.py` | Smart albums; tidying up near-duplicates and clutter |
| `dates.py` | The date detective: grouping undated photos, their clues, and the dates you give them |
| `thennow.py` | Then and now: pairs of photos from the same spot or of the same person, years apart |
| `recreate.py` | Recreate this: old photos worth taking again, your list, and the new shot when it arrives |
| `why.py` | Why a photo matches a search: each word, what the model sees, and where in the photo |
| `checks.py` | ✨ smart search's second step: Jev checks a search's first photos, from descriptions in words |
| `picks.py` | Family picks: who loved which photo, for Home and the photo frame |
| `evals.py` | `photosearch eval`: comparing two variants of the index or of search, judged blind in the page, by an AI agent or in the terminal (searches in `eval_queries.txt`) |
| `family.py`, `lan.py`, `server.py` | Family sharing on home Wi-Fi, the web server and its API |

The web page has no build step: plain scripts that share one global scope, loaded in order by `index.html`, and re-read
on every request, so an edit shows on reload.

### Tests

```bash
uv run pytest                 # fast suite
uv run pytest -m browser      # headless Chrome tours of desktop, phone and scoped family sharing
```

They run on a made-up library built fresh for each run (`tests/library.py`): 73 photos with vectors from a fake search
model and generated thumbnails, including the cases the duplicate finder got wrong on a real library (different
receipts, different screenshots, look-alikes years apart, a chain of shots that drifts). Nothing touches your library,
the model, iCloud or Photos: the libraries that would (osxphotos, torch, sentence-transformers) can't even be imported
during tests, and a stand-in records what would have been added to which album. So the tests pass on a fresh clone,
before indexing, without Photos access or the model; the first run takes ~30 s longer while UMAP compiles itself. The phone tests connect
through this Mac's Wi-Fi address when they need a second device's perspective. Those cases skip when offline.
The [CI timing comparison](FINDINGS.md#test-server-startup-on-macos) covers the full fast suite on the family-sharing branch.

### Releasing

An installed copy keeps its index across upgrades, so a new version must still open the index an older one made.

1. Update `version` in `pyproject.toml`, run `uv lock` and review [the release notes](CHANGELOG.md).
2. Complete the [security checks](docs/security.md#checks-before-publishing) and run the fast and browser suites. The fast suite includes a synthetic upgrade from 0.3.0.
3. Build from the release commit with `uv build` in a clean checkout. Inspect the source archive and wheel.
   Install the wheel in a fresh environment and check both entry points and the packaged web page with temporary data.
4. Tag the tested commit with the version from `pyproject.toml` prefixed by `v`. Push the release commit and tag.
5. Publish only the two tested archives with `uv publish` and `UV_PUBLISH_TOKEN`. Verify the published
   version with a clean install and check that `photosearch update` finds it.

### Demo videos

To show photosearch without showing your photos, index a separate Photos library of photos you're happy to share into
its own data folder (`PHOTOSEARCH_DATA=data-demo uv run photosearch index`) and serve it with `serve --demo`
(presenter mode: no phone pairing, no opening photos in Photos, and it refuses your own `data/`). `photosearch
demo-check data` checks that nothing from your own library shows. [`demo/README.md`](demo/README.md) has the whole
reshoot, with [reshoot](https://github.com/mumit/reshoot): recording the web app, Claude Code and the album in Photos,
checking every frame, and cutting the video.

### Experiments: `photosearch eval`

To see whether a change to the index makes search better or worse, compare it with the index on a random sample:

```bash
uv run photosearch eval run tokens70 tokens=70 --speed 200   # re-embed 2,000 photos at 70 vision tokens
```

Other variants: `dims=256` (the vectors cut short), `bits=1` or `bits=8` (compressed vectors), `index=PATH` (another
index of the same library). Rules for ranking are compared over the whole library instead, two at a time:
`search` (as the app searches), `search=nohub` (without the penalty for photos that match everything) and
`search=check` (with ✨ smart search's Jev check):

```bash
uv run photosearch eval run jev search=check --a search --queries my-searches.txt
```

The run prints how much the two agree over 50 searches. It also writes one blind sheet per
search to `data/eval/<name>/sheets/`, with each variant's top 5 as rows X and Y in random order. Judge each sheet by
noting which photos fit the search, and which row's first photo fits better:

```bash
uv run photosearch eval score tokens70 7 --x 1,2,4 --y 1,3 --first x
uv run photosearch eval report tokens70     # unblinded: which variant's photos fit better
```

The easier way to judge is in the page: **Play → Judge a Test** shows each search with its two rows; tap the photos
that fit and say whose first photo is better. It works on a phone too (`serve --lan`), so someone else can be a second
judge. Each judge's answers are kept under their name, the results are shown once they've judged every search, and
the report says how often two judges called a photo the same way. An AI agent can judge through MCP (`eval_sheet` and
`score_eval_sheet`, under its own name; any of Claude's apps judges as `claude`), or Claude from the terminal with
`--judge claude`.

To measure retrieval of an exact photo or video moment, use `photosearch eval known-items`. It reports target rank
and success@10, and can summarize timed trials in PhotoSearch and other tools. See the
[known-item evaluation protocol](docs/known-item-evaluation.md).

### Measurements

Indexing speed on an M3 MacBook (16 GB) with a 17k-item library (16.2k photos, 750 videos, 13.3k originals in iCloud only):

| Setup | Photos/s | Full library |
|---|---|---|
| PyTorch MPS bf16, 280 vision tokens (default) | ~2.0 | 2 h 20 min (16,927 photos, measured) |
| PyTorch MPS bf16, 70 vision tokens | ~9 | ~30 min (estimated from 2,000 photos) |
| MLX (`mlx-community/embeddinggemma-2-bf16` via mlx-vlm) | ~1.3 | no gain, dropped |
| CPU fp32 | ~0.3 | — |

**Warm search.** On an M3 Pro, a word search for 48 results on 100,000 synthetic items took 8.2 ms,
down from 252 ms before the [SQLite](FINDINGS.md#sqlite-indexes-for-dates-and-quick-vectors),
[ranking](FINDINGS.md#warm-search-ranking) and [cache](FINDINGS.md#vector-cache-revisions-and-photo-details)
changes. These medians cover nine warm backend calls with generated vectors. Creating the fixture took
11.4 seconds, up from 3.0 seconds. See the [combined comparison](https://github.com/mumit/photosearch/pull/26)
for the setup. In a separate [desktop browser experiment](FINDINGS.md#end-to-end-search-latency) with
17,000 synthetic photos and the real query encoder, the median time from Enter to a visible row was 129 ms
for a new query and 97 ms for a repeated one on a warm server.

**Tidy up.** On an M3 Pro, scanning 100,000 synthetic photo vectors for duplicates took **18.49 s**, down from
36.57 s (49% less time). Peak process memory fell from 2,559 to 1,096 MiB (57% less). The fixture had no
matching pairs, so real groups that need thumbnail checks can take longer. See the
[17,000 and 100,000 photo benchmarks](FINDINGS.md#cold-duplicate-scans).

**Finding a specific photo.** In a [small demo pilot](FINDINGS.md#known-item-search-pilot), six of eight targets
ranked first and all eight ranked in the top ten. The reviewer saw each thumbnail before writing the query.
Finding a photo from memory still needs a timed trial.

Everything else measured, and how each setting was chosen (vision tokens, the quick index, compressed vectors, other
languages, sound, Why, Then and Now, the search box), is in [FINDINGS.md](FINDINGS.md).

**Ideas next:** see [ROADMAP.md](ROADMAP.md).

## License

[MIT](LICENSE). The search model, [EmbeddingGemma 2](https://huggingface.co/google/embeddinggemma-2), is Google's, under Apache 2.0; it's downloaded separately, not part of this repo.
