# Findings and learnings

What the experiments on photosearch found, how each setting in the code was chosen, and when to measure again.
[README.md](README.md) says how to use the app; this file says why it works the way it does.

Unless a section specifies a different dataset, measurements used about 17,000 items (16,200 photos, 750 videos) on an M3 MacBook. Most
judging by eye was done blind by one judge (Claude), so small differences are within what a second judging would
move. New experiments go through `photosearch eval` (README → Experiments) and get a section here. A second judge
can now judge the same sheets in the page (Play → Judge a Test), and the report says how often two judges agree.

## Lessons that keep coming back

1. **Agreement isn't quality.** A change can reorder results a lot and still find photos that fit as well. 70
   vision tokens changed the first photo in more than half of searches but was only slightly worse by eye. Searches
   in Hindi shared only 10 to 16 of the first 24 with English, yet fit better. So judge the photos, blind, as well
   as counting overlap.
2. **Some things score high against everything. Subtract a baseline.** A loud video clip, a patch of sky and a quick
   vector all sit close to *any* words, so their raw scores flatter them. The fix that worked each time: score by how
   much closer something is to the search than to everyday descriptions (`SOUND_BASE` for sound, `BASE` for Why, the
   app's own search words for quick vectors). For photos that match everything, a CSLS penalty on every photo made
   things worse, but a small one only for the photos that crowd many first pages helped (see Where search breaks down).
3. **Each search's scores sit at their own level.** No single score splits right from wrong across searches: a wrong
   sound for "a baby crying" scored higher than a right one for "music playing". Cut-offs are compromises, set where
   most right ones stay in the first page.
4. **Set cut-offs from marked examples, not from 0.5.** `SOUND_AT` was set by ear, `FOCUS` and Then and Now's
   thresholds by eye, and the Jev model's yes/no cut-offs (0.7 to 0.85) on labelled queries.
5. **Brute force is fine at this size.** All vectors are 52 MB and a search over them takes 0.6 ms in NumPy. No
   vector database, no compression.
6. **Vectors from different settings don't mix.** The index refuses other models and vision tokens. The one exception,
   the quick first index, needs a correction to mix fairly.
7. **Check what the model already does before adding a signal.** Reading the words in photos looked like a fix for
   text searches, but the model already read big, clear text, and mixing the read words in made search worse. They
   help only when asked for (Words in photos).

## Speed

| Setup | Photos/s | Full library |
|---|---|---|
| PyTorch MPS bf16, 280 vision tokens (default) | ~2.0 | 2 h 20 min (16,927 photos, measured) |
| PyTorch MPS bf16, 70 vision tokens | ~9 | ~30 min (estimated from 2,000 photos) |
| MLX (`mlx-community/embeddinggemma-2-bf16` via mlx-vlm) | ~1.3 | no gain, dropped |
| CPU fp32 | ~0.3 | — |

Videos take about 6 s each, mostly for the frames.

## End-to-end search latency

Measured on an Apple M3 Pro with 36 GiB of memory (macOS 27.2.1, Python 3.12.13, NumPy 2.5.4 and Chrome
159.0.8154.107). The benchmark populates a temporary folder index with 17,000 deterministic synthetic vectors and
thumbnails from 96 generated JPEGs. It opens the app in headless Chrome at 1280 × 900, enters each query in the
search box and presses Enter. It measures to the first row of visible, loaded thumbnails plus one animation frame.
The loopback HTTP time is Chrome’s resource timing for `/api/search`. The render interval starts when that
response finishes and includes layout, thumbnail requests and paint. The app’s local smart parsing and route
transition also run during the full measurement. Quiet Home keeps background suggestions out of the run.

| Encoder and phase | Samples | Enter to row (ms) | Search HTTP (ms) | Response end to row (ms) | Query embedding (ms) |
|---|---:|---:|---:|---:|---:|
| Fake, first search | 1 | 124.1 | 28.8 | 69.0 | 0.08 |
| Fake, new query | 20 | 96.9 / 106.8 | 8.0 / 13.3 | 58.0 / 59.2 | 0.09 / 0.13 |
| Fake, repeated query | 20 | 97.0 / 97.3 | 4.4 / 5.0 | 61.4 / 61.7 | <0.01 |
| EmbeddingGemma 2 on MPS, first search | 1 | 353.6 | 242.8 | 88.6 | 24.85 |
| EmbeddingGemma 2 on MPS, new query | 20 | 130.6 / 131.2 | 35.0 / 41.9 | 62.3 / 66.3 | 28.83 / 35.06 |
| EmbeddingGemma 2 on MPS, repeated query | 20 | 97.4 / 97.9 | 5.1 / 5.7 | 60.6 / 61.5 | <0.01 |

The table records the baseline before the empty-clip optimization below. For the 20-query groups, each cell
shows median / p90. Each first search is one observation after the server
finishes warming up. Loading the cached model and preparing labels took 5.47 s in this run (44 ms with the fake
encoder). The first real search also spent 189 ms embedding the sound baselines on the first clip-cache load,
even with no video moments. On a warm server, a new query took about 29 ms to embed and the browser took about
62 ms from receiving the search response to displaying the first row. Repeating the queries exercised the app’s
query cache and still made HTTP requests for results. The fixture measures desktop loopback latency on an
already-built photo index with an empty label vocabulary.

Skipping sound baseline embeddings when the clip index is empty brought the first real search to 141 ms in one
repeat, down from 354 ms in the baseline observation. Its HTTP request took 59 ms (243 ms before) and the app's
handler took 56 ms (240 ms before). The warm medians were 129 ms for new queries and 97 ms for repeated queries.
The clip cache still builds its sound baseline when it loads rows. A regression test runs a search before and
after adding a sound moment to verify both paths.

Reproduce from the checkout with Chrome installed. The first command uses the fake encoder and the second
requires the model weights already cached. Both use the synthetic folder and keep the server on loopback.

```bash
PYTHONPATH=src uv run python experiments/performance/end_to_end_search.py
PYTHONPATH=src uv run python experiments/performance/end_to_end_search.py --real-model
```

## SQLite indexes for dates and quick vectors

`photos(quick)` covers the count used by progress and covered the vector cache's original row stamp. `photos(date)`
covers the grouping used to recognize placeholder capture times and serves date-range lookups. Date-filtered rankings
still take equal scores in the previous row order. Stories keep chronological order and retain the previous
order for equal timestamps. SQLite updates the date index as dates are corrected, restored or republished.

From a checkout of `8a7d745`, run the same workload with either library size:

```sh
PYTHONPATH=src uv run python experiments/performance/measure.py --rows 17000
PYTHONPATH=src uv run python experiments/performance/measure.py --rows 100000
```

The benchmark uses a disposable synthetic database, fake 768-dimensional vectors and synthetic video moments.
Both runs use the same code, alternating rounds with and without the two SQLite indexes. It compares outputs
for every timed input and prints the SQLite query plans. Times are warm medians over ten calls per case. Model
inference, the first load of the matrix and source library checks are outside these timings.

On an M3 Pro with SQLite 3.50.4 and NumPy 2.5.4, both sizes returned identical results in all timed reads.

| Operation | 17,000 stock → indexed (ms) | 100,000 stock → indexed (ms) |
|---|---:|---:|
| Vector cache poll | 11.89 → 0.57 | 79.40 → 3.78 |
| Index progress | 26.96 → 13.22 | 153.44 → 87.18 |
| Word search | 50.36 → 9.18 | 292.36 → 65.10 |
| One-day search | 56.56 → 5.36 | 342.00 → 42.41 |
| One-year search | 61.49 → 8.32 | 362.06 → 60.78 |
| Person search | 76.52 → 36.53 | 489.94 → 275.38 |
| Story cover | 57.26 → 4.97 | 418.75 → 41.25 |
| Around | 49.60 → 19.97 | 420.69 → 149.35 |
| Trips | 54.34 → 45.54 | 349.25 → 337.00 |

The two indexes took 35 ms to build and used 1.12 MiB of extra pages at 17,000 items. At 100,000 items they took
332 ms and 4.05 MiB. SQLite dropped the temporary sort for grouping timestamps. Trips still visits nearly every
dated photo to find home and travel days, so the date index made less difference there.

## Vector cache revisions and photo details

SQLite triggers update one revision row in the same transaction as edits to photos, corrected dates and video
moments. Warm calls check that row. The revisions distinguish same-size libraries, committed replacements and
rolled-back edits. The moment cache follows photo membership for its join. Correcting a date refreshes dependent
suggestions and duplicate groups while reusing the vector matrix. Both matrix caches follow visibility reconciliation.

Photo details check whether the date index has a 50th row with each requested timestamp. Recorded placeholder
dates from the date detective still count. This replaces a full date grouping when fetching result cards.

To reproduce from the current checkout, use the same fixture and script against a worktree of the preceding search
implementation. Add `--rows 100000` to both commands for the larger fixture.

```sh
git worktree add --detach /tmp/photosearch-before-cache 3b7678e
PYTHONPATH=/tmp/photosearch-before-cache/src uv run python experiments/performance/measure.py --caches --repeats 12
PYTHONPATH=src uv run python experiments/performance/measure.py --caches --repeats 12
```

On an M3 Pro, SQLite 3.50.4, NumPy 2.5.4. The two checkouts returned identical result digests at each size. Times
are warm medians over 12 calls. The update workload writes and commits 32 replacement vectors as one transaction.

| Operation | 17,000 before → after (ms) | 100,000 before → after (ms) |
|---|---:|---:|
| Vector cache poll | 0.549 → 0.002 | 3.342 → 0.002 |
| Video moment cache poll | 0.086 → 0.002 | 0.462 → 0.002 |
| Details for 48 items | 1.776 → 0.539 | 8.891 → 0.588 |
| Details for 5,000 items | 60.228 → 61.049 | 76.853 → 92.620 |
| Word search | 4.887 → 2.019 | 28.546 → 10.227 |
| Commit 32 vector updates | 0.310 → 0.861 | 0.416 → 0.939 |

The large end-to-end detail batch varied between runs during other synthetic app and test activity. Paired SQL
reads in one connection excluded thumbnail checks and compared grouping with indexed lookups. At 5,000 details
the SQL took 11.5 → 11.8 ms on 17,000 items and 28.6 → 18.7 ms on 100,000. At 10,000 details the SQL took
20.9 → 22.6 ms and 36.5 → 35.7 ms, respectively. All batches use the same query. Revision maintenance added
about 0.5 ms per batch of 32 writes.

## Vision tokens (70 against 280)

The model cuts a photo into squares ("vision tokens"). 280 is the default; 70 is 4.7× faster.

On 2,000 random photos, the 70-token vectors have mean cosine 0.95 to the 280-token ones (5% are below 0.91, the
lowest 0.73). Over 50 searches of those 2,000:

| 70 tokens vs. 280 | Result |
|---|---|
| Same photo first | 22 of 50 searches |
| 280's first photo still in 70's top 5 | 45 of 50 |
| Top 10 in common | 6.4 on average |
| First 24 (one page) in common | 16.5 on average |

Judged by eye, blind: at 280 tokens, 194 of the 250 photos fit the search; at 70, 187. Where the first photo
differed (28 searches), it was about as good in 22, better at 280 in 4 and better at 70 in 2. Judging the same
sample again in a new blind order gave 192 and 185, and the same 4, 2 and 22.

**Decision:** 280 stays the default. 70 mostly reorders results and is only slightly worse, which is why the quick
first index uses it.

## First full-quality index on MPS

An offline run on an Apple M3 Pro used 32 generated JPEGs across eight aspect ratios, PyTorch 2.14.1, Transformers
5.19.0 and Sentence Transformers 6.1.0. The cached EmbeddingGemma 2 model ran with MPS bfloat16 and 280 vision tokens.
Model loading took 4.8–5.7 s. Each trial rewrote the index from empty. The first encountered a cold folder scan;
later trials reused folder metadata and the loaded model. OCR and video indexing were outside this trial.

| Photos per batch | Warm photos/s | Time to first commit after model load |
|---:|---:|---:|
| 4 | 2.08–2.15 | 1.86 s warm, 2.97 s cold |
| 8 | 2.12–2.17 | 3.71 s in the timed trial |
| 16 | 1.94–2.08 | 7.74–8.45 s warm, 8.73 s cold |
| 32 | 1.99 | 16.11 s |

At batch 16 the encode call took 89–92% of the cold trial after model load. Preprocessing within that call took
0.16–0.17 s, JPEG decoding took 0.37–0.38 s, and reading the cold folder took 0.25–0.47 s. Both the vision and text
towers used scaled dot-product attention. Batch 32 increased the MPS driver's allocation sampled after each trial by
about 2 GiB in the same process. The driver metric includes cached allocations and is a snapshot.

About 5–10% of the allocated vision patch positions were padding. Trimming the trailing padding common to every
image in a batch took the timed batch-16 trial to 2.15 photos/s and batch 4 to 2.24 photos/s. Reshaping the inputs
depends on the processor and model agreeing on patch order and pooling, so that experiment stayed in the benchmark.
Batch sizes 4, 8 and 32 and the padding experiment each reproduced all 32 baseline vectors component for component.
`photosearch eval run` found the same first result on all 12 searches and complete top-10 and top-24 overlap.

A first full-quality MPS index defaults to four photos per batch at 280 tokens. That made the first SQLite commit
about three seconds after model load in the cold folder trial. The page has its own refresh schedule. Existing indexes
use larger batches by default, where a smaller batch would invalidate search's full in-memory vector cache more often
as new photos become searchable. Steady throughput varied across these short runs. The trial measured JPEGs in a
synthetic folder on one Mac, with no active search traffic.

Reproduce with a cached model and installed dependencies. The benchmark makes its own temporary photos, index and
registry, and runs offline. Append `auto 16` to try the checkout's default first, followed by the 16-photo baseline.

```bash
PYTHONPATH=src uv run --offline python experiments/performance/initial_index.py
```

## Quick first index (`index --quick`)

`index --quick` reads photos at 70 tokens (about 9 a second against 2), then the next plain `index` redoes them at
280, newest first. Until then, the index holds a mix.

**The problem.** A 70-token vector scores 0.019 higher against words than the same photo's 280-token one. Small, but
search ranks by small differences: with a quarter of photos still quick, they took half of each search's first 24.

**The fix.** Each quick vector is moved back along the direction the app's own words share (`quick_shift()` in
`index.py`, from the interest words plus a few everyday ones), by the 0.019 gap. Measured on 2,000 photos, with the
fix set on 1,000 photos and 25 searches and tested on the rest:

