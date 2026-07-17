"""Typed protocol envelope and message factory."""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Final, Mapping

SCHEMA_VERSION: Final = "1.0"
APP_NAMES: Final = ("plc_app", "robot_app", "visual_app")
TARGET_NAMES: Final = (*APP_NAMES, "broadcast")


@dataclass(frozen=True, slots=True)
class MessageEnvelope:
    schema_version: str
    message_id: str
    trace_id: str
    source: str
    target: str
    type: str
    timestamp_ms: int
    sequence: int
    payload: Mapping[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "message_id": self.message_id,
            "trace_id": self.trace_id,
            "source": self.source,
            "target": self.target,
            "type": self.type,
            "timestamp_ms": self.timestamp_ms,
            "sequence": self.sequence,
            "payload": dict(self.payload),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> MessageEnvelope:
        return cls(
            schema_version=str(value["schema_version"]),
            message_id=str(value["message_id"]),
            trace_id=str(value["trace_id"]),
            source=str(value["source"]),
            target=str(value["target"]),
            type=str(value["type"]),
            timestamp_ms=int(value["timestamp_ms"]),
            sequence=int(value["sequence"]),
            payload=dict(value["payload"]),
        )


class MessageFactory:
    """Create envelopes with process-local monotonic sequence numbers."""

    def __init__(self, source: str) -> None:
        if source not in APP_NAMES:
            raise ValueError(f"Unsupported source: {source}")
        self.source = source
        self.process_session_id = str(uuid.uuid4())
        self.started_monotonic = time.monotonic()
        self._sequence = 0
        self._lock = threading.Lock()

    def create(
        self,
        message_type: str,
        target: str,
        payload: Mapping[str, Any],
        *,
        trace_id: str | None = None,
    ) -> MessageEnvelope:
        if target not in TARGET_NAMES:
            raise ValueError(f"Unsupported target: {target}")
        with self._lock:
            sequence = self._sequence
            self._sequence += 1
        return MessageEnvelope(
            schema_version=SCHEMA_VERSION,
            message_id=str(uuid.uuid4()),
            trace_id=trace_id or str(uuid.uuid4()),
            source=self.source,
            target=target,
            type=message_type,
            timestamp_ms=time.time_ns() // 1_000_000,
            sequence=sequence,
            payload=dict(payload),
        )

    def heartbeat(self, local_state: str = "Running") -> MessageEnvelope:
        return self.create(
            "system.heartbeat",
            "broadcast",
            {
                "process_session_id": self.process_session_id,
                "uptime_ms": int((time.monotonic() - self.started_monotonic) * 1000),
                "local_state": local_state,
            },
            trace_id=self.process_session_id,
        )

