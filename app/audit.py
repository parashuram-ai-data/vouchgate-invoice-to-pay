"""Append-only, hash-chained audit log.

Every agent action, tool call, human decision, role denial, and posting
is an event. Each event carries the hash of the previous event, so
editing or deleting any historical event breaks the chain and is
detected by ``verify``. This is what lets internal audit answer "who
approved this payment, based on what evidence?" months later — and what
makes the results section authentic rather than asserted.
"""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import UTC, datetime

from app.contracts import AuditEvent

GENESIS_HASH = "0" * 64


def _event_hash(seq: int, timestamp: datetime, event_type: str, actor: str,
                submission_id: str | None, details: dict, prev_hash: str) -> str:
    canonical = json.dumps(
        {"seq": seq, "timestamp": timestamp.isoformat(), "event_type": event_type,
         "actor": actor, "submission_id": submission_id, "details": details,
         "prev_hash": prev_hash},
        sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


class AuditLog:
    def __init__(self) -> None:
        self._events: list[AuditEvent] = []
        self._lock = threading.Lock()

    def append(self, event_type: str, actor: str,
               submission_id: str | None = None,
               details: dict | None = None) -> AuditEvent:
        with self._lock:
            seq = len(self._events) + 1
            timestamp = datetime.now(UTC)
            prev_hash = self._events[-1].event_hash if self._events else GENESIS_HASH
            details = details or {}
            event = AuditEvent(
                seq=seq, timestamp=timestamp, event_type=event_type, actor=actor,
                submission_id=submission_id, details=details, prev_hash=prev_hash,
                event_hash=_event_hash(seq, timestamp, event_type, actor,
                                       submission_id, details, prev_hash))
            self._events.append(event)
            return event

    @property
    def events(self) -> list[AuditEvent]:
        return list(self._events)

    def for_invoice(self, submission_id: str) -> list[AuditEvent]:
        """Audit drill-down: full trail for one invoice, in order."""
        return [e for e in self._events if e.submission_id == submission_id]

    def verify(self) -> bool:
        """Recompute the chain; False means history was tampered with."""
        prev_hash = GENESIS_HASH
        for event in self._events:
            if event.prev_hash != prev_hash:
                return False
            expected = _event_hash(event.seq, event.timestamp, event.event_type,
                                   event.actor, event.submission_id,
                                   event.details, event.prev_hash)
            if expected != event.event_hash:
                return False
            prev_hash = event.event_hash
        return True

    def __len__(self) -> int:
        return len(self._events)
