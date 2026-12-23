"""Which titles are the same book: the rules behind what you own, what you asked
for and which release is right."""

import pytest

from library.books.titles import (
    author_surname,
    closest,
    main_title,
    mentions_title,
    same_author,
    same_title,
    words,
)


@pytest.mark.parametrize("a, b, same", [
    ("The Hobbit", "Hobbit", True),
    ("The Hobbit", "The Hobbit, or There and Back Again", True),
    ("Pride and Prejudice", "Pride and Prejudice (Penguin Classics)", True),
    ("Emma", "Emma (Penguin Classics Deluxe Edition)", True),
    ("Sapiens", "Sapiens: A Brief History of Humankind", True),
    ("Cien años de soledad", "Cien anos de soledad", True),
    ("Why We Can't Wait", "Why We Can’t Wait", True),
    ("三體", "三體", True),
    ("三體", "三體（典藏版）", True),
    ("三體", "三體II：黑暗森林", False),
    ("三體", "球狀閃電", False),
    ("Foundation", "Foundation and Empire", False),
    ("Foundation", "Second Foundation", False),
    ("Dune", "Dune Messiah", False),
    ("Harry Potter and the Goblet of Fire", "Harry Potter and the Half-Blood Prince", False),
    ("Star Wars: Heir to the Empire", "Star Wars: Dark Force Rising", False),
    ("???", "!!!", False),
])
def test_same_title(a, b, same):
    assert same_title(a, b) is same and same_title(b, a) is same


@pytest.mark.parametrize("a, b, same", [
    ("Judt, Tony", "Tony Judt", True),
    ("Liu Cixin", "Cixin Liu", True),
    ("Garcia Marquez", "Gabriel García Márquez", True),
    ("Martin Luther King Jr.", "Martin Luther King", True),
    ("Neil Gaiman", "Terry Pratchett, Neil Gaiman", True),
    ("劉慈欣", "劉慈欣", True),
    ("Jane Austen", None, True),
    ("Jane Austen", "Jane Addams", False),
    ("劉慈欣", "余華", False),
])
def test_same_author(a, b, same):
    assert same_author(a, b) is same and same_author(b, a) is same


def test_surname():
    assert author_surname("Ursula K. Le Guin") == "guin"
    assert author_surname("Terry Pratchett, Neil Gaiman") == "pratchett"
    assert author_surname("Judt, Tony") == "judt"
    assert author_surname("Martin Luther King Jr.") == "king"
    assert author_surname("劉慈欣") == "劉慈欣"
    assert author_surname("") is None


def test_words_and_the_title_to_search_for():
    assert words("三體II：黑暗森林") == ("三體", "ii", "黑暗森林")
    assert main_title("三體II：黑暗森林") == "三體II"
    assert main_title("Emma (Penguin Classics)") == "Emma"


def test_a_files_name_mentions_a_title():
    assert mentions_title("劉慈欣三體全集.epub", "三體")
    assert mentions_title("Frank Herbert - Dune (1965) epub", "Dune")
    assert not mentions_title("Some Unrelated Thriller - John Smith epub", "三體")
    assert not mentions_title("Anything at all", "???")


def test_closest_is_the_book_asked_for_or_nothing():
    def book(title, author="Frank Herbert"):
        return {"title": title, "author": author}

    dune, messiah, nameless = book("Dune"), book("Dune Messiah"), book("Dune", None)
    assert closest([messiah, nameless, dune], "Dune", "Herbert, Frank") is dune
    assert closest([nameless], "Dune", "Frank Herbert") is nameless
    assert closest([messiah, book("Dune Encyclopedia")], "Dune", "Frank Herbert") is None
    assert closest([dune], "Dune", "Susanna Clarke") is None
    assert closest([dune], "Dune: the first novel", "") is dune
    translated = book("Solitude", "Gregory Rabassa, Gabriel García Márquez")
    original = book("Solitude (Vintage)", "Gabriel García Márquez")
    assert closest([translated, original], "Solitude", "Garcia Marquez") is original
