"""Cached web media drops private JPEG metadata without re-encoding the picture."""
import io, json

import pytest
from PIL import Image

from photosearch import config, images, people, videos
from test_family import guest, guest_server, login, save_story  # noqa: F401


PRIVATE = b"Synthetic private cache note"


def jpeg_marker(code, payload):
    return bytes((0xFF, code)) + (len(payload) + 2).to_bytes(2, "big") + payload


def cached_image(size=(256, 192), *, progressive=False):
    picture = Image.effect_noise(size, 40).convert("RGB")
    exif = Image.Exif()
    exif[0x010E] = PRIVATE.decode()  # ImageDescription
    clean, legacy = io.BytesIO(), io.BytesIO()
    picture.save(clean, "JPEG", quality=85, progressive=progressive, restart_marker_blocks=8)
    picture.save(legacy, "JPEG", quality=85, progressive=progressive, restart_marker_blocks=8,
                 comment=PRIVATE, exif=exif, xmp=PRIVATE, icc_profile=PRIVATE,
                 extra=jpeg_marker(0xE8, PRIVATE))
    return clean.getvalue(), legacy.getvalue()


@pytest.mark.parametrize("progressive", [False, True])
def test_cached_jpeg_preserves_coding_and_strips_metadata(tmp_path, progressive):
    path = tmp_path / "cache.jpg"
    clean, legacy = cached_image(progressive=progressive)
    if progressive:
        scan = legacy.index(b"\xff\xda")
        next_table = legacy.index(b"\xff\xc4", scan)
        legacy = legacy[:next_table] + jpeg_marker(0xFE, PRIVATE) + legacy[next_table:]
    legacy += PRIVATE  # including any bytes appended after EOI
    path.write_bytes(legacy)
    assert images.cached_jpeg(path) == clean
    assert path.read_bytes() == legacy
    path.write_bytes(clean)
    assert images.cached_jpeg(path) == clean
    path.write_bytes(clean[:-2])
    with pytest.raises(OSError, match="invalid cached JPEG"):
        images.cached_jpeg(path)


@pytest.mark.parametrize("corrupt", [b"not a JPEG", b"\xff\xd8 frame", b"\xff\xd8\xff\xe1\x00\x01",
                                     b"\xff\xd8\xff\xe1\xff\xff", b"\xff\xd8\xff\xd9"])
def test_cached_jpeg_rejects_invalid_segments(tmp_path, corrupt):
    path = tmp_path / "cache.jpg"
    path.write_bytes(corrupt + PRIVATE)
    with pytest.raises(OSError, match="invalid cached JPEG"):
        images.cached_jpeg(path)


def test_cached_media_serves_clean_bytes_to_owners_and_family(lib, con, guest_server):
    photo, video = lib["beach0"], lib["video"]
    with con:
        con.execute("update photos set faces=? where uuid=?", (json.dumps({"Sam": [.5, .5, .2]}), photo))
    people.face(con, photo, "Sam")
    face, = people.FACES.glob(f"{photo}-*.jpg")
    thumb = config.THUMBS / f"{photo}.jpg"
    frame = videos.FRAMES / video / "3.jpg"
    frame.parent.mkdir(parents=True)
    caches = {}
    for path, size in [(thumb, (256, 192)), (face, (320, 320)), (frame, (240, 135))]:
        clean, legacy = cached_image(size)
        assert PRIVATE in legacy
        path.write_bytes(legacy)
        caches[path] = (clean, legacy, path.stat().st_mtime_ns)
    routes = {
        f"/thumb/{photo}.jpg": thumb,
        f"/face/{photo}.jpg?who=Alex": thumb,
        f"/face/{photo}.jpg?who=Sam": face,
        f"/frame/{video}/3.jpg": frame,
    }

    def check(srv, route, cache, **client):
        status, headers, data = srv.get(route, **client)
        assert status == 200
        assert headers["content-type"] == "image/jpeg"
        assert data == caches[cache][0]

    with guest_server() as srv:
        signed = guest(login(srv)[1])
        for route, cache in routes.items():
            check(srv, route, cache)
            check(srv, route, cache, **signed)

    save_story(photo)
    with guest_server(share_story="story-shared") as srv:
        signed = guest(login(srv)[1])
        check(srv, f"/thumb/{photo}.jpg", thumb, **signed)
        for route in routes:
            if not route.startswith("/thumb/"):
                assert srv.get(route, **signed)[0] == 403

    for path, (_, legacy, modified) in caches.items():
        assert path.stat().st_mtime_ns == modified
        assert path.read_bytes() == legacy
