// The parts a book's card uses both when it's edited (main.js) and when it's
// added (add.js): the title that grows, the cover and the tag box.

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

/** What lets a cover be changed: a picker and its button. `img` shows the
 * image chosen, and onPick gets the file to send once the card is saved. */
function coverPicker(img, onPick) {
    const input = h('input', {type: 'file', accept: 'image/*', hidden: true, onchange: () => {
        const [file] = input.files;
        if (!file) return;
        img.src = URL.createObjectURL(file);
        img.addEventListener('load', () => URL.revokeObjectURL(img.src), {once: true});
        onPick(file);
    }});
    return [input, h('button', {type: 'button', class: 'meta-cover__change', 'aria-label': 'Change cover', onclick: () => input.click()},
        h('span', {class: 'meta-cover__label'}, iconEl('camera'), h('span', {}, 'Change cover')))];
}

/** Gives a book a new cover; resolves to its {cover, thumb} urls. */
function sendCover(filename, file) {
    const form = new FormData();
    form.append('cover', file);
    form.append('filename', filename);
    return apiFetch('/update_cover', {method: 'POST', form});
}

// The user's tags, asked for once until a save may have changed them.
let userTags = null;
function fetchUserTags() {
    return userTags ??= apiFetch('/tags').catch(() => []);
}
function invalidateTagsCache() {
    userTags = null;
}

function tagNames(container) {
    return [...container.querySelectorAll('.tag')].map(t => t.textContent.trim());
}

// What to save: the tags added, and one typed but not yet confirmed with Enter.
function tagValues(input, container) {
    return [...tagNames(container), input.value.trim()].filter(Boolean);
}

function addTag(text, container) {
    const name = text.trim();
    if (!name || tagNames(container).some(t => t.toLowerCase() === name.toLowerCase())) return;
    const tag = h('span', {class: 'tag'}, `${name} `,
        h('button', {type: 'button', class: 'remove-tag', 'aria-label': `Remove tag ${name}`, onclick: () => tag.remove()}, iconEl('x')));
    container.append(tag);
}

/** A tag box: Enter or a comma adds what's typed, Backspace in an empty box
 * takes the last one off, and what `offer` gives (the user's other tags) is
 * offered under it. */
function initializeTagInput(input, container, initialTags = [], offer = fetchUserTags) {
    if (!input) return;
    initialTags.forEach(tag => addTag(tag, container));

    const dropdown = h('div', {class: 'tag-suggestions', hidden: true});
    input.after(dropdown);
    let visible = [];
    let highlight = -1;   // nothing picked until an arrow key moves to a suggestion

    function render() {
        dropdown.replaceChildren(...visible.map((name, i) =>
            h('div', {class: `tag-suggestion${i === highlight ? ' active' : ''}`, onclick: () => add(name)}, name)));
        dropdown.hidden = !visible.length;
    }
    async function refresh() {
        const all = await offer();
        const query = input.value.trim().toLowerCase();
        const taken = tagNames(container).map(t => t.toLowerCase());
        visible = all.filter(name => !taken.includes(name.toLowerCase()) && name.toLowerCase().includes(query));
        highlight = -1;
        render();
    }
    function add(name) {
        addTag(name, container);
        input.value = '';
        refresh();
    }

    input.addEventListener('input', refresh);
    input.addEventListener('focus', refresh);
    input.addEventListener('blur', () => { dropdown.hidden = true; });
    dropdown.addEventListener('mousedown', (e) => e.preventDefault());
    input.addEventListener('keydown', (e) => {
        const step = {ArrowDown: 1, ArrowUp: -1}[e.key];
        if (step && !dropdown.hidden) {
            e.preventDefault();
            highlight = Math.min(visible.length - 1, Math.max(0, highlight + step));
            render();
        } else if (e.key === 'Escape') {
            dropdown.hidden = true;
        } else if (e.key === 'Enter' || e.key === ',') {
            e.preventDefault();
            const picked = e.key === 'Enter' && !dropdown.hidden && visible[highlight];
            if (picked || input.value.trim()) add(picked || input.value);
        } else if (e.key === 'Backspace' && !input.value && container.lastElementChild) {
            container.lastElementChild.remove();
            refresh();
        }
    });
}
