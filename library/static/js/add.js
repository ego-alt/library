// Adding a file: the bar's + (or a drop, or U) on any page takes one book or
// comic, told apart by its extension, and shows it on a card to check before
// it joins the library.

(() => {
const BOOKS = /\.epub$/i;
const COMICS = /\.(cbz|cbr|cb7|zip|rar|7z)$/i;
const button = document.getElementById('addFile');
const input = document.getElementById('addFileInput');
const takesComics = input.accept.includes('.cbz');

/** The card a new book or comic is checked on, like the details panel's.
 * Closing it unadded asks first, then calls onDiscard; add() files it. */
function openCard({header, cover, fields, info, kind, add, onDiscard}) {
    const save = h('button', {type: 'button', class: 'save-button btn btn-primary'}, 'Add to library');
    const footer = h('footer', {class: 'meta-footer'},
        h('span', {class: 'meta-footer-info'}, info),
        h('div', {class: 'meta-footer-actions'}, save));
    const overlay = h('div', {class: 'metadata-overlay', role: 'dialog', 'aria-modal': 'true', 'aria-label': `Add a ${kind}`, style: 'display: flex'},
        h('div', {class: 'metadata-content'},
            h('button', {class: 'close-metadata btn btn-ghost', 'aria-label': 'Close', dataset: {close: ''}}, iconEl('x')),
            h('header', {class: 'meta-header'}, header),
            h('section', {class: 'meta-body'}, cover, h('div', {class: 'meta-fields'}, fields)),
            footer));

    const page = document.querySelectorAll('body > .lib-bar, body > .container');
    function close() {
        overlay.remove();
        page.forEach(el => { el.inert = false; });
        document.removeEventListener('keydown', onKey);
        button.focus({preventScroll: true});
    }
    function requestClose() {
        askToDiscard(footer, {message: `This ${kind} hasn’t been added yet.`, discard: `Discard ${kind}`, onDiscard: () => { close(); onDiscard(); }});
    }
    function onKey(e) {
        if (e.key !== 'Escape') return;
        const bar = footer.querySelector('.discard-bar');
        bar ? bar.remove() : requestClose();
    }
    save.addEventListener('click', () => busy(save, async () => {
        save.textContent = 'Adding…';
        try {
            await add();
            close();
        } catch (err) { showToast(err.message, 'error'); }
    }));
    overlay.addEventListener('click', (e) => { if (e.target === overlay || e.target.closest('[data-close]')) requestClose(); });
    document.addEventListener('keydown', onKey);
    page.forEach(el => { el.inert = true; });
    document.body.append(overlay);
    return save;
}

function reviewBook(data) {
    const title = h('textarea', {class: 'meta-title-input', rows: 1, placeholder: 'Untitled', 'aria-label': 'Title'}, data.title);
    const author = h('input', {class: 'meta-author-input', type: 'text', value: data.author, placeholder: 'Author', 'aria-label': 'Author'});
    const tags = h('div', {class: 'tags-container'});
    const tagInput = h('input', {type: 'text', placeholder: 'Add a tag', 'aria-label': 'Add a tag'});
    const image = h('img', {src: data.cover, alt: ''});
    const picker = h('input', {type: 'file', accept: 'image/*', hidden: true, onchange: () => {
        if (picker.files.length) image.src = URL.createObjectURL(picker.files[0]);
    }});
    const cover = h('figure', {class: 'meta-cover meta-cover--editable'}, image, picker,
        h('button', {type: 'button', class: 'meta-cover__change', 'aria-label': 'Change cover', onclick: () => picker.click()},
            h('span', {class: 'meta-cover__label'}, iconEl('camera'), h('span', {}, 'Change cover'))));

    openCard({
        kind: 'book', header: [title, author], cover,
        info: data.already_have ? 'You already have this book.' : '',
        fields: h('div', {class: 'meta-field'}, h('span', {class: 'meta-label'}, 'Tags'), h('div', {class: 'tag-input-container'}, tags, tagInput)),
        async add() {
            const {book} = await apiFetch('/upload_book_metadata', {method: 'POST', body: {
                upload_id: data.upload_id, cover_path: data.cover_path,
                title: title.value, author: author.value, tags: tagValues(tagInput, tags),
            }});
            invalidateTagsCache();
            if (picker.files.length) {
                try {
                    book.cover = (await sendCover(book.filename, picker.files[0])).thumb;
                } catch (reason) { showToast(`Added, but the cover didn't change: ${reason}`, 'error'); }
            }
            window.insertNewBook?.(book);
            showToast(`Added “${book.title}”`, 'info', {label: 'Read', onClick: () => { window.location = appUrl(`/read/${encodeURIComponent(book.filename)}`); }});
        },
        onDiscard: () => apiFetch(`/upload_book/${data.upload_id}`, {method: 'DELETE'}).catch(() => {}),
    });
    initializeTagInput(tagInput, tags);
    autoGrow(title);
}

/** What a comic matched (by its ComicInfo or its name), or a series to choose. */
function reviewComic({file: staged, series}) {
    const stagePath = `/api/import/stage/${staged.path.split('/').map(encodeURIComponent).join('/')}`;
    const startOn = (staged.series && staged.series.id) || staged.guess || '';
    const seriesName = id => (series.find(([i]) => String(i) === String(id)) || [, ''])[1];

    const title = h('h2', {class: 'meta-title'});
    const seriesSelect = h('select', {class: 'meta-input', 'aria-label': 'Series'},
        h('option', {value: ''}, 'Choose a series…'),
        series.map(([id, name]) => h('option', {value: id, selected: id === startOn}, name)),
        h('option', {value: 'new'}, 'A new series (from the file)…'));
    const newName = h('input', {class: 'meta-input', type: 'text', value: staged.parsed.series || '', placeholder: 'Series name'});
    const newField = h('label', {class: 'meta-field', hidden: true}, h('span', {class: 'meta-label'}, 'New series'), newName);
    const number = h('input', {class: 'meta-input', type: 'text', inputmode: 'decimal', enterkeyhint: 'done', value: (staged.issue && staged.issue.number) || staged.parsed.number || '', placeholder: '#'});

    const save = openCard({
        kind: 'comic', header: [title, h('p', {class: 'meta-author'}, staged.name)],
        info: staged.issue ? 'Matched by its name and details.' : staged.reason,
        cover: h('figure', {class: 'meta-cover'},
            h('span', {class: 'cover-blank', 'aria-hidden': 'true'}, staged.parsed.series || staged.name),
            h('img', {src: appUrl(`${stagePath}/cover`), alt: '', onerror: (e) => e.currentTarget.remove()})),
        fields: [
            h('label', {class: 'meta-field'}, h('span', {class: 'meta-label'}, 'Series'), seriesSelect),
            newField,
            h('label', {class: 'meta-field'}, h('span', {class: 'meta-label'}, 'Issue'), number)],
        async add() {
            const body = {number: number.value};
            if (seriesSelect.value === 'new') body.new_series = newName.value;
            else body.series_id = Number(seriesSelect.value);
            const issue = await apiFetch(stagePath, {method: 'POST', body});
            showToast(`Added ${issue.series} #${issue.number}`, 'info', {label: 'Open', onClick: () => { window.location = appUrl(`/comics/series/${issue.series_id}`); }});
            if (document.body.dataset.page?.startsWith('series')) setTimeout(() => window.location.reload(), 900);
        },
        onDiscard: () => apiFetch(stagePath, {method: 'DELETE'}).catch(() => {}),
    });

    function sync() {
        const isNew = seriesSelect.value === 'new';
        newField.hidden = !isNew;
        const name = isNew ? newName.value.trim() : seriesName(seriesSelect.value);
        title.textContent = name ? `${name}${number.value.trim() ? ` #${number.value.trim()}` : ''}` : 'Which series is it?';
        save.disabled = !seriesSelect.value;
    }
    [seriesSelect, newName, number].forEach(el => el.addEventListener('input', sync));
    seriesSelect.addEventListener('change', sync);
    [number, newName].forEach(el => el.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !save.disabled) { e.preventDefault(); save.click(); }
    }));
    sync();
    (seriesSelect.value ? number : seriesSelect).focus();
}

