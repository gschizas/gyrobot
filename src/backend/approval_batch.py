"""Collecting the outcome of a batch of approvals (``approvals approve 92-95``, ``approve all``) so that a few
messages are sent instead of several per request. A batch of one request reads exactly like a single approval.

This module only builds the texts; ``commands.approvals`` sends them.
"""
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field


def compress_ids(ids: Iterable[int]) -> str:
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
    return ', '.join(str(a) if a == b else f'{a}-{b}' for a, b in parts)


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