| Still quick | First 24 the same as an all-280 index, with the fix | without |
|---|---|---|
| a quarter | 21.8 | 18.4 |
| half | 19.5 | 15.8 |
| three quarters | 18.2 | 15.6 |

With the fix, quick photos take their fair share of the first 24.

**What didn't win.** Subtracting the gap from search scores worked as well for search, but not for features that
compare photos with photos (the time machine, smart albums, look-alikes). Fixing the vectors covers all of them. A
least-squares map from 70 to 280 overfit and made things worse.

**Measure again** with a new model, or if `QUICK_TOKENS` changes.

## Shorter or compressed vectors

Same sample and searches as vision tokens:

| Variant | Same first photo | First 24 in common |
|---|---|---|
| int8 | 49 of 50 | 23.1 |
| 256 numbers | 27 of 50 | 18.4 |
| 1 bit per number | 24 of 50 | 14.4 |
| 128 numbers | 21 of 50 | 11.6 |
| 1 bit, then the best 100 rescored with full vectors | 49 of 50 | |

**Decision:** none is used, since search is already fast (lesson 5). int8, or 1 bit with rescoring, is the path if a
library ever gets 10× bigger. The "photo anchor" published by pastel-labs on Hugging Face only matters for 1- or
4-bit vectors.

## Searches in other languages

