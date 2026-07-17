"""Headless communication process used for diagnostics and restart tests."""

from __future__ import annotations

import math
import time

from shared.communication import CommunicationNode, NodeSettings
from shared.logging import configure_json_logging


def run_headless(app_name: str, duration_s: float = 0.0) -> int:
    node = CommunicationNode(
        NodeSettings.from_project_config(app_name), configure_json_logging(app_name)
    )
    node.start()
    started = time.monotonic()
    next_joint = started
    next_sensor = started + 1.0
    try:
        while duration_s <= 0 or time.monotonic() - started < duration_s:
            now = time.monotonic()
            if app_name == "robot_app" and now >= next_joint:
                elapsed = now - started
                node.publish_state(
                    "robot.joint_state",
                    {
                        "position_rad": [0.2 * math.sin(elapsed + i * 0.2) for i in range(6)],
                        "velocity_rad_s": [0.2 * math.cos(elapsed + i * 0.2) for i in range(6)],
                    },
                    trace_id=node.factory.process_session_id,
                )
                next_joint = now + 0.1
            if app_name == "visual_app" and now >= next_sensor:
                peer = node.snapshot().peers.get("plc_app")
                if peer is not None and peer.state == "在线":
                    node.send_command(
                        "plc_app",
                        "sensor.height_detected",
                        {
                            "sensor_id": "headless-demo",
                            "box_id": f"headless-{int((now - started) * 1000)}",
                            "height_m": 0.3,
                            "is_high": True,
                        },
                    )
                next_sensor = now + 5.0
            time.sleep(0.02)
    except KeyboardInterrupt:
        pass
    finally:
        node.stop()
    return 0
