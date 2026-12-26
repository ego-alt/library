// How many books are already on the page (the server renders the first batch).
let offset = window.initialBookCount || 0;
let isLoading = false;
let allImagesLoaded = false;
let currentFilters = {};
// View state — reading status: 'all' (newest first), 'unread', 'reading' or
// 'finished' (the last two by when you last read). The tab you pick is
// remembered (a cookie the server reads), so the page opens on it next time;
// the first time, on Reading when something's in progress, else All.
let currentView = window.initialView;
// A search looks through the whole library, whatever tab is picked; the tabs
// dim while it's on, and picking one clears it.
function shownView() { return currentFilters.q ? 'all' : currentView; }
// Mirror of every book currently displayed, in insertion order. Seeded from the
// server-rendered HTML and appended to by loadMoreImages, so the wall can be
// re-rendered (after a delete, or coming back from a book) without re-fetching.
const loadedBooks = [];
// Total books available for the current view+filter. Server seeds it on
// initial render; each /load_more response refreshes it via X-Total-Count.
// Used to cap the number of loading skeletons we render.
let totalBooks = (typeof window.totalBooks === 'number') ? window.totalBooks : null;

// "Title by Author", for alt text and labels. Falls back to the filename for
// payloads that predate title/author.
function bookLabel(book) {
    if (!book.title) return book.filename;
    return book.author ? `${book.title} by ${book.author}` : book.title;
}

function appendBookToLibrary(book) {
    $('#library').append(getBookTemplate(book));
}

function getBookTemplate(book) {
    const n = Math.floor((book.progress || 0) * 100);
    const lock = book.access_level && book.access_level !== 'standard'
        ? h('span', {class: 'book-lock', title: 'Private — only admins can see this', 'aria-label': 'Private'}, iconEl('lock'))
        : null;
    return coverCard({
        href: appUrl(`/read/${encodeURIComponent(book.filename)}`),
        label: `Read ${bookLabel(book)}`,
        title: book.title || '',
        meta: [book.author, n > 0 ? `${n}%` : (book.finished ? 'Read' : '')],
        cover: book.cover,
        extras: [lock, h('div', {class: 'book-buttons'},
            h('button', {class: 'book-button', dataset: {action: 'show-metadata', filename: book.filename}, 'aria-label': 'Details', title: 'Details'},
                iconEl('ellipsis')))],
    });
}

function nearPageBottom(thresholdPx = 100) {
    return $(window).scrollTop() + $(window).height() >= $(document).height() - thresholdPx;
}

/** On a tall screen the first batch can fit without scrolling — no scroll
 *  event fires and /load_more never runs. Keep fetching until the document is
 *  tall enough to scroll (or everything is loaded). */
function tryLoadMoreIfPageStillShort() {
    if (isLoading || allImagesLoaded) return;
    if ($(document).height() <= $(window).height() + 100) {
        loadMoreImages();
    }
}

$(window).scroll(function() {
    if (!isLoading && !allImagesLoaded && nearPageBottom()) {
        loadMoreImages();
    }
});

// Add debounce function
function debounce(func, wait) {
    let timeout;
    return function(...args) {
        clearTimeout(timeout);
        timeout = setTimeout(() => func.apply(this, args), wait);
    };
}

// Update loadMoreImages function to use filters
// When a search or view change reloads the grid, the old results stay up
// (dimmed) until the new ones arrive, instead of flashing an empty page.
let replaceOnLoad = false;
// Bumped on every reload; responses from an older search/view are ignored.
let loadGeneration = 0;

