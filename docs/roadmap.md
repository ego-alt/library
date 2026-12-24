# Library roadmap

What's left to do.

- **The comic reader's settings like the book reader's**: the same top bar and `Aa` sheet, holding Pages, Fit, Direction and Theme.
- **Cascade deletes on `book_tags`.** Databases from before May 2026 lack `ON DELETE CASCADE` there, which needs a hand-written migration. Harmless today: purging a book clears its tags itself.
- **Vertical text on an iPhone** hasn't been checked. Safari is where it's most likely to differ (negative `scrollLeft`, line measuring, `text-combine-upright`).
- **Two-page spreads for vertical text** on a laptop, if single pages turn out not to be enough.
