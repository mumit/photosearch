# Release notes

## 0.4.0 (2026-12-18)

### Privacy on upgrade

- Pair family devices again from the Phone panel on the Mac. Older passcodes and sign-ins expire on upgrade.
  Guests can still browse and love pictures. Use the Mac for edits, exports and requests for originals.
- Maps start offline. Choose whether to request a background from OpenStreetMap.
- Smart search keeps queries with nested or incomplete quotes on the Mac.
- Older cached thumbnails, face crops and video frames lose embedded comments and private metadata
  when served. No rebuild is needed.
- Guest pages and online story players check that sharing is still active. Downloaded stories remain
  independent copies that play offline.
- Agent-created PDFs move from Downloads to `exports/` inside the data folder. Override the location with
  `PHOTOSEARCH_EXPORT_DIR` in the MCP server's environment. Existing PDFs stay where they are.

See [Security and privacy](docs/security.md) before sharing.

### Find a particular photo

- Search for a scene, then use **Refine results** to show what you mean. Pick a still photo and choose **More like this**
  or **Less like this**. Undo a choice or reset to the original results. Examples stay with that search and
  don't train a model.
- If a search comes up empty, try relaxing one filter. Go back to restore the original search.
- From a photo, open **Around** to see what happened just before and after it. **Keep this day** turns the
  moments you choose into an editable private story.

Search suggestions announce the active option. Press Escape to close the filters. In the photo viewer,
use Tab to reach related photos and video frames. Closing the viewer returns focus to the page.

### Rediscover and share

- **Surprise me** opens one photo from the past. Use **Memory preferences** on the Mac to leave photos,
  people, places or dates out of suggestions, or choose a quiet Home. You can still search for those photos.
- Share just one Apple Photos album, smart album or saved story on home Wi-Fi. Preview a smart album's
  selection before sharing. The selection stays fixed unless you opt into live matches.
- Use `serve --local-only` to keep Smart Search on the Mac even with a Jev key configured.

### A more responsive library

- The page shows startup progress and offers Retry on the Mac. Local video indexing runs in the background
  while serving. Photos take priority. Downloads of iCloud originals for video indexing still require an explicit request.
- On an M3 Pro, warm word search across 100,000 synthetic items took 8.2 ms, down from 252 ms before
  the performance changes. This measures the search backend with generated vectors. It excludes model
  inference, networking and rendering. Populating and checkpointing that synthetic database took 11.4 seconds,
  up from 3.0 seconds. See [the measurements](FINDINGS.md).
- The first search skips sound processing when there are no video moments. In a separate
  [browser test](FINDINGS.md#end-to-end-search-latency) on 17,000 synthetic items with the real query encoder,
  a new query on a warm server took a median 129 ms to show the first row of thumbnails.
- A first full-quality index on Apple silicon using MPS at 280 vision tokens publishes four photos at a time.
  Automatic first indexing in `serve` still starts in quick mode.
- If a first index stops part way, for example when the model download fails, `serve` carries it on in quick
  mode instead of starting again at full quality. Agents see the same indexing stage as the page in
  `library_overview`.

### Upgrading from 0.3.0

1. Stop running Photosearch processes. Keep a backup of your [data folder](README.md#4-files-and-cleanup),
   including the index and the files beside it.
2. Once 0.4.0 is published, run `photosearch update` for a package installation, or pull the changes and run
   `uv sync` in a checkout. Restart `photosearch serve` with your usual options.
3. Existing indexes gain SQLite indexes on open. Allow time for the first library check. A folder library
   may need a one-time read of every file to identify duplicates and moves. No manual rebuild is needed for
   this upgrade.
4. Review shared collections on the Mac before inviting guests again. Starting a scoped share changes the
   passcode from a previous full-library share. Use the new QR code or passcode to reconnect.

After a successful scan, hidden and deleted items leave search and cached media. If the source is unavailable,
the last verified index stays accessible. Use `--pause-lan-when-stale` with `--lan` to pause guests while
verification is pending. See [family sharing](README.md#on-your-phone-and-ipad).
