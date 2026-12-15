"""Profile a first full-quality MPS index of synthetic JPEGs using the locally cached model."""
from argparse import ArgumentParser, Namespace
from collections import defaultdict
from contextlib import closing
from pathlib import Path
import os
from shutil import copy2
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np
from PIL import Image, ImageDraw
import torch


TRIALS = ("16", "4", "8", "32", "16-trim", "4-trim", "4", "16")


def generate(root, n):
    shapes = [(1440, 1080), (1080, 1440), (1440, 960), (960, 1440),
              (1080, 1080), (1600, 900), (1080, 1800), (1920, 640)]
    for i in range(n):
        width, height = shapes[i % len(shapes)]
        im = Image.new("RGB", (width, height), (7 * i % 256, 13 * i % 256, 27 * i % 256))
        draw = ImageDraw.Draw(im)
        for j in range(8):
            x, y = ((i + j) * 137 % width, (i + j) * 213 % height)
            box = (x, y, x + width // 6, y + height // 6)
            shape = draw.rectangle if i % 2 else draw.ellipse
            shape(box, fill=(239, 20 * j, 32 * j))
        im.save(root / f"asset-{i:02d}.jpg", quality=88)


def main(root, n, trials):
    output = root / "output"
    os.environ["PHOTOSEARCH_DATA"] = str(output)
    os.environ["PHOTOSEARCH_REGISTRY"] = str(root / "registry.json")
    os.environ["HF_HUB_OFFLINE"] = os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    from photosearch import embed, evals, index, store

    images = root / "images"
    images.mkdir()
    generate(images, n)
    t = perf_counter()
    model = embed.model()
    print(f"model loaded: {perf_counter() - t:.2f}s, {model.device}, {type(model[0].model).__name__}", flush=True)
    print([(name, mod.config._attn_implementation) for name, mod in model.named_modules()
           if name.endswith(("vision_tower", "language_model"))], flush=True)
    print(f"MPS recommended memory: {torch.mps.recommended_max_memory() / 2**30:.2f} GiB", flush=True)

    times = defaultdict(float)
    first_features = True
    trim_patches = False
    first_write = None

    def log_progress(message, **kwargs):
        nonlocal first_write
        if first_write is None and message.startswith("\r"):
            first_write = perf_counter()
        print(message, **kwargs)

    index.print = log_progress

    def instrument(owner, name):
        old = getattr(owner, name)

        def measured(*args, **kwargs):
            nonlocal first_features
            t = perf_counter()
            result = old(*args, **kwargs)
            times[name] += perf_counter() - t
            if name == "preprocess" and "image_position_ids" in result:
                if first_features or trim_patches:
                    p = result["image_position_ids"]
                    padding = (p[..., 0] < 0).sum(dim=1)
                    if first_features:
                        print(f"vision padding, first batch: {padding.tolist()} of {p.shape[1]} each", flush=True)
                        first_features = False
                    if trim_patches:
                        # Every row has trailing padding. Keep all patches used by at least one image.
                        length = p.shape[1] - int(padding.min())
                        for key in ("pixel_values", "image_position_ids"):
                            result[key] = result[key][:, :length].contiguous()
            return result

        setattr(owner, name, measured)

    for name in ("library_stamp", "scan_library", "reconcile", "open_image", "register"):
        instrument(index, name)
    instrument(model, "encode")
    instrument(model, "preprocess")
    indexes = {}
    for trial, spec in enumerate(trials):
        batch, _, variant = spec.partition("-")
        batch = None if batch == "auto" else int(batch)
        trim_patches = variant == "trim"
        times.clear()
        first_write = None
        path = root / f"trial-{trial}"
        con = store.db(path / "index.sqlite")
        args = Namespace(library=str(images), limit=n, batch=batch, no_videos=True, here=True)
        with closing(con):
            t = perf_counter()
            index.index(con, args)
            elapsed = perf_counter() - t
            print(f"trial={spec} {elapsed:.2f}s {n / elapsed:.2f}/s first commit={first_write - t:.2f}s "
                  f"driver allocation after trial={torch.mps.driver_allocated_memory() / 2**30:.2f} GiB", flush=True)
            print({label: round(value, 3) for label, value in times.items()}, flush=True)
        indexes[spec] = path

    if "16" in indexes and len(indexes) > 1:
        copy2(indexes["16"] / "index.sqlite", output / "index.sqlite")
        queries = root / "queries.txt"
        queries.write_text("red circles\nrectangles\nlandscape\nportrait\n"
                           "yellow shapes on a blue background\nred on black\n"
                           "simplistic geometric designs\nabstract minimalist colour fields\n"
                           "scattered shapes\nred circles overlapping each other\n"
                           "a dark background\nbright colours\n")
        with closing(store.db()) as con:
            base = {u: np.frombuffer(v, dtype=np.float32) for u, v in con.execute("select uuid, vec from photos")}
        for spec, path in indexes.items():
            if spec == "16":
                continue
            with closing(store.db(path / "index.sqlite")) as con:
                other = dict(con.execute("select uuid, vec from photos"))
            a = np.stack(list(base.values()))
            b = np.stack([np.frombuffer(other[u], dtype=np.float32) for u in base])
            cos = (a * b).sum(axis=1) / (np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1))
            print(f"{spec}: {(a == b).all(axis=1).sum()}/{n} exactly equal, "
                  f"{float(cos.min()):.8f} min, {float(cos.mean()):.8f} mean cosine", flush=True)
            evals.run(f"trial-{spec}", f"index={path}", n=n, queries=queries)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("trials", nargs="*", metavar="TRIAL", help="4, 8, 16, 32, 4-trim, 16-trim or auto")
    parser.add_argument("--sample", type=int, default=32, help="synthetic JPEGs (24 to 64, default 32)")
    args = parser.parse_args()
    if not 24 <= args.sample <= 64:
        parser.error("--sample must be between 24 and 64")
    if set(args.trials) - {*TRIALS, "auto"}:
        parser.error("trials must be 4, 8, 16, 32, 4-trim, 16-trim or auto")
    if not torch.backends.mps.is_available():
        parser.error("this benchmark needs a Mac with PyTorch MPS")
    with TemporaryDirectory(prefix="ps-index-profile-") as path:
        main(Path(path), args.sample, args.trials or TRIALS)
