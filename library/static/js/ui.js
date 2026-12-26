// Small helpers every page shares (see _layout.html): toasts, a JSON fetch,
// building elements, busy buttons and friendly sizes, times and dates.

// Toasts: non-blocking notices that slide in bottom-right and dismiss themselves.
function showToast(message, type = 'info', action = null, {sticky = false} = {}) {
    const container = document.getElementById('toastContainer');
    if (!container) {
        // Fallback if toast container isn't on this page (e.g. reader.html)
        console.warn('showToast called without #toastContainer:', message);
        return;
    }
    const toast = document.createElement('div');
    toast.className = `notice notice--${type}`;
    toast.setAttribute('role', type === 'error' ? 'alert' : 'status');
    const text = document.createElement('span');
    text.textContent = message;
    toast.appendChild(text);
    // Optional action, e.g. {label: 'Undo', onClick() {...}}. Toasts with an
    // action stay up longer so there's time to use it.
    if (action) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'notice__action';
        btn.textContent = action.label;
        btn.addEventListener('click', (e) => {
            e.stopPropagation();
            dismissToast(toast);
            action.onClick();
        });
        toast.appendChild(btn);
    }
    toast.addEventListener('click', () => dismissToast(toast));
    container.appendChild(toast);
    // Force a reflow so the entrance transition fires
    requestAnimationFrame(() => toast.classList.add('notice--shown'));
    if (!sticky) setTimeout(() => dismissToast(toast), action ? 10000 : type === 'error' ? 6000 : 4000);
    return toast;
}

function dismissToast(toast) {
    if (!toast.parentNode) return;
    toast.classList.remove('notice--shown');
    toast.addEventListener(
        'transitionend',
        () => { if (toast.parentNode) toast.remove(); },
        { once: true },
    );
}

/** fetch() for this app's JSON API: sends JSON (or a FormData), and throws
 * the server's {error} message on a non-OK reply. */
async function apiFetch(path, {method = 'GET', body, form} = {}) {
    const options = {method, headers: {Accept: 'application/json'}};
    if (form) {
        options.body = form;
    } else if (body !== undefined) {
        options.headers['Content-Type'] = 'application/json';
        options.body = JSON.stringify(body);
    }
    let response;
    try {
        response = await fetch(appUrl(path), options);
    } catch (e) {
        throw Object.assign(new Error("Couldn't reach the library. Check your connection and try again."), {status: 0});
    }
    let data = {};
    try { data = await response.json(); } catch (e) { /* empty answer */ }
    if (!response.ok) {
        const error = new Error(data.error || failureMessage(response.status));
        error.status = response.status;
        throw error;
    }
    return data;
}

/** What a failed request means, when the answer didn't say (nginx, not the
 * library, answered: too big, timed out, or the library is down). */
function failureMessage(status) {
    if (status === 413) return 'That file is too big to upload.';
    if (status === 504) return 'The library took too long to answer. Try again.';
    if (status === 502 || status === 503) return "The library isn't answering right now. Try again in a minute.";
    return `Something went wrong (error ${status}). Try again.`;
}

function h(tag, attrs = {}, ...children) {
    const el = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
        if (value === null || value === undefined || value === false) continue;
        if (key === 'class') el.className = value;
        else if (key === 'dataset') Object.assign(el.dataset, value);
        else if (key.startsWith('on')) el.addEventListener(key.slice(2), value);
        else el.setAttribute(key, value === true ? '' : value);
    }
    for (const child of children.flat()) {
        if (child === null || child === undefined || child === false) continue;
        el.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return el;
}

function formatSize(bytes) {
    if (!bytes) return '';
    if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
    const mb = bytes / 1024 / 1024;
    return mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB` : `${mb >= 10 ? Math.round(mb) : mb.toFixed(1)} MB`;
}

/** "just now", "5 minutes ago", "2 hours ago" within a day; after that the
 * date, as everywhere else ("19 Aug"). */
function timeAgo(iso) {
    if (!iso) return '';
    const seconds = (Date.now() - new Date(iso).getTime()) / 1000;
    if (seconds < 60) return 'just now';
    const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'} ago`;
    if (seconds < 3600) return plural(Math.round(seconds / 60), 'minute');
    if (seconds < 86400) return plural(Math.round(seconds / 3600), 'hour');
    return formatDate(new Date(iso).toISOString());
}

