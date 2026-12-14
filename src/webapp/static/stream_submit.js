// Forms marked data-stream are submitted with fetch and their result list is filled in row by row as the server
// queues each request (NDJSON, see webapp/streaming.py), instead of waiting for the whole page.
// window.submitForm(form) is what the validating scripts call instead of form.submit().
(function () {
    function el(tag, className, text) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
    }

    function renderRow(row) {
        const item = el('li', row.ok ? 'ok' : 'failed');
        item.appendChild(el('strong', '', (row.ok ? '\u2705 ' : '\u274c ') + row.title));
        if (row.detail) {
            item.appendChild(document.createTextNode(' '));
            item.appendChild(el('span', 'hint', row.detail));
        }
        if (row.lines && row.lines.length) {
            const lines = el('ul');
            row.lines.forEach(line => {
                const li = el('li', line.error ? 'line-error' : '');
                li.innerHTML = line.html;
                lines.appendChild(li);
            });
            item.appendChild(lines);
        }
        return item;
    }

    function openPanel(form) {
        const main = form.closest('main') || document.body;
        Array.from(main.children).forEach(child => { if (child.tagName !== 'H1') child.style.display = 'none'; });
        const status = el('p', 'hint', 'Queuing the requests...');
        const list = el('ul', 'bulk-results');
        const footer = el('p');
        footer.style.display = 'none';
        const back = el('a', '', '\u2190 Back to the form');
        back.href = window.location.href;
        footer.appendChild(back);
        main.append(status, list, footer);
        return {status, list, footer};
    }

    async function stream(form) {
        const panel = openPanel(form);
        let count = 0, finished = false;

        function show(line) {
            const entry = el('p', 'error', line);
            panel.list.after(entry);
        }

        function handle(text) {
            const data = JSON.parse(text);
            if (data.fatal) { show(data.fatal); finished = true; return; }
            if (data.done) { finished = true; return; }
            count++;
            panel.list.appendChild(renderRow(data));
            panel.status.textContent = count + ' request(s) processed...';
        }

        try {
            const response = await fetch(form.action, {
                method: 'POST', body: new URLSearchParams(new FormData(form)), credentials: 'same-origin',
                headers: {'X-Stream': '1'}
            });
            if (response.redirected || !response.ok || !response.body) {
                show(response.redirected ? 'Your session has expired: log in again, then resubmit.'
                                         : 'The server answered ' + response.status + '.');
            } else {
                const reader = response.body.getReader();
                const decoder = new TextDecoder();
                let buffer = '';
                for (;;) {
                    const {value, done} = await reader.read();
                    if (value) buffer += decoder.decode(value, {stream: true});
                    const lines = buffer.split('\n');
                    buffer = lines.pop();
                    lines.filter(Boolean).forEach(handle);
                    if (done) break;
                }
                if (buffer.trim()) handle(buffer);
                if (!finished) show('The connection was lost. The requests listed above were queued; check the approvals before submitting again.');
            }
        } catch (ex) {
            show('The connection failed (' + ex + '). The requests listed above were queued; check the approvals before submitting again.');
        }
        panel.status.textContent = count + ' request(s) processed.';
        panel.footer.style.display = '';
    }

    window.submitForm = function (form) {
        if (form.hasAttribute('data-stream')) stream(form);
        else HTMLFormElement.prototype.submit.call(form);
    };

    // Plain submits (no validating script in between); run after the page's own handlers had their say.
    document.addEventListener('submit', event => {
        const form = event.target;
        if (event.defaultPrevented || !form.hasAttribute || !form.hasAttribute('data-stream')) return;
        event.preventDefault();
        stream(form);
    });
})();
