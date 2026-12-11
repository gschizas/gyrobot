document.getElementById('select-all').addEventListener('change', function (event) {
    document.querySelectorAll('#rename-form .pick').forEach(function (box) {
        box.checked = event.target.checked;
    });
});
document.getElementById('rename-form').addEventListener('input', function (event) {
    if (event.target.type === 'text') {
        event.target.closest('tr').querySelector('.pick').checked = true;
    }
});
document.getElementById('rename-form').addEventListener('submit', function (event) {
    const count = document.querySelectorAll('#rename-form .pick:checked').length;
    if (!count || !confirm('Rename ' + count + ' account(s) to the directory name?')) {
        event.preventDefault();
    }
});