/** Empties a search box, as an input event, so whatever listens to it hears. */
function clearSearch(input) {
    input.value = '';
    input.dispatchEvent(new Event('input'));
}

/** A shelf's search box: "/" jumps to it, Enter puts a phone's keyboard away
 * so the results show, Esc clears it. On a phone it's a circle in the corner
 * that opens into the box, above the keyboard, until it's closed or left empty. */
function bindSearchBox(input) {
    if (!input) return;
    const toolbar = input.closest('.library-toolbar');
    const open = () => {
        toolbar.classList.add('is-open');
        input.focus();
    };
    const close = () => {
        toolbar.classList.remove('is-open', 'is-searching');
        if (input.value) clearSearch(input);
        input.blur();
    };
    document.getElementById('shelfSearch').addEventListener('click', open);
    const cross = document.getElementById('shelfSearchClose');
    cross.addEventListener('mousedown', (e) => e.preventDefault());   // or leaving the box moves it before the click
    cross.addEventListener('click', close);
    input.addEventListener('focus', () => toolbar.classList.add('is-open'));
    const closeIfDone = () => { if (!input.value && document.activeElement !== input) toolbar.classList.remove('is-open'); };
    input.addEventListener('blur', closeIfDone);
    input.addEventListener('input', closeIfDone);
    const view = window.visualViewport;
    const aboveKeyboard = () => toolbar.style.setProperty('--keyboard', `${view.scale > 1 ? 0 : Math.max(0, window.innerHeight - view.height - view.offsetTop)}px`);
    view?.addEventListener('resize', aboveKeyboard);
    view?.addEventListener('scroll', aboveKeyboard);
    document.addEventListener('keydown', (e) => {
        if (e.key !== '/' || e.metaKey || e.ctrlKey || e.altKey) return;
        if (e.target.closest && e.target.closest('input, textarea, select, [contenteditable]')) return;
        if ([...document.querySelectorAll('.metadata-overlay, .login-overlay')].some(el => getComputedStyle(el).display !== 'none')) return;
        e.preventDefault();
        open();
    });
    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
            input.blur();
        } else if (e.key === 'Escape') {
            if (input.value) e.stopPropagation();
            close();
        }
    });
    bindShelfFilter(document.getElementById('shelfFilter'));
}

/** On a phone the bar's title drops the tabs down under it, until one is
 * picked or something else is tapped. */
function bindShelfFilter(title) {
    if (!title) return;
    const views = document.getElementById('shelfViews');
    const show = (on) => {
        title.setAttribute('aria-expanded', String(on));
        views.classList.toggle('is-open', on);
    };
    title.addEventListener('click', () => show(title.getAttribute('aria-expanded') !== 'true'));
    views.addEventListener('click', () => show(false));
    document.addEventListener('click', (e) => {
        if (!views.classList.contains('is-open') || title.contains(e.target) || views.contains(e.target)) return;
        e.preventDefault();   // it only closes the tabs, whatever is under it
        e.stopPropagation();
        show(false);
    }, true);
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') show(false); });
    window.addEventListener('scroll', () => show(false), {passive: true});
}

/** Marks a shelf's chosen tab, and names it in a phone's bar. */
function showShelfView(view) {
    const tab = document.querySelector(`.library-toolbar [data-view="${view}"]`);
    if (!tab) return;
    setRadio(tab.parentElement, tab);
    const title = document.getElementById('shelfFilter');
    if (title) title.textContent = tab.textContent;
}

/** Asks before a card with unsaved changes closes: a bar in its footer with
 * Keep editing and a quiet red discard, which stand in for the footer's own
 * buttons while it's up. */