async function addFiles(files) {
    const [file, another] = files;
    if (!file) return;
    if (another) return showToast('Add files one at a time, so each can be checked.', 'error');
    const isBook = BOOKS.test(file.name);
    if (!isBook && !(takesComics && COMICS.test(file.name))) {
        return showToast(takesComics ? 'Only books (EPUB) and comics (CBZ, CBR, CB7) can be added.' : 'Only EPUB books can be added.', 'error');
    }
    const form = new FormData();
    form.append('file', file);
    const toast = showToast(`Reading ${file.name}…`, 'info', null, {sticky: true});
    try {
        const data = await apiFetch(isBook ? '/upload_book' : '/api/import/stage', {method: 'POST', form});
        (isBook ? reviewBook : reviewComic)(data);
    } catch (err) {
        showToast(err.message, 'error');
    } finally {
        dismissToast(toast);
    }
}

const cardOpen = () => [...document.querySelectorAll('.metadata-overlay, .login-overlay')].some(el => getComputedStyle(el).display !== 'none');

button.addEventListener('click', () => input.click());
input.addEventListener('change', () => { addFiles([...input.files]); input.value = ''; });
enableDropZone(document.getElementById('dropZone'), files => { if (!cardOpen()) addFiles([...files]); });
document.addEventListener('keydown', (e) => {
    if (e.key.toLowerCase() !== 'u' || e.metaKey || e.ctrlKey || e.altKey || cardOpen()) return;
    if (e.target.closest?.('input, textarea, select, [contenteditable]')) return;
    e.preventDefault();
    input.click();
});
})();
