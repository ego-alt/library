"""A chapter's title, and its HTML as the reader shows it."""

import logging
import os
import re
import zipfile
from urllib.parse import unquote

from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

ACTIVE = (
    "script", "iframe", "frame", "frameset", "object", "embed", "applet", "form", "base", "meta", "link",
    "foreignobject", "set", "animate", "animatemotion", "animatetransform",
)
SCHEME = re.compile(r"^(javascript|vbscript|data:text/html)", re.I)


def defang(soup) -> None:
    """Strips what a book could run in the reader: active elements, event
    handlers, srcdoc, and script links."""
    for element in soup.find_all(lambda tag: tag.name.lower() in ACTIVE):
        element.decompose()
    for element in soup.find_all(True):
        for attr, value in list(element.attrs.items()):
            name = attr.lower()
            text = "".join((value if isinstance(value, str) else " ".join(value)).split())
            if name.startswith("on") or name == "srcdoc" or SCHEME.match(text):
                del element[attr]


def normalize_path(path):
    """Normalize image paths"""
    path = path.replace("../", "").replace("./", "")
    return path.split("images/", 1)[-1]


def _clean_title(text: str) -> str:
    """Collapse whitespace and trim a candidate title string."""
    return " ".join((text or "").split())


def _outside_nav(elem) -> bool:
    """True if `elem` is not contained inside a <nav> element. Avoids returning
    'Contents' as a chapter title for the contents page itself."""
    parent = elem.parent
    while parent is not None:
        if getattr(parent, "name", None) == "nav":
            return False
        parent = parent.parent
    return True


def get_chapter_title(item, soup):
    """Best-effort chapter title extraction.

    Tries (in order):
      1. epub:type=chapter|title|subtitle (strongest semantic signal)
      2. h1, then h2, then h3 (most-specific heading present)
      3. Common chapter-title CSS class / id
      4. <title> in <head> (often generic but better than nothing)
      5. Filename-derived from the spine item
      6. First short paragraph (under 60 chars)
    Returns None if nothing usable is found.
    """

    # 1. epub:type semantic markers
    for elem in soup.find_all(attrs={"epub:type": ["chapter", "title", "subtitle"]}):
        if not _outside_nav(elem):
            continue
        if title := _clean_title(elem.get_text()):
            return title

    # 2. Heading tags by specificity (h1 wins over h2 wins over h3). We skip
    # h4-h6 because at that depth they're almost always sub-section labels.
    for tag_name in ("h1", "h2", "h3"):
        for heading in soup.find_all(tag_name):
            if not _outside_nav(heading):
                continue
            if title := _clean_title(heading.get_text()):
                return title

    # 3. Common chapter-title class / id names
    title_pattern = re.compile(
        r"(?:^|[-_])(chapter[-_]?title|chaptertitle|chapter[-_]?heading"
        r"|section[-_]?title|heading|^title$)(?:[-_]|$)",
        re.IGNORECASE,
    )
    for elem in soup.find_all(class_=title_pattern):
        if not _outside_nav(elem):
            continue
        if title := _clean_title(elem.get_text()):
            return title
    for elem in soup.find_all(id=title_pattern):
        if not _outside_nav(elem):
            continue
        if title := _clean_title(elem.get_text()):
            return title

    # 4. <title> in <head>
    head_title = soup.find("title")
    if head_title:
        if title := _clean_title(head_title.get_text()):
            return title

    # 5. Filename-derived
    if hasattr(item, "get_name"):
        filename = item.get_name()
        basename = os.path.splitext(os.path.basename(filename))[0]
        clean_name = basename.replace("_", " ").replace("-", " ")
        for prefix in ("chapter", "ch", "section", "part"):
            if clean_name.lower().startswith(prefix):
                clean_name = clean_name[len(prefix):].strip()
        if clean_name:
            return clean_name.title()

    # 6. First short paragraph (under 60 chars — chapter epigraphs / openers)
    first_para = soup.find("p")
    if first_para:
        text = _clean_title(first_para.get_text())
        if text and len(text) < 60:
            return text

    return None


def process_chapter_content(
    epub_path: str, chapter_path: str, images: dict, asset_url_prefix: str
) -> dict:
    """Process a single chapter's content, rewriting image refs to URLs under
    asset_url_prefix (e.g. '/book_asset/<filename>/')."""
    with zipfile.ZipFile(epub_path) as z:
        content = z.read(chapter_path).decode("utf-8")
        soup = BeautifulSoup(content, "html.parser")
        defang(soup)

        title = get_chapter_title(None, soup)

        # Process internal links
        for element in soup.find_all("a"):
            if href := element.get("href"):
                if not href.startswith("#"):
                    href = href.split("#")
                    href_path = href[0]
                    section = href[1] if len(href) > 1 else ""

                    element["chapter-link"] = href_path
                    element["section-link"] = section
                    element["href"] = "javascript:void(0);"

        # Rewrite image refs to point at the asset URL route
        image_attributes = ["src", "href", "xlink:href"]
        for element in soup.find_all(["img", "image", "svg"]):
            for attr in image_attributes:
                if image_path := element.get(attr):
                    try:
                        normalized_path = normalize_path(unquote(image_path))
                        if normalized_path in images:
                            element[attr] = (
                                asset_url_prefix
                                + images[normalized_path]["path"]
                            )
                            if element.name == "img":
                                element["loading"] = "lazy"
                    except Exception as e:
                        logger.warning(f"Failed to process image {image_path}: {e}")

        # A chapter can declare its own language on <html> or <body>.
        lang = ""
        for el in (soup.body, soup.html):
            if el is not None:
                lang = el.get("xml:lang") or el.get("lang") or ""
                if lang:
                    break

        return {
            "title": title,
            "href": chapter_path.split("/")[-1],
            "content": str(soup.body) if soup.body else str(soup),
            "lang": lang,
        }