function loadMoreImages() {
    isLoading = true;
    const generation = loadGeneration;
    const replacing = replaceOnLoad;
    const skeletons = replacing ? [] : appendSkeletons(computeSkeletonCount());
    if (replacing) $('#library').addClass('is-refreshing');

    const queryParams = new URLSearchParams(currentFilters);
    queryParams.set('view', shownView());

    $.get(appUrl(`/load_more/${offset}?${queryParams.toString()}`), function(data, _status, jqXHR) {
        skeletons.forEach(el => el.remove());
        if (generation !== loadGeneration) return;  // superseded by a newer search
        if (replacing) {
            replaceOnLoad = false;
            loadedBooks.length = 0;
            $('#library').empty().removeClass('is-refreshing');
        }
        const reported = parseInt(jqXHR.getResponseHeader('X-Total-Count'), 10);
        if (!Number.isNaN(reported)) totalBooks = reported;

        if (data.length === 0) {
            allImagesLoaded = true;
            if (loadedBooks.length === 0) {
                renderEmptyState();
                $('#library').hide();
            }
        } else {
            $('#emptyState').hide();
            $('#library').show();
            data.forEach(function(book) {
                loadedBooks.push(book);
                appendBookToLibrary(book);
            });
        }
        offset += data.length;
        isLoading = false;
        requestAnimationFrame(tryLoadMoreIfPageStillShort);
    }).fail(function() {
        skeletons.forEach(el => el.remove());
        if (generation !== loadGeneration) return;
        $('#library').removeClass('is-refreshing');
        replaceOnLoad = false;
        isLoading = false;
        showToast("Couldn't load more books.", 'error', {label: 'Retry', onClick: loadMoreImages});
    });
}

const SKELETON_COUNT = 8;

function computeSkeletonCount() {
    // If we don't know the total yet (e.g. anonymous browse before first
    // /load_more response), assume a full page worth of cards.
    if (totalBooks == null) return SKELETON_COUNT;
    const displayed = document.querySelectorAll('#library .cover-card:not(.book-skeleton-wrapper)').length;
    return Math.min(SKELETON_COUNT, Math.max(0, totalBooks - displayed));
}

function appendSkeletons(count) {
    const grid = document.getElementById('library');
    if (!grid || count <= 0) return [];
    grid.style.display = '';
    const created = [];
    for (let i = 0; i < count; i++) {
        const el = document.createElement('div');
        el.className = 'cover-card book-skeleton-wrapper';
        el.innerHTML = '<div class="book-skeleton" aria-hidden="true"></div>';
        grid.appendChild(el);
        created.push(el);
    }
    return created;
}


// <== GLOBAL CLICK DELEGATION ==>
// Single dispatcher for data-action buttons. Replaces inline onclick handlers
// so user-supplied data (filenames, tags) never gets interpolated into HTML
// or JS strings.
document.addEventListener('click', (e) => {
    const trigger = e.target.closest('[data-action]');
    if (!trigger) return;
    const filename = trigger.dataset.filename;
    switch (trigger.dataset.action) {
        case 'show-metadata':  showMetadata(filename); break;
        case 'change-cover':   triggerCoverUpload(filename); break;
        case 'delete-book':    deleteBook(filename); break;
        case 'save-metadata':  saveMetadata(filename); break;
    }
});


const EMPTY_STATES = {
    unread: ["Nothing unread", "Every book here has been opened. Time for a new one?"],
    reading: ["Nothing on the go", "Books you start reading will appear here."],
    finished: ["Nothing finished yet", "Books you mark as finished will appear here."],
};

function renderEmptyState() {
    const $empty = $('#emptyState');
    const searching = Boolean(currentFilters.q);
    let [title, body] = ["Your shelves are empty", window.isAuthenticated
        ? "Add an EPUB to begin." : "Sign in to add books."];
    if (searching) {
        [title, body] = [`Nothing matches “${currentFilters.q}”`, "Try a different word, or clear the search."];
    } else if (EMPTY_STATES[currentView]) {
        [title, body] = EMPTY_STATES[currentView];
    }
    $empty.find('h3').text(title);
    $empty.find('p').text(body);
    $empty.find('.empty-action').prop('hidden', searching || currentView !== 'all' || !window.isAuthenticated);
    $empty.show();
}


// <== READING-STATUS VIEW (All / Unread / Reading / Finished) ==>
function setView(view) {
    currentView = view;
    rememberShelfView('books', currentView);
    updateViewUI();
    reloadLibrary();
}

function updateViewUI() {
    document.querySelector('.library-toolbar')?.classList.toggle('is-searching', Boolean(currentFilters.q));
    showShelfView(currentView);
}

