"""Photos. Every upload is decoded and written again, which drops EXIF, location and anything hidden in the file."""

from __future__ import annotations

import hashlib
import io
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 40_000_000
MAX_SIDE = 1024                      # enough to see a window or haze, and cheap for a small model


class BadPhoto(ValueError):
    pass


def clean(data: bytes) -> bytes:
    if len(data) > MAX_BYTES:
        raise BadPhoto("The photo is larger than 8 MB.")
    try:
        with Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as im:
            if im.width * im.height > MAX_PIXELS:
                raise BadPhoto("The photo has too many pixels.")
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((MAX_SIDE, MAX_SIDE))
            out = io.BytesIO()
            im.save(out, "JPEG", quality=85)
            return out.getvalue()
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError):
        raise BadPhoto("This file is not a JPEG, PNG or WebP photo.") from None


def save(data: bytes, folder: Path) -> tuple[str, str]:
    """Returns (path, sha256)."""
    digest = hashlib.sha256(data).hexdigest()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{digest[:20]}.jpg"
    path.write_bytes(data)
    return str(path), digest
