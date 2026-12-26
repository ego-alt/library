// Settings: one form saved as a whole, with a Save bar that shows only when
// something has changed. Each connection's row says whether it's working: it's
// tried when the page opens (one that works, at most every ten minutes) and
// when you've changed it, saved or not. What it says about itself (its name,
// its categories, its folder) fills in the rest. Helpers are in ui.js.

const settingsApi = (path, options) => apiFetch(`/api/settings${path}`, options);

function initSettings() {
    const form = document.getElementById('settingsForm');
    const indexerList = document.getElementById('indexerList');
    const template = document.getElementById('indexerTemplate');
    const saveBar = document.getElementById('saveBar');
    let saved = null;  // what the server last sent, to discard back to

    // --- Connections ---
    const TRIED = 'settings-tried';   // "sabnzbd http://…" → {at, message, …what it said}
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

    /** A list's choices: what the client has, and what's saved. */
    function offer(select, choices) {
        const value = select.value;
        select.replaceChildren(...[...new Set([...choices, value])].filter(Boolean).map(c => h('option', {}, c)));
        select.value = value;
    }

    /** What a connection said about itself, put where it belongs. */
    function showAnswer(el, about) {
        showState(el, about.problem || 'Working', about.message, Boolean(about.problem));
        if (el.dataset.check === 'indexer') {
            el.querySelectorAll('[type="hidden"]').forEach(field => { field.value ||= about[field.dataset.key] || (field.dataset.key === 'name' ? new URL(indexerValues(el).url).host : ''); });
            nameIndexer(el);
        }
        if (about.categories?.length && el.dataset.check !== 'indexer') el.querySelectorAll('select').forEach(select => offer(select, about.categories));
        if (about.folder) el.querySelector('[name$=".folder"]').placeholder = about.folder;
    }

    /** What a service has brought so far, once it's set up. */
    function tally(el) {
        const {indexers, services} = saved.tallies;
        const what = el.dataset.check;
        const [count, word] = what === 'indexer' ? [indexers[indexerValues(el).name], 'found']
            : [services[what], ['sabnzbd', 'qbittorrent'].includes(what) ? 'fetched' : 'series'];
        return count ? `${count} ${word}` : 'nothing yet';
    }

    function showState(el, state, message = '', bad = false) {
        el.querySelector('[data-tally]').textContent = state === 'Not set up' ? '' : tally(el);
        const side = el.querySelector('.entry__state');
        side.textContent = state;
        side.classList.toggle('is-bad', bad);
        el.querySelector('.connection__answer').textContent = message;
    }

    /** The row's state without asking anyone, or false if that takes a try. */
    function knownState(el) {
        const {url, api_key: urlKey = 'none needed', enabled, comicvine_api_key: key, metron_username: name, metron_password: password} = connectionValues(el);
        if (!((url && urlKey) || key || (name && password))) showState(el, 'Not set up', el.dataset.check === 'indexer' && !url && !el.classList.contains('is-new') ? 'No address, so saving removes it.' : '');
        else if (enabled === false) showState(el, 'Off');
        else {
            const last = tried[triedKey(el)];
            if (!last || Date.now() - last.at > TEN_MINUTES) return false;
            showAnswer(el, last);
        }
        return true;
    }

    async function tryConnection(el) {
        showState(el, 'Checking…');
        const values = connectionValues(el);
        const edited = () => JSON.stringify(connectionValues(el)) !== JSON.stringify(values);   // meanwhile
        try {
            const about = await settingsApi('/test', {method: 'POST', body: {what: el.dataset.check, values}});
            if (edited()) return;
            remember(el, about.problem ? undefined : {...about, at: Date.now()});
            showAnswer(el, about);
        } catch (e) {
            if (!edited()) showState(el, e.status === 502 ? 'Not working' : 'Not checked', e.message, e.status === 502);
        }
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
        const {name, url} = indexerValues(el);
        el.querySelector('[data-title]').textContent = name || url || 'New indexer';
    }

    function addIndexer(indexer = {kind: 'newznab', enabled: true}) {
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
    function fill(values) {
        saved = values;
        form.querySelectorAll('input[name], select[name]').forEach(field => {
            const [key, sub] = field.name.split('.');
            const value = sub ? (values[key] || {})[sub] : values[key];
            if (field.type === 'checkbox') field.checked = Boolean(value);
            else if (field.type === 'number') field.value = value || '';   // 0: no limit
            else {
                if (field.tagName === 'SELECT' && value) offer(field, [value]);
                field.value = value ?? '';
            }
        });
        wordBoxes.forEach(({key, input, tags}) => {
            tags.replaceChildren();
            values[key].forEach(word => addTag(word, tags));
            input.value = '';
        });
        indexerList.replaceChildren();
        values.indexers.forEach(i => addIndexer(i));
        saveBar.hidden = true;
        checkAll();
    }

    function collect() {
        const values = words();
        form.querySelectorAll('input[name], select[name]').forEach(field => {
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
                await Promise.race([Promise.all(trying), new Promise(done => setTimeout(done, 8000))]);   // a new indexer's name
                fill(await settingsApi('', {method: 'PUT', body: collect()}));
                showToast('Settings saved');
            } catch (e) { showToast(e.message, 'error'); }
        });
    }

    form.addEventListener('input', (e) => {
        saveBar.hidden = false;
        const el = e.target.closest('[data-check]');
        if (!el) return;
        if (e.target.name?.endsWith('.folder')) form.elements[e.target.name.replace('.folder', '.remote_folder')].value = '';   // the client's own word for it
        if (e.target.dataset.key === 'url') el.querySelectorAll('[data-key$="categories"]').forEach(field => { field.value = ''; });
        remember(el, undefined);   // what it said was about the old settings
        if (!knownState(el)) showState(el, 'Not checked');
    });
    const trying = new Set();
    form.addEventListener('change', (e) => {
        const el = e.target.closest('[data-check]');
        if (!el || knownState(el)) return;
        const attempt = tryConnection(el);
        trying.add(attempt);
        attempt.finally(() => trying.delete(attempt));
    });
    ['click', 'keyup'].forEach(type => form.addEventListener(type, (e) => {   // a word added or taken off
        if (!e.target.closest('.tag, .tag-suggestion, [data-words]')) return;
        if (Object.entries(words()).some(([key, now]) => now.join() !== saved[key].join())) saveBar.hidden = false;
    }));
    form.addEventListener('invalid', (e) => { const row = e.target.closest('details'); if (row) row.open = true; }, true);
    form.addEventListener('submit', (e) => { e.preventDefault(); save(); });
    document.getElementById('discardSettings').addEventListener('click', () => fill(saved));
    document.getElementById('addIndexer').addEventListener('click', () => {
        const el = addIndexer();
        el.classList.add('is-new');
        knownState(el);
        el.querySelector('details').open = true;
        el.querySelector('[data-key="url"]').focus();
        saveBar.hidden = false;
    });
    window.addEventListener('beforeunload', (e) => { if (!saveBar.hidden) e.preventDefault(); });
    settingsApi('').then(fill).catch(e => showToast(e.message, 'error'));
}

document.addEventListener('DOMContentLoaded', initSettings);