document.querySelectorAll('.status-filter [data-view]').forEach(btn => {
    btn.addEventListener('click', () => {
        if (currentFilters.q) {
            currentFilters = {};
            clearSearch(document.getElementById('librarySearch'));
        } else if (btn.dataset.view === currentView) return;
        setView(btn.dataset.view);
    });
});

function reloadLibrary() {
    loadGeneration += 1;
    isLoading = false;
    offset = 0;
    allImagesLoaded = false;
    replaceOnLoad = loadedBooks.length > 0;
    if (!replaceOnLoad) $('#library').empty();
    $('#emptyState').hide();
    $('#library').show();
    loadMoreImages();
}

// <== COMING BACK FROM A BOOK ==>
// Leaving the library saves what was on screen (books loaded, search, scroll
// position) for this tab; returning from the reader puts it all back
// instead of starting over at the top.
const RETURN_STATE_KEY = 'libraryReturnState';
const RETURN_STATE_MAX_AGE = 30 * 60 * 1000;

window.addEventListener('pagehide', () => {
    try {
        sessionStorage.setItem(RETURN_STATE_KEY, JSON.stringify({
            t: Date.now(), books: loadedBooks, offset, allImagesLoaded, totalBooks,
            q: currentFilters.q || '', view: currentView, scrollY: window.scrollY,
        }));
    } catch { /* storage full or blocked */ }
});

function restoreReturnState() {
    let state = null;
    try {
        state = JSON.parse(sessionStorage.getItem(RETURN_STATE_KEY));
        sessionStorage.removeItem(RETURN_STATE_KEY);
    } catch { return false; }
    const fromReader = document.referrer.includes('/read/');
    if (!state || !fromReader || Date.now() - state.t > RETURN_STATE_MAX_AGE
        || !Array.isArray(state.books) || !state.books.length) return false;

    currentView = state.view;
    currentFilters = state.q ? {q: state.q} : {};
    $('#librarySearch').val(state.q);
    loadedBooks.length = 0;
    loadedBooks.push(...state.books);
    offset = state.offset;
    allImagesLoaded = state.allImagesLoaded;
    totalBooks = state.totalBooks;
    rerenderLibrary();
    updateViewUI();
    requestAnimationFrame(() => window.scrollTo(0, state.scrollY || 0));
    return true;
}

$(function() {
    if (restoreReturnState()) return;
    updateViewUI();

    // Mirror the server-rendered covers into loadedBooks (see above).
    seedLoadedBooksFromDOM();
    if (totalBooks === 0) {
        renderEmptyState();
        // Nothing to search or sort yet.
        if (currentView === 'all') $('.library-toolbar').prop('hidden', true);
    }
    requestAnimationFrame(tryLoadMoreIfPageStillShort);
});


// <== THE WALL'S MIRROR ==>
function seedLoadedBooksFromDOM() {
    document.querySelectorAll('#library .cover-card').forEach((col) => {
        const link = col.querySelector('a[href*="/read/"]');
        const img = col.querySelector('img');
        if (!link) return;  // (a cover that failed to load has no img)
        loadedBooks.push({
            filename: readFilenameFromHref(link.getAttribute('href')),
            title: col.dataset.title || '',
            author: col.dataset.author || '',
            cover: img ? img.getAttribute('src') || '' : '',
            progress: col.dataset.progress ? parseFloat(col.dataset.progress) : null,
            finished: col.dataset.finished === 'true',
            // The lock badge encodes admin-only state in the server-rendered grid.
            access_level: col.querySelector('.book-lock') ? 'restricted' : 'standard',
        });
    });
}

function rerenderLibrary() {
    $('#library').empty().show();
    $('#emptyState').hide();
    loadedBooks.forEach(appendBookToLibrary);
}

// <== SEARCH ==>
// One box: every word must match the title, author or one of your tags.
function applyFilters() {
    const q = ($('#librarySearch').val() || '').trim();
    if (q === (currentFilters.q || '')) return;   // already showing it
    currentFilters = q ? {q} : {};
    updateViewUI();
    reloadLibrary();
}

const debouncedApplyFilters = debounce(applyFilters, 250);
$('#librarySearch').on('input', debouncedApplyFilters);
// Enter searches at once rather than after the pause.
$('#librarySearch').on('keydown', (e) => { if (e.key === 'Enter') applyFilters(); });
bindSearchBox(document.getElementById('librarySearch'));


