// Shift-click on a checkbox in a table (un)checks every visible checkbox in the column between it and the
// previously clicked one, like a mail client. Rows hidden by a filter are skipped.
(function () {
    const last = new WeakMap();  // table -> the checkbox clicked last

    function visible(box) {
        return box.getClientRects().length > 0;
    }

    document.addEventListener('click', function (event) {
        const box = event.target;
        if (!(box instanceof HTMLInputElement) || box.type !== 'checkbox') return;
        const table = box.closest('table');
        if (!table) return;
        const previous = last.get(table);
        if (event.shiftKey && previous && previous !== box && table.contains(previous)) {
            const boxes = Array.from(table.querySelectorAll('tbody input[type=checkbox]'));
            const from = boxes.indexOf(previous);
            const to = boxes.indexOf(box);
            if (from >= 0 && to >= 0) {
                const [start, end] = from < to ? [from, to] : [to, from];
                boxes.slice(start, end + 1).filter(visible).forEach(function (other) {
                    if (other.checked !== box.checked) {
                        other.checked = box.checked;
                        other.dispatchEvent(new Event('change', {bubbles: true}));
                    }
                });
            }
        }
        last.set(table, box);
    });
})();
