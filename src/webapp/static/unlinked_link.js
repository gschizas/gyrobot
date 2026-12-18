(function () {
    const PAGE = 50;
    const table = document.querySelector('table[data-accounts-url]');
    const body = table.tBodies[0];
    const rows = Array.from(body.rows);
    const form = document.getElementById('unlinked-form');
    const filter = document.getElementById('filter');
    const suggestion = document.getElementById('suggestion');
    const inactive = document.getElementById('inactive') || {checked: true, addEventListener() {}};
    const list = document.getElementById('accounts');
    const accountsUrl = table.dataset.accountsUrl;
    const tick = r => r.querySelector('input[type=checkbox]');
    const account = r => r.querySelector('input[type=text]');
    const ticked = () => rows.filter(r => tick(r).checked).length;
    let timer = null, page = 1;

    // The filters live in the URL, so a refresh keeps them
    const params = new URLSearchParams(location.search);
    filter.value = params.get('q') || '';
    suggestion.value = params.get('suggestion') || '';
    inactive.checked = !document.getElementById('inactive') || params.get('inactive') === '1';
    page = parseInt(params.get('page'), 10) || 1;

    function saveState() {
        const p = new URLSearchParams(location.search);
        const set = (key, value) => value ? p.set(key, value) : p.delete(key);
        set('q', filter.value.trim());
        set('suggestion', suggestion.value);
        set('inactive', inactive.checked ? '1' : '');
        set('page', page > 1 ? String(page) : '');
        p.delete('refresh');
        const query = p.toString();
        history.replaceState(null, '', location.pathname + (query ? '?' + query : ''));
        const exportLink = document.getElementById('export');
        if (exportLink) {
            // The export uses the same filters (not the page)
            p.delete('page');
            const exportQuery = p.toString();
            exportLink.href = exportLink.dataset.base + (exportQuery ? '?' + exportQuery : '');
        }
    }

    function shownRows() {
        const q = filter.value.trim().toLowerCase();
        return rows.filter(r => (inactive.checked || r.dataset.inactive === '0') &&
            (!suggestion.value || r.dataset.suggested === suggestion.value) &&
            (!q || r.textContent.toLowerCase().includes(q)));
    }

    function render() {
        const shown = shownRows();
        const pages = Math.max(1, Math.ceil(shown.length / PAGE));
        page = Math.max(1, Math.min(page, pages));
        saveState();
        rows.forEach(r => r.style.display = 'none');
        shown.slice((page - 1) * PAGE, page * PAGE).forEach(r => r.style.display = '');
        document.getElementById('count').textContent = shown.length + ' of ' + rows.length + ' shown';
        document.getElementById('selected').textContent = ticked() + ' selected';
        document.getElementById('pageinfo').textContent = 'Page ' + page + ' of ' + pages;
        document.getElementById('prev').disabled = page <= 1;
        document.getElementById('next').disabled = page >= pages;
    }
    [filter, suggestion, inactive].forEach(e => e.addEventListener('input', () => { page = 1; render(); }));
    document.getElementById('prev').addEventListener('click', () => { page--; render(); });
    document.getElementById('next').addEventListener('click', () => { page++; render(); });
    document.getElementById('tick-shown').addEventListener('click', () => {
        shownRows().forEach(r => { if (account(r).value.trim()) tick(r).checked = true; });
        render();
    });

    // Only the ticked rows are sent: the server limits a form to 1000 fields and the list has far more rows
    form.addEventListener('submit', () => rows.forEach(r => { if (!tick(r).checked) account(r).disabled = true; }));
    window.addEventListener('pageshow', () => rows.forEach(r => account(r).disabled = false));
    body.addEventListener('change', () => {
        document.getElementById('selected').textContent = ticked() + ' selected';
    });

    body.addEventListener('input', e => {
        if (!e.target.name || !e.target.name.startsWith('account_')) return;
        const row = e.target.closest('tr');
        if (e.target.value.trim() !== '') tick(row).checked = true;
        document.getElementById('selected').textContent = ticked() + ' selected';
        const q = e.target.value.trim();
        clearTimeout(timer);
        if (q.length < 2) return;
        timer = setTimeout(async () => {
            const response = await fetch(accountsUrl + '?q=' + encodeURIComponent(q));
            if (!response.ok) return;
            const data = await response.json();
            list.replaceChildren(...data.accounts.map(a => {
                const o = document.createElement('option');
                o.value = a.email;
                o.label = a.name + (a.team ? ' (' + a.team + ')' : '');
                return o;
            }));
        }, 250);
    });
    render();
})();
