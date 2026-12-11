// The selector of which accounts to list: reloads the page with ?show=<key>
document.querySelectorAll('[data-show]').forEach(button => button.addEventListener('click', () => {
    if (button.getAttribute('aria-checked') !== 'true') {
        location.search = '?show=' + encodeURIComponent(button.dataset.show);
    }
}));
