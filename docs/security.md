# Security audit: the download pipeline

Audit of how this app fetches, stores and serves books and comics downloaded
from the web (usenet indexers, torrent indexers, manual uploads), and what a
malicious file can reach. Scope: the `library` package, the Dockerfile and
docker-compose.yml, as of 2026-12-30.

## How the pipeline works

1. **Search** — `downloads/indexers.py` sends GET requests to configured
   Newznab/Torznab indexers with the indexer's `apikey` in the query string,
   and parses the feed with stdlib `xml.etree.ElementTree`.
2. **Grab** — `downloads/pipeline.py:grab` hands the release URL to SABnzbd or
   qBittorrent (`downloads/clients.py`). These separate services fetch the
   actual files; **the app never fetches a release's bytes itself**.
3. **Import** — finished files land in a shared folder (bind-mounted into the
   container). A worker thread inside the gunicorn process polls the clients
   (`downloads/jobs.py`, one worker per process, serialised with an `fcntl`
   lock), and on completion `pipeline.finish` picks the best `.epub`
   (`books/getting.py:_best_epub` — the largest one) and shelves it via
   `add_epub` → `read_epub` (ebooklib) → `shelving` into `BOOK_DIR`.
4. **Serve** — the reader streams chapter HTML through
   `epub/chapters.py:process_chapter_content`; covers and arbitrary files
   inside the zip are served by `routes/index.py` (`/cover/`) and
   `routes/reader.py` (`/book_asset/`).

## Findings

### 1. Fetching — sound delegation, plaintext credentials

Delegating the fetch to SABnzbd/qBittorrent keeps the risky protocol
implementations out of this process. The exposure this app owns:

- Indexer keys, the SABnzbd API key and the qBittorrent username/password are
  stored **in plaintext** in the sqlite `Setting` table (`instance/`).
  `settings.for_browser()` masks them and `put_settings` keeps masked values
  (`routes/settings.py:_merge_secret`), but nothing protects the file on disk.
- Release URLs — which can embed the indexer's key — are stored unencrypted in
  `Download.url` and in the on-disk `releases:{token}` cache. `Release.public()`
  correctly strips the URL before it reaches the browser.
- Indexer feed responses are parsed with stdlib `ElementTree`, which expands
  internal entities (billion-laughs style DoS; a hostile or compromised
  indexer can burn the worker).

**Recommendations.** Treat `instance/` as sensitive (permissions, backups).
Parse feeds with `defusedxml` or a parser with entity resolution off. Never
log full release URLs.

### 2. Isolation — none

All parsing of untrusted files happens **in-process, inside the web server**:

- ebooklib, lxml (`epub/package.py` parses `container.xml` and the OPF with
  lxml's default parser), BeautifulSoup and stdlib `zipfile` run in gunicorn
  workers; the download worker is a thread in the same process
  (`DOWNLOADS_WORKER` defaults to `1`).
- Covers and comic pages go through Pillow and `bsdtar` the same way
  (`images.py`, `comics/archive.py`). The `bsdtar` call is well-formed — list
  arguments, no shell, 300 s timeout — but it still runs as the app user.

A memory-corruption bug in libxml2 or Pillow is therefore code execution in
the app container, with the app's credentials, its database and its network
access.

**Recommendations.** Move parsing into a separate process or container (the
worker thread is the natural place — give it its own service with no database
and no egress, or run it under bubblewrap/nsjail). At minimum, run it as
non-root (see below) so a parser exploit does not own the whole container.

### 3. Privileges — root, writable mounts, no caps

- `Dockerfile` has no `USER` directive: **the app runs as root**.
- `docker-compose.yml` bind-mounts `BOOK_DIR` read-write, publishes
  `8002:5001` on the host (bypassing the nginx proxy that injects the internal
  auth secret), and sets no `cap_drop`, no `no-new-privileges`, no read-only
  root filesystem.

A parser exploit or an RCE in any dependency is root inside the container,
with write access to the whole book library and to `instance/` (the database,
the cache, the secrets).

**Recommendations.** Add a non-root `USER` to the Dockerfile. In compose:
`cap_drop: [ALL]`, `security_opt: [no-new-privileges:true]`, drop the
published port (nginx already reaches the app on the compose network), and
consider `read_only: true` with a tmpfs for `/tmp`.

### 4. Network access — no egress limits, and the browser does the fetching

- The container has unrestricted outbound access; nothing limits it to the
  configured indexers, clients, Open Library, ComicVine/Metron or llm-caller.
  Egress filtering (a compose network policy or host firewall rule) would
  contain a compromised worker.
- The **server** never fetches URLs referenced inside an EPUB — good. But the
  **browser** does: `process_chapter_content` rewrites anchors and rewrites
  `img`/`image`/`svg` sources only when the path is in the OPF manifest.
  Remote image URLs, `on*` event handlers, `<iframe>`, `<object>` and
  `<style>` pass through untouched, and `static/js/reader.js:1038` injects the
  result with `innerHTML`. `<script>` tags do not execute via `innerHTML`, but
  `<img src=x onerror=…>` and `<iframe srcdoc=…>` do: **a malicious EPUB can
  run JavaScript in the app's origin** — session theft, and admin actions
  against the same-origin APIs.
- `/book_asset/<file>/<path>` serves **any member of the zip** with a guessed
  mimetype, same-origin, cached a year (`public=True`). An `.html` or `.svg`
  member navigated to directly executes in the origin. `/cover/` can likewise
  serve an attacker's SVG (`images.py:image_mimetype` returns
  `image/svg+xml`).
