"""JSON encoding and strict schema validation."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping

import fastjsonschema

from .model import MessageEnvelope

SCHEMA_DIRECTORY = Path(__file__).resolve().parent / "schemas"


class ProtocolValidationError(ValueError):
    """Raised when bytes, envelope, or payload do not conform to protocol 1.0."""


class ProtocolCodec:
    def __init__(self) -> None:
        envelope_schema = json.loads(
            (SCHEMA_DIRECTORY / "envelope.schema.json").read_text(encoding="utf-8")
        )
        payload_document = json.loads(
            (SCHEMA_DIRECTORY / "payloads.schema.json").read_text(encoding="utf-8")
        )
        formats = {"uuid": self._is_uuid}
        self._validate_envelope: Callable[[Any], Any] = fastjsonschema.compile(
            envelope_schema, formats=formats
        )
        self._payload_validators: dict[str, Callable[[Any], Any]] = {
            message_type: fastjsonschema.compile(schema, formats=formats)
            for message_type, schema in payload_document["$defs"].items()
        }

    @staticmethod
    def _is_uuid(value: str) -> bool:
        try:
            return str(uuid.UUID(value)) == value.lower()
        except (ValueError, AttributeError, TypeError):
            return False

    @property
    def message_types(self) -> frozenset[str]:
        return frozenset(self._payload_validators)

    def validate(self, envelope: MessageEnvelope | Mapping[str, Any]) -> MessageEnvelope:
        value = envelope.to_dict() if isinstance(envelope, MessageEnvelope) else dict(envelope)
        try:
            self._validate_envelope(value)
            validator = self._payload_validators[value["type"]]
            validator(value["payload"])
        except (fastjsonschema.JsonSchemaException, KeyError, TypeError, ValueError) as exc:
            raise ProtocolValidationError(str(exc)) from exc
        return MessageEnvelope.from_dict(value)

    def encode(self, envelope: MessageEnvelope) -> bytes:
        validated = self.validate(envelope)
        try:
            text = json.dumps(
                validated.to_dict(),
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
                sort_keys=True,
            )
        except (TypeError, ValueError) as exc:
            raise ProtocolValidationError(str(exc)) from exc
        return text.encode("utf-8")

    def decode(self, raw: bytes) -> MessageEnvelope:
        try:
            text = raw.decode("utf-8", errors="strict")
            value: Any = json.loads(text)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProtocolValidationError(f"Invalid UTF-8 JSON: {exc}") from exc
        if not isinstance(value, dict):
            raise ProtocolValidationError("Envelope JSON must be an object")
        return self.validate(value)
