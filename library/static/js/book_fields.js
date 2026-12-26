// The parts a book's card uses both when it's edited (main.js) and when it's
// added (add.js): the title that grows, the tag box and sending a cover.

// Grow a textarea to fit its text (titles wrap instead of scrolling sideways).
function autoGrow(el) {
    el.style.height = 'auto';
    el.style.height = el.scrollHeight + 'px';
}
document.addEventListener('input', (e) => {
    if (e.target.matches?.('.meta-title-input')) autoGrow(e.target);
});
// The title is a single logical line: Enter saves instead of adding a newline.
document.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && e.target.matches?.('textarea.meta-title-input')) {
        e.preventDefault();
        e.target.closest('.metadata-content').querySelector('.save-button')?.click();
    }
});

// Upload a book's new cover; resolves to its {cover, thumb} urls, rejects with the reason.
function sendCover(filename, file) {
    const formData = new FormData();
    formData.append('cover', file);
    formData.append('filename', filename);
    return fetch(appUrl('/update_cover'), {method: 'POST', body: formData})
        .then(response => response.json().catch(() => ({})).then(data => {
            if (!response.ok) throw data.error || "Couldn't change the cover. Try a JPG or PNG.";
            return data;
        }));
}

// Cache the user's tag list once per page load. invalidateTagsCache() forces a refresh.
async function fetchUserTags() {
    if (window._userTagsCache) return window._userTagsCache;
    try {
        const r = await fetch(appUrl('/tags'));
        window._userTagsCache = r.ok ? await r.json() : [];
    } catch {
        window._userTagsCache = [];
    }
    return window._userTagsCache;
}

function invalidateTagsCache() {
    window._userTagsCache = null;
}

// Attaches a typeahead dropdown under `input`. Returns { handleKey, refresh }
// so the surrounding keydown handler can defer to it for Enter / arrows / Esc.
function attachTagAutocomplete(input, container) {
    const dropdown = document.createElement('div');
    dropdown.className = 'tag-suggestions';
    dropdown.style.display = 'none';
    input.insertAdjacentElement('afterend', dropdown);

    let visible = [];
    let highlight = -1;   // nothing picked until an arrow key moves to a suggestion


    function render() {
        dropdown.innerHTML = '';
        if (visible.length === 0) {
            dropdown.style.display = 'none';
            return;
        }
        if (highlight >= visible.length) highlight = visible.length - 1;
        visible.forEach((name, i) => {
            const el = document.createElement('div');
            el.className = 'tag-suggestion' + (i === highlight ? ' active' : '');
            el.dataset.index = i;
            el.textContent = name;
            dropdown.appendChild(el);
        });
        dropdown.style.display = 'block';
    }

    async function refresh() {
        const all = await fetchUserTags();
        const query = input.value.trim().toLowerCase();
        const taken = new Set(tagNames(container));
        visible = all
            .filter(name => !taken.has(name.toLowerCase()))
            .filter(name => !query || name.toLowerCase().includes(query));
        highlight = -1;
        render();
    }

    function pick(idx) {
        if (idx < 0 || idx >= visible.length) return;
        addTag(visible[idx], container);
        input.value = '';
        refresh();
    }

    input.addEventListener('input', refresh);
    input.addEventListener('focus', refresh);

    dropdown.addEventListener('mousedown', (e) => {
        // mousedown beats input-blur; lets us pick before the dropdown closes
        const item = e.target.closest('.tag-suggestion');
        if (item) {
            e.preventDefault();
            pick(parseInt(item.dataset.index, 10));
        }
    });

    document.addEventListener('mousedown', (e) => {
        if (e.target !== input && !dropdown.contains(e.target)) {
            dropdown.style.display = 'none';
        }
    });

    return {
        refresh,
        // Returns true if the key was consumed by the autocomplete.
        handleKey(e) {
            const open = dropdown.style.display !== 'none';
            if (!open) return false;
            if (e.key === 'ArrowDown') {
                e.preventDefault();
                highlight = Math.min(visible.length - 1, highlight + 1);
                render();
                return true;
            }
            if (e.key === 'ArrowUp') {
                e.preventDefault();
                highlight = Math.max(0, highlight - 1);
                render();
                return true;
            }
            if (e.key === 'Escape') {
                dropdown.style.display = 'none';
                return true;
            }
            if (e.key === 'Enter' && highlight >= 0) {
                e.preventDefault();
                pick(highlight);
                return true;
            }
            return false;
        },
    };
}

function initializeTagInput(input, container, initialTags = []) {
    if (!input || !container) return;

    initialTags.forEach(tag => {
        if (tag.trim()) addTag(tag.trim(), container);
    });

    const ac = attachTagAutocomplete(input, container);

    input.addEventListener('keydown', function(e) {
        // Let the autocomplete consume Enter/arrows/Escape first when it's open
        if (ac.handleKey(e)) return;

        if (e.key === 'Enter' || e.key === ',') {
            e.preventDefault();
            const value = this.value.trim();
            if (value) {
                addTag(value, container);
                this.value = '';
                ac.refresh();
            }
        } else if (e.key === 'Backspace' && !this.value) {
            const tags = container.getElementsByClassName('tag');
            if (tags.length) {
                container.removeChild(tags[tags.length - 1]);
                ac.refresh();
            }
        }
    });
}
// The tags already in a tag box, lower-cased, for matching.
function tagNames(container) {
    return Array.from(container.getElementsByClassName('tag'))
        .map(t => t.textContent.replace(/×/g, '').trim().toLowerCase());
}

// What to save: the tags added, and one typed but not yet confirmed with Enter.
function tagValues(input, container) {
    return [
        ...Array.from(container.getElementsByClassName('tag')).map(t => t.textContent.replace(/×/g, '').trim()),
        ...(input.value.trim() ? [input.value.trim()] : []),
    ];
}

function addTag(text, container) {
    const cleanText = text.replace(/×/g, '').trim();
    if (!cleanText) return;
    if (tagNames(container).includes(cleanText.toLowerCase())) return;

    // Build via DOM nodes so user-supplied tag text is never interpreted as HTML.
    const tag = document.createElement('span');
    tag.className = 'tag';
    tag.appendChild(document.createTextNode(cleanText + ' '));

    const removeBtn = document.createElement('button');
    removeBtn.type = 'button';
    removeBtn.className = 'remove-tag';
    removeBtn.innerHTML = icon('x');
    removeBtn.setAttribute('aria-label', `Remove tag ${cleanText}`);
    removeBtn.addEventListener('click', () => tag.remove());
    tag.appendChild(removeBtn);

    container.appendChild(tag);
}