// <== FUNCTIONS FOR VIEWING AND EDITING METADATA ==>
function escapeHtml(s) {
    return String(s ?? '').replace(/[&<>"']/g, c => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
}

function generateMetadataHtml(data) {
    const isAuth = window.isAuthenticated;
    const isAdmin = (window.currentUserRole || '') === 'admin';

    // --- Header: title and author act as the panel's heading ---
    // A textarea so long titles wrap and stay readable; autoGrow sizes it.
    const titleEl = isAdmin
        ? `<textarea id="metadata-title" class="meta-title-input" rows="1"
                     placeholder="Untitled">${escapeHtml(data.title || '')}</textarea>`
        : `<h2 id="metadata-title" class="meta-title">${escapeHtml(data.title || 'Untitled')}</h2>`;

    const authorEl = isAdmin
        ? `<input type="text" id="metadata-author" class="meta-author-input"
                  value="${escapeHtml(data.author_display || data.author || '')}" placeholder="Author"
                  data-raw="${escapeHtml(data.author || '')}" data-shown="${escapeHtml(data.author_display || data.author || '')}">`
        : `<p id="metadata-author" class="meta-author">${escapeHtml(data.author_display || data.author || 'Unknown author')}</p>`;

    // --- Cover: whoever can edit the book clicks it to choose a new one ---
    const coverChange = isAdmin
        ? `<button type="button" class="meta-cover__change" aria-label="Change cover"
                   data-action="change-cover" data-filename="${escapeHtml(data.filename)}">
              <span class="meta-cover__label">${icon('camera')}<span>Change cover</span></span>
           </button>`
        : '';
    const cover = `
        <figure class="meta-cover${isAdmin ? ' meta-cover--editable' : ''}">
            <span class="cover-blank" aria-hidden="true">${escapeHtml(data.title || '')}</span>
            <img id="cover-preview-image" src="${escapeHtml(data.cover || '')}" onerror="this.hidden = true" onload="this.hidden = false"
                 alt="Cover of ${escapeHtml(data.title || 'this book')}">
            ${coverChange}
        </figure>
    `;

    // --- Admin-only access toggle ---
    const adminOnlyField = isAdmin
        ? `
            <label class="meta-field meta-checkbox-field">
                <input type="checkbox" id="metadata-admin-only"
                       ${data.access_level !== 'standard' ? 'checked' : ''}>
                <span class="meta-label">Private — only admins can see this book</span>
            </label>
          `
        : '';

    // --- Reading status (signed-in) ---
    const STATUSES = [['Unread', 'Unread'], ['In Progress', 'Reading'], ['Finished', 'Finished']];
    const statusField = isAuth
        ? `
            <div class="meta-field">
                <span class="meta-label" id="meta-status-label">Status</span>
                <div class="status-filter meta-status" role="radiogroup" aria-labelledby="meta-status-label">
                    ${STATUSES.map(([value, label]) => `
                        <button type="button" role="radio" data-status="${value}"
                                aria-checked="${(data.status || 'Unread') === value}">${label}</button>`).join('')}
                </div>
            </div>
          `
        : '';

    // --- Tags ---
    const extraField = `
            <div class="meta-field">
                <span class="meta-label">Tags</span>
                ${isAuth
                    ? `<div class="tag-input-container">
                          <div class="tags-container" id="tags-container"></div>
                          <input type="text" id="tags-input"
                                 placeholder="Add a tag" aria-label="Add a tag">
                       </div>`
                    : `<span class="meta-value">${escapeHtml((data.tags || []).join(', ') || 'No tags yet')}</span>`}
            </div>
          `;

    // --- Footer: timestamp on the left, actions on the right ---
    const created = `<span class="meta-footer-info">${data.created_at ? `Added ${escapeHtml(formatAddedDate(data.created_at))}` : ''}</span>`;

    const downloadButton = `<a class="btn btn-ghost meta-download" href="${appUrl(`/download/${encodeURIComponent(data.filename)}`)}" download
              title="Download the EPUB">${icon('download')}<span>Download</span></a>`;
    const deleteButton = isAdmin
        ? `<button type="button" class="delete-book-button btn btn-ghost danger-text"
                   data-action="delete-book" data-filename="${escapeHtml(data.filename)}">
              ${icon('trash-2')}<span>Delete</span>
           </button>`
        : '';
    const saveButton = isAuth
        ? `<button type="button" class="save-button btn btn-ghost"
                   data-action="save-metadata" data-filename="${escapeHtml(data.filename)}">Save</button>`
        : '';

    return `
        <header class="meta-header">
            ${titleEl}
            ${authorEl}
        </header>
        <section class="meta-body">
            ${cover}
            <div class="meta-fields">
                ${statusField}
                ${extraField}
                ${adminOnlyField}
            </div>
        </section>
        <footer class="meta-footer">
            ${created}
            <div class="meta-footer-actions">
                ${downloadButton}
                ${deleteButton}
                ${saveButton}
            </div>
        </footer>
    `;
}

// A cover picked in the details panel, applied on Save. Tied to the book it
// was picked for and cleared whenever the panel opens or closes, so it can
// never be saved onto a different book.
let pendingCover = null;  // {filename, file}

// "2026-05-10 13:45:53" (UTC) -> "10 May 2026" in the reader's own locale.
/** "8 Nov 2026" in the viewer's zone, from a time sent with its zone. */
function formatAddedDate(iso) {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    return d.toLocaleDateString(undefined, {day: 'numeric', month: 'short', year: 'numeric'});
}

function showMetadata(filename) {
    pendingCover = null;
    rememberFocus();
    const urlSafe = encodeURIComponent(filename);
    $.get(appUrl(`/book_metadata/${urlSafe}`), function(data) {
        $('#metadataContent').html(generateMetadataHtml(data));
        $('#metadataOverlay').css('display', 'flex').fadeIn();
        initializeTagInput(document.getElementById('tags-input'), document.getElementById('tags-container'), data.tags);
        snapshotPanel();
        focusFirstMetadataField();
    }).fail(function() {
        showToast("Couldn't open this book's details. Try again.", 'error');
    });
}

// Touch devices: focusing an input pops up the keyboard over half the sheet,
// so only focus where there's a real keyboard already.
const COARSE_POINTER = window.matchMedia('(hover: none), (pointer: coarse)').matches;

function focusFirstMetadataField() {
    // The card opens as a book, not a form: no field is entered until you
    // tap one. Keyboard focus goes inside the dialog, on its close button.
    setTimeout(() => {
        const title = document.querySelector('#metadataContent .meta-title-input');
        if (title) autoGrow(title);
        if (!COARSE_POINTER) document.querySelector('.close-metadata')?.focus({preventScroll: true});
    }, 50);
}

// Unsaved-changes guard. A snapshot of the panel's fields is taken when it
// opens; closing with different values (or a pending cover) asks first.
let _panelSnapshot = null;
function panelState() {
    return JSON.stringify({
        fields: Array.from(document.querySelectorAll('#metadataContent input, #metadataContent textarea'))
            .map(el => el.type === 'checkbox' ? el.checked : el.value),
        tags: Array.from(document.querySelectorAll('#tags-container .tag')).map(t => t.textContent),
        status: $('.meta-status [aria-checked="true"]').data('status') || null,
    });
}
function snapshotPanel() { _panelSnapshot = panelState(); refreshDirty(); }
function panelIsDirty() {
    return Boolean(pendingCover)
        || (_panelSnapshot !== null && panelState() !== _panelSnapshot);
}
// Save takes the main action's outline only once there's something to save.
function refreshDirty() {
    const save = document.querySelector('#metadataContent .save-button');
    if (!save) return;
    const dirty = panelIsDirty();
    save.classList.toggle('btn-primary', dirty);
    save.classList.toggle('btn-ghost', !dirty);
}
['input', 'change', 'click', 'keyup'].forEach(type =>
    document.getElementById('metadataContent')?.addEventListener(type, () => requestAnimationFrame(refreshDirty)));

// Close from Esc, the backdrop or ×: ask first if something would be lost.
function requestCloseMetadata() {
    if (!panelIsDirty()) return closeMetadataOverlay();
    askToDiscard(document.querySelector('#metadataContent .meta-footer'),
        {message: 'You have unsaved changes.', discard: 'Discard changes', onDiscard: closeMetadataOverlay});
}

function closeMetadataOverlay() {
    _panelSnapshot = null;
    document.querySelector('.discard-bar')?.remove();
    pendingCover = null;
    $('#metadataOverlay').fadeOut(150);
    restoreFocus();
}

// <== KEYBOARD + FOCUS ==>
// Esc closes whatever panel is open ("/" is bindSearchBox's, "U" add.js's).
document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
        if (document.querySelector('.discard-bar')) document.querySelector('.discard-bar').remove();
        else if ($('#metadataOverlay').is(':visible')) requestCloseMetadata();
        else if ($('#loginOverlay').is(':visible')) closeLoginDialog();
        return;
    }
});

