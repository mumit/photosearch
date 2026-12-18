"""Reading photos from disk and writing JPEGs."""
import io, json, re, stat
from hashlib import file_digest
from pathlib import Path

from .config import DISPLAY_PX
from .shared import atomic_write, managed_path
from .store import indexed_ids, media_root


# Cached JPEGs are upright RGB derivatives. Keep the encoder's fixed JFIF header and
# the coding segments for baseline and progressive JPEGs.
_JFIF = b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
_JPEG_CODING = {0xC0, 0xC1, 0xC2, 0xC4, 0xDA, 0xDB, 0xDD}  # SOF0–2, DHT, SOS, DQT, DRI
_JPEG_MARKER = re.compile(rb"\xff+([\x01-\xfe])")
# In compressed scans, FF 00 is an escaped FF and FF D0 through D7 are restart markers.
_JPEG_SCAN_END = re.compile(rb"\xff[\x01-\xcf\xd8-\xfe]")


def cached_jpeg(path):
    """Read a cached derivative without private APP segments, comments or trailing data."""
    data = path.read_bytes()
    if not data.startswith(b"\xff\xd8"):
        raise OSError("invalid cached JPEG")
    offset, keep_from = 2, 0
    parts = []
    scanned = False
    while marker := _JPEG_MARKER.match(data, offset):
        code = marker[1][0]
        length_at = marker.end()
        if code == 0xD9 and scanned:  # end of image
            if not parts and length_at == len(data):
                return data
            parts.append(data[keep_from:length_at])
            return b"".join(parts)
        end = length_at + int.from_bytes(data[length_at:length_at + 2], "big")
        if end < length_at + 2 or end > len(data):
            break
        if code == 0xDA:  # the scan's compressed data follows the usual length-prefixed header
            boundary = _JPEG_SCAN_END.search(data, end)
            if not boundary:
                break
            end = boundary.start()
            scanned = True
        if 0xE0 <= code <= 0xEF or code == 0xFE:
            if end - offset != len(_JFIF) or not data.startswith(_JFIF, offset):
                parts.append(data[keep_from:offset])
                keep_from = end
        elif code not in _JPEG_CODING:
            break
        offset = end
    raise OSError("invalid cached JPEG")


def verify_jpeg(path):
    """Return the JPEG's dimensions after checking its format and decoding its pixels."""
    from PIL import Image
    with Image.open(path) as image:
        if image.format != "JPEG":
            raise ValueError(f"invalid JPEG: {path.name}")
        image.load()
        return image.size


def open_image(path, px=1024):
    """The image, upright, in RGB, at most px on its long side (1024 is plenty for the model)."""
    from PIL import Image, ImageOps
    import pillow_heif
    pillow_heif.register_heif_opener()
    with Image.open(path) as source:
        im = ImageOps.exif_transpose(source).convert("RGB")
    im.info.clear()
    im.thumbnail((px, px))
    return im


def file_revision(path, *, with_ctime=False):
    """A local file's identity and contents stamp, independent of its path."""
    if not path:
        return None
    try:
        st = Path(path).stat()
    except OSError:
        return None
    if stat.S_ISREG(st.st_mode):
        stamp = [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]
        if with_ctime:
            stamp.append(st.st_ctime_ns)
        return stamp
    return None


def indexed_preview(src, revision, *, verified_only=False):
    """Only use the source preview while it still describes the indexed photo."""
    evidence = json.loads(revision) if revision else {}
    expected = evidence.get("preview")
    observed = file_revision(src, with_ctime=bool(expected and len(expected) == 5))
    if not observed:
        return None
    if expected == observed:
        return src
    if digest := evidence.get("digest"):
        try:
            with open(src, "rb") as f:
                return src if file_digest(f, "sha256").hexdigest() == digest else None
        except OSError:
            return None
    return None if verified_only or expected is not None else src


def save_jpeg(image, path, quality):
    """Write an RGB derivative without copying source metadata."""
    image.info.clear()
    with atomic_write(path) as f:
        image.save(f, "JPEG", quality=quality)


def indexed_image(con, uuid, px, *, verified_only=False):
    row = con.execute("select src, revision from photos where uuid=?", (uuid,)).fetchone()
    if not row:
        raise LookupError(uuid)
    media = media_root(con)
    big = managed_path(media, "large", f"{uuid}.jpg")
    try:
        if big.is_file():
            return open_image(big, px)
        if src := indexed_preview(*row, verified_only=verified_only):
            return open_image(src, px)
    except OSError:
        pass
    return open_image(managed_path(media, "thumbs", f"{uuid}.jpg"), px)


def photo_jpeg(con, uuid, px=DISPLAY_PX, quality=85, *, verified_only=False):
    """Encode a full-size copy or indexed preview as a JPEG with no source metadata."""
    im = indexed_image(con, uuid, px, verified_only=verified_only)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def contact_sheet(con, uuids, cols=6, cell=200):
    """One JPEG of numbered thumbnails (1..n in the order given), for an AI agent to look at many photos at once."""
    from PIL import Image, ImageDraw, ImageFont
    if not uuids or set(uuids) != indexed_ids(con, uuids):
        raise LookupError("the contact sheet needs photos in the index")
    cols = min(cols, len(uuids)) or 1
    sheet = Image.new("RGB", (cols * cell, -(-len(uuids) // cols) * cell), "white")
    draw, font = ImageDraw.Draw(sheet), ImageFont.load_default(size=26)
    thumbs = managed_path(media_root(con), "thumbs")
    for n, u in enumerate(uuids):
        im = open_image(managed_path(thumbs, f"{u}.jpg"), cell)
        im.thumbnail((cell - 4, cell - 4))
        x, y = n % cols * cell, n // cols * cell
        sheet.paste(im, (x + (cell - im.width) // 2, y + (cell - im.height) // 2))
        draw.rectangle((x + 2, y + 2, x + 40, y + 34), fill="black")
        draw.text((x + 8, y + 4), str(n + 1), fill="white", font=font)
    buf = io.BytesIO()
    sheet.save(buf, "JPEG", quality=80)
    return buf.getvalue()