24 searches in Spanish, French, Hindi, Chinese, Arabic and Bengali, over the whole library, judged blind against the
English ones (the top 5 of all seven in random order). Photos that fit, of 120:

| Hindi | Chinese | English | French | Spanish | Arabic | Bengali |
|---|---|---|---|---|---|---|
| 104 | 102 | 94 | 93 | 92 | 91 | 88 |

So search works in any of them, with no change. The results differ from English (10 to 16 of the first 24 in common)
but fit as well. Bengali was the weakest, on mountains, group photos, trains and babies. The gaps between the first
six are within what a second judging would move.

## Sound in videos (`SOUND_BASE` and `SOUND_AT`)

`photosearch videos` cuts each video's sound into 10-second pieces, and the model turns each piece into a vector in
the same space as text. A video ranks by its best moment: its poster, a later frame, or a piece of sound. Frames
score exactly like photos. Sound needs two corrections.

**`SOUND_BASE`: take away the head start of loud clips.** A trampoline park or a stadium scores fairly high against
*every* search, so raw sound scores put noisy videos everywhere. `SOUND_BASE` is a list of everyday home-video
sounds ("people talking", "background noise", "voices", "a room"…). Each piece of sound gets a baseline, its average
closeness to that list, and scores by how far above it your search is:

> margin = (sound vs. search) − (sound vs. everyday sounds)

A clip now scores well only when it sounds like *your* words. On 50 videos, real matches stood out by +0.09 to +0.19
(Happy Birthday over a cake, laughing on a couch), and the rest by about 0.

**`SOUND_AT`: put sound on the photos' scale.** The margin is about 0.1, while good photo matches score 0.65 to
0.80. To rank them together, the app adds a constant:

> sound score = margin + `SOUND_AT` (0.59)

So `SOUND_AT` is the dial for how much sound shows up. Higher brings more videos by sound, wrong ones too; lower lets
only the clearest sounds in among the photos. For "people laughing", the 24th result scores 0.697, so a sound must
stand out by about 0.11 to reach the first page.

**How `SOUND_AT` was set.** By ear. For 12 searches ("people laughing", "a dog barking", "waves crashing on a beach"),
the sound matches ranked 1 to 4, 8 and 16 were played back in random order, without their scores, and each marked as
the searched sound, something else, or can't tell (`data/sound-marks.json`). Then each value of `SOUND_AT` was tried,
counting the right and wrong heard videos in each search's first 24:

| `SOUND_AT` | Right | Wrong |
|---|---|---|
| 0.59 (chosen) | 19 | 6, all "a dog barking" bringing up kids shouting |
| 0.62 (first guess) | 24 | 18 |

**What it hears, and what it doesn't.** Of 72 marked clips: 38 right, 33 wrong, 1 can't tell. Happy Birthday,
laughing, clapping, cheering and music come up well. The model hears the *kind* of sound more than its source: kids
shouting matched "a dog barking", singing matched "birds singing", a fairground ride matched "fireworks". The margin
told right from wrong only a little (0.62, where 0.5 is chance), because of lesson 3: "a baby crying" got six wrong
matches at +0.10 to +0.12, and "music playing" six right ones at +0.03 to +0.05. Scoring each sound against all sounds
for that search, or adding "children playing" to `SOUND_BASE`, didn't help.

**Other checks.** Spoken and made-up test sounds (a weather forecast, "happy birthday", beeps, noise) each scored
highest on their own description. Text and image vectors are the same with the audio encoder loaded or not. ✦ Looks
like this uses only frames, since a photo has no sound.

**Measure again** with a new model or a change to `SOUND_BASE`, since both move the margins. More videos don't.

## Warm search ranking

On an M3 Pro with NumPy 2.5.4, the [synthetic benchmark](experiments/performance/search_hot_path.py) measured
40 calls per workload after warming the index in memory. One item in 25 was a video with 18 frames and six
sound windows. Photos, clips, queries and labels had unit-length, 768-dimensional float32 vectors. The timings
include SQL filters where present. Query encoding, cache checks, and rendering are outside the measurement.

