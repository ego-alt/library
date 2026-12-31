# Shelves

A personal EPUB and comics library and reader for the home stack: covers on a warmly lit gallery wall, and a calm, book-like page for reading.

![Shelves](images/shelves-2026-10.png)

![The reader, with a footnote open](images/reader-2026-10.png)

![On a phone: the library by day and night, a footnote, and a chapter opening](images/phone-2026-10.png)

## What it does

- **The gallery** opens on what you're reading; search and filter by title, author, genre, tag and *Unread*, *Reading*, *Finished*.
- **The reader**: scroll or two-page spreads, four themes, settings under `Aa`. Footnotes open beside their marker. Vertical text (直排) for Chinese and Japanese books.
- **Ask**: select text and press A to ask the stack's model about it.
- **Read aloud** with the device's own voices, in English, Mandarin or Cantonese; `L` starts and pauses.
- **Your place** syncs across devices; the last 12 books stay readable offline. `?` lists the shortcuts.
- **Comics** (`/comics/`): matched to their issue and written as CBZs with ComicInfo and MetronInfo, under `<Publisher>/<Series (Year)>/<Series> #001 (Year).cbz`, pages converted to WebP in the background. One page, spreads or scroll; right to left for manga.
- **Adding**: + or drop a file, checked on a card first. Deletes wait 30 days in the trash.

**Getting books and comics** (admins): "Get" under search results asks Open Library or ComicVine/Metron. Wanted books and issues are searched for every few hours on Newznab and Torznab indexers, and the best release goes to SABnzbd or qBittorrent. Books need an EPUB matching title and author; comics are matched on series, number and year. `/downloads` shows progress and what needs you; `/settings` holds the indexers, clients and rules. One background worker does it all, in one gunicorn process (a file lock picks it).

## Run it

```sh
uv sync
cp .env.example .env                                  # set SECRET_KEY and BOOK_DIR
uv run flask db upgrade
uv run flask create-user <username> <password> --role admin
uv run flask run --port 8002
```

Tests: `uv run pytest` and `uvx ruff check .`

| Variable | Does |
|---|---|
| `SECRET_KEY` | Signs sessions (required) |
| `BOOK_DIR` | Where the EPUBs live (must exist) |
| `COMIC_DIR` | Where comics live (default `instance/comics`) |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | Turn on Ask |
| `TRASH_RETENTION_DAYS` | Default 30 |
| `COMICVINE_API_KEY`, `METRON_USERNAME`, `METRON_PASSWORD` | Metadata, if not set in the app |

Commands: `import-books --directory <path>`, `create-user`, `refresh-cover-paths`, `purge-trash [--days 30]`, `backup-db --to <path> [--keep N]`, each as `uv run flask <command>`. `instance/thumbs/`, `instance/cache/` and `BOOK_DIR/.incoming/` can be deleted safely.

Served at `/library/` behind the [dashboard](../dashboard)'s nginx (`AUTH_PROXY_HEADER=X-Forwarded-User`, `APPLICATION_ROOT=/library`; leave both unset to run alone). Commits to `master` that pass CI deploy to the Pi; migrations run when the container starts.
