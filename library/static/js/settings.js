// Settings: one form saved as a whole, with a Save bar that shows only when
// something has changed. Each connection's row says whether it's working:
// it's tried when the page opens (at most every ten minutes) and by its Test
// button, with what's on the form, saved or not. Helpers are in ui.js.

const settingsApi = (path, options) => apiFetch(`/api/settings${path}`, options);

function initSettings() {
    const form = document.getElementById('settingsForm');
    const indexerList = document.getElementById('indexerList');
    const template = document.getElementById('indexerTemplate');
    const saveBar = document.getElementById('saveBar');
    let saved = null;  // what the server last sent, to discard back to

    // --- Connections ---
    const TRIED = 'settings-tried';   // "sabnzbd http://…" → {at, bad, message}
    const TEN_MINUTES = 10 * 60 * 1000;
    const tried = JSON.parse(localStorage.getItem(TRIED) || '{}');

    /** What a connection is tried with: its own settings, as they are on the form. */
    function connectionValues(el) {
        const what = el.dataset.check;
        if (what === 'indexer') return indexerValues(el);
        const all = collect();
        if (what === 'comicvine') return {comicvine_api_key: all.comicvine_api_key};
        if (what === 'metron') return {metron_username: all.metron_username, metron_password: all.metron_password};
        return all[what];
    }

    const triedKey = (el) => `${el.dataset.check} ${connectionValues(el).url || ''}`;

    function remember(el, result) {
        tried[triedKey(el)] = result;   // undefined forgets it
        for (const key in tried) if (!tried[key] || Date.now() - tried[key].at > TEN_MINUTES) delete tried[key];
        localStorage.setItem(TRIED, JSON.stringify(tried));
    }

    function showState(el, state, message = '', bad = false) {
        const side = el.querySelector('.entry__state');
        side.textContent = state;
        side.classList.toggle('is-bad', bad);
        el.querySelector('.connection__answer').textContent = message;
    }

    /** The row's state without asking anyone, or false if that takes a try. */
    function knownState(el) {
        const {url, enabled, comicvine_api_key: key, metron_username: name} = connectionValues(el);
        if (!(url || key || name)) showState(el, 'Not set up');
        else if (enabled === false) showState(el, 'Off');
        else {
            const last = tried[triedKey(el)];
            if (!last || Date.now() - last.at > TEN_MINUTES) return false;
            showState(el, last.bad ? 'Not working' : 'Working', last.message, last.bad);
        }
        return true;
    }

    async function tryConnection(el) {
        showState(el, 'Checking…');
        const button = el.querySelector('[data-test]');
        await busy(button, async () => {
            const result = {at: Date.now(), bad: false};
            const values = connectionValues(el);
            try {
                result.message = (await settingsApi('/test', {method: 'POST', body: {what: el.dataset.check, values}})).message;
            } catch (e) {
                if (e.status !== 502) { showState(el, 'Not checked', e.message); return; }   // the library, not the connection
                Object.assign(result, {bad: true, message: e.message});
            }
            if (JSON.stringify(connectionValues(el)) !== JSON.stringify(values)) return;   // edited meanwhile
            remember(el, result);
            showState(el, result.bad ? 'Not working' : 'Working', result.message, result.bad);
        });
    }

    /** Every connection's state, trying two at a time those not tried lately. */
    function checkAll() {
        const waiting = [...form.querySelectorAll('[data-check]')].filter(el => !knownState(el));
        waiting.forEach(el => showState(el, 'Checking…'));
        const next = async () => { for (let el; (el = waiting.shift());) if (el.isConnected) await tryConnection(el); };
        next();
        next();
    }

    // --- Indexers ---
    function nameIndexer(el) {
        const {name, url, kind} = indexerValues(el);
        el.querySelector('[data-title]').textContent = name || url || 'New indexer';
        el.querySelector('[data-kind]').textContent = kind === 'torznab' ? '· torrents' : '· usenet';
    }

    function addIndexer(indexer = {kind: 'newznab', enabled: true, categories: '7030', book_categories: '7020'}) {
        const el = template.content.firstElementChild.cloneNode(true);
        el.querySelectorAll('[data-key]').forEach(field => {
            const value = indexer[field.dataset.key];
            if (field.type === 'checkbox') field.checked = value !== false;
            else field.value = value ?? '';
        });
        nameIndexer(el);
        indexerList.append(el);
        return el;
    }

    function indexerValues(el) {
        const indexer = {};
        el.querySelectorAll('[data-key]').forEach(field => { indexer[field.dataset.key] = field.type === 'checkbox' ? field.checked : field.value.trim(); });
        return indexer;
    }

    // --- Release words, set like a book's tags (book_fields.js) ---
    const COMMON_WORDS = ['digital', 'retail', 'epub', 'webrip', 'c2c', 'scan', 'pdf', 'audiobook'];
    const wordBoxes = [...form.querySelectorAll('[data-words]')].map(el =>
        ({key: el.dataset.words, input: el.querySelector('input'), tags: el.querySelector('.tags-container')}));
    wordBoxes.forEach(({input, tags}) => initializeTagInput(input, tags, [], () => COMMON_WORDS));
    const words = () => Object.fromEntries(wordBoxes.map(({key, input, tags}) => [key, tagValues(input, tags)]));

    // --- Filling, collecting, saving ---
    function showFolder() {
        document.getElementById('finishedFolder').textContent = form.elements['path_map.local_path'].value || 'Same folder';
    }

    function fill(values) {
        saved = values;
        form.querySelectorAll('[name]').forEach(field => {
            const [key, sub] = field.name.split('.');
            const value = sub ? (values[key] || {})[sub] : values[key];
            if (field.type === 'checkbox') field.checked = Boolean(value);
            else if (field.type === 'number') field.value = value || '';   // 0: no limit
            else field.value = value ?? '';
        });
        wordBoxes.forEach(({key, input, tags}) => {
            tags.replaceChildren();
            values[key].forEach(word => addTag(word, tags));
            input.value = '';
        });
        indexerList.replaceChildren();
        values.indexers.forEach(i => addIndexer(i));
        showFolder();
        saveBar.hidden = true;
        checkAll();
    }

    function collect() {
        const values = words();
        form.querySelectorAll('[name]').forEach(field => {
            const [key, sub] = field.name.split('.');
            const value = field.type === 'checkbox' ? field.checked : (field.type === 'number' ? Number(field.value) : field.value.trim());
            if (sub) (values[key] = values[key] || {})[sub] = value;
            else values[key] = value;
        });
        values.indexers = [...indexerList.children].map(indexerValues);
        return values;
    }

    async function save() {
        await busy(saveBar.querySelector('[type="submit"]'), async () => {
            try {
                fill(await settingsApi('', {method: 'PUT', body: collect()}));
                showToast('Settings saved');
            } catch (e) { showToast(e.message, 'error'); }
        });
    }

    form.addEventListener('input', (e) => {
        saveBar.hidden = false;
        showFolder();
        const el = e.target.closest('[data-check]');
        if (!el) return;
        if (el.dataset.check === 'indexer') nameIndexer(el);
        remember(el, undefined);   // what it said was about the old settings
        if (!knownState(el)) showState(el, 'Not checked');
    });
    ['click', 'keyup'].forEach(type => form.addEventListener(type, (e) => {   // a word added or taken off
        if (!e.target.closest('.tag, .tag-suggestion, [data-words]')) return;
        if (Object.entries(words()).some(([key, now]) => now.join() !== saved[key].join())) saveBar.hidden = false;
    }));
    form.addEventListener('invalid', (e) => { const row = e.target.closest('details'); if (row) row.open = true; }, true);
    form.addEventListener('submit', (e) => { e.preventDefault(); save(); });
    form.addEventListener('click', (e) => {
        const el = e.target.closest('[data-check]');
        if (e.target.closest('[data-test]')) tryConnection(el);
        if (e.target.closest('[data-remove]')) { el.remove(); saveBar.hidden = false; }
    });
    document.getElementById('discardSettings').addEventListener('click', () => fill(saved));
    document.getElementById('addIndexer').addEventListener('click', () => {
        const el = addIndexer();
        knownState(el);
        el.querySelector('details').open = true;
        el.querySelector('[data-key="name"]').focus();
        saveBar.hidden = false;
    });
    window.addEventListener('beforeunload', (e) => { if (!saveBar.hidden) e.preventDefault(); });
    settingsApi('').then(fill).catch(e => showToast(e.message, 'error'));
}

document.addEventListener('DOMContentLoaded', initSettings);