// While a panel is open, Tab cycles inside it; on close, focus returns to
// whatever opened it (e.g. the cover's Details button).
let _focusBeforePanel = null;
function rememberFocus() { _focusBeforePanel = document.activeElement; }
function restoreFocus() {
    if (_focusBeforePanel && document.contains(_focusBeforePanel)) _focusBeforePanel.focus();
    _focusBeforePanel = null;
}
document.addEventListener('keydown', (e) => {
    if (e.key !== 'Tab') return;
    const panel = $('#metadataOverlay').is(':visible') ? document.querySelector('.metadata-content')
        : $('#loginOverlay').is(':visible') ? document.querySelector('.login-content') : null;
    if (!panel) return;
    const focusable = [...panel.querySelectorAll('a[href], button:not([disabled]), input, textarea, select, [tabindex]:not([tabindex="-1"])')]
        .filter(el => el.offsetParent !== null);
    if (!focusable.length) return;
    const first = focusable[0], last = focusable[focusable.length - 1];
    if (!panel.contains(document.activeElement)) {
        e.preventDefault();
        first.focus();
    } else if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
    }
});

function saveMetadata(filename) {
    // Determine if the current user is an admin.
    let isAdmin = window.currentUserRole && window.currentUserRole.toLowerCase() === 'admin';

    // For each metadata field, check if it is rendered as an input (editable) or as a span.
    const title = $('#metadata-title').is('input, textarea') ? $('#metadata-title').val() : $('#metadata-title').text().trim();
    // The author is shown as people write it ("Tony Judt"); left as shown,
    // it's saved as it was stored ("Judt, Tony").
    const authorEl = document.getElementById('metadata-author');
    let author = $('#metadata-author').is('input') ? $('#metadata-author').val() : $('#metadata-author').text().trim();
    if (authorEl && authorEl.dataset.shown !== undefined && author === authorEl.dataset.shown) author = authorEl.dataset.raw;

    const metadata = {
        title,
        author,
        tags: $('#tags-input').length ? tagValues(document.getElementById('tags-input'), document.getElementById('tags-container')) : [],
    };
    const status = $('.meta-status [aria-checked="true"]').data('status');
    if (status) metadata.status = status;

    // Access level is admin-only; the toggle only renders for admins. The
    // server ignores the field for non-admins regardless.
    if (isAdmin && $('#metadata-admin-only').length) {
        metadata.access_level = $('#metadata-admin-only').is(':checked') ? 'restricted' : 'standard';
    }

    const saveButton = $('.save-button');
    const originalText = saveButton.text();
    saveButton.text('Saving…');

    // If a new cover is selected, update it on the server first
    function updateCover() {
        if (pendingCover && pendingCover.filename === filename) {
            return sendCover(filename, pendingCover.file)
            .then(data => {
                document.getElementById('cover-preview-image').src = data.cover;
                pendingCover = null;
                updateCoverEverywhere(filename, data);
            });
        } else {
            return Promise.resolve();
        }
    }

    updateCover().then(() => {
        $.ajax({
            url: appUrl(`/book_metadata/${filename}`),
            type: 'POST',
            contentType: 'application/json',
            data: JSON.stringify(metadata),
            success: function(response) {
                invalidateTagsCache();
                saveButton.text(originalText);
                _panelSnapshot = null;
                closeMetadataOverlay();
                updateBookOnWall(filename, metadata);
                showToast('Saved');
            },
            error: function(xhr, status, error) {
                const msg = (xhr.responseJSON && xhr.responseJSON.error) || "Couldn't save your changes. Try again.";
                showToast(msg, 'error');
                saveButton.text(originalText);
            }
        });
    }).catch(error => {
        showToast(typeof error === 'string' && error ? error : "Couldn't change the cover. Try a JPG or PNG.", 'error');
        saveButton.text(originalText);
    });
}

