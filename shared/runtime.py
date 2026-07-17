"""Common startup check used by all independent entry points."""

from __future__ import annotations

import json
import platform
from typing import Any

from shared.config import load_json_config
from shared.logging import configure_json_logging
from shared.protocol import MessageFactory, ProtocolCodec


def run_phase1_check(
    app_name: str,
    *,
    phase: int = 1,
    status: str = "communication_ready",
) -> int:
    """Validate configuration, protocol schemas, and installed communication stack."""
    endpoints = load_json_config("config/endpoints.json")
    runtime = load_json_config("config/runtime.json")
    robot = load_json_config("config/robot.json")
    logger = configure_json_logging(app_name, str(runtime["log_level"]))
    command: dict[str, Any] = endpoints["command"]
    state: dict[str, Any] = endpoints["state"]
    if app_name not in command or app_name not in state:
        raise KeyError(f"No endpoints configured for {app_name}")
    if len(robot["joints"]) != 6:
        raise ValueError("Robot configuration must contain exactly six joints")
    codec = ProtocolCodec()
    factory = MessageFactory(app_name)
    codec.encode(factory.heartbeat("Check"))
    report = {
        "app": app_name,
        "phase": phase,
        "status": status,
        "python": platform.python_version(),
        "command_endpoint": command[app_name]["connect"],
        "state_endpoint": state[app_name]["connect"],
        "schema_message_types": len(codec.message_types),
    }
    logger.info(
        f"phase-{phase} startup check passed", extra={"app": app_name, "event": "check"}
    )
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0


run_phase0_check = run_phase1_check
