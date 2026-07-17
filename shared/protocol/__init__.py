"""Shared executable protocol models and validation."""

from .model import APP_NAMES, MessageEnvelope, MessageFactory
from .validation import ProtocolCodec, ProtocolValidationError

__all__ = [
    "APP_NAMES",
    "MessageEnvelope",
    "MessageFactory",
    "ProtocolCodec",
    "ProtocolValidationError",
]
