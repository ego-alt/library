"""Finding a book's table of contents (see docs/toc-resolution.md)."""

import logging
import os
from urllib.parse import unquote

from bs4 import BeautifulSoup
from lxml import etree

logger = logging.getLogger(__name__)

_NCX_NS = {"ncx": "http://www.daisy.org/z3986/2005/ncx/"}


def _split_toc_href(href: str, doc_dir: str) -> tuple[str, str]:
    """Resolve a TOC href into (full path inside zip, fragment id)."""
    if not href:
        return "", ""
    path_part, _, section = href.partition("#")
    if not path_part:
        return "", section
    full = os.path.normpath(os.path.join(doc_dir, unquote(path_part)))
    return full, section


def _walk_nav_ol(ol, nav_dir: str) -> list[dict]:
    entries = []
    for li in ol.find_all("li", recursive=False):
        anchor = li.find(["a", "span"], recursive=False)
        if anchor is None:
            continue
        title = anchor.get_text(strip=True)
        href = anchor.get("href", "") if anchor.name == "a" else ""
        path, section = _split_toc_href(href, nav_dir)
        nested = li.find("ol", recursive=False)
        entries.append(
            {
                "title": title,
                "href": path,
                "section_id": section,
                "children": _walk_nav_ol(nested, nav_dir) if nested else [],
            }
        )
    return entries


def _parse_nav_html(content: bytes, nav_dir: str) -> list[dict]:
    soup = BeautifulSoup(content, "html.parser")
    nav = soup.find("nav", attrs={"epub:type": "toc"}) or soup.find("nav")
    if not nav:
        return []
    ol = nav.find("ol")
    return _walk_nav_ol(ol, nav_dir) if ol else []


def _walk_ncx_points(points, ncx_dir: str) -> list[dict]:
    entries = []
    for point in points:
        label = point.find("ncx:navLabel/ncx:text", namespaces=_NCX_NS)
        content = point.find("ncx:content", namespaces=_NCX_NS)
        if label is None or content is None:
            continue
        path, section = _split_toc_href(content.get("src", ""), ncx_dir)
        entries.append(
            {
                "title": (label.text or "").strip(),
                "href": path,
                "section_id": section,
                "children": _walk_ncx_points(
                    point.findall("ncx:navPoint", namespaces=_NCX_NS), ncx_dir
                ),
            }
        )
    return entries


def _read_epub_toc(z, rootfile_dir: str, manifest, spine_elem) -> list[dict]:
    """Return raw TOC entries (with full zip paths). Prefers EPUB3 nav doc, falls back to EPUB2 NCX."""
    nav_item = next(
        (m for m in manifest.values() if "nav" in (m.get("properties") or "").split()),
        None,
    )
    if nav_item:
        nav_path = os.path.normpath(os.path.join(rootfile_dir, nav_item["href"]))
        try:
            return _parse_nav_html(z.read(nav_path), os.path.dirname(nav_path))
        except Exception as e:
            logger.warning(f"Failed to parse nav doc {nav_path}: {e}")

    ncx_id = spine_elem.get("toc")
    ncx_item = manifest.get(ncx_id) if ncx_id else None
    if not ncx_item:
        ncx_item = next(
            (m for m in manifest.values()
             if m.get("media-type") == "application/x-dtbncx+xml"),
            None,
        )
    if ncx_item:
        ncx_path = os.path.normpath(os.path.join(rootfile_dir, ncx_item["href"]))
        try:
            return _parse_ncx_points(
                etree.fromstring(z.read(ncx_path)).findall(
                    "ncx:navMap/ncx:navPoint", namespaces=_NCX_NS
                ),
                os.path.dirname(ncx_path),
            )
        except Exception as e:
            logger.warning(f"Failed to parse NCX {ncx_path}: {e}")

    return []


def _parse_ncx_points(points, ncx_dir: str) -> list[dict]:
    return _walk_ncx_points(points, ncx_dir)


