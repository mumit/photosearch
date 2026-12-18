"""Cuts what's new in photosearch 0.4.0 from one web take: Refine results, Around this photo and Keep this day, then
Surprise me, between a title card and an end card.

    reshoot edit edit-0.4.0.py takes/web-0.4.0.mp4 [OUT_DIR]

Writes whats-new-0.4.0.mp4 and refine, around and surprise as .mp4 and .gif (each GIF under 10 MB, for X), to
OUT_DIR (default: next to the web take). Every photo comes from the demo library, and is checked with the rest.
"""
import sys, tempfile
from pathlib import Path

from reshoot import cut

W, H = 1920, 1080
BG = (14, 13, 12)  # the page's dark theme
TITLE = ("What’s new in photosearch 0.4.0", "Search your photos by what’s in them · on your Mac")
END = ("photosearch", "uv tool install photosearch", "open source · github.com/mumit/photosearch")
# name: (first beat, beat it ends at, seconds after that beat starts)
PARTS = {"refine": ("type1", "open2", 0.0), "around": ("open2", "home2", 0.0), "surprise": ("home2", "end", 0.6)}


def main(web, out=None):
    web = Path(web)
    out = Path(out) if out else web.parent
    out.mkdir(parents=True, exist_ok=True)
    b = cut.beats(web)
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        ww, _, _ = cut.probe(web)
        body = cut.trim(web, 0, b["end"] + 0.6, t / "body.mp4", fade_in=0.3, fade_out=0.4)
        if ww != W:
            body = cut.place(cut.Card(W, H, BG).save(t / "black.png"), body, 0, 0, t / "body-big.mp4", width=W)
        for name, (start, end, extra) in PARTS.items():
            s = b[start]
            cut.trim(web, s, b[end] + extra, out / f"{name}.mp4", fade_in=0.2, fade_out=0.3)
            cut.gif(web, s, b[end] + extra, out / f"{name}.gif", fps=10, width=720)

        title = cut.Card(W, H, BG).text(None, 430, TITLE[0], 84, 700).text(None, 560, TITLE[1], 40, 500, (210, 210, 210))
        end = (cut.Card(W, H, BG).text(None, 380, END[0], 112, 700).text(None, 540, END[1], 48, 600, (245, 180, 60))
               .text(None, 640, END[2], 36, 500, (200, 200, 200)))
        cut.concat([cut.still(title.save(t / "title.png"), 2.5, t / "title.mp4"), body,
                    cut.still(end.save(t / "end.png"), 3.5, t / "end.mp4")], out / "whats-new-0.4.0.mp4")
    for f in [out / "whats-new-0.4.0.mp4", *(out / f"{n}.{x}" for n in PARTS for x in ("mp4", "gif"))]:
        print(f"  {f}  {cut.duration(f):5.1f}s  {f.stat().st_size / 1e6:4.1f} MB")


if __name__ == "__main__":
    main(*sys.argv[1:])
