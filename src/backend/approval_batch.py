"""Collecting the outcome of a batch of approvals (``approvals approve 92-95``, ``approve all``) so that a few
messages are sent instead of several per request. A batch of one request reads exactly like a single approval.

This module only builds the texts; ``commands.approvals`` sends them.
"""
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime


def compress_ids(ids: Iterable[int], separator: str = ', ') -> str:
    """``[92, 93, 94, 97]`` -> ``'92-94, 97'`` (sorted, consecutive ids as ranges)."""
    ordered = sorted(set(ids))
    parts, start, previous = [], None, None
    for one_id in ordered:
        if start is None:
            start = previous = one_id
        elif one_id == previous + 1:
            previous = one_id
        else:
            parts.append((start, previous))
            start = previous = one_id
    if start is not None:
        parts.append((start, previous))
    return separator.join(str(a) if a == b else f'{a}-{b}' for a, b in parts)


def _ids(rows: list[dict]) -> str:
    return compress_ids(row['id'] for row in rows)


def _plural(count: int) -> str:
    return 'request' if count == 1 else 'requests'


@dataclass
class Batch:
    """What a run of ``approvals approve`` / ``approvals reject`` did."""
    approver: str
    reason: str = ''
    approved: list[dict] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    failed: list[tuple[dict, str]] = field(default_factory=list)  # (request row, error text)
    problems: list[str] = field(default_factory=list)  # not found, already decided, own request

    def approver_messages(self) -> list[tuple[str, bool]]:
        """``(text, is_error)`` for the approver's channel: one line per outcome, details only for failures."""
        messages = []
        if self.problems:
            messages.append(('\n'.join(self.problems), True))
        if self.approved:
            n = len(self.approved)
            messages.append((f":white_check_mark: Request *#{self.approved[0]['id']}* approved and executed."
                             if n == 1 else
                             f":white_check_mark: {n} requests approved and executed: *#{_ids(self.approved)}*.",
                             False))
        if self.rejected:
            n = len(self.rejected)
            messages.append((f":no_entry: Request *#{self.rejected[0]['id']}* rejected." if n == 1 else
                             f":no_entry: {n} requests rejected: *#{_ids(self.rejected)}*.", False))
        for row, error in self.failed:
            messages.append((f":x: Request *#{row['id']}* approved but execution failed:\n```\n{error}\n```", True))
        return messages

    def requester_messages(self, channel_of: Callable[[dict], str | None]) -> dict[str, str]:
        """One message per requester channel, listing that channel's requests (``channel_of`` gives the channel
        a request's requester is told in, or None for nobody)."""
        grouped: dict[str, dict[str, list[dict]]] = {}
        for outcome, rows in (('approved', self.approved), ('rejected', self.rejected)):
            for row in rows:
                if channel := channel_of(row):
                    grouped.setdefault(channel, {}).setdefault(outcome, []).append(row)
        suffix = f"\nReason: {self.reason}" if self.reason else ''
        texts = {}
        for channel, outcomes in grouped.items():
            sections = []
            for outcome, rows in outcomes.items():
                icon, verb, tail = ((':white_check_mark:', 'approved and executed', '') if outcome == 'approved'
                                    else (':no_entry:', 'rejected', suffix))
                if len(rows) == 1:
                    sections.append(f"{icon} Your request *#{rows[0]['id']}* ({rows[0]['summary']}) was {verb}.{tail}")
                else:
                    lines = '\n'.join(f"• *#{row['id']}* {row['summary']}" for row in rows)
                    sections.append(f"{icon} Your {len(rows)} requests were {verb}:{tail}\n{lines}")
            texts[channel] = '\n'.join(sections)
        return texts

    def digest_rows(self) -> list[dict]:
        """One row per decided request for the decision digest email; only failures carry details."""
        rows = [{'id': r['id'], 'summary': r['summary'], 'requested_by': r.get('requested_by_name', ''),
                 'decision': 'Approved', 'detail': ''} for r in self.approved]
        rows += [{'id': r['id'], 'summary': r['summary'], 'requested_by': r.get('requested_by_name', ''),
                  'decision': 'Rejected', 'detail': self.reason} for r in self.rejected]
        rows += [{'id': r['id'], 'summary': r['summary'], 'requested_by': r.get('requested_by_name', ''),
                  'decision': 'Failed', 'detail': error} for r, error in self.failed]
        return sorted(rows, key=lambda row: row['id'])

    def channel_messages(self) -> list[str]:
        """The lines for the approvals notification channel (one per outcome)."""
        messages = []
        for rows, icon, verb in ((self.approved, ':white_check_mark:', 'approved'),
                                 (self.rejected, ':no_entry:', 'rejected')):
            if not rows:
                continue
            suffix = f"\nReason: {self.reason}" if verb == 'rejected' and self.reason else ''
            if len(rows) == 1:
                messages.append(f"{icon} Request *#{rows[0]['id']}* ({rows[0]['summary']}) "
                                f"{verb} by {self.approver}.{suffix}")
            else:
                messages.append(f"{icon} {len(rows)} {_plural(len(rows))} {verb} by {self.approver}: "
                                f"*#{_ids(rows)}*.{suffix}")
        return messages