// × closes (a click on its icon counts); so does a click on the backdrop
// itself, not on the card.
$('#metadataOverlay .close-metadata').on('click', () => requestCloseMetadata());
$('#metadataOverlay').on('click', function(e) {
    if (e.target === this) requestCloseMetadata();
});

// A book that joins or leaves the shelf on screen moves the server's list
// under us; shift the paging offset with it so the next page neither skips
// nor repeats a book.
function shiftLoaded(n) {
    offset = Math.max(0, offset + n);
    if (totalBooks != null) totalBooks = Math.max(0, totalBooks + n);
}

// After a save, the wall shows the new title, author and status at once; a
// book whose status no longer fits the tab you're on leaves it.
const VIEW_STATUS = {unread: 'Unread', reading: 'In Progress', finished: 'Finished'};
function updateBookOnWall(filename, metadata) {
    const book = loadedBooks.find(b => b.filename === filename);
    if (!book) return;
    if (metadata.title) book.title = metadata.title;
    if (metadata.author) book.author = $('#metadata-author').val() || book.author;
    if (metadata.access_level) book.access_level = metadata.access_level;
    if (metadata.status) {
        book.finished = metadata.status === 'Finished';
        if (metadata.status !== 'In Progress') book.progress = null;
        const wanted = VIEW_STATUS[shownView()];
        if (wanted && wanted !== metadata.status) {
            loadedBooks.splice(loadedBooks.indexOf(book), 1);
            shiftLoaded(-1);
        }
    }
    rerenderLibrary();
    if (!loadedBooks.length) renderEmptyState();
}