- There is **no CSP, no `X-Content-Type-Options`, no `X-Frame-Options`**
  anywhere in the app (checked across `library/`).
- XML hardening: `epub/package.py` uses lxml's default parser and
  `comics/archive.py`/`indexers.py` use stdlib `ElementTree`, with no
  `defusedxml` and no `resolve_entities=False`. External-entity *network*
  fetches are blocked by both defaults, but entity-expansion DoS is not.

**Recommendations.** Sanitise chapter HTML on the way out (drop `script`,
`iframe`, `object`, `style`, all `on*` attributes, and any URL not in the
manifest — a small allowlist pass over the BeautifulSoup tree in
`process_chapter_content` is enough), or serve chapters from a sandboxed
origin. Add a strict `Content-Security-Policy` (at least
`default-src 'none'` for `/book_asset/` and `/cover/`, `frame-ancestors
'none'` app-wide) and `X-Content-Type-Options: nosniff` in `after_request`.
Serve SVG/HTML assets as `Content-Disposition: attachment`. Use `defusedxml`
for the three parse sites.

### 5. Validation — release scoring is good, file-level limits are missing

What exists:

- Release selection rejects wrong formats, audiobooks, collections, oversized
  releases (`max_size_mb` 600 / `book_max_size_mb` 100), zero-seeder torrents
  and rejected words, and scores title/author mentions
  (`downloads/indexers.py:objection`, `books/getting.py`).
- Import requires the file to open with ebooklib and to have a TOC
  (`books/files.py:read_epub`). Comic zip extraction checks `realpath`
  containment against the destination (`comics/archive.py:_unpack`), and
  staged comic imports do the same (`downloads/staging.py`).
- Uploads are id-named (`uuid4`) and swept after 24 h (`routes/upload.py`).

What is missing:

- **No size limit at import.** `book_max_size_mb` is only applied to indexer
  listings (`books/getting.py:55`); `add_epub` accepts any size, so manual
  uploads and files that finished downloading bypass the cap entirely.
- **No zip-bomb protection.** Every `z.read(name)` is unbounded:
  `epub/structure.py` reads *every* `.css` in the archive fully,
  `epub/style.py` reads *every* `.css` and `.html` fully, and
  `spine_chapter_sizes` trusts the archive's *declared* `file_size`. A few
  megabytes of zip can expand to gigabytes and OOM the worker. Comic unpacking
  has no entry-count or total-size cap either (disk exhaustion).
- **No `MAX_CONTENT_LENGTH`** anywhere: `/upload_book` (open to *any signed-in
  user*, not admin-only) accepts arbitrarily large request bodies.
- `_best_epub` takes the largest `.epub` in the client's finished folder, so a
  torrent carrying a decoy larger than the real book wins the pick (content
  trust rather than a code flaw, but worth knowing).

**Recommendations.** Enforce `book_max_size_mb` (and a comic equivalent) in
`add_epub`/import. Cap decompressed sizes: skip or reject members beyond a
threshold, and check compression ratio before `z.read`. Set
`MAX_CONTENT_LENGTH` on the app. Consider restricting `/upload_book` to
admins, or keeping it but relying on the review panel.

### Auth on the exposed port — fails open

`proxy_auth.from_the_proxy()` (`library/proxy_auth.py:25`) believes
`X-Forwarded-User` **whenever `INTERNAL_AUTH_SECRET` is unset** — and
`.env.example` never mentions the secret. Combined with the published `8002`
port (bypassing the nginx proxy that does send the secret), an unset secret
means anyone who can reach the port can sign in as any existing user —
including an admin. This is the highest-impact finding for the deployed stack.

**Recommendations.** Set `INTERNAL_AUTH_SECRET` in the environment (and add
it to `.env.example`), invert the default to fail closed, and stop publishing
the app port. Note also there are no CSRF tokens anywhere; the SameSite
cookie default is the only mitigation for the JSON POST APIs.

## What is already sound

- The app never fetches downloaded files itself; indexers and clients do, in
  separate services.
- Release URLs stay server-side (`public()` strips them; grab happens via a
  cache token, `downloads/routes.py`).
- Zip-slip containment in comic unpacking and staged imports.
- `bsdtar` invoked with list arguments, no shell, with a timeout.
- `escapeHtml` for metadata in the panel (`static/js/main.js`).
- Admin-only gates on the download and settings APIs
  (`json_admin_required`); trash-with-undo instead of hard deletes; a loud
  warning when `SECRET_KEY` is random.

## Recommendations, in order

1. Set `INTERNAL_AUTH_SECRET`, fail closed in `from_the_proxy`, unpublish
   port 8002.
2. Sanitise chapter HTML in `process_chapter_content` and add CSP +
   `nosniff` headers; serve HTML/SVG assets as attachments.
3. Run the container as non-root; drop capabilities; `no-new-privileges`.
4. Cap decompressed sizes and set `MAX_CONTENT_LENGTH`; enforce
   `book_max_size_mb` at import.
5. Harden XML parsing (`defusedxml` or entity-off parsers) at the three
   parse sites.
6. Move parsing out of the web process (separate service or sandbox).
7. Egress filtering for the container.