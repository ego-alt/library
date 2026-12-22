"""Small helpers shared across the library."""


def rotate_list(items: list, n: int) -> list:
    if n == 0:
        return items
    return items[-n:] + items[:-n]


def display_author(author: str | None) -> str:
    """How an author name is shown. Catalogue-style "Judt, Tony" reads as
    "Tony Judt"; anything that isn't a single "Last, First" pair (several
    authors, "Jr.", organisations) is left as stored. Empty -> "Unknown author"."""
    name = " ".join((author or "").split())
    if not name or name.lower() in ("unknown author", "unknown"):
        return "Unknown author"
    if name.count(",") == 1 and "&" not in name and " and " not in name.lower():
        last, first = (part.strip() for part in name.split(","))
        suffixes = {"jr", "jr.", "sr", "sr.", "ii", "iii", "iv"}
        if last and first and first.lower() not in suffixes and len(first.split()) <= 3:
            return f"{first} {last}"
    return name


def book_progress(
    chapter_sizes: list[int], chapter_index: int, position: float
) -> float:
    """Whole-book progress in [0, 1] from a (chapter, fraction-through-chapter)
    bookmark, weighting each chapter by its size."""
    total = sum(chapter_sizes)
    if total <= 0 or not chapter_sizes:
        return 0.0
    idx = max(0, min(chapter_index or 0, len(chapter_sizes) - 1))
    pos = max(0.0, min(position or 0.0, 1.0))
    done = sum(chapter_sizes[:idx]) + pos * chapter_sizes[idx]
    return max(0.0, min(done / total, 1.0))
