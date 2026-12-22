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

from ..images import guess_cover_mimetype_from_bytes
from .package import namespaces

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
    t = etree.fromstring(z.read("META-INF/container.xml"))
    root_el = t.xpath("/u:container/u:rootfiles/u:rootfile", namespaces=namespaces)
    if not root_el:
        raise ValueError("EPUB container has no rootfile")
    rootfile_path = root_el[0].get("full-path")
    if not rootfile_path:
        raise ValueError("EPUB rootfile missing full-path attribute")
    rootfile_path = rootfile_path.replace("\\", "/")

    t = etree.fromstring(z.read(rootfile_path))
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


_COVER_EXTENSIONS = {"image/png": ".png", "image/gif": ".gif", "image/webp": ".webp"}


def _add_cover_to_opf(opf_bytes: bytes, href: str, mimetype: str) -> bytes:
    """The package document with a new cover image in its manifest, marked both ways
    readers look for one: EPUB3's cover-image property and EPUB2's <meta name="cover">."""
    opf = etree.fromstring(opf_bytes)
    ns = namespaces["opf"]
    manifest = opf.find(f"{{{ns}}}manifest")
    metadata = opf.find(f"{{{ns}}}metadata")
    if manifest is None or metadata is None:
        raise ValueError("Package document has no manifest or metadata")
    ids = {item.get("id") for item in manifest}
    item_id = next(i for i in ("cover-image", "cover-image-1", "cover-image-2", "library-cover") if i not in ids)
    etree.SubElement(manifest, f"{{{ns}}}item", {"id": item_id, "href": href, "media-type": mimetype, "properties": "cover-image"})
    etree.SubElement(metadata, f"{{{ns}}}meta", {"name": "cover", "content": item_id})
    return etree.tostring(opf, xml_declaration=True, encoding="utf-8")


def update_epub_cover(epub_file_path: str, new_cover_bytes: bytes) -> str:
    """Replace the cover image in the EPUB file with new cover bytes, or add one to a
    book that has none. Returns the cover's path inside the EPUB."""
    with zipfile.ZipFile(epub_file_path, "r") as zin:
        try:
            cover_path_inside = _discover_cover_path_in_open_zip(zin)
            opf_path = new_opf = None
        except ValueError:
            # No cover yet: put the image beside the package document and list it there
            container = etree.fromstring(zin.read("META-INF/container.xml"))
            opf_path = container.xpath("/u:container/u:rootfiles/u:rootfile", namespaces=namespaces)[0].get("full-path").replace("\\", "/")
            mimetype = guess_cover_mimetype_from_bytes(new_cover_bytes) or "image/jpeg"
            href = "library-cover" + _COVER_EXTENSIONS.get(mimetype, ".jpg")
            new_opf = _add_cover_to_opf(zin.read(opf_path), href, mimetype)
            cover_path_inside = posixpath.join(posixpath.dirname(opf_path), href)

        # Create a temporary file that will become the updated EPUB
        temp_fd, temp_path = tempfile.mkstemp(suffix=".epub")
        os.close(temp_fd)

        with zipfile.ZipFile(temp_path, "w") as zout:
            for item in zin.infolist():
                if item.filename == cover_path_inside:
                    # Replace the cover image with the new image bytes
                    zout.writestr(item, new_cover_bytes)
                elif item.filename == opf_path:
                    zout.writestr(item, new_opf)
                else:
                    # Copy all other original files as-is
                    zout.writestr(item, zin.read(item.filename))
            if new_opf is not None:
                zout.writestr(zipfile.ZipInfo(cover_path_inside), new_cover_bytes, zipfile.ZIP_STORED)

    # Replace the original EPUB file with the updated version
    shutil.move(temp_path, epub_file_path)
    return cover_path_inside
