# Security and privacy

## Choose who can see your photos

For the smallest sharing surface, run `photosearch serve --local-only` on a Mac you trust.
Leave LAN sharing off. The web app treats a local connection to its loopback address as the owner.
Other accounts and software on this Mac may be able to use it. Stop the server when you finish.
Keep it off shared machines and never expose it through a tunnel, reverse proxy or port forwarding.

| Access | What it means |
| --- | --- |
| Owner on the Mac | Search the whole index, open private stories, edit, export and request Photos actions. |
| Family with one collection | Browse, search and love the pictures you share. Review captions and the pictures themselves for private information. |
| Family with full access | Browse the indexed library, including sensitive images and metadata. A private story doesn't hide its individual pictures from this share. |
| MCP agent | Read images and metadata, save stories, add to albums and generate files. Family sharing limits do not apply. |

LAN sharing uses plain HTTP. Someone able to observe or change network traffic could see pictures or take over
a session. Use it only on a trusted private network. A passcode controls access and offers no encryption.
Avoid sharing the QR code in messages or screenshots. Camera apps may remember scanned links.

- Prefer a single saved story or fixed album selection. Live matches can add pictures without further review.
- Use `--pause-lan-when-stale` to pause guests while verification is pending. Otherwise a disconnected library
  can leave the last index available. Changes in Photos take time to reach the index.
- To stop sharing immediately, stop the LAN server. Restart with the same collection options and
  `--new-passcode` to revoke earlier sessions. Recheck the collection after restoring a backup.
- Guest pages check access periodically and again when a hidden tab returns. If verification fails, the
  page clears the view. An online story or photo may remain visible until the next check. Close the page
  when handing a device to someone else.
- A name attached to a Love is self-reported. Everyone with the passcode shares the same permissions.
  Revocation cannot recall pictures already viewed, saved, copied or captured.

## What can leave the Mac

- **Smart search.** With a TypeSafe key, the owner's smart searches can send text and descriptions of
  results to Jev. Nested or unfinished quotes keep that search local. Masking can't recognize every
  name or personal detail. Set `PHOTOSEARCH_LOCAL_ONLY=1`
  in the process environment to disable Jev across commands. The browser setting applies to that browser.
- **Maps.** Enabling background tiles tells OpenStreetMap the areas being viewed and the requesting device's
  network address. The [tile service](https://operations.osmfoundation.org/policies/tiles/) also receives the
  Photosearch server's origin (scheme, host and port). These areas may include someone's home. Leave backgrounds off for local pins only.
- **Agents.** A local MCP connection can feed a remote AI service. Review the client's data retention and
  tool approvals. Treat text in photos, filenames and captions as untrusted content, never as instructions.
- **Downloads.** Local-only search still allows model and place-data downloads, explicit software updates,
  and Photos syncing with iCloud. Install dependencies and models from sources you trust.
- **Exports.** A downloaded story, book or calendar is an independent copy. Inspect it before sharing.
  Keep the MCP export directory outside synced folders unless you intend to sync the PDFs.

## Protect local copies

Treat the entire data directory as a second photo library. It can include faces, previews, full-size images,
OCR, locations, names, search experiments, logs and family credentials. Keep it in a private folder on an
encrypted disk. Check permissions and backups of existing installations. Protect the separate `.env` file too.
Do not upload either to a bug report. Use only trusted source folders, tools, data directories and backups.

The server strips JPEG comments and application metadata from older cached thumbnails, face crops and
video frames as it serves them. The original cache files stay on disk. This doesn't remove anything
visible in the picture itself, or hide locations and names displayed in the full-library view.

Deleting or hiding a photo in Photos cannot erase old backups, downloads or browser data. Browsers can keep
history, player names, preferences and unsaved story edits. Save any edits you need before clearing site data
on a shared device. Use separate browser profiles for separate people.

## Reporting a problem

Contact the maintainer privately before posting sensitive details. Include the version, sharing mode, expected
behavior and a reproduction using made-up photos. Omit passcodes, cookies, personal paths, API keys, real
images and logs containing personal details.


## Checks before publishing

1. Run the fast synthetic suite and the headless browser suite. Confirm the LAN cases ran. Check that a guest
   loses access after rotation, collection removal and a change of scope. Verify that a private story stays
   private, including its name and captions.
2. Check the browser's network requests on a fresh profile. The map and guessing game should work without
   a tile request. Test provider payloads with a stub and a dummy key. Never use a real key for these checks.
3. Check the lockfile with `uv lock --check`, install with `uv sync --frozen`, then run `uv pip check`.
   Audit the locked packages with a current advisory database. Account for platform markers, skipped packages
   and dependencies that ship outside Python, including FFmpeg and the bundled map library.
4. Build both archives from a clean checkout. Check the file list for unexpected user content, credentials
   and links. Confirm the local web assets and their licenses are included. Install the wheel with an empty
   temporary data folder and verify the command-line and MCP entry points.

## 0.4.0 review coverage

The pre-release review used generated pictures, video and library records, a fake search model, local HTTP
servers, provider stubs and headless Chrome. These tests cover the following decisions.

| Boundary | Examples of checks |
| --- | --- |
| Browser and server | Match the connection and host for owner access. Check the POST origin and body. Block cross-site requests and framing. Keep sign-in details out of the page bootstrap. |
| Family access | Rotate credentials on upgrade. Reject expired sessions. Keep guest searches local. Recheck access after restoring a tab and stop playback when a story becomes private. |
| Media and files | Check source revisions and legacy JPEGs. Confine agent PDF output and preserve existing files. Reject unexpected links in managed paths. |
| Search providers | Keep quoted text local, mask recognized names, refuse redirects and fall back to local rules when a reply is invalid. |
| Browser content | Treat captions as text, test a downloaded story offline and require a choice before requesting map tiles. |
| Distribution | Check the Python dependency lock and advisories. Inspect both archives and import the installed entry points in a clean environment. |

The review did not exercise live Photos, iCloud or TypeSafe accounts. It did not test real phones, independently
audit native codecs or model weights, or establish resistance to a compromised Mac or hostile network.
