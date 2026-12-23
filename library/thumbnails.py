"""Thumbnails of covers, kept on disk in THUMB_DIR as <owner>-<version>-<width>.webp."""

import os
from collections.abc import Callable

from flask import current_app

from .images import make_thumbnail
from .utils import replacing


def cached_thumbnail(owner: str, version: int, width: int, read_cover: Callable[[], bytes]) -> bytes:
    """A cover as WebP, `width` px wide, made the first time it's asked for. `owner` is
    the book or issue; its thumbnails of other versions go. Raises whatever reading
    the cover does, or Pillow when it isn't a picture."""
    folder = current_app.config["THUMB_DIR"]
    path = os.path.join(folder, f"{owner}-{version}-{width}.webp")
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        pass
    thumbnail = make_thumbnail(read_cover(), width)
    try:
        os.makedirs(folder, exist_ok=True)
        for name in os.listdir(folder):
            if name.startswith(f"{owner}-") and not name.startswith(f"{owner}-{version}-"):
                os.remove(os.path.join(folder, name))
        with replacing(path) as partial, open(partial, "wb") as f:
            f.write(thumbnail)
    except OSError as e:
        current_app.logger.warning(f"Could not cache thumbnail {path}: {e}")
    return thumbnail
