"""JSON Lines recording primitives used by nodes and replay tools."""

from __future__ import annotations

import base64
import json
import time
from pathlib import Path
from typing import Any, Iterator, TextIO

from .model import MessageEnvelope


class MessageRecorder:
    """Append validated messages and rejected raw frames to one JSONL file."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._stream: TextIO = path.open("a", encoding="utf-8", buffering=1)

    def record_message(
        self, direction: str, transport: str, envelope: MessageEnvelope
    ) -> None:
        self._write(
            {
                "recorded_timestamp_ms": time.time_ns() // 1_000_000,
                "direction": direction,
                "transport": transport,
                "valid": True,
                "envelope": envelope.to_dict(),
            }
        )

    def record_invalid(self, direction: str, transport: str, raw: bytes, error: str) -> None:
        self._write(
            {
                "recorded_timestamp_ms": time.time_ns() // 1_000_000,
                "direction": direction,
                "transport": transport,
                "valid": False,
                "error": error,
                "raw_base64": base64.b64encode(raw).decode("ascii"),
            }
        )

    def _write(self, value: dict[str, Any]) -> None:
        self._stream.write(
            json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            + "\n"
        )

    def close(self) -> None:
        if not self._stream.closed:
            self._stream.close()

    def __enter__(self) -> MessageRecorder:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()


def read_records(path: Path) -> Iterator[dict[str, Any]]:
    """Yield well-formed record objects and report line numbers on failure."""
    with path.open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            try:
                value: Any = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid record JSON at line {line_number}: {exc}") from exc
            if not isinstance(value, dict):
                raise ValueError(f"Record at line {line_number} must be an object")
            yield value