// After a cover change, swap the new (versioned) thumbnail URL into the
// book's card and into the mirror used to re-render the wall.
function updateCoverEverywhere(filename, urls) {
    const coverUrl = urls.thumb || urls.cover;
    const book = loadedBooks.find(b => b.filename === filename);
    if (book) book.cover = coverUrl;
    const readHref = appUrl(`/read/${encodeURIComponent(filename)}`);
    document.querySelectorAll(`a[href="${CSS.escape(readHref)}"]`).forEach(link => {
        const card = link.closest('.cover-card');
        if (!card) return;
        const img = card.querySelector('img');
        if (img) img.src = coverUrl;
    });
}

// Delete moves the book to the trash on the server; the toast's Undo restores
// it. No confirm dialog: the action is reversible (for TRASH_RETENTION_DAYS).
async function deleteBook(filename) {
    const button = $('.delete-book-button');
    const originalText = button.text();
    button.text('Deleting…').prop('disabled', true);

    let title = filename;
    try {
        const response = await fetch(appUrl(`/book/${encodeURIComponent(filename)}`), {
            method: 'DELETE',
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
        title = data.title || title;
    } catch (err) {
        showToast(`Couldn't delete this book: ${err.message}`, 'error');
        button.text(originalText).prop('disabled', false);
        return;
    }

    // Drop the card from the wall, and from the in-memory mirror so a later
    // re-render doesn't bring it back. Keep both for Undo.
    const index = loadedBooks.findIndex(b => b.filename === filename);
    const removed = index !== -1 ? loadedBooks.splice(index, 1)[0] : null;
    if (removed) shiftLoaded(-1);
    rerenderLibrary();
    closeMetadataOverlay();

    showToast(`Deleted “${title}”`, 'info', {
        label: 'Undo',
        onClick: () => restoreBook(filename, title, removed, index),
    });
}

async function restoreBook(filename, title, removed, index) {
    try {
        await apiFetch(`/book/${encodeURIComponent(filename)}/restore`, {method: 'POST'});
    } catch (err) {
        showToast(`Couldn't restore “${title}”. Try again.`, 'error');
        return;
    }
    if (removed) {
        loadedBooks.splice(Math.min(index, loadedBooks.length), 0, removed);
        shiftLoaded(1);
        rerenderLibrary();
    }
    showToast(`Restored “${title}”`);
}


// Status control in the details panel: a radio group of buttons.
document.addEventListener('click', (e) => {
    const btn = e.target.closest('.meta-status [data-status]');
    if (btn) setRadio(btn.parentElement, btn);
});

// <== LONG-PRESS (touch) ==>
// Covers have no hover on phones: press and hold any book to open its details.
onLongPress(document, '#library .book', (book) => {
    const link = book.querySelector('a[href*="/read/"]');
    if (!link) return false;
    showMetadata(readFilenameFromHref(link.getAttribute('href')));
});

function readFilenameFromHref(href) {
    const marker = '/read/';
    const i = (href || '').indexOf(marker);
    return i === -1 ? null : decodeURIComponent(href.slice(i + marker.length));
}

// <== FUNCTIONS FOR UPLOADING BOOKS AND COVERS ==>
// Put a newly added book at the front of the library and flash it.
function insertNewBook(book) {
    $('#emptyState').hide();
    $('.library-toolbar').prop('hidden', false);
    $('#library').show();
    loadedBooks.unshift(book);
    shiftLoaded(1);  // keep infinite scroll from re-fetching it
    rerenderLibrary();
    const link = document.querySelector(`#library a[href="${CSS.escape(appUrl(`/read/${encodeURIComponent(book.filename)}`))}"]`);
    const card = link?.closest('.cover-card');
    if (card) {
        card.classList.add('is-new');
        card.scrollIntoView({block: 'nearest', behavior: 'smooth'});
    }
}

// Function to trigger the cover upload dialog
function triggerCoverUpload(filename) {
    const input = document.getElementById('coverUploadInput');
    input.dataset.filename = filename;
    input.value = '';  // so picking the same file twice still fires change
    input.click();
}

// Function to handle uploading the new cover image
async function handleCoverUpload(files) {
    if (files.length) {
        // Held until Save; tied to the book the picker was opened for.
        const filename = document.getElementById('coverUploadInput').dataset.filename;
        pendingCover = {filename, file: files[0]};
        refreshDirty();
        let reader = new FileReader();
        reader.onload = function(e) {
            // Update the cover preview immediately with the new image
            document.getElementById('cover-preview-image').src = e.target.result;
        };
        reader.readAsDataURL(files[0]);
    }
}


// <== FUNCTIONS FOR AUTHENTICATING ==>
function showLoginDialog() {
    rememberFocus();
    $('#loginOverlay').css('display', 'flex').fadeIn();
    $('#username').focus();
}

function closeLoginDialog() {
    $('#loginOverlay').fadeOut();
    restoreFocus();
    $('#loginForm')[0].reset();
    $('#loginError').hide();
}

async function handleLogin(event) {
    event.preventDefault();

    const formData = new FormData(event.target);

    try {
        const response = await fetch(appUrl('/auth/login'), {
            method: 'POST',
            body: formData
        });
        const data = await response.json();

        if (response.ok) {
            // Sent here from a page that needs signing in: go back to it (same site only).
            const next = new URLSearchParams(location.search).get('next');
            if (next && next.startsWith('/') && !next.startsWith('//') && !next.includes('\\')) location.assign(next);
            else location.reload();
        } else {
            $('#loginError').text(data.error).show();
        }
    } catch (error) {
        console.error('Login error:', error);
        $('#loginError').text("Couldn't reach the library. Try again.").show();
    }
}

// Sent here to sign in (a page that needs it redirects with ?next=).
if (!window.isAuthenticated && new URLSearchParams(location.search).has('next') && document.getElementById('loginForm')) {
    showLoginDialog();
}

// Close dialog when clicking outside or on close button
$('.close-login').on('click', () => closeLoginDialog());
$('.login-overlay').on('click', function(e) {
    if (e.target === this) closeLoginDialog();
});

// Prevent closing when clicking inside the login content
$('.login-content').on('click', function(e) {
    e.stopPropagation();
});