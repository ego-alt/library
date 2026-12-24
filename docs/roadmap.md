# Library roadmap

What's left to do.

- **The comic reader's settings like the book reader's**: the same top bar and `Aa` sheet, holding Pages, Fit, Direction and Theme.
- **Cascade deletes on `book_tags`.** Databases from before May 2026 lack `ON DELETE CASCADE` there, which needs a hand-written migration. Harmless today: purging a book clears its tags itself.
