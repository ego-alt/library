"""An EPUB's package document (OPF): its namespaces and metadata."""

import logging

from lxml import etree

logger = logging.getLogger(__name__)

namespaces = {
    "calibre": "http://calibre.kovidgoyal.net/2009/metadata",
    "dc": "http://purl.org/dc/elements/1.1/",
    "dcterms": "http://purl.org/dc/terms/",
    "opf": "http://www.idpf.org/2007/opf",
    "u": "urn:oasis:names:tc:opendocument:xmlns:container",
    "xsi": "http://www.w3.org/2001/XMLSchema-instance",
}


def read_package(z) -> tuple[str, etree._Element]:
    """The package document's path inside an open EPUB, and its parsed root.
    ValueError if the container doesn't name one."""
    container = etree.fromstring(z.read("META-INF/container.xml"))
    rootfiles = container.xpath("/u:container/u:rootfiles/u:rootfile", namespaces=namespaces)
    path = rootfiles[0].get("full-path") if rootfiles else None
    if not path:
        raise ValueError("EPUB container names no package document")
    path = path.replace("\\", "/")
    return path, etree.fromstring(z.read(path))


def extract_metadata(epub_book):
    """Extract metadata from an epub book."""
    try:
        # Get title, fallback to filename if not found
        title = epub_book.get_metadata("DC", "title")
        title = title[0][0] if title else "Unknown Title"

        # Get author, fallback to "Unknown Author" if not found
        author = epub_book.get_metadata("DC", "creator")
        author = author[0][0] if author else "Unknown Author"

        return {"title": title, "author": author}
    except Exception as e:
        logger.error(f"Error extracting metadata: {str(e)}")
        return None