| Workload | 17,000 before | 17,000 after | 100,000 before | 100,000 after |
|---|---:|---:|---:|---:|
| Best video moments | 3.12 ms | 0.73 ms | 18.47 ms | 4.88 ms |
| First 48 word results | 5.84 ms | 1.52 ms | 37.25 ms | 9.95 ms |
| Date range | 4.00 ms | 1.54 ms | 26.14 ms | 11.55 ms |
| Collection (5% of library) | 4.29 ms | 1.19 ms | 25.05 ms | 8.26 ms |
| All word candidates | 10.33 ms | 6.79 ms | 69.24 ms | 47.76 ms |
| Person filter without words | 11.45 ms | 9.78 ms | 73.81 ms | 60.43 ms |

NumPy picks the first highest-scoring clip for each video. At load time, the clip index records which kept
frame goes with each sound. This lookup added about 5 ms and 32 ms to the two fixture loads. Word search reuses
the cached per-photo penalties and uses partial selection for small pages with distinct scores through the page
boundary. The full sort still handles ties. Filters without search words use the matching row positions and the
cached interest scores directly.

Every workload produced the same complete result digest before and after. The dense reference tests also check
ties across the page boundary, sound windows halfway between frames, and what happens when a video has only a
frame or only sound. To reproduce, run the command below. From an older checkout, pass the absolute path to this
script with that checkout's `src` on `PYTHONPATH`.

```bash
PYTHONPATH=src uv run python experiments/performance/search_hot_path.py 17000
PYTHONPATH=src uv run python experiments/performance/search_hot_path.py 100000
```

## SQLite metadata reads

The index on `(persons, place, uuid)` lets SQLite scan name and place filters without visiting vector pages.
These filters restore vector order before ranking, so equal scores keep their order. Searches with additional
date or media filters keep their existing SQL order. Smart Search masks names from distinct tag lists, so repeated
lists are only decoded once. A partial index on the UUIDs of video rows lets the indexing progress check visit
just the videos and their read status.

On an M3 Pro with SQLite 3.50.4, five warm reads per case on 100,000 synthetic rows gave the following medians.
Each layout has the date and quick-vector indexes. The wide index includes kind and date in addition to the
narrow index's columns. The split layout stores the 3 KiB embedding in a separate table keyed by UUID.

| Operation | Stock | Narrow | Wide | Narrow + video | Split |
|---|---:|---:|---:|---:|---:|
| Person filter | 86.73 ms | 24.12 ms | 24.96 ms | 24.19 ms | 37.47 ms |
| Place filter | 87.03 ms | 27.15 ms | 29.29 ms | 26.43 ms | 31.20 ms |
| Person and date range | 7.23 ms | 7.87 ms | 7.83 ms | 7.90 ms | 6.22 ms |
| Smart Search name masking | 132.60 ms | 6.00 ms | 6.74 ms | 5.98 ms | 19.14 ms |
| Video counts | 62.97 ms | 63.61 ms | 6.60 ms | 0.88 ms | 6.83 ms |
| Index progress | 66.41 ms | 66.55 ms | 8.73 ms | 2.71 ms | 8.93 ms |
| Read all vectors | 125.92 ms | 120.90 ms | 120.23 ms | 120.89 ms | 118.20 ms |
| Database space | 400.77 MiB | 409.08 MiB | 412.09 MiB | 409.28 MiB | 425.27 MiB |

The compact pair adds 8.51 MiB at 100,000 items and 1.46 MiB at 17,000. Adding both indexes to the existing
fixtures and checkpointing took 220 ms and 31 ms respectively. At 17,000 items, the person filter went from
15.24 ms to 3.85 ms and progress from 13.76 ms to 0.49 ms. The compact pair had the lowest progress read time,
and its name and place reads were faster than the split layout. The application keeps the vectors in the photos
table and creates the new indexes when opening an existing database.

The benchmark checks identical results across layouts, including filter order and masked names. It times SQL
filter matching before scoring and runs the actual name masking and progress functions with synthetic metadata.
Exact counts and timing vary with the number of distinct names, places and videos.

```bash
PYTHONPATH=src uv run python experiments/performance/metadata_storage.py --rows 17000
PYTHONPATH=src uv run python experiments/performance/metadata_storage.py --rows 100000
```

## Why did this match (`why.py`)

**Where.** A photo's vector is the mean of its squares' vectors (a grid of about 19 × 14), so each square's score is
its exact share of the photo's score, from one pass of the model (0.5 s). As with sound, a square counts by how much
closer it is to the search than to everyday descriptions (`BASE`), because stray squares of sky scored high for
anything. Tested by covering the hottest quarter of 17 photos (6 searches) and measuring how far the score fell:

| Which quarter covered | Score fell by |
|---|---|
| hottest, against everyday descriptions (used) | 0.032 |
| hottest, by covering squares one at a time (16 s a photo) | 0.027 |
| hottest, by plain score | 0.025 |
| random | 0.002 |

**Whole scenes.** A search for a whole scene (a backyard, a pool) doesn't sit in any one part: 64-74% of the lit part
sits in the hottest quarter, against 80-92% for a dog or a balloon. So below `FOCUS` = 0.77 it says the whole scene
matches. Judged by eye on 20 searches: small, clear things light up well (a soccer ball, a lighthouse, a bowl of
noodles); a small dog in a group photo or an airplane wing don't.

**Which words.** Each word is left out in turn and the score compared. It was right each time it said a word didn't
fit (a balloon that was the sun, fishing with nobody fishing). A word counts as not fitting only when leaving it out raises the score by more
than 0.005 (`MISFIT`); smaller changes are noise.

**What it sees.** Photos' labels as words (those on 3+ photos, without the 40 most common, which fit everything): on
1,500 photos, one of its top five was among Photos' own labels for 71%, against 5% for the five most used labels.

## Then and Now

Judged by eye on sheets of the best pairs.

- **Same spot.** With GPS (within 150 m, 4+ years apart), pairs above 0.8 were nearly all the same spot. Matching by
  look alone found places that look alike instead (Angkor Wat and Teotihuacán, two different aquariums), so both
  photos need GPS. Above 0.97 a pair is one photo saved twice. Clutter (an ID shot twice, floors, price tags) is left
  out. 32 pairs on 16,000 photos; only photos from 2016 on have GPS here. The scene decides, not who's in it, so many
  are one child, then a younger sibling in the same spot.
