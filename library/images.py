"""Cover images: their types, thumbnails, and the drawn cover for books without one."""

import os

_COVER_MIMETYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
}


MAX_COVER_SIZE = (1600, 2560)


def cover_mimetype(cover_path: str) -> str:
    ext = os.path.splitext(cover_path or "")[1].lower()
    return _COVER_MIMETYPES.get(ext, "image/jpeg")


def guess_cover_mimetype_from_bytes(data: bytes) -> str | None:
    """Infer image Content-Type from magic bytes (used when DB cover_path is stale)."""
    if not data or len(data) < 4:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return "image/gif"
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    head = data.lstrip()[:800]
    if b"<svg" in head or (head.startswith(b"<?xml") and b"<svg" in data[:2000]):
        return "image/svg+xml"
    return None


def image_mimetype(data: bytes, path: str | None) -> str:
    """A cover's type by its bytes, else by its name."""
    return guess_cover_mimetype_from_bytes(data) or cover_mimetype(path or "")


def make_thumbnail(image_bytes: bytes, width: int) -> bytes:
    """Downscale a raster cover to `width` px wide as WebP. Raises for formats
    Pillow can't read (e.g. SVG); callers fall back to the original bytes."""
    from io import BytesIO

    from PIL import Image

    with Image.open(BytesIO(image_bytes)) as img:
        # A JPEG is decoded at a fraction of its size when that's still big
        # enough: several times less memory and time for a full comic page.
        img.draft("RGB", (width, width * 3))
        img = img.convert("RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB")
        if img.width > width:
            height = round(img.height * width / img.width)
            img = img.resize((width, height), Image.LANCZOS)
        out = BytesIO()
        img.save(out, "WEBP", quality=80, method=4)
        return out.getvalue()


class NotAnImageError(ValueError):
    pass


def prepare_cover(image_bytes: bytes, mimetype: str) -> bytes:
    """An uploaded picture as a cover of the given type (JPEG, PNG, GIF or WebP):
    upright, and no bigger than MAX_COVER_SIZE. NotAnImageError if it can't be read."""
    from io import BytesIO

    from PIL import Image, ImageOps

    kind = {"image/png": "PNG", "image/gif": "GIF", "image/webp": "WEBP"}.get(mimetype, "JPEG")
    try:
        with Image.open(BytesIO(image_bytes)) as opened:
            img = ImageOps.exif_transpose(opened).convert("RGBA")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as e:
        raise NotAnImageError("That isn't a picture the library can read. Try a JPG or PNG.") from e
    img.thumbnail(MAX_COVER_SIZE, Image.LANCZOS)
    page = Image.new("RGB", img.size, "white")
    page.paste(img, mask=img.getchannel("A"))
    out = BytesIO()
    page.save(out, kind, quality=90)
    return out.getvalue()


# Fallback covers: two saturated inks per book, picked from a hash of the
# title so a book keeps its colours. Bump COVER_STYLE when the drawing
# changes, so browsers and the server cache fetch the new one.
_FALLBACK_INKS = [
    ("#e8473c", "#f2b134"),
    ("#3c6fe8", "#e8478f"),
    ("#1f9e89", "#f2d134"),
    ("#e86a3c", "#7a4ce8"),
    ("#d93a6b", "#38a8e0"),
    ("#2f8f4e", "#e8c13c"),
]
COVER_STYLE = 2


def _wrap_words(text: str, max_chars: int, max_lines: int) -> list[str]:
    lines: list[str] = []
    for word in (text or "").split():
        if lines and len(lines[-1]) + 1 + len(word) <= max_chars:
            lines[-1] += " " + word
        else:
            lines.append(word)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][: max_chars - 1].rstrip() + "…"
    return lines


def fallback_cover_svg(title: str, author: str) -> bytes:
    """A 2:3 cover for books whose EPUB has none, as colour under vellum: the
    title's first letter huge in two inks, blurred as if under a sheet of
    tracing paper, with the title and author printed crisp on top."""
    from html import escape
    from zlib import crc32

    one, two = _FALLBACK_INKS[crc32((title or "").encode()) % len(_FALLBACK_INKS)]
    glyph = escape((title or "?").strip()[:1].upper())
    title_lines = _wrap_words(title or "Untitled", 16, 5)
    author_lines = _wrap_words(author or "", 24, 2)
    title_size = 40 if max(map(len, title_lines)) <= 12 else 34
    serif = "Georgia, 'Times New Roman', serif"
    line_gap = round(title_size * 1.15)
    tspans = "".join(
        f'<tspan x="40" dy="{0 if i == 0 else line_gap}">{escape(line)}</tspan>' for i, line in enumerate(title_lines)
    )
    author_tspans = "".join(
        f'<tspan x="40" dy="{0 if i == 0 else 28}">{escape(line)}</tspan>' for i, line in enumerate(author_lines)
    )
    svg = "\n".join(
        [
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 600" width="400" height="600">',
            # The blur that makes it read as under paper, and the paper's tooth.
            '<defs><filter id="soft" x="-20%" y="-20%" width="140%" height="140%">'
            '<feGaussianBlur stdDeviation="9"/></filter>'
            '<filter id="tooth">'
            '<feTurbulence type="fractalNoise" baseFrequency=".9" numOctaves="3" stitchTiles="stitch"/>'
            '<feColorMatrix values="0 0 0 0 .45 0 0 0 0 .38 0 0 0 0 .3 0 0 0 .22 0"/></filter></defs>',
            '<rect width="400" height="600" fill="#f4efe6"/>',
            '<g filter="url(#soft)" style="mix-blend-mode:multiply">'
            f'<text x="210" y="520" text-anchor="middle" font-family="{serif}" font-size="560" font-weight="700" '
            f'fill="{one}" fill-opacity=".85">{glyph}</text>'
            f'<text x="250" y="560" text-anchor="middle" font-family="{serif}" font-size="560" font-weight="700" '
            f'fill="{two}" fill-opacity=".7">{glyph}</text></g>',
            '<rect width="400" height="600" fill="#f7f3ec" fill-opacity=".5"/>',
            '<rect width="400" height="600" filter="url(#tooth)"/>',
            f'<text x="40" y="{110 + title_size}" fill="#1f1d1a" font-family="{serif}" '
            f'font-size="{title_size}" font-weight="600">{tspans}</text>',
            f'<text x="40" y="530" fill="#1f1d1a" fill-opacity=".8" font-family="{serif}" '
            f'font-size="22" font-style="italic">{author_tspans}</text>',
            "</svg>",
        ]
    )
    return svg.encode("utf-8")
