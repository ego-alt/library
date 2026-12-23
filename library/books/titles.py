"""Telling whether two titles, or a title and a file's name, are the same book.
For the scanner's looser, spelling-based guess see library/matching.py."""

import re
import unicodedata
from functools import lru_cache

STOPWORDS = frozenset({"the", "a", "an", "of", "and", "in", "on", "to", "for"})
_SUFFIXES = {"jr", "sr", "ii", "iii"}
_CJK = "\u3005-\u3007\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af"
_WORD = re.compile(rf"[{_CJK}]+|[^\W_{_CJK}]+")
_IS_CJK = re.compile(rf"[{_CJK}]")
_EDITION = re.compile(r"[(\[【].*")
_SUBTITLE = re.compile(r"[:;]|, or ", re.I)


def _plain(text: str | None) -> str:
    """Lower case, without accents or apostrophes, full-width forms made ordinary."""
    text = re.sub("[\u0300-\u036f]", "", unicodedata.normalize("NFKD", text or ""))
    return re.sub("['\u2018\u2019]", "", unicodedata.normalize("NFC", text)).lower()


@lru_cache(maxsize=8192)
def words(text: str | None) -> tuple[str, ...]:
    """The words of a text. Chinese and Japanese, written without spaces, come in
    unbroken runs: "三體II" -> 三體, ii."""
    return tuple(_WORD.findall(_plain(text)))


def _telling(text: str) -> frozenset[str]:
    found = words(text)
    return frozenset(w for w in found if w not in STOPWORDS) or frozenset(found)


@lru_cache(maxsize=8192)
def _parts(title: str | None) -> tuple[frozenset[str], frozenset[str]]:
    """The words that identify a title, and its subtitle's. Neither has the edition
    ("Emma (Penguin Classics)" -> emma) or stopwords, unless there's nothing else."""
    plain = _plain(title)
    main, *subtitle = _SUBTITLE.split(_EDITION.sub("", plain), maxsplit=1)
    return _telling(main) or _telling(plain), _telling(" ".join(subtitle))


def main_title(title: str) -> str:
    """The title without its subtitle or edition, as you'd type it in a search."""
    main = _SUBTITLE.split(_EDITION.sub("", unicodedata.normalize("NFKC", title)), maxsplit=1)[0]
    return " ".join(main.split()) or title


@lru_cache(maxsize=8192)
def author_surname(author: str | None) -> str | None:
    """The first author's surname: "Ursula K. Le Guin" -> guin, "Terry
    Pratchett, Neil Gaiman" -> pratchett, catalogue-style "Judt, Tony" -> judt.
    A Chinese name is kept whole."""
    first = re.split(r"[,;&、]", author or "", maxsplit=1)[0]
    names = [w for w in words(first) if w not in _SUFFIXES]
    return names[-1] if names else None


def mentions(text: str, word: str) -> bool:
    """Whether a text has a word, which in Chinese can be anywhere in a run."""
    found = words(text)
    return word in found or bool(_IS_CJK.search(word)) and any(word in w for w in found)


def mentions_title(text: str, title: str) -> bool:
    """Whether a text, such as a file's name, has all the words of a title."""
    main, _ = _parts(title)
    return bool(main) and all(mentions(text, w) for w in main)


def same_title(a: str, b: str) -> bool:
    """The same title, give or take the edition and a subtitle only one of them has."""
    (main_a, sub_a), (main_b, sub_b) = _parts(a), _parts(b)
    return bool(main_a) and main_a == main_b and (sub_a <= sub_b or sub_b <= sub_a)


def same_author(a: str | None, b: str | None) -> bool:
    """Whether either's surname is among the other's names. An unknown author could be anyone."""
    surname_a, surname_b = author_surname(a), author_surname(b)
    return not surname_a or not surname_b or surname_a in words(b) or surname_b in words(a)


def closest(books: list[dict], title: str, author: str | None) -> dict | None:
    """The one of `books` ({title, author}) that is the book asked for, preferring one
    whose author is known, and comes first (not after a translator), then the nearest
    in subtitle and edition."""
    fits = [b for b in books if same_title(b["title"], title) and same_author(b.get("author"), author)]
    asked, surname = set(words(title)), author_surname(author)

    def distance(b: dict) -> tuple:
        theirs = author_surname(b.get("author"))
        return theirs is None, surname is not None and theirs != surname, len(asked ^ set(words(b["title"])))

    return min(fits, key=distance, default=None)