MAX_LISTED = 25

RESULT_COLUMNS = {'Resource', 'Result'}


class ResultTables:
    """Stands in for the approver's conversation while a batch is approved: the ``Resource | Result`` tables the
    onboarding commands send for each person are merged into one table (a ``Request`` column says which), everything
    else goes straight to the real conversation."""

    def __init__(self, conversation):
        self._conversation = conversation
        self.label = ''
        self.rows: list[dict] = []

    def __getattr__(self, name):
        return getattr(self._conversation, name)

    def send_table(self, title, table, *args, **kwargs):
        if table and all(set(row) == RESULT_COLUMNS for row in table):
            request = f"{self.label}: {title}" if title else self.label
            self.rows.extend({'Request': request, **row} for row in table)
        else:
            self._conversation.send_table(title, table, *args, **kwargs)

    def flush(self) -> None:
        if self.rows:
            self._conversation.send_table(title='Results', table=self.rows)
            self.rows = []


@dataclass
class QueuedRequest:
    request_id: int
    summary: str
    params: dict
    requester: str | None
    requester_name: str
    bot_name: str
    notice: bool
    command: str = ''
    created_at: datetime = field(default_factory=datetime.now)

    def as_row(self) -> dict:
        """The same shape as a row of the ``approval_requests`` table, for :func:`request_table`."""
        return {'id': self.request_id, 'created_at': self.created_at, 'requested_by_name': self.requester_name,
                'command': self.command, 'summary': self.summary}


def request_table(rows: Iterable[dict], with_status: bool = False) -> list[dict]:
    """The table of approval requests shared by ``approvals list`` and the notify-channel notice; ``rows`` are
    ``approval_requests`` rows (see :meth:`QueuedRequest.as_row`)."""
    return [{
        'ID': row['id'],
        'When': row['created_at'].strftime('%Y-%m-%d %H:%M'),
        **({'Status': row['status']} if with_status else {}),
        'Requested by': row['requested_by_name'],
        'Command': row['command'],
        'Summary': row['summary'],
    } for row in rows]


@dataclass
class QueueBatch:
    """Requests queued while a ``queue_batch()`` block is active; flushed as one notification and one email."""
    requests: list[QueuedRequest] = field(default_factory=list)

    def channel_header(self) -> str | None:
        """The line above the table: how many requests and how to approve them."""
        if not self.requests:
            return None
        ids = compress_ids(r.request_id for r in self.requests)
        spaced = compress_ids((r.request_id for r in self.requests), ' ')
        noun = 'request' if len(self.requests) == 1 else 'requests'
        return (f":inbox_tray: {len(self.requests)} new approval {noun} *#{ids}*. "
                f"Use `{self.requests[0].bot_name} approvals approve {spaced}` to approve.")

    def channel_rows(self) -> list[dict]:
        """Every request; a long table becomes an Excel file in the chat platform's ``send_table``."""
        return request_table(r.as_row() for r in self.requests)

    def channel_message(self) -> str | None:
        """The plain-text form of the notification, for when no table can be sent."""
        if not self.requests:
            return None
        first = self.requests[0]
        if len(self.requests) == 1:
            return (f":inbox_tray: New approval request *#{first.request_id}*: {first.summary}\n"
                    f"Use `{first.bot_name} approvals approve {first.request_id}` to approve.")
        ids = [r.request_id for r in self.requests]
        lines = [f"• *#{r.request_id}* {r.summary}" for r in self.requests[:MAX_LISTED]]
        if len(self.requests) > MAX_LISTED:
            lines.append(f"… and {len(self.requests) - MAX_LISTED} more")
        return (f":inbox_tray: {len(ids)} new approval requests *#{compress_ids(ids)}*:\n" + '\n'.join(lines) +
                f"\nUse `{first.bot_name} approvals approve {compress_ids(ids, ' ')}` to approve.")


_current: ContextVar[QueueBatch | None] = ContextVar('approval_queue_batch', default=None)


def active_queue_batch() -> QueueBatch | None:
    return _current.get()


@contextmanager
def queue_batch(flush: Callable[[QueueBatch], None]):
    """Collect the requests queued in the block (nesting joins the outer batch); call ``flush`` once at the end."""
    if _current.get() is not None:
        yield _current.get()
        return
    batch = QueueBatch()
    token = _current.set(batch)
    try:
        yield batch
    finally:
        _current.reset(token)
        if batch.requests:
            flush(batch)


