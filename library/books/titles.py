"""Telling whether two titles, or a title and a file's name, are the same book.
For the scanner's looser, spelling-based guess see library/matching.py."""

import re
import unicodedata
from collections.abc import Iterable
from functools import lru_cache
from typing import NamedTuple

STOPWORDS = frozenset({"the", "a", "an", "of", "and", "in", "on", "to", "for"})
_NAME_SUFFIXES = frozenset({"jr", "sr", "ii", "iii"})
_CJK = "\u3005-\u3007\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af"
_WORD = re.compile(rf"[{_CJK}]+|[^\W_{_CJK}]+")
_IS_CJK = re.compile(rf"[{_CJK}]")
_EDITION = re.compile(r"[(\[【].*")
_SUBTITLE = re.compile(r"[:;]|, or ", re.IGNORECASE)
_BETWEEN_AUTHORS = re.compile(r"[,;&、]")
_ACCENTS = re.compile("[\u0300-\u036f]")
_APOSTROPHES = re.compile("['\u2018\u2019]")


class _TitleWords(NamedTuple):
    main: frozenset[str]
    subtitle: frozenset[str]


def _plain(text: str | None) -> str:
    """Lower case, without accents or apostrophes, full-width forms made ordinary."""
    unaccented = _ACCENTS.sub("", unicodedata.normalize("NFKD", text or ""))
    return _APOSTROPHES.sub("", unicodedata.normalize("NFC", unaccented)).lower()


@lru_cache(maxsize=8192)
def words(text: str | None) -> tuple[str, ...]:
    """The words of a text. Chinese and Japanese, written without spaces, come in
    unbroken runs: "三體II" -> 三體, ii."""
    return tuple(_WORD.findall(_plain(text)))


def _split(title: str) -> tuple[str, str]:
    """A title without its edition, and its subtitle: "Emma: A Novel (Penguin
    Classics)" -> "Emma", " A Novel "."""
    main, *subtitle = _SUBTITLE.split(_EDITION.sub("", title), maxsplit=1)
    return main, "".join(subtitle)


def _without_stopwords(text: str) -> frozenset[str]:
    """The words that tell a title apart: all of them if they're all stopwords."""
    found = frozenset(words(text))
    return found - STOPWORDS or found


@lru_cache(maxsize=8192)
def _title_words(title: str | None) -> _TitleWords:
    """The words that identify a title, and its subtitle's; the edition's only
    when there's nothing else."""
    plain = _plain(title)
    main, subtitle = _split(plain)
    return _TitleWords(_without_stopwords(main) or _without_stopwords(plain), _without_stopwords(subtitle))


def main_title(title: str) -> str:
    """The title without its subtitle or edition, as you'd type it in a search."""
    main, _ = _split(unicodedata.normalize("NFKC", title))
    return " ".join(main.split()) or title


@lru_cache(maxsize=8192)
def author_surname(author: str | None) -> str | None:
    """The first author's surname: "Ursula K. Le Guin" -> guin, "Terry
    Pratchett, Neil Gaiman" -> pratchett, catalogue-style "Judt, Tony" -> judt.
    A Chinese name is kept whole."""
    first = _BETWEEN_AUTHORS.split(author or "", maxsplit=1)[0]
    names = [w for w in words(first) if w not in _NAME_SUFFIXES]
    return names[-1] if names else None


def mentions(text: str, word: str) -> bool:
    """Whether a text has a word, which in Chinese can be anywhere in a run."""
    found = words(text)
    if _IS_CJK.search(word):
        return any(word in run for run in found)
    return word in found


def mentions_title(text: str, title: str) -> bool:
    """Whether a text, such as a file's name, has all the words of a title."""
    main = _title_words(title).main
    return bool(main) and all(mentions(text, word) for word in main)


def same_title(a: str | None, b: str | None) -> bool:
    """The same title, give or take the edition and a subtitle only one of them has."""
    ours, theirs = _title_words(a), _title_words(b)
    if not ours.main or ours.main != theirs.main:
        return False
    return ours.subtitle <= theirs.subtitle or theirs.subtitle <= ours.subtitle


def same_author(a: str | None, b: str | None) -> bool:
    """Whether either's surname is among the other's names. An unknown author could be anyone."""
    surname_a, surname_b = author_surname(a), author_surname(b)
    if not surname_a or not surname_b:
        return True
    return surname_a in words(b) or surname_b in words(a)


def closest(books: Iterable[dict], title: str, author: str | None) -> dict | None:
    """The one of `books` ({title, author}) that is the book asked for, preferring one
    whose author is known, and comes first (not after a translator), then the nearest
    in subtitle and edition."""
    wanted, surname = set(words(title)), author_surname(author)

    def distance(book: dict) -> tuple[bool, bool, int]:
        theirs = author_surname(book.get("author"))
        other_author_first = surname is not None and theirs != surname
        return theirs is None, other_author_first, len(wanted.symmetric_difference(words(book["title"])))

    fits = (b for b in books if same_title(b["title"], title) and same_author(b.get("author"), author))
    return min(fits, key=distance, default=None)
