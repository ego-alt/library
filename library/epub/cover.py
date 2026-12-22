"""Finding, reading and replacing the cover inside an EPUB."""

import logging
import os
import posixpath
import shutil
import tempfile
import zipfile
from urllib.parse import unquote

from bs4 import BeautifulSoup
from lxml import etree

from ..images import cover_mimetype, guess_cover_mimetype_from_bytes, prepare_cover
from .package import namespaces, read_package

logger = logging.getLogger(__name__)


def _normalize_internal_epub_path(path: str) -> str:
    """Normalize a path as stored in the DB / OPF for zipfile lookup.

    Zip member names use decoded path segments; some OPFs (e.g. Calibre) put
    percent-encoded ``href`` values in the manifest — importers may have stored
    those literally, so apply :func:`urllib.parse.unquote` here.
    """
    if not path:
        return path
    p = path.replace("\\", "/").lstrip("./")
    p = unquote(p)
    return posixpath.normpath(p).lstrip("/")


def _discover_cover_path_in_open_zip(z: zipfile.ZipFile) -> str:
    """Return the package-relative path inside the zip to the cover resource.

    Tries EPUB2 ``<meta name="cover" content="id"/>`` first, then EPUB3 manifest
    items marked ``properties="... cover-image ..."``.
    """
    rootfile_path, t = read_package(z)
    opf_dir = posixpath.dirname(rootfile_path)

    href = None
    cover_meta = t.xpath("//opf:metadata/opf:meta[@name='cover']", namespaces=namespaces)
    if cover_meta:
        cover_id = cover_meta[0].get("content")
        if cover_id:
            for item in t.xpath("//opf:manifest/opf:item", namespaces=namespaces):
                if item.get("id") == cover_id:
                    href = item.get("href")
                    break

    if not href:
        for item in t.xpath("//opf:manifest/opf:item", namespaces=namespaces):
            props = (item.get("properties") or "").split()
            if "cover-image" in props:
                href = item.get("href")
                break

    if not href:
        raise ValueError("No cover reference in package document")

    href = unquote(href.strip())
    if not href:
        raise ValueError("Empty cover href in package document")

    return posixpath.normpath(posixpath.join(opf_dir, href)).lstrip("/")


def get_epub_cover_path(path: str) -> str:
    with zipfile.ZipFile(path) as z:
        return _discover_cover_path_in_open_zip(z)


def _cover_bytes_look_like_image(data: bytes) -> bool:
    return guess_cover_mimetype_from_bytes(data) is not None


def _might_be_markup(data: bytes) -> bool:
    s = data.lstrip()[:200]
    return s.startswith(b"<") or s.startswith(b"\xef\xbb\xbf<")


def _unwrap_html_cover_to_image(
    z: zipfile.ZipFile, wrapper_internal_path: str, raw: bytes
) -> bytes:
    """If the cover entry is an HTML/XHTML wrapper, follow the first image ref."""
    if not _might_be_markup(raw):
        return raw
    try:
        soup = BeautifulSoup(raw, "xml")
    except Exception:
        return raw
    base = posixpath.dirname(wrapper_internal_path.replace("\\", "/"))
    for tag in soup.find_all(["img", "image"]):
        src = tag.get("src") or tag.get("href")
        if not src or str(src).startswith("data:"):
            continue
        src = str(src).split("#")[0].strip()
        target = posixpath.normpath(posixpath.join(base, unquote(src))).lstrip("/")
        try:
            nested = z.read(target)
        except KeyError:
            continue
        if _cover_bytes_look_like_image(nested):
            return nested
    return raw


