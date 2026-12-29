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

from ..http import http_client, newznab_url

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
        return {
            "title": self.title,
            "size": self.size,
            "indexer": self.indexer,
            "protocol": self.protocol,
            "published": self.published,
            "seeders": self.seeders,
            "score": round(self.score, 2),
            "note": self.note,
        }


def _attrs(item: ET.Element) -> dict:
    attrs = {}
    for ns in _ATTR_NAMESPACES:
        for attr in item.findall(f"{{{ns}}}attr"):
            attrs[attr.get("name")] = attr.get("value")
    return attrs


def _refusal(indexer: str, error: ET.Element) -> str:
    """An API's <error> as a sentence; codes 100 to 102 are about the key."""
    if error.get("code") in ("100", "101", "102"):
        return f"{indexer} refused the API key."
    return f"{indexer}: {error.get('description') or error.get('code')}"


def parse_feed(xml: bytes | str, indexer: str, protocol: str) -> list[Release]:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        raise IndexerError(f"{indexer} answered something that isn't a feed.") from e
    if root.tag == "error":
        raise IndexerError(_refusal(indexer, root))
    releases = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        enclosure = item.find("enclosure")
        url = (enclosure.get("url") if enclosure is not None else None) or item.findtext("link")
        if not title or not url:
            continue
        attrs = _attrs(item)
        size = (
            attrs.get("size") or (enclosure.get("length") if enclosure is not None else None) or item.findtext("size")
        )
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


def _ask(indexer: dict, transport: httpx.BaseTransport | None, timeout: float, **params) -> httpx.Response:
    with http_client(transport, timeout=timeout, follow_redirects=True) as http:
        return http.get(newznab_url(indexer["url"]), params={**params, "apikey": indexer.get("api_key", "")})


def search(
    indexer: dict, query: str, kind: str = "comic", transport: httpx.BaseTransport | None = None
) -> list[Release]:
    """Search one indexer config ({name, kind, url, api_key, categories,
    book_categories}) for books or comics (`kind`)."""
    protocol = "torrent" if indexer.get("kind") == "torznab" else "usenet"
    name = indexer.get("name", indexer["url"].rstrip("/"))
    try:
        response = _ask(indexer, transport, 30, t="search", q=query, cat=categories(indexer, kind), limit=100)
    except httpx.HTTPError as e:
        raise IndexerError(f"{name} isn't answering.") from e
    if response.status_code in (401, 403):
        raise IndexerError(f"{name} refused the API key.")
    if response.status_code >= 400:
        raise IndexerError(f"{name} answered {response.status_code}.")
    return parse_feed(response.content, name, protocol)


def _listed(caps: ET.Element, standard: str, name: str) -> str:
    """The category an indexer keeps something under: the standard number, or
    the one it gave that name."""
    found = [c for tag in ("subcat", "category") for c in caps.iter(tag)]
    if any(c.get("id") == standard for c in found):
        return standard
    return next((c.get("id") for c in found if name in (c.get("name") or "").lower().replace("-", "")), "")


def check(indexer: dict, transport: httpx.BaseTransport | None = None) -> dict:
    """Ask an indexer about itself, for Settings: its name and its categories
    for comics and books, then one search, which is what needs the key."""
    try:
        response = _ask(indexer, transport, 20, t="caps")
    except httpx.HTTPError as e:
        raise IndexerError("It isn't answering. Check the address.") from e
    if response.status_code in (401, 403):
        raise IndexerError("It refused the API key.")
    if response.status_code >= 400:
        raise IndexerError(f"It answered {response.status_code}.")
    try:
        caps = ET.fromstring(response.content)
    except ET.ParseError as e:
        raise IndexerError("That address isn't an indexer's API.") from e
    if caps.tag == "error":
        raise IndexerError(_refusal("It", caps))
    server = caps.find("server")
    about = {
        "name": (server.get("title") or "").strip() if server is not None else "",
        "categories": _listed(caps, COMICS_CATEGORY, "comic"),
        "book_categories": _listed(caps, BOOKS_CATEGORY, "ebook"),
    }
    search(
        {**{k: v for k, v in about.items() if v}, **{k: v for k, v in indexer.items() if v}, "name": "It"},
        "the",
        "comic" if about["categories"] else "book",
        transport,
    )
    if not (about["categories"] or about["book_categories"]):
        about["message"] = "It lists neither comics nor books."
    return about
