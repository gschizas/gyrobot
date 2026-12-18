"""What the "link existing X to an account" pages (Crowd users, JetBrains licenses) have in common."""
from dataclasses import dataclass
from typing import Callable

from webapp.streaming import row_view


@dataclass(frozen=True)
class LinkPage:
    """The fixed text and routes of one page. ``columns`` are the headers between the tick box and the account."""
    source: str  # as in "Refresh from <source>"
    heading: str
    intro: str  # trusted HTML written here, never user input
    filter_placeholder: str
    columns: tuple[str, ...]
    field: str  # the name of the tick boxes
    table_id: str
    form_route: str
    submit_route: str
    command: tuple[str, ...]  # the chat command, followed by the account and the item
    items_label: str  # "users" / "licenses"
    empty_message: str
    pick_error: str
    show_inactive: bool = False
    export_route: str = ''  # an Excel export of the (filtered) rows, when set


def link_row(key: str, cells: list, suggestion: str | None, matched_by: str | None, inactive: bool = False) -> dict:
    """One table row; a cell is a text or a ``(text, note)`` pair (the note is shown in small print)."""
    return {'key': key, 'cells': [c if isinstance(c, tuple) else (c, '') for c in cells],
            'suggestion': suggestion or '', 'matched_by': matched_by or '', 'inactive': inactive}


def page_context(page: LinkPage, user: str, load: Callable[[], list[dict]], to_rows: Callable[[list[dict]], list[dict]],
                 logger) -> dict:
    """The template context; a failing source is reported on the page instead of failing it."""
    rows, error = [], None
    try:
        rows = to_rows(load())
    except Exception as ex:
        logger.warning(f"Failed to list the {page.items_label} of {page.source}: {ex!r}")
        error = f'Could not load the {page.source} {page.items_label} ({ex}).'
    return {'user': user, 'page': page, 'rows': rows, 'error': error}


def export_rows(page: LinkPage, rows: list[dict], q: str = '', suggestion: str = '',
                inactive: bool = True) -> list[dict]:
    """The rows the page shows with these filters (as its script applies them), as dicts for an Excel sheet."""
    q = q.strip().lower()
    result = []
    for row in rows:
        text = ' '.join(f'{cell} {note}' for cell, note in row['cells']).lower()
        if (row['inactive'] and not inactive) or (q and q not in text):
            continue
        if suggestion and bool(row['suggestion']) != (suggestion == 'yes'):
            continue
        item = {column: cell for column, (cell, _) in zip(page.columns, row['cells'])}
        item['Suggested account'] = row['suggestion']
        item['Matched by'] = row['matched_by']
        result.append(item)
    return result


def submit_rows(page: LinkPage, form_data, user: str, run: Callable[[list[str], str], object]):
    """The result rows of a submitted page: one queued ``<command> <account> <item>`` per ticked item. ``run`` is
    ``run_as_user``."""
    for item in dict.fromkeys(form_data.getlist(page.field)):
        target = (form_data.get(f'account_{item}') or '').strip()
        if not target:
            yield row_view(item, error=page.pick_error)
        else:
            yield row_view(item, f"\u2192 {target}", run([*page.command, target, item], user))