_CONTENTS_KEYWORDS = {"contents", "table of contents", "toc"}
_CONTENTS_SCAN_LIMIT = 15  # contents pages are always front matter
_CONTENTS_MIN_RESOLVED = 3  # need at least this many spine matches to trust the page
_CONTENTS_MIN_RATIO = 0.8   # and ≥80% of all <a href> on the page must resolve


def _has_contents_marker(soup) -> bool:
    """True if the document looks like it presents itself as a Contents page.

    Recognises (in order):
      - <h1>/<h2>/<h3> whose text is just "Contents" / "Table of Contents"
      - <meta name="chapter-title" content="Contents"> (calibre's hint)
      - <title> in <head> mentioning Contents
      - Any short standalone text node ("CONTENTS" alone in a span/p/div)
    """
    body = soup.body or soup

    for heading in body.find_all(["h1", "h2", "h3"]):
        if " ".join(heading.get_text().split()).lower() in _CONTENTS_KEYWORDS:
            return True

    meta = soup.find("meta", attrs={"name": "chapter-title"})
    if meta and (meta.get("content") or "").strip().lower() in _CONTENTS_KEYWORDS:
        return True

    head_title = soup.find("title")
    if head_title and " ".join(head_title.get_text().split()).lower() in _CONTENTS_KEYWORDS:
        return True

    # Last resort: any standalone short text node literally saying "Contents".
    # Limited to short text so we don't trigger on prose mentioning the word.
    for text_node in body.find_all(string=True, limit=200):
        s = " ".join(text_node.split()).lower()
        if s in _CONTENTS_KEYWORDS:
            return True

    return False


def _find_contents_page(z, chapters, spine_paths) -> list[dict]:
    """Look for an in-content "Contents" page (very common in publisher EPUBs)
    and extract its <a href> links as TOC entries.

    Two-factor validation: the page must (a) present itself as a Contents page
    via heading/meta/title and (b) have most of its <a href>s resolve to spine
    items — filters out chapters that merely mention the word 'Contents'.
    """
    for ch in chapters[:_CONTENTS_SCAN_LIMIT]:
        try:
            content = z.read(ch["path"]).decode("utf-8", errors="replace")
        except KeyError:
            continue
        soup = BeautifulSoup(content, "html.parser")

        if not _has_contents_marker(soup):
            continue

        page_dir = os.path.dirname(ch["path"])
        entries: list[dict] = []
        total_with_href = 0
        for anchor in soup.find_all("a"):
            href = anchor.get("href")
            if not href or href.startswith("#"):
                continue
            total_with_href += 1
            path, section = _split_toc_href(href, page_dir)
            text = " ".join((anchor.get_text() or "").split())
            if path and text:
                entries.append({
                    "title": text,
                    "href": path,
                    "section_id": section,
                    "children": [],
                })

        resolved_count = sum(1 for e in entries if e["href"] in spine_paths)
        if resolved_count >= _CONTENTS_MIN_RESOLVED and total_with_href and (
            resolved_count / total_with_href >= _CONTENTS_MIN_RATIO
        ):
            logger.info(
                f"Using in-content Contents page at {ch['path']} "
                f"({resolved_count}/{total_with_href} links resolved)"
            )
            return entries

    return []


def _resolve_toc_to_spine(entries: list[dict], spine_paths: dict[str, int]) -> list[dict]:
    """Replace each entry's full-zip-path href with a spine index. Drop entries that don't
    map to anything in the spine and have no kept descendants."""
    resolved = []
    for entry in entries:
        spine_index = spine_paths.get(entry["href"], -1)
        children = _resolve_toc_to_spine(entry["children"], spine_paths)
        if spine_index < 0 and not children:
            continue
        title = entry["title"] or (
            f"Section {spine_index + 1}" if spine_index >= 0 else "Section"
        )
        resolved.append(
            {
                "title": title,
                "spine_index": spine_index,
                "section_id": entry["section_id"],
                "children": children,
            }
        )
    return resolved
