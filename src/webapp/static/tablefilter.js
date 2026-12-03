// Table filters that live in the URL query, so a refresh or a shared link keeps them.
window.TableFilter = (function () {
    const read = key => new URLSearchParams(location.search).get(key) || '';

    function save(key, value) {
        const p = new URLSearchParams(location.search);
        if (value) { p.set(key, value); } else { p.delete(key); }
        const query = p.toString();
        history.replaceState(null, '', location.pathname + (query ? '?' + query : ''));
    }

    // Restores the element from the URL and keeps the URL in step with it
    function bind(el, key) {
        const value = read(key);
        if (el.type === 'checkbox') {
            el.checked = value === '1';
        } else if (value) {
            el.value = value;
        }
        el.addEventListener('input', () => save(key, el.type === 'checkbox' ? (el.checked ? '1' : '') : el.value.trim()));
    }

    // Adds a row of filter inputs under the header, one per column (except `skip`).
    // `text(row, col)` gives the lowercase text a filter is matched against.
    function columns(table, options) {
        const skip = options.skip || [];
        const text = options.text || ((row, col) => row.cells[col].textContent.toLowerCase());
        const header = table.tHead.rows[0];
        const filterRow = table.tHead.insertRow();
        const inputs = [];
        Array.from(header.cells).forEach((th, col) => {
            const cell = filterRow.insertCell();
            if (skip.includes(col)) { return; }
            const input = document.createElement('input');
            input.type = 'search';
            input.size = 10;
            input.placeholder = 'filter';
            input.setAttribute('aria-label', 'Filter ' + th.textContent.trim());
            bind(input, 'c' + col);
            input.addEventListener('input', options.onChange);
            cell.appendChild(input);
            inputs.push([col, input]);
        });
        return {
            matches: row => inputs.every(([col, input]) => {
                const value = input.value.trim().toLowerCase();
                return !value || text(row, col).includes(value);
            })
        };
    }

    return {read, save, bind, columns};
})();