def read_epub_cover(epub_file_path: str, cover_path: str | None = None) -> bytes:
    """Return the raw bytes of an EPUB's cover image.

    Tries the path stored in the database first (when provided), then fresh
    discovery from the package document. Handles EPUB3 ``cover-image`` items and
    XHTML cover wrappers that reference a raster file.
    """
    with zipfile.ZipFile(epub_file_path) as z:
        try:
            discovered = _discover_cover_path_in_open_zip(z)
        except Exception as exc:
            logger.warning("Could not discover cover in %s: %s", epub_file_path, exc)
            discovered = None

        candidates: list[str] = []
        if cover_path:
            candidates.append(_normalize_internal_epub_path(cover_path))
        if discovered and discovered not in candidates:
            candidates.append(discovered)

        if not candidates:
            raise FileNotFoundError(f"No cover path for {epub_file_path}")

        last_error: Exception | None = None
        for internal in candidates:
            try:
                raw = z.read(internal)
            except KeyError as exc:
                last_error = exc
                logger.debug("Cover zip member missing %s: %s", epub_file_path, internal)
                continue
            data = _unwrap_html_cover_to_image(z, internal, raw)
            if _cover_bytes_look_like_image(data):
                return data

        if last_error:
            raise KeyError(
                f"Cover not found in EPUB {epub_file_path!r} (tried {candidates!r})"
            ) from last_error
        raise ValueError(
            f"No usable raster/SVG cover bytes in {epub_file_path!r} (tried {candidates!r})"
        )


NEW_COVER = "library-cover.jpg"
_PICTURES = (".jpg", ".jpeg", ".png", ".gif", ".webp")


def _add_cover_to_opf(opf, href: str) -> bytes:
    """The package document with a new JPEG cover in its manifest, marked both ways
    readers look for one: EPUB3's cover-image property and EPUB2's <meta name="cover">.
    Whatever was marked before no longer is."""
    ns = namespaces["opf"]
    manifest = opf.find(f"{{{ns}}}manifest")
    metadata = opf.find(f"{{{ns}}}metadata")
    if manifest is None or metadata is None:
        raise ValueError("Package document has no manifest or metadata")
    for item in manifest.findall(f"{{{ns}}}item[@properties]"):
        kept = [p for p in item.get("properties").split() if p != "cover-image"]
        if kept:
            item.set("properties", " ".join(kept))
        else:
            del item.attrib["properties"]
    for meta in metadata.findall(f"{{{ns}}}meta[@name='cover']"):
        metadata.remove(meta)
    ids = {item.get("id") for item in manifest}
    item_id = next(i for i in ("cover-image", "cover-image-1", "cover-image-2", "library-cover") if i not in ids)
    etree.SubElement(manifest, f"{{{ns}}}item", {"id": item_id, "href": href, "media-type": "image/jpeg", "properties": "cover-image"})
    etree.SubElement(metadata, f"{{{ns}}}meta", {"name": "cover", "content": item_id})
    return etree.tostring(opf, xml_declaration=True, encoding="utf-8")


def _picture_in_place(z: zipfile.ZipFile) -> str | None:
    """The path of the book's cover if it's a picture that's really there, so a new
    one can take its place; None for no cover, an SVG or a page wrapped round one."""
    try:
        path = _discover_cover_path_in_open_zip(z)
    except ValueError:
        return None
    return path if path.lower().endswith(_PICTURES) and path in z.namelist() else None


def update_epub_cover(epub_file_path: str, new_cover_bytes: bytes) -> str:
    """Give the EPUB a new cover, in the old one's place or, without one to replace,
    as NEW_COVER beside the package document. Returns its path inside the EPUB.
    NotAnImageError, leaving the book alone, if it isn't a picture."""
    with zipfile.ZipFile(epub_file_path) as zin:
        changed = {}
        cover_path = _picture_in_place(zin)
        if cover_path is None:
            opf_path, opf = read_package(zin)
            changed[opf_path] = _add_cover_to_opf(opf, NEW_COVER)
            cover_path = posixpath.join(posixpath.dirname(opf_path), NEW_COVER)
        changed[cover_path] = prepare_cover(new_cover_bytes, cover_mimetype(cover_path))

        temp_fd, temp_path = tempfile.mkstemp(prefix=".cover-", suffix=".tmp", dir=os.path.dirname(epub_file_path))
        try:
            with os.fdopen(temp_fd, "wb") as temp, zipfile.ZipFile(temp, "w") as zout:
                for item in zin.infolist():
                    zout.writestr(item, changed.pop(item.filename, None) or zin.read(item))
                for path, data in changed.items():
                    zout.writestr(path, data)
            shutil.copymode(epub_file_path, temp_path)
            os.replace(temp_path, epub_file_path)
        except BaseException:
            os.remove(temp_path)
            raise
    return cover_path