- **Same person.** Pairs above 0.88, in photos with at most 2 named people, were nearly all good (45 pairs, from 2009
  on). Below that, or with more people named, they were parties: one face among many in a dining room that looks like
  every other.

## Recreate This

Ranking old photos of one or two named people by a few posing descriptions ("a child posing for the camera", "a
parent holding a baby, posing for a photo") found kid portraits and parent-with-baby shots. The general interest score
found busy scenes (a trampoline, a party) that can't be redone. Matching the new shot (0.80, then you confirm) isn't
measured yet: it needs a real recreation.

## Where search breaks down

Which kinds of search the model gets wrong, and which photos it gets wrong for every search.

**Searches by kind.** 65 searches in 10 groups, over the whole library, each first 10 judged by eye (650 photos):

| Group | Photos that fit | Weakest |
|---|---|---|
| Activities (swimming, martial arts, a trampoline) | 67 of 70 | |
| Rooms (a kitchen, a bathroom, a classroom) | 54 of 60 | a living room, 8 |
| Events (a birthday cake, a wedding, a stage performance) | 54 of 60 | a Christmas tree, an amusement park, 8 |
| Big scenes (snowy mountains, a lake, a city skyline) | 60 of 70 | a sunset, 6 |
| People (a baby, a crowd, a man in a suit) | 60 of 70 | a selfie, 6 |
| Animals (a parrot, a shark, a dinosaur) | 59 of 70 | a cat, 1 (there are hardly any cats) |
| Counting and mood (three people, a happy moment) | 50 of 60 | one person alone, 4 |
| Small objects (a candle, a vase, a ball) | 57 of 70 | a bicycle, a candle, a vase, a ball, 7 |
| Text and documents (a receipt, a whiteboard) | 47 of 60 | a printed page, 3; a chart, 6 |
| Light and style (dusk, fog, black and white) | 38 of 60 | a close-up, 3; black and white, dusk, 5 |

546 of 650 in all (84%). What went wrong:
- **Searches for how a photo looks, not what's in it.** "A close-up" found accidental shots of skin and fingers.
  "Black and white" and "one person alone" found black frames. "Dusk" found a red sun in midday wildfire smoke.
  "Fog" and "a very dark photo" were fine.
- **Printed pages and charts** brought up whiteboards, screenshots and blank paper.
- **Small things** do worse than scenes, as Why found: a bicycle in a garage, a candle on a lamp.
- **Counting** did better than expected ("three people" 10 of 10, "exactly two children" 9 of 10), but "one person
  alone" didn't.
- **"A cat" and "a dog"** fail because the library has almost none (Photos labels 1 photo "Canine"; its 31
  "Feline" are tigers). Earlier low scores for fireworks, a church interior and a picnic were the same: nothing to
  find. So a low score alone doesn't mean the model failed.
- **Photos' labels can't stand in for judging.** "People eating" was 10 of 10 by eye, yet held only 1 of the 34
  photos Photos labels "Eating" in its first 100; "a graduation or ceremony" had 8 of 10, and 11% of its label.

**Photos that match everything.** Searching for each of Photos' 639 label words (`why.vocab`), a photo would be in
0.9 first pages (24 photos) by chance. A few are in 20 to 42, and 62% of the library is in none. The worst, by eye:
accidental shots (a finger over the lens, a pocket, orange blur, a floor), close textures with no subject (rock
pools, leaves, dry grass, ground), and small animals far off in dry fields. A model like this puts such photos near
the middle of the space, close to everything. Research calls this hubness: in a space with this many dimensions, a
few points are near most searches and many are near none. Published fixes, such as CSLS, take off how close a point is
to everything else, as the penalty below does.

**The fix (`hub_penalty` in `search.py`).** For a search by words, a photo loses up to 0.04 by how many of those
first pages it's in (up to 40). Judged blind, on photos only, the photos it changes in the first 10:

| Searches | Photos changed | Fit, of those leaving | Fit, of those coming in |
|---|---|---|---|
| 50 from `photosearch eval` | 41 | 25 | 30 |
| the 65 above, new to it | 74 | 50 | 68 |

On the 65, it helped most where search was weakest: in light and style, 1 of the 10 photos leaving fit and 9 of
those coming in; text, 2 against 5; small objects, 6 against 9. A gentler 0.02 changed half as many and was even
(15 against 15). The counts take 0.12 s, once per index change. Looks like this (photo to photo) is unchanged.
Needs 100+ label words, so a new library's searches stay plain.

**Not used: leaving accidental shots out of search** (the 30 from Tidy up). It helped where they crowded in (black
frames for "a street at night") but changed only 12 photos over 115 searches, would hide them from "a very dark
photo", and the hub penalty already pushes them down.

**Measure again** with a new model, or if `why.vocab`'s words change a lot.

## Words in photos (`text.py`)

Text and documents were among the weakest searches above, so the Mac's own text reader (Apple's Vision framework)
now reads every photo once. The question was how to use what it reads.

**Reading.** The accurate level takes 0.05 s a photo after a slow first call, so all 16,200 photos took 14 minutes;
2,600 (16%) have words in them. The fast level is 3× quicker but misreads most text, and missed a third of the photos
the accurate one read (a passport, a door sign). Lines below 0.5 confidence are dropped: they're mostly guesses at a
texture.