function askToDiscard(footer, {message, discard, onDiscard}) {
    if (footer.querySelector('.discard-bar')) return;   // already asking
    const keep = h('button', {type: 'button', class: 'btn btn-secondary', onclick: () => bar.remove()}, 'Keep editing');
    const bar = h('div', {class: 'discard-bar', role: 'alertdialog', 'aria-label': 'Unsaved changes'},
        h('span', {}, message), keep,
        h('button', {type: 'button', class: 'btn btn-ghost danger-text', onclick: () => { bar.remove(); onDiscard(); }}, discard));
    footer.prepend(bar);
    keep.focus();
}

/** Remembers a shelf's tab (All, Unread, Reading, Finished) so it opens on
 * it next time; the server reads the cookie. */
function rememberShelfView(shelf, view) {
    document.cookie = `shelf_view_${shelf}=${view}; path=${window.APP_ROOT || ''}/; max-age=31536000; samesite=lax`;
}

function setRadio(group, button) {
    group.querySelectorAll('[role="radio"]').forEach(b => b.setAttribute('aria-checked', String(b === button)));
}

async function busy(button, work) {
    const label = button.textContent;
    button.disabled = true;
    try {
        return await work();
    } finally {
        button.disabled = false;
        button.textContent = label;
    }
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** "19 Aug" this year, "19 Aug 2025" otherwise (the comic_date filter's twin). */
function formatDate(iso) {
    if (!iso) return '';
    const [y, m, d] = iso.slice(0, 10).split('-').map(Number);
    return `${d} ${MONTHS[m - 1]}${y === new Date().getFullYear() ? '' : ` ${y}`}`;
}

/** Files dropped anywhere on the page go to onFiles, with `zone` (a
 * .drop-zone) shown while they're dragged over. */
function enableDropZone(zone, onFiles) {
    let depth = 0;
    const hasFiles = e => Array.from(e.dataTransfer?.types || []).includes('Files');
    document.addEventListener('dragenter', (e) => {
        if (!hasFiles(e)) return;
        depth += 1;
        zone.hidden = false;
    });
    document.addEventListener('dragleave', (e) => {
        if (!hasFiles(e)) return;
        depth = Math.max(0, depth - 1);
        if (!depth) zone.hidden = true;
    });
    document.addEventListener('dragover', (e) => {
        if (hasFiles(e)) e.preventDefault();
    });
    document.addEventListener('drop', (e) => {
        if (!hasFiles(e)) return;
        e.preventDefault();
        depth = 0;
        zone.hidden = true;
        onFiles(e.dataTransfer.files);
    });
}

/** One cover on the wall: the twin of the cover_card macro in _covers.html,
 * for covers added after the page loads. `extras` float over the cover. */
function coverCard({href, label, title, meta = [], cover = null, attrs = {}, imgAttrs = {}, classes = '', extras = []}) {
    const line = meta.filter(Boolean).join(' · ');
    return h('div', {class: `cover-card${classes ? ` ${classes}` : ''}`, ...attrs},
        h('div', {class: 'book'},
            h('a', {href, 'aria-label': label},
                h('span', {class: 'cover-blank', 'aria-hidden': 'true'}, title),
                cover ? h('img', {src: cover, alt: label, loading: 'lazy', onload: (e) => e.currentTarget.parentNode.classList.add('is-loaded'), onerror: (e) => e.currentTarget.remove(), ...imgAttrs}) : null),
            extras),
        h('div', {class: 'book-caption', 'aria-hidden': 'true'},
            h('span', {class: 'book-caption__title'}, title),
            line ? h('span', {class: 'book-caption__author'}, line) : null));
}

/** Changes the line under a cover's title. */
function setCaption(card, meta) {
    let line = card.querySelector('.book-caption__author');
    if (!line) card.querySelector('.book-caption').append(line = h('span', {class: 'book-caption__author'}));
    line.textContent = meta.filter(Boolean).join(' · ');
}

/** Press and hold for touch, where covers have no hover: holding a `selector`
 * under `root` calls onHold with it, and the press then opens neither the link
 * nor the system's menu. onHold returns false when there's nothing to show. */
function onLongPress(root, selector, onHold) {
    let timer = null, start = null, fired = false;
    const cancel = () => { clearTimeout(timer); timer = null; };
    root.addEventListener('touchstart', (e) => {
        const target = e.target.closest(selector);
        if (!target || e.touches.length !== 1 || e.target.closest('.book-button')) return;
        fired = false;
        start = {x: e.touches[0].clientX, y: e.touches[0].clientY};
        timer = setTimeout(() => {
            if (onHold(target) === false) return;
            fired = true;
            navigator.vibrate?.(10);
        }, 500);
    }, {passive: true});
    root.addEventListener('touchmove', (e) => {
        const {clientX, clientY} = e.touches[0];
        if (timer && (Math.abs(clientX - start.x) > 10 || Math.abs(clientY - start.y) > 10)) cancel();
    }, {passive: true});
    root.addEventListener('touchend', (e) => {
        cancel();
        if (fired) e.preventDefault();
        fired = false;
    });
    root.addEventListener('touchcancel', cancel, {passive: true});
    root.addEventListener('contextmenu', (e) => {
        if (e.target.closest(selector) && matchMedia('(hover: none)').matches) e.preventDefault();
    });
}

/** A small menu floating by `anchor` (it can't live inside a cover, which
 * clips what overflows). Items: {label, onClick, danger, checked} |
 * {label, href} | {note} | {ask} (a question heading the menu) | {divider}. */
let floatingMenu = null;
let _safeBottom = null;
function safeBottom() {
    if (_safeBottom === null) {
        const probe = h('div', {style: 'position:fixed;bottom:0;padding-bottom:env(safe-area-inset-bottom, 0px);visibility:hidden'});
        document.body.append(probe);
        _safeBottom = parseFloat(getComputedStyle(probe).paddingBottom) || 0;
        probe.remove();
    }
    return _safeBottom;
}
function closeMenu() {
    if (floatingMenu) floatingMenu.remove();
    floatingMenu = null;
}
function openMenu(anchor, items) {
    closeMenu();
    const menu = h('div', {class: 'float-menu', role: 'menu'}, items.filter(Boolean).map(item => {
        if (item.ask) return h('p', {class: 'float-menu__ask'}, item.ask);
        if (item.divider) return h('hr', {class: 'float-menu__rule'});
        if (item.note) return h('span', {class: 'float-menu__note'}, item.note);
        if (item.href) return h('a', {href: item.href, role: 'menuitem', target: item.external ? '_blank' : null, rel: item.external ? 'noopener noreferrer' : null}, item.label);
        const checkable = item.checked !== undefined;
        return h('button', {type: 'button', role: checkable ? 'menuitemradio' : 'menuitem', 'aria-checked': checkable ? String(Boolean(item.checked)) : null, class: item.danger ? 'danger-text' : null, onclick: () => { closeMenu(); item.onClick(); }}, item.label);
    }));
    document.body.append(menu);
    const rect = anchor.getBoundingClientRect();
    const width = menu.offsetWidth;
    // Clear of the home bar on phones.
    const room = window.innerHeight - safeBottom() - 8;
    const left = Math.max(8, Math.min(rect.right - width, window.innerWidth - width - 8));
    const below = rect.bottom + 4 + menu.offsetHeight < room;
    menu.style.left = `${left}px`;
    menu.style.top = `${below ? rect.bottom + 4 : Math.max(8, rect.top - 4 - menu.offsetHeight)}px`;
    floatingMenu = menu;
    menu.querySelector('button, a')?.focus();
}

/** Asks before something that can't be undone, in the app's own menu rather
 * than a browser dialog. The first choice is the safe one and has focus.
 * choices: [{label, onClick?, danger?}]; one without onClick just closes. */
function confirmMenu(anchor, question, choices) {
    openMenu(anchor, [{ask: question}, ...choices.map(c => ({...c, onClick: c.onClick || (() => {})}))]);
}
document.addEventListener('click', (e) => { if (floatingMenu && !floatingMenu.contains(e.target) && !e.target.closest('[data-menu-anchor]')) closeMenu(); }, true);
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeMenu(); });
window.addEventListener('scroll', closeMenu, {passive: true});
