"""Searching Newznab (usenet) and Torznab (torrent) indexers, for books and
comics alike.

Both speak the same API: GET <url>/api?t=search&q=…&cat=7030 answers an RSS
feed whose items carry the release name, a link to the NZB or torrent, and
<newznab:attr>/<torznab:attr> extras (size, seeders). The standard categories
are 7030 for comics and 7020 for ebooks; Prowlarr and Jackett expose Torznab
feeds for torrent sites.
"""

from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree as ET

import httpx

from ..config import USER_AGENT

COMICS_CATEGORY = "7030"
BOOKS_CATEGORY = "7020"
_ATTR_NAMESPACES = ("http://www.newznab.com/DTD/2010/feeds/attributes/", "http://torznab.com/schemas/2015/feed")


class IndexerError(Exception):
    pass


@dataclass
class Release:
    title: str
    url: str
    size: int | None
    indexer: str
    protocol: str  # usenet | torrent
    published: str | None = None
    seeders: int | None = None
    score: float = 0.0
    note: str = ""

    def objection(self, opts: dict, max_size_mb: int | None) -> str | None:
        """Why your settings rule this release out, or None when they don't."""
        title = self.title.lower()
        if rejected := next((w for w in opts["rejected_words"] if w and w.lower() in title), None):
            return f"Has “{rejected}”"
        if max_size_mb and self.size and self.size > int(max_size_mb) * 1024 * 1024:
            return "Too big"
        if self.protocol == "torrent" and self.seeders == 0:
            return "No seeders"
        return None

    def bonus(self, opts: dict) -> float:
        """What your preferred words and its seeders add to its score."""
        title = self.title.lower()
        preferred = sum(1 for w in opts["preferred_words"] if w and w.lower() in title)
        return preferred / 10 + min(self.seeders or 0, 50) / 1000

    def public(self) -> dict:
        """For the browser: everything but the link, which can hold the indexer's key."""
        return {"title": self.title, "size": self.size, "indexer": self.indexer, "protocol": self.protocol, "published": self.published, "seeders": self.seeders, "score": round(self.score, 2), "note": self.note}


def _attrs(item: ET.Element) -> dict:
    attrs = {}
    for ns in _ATTR_NAMESPACES:
        for attr in item.findall(f"{{{ns}}}attr"):
            attrs[attr.get("name")] = attr.get("value")
    return attrs


def parse_feed(xml: bytes | str, indexer: str, protocol: str) -> list[Release]:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        raise IndexerError(f"{indexer} answered something that isn't a feed.") from e
    if root.tag == "error":
        raise IndexerError(f"{indexer}: {root.get('description') or root.get('code')}")
    releases = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        enclosure = item.find("enclosure")
        url = (enclosure.get("url") if enclosure is not None else None) or item.findtext("link")
        if not title or not url:
            continue
        attrs = _attrs(item)
        size = attrs.get("size") or (enclosure.get("length") if enclosure is not None else None) or item.findtext("size")
        published = item.findtext("pubDate")
        try:
            published = parsedate_to_datetime(published).date().isoformat() if published else None
        except (TypeError, ValueError):
            published = None
        seeders = attrs.get("seeders")
        releases.append(Release(
            title=title,
            url=url.strip(),
            size=int(size) if size and str(size).isdigit() else None,
            indexer=indexer,
            protocol=protocol,
            published=published,
            seeders=int(seeders) if seeders and seeders.isdigit() else None,
        ))
    return releases


def categories(indexer: dict, kind: str) -> str:
    """The categories to search an indexer in for books or comics."""
    if kind == "book":
        return indexer.get("book_categories") or BOOKS_CATEGORY
    return indexer.get("categories") or COMICS_CATEGORY


def search(indexer: dict, query: str, kind: str = "comic", transport: httpx.BaseTransport | None = None) -> list[Release]:
    """Search one indexer config ({name, kind, url, api_key, categories,
    book_categories}) for books or comics (`kind`)."""
    protocol = "torrent" if indexer.get("kind") == "torznab" else "usenet"
    base = indexer["url"].rstrip("/")
    # Prowlarr/Jackett give the full .../api URL; a plain Newznab host doesn't.
    url = base if base.endswith("/api") else f"{base}/api"
    params = {"t": "search", "q": query, "cat": categories(indexer, kind), "apikey": indexer.get("api_key", ""), "limit": 100}
    try:
        with httpx.Client(timeout=30, headers={"User-Agent": USER_AGENT}, follow_redirects=True, transport=transport) as http:
            response = http.get(url, params=params)
    except httpx.HTTPError as e:
        raise IndexerError(f"{indexer.get('name', base)} isn't answering.") from e
    if response.status_code in (401, 403):
        raise IndexerError(f"{indexer.get('name', base)} refused the API key.")
    if response.status_code >= 400:
        raise IndexerError(f"{indexer.get('name', base)} answered {response.status_code}.")
    return parse_feed(response.content, indexer.get("name", base), protocol)


def test(indexer: dict, transport: httpx.BaseTransport | None = None) -> str:
    """Check an indexer answers; returns a sentence for Settings."""
    kind = indexer.get("kind", "newznab")
    base = indexer["url"].rstrip("/")
    url = base if base.endswith("/api") else f"{base}/api"
    try:
        with httpx.Client(timeout=20, headers={"User-Agent": USER_AGENT}, follow_redirects=True, transport=transport) as http:
            response = http.get(url, params={"t": "caps", "apikey": indexer.get("api_key", "")})
    except httpx.HTTPError as e:
        raise IndexerError(f"Didn't answer ({e.__class__.__name__}).") from e
    if response.status_code >= 400:
        raise IndexerError(f"Answered {response.status_code}.")
    try:
        root = ET.fromstring(response.content)
    except ET.ParseError as e:
        raise IndexerError("That isn't a Newznab or Torznab API.") from e
    if root.tag == "error":
        raise IndexerError(root.get("description") or "It refused.")
    listed = {c.get("id") for c in root.iter("subcat")} | {c.get("id") for c in root.iter("category")}
    missing = [name for name, cat in (("Comics, 7030", COMICS_CATEGORY), ("Ebooks, 7020", BOOKS_CATEGORY)) if cat not in listed]
    note = f" (it doesn't list {' or '.join(missing)}: set the category it uses)" if missing else ""
    return f"Connected to a {'Torznab' if kind == 'torznab' else 'Newznab'} indexer{note}."
