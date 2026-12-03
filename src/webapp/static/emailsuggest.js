// Typeahead for every email input (input[name="email"], type text) of a page: asks the directory (the suggest
// route given in data-url of this script) after a pause in typing, and lists the matches under the input with the
// person's name and Greek name. The server decides when enough was typed (it knows the account prefixes).
// Picking a suggestion fills the address and fires "change", so the directory verification of the form runs.
(function () {
    const URL = document.currentScript.dataset.url;
    const SPINNER = new window.URL('spinner.svg', document.currentScript.src).href;
    const SELECTOR = 'input[name="email"][type="text"], input[data-email-suggest]';
    const DELAY_MS = 300;
    const box = document.createElement('ul');
    box.className = 'email-suggest';
    box.hidden = true;
    box.setAttribute('role', 'listbox');
    const style = document.createElement('style');
    style.textContent = `
        .email-suggest { position: absolute; z-index: 50; margin: 0; padding: 0; list-style: none; background: #fff;
            border: 1px solid #d0d7de; border-radius: 6px; box-shadow: 0 4px 12px rgba(0,0,0,.15); max-height: 18rem;
            overflow-y: auto; font-size: 0.9rem; }
        .email-suggest li { padding: 0.3rem 0.6rem; cursor: pointer; }
        .email-suggest li.active, .email-suggest li:hover { background: #ddf4ff; }
        .email-suggest .sub { color: #57606a; font-size: 0.8rem; display: block; }
        .email-suggest .warn { color: #9a6700; }
        input.suggest-busy { background: url("${SPINNER}") no-repeat right 0.5rem center; }`;
    document.head.appendChild(style);
    document.body.appendChild(box);

    let input = null;
    let timer = null;
    let controller = null;
    let active = -1;

    function hide() {
        box.hidden = true;
        box.textContent = '';
        active = -1;
    }

    function pick(mail) {
        if (!input) return;
        input.value = mail;
        const target = input;
        hide();
        target.dispatchEvent(new Event('change', { bubbles: true }));
    }

    function highlight(index) {
        const items = box.children;
        if (!items.length) return;
        active = (index + items.length) % items.length;
        Array.from(items).forEach(function (li, i) { li.classList.toggle('active', i === active); });
        items[active].scrollIntoView({ block: 'nearest' });
    }

    function show(people) {
        box.textContent = '';
        active = -1;
        if (!people.length) { box.hidden = true; return; }
        people.forEach(function (p) {
            const li = document.createElement('li');
            li.setAttribute('role', 'option');
            li.dataset.mail = p.mail;
            const name = ((p.given_name || '') + ' ' + (p.surname || '')).trim();
            li.append(document.createTextNode(p.mail));
            const sub = document.createElement('span');
            sub.className = 'sub';
            sub.textContent = [name, p.greek_name].filter(Boolean).join(' · ');
            if (p.mismatch) {
                const warn = document.createElement('span');
                warn.className = 'warn';
                warn.textContent = ' ⚠ the Greek name suggests ' + p.expected_name;
                sub.appendChild(warn);
            }
            li.appendChild(sub);
            // mousedown, not click: the input would lose focus (and close the list) first
            li.addEventListener('mousedown', function (event) { event.preventDefault(); pick(p.mail); });
            box.appendChild(li);
        });
        const rect = input.getBoundingClientRect();
        box.style.left = (rect.left + window.scrollX) + 'px';
        box.style.top = (rect.bottom + window.scrollY + 2) + 'px';
        box.style.minWidth = rect.width + 'px';
        box.hidden = false;
    }

    async function search(target) {
        const text = target.value.trim();
        if (controller) controller.abort();
        if (!text) { hide(); return; }
        const mine = new AbortController();
        controller = mine;
        target.classList.add('suggest-busy');
        try {
            const response = await fetch(URL + '?q=' + encodeURIComponent(text), { signal: mine.signal });
            if (!response.ok) { console.warn('Email suggestions failed: HTTP ' + response.status); hide(); return; }
            const data = await response.json();
            if (target === input && target.value.trim() === text && document.activeElement === target) {
                show(data.wait ? [] : data.people);
            }
        } catch (err) {
            if (err.name !== 'AbortError') hide();
        } finally {
            if (controller === mine) target.classList.remove('suggest-busy');
        }
    }

    document.addEventListener('focusin', function (event) {
        if (event.target.matches(SELECTOR)) event.target.setAttribute('autocomplete', 'off');
    });

    document.addEventListener('input', function (event) {
        if (!event.target.matches(SELECTOR)) return;
        input = event.target;
        clearTimeout(timer);
        timer = setTimeout(function () { search(input); }, DELAY_MS);
    });

    document.addEventListener('keydown', function (event) {
        if (box.hidden || !event.target.matches(SELECTOR)) return;
        if (event.key === 'ArrowDown') { event.preventDefault(); highlight(active + 1); }
        else if (event.key === 'ArrowUp') { event.preventDefault(); highlight(active - 1); }
        else if (event.key === 'Escape') { hide(); }
        else if (event.key === 'Enter' && active >= 0) { event.preventDefault(); pick(box.children[active].dataset.mail); }
    });

    document.addEventListener('focusout', function (event) {
        if (event.target.matches(SELECTOR)) { clearTimeout(timer); hide(); }
    });
})();
