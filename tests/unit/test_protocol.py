"""Unit tests for protocol models, schemas, and recording."""

from __future__ import annotations

import json
import tempfile
import unittest
import uuid
from pathlib import Path

from shared.protocol import MessageEnvelope, MessageFactory, ProtocolCodec, ProtocolValidationError
from shared.protocol.recording import MessageRecorder, read_records
from tools.message_replay import inspect_log


class ProtocolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.codec = ProtocolCodec()
        self.factory = MessageFactory("plc_app")

    def test_round_trip_preserves_envelope(self) -> None:
        message = self.factory.create("robot.start", "robot_app", {"program_number": 1})
        self.assertEqual(self.codec.decode(self.codec.encode(message)), message)

    def test_factory_populates_ids_time_and_sequence(self) -> None:
        first = self.factory.create("robot.start", "robot_app", {"program_number": 1})
        second = self.factory.create("robot.start", "robot_app", {"program_number": 2})
        uuid.UUID(first.message_id)
        uuid.UUID(first.trace_id)
        self.assertEqual(second.sequence, first.sequence + 1)
        self.assertGreater(first.timestamp_ms, 0)

    def test_invalid_json_and_invalid_payload_are_rejected(self) -> None:
        with self.assertRaises(ProtocolValidationError):
            self.codec.decode(b"{not-json")
        invalid = self.factory.create("robot.start", "robot_app", {"program_number": 99})
        with self.assertRaises(ProtocolValidationError):
            self.codec.encode(invalid)

    def test_extra_envelope_property_is_rejected(self) -> None:
        value = self.factory.heartbeat().to_dict()
        value["unexpected"] = True
        with self.assertRaises(ProtocolValidationError):
            self.codec.validate(value)

    def test_every_catalog_type_has_payload_schema(self) -> None:
        envelope_schema = json.loads(
            (Path(__file__).resolve().parents[2] / "shared/protocol/schemas/envelope.schema.json").read_text("utf-8")
        )
        self.assertEqual(
            set(envelope_schema["properties"]["type"]["enum"]),
            set(self.codec.message_types),
        )

    def test_message_recorder_round_trip(self) -> None:
        message = self.factory.create("robot.start", "robot_app", {"program_number": 1})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "messages.jsonl"
            with MessageRecorder(path) as recorder:
                recorder.record_message("outbound", "req", message)
                recorder.record_invalid("inbound", "rep", b"bad", "invalid")
            records = list(read_records(path))
            summary = inspect_log(path)
        self.assertEqual(len(records), 2)
        restored = MessageEnvelope.from_dict(records[0]["envelope"])
        self.assertEqual(restored, message)
        self.assertFalse(records[1]["valid"])
        self.assertEqual(summary.valid_records, 1)
        self.assertEqual(summary.invalid_records, 1)


if __name__ == "__main__":
    unittest.main()
