(function () {
    const root = document.getElementById('dashboard');
    const pool = document.getElementById('link-pool');
    const target = document.getElementById('categories');
    const select = document.getElementById('view-select');
    if (!root || !pool || !target || !select) return;

    const orders = JSON.parse(root.dataset.orders);
    const items = Array.from(pool.children);
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const STORE = 'dashboard-view';

    function positions() {
        const map = new Map();
        items.forEach(li => {
            if (li.isConnected && li.closest('#categories')) map.set(li, li.getBoundingClientRect());
        });
        return map;
    }

    function render(view, animate) {
        const before = animate && !reduced ? positions() : new Map();
        const groups = new Map(orders[view].map(name => [name, []]));
        items.forEach(li => {
            const group = groups.get(li.dataset[view]);
            if (group) group.push(li);
        });
        target.replaceChildren();
        groups.forEach((lis, name) => {
            // Hide a category when none of its links is available to the user
            if (!lis.some(li => !li.querySelector('.link-disabled'))) return;
            const card = document.createElement('section');
            card.className = 'category' + (animate && !reduced ? ' entering' : '');
            const heading = document.createElement('h2');
            heading.textContent = name;
            const list = document.createElement('ul');
            list.className = 'actions';
            lis.forEach(li => list.appendChild(li));
            card.append(heading, list);
            target.appendChild(card);
        });
        before.forEach((old, li) => {
            const now = li.getBoundingClientRect();
            const dx = old.left - now.left;
            const dy = old.top - now.top;
            if (!dx && !dy) return;
            li.animate(
                [{transform: `translate(${dx}px, ${dy}px)`}, {transform: 'none'}],
                {duration: 450, easing: 'ease-in-out'});
        });
    }

    let view = localStorage.getItem(STORE);
    if (!orders[view]) view = 'task';
    select.value = view;
    render(view, false);
    select.addEventListener('change', () => {
        localStorage.setItem(STORE, select.value);
        render(select.value, true);
    });
})();
