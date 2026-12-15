"""Results of the bulk forms, as a plain list.

A bulk submit queues one approval request per row, which can take a while. When the page asks for it (header
``X-Stream: 1``, sent by ``static/stream_submit.js``) each row is sent as a line of JSON (NDJSON) the moment it has
been queued; otherwise the same rows are rendered at the end by ``bulk_result.html``.
"""
import asyncio
import html
import json
import logging
import re
import threading
from typing import Callable, Iterable, Optional

from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

from backend.approval import flush_queue_batch
from backend.approval_batch import queue_batch
from webapp.command_runner import CommandRunResult
from webapp.templating import templates

logger = logging.getLogger('webapp.streaming')

STREAM_HEADER = 'X-Stream'


_MRKDWN = re.compile(
    r'<(?P<url>https?://[^<>|\s]+)(?:\|(?P<label>[^<>]+))?>'
    r'|`(?P<code>[^`\n]+)`'
    r'|(?<![\w*])\*(?P<bold>(?=\S)[^*\n]+?(?<=\S))\*(?![\w*])'
    r'|(?<![\w_])_(?P<italic>(?=\S)[^_\n]+?(?<=\S))_(?![\w_])')


def mrkdwn_to_html(text: str) -> str:
    """Slack mrkdwn (bold, italic, code, links) as safe HTML; everything else is escaped."""
    def convert(m: re.Match) -> str:
        if m['url']:
            url = html.escape(m['url'])
            return f'<a href="{url}" target="_blank" rel="noopener">{html.escape(m["label"] or m["url"])}</a>'
        if m['code']:
            return f'<code>{html.escape(m["code"])}</code>'
        if m['bold']:
            return f'<strong>{html.escape(m["bold"])}</strong>'
        return f'<em>{html.escape(m["italic"])}</em>'

    parts, pos = [], 0
    for m in _MRKDWN.finditer(text):
        parts.append(html.escape(text[pos:m.start()]))
        parts.append(convert(m))
        pos = m.end()
    parts.append(html.escape(text[pos:]))
    return ''.join(parts)


def _line(text: str, error: bool = False) -> dict:
    return {'text': text, 'html': mrkdwn_to_html(text), 'error': error}


def result_lines(result: CommandRunResult) -> list[dict]:
    """What a command said, as ``{'text', 'error'}`` lines (tables flattened to one line per row)."""
    lines = []
    if not result.success:
        failure = f"Command failed (exit code {result.exit_code})"
        lines.append(_line(f"{failure}: {result.error}" if result.error else failure, True))
    for m in result.messages:
        if m['type'] == 'text':
            lines.append(_line(m['text'], bool(m.get('is_error'))))
        elif m['type'] == 'table':
            lines.extend(_line(' \u00b7 '.join(str(v) for v in row.values())) for row in m['rows'])
        elif m['type'] == 'file':
            lines.append(_line(f"File generated: {m['filename']}"))
    if not result.messages and result.output:
        lines.append(_line(result.output.strip()))
    return lines


def row_view(title: str, detail: str = '', result: Optional[CommandRunResult] = None,
             error: Optional[str] = None) -> dict:
    """One row of the list: ``error`` for a row that was rejected before running a command."""
    if error is not None:
        return {'title': title, 'detail': detail, 'ok': False, 'lines': [_line(error, True)]}
    return {'title': title, 'detail': detail, 'ok': result.success, 'lines': result_lines(result)}


def _collect(rows: Callable[[], Iterable[dict]]) -> list[dict]:
    with queue_batch(flush_queue_batch):
        return list(rows())


async def _ndjson(rows: Callable[[], Iterable[dict]]):
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()

    def put(item):
        loop.call_soon_threadsafe(queue.put_nowait, item)

    def work():
        count = 0
        try:
            # one thread for the whole run: the batch of requests is flushed (one notice, one email) at its end
            with queue_batch(flush_queue_batch):
                for view in rows():
                    count += 1
                    put(view)
            put({'done': True, 'count': count})
        except Exception as ex:
            logger.exception('A bulk submit failed')
            put({'fatal': f"Stopped after {count} row(s): {ex}"})
        put(None)

    threading.Thread(target=work, daemon=True, name='bulk-stream').start()
    while (item := await queue.get()) is not None:
        yield json.dumps(item) + '\n'


async def bulk_response(request: Request, user: str, rows: Callable[[], Iterable[dict]], *, title: str, back: str,
                        count_label: str = 'request(s) submitted', back_label: str = 'Back to the list'):
    """Answer a bulk submit; ``rows`` is a (blocking) generator of :func:`row_view` dicts."""
    if request.headers.get(STREAM_HEADER) == '1':
        return StreamingResponse(_ndjson(rows), media_type='application/x-ndjson',
                                 headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})
    views = await run_in_threadpool(_collect, rows)
    return templates.TemplateResponse(request, 'bulk_result.html', {
        'user': user, 'rows': views, 'title': title, 'count_label': count_label, 'back': back,
        'back_label': back_label})
