"""Phase-0 structure, configuration, schema, and process smoke tests."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Phase0SkeletonTests(unittest.TestCase):
    def test_required_directories_exist(self) -> None:
        required = (
            "config",
            "docs",
            "shared/protocol",
            "shared/config",
            "shared/logging",
            "plc_app",
            "robot_app",
            "visual_app",
            "tools",
            "scripts",
            "tests/unit",
            "tests/integration",
            "tests/end_to_end",
            "third_party",
        )
        for relative_path in required:
            with self.subTest(path=relative_path):
                self.assertTrue((PROJECT_ROOT / relative_path).is_dir())

    def test_configuration_is_valid_json(self) -> None:
        for name in ("endpoints.json", "runtime.json", "robot.json"):
            with self.subTest(name=name):
                value: Any = json.loads((PROJECT_ROOT / "config" / name).read_text("utf-8"))
                self.assertIsInstance(value, dict)
                self.assertEqual(value["schema_version"], "1.0")

    def test_robot_has_six_unique_joints_and_program_mapping(self) -> None:
        robot: dict[str, Any] = json.loads(
            (PROJECT_ROOT / "config" / "robot.json").read_text("utf-8")
        )
        joints: list[dict[str, Any]] = robot["joints"]
        self.assertEqual(len(joints), 6)
        self.assertEqual(len({joint["name"] for joint in joints}), 6)
        self.assertEqual(robot["programs"], {"1": "right", "2": "left"})

    def test_envelope_schema_lists_all_required_message_types(self) -> None:
        schema: dict[str, Any] = json.loads(
            (
                PROJECT_ROOT
                / "shared"
                / "protocol"
                / "schemas"
                / "envelope.schema.json"
            ).read_text("utf-8")
        )
        actual = set(schema["properties"]["type"]["enum"])
        expected = {
            "system.heartbeat",
            "system.ready",
            "system.fault",
            "system.reset",
            "system.command_ack",
            "scene.spawn_box",
            "sensor.height_detected",
            "sensor.loading_complete",
            "sensor.target_reached",
            "plc.sort_decision",
            "robot.start",
            "robot.command_ack",
            "robot.joint_state",
            "robot.tcp_state",
            "robot.gripper_state",
            "robot.execution_state",
            "cycle.complete",
        }
        self.assertEqual(actual, expected)

    def test_each_application_has_independent_check_entrypoint(self) -> None:
        for app_name in ("plc_app", "robot_app", "visual_app"):
            with self.subTest(app=app_name):
                result = subprocess.run(
                    [sys.executable, "-m", app_name, "--check"],
                    cwd=PROJECT_ROOT,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=False,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                report: dict[str, Any] = json.loads(result.stdout.strip())
                self.assertEqual(report["app"], app_name)
                self.assertEqual(report["status"], "communication_ready")


if __name__ == "__main__":
    unittest.main()
