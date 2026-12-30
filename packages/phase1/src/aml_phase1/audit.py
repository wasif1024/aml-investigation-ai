import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any


def entry_digest(
    sequence: int,
    timestamp: str,
    event_type: str,
    payload: dict[str, Any],
    previous_hash: str,
) -> str:
    """The SHA-256 of one entry's canonical JSON; shared by append, verify and AUD-02."""
    canonical = json.dumps(
        {
            "sequence": sequence,
            "timestamp": timestamp,
            "event_type": event_type,
            "payload": payload,
            "previous_hash": previous_hash,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class AuditEntry:
    sequence: int
    timestamp: str
    event_type: str
    payload: dict[str, Any]
    previous_hash: str
    hash: str


class HashChainedAuditLog:
    genesis_hash = "0" * 64

    def __init__(self):
        self._entries: list[AuditEntry] = []

    @property
    def entries(self) -> tuple[AuditEntry, ...]:
        return tuple(self._entries)

    def append(self, event_type: str, payload: dict[str, Any]) -> AuditEntry:
        previous_hash = self._entries[-1].hash if self._entries else self.genesis_hash
        timestamp = datetime.now(UTC).isoformat()
        sequence = len(self._entries) + 1
        digest = entry_digest(sequence, timestamp, event_type, payload, previous_hash)
        entry = AuditEntry(
            sequence,
            timestamp,
            event_type,
            payload,
            previous_hash,
            digest,
        )
        self._entries.append(entry)
        return entry

    def verify(self) -> bool:
        previous_hash = self.genesis_hash
        for entry in self._entries:
            if entry.previous_hash != previous_hash:
                return False
            if entry.hash != entry_digest(
                entry.sequence,
                entry.timestamp,
                entry.event_type,
                entry.payload,
                entry.previous_hash,
            ):
                return False
            previous_hash = entry.hash
        return True