**The model already reads big, clear text.** Before any change, 34 searches for words that are in the library (a
greeting on a banner, a garden's entrance sign, a game, a stock app, a store, a pharmacy label) found 189 fitting
photos in their first 10s, judged blind by eye. Several were 10 of 10 with no help.

**Adding a boost for read words made search worse.** Each photo got up to W more for the share of the search's
words written in it (rare words counting for more). Judged blind, all photos in the first 10s pooled:

| W | 34 searches for words: fits | of them, better / worse | 115 everyday searches: worse |
|---|---|---|---|
| 0 (now) | 189 | | |
| 0.03 | 187 | 3 / 3 | 7 |
| 0.06 | 179 | 4 / 9 | 21 |
| 0.1 | 173 | 4 / 10 | 40 |

It helped where the word was on paper (a store's name on receipts, an invoice) and hurt where the word is also
somewhere else: a city's name brought up passports that give it as a birthplace (9 fits to 0), "a marathon race" an
electric motor's label, "a cat" whiteboards and part numbers, "a happy moment" birthday banners, "a realtor for sale
sign" every listing photo with a REALTOR watermark. On the everyday searches it never helped.

**Small print is where the model can't read.** For 60 random words that are in 3 to 30 photos, the model's first 50
for the bare word held only 31% of the photos with that word written in them. So reading the text finds what
search can't, but only when asked for.

**What's used:** words in "quotes" must be written in the photo, and the rest of the search ranks those photos
(`"Costco" receipt`). Searches without quotes are unchanged.

**Measure again** with a new model (it may read more), or before trying a boost again: start from the cases above.

## Checking the first results with Jev

Jev (TypeSafe's text-only decision model) can't see a photo, so each of a search's first 40 photos was described
in words: the month and time it was taken, Photos' labels, what the search model sees (`why.sees`), how many named
people are in it, and its brightness, colour and detail measured from the thumbnail. Jev then answered "is this
likely a good result for the search?", and that answer, times W, was added to the photo's score.

**Measured on 16 of the weakest searches** (how a photo looks, counting and mood, small objects): all 640 photos
labelled by eye before Jev was asked, then the first 10 counted.

| How Jev was asked | AUC | Fits in the first 10s at W = 0 / 0.02 / 0.04 / 0.08 (of 160) |
|---|---|---|
| one photo per call | 0.71 | 121 / 129 / 128 / 133 |
| one photo per call, no image line | 0.70 | 121 / 128 / 129 / 130 |
| all 40 photos in one call | 0.75 | 121 / 132 / **136** / 135 |
| all 40 in one call, no image line | 0.72 | 121 / 127 / 133 / 136 |

Asking about all 40 photos in one call was better and much faster (0.1 to 0.2 s for a search, against 40 calls of
0.13 s). At 0.04 it helped most for "a black and white photo" (6 to 10), "a storm" (7 to 10), "a happy moment" and
"a ball" (7 to 9). It did nothing for "a close-up" or "one person alone", where the words can't tell skin from a face
or a lone person from an empty room, and "a vase" lost one.

**On 20 everyday searches** (a waterfall, a pool, a group photo), only the photos that move in or out of the first
10 were judged, blind. With all 40 in one call: W = 0.02 gained 6 fitting photos (5 searches better, 1 worse), 0.04
gained 9 (8 better, 2 worse), 0.08 gained 11 (8 better, 2 worse).

**What goes to TypeSafe:** the search and those descriptions, never the photo, names or places. An early run also
sent up to 12 words read from each photo (text.py). They're left out, since document photos hold IDs and forms, and
the numbers above are without them.

**Caveats:** one judge, and W was picked on the same searches it was measured on. 0.04 is the middle of a flat range.

**What's used** (`checks.py`): with ✨ smart search on, the first 40 photos are described, all in one call, at W =
0.04. It adds about 0.35 s to a search (0.25 s Jev, 0.1 s describing). Videos keep their place: they weren't measured.

**Measure again** with a new Jev model, or before using it for more than the first 40.

## Smart search without Jev (keyword rules and Laya)

✨ smart search uses Jev in two ways, and until this only worked with a TypeSafe key, so anyone installing from PyPI went
without:

1. **Reading the search box** (`smartbox.py`): five questions about the words typed, each with a few fixed answers.
   Photo, video or either; which season; which time period; does it want no people; does it want no selfies. Names
   are found locally and replaced with "someone" first, and years are found with a pattern.
2. **Checking the first results** (`checks.py`): the first 40 photos, described in words, are asked "is this
   likely a good result?" all in one call, and the answer nudges their order (see Checking the first results with
   Jev, above).

**This stage is about the first only.** The second has too few labels to train anything on (640 photos, one judge),
its gain is small, and a stand-in would have the same limit Jev has: it reads descriptions, not photos. Jev's
answers are never used to train another model: TypeSafe's terms forbid it.

**Measured** on 60 searches written and labelled for this, with names as "someone": 30 to pick each model's cut-offs
and its confidence floor for choices, then 30 fresh ones, scored only. Five answers each, so 150 per half. Where two
answers are fair ("last summer" in November is this year or last), either counts. The keyword rules were written
before the searches. A year in the search counts as "a named year" for every method, as smart search does.

| On the 30 fresh searches | Right of 150 | Kind | Season | When | No people | No selfies | A search |
|---|---|---|---|---|---|---|---|
| Keyword rules | **146** | 29 | 30 | 28 | 29 | 30 | under 1 ms |
| Jev as shipped (0.6 / 0.7 / 0.85) | **146** | 29 | 30 | 30 | 28 | 29 | 106 ms, over the network |
| Laya 0.5, classic encoder (ModernBERT-large), tuned | 141 | 30 | 26 | 28 | 28 | 29 | 122 ms on the GPU |
| Laya 0.5, default engine (Qwen3.5-0.8B reader), tuned | 126 | 25 | 30 | 23 | 21 | 27 | 267 ms, 2.5 min to load |
| Rules for the choices, classic Laya for yes/no | 144 | 29 | 30 | 28 | 28 | 29 | |

- **The rules miss phrasings they have no pattern for:** "not a soul around", "pics from last christmas", "last
  summer's camping trip", "photos only of…". **Jev's misses are scattered:** "recordings of someone singing" wasn't
  a video, and "photos only of the northern lights" came back as no people and no selfies.
- **Classic Laya missed seasons that were spelled out** ("winter hikes", "mountain lake, no people, autumn"). Laya's
  makers call it a base to specialise, not a zero-shot engine, and that's what it measured as here. Its yes/no answers
  added nothing to the rules'.

**Caveat:** the same author (Claude) wrote the rules, the searches and the labels above. Rules written first still
share the author's way of phrasing things.

**So 40 more searches** (`FRESH`) were written by a separate agent that never saw the rules, the other searches or
this work, told only to write what people really type for a family library (a third with nothing to read, the
rest phrased every which way, with tricky cases). Another agent labelled them from the question definitions alone.
The rules weren't changed after seeing them, and cut-offs stayed as picked on the first 30.

| On the 40 fresh searches | Right of 200 | Kind | Season | When | No people | No selfies |
|---|---|---|---|---|---|---|
| Keyword rules | 196 | 39 | 40 | 37 | 40 | 40 |
| Jev as shipped | **198** | 39 | 39 | 40 | 40 | 40 |
| Laya, classic encoder | 186 | 37 | 37 | 36 | 37 | 39 |
| Laya, default engine | 169 | 33 | 38 | 31 | 29 | 38 |

- **The rules' four misses:** "last summer" and "last yr" (no time read), "when someone was a toddler" (not read as
  long ago), and "winter skiing pics 2023 **not the videos**", read as wanting videos. They'd be easy to add, but
  only with another set of fresh searches to check them on.
- **Jev's two:** "snowy mountains no people" as winter, which the labeller called no season (a fair call either way),
  and "selfies with someone at the concert" as photos only.
- **Laya** missed seasons and "not the videos" too, and on one search turned every answer around.
- Jev answered a few of the first 60 differently from the earlier run, so its tuned cut-offs moved slightly.

**The rules, fixed, on another 37** (`FRESH2`). The four misses were fixed ("last summer" is the latest summer
that's over, "last yr", "when someone was a toddler", "not the videos"), with nothing else changed. Then new agents
wrote and labelled 37 more searches the same way, asked this time for less obvious phrasings, and nobody saw them
until they were scored (3 exact repeats of earlier searches were left out).

| On the 37 searches after the fix | Right of 185 | Kind | Season | When | No people | No selfies |
|---|---|---|---|---|---|---|
| Keyword rules, first version | 171 | 37 | 35 | 27 | 35 | 37 |
| Keyword rules, fixed | 174 | 37 | 35 | 30 | 35 | 37 |
| Jev as shipped | **175** | 35 | 36 | 35 | 36 | 33 |
| Laya, classic encoder | 163 | 33 | 31 | 28 | 34 | 37 |

- **The fix helped on searches it never saw** (171 to 174: "last winter", "last fall", "this summer").
- **The rules miss mostly time:** "this yr", "summer before last", "a couple years back", "way back when we first moved
  in", "the old minivan we used to have", "as a teenager", "spring break 22". Also "w/o ppl", "scenery only not us",
  the typo "autum", and "the fall someone took off his bike" read as autumn (Jev did that too).
- **Jev's misses are mostly yes/no it wasn't asked for:** no selfies on "no faces", "w/o ppl", "nobody in the shot"
  and "scenery only", and no people on "mountains, no selfies". Those take photos away from a search, where the
  rules' misses leave a filter out.

**What search then returns.** Getting the filters right is only worth it if the photos get better, so the 48 fresh
searches that ask for something plain search ignores (a kind, a season, a time, no people, no selfies) were run over
the whole library three ways: plain search, smart search with the fixed rules, and smart search with Jev (no check
of the results, so only the reading of the box differs). Two `photosearch eval` runs, `box` (search against
search=rules) and `box-jev` (search=rules against search=jev), with each photo's month and "video" on the sheets so a
judge can see them, judged blind by a fresh agent each.

| 48 searches | Top 5 that fit, of 240 (judged blind) | First 10 that meet what was asked, of 400 (from dates and kinds) |
|---|---|---|
| Plain search | 52 | 149 (37%) |
| Smart search, rules | 81 (82 by the second judge) | 343 (86%) |
| Smart search, Jev | 93 | 358 (90%) |

- **Smart search is the big win:** half again as many fitting photos, and a better first photo on 6 searches, worse on
  none. Plain search mostly showed the right things from the wrong year, or photos for "videos of…".
- **Jev against the rules is close.** 10 of Jev's 11 extra fitting photos came from two searches: "last summer" and
  "last winter", which Jev read as 2025 and the rules as the latest one that's over (2026). The labels allowed both;
  that judge read them as 2025, and the other judge read "last winter" as the one just over. On the other 46, Jev
  was 1 photo ahead.
- The rest of Jev's lead in the second column is time phrases the rules don't know ("this yr", "a couple years back",
  "way back when we first moved in"). Both found nothing for "camping trip in the summer of 2015, videos only" and
  "christmas morning 2014": the filters were right, and the library has no such photos.
- `experiments/smart-search/constraints.py` scores the second column; `eval_searches.txt` holds the 48.
- **So "last summer" now means either** (`smartbox.last_two`): the latest summer that's over and the one before it,
  whoever reads the box. On those two searches, the photos the judge found fitting in Jev's results are 3 of 5 and
  5 of 5 of the new first five.

**What's used** (`smartbox.py`): the fixed rules read the box without a key, or when Jev can't answer; with a key,
Jev does. The checking of the first results stays with Jev.

**So:** reading the search box needs no model. Keyword rules come within 1 or 2 of Jev on searches their author never
saw (174 to 175 of 185, 196 to 198 of 200), in under a millisecond, with nothing leaving the Mac. Laya, untrained,
is behind both. Fix the rules' misses only with another fresh set to check the fix on.

**Not tried yet:** `laya.Learner`, which learns from answers a person confirms, on the Mac and without fine-tuning.
It's the way to improve Laya without Jev's answers, and needs a few hundred labelled searches.

**Measure again** (`experiments/smart-search/`): `run_jev.py` and `run_laya.py classic|vega` save each model's
answers to `data/eval/smart-search/` (git-ignored), and `score.py` scores them. Laya isn't a photosearch dependency:
`run_laya.py` runs from its own environment with `pip install laya`.

## Search, negation and the search box

- **Photos that match everything.** A CSLS-style penalty on every photo, using Apple's labels as a query bank, was
  tried on ~5k photos and made results worse (it boosted documents and handwriting). A smaller penalty for only the
  photos that crowd many first pages works; see Where search breaks down.
- **Negation.** The model is weak at "no selfies" inside a query. `exclude` subtracts 0.5× the excluded text's vector
  from the query instead (as Photo Math does). On "group photos at a party" minus "a selfie" it removed the selfies;
  for "no people" in landscapes the plain query already worked.
- **Laya** (an open "System One" decision model) for parsing the search box, on 20 labelled queries: 20/20 on "wants no
  people" and "no selfies", but 12/20 photo-vs-video, 14/20 time period, 17/20 season, ~430 ms a query on CPU and
  ~1.5 GB. Not adopted: keyword rules beat it on the choice questions, and the **without…** field covers negation.
- **Jev** (TypeSafe's hosted System One model) on the same 20: 19/20 photo-vs-video, 20/20 time period, 18/20
  season, ~115 ms. Its yes/no answers needed cut-offs of 0.7 ("no people") and 0.85 ("no selfies"), not 0.5; on 20
  fresh queries with those it got 95/100. It powers the optional ✨ smart search. Choices under 60% confidence are
  ignored.

## Visual examples in word search

Refinement adds 0.25 times the mean of the “More like this” vectors and subtracts 0.25 times the mean of the “Less
like this” vectors after removing each mean's component along the original query. This lets examples adjust visual
similarity while keeping the word score, including its exclusion terms. Person, place, date, season, kind and OCR
filters still apply. Videos keep their original scores and moments.

The [synthetic experiment](tests/test_refinement.py) runs `photosearch eval` on nine made-up photos with hand-set
subject and style axes. The first result matched the designated target in one of three baseline searches and two
of three refined searches. A positive beach example and a negative dog example moved the intended photo to first.
A misleading snow example displaced the intended photo with another snow photo. Each target was distinct from the
example. The image sheets show synthetic thumbnails, and the experiment scores the known vector targets. Real photos
and human judgments are still needed to calibrate the weight or estimate a quality change.

To repeat the experiment, run `uv run pytest tests/test_refinement.py -k eval`. To compare on an index of your
choice, use `photosearch eval run feedback search=refine:examples.json --a search --queries queries.txt`.
The JSON maps each query to example ID lists, for example `{"beach":{"more":["UUID"],"less":[]}}`.

## Face crops for portraits

Photos keeps each named face's centre and size. osxphotos turns the centre by the photo's orientation, and crops
made that way missed the face on most rotated photos (a gown, a shirt, grass). Checked against Apple's own face
detector on thumbnails, 40 photos with one face for each orientation: Photos' centre is already the way the photo is
shown, counted from the bottom, so only the height is flipped. That lands within 1 to 2% of the detected face for
every orientation (0, 1, 3, 6 and 8); turning it was 15 to 21% off. The crop is 2.4 times the face, so hair and chin
fit in a circle.

## Galaxy

UMAP with `min_dist=0.6`, so near-duplicates spread out instead of piling up, and k-means regions named by the Apple
labels most distinctive for each region.

## Folders of photos: place names and labels

A folder of photos (`folders.py`) has no Photos to name its places or say what's in it. Both were measured against
what Photos says about the same photos: the demo library's 401 photos, indexed from their files and from Photos, and
my own index's GPS positions (no photo opened, totals only).

**Place names** (`geonames.py`) come from GeoNames' towns of 1,000 people or more. The nearest town alone named the
same town as Photos for 21% of the demo's 202 photos with GPS: the list has neighbourhoods ("Coal Harbour",
"ByWard Market") and villages beside towns, and Photos names the town. Leaving out neighbourhoods (feature code PPLX)
raised it to 56%. Then taking the most populous town within 3 times the nearest one's distance, plus 2 km, raised
it to 87% (175 of 202); 2 times was 78%, 5 times the same as 3. Those numbers were tuned on the demo, so the rule was
checked on my own index, which it was never tuned on: of 8,611 photos Photos has named, 87% get the same town (the
nearest alone: 28%), 93% the same state or province, and 100% the same country. 3,342 more photos have GPS but no name
in Photos at all (older photos it never named), so a folder can name more than Photos does. Trips are named the
same as from Photos (the demo's trip is "Alberta" both ways).

**Labels** come from Apple's Vision (`VNClassifyImageRequest`), 17 ms a photo. Photos gives 8.8 labels a demo photo.
At Vision's confidence of 0.3 (`LABEL_AT`), Vision gives 8.0, finds 64% of Photos' labels, and 71% of its own are ones
Photos gives too; at 0.2, 9.4 labels, 69% and 65%; at 0.5, 5.9 labels, 51% and 76%. 0.3 gives about as many as Photos,
mostly the same, for the galaxy's region names, ? Why's "what it sees", and the tidy-up checks that read labels.
**Search** on a folder is as good as on Photos. The demo's 401 photos were indexed from their files and from Photos'
previews, at full quality both ways, and paired by when they were taken. The same photo's two vectors have a cosine
of 0.99 on average (lowest 0.92): the files are bigger than Photos' previews, so the model sees slightly different
pixels. Over the 50 built-in searches (`photosearch eval run folder index=…`), the same photo came first in 31, and
7.7 of the first 10 were the same. Judged blind (by Claude alone), the top 5s held 66 photos that fit of 250 from the
folder and 67 from Photos; where the first photo differed (19 searches), Photos' was better in 4, the folder's in
none, and they were about as good in 15. Within what a second judging would move. A book and a calendar print from
the folder with no photo soft, since its files are full size.

## Known-item search pilot

On a scratch copy of the 401-item demo index, I sampled eight photo IDs from the sorted list with
`random.Random(47).sample(ids, 8)`. An AI reviewer looked at each target thumbnail and wrote a descriptive
query before running `photosearch eval known-items` with the local model. The targets ranked 1, 5, 1, 1,
1, 1, 1 and 2. Six came first and all eight appeared in the first ten.

Seeing each thumbnail makes this easier than finding a photo from memory. The pilot checks the ranking report
on a small library. Comparing tools still needs [paired trials](docs/known-item-evaluation.md) with people
searching from memory, including video moments, elapsed time and query changes.

## Cold duplicate scans

On an Apple M3 Pro with NumPy 2.5.4 and Accelerate, a new Python process ran `dupe_groups` against a prebuilt
SQLite fixture. It used 768-dimensional float32 vectors drawn from a standard normal distribution (NumPy seed
100), normalized to unit length, with photo dates one second apart and a stand-in text encoder. Both
implementations found zero groups. Time includes loading the vectors and grouping. Peak RSS covers the Python
process. These fixtures measure the vector scan without thumbnail decoding.

| Photos | Previous time (`93c95c8`) | Tiled time (`e770361`) | Time saved | Previous peak RSS | Tiled peak RSS | Memory saved |
|---:|---:|---:|---:|---:|---:|---:|
| 17,000 | 1.22 s | 0.82 s | 33% | 546 MiB | 242 MiB | 56% |
| 100,000 | 36.57 s | 18.49 s | 49% | 2,559 MiB | 1,096 MiB | 57% |

The scan compares 2,048 × 2,048 tiles, visiting each pair of blocks once and using the upper triangle inside
each diagonal block. The number of comparisons still grows quadratically with the library size. A float32 score
tile takes at most 16 MiB. The scan reuses the vector matrix if its order
already matches the photo dates. Cutoffs, the chronological burst window, and image checks use the same values
as before. Synthetic regression cases compare the pairs against a dense upper triangle and cover date edits,
thumbnail replacements, missing thumbnails, and existing duplicate choices.

## Test server startup on macOS

On the family-sharing branch, GitHub Actions spent **91% less time running pytest** after we skipped a reverse
DNS lookup when starting synthetic HTTP servers. Both runs used the macOS 15 runner and the same test selection.

| Fast suite | Pytest time | Passed | Skipped |
|---|---:|---:|---:|
| [Before, `39627ac`](https://github.com/mumit/photosearch/actions/runs/49043732547/attempts/1) | 1,178.19 s | 441 | 3 |
| [After, `431f7b8`](https://github.com/mumit/photosearch/actions/runs/49079960584) | 111.61 s | 441 | 3 |

The first job reached its 20-minute limit just after pytest printed the results. These times exclude runner
setup and the three local Chrome tours. Network conditions vary, so the saving depends on the runner.

Python's HTTP server looks up a host name during binding to populate `server_name`, which Photosearch doesn't
use. The offline test fixture supplies that name locally. The tests still open real sockets and exercise sign-in
and guest permissions. With reverse DNS forced to fail, all 444 fast tests on that branch passed locally.
Production startup and the CI timeout are unchanged.
