"""A book's spine, images and table of contents, without its chapters' text."""

import os
import re
import zipfile

from lxml import etree

from .chapters import normalize_path
from .package import namespaces
from .toc import _find_contents_page, _read_epub_toc, _resolve_toc_to_spine

# writing-mode: vertical-rl, with or without a -webkit-/-epub- prefix, or the old tb-rl.
_VERTICAL_CSS = re.compile(r"writing-mode\s*:\s*(?:vertical-rl|tb-rl)", re.I)


def spine_chapter_sizes(epub_file_path: str) -> list[int]:
    """Uncompressed byte size of each XHTML spine item, in reading order.

    These are the weights for whole-book progress: a position inside chapter
    `i` maps to (sum of sizes before i + fraction * size of i) / total. Uses
    the same spine filtering as get_epub_structure so indices line up with
    Bookmark.chapter_index. Reads the OPF and the zip directory only.
    """
    with zipfile.ZipFile(epub_file_path) as z:
        container = etree.fromstring(z.read("META-INF/container.xml"))
        rootfile_path = container.xpath(
            "/u:container/u:rootfiles/u:rootfile", namespaces=namespaces
        )[0].get("full-path")
        rootfile_dir = os.path.dirname(rootfile_path)
        root = etree.fromstring(z.read(rootfile_path))
        manifest = {
            item.get("id"): item
            for item in root.xpath("//opf:manifest/opf:item", namespaces=namespaces)
        }
        sizes = []
        spine = root.xpath("//opf:spine/opf:itemref/@idref", namespaces=namespaces)
        for idref in spine:
            item = manifest.get(idref)
            if item is None or item.get("media-type") != "application/xhtml+xml":
                continue
            path = os.path.normpath(os.path.join(rootfile_dir, item.get("href")))
            try:
                sizes.append(z.getinfo(path).file_size)
            except KeyError:
                sizes.append(0)
        return sizes


def get_epub_structure(epub_path: str) -> dict:
    """Extract epub structure (spine, images, TOC) without loading full chapter content.

    The TOC resolution chain (nav doc → NCX → Contents page → synthetic) is
    documented in detail at docs/toc-resolution.md.
    """
    with zipfile.ZipFile(epub_path) as z:
        container = etree.fromstring(z.read("META-INF/container.xml"))
        rootfile_path = container.xpath(
            "/u:container/u:rootfiles/u:rootfile", namespaces=namespaces
        )[0].get("full-path")
        rootfile_dir = os.path.dirname(rootfile_path)

        root = etree.fromstring(z.read(rootfile_path))
        spine_elem = root.xpath("//opf:spine", namespaces=namespaces)[0]
        spine = root.xpath("//opf:spine/opf:itemref/@idref", namespaces=namespaces)

        manifest = {
            item.get("id"): {
                "href": item.get("href"),
                "media-type": item.get("media-type"),
                "properties": item.get("properties", ""),
            }
            for item in root.xpath("//opf:manifest/opf:item", namespaces=namespaces)
        }

        images = {
            normalize_path(manifest[id]["href"]): {
                "path": os.path.join(rootfile_dir, manifest[id]["href"]),
                "media-type": manifest[id]["media-type"],
            }
            for id, item in manifest.items()
            if item["media-type"].startswith("image/")
        }

        chapters = []
        spine_paths: dict[str, int] = {}
        for itemref in spine:
            if manifest[itemref]["media-type"] != "application/xhtml+xml":
                continue
            chapter_path = os.path.normpath(
                os.path.join(rootfile_dir, manifest[itemref]["href"])
            )
            spine_paths[chapter_path] = len(chapters)
            try:
                size = z.getinfo(chapter_path).file_size
            except KeyError:
                size = 0
            chapters.append(
                {
                    "id": itemref,
                    "path": chapter_path,
                    "index": len(chapters),
                    "size": size,
                }
            )

        # 1) Publisher's nav/NCX
        toc_raw = _read_epub_toc(z, rootfile_dir, manifest, spine_elem)
        toc = _resolve_toc_to_spine(toc_raw, spine_paths)

        # 2) An in-content Contents page (covers "calibre-y" EPUBs whose NCX is
        # broken but whose front matter still has a real reader-visible TOC)
        if not toc:
            contents_raw = _find_contents_page(z, chapters, spine_paths)
            toc = _resolve_toc_to_spine(contents_raw, spine_paths)

        # 3) Last resort: flat synthetic list, marked so the frontend can
        # progressively replace placeholders with extracted titles.
        if not toc:
            toc = [
                {
                    "title": f"Section {i + 1}",
                    "spine_index": i,
                    "section_id": "",
                    "children": [],
                    "synthetic": True,
                }
                for i in range(len(chapters))
            ]

        # The book's language (dc:language, e.g. "en", "zh-HK"): read aloud
        # picks a voice by it.
        language = next((t.strip() for t in root.xpath("//dc:language/text()", namespaces=namespaces)
                         if t.strip()), "")

        # Whether the book asks to be read in vertical lines (Chinese and
        # Japanese editions set right-to-left page turns, or vertical-rl in
        # their CSS). The reader offers vertical text only for those
        # languages, so a right-to-left Arabic book isn't affected.
        vertical = (spine_elem.get("page-progression-direction") or "").lower() == "rtl" or any(
            _VERTICAL_CSS.search(z.read(n).decode("utf-8", "ignore"))
            for n in z.namelist() if n.lower().endswith(".css")
        )

        return {
            "chapters": chapters,
            "images": images,
            "language": language,
            "vertical": vertical,
            "image_count": len(images),
            "toc": toc,
            "spine_length": len(chapters),
            "chapter_sizes": [c["size"] for c in chapters],
        }
