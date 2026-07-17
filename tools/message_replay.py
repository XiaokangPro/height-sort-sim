"""Inspect message logs or replay recorded REQ commands to live applications."""

from __future__ import annotations

import argparse
import dataclasses
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import zmq

from shared.protocol import MessageEnvelope, MessageFactory, ProtocolCodec, ProtocolValidationError
from shared.protocol.recording import read_records


@dataclass(frozen=True, slots=True)
class ReplaySummary:
    valid_records: int
    invalid_records: int
    replayed_commands: int
    failed_commands: int
    skipped_records: int


def inspect_log(path: Path) -> ReplaySummary:
    codec = ProtocolCodec()
    valid = 0
    invalid = 0
    skipped = 0
    for record in read_records(path):
        if not record.get("valid", False):
            invalid += 1
            continue
        try:
            codec.validate(record["envelope"])
            valid += 1
        except (ProtocolValidationError, KeyError, TypeError):
            invalid += 1
    return ReplaySummary(valid, invalid, 0, 0, skipped)


def replay_commands(
    path: Path,
    command_endpoints: Mapping[str, str],
    *,
    renew_ids: bool = False,
    speed: float = 0.0,
    timeout_ms: int = 2000,
    only_message_id: str | None = None,
) -> ReplaySummary:
    codec = ProtocolCodec()
    context = zmq.Context()
    sockets: dict[str, zmq.Socket[bytes]] = {}
    factories: dict[str, MessageFactory] = {}
    valid = invalid = replayed = failed = skipped = 0
    previous_timestamp: int | None = None
    try:
        for record in read_records(path):
            if not record.get("valid", False):
                invalid += 1
                continue
            try:
                envelope = codec.validate(record["envelope"])
                valid += 1
            except (ProtocolValidationError, KeyError, TypeError):
                invalid += 1
                continue
            if record.get("direction") != "outbound" or record.get("transport") != "req":
                skipped += 1
                continue
            if only_message_id is not None and envelope.message_id != only_message_id:
                skipped += 1
                continue
            if envelope.target not in command_endpoints:
                skipped += 1
                continue
            if renew_ids:
                factory = factories.setdefault(envelope.source, MessageFactory(envelope.source))
                envelope = factory.create(
                    envelope.type,
                    envelope.target,
                    envelope.payload,
                    trace_id=envelope.trace_id,
                )
            timestamp = int(record.get("recorded_timestamp_ms", 0))
            if speed > 0 and previous_timestamp is not None:
                delay = max(0.0, (timestamp - previous_timestamp) / 1000.0 / speed)
                if delay:
                    time.sleep(delay)
            previous_timestamp = timestamp

            socket = sockets.get(envelope.target)
            if socket is None:
                socket = context.socket(zmq.REQ)
                socket.setsockopt(zmq.LINGER, 0)
                socket.connect(command_endpoints[envelope.target])
                sockets[envelope.target] = socket
            socket.send(codec.encode(envelope))
            if not socket.poll(timeout_ms, zmq.POLLIN):
                failed += 1
                socket.close(0)
                sockets.pop(envelope.target, None)
                continue
            try:
                ack = codec.decode(socket.recv())
                if ack.type not in ("system.command_ack", "robot.command_ack"):
                    raise ProtocolValidationError(f"Unexpected ACK type {ack.type}")
                if not bool(ack.payload["accepted"]):
                    raise ProtocolValidationError(str(ack.payload["reason"]))
                replayed += 1
            except ProtocolValidationError:
                failed += 1
    finally:
        for socket in sockets.values():
            socket.close(0)
        context.term()
    return ReplaySummary(valid, invalid, replayed, failed, skipped)


def _load_endpoints(path: Path) -> dict[str, str]:
    value: Any = json.loads(path.read_text(encoding="utf-8"))
    return {name: str(endpoint["connect"]) for name, endpoint in value["command"].items()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    inspect_parser = subparsers.add_parser("inspect", help="validate and summarize a JSONL log")
    inspect_parser.add_argument("log", type=Path)
    replay_parser = subparsers.add_parser("replay", help="replay outbound REQ commands")
    replay_parser.add_argument("log", type=Path)
    replay_parser.add_argument("--endpoints", type=Path, default=Path("config/endpoints.json"))
    replay_parser.add_argument("--renew-ids", action="store_true")
    replay_parser.add_argument("--speed", type=float, default=0.0)
    replay_parser.add_argument("--timeout-ms", type=int, default=2000)
    args = parser.parse_args()
    if args.action == "inspect":
        summary = inspect_log(args.log)
    else:
        summary = replay_commands(
            args.log,
            _load_endpoints(args.endpoints),
            renew_ids=args.renew_ids,
            speed=args.speed,
            timeout_ms=args.timeout_ms,
        )
    print(json.dumps(dataclasses.asdict(summary), ensure_ascii=False, sort_keys=True))
    return 1 if summary.invalid_records or summary.failed_commands else 0


if __name__ == "__main__":
    raise SystemExit(main())
