(function () {
    const PAGE = 50;
    const form = document.getElementById('rename-form');
    const body = document.querySelector('#names tbody');
    const rows = Array.from(body.rows);
    const filter = document.getElementById('filter');
    let page = 1, sortCol = 0, sortDir = 1;

    const text = (row, col) => {
        const input = row.cells[col].querySelector('input[type=text]');
        return (input ? input.value : row.cells[col].textContent).trim().toLowerCase();
    };
    const picked = () => rows.filter(r => r.querySelector('.pick').checked);

    TableFilter.bind(filter, 'q');
    const columns = TableFilter.columns(document.getElementById('names'),
        {text, skip: [0], onChange: () => { page = 1; render(); }});
    page = parseInt(TableFilter.read('page'), 10) || 1;
    if (TableFilter.read('sort')) {
        sortCol = parseInt(TableFilter.read('sort'), 10) || 0;
        sortDir = TableFilter.read('dir') === 'desc' ? -1 : 1;
    }

    const matching = () => {
        const q = filter.value.trim().toLowerCase();
        return rows.filter(r => columns.matches(r) && (!q || [1, 2, 3, 4, 5, 6].some(c => text(r, c).includes(q))));
    };

    function render() {
        const shown = matching();
        if (sortCol) {
            shown.sort((a, b) => {
                const x = text(a, sortCol), y = text(b, sortCol);
                return (x < y ? -1 : x > y ? 1 : 0) * sortDir;
            });
        }
        const pages = Math.max(1, Math.ceil(shown.length / PAGE));
        page = Math.max(1, Math.min(page, pages));
        TableFilter.save('page', page > 1 ? String(page) : '');
        TableFilter.save('sort', sortCol ? String(sortCol) : '');
        TableFilter.save('dir', sortCol ? (sortDir === 1 ? 'asc' : 'desc') : '');
        rows.forEach(r => r.style.display = 'none');
        shown.slice((page - 1) * PAGE, page * PAGE).forEach(r => { r.style.display = ''; body.appendChild(r); });
        document.getElementById('count').textContent = shown.length + ' of ' + rows.length + ' shown';
        document.getElementById('picked').textContent = picked().length + ' selected';
        document.getElementById('pageinfo').textContent = 'Page ' + page + ' of ' + pages;
        document.getElementById('prev').disabled = page <= 1;
        document.getElementById('next').disabled = page >= pages;
    }

    filter.addEventListener('input', () => { page = 1; render(); });
    document.getElementById('prev').addEventListener('click', () => { page--; render(); });
    document.getElementById('next').addEventListener('click', () => { page++; render(); });
    document.querySelectorAll('[data-sort]').forEach(a => a.addEventListener('click', e => {
        e.preventDefault();
        const col = Number(a.dataset.sort);
        sortDir = col === sortCol ? -sortDir : 1;
        sortCol = col;
        page = 1;
        render();
    }));

    // Selects (or clears) every row that matches the filters, on all pages
    document.getElementById('select-all').addEventListener('change', event => {
        matching().forEach(r => { r.querySelector('.pick').checked = event.target.checked; });
        render();
    });
    body.addEventListener('input', event => {
        if (event.target.type === 'text') {
            event.target.closest('tr').querySelector('.pick').checked = true;
        }
        document.getElementById('picked').textContent = picked().length + ' selected';
    });
    body.addEventListener('change', () => {
        document.getElementById('picked').textContent = picked().length + ' selected';
    });
    // Enter in a name must not submit the whole form by accident
    body.addEventListener('keydown', e => { if (e.key === 'Enter') e.preventDefault(); });

    // Only the selected rows are sent, as one field, so the number of rows never reaches the form field limit
    form.addEventListener('submit', event => {
        const chosen = picked();
        if (!chosen.length || !confirm('Rename ' + chosen.length + ' account(s) to the names shown?')) {
            event.preventDefault();
            return;
        }
        const changes = {};
        chosen.forEach(r => { changes[r.dataset.id] = r.querySelector('.final').value; });
        document.getElementById('changes').value = JSON.stringify(changes);
    });
    render();
})();
