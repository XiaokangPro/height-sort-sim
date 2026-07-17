"""Real TCP ZeroMQ integration tests for the Stage-4 visual scene service."""

from __future__ import annotations

import socket
import tempfile
import time
import unittest
from pathlib import Path
from typing import Callable

from shared.communication import CommunicationNode, NetworkEvent, NodeSettings
from visual_app.service import VisualApplicationService, build_scene
from visual_app.simulation import BoxKind


def _free_ports(count: int) -> list[int]:
    reservations: list[socket.socket] = []
    try:
        for _ in range(count):
            reservation = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            reservation.bind(("127.0.0.1", 0))
            reservations.append(reservation)
        return [int(item.getsockname()[1]) for item in reservations]
    finally:
        for reservation in reservations:
            reservation.close()


def _wait_until(predicate: Callable[[], bool], timeout_s: float = 5.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition was not met before timeout")


class VisualStage4IntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        ports = _free_ports(6)
        names = ("plc_app", "robot_app", "visual_app")
        command = {name: f"tcp://127.0.0.1:{ports[index]}" for index, name in enumerate(names)}
        state = {
            name: f"tcp://127.0.0.1:{ports[index + 3]}" for index, name in enumerate(names)
        }
        settings = {
            name: NodeSettings(
                app_name=name,
                command_bind=command[name],
                state_bind=state[name],
                command_connect=command,
                state_connect=state,
                heartbeat_interval_s=0.05,
                heartbeat_timeout_s=0.5,
                command_timeout_s=0.5,
                command_max_attempts=3,
                poll_interval_ms=3,
                dedup_cache_size=128,
                log_directory=Path(self.temp.name) / "messages",
                dedup_state_path=Path(self.temp.name) / "dedup" / f"{name}.json",
            )
            for name in names
        }
        self.plc = CommunicationNode(settings["plc_app"])
        self.robot = CommunicationNode(settings["robot_app"])
        self.visual = CommunicationNode(settings["visual_app"])
        self.nodes = (self.plc, self.robot, self.visual)
        for node in self.nodes:
            node.start()
        self.scene = build_scene()
        self.service = VisualApplicationService(self.visual, self.scene)
        _wait_until(
            lambda: all(
                peer.state == "在线" for peer in self.visual.snapshot().peers.values()
            )
        )

    def tearDown(self) -> None:
        for node in reversed(self.nodes):
            node.stop()
        self.temp.cleanup()

    def _tick_until(self, predicate: Callable[[], bool], timeout_s: float = 5.0) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            self.service.tick(self.scene.config.fixed_step_s)
            if predicate():
                return
            time.sleep(0.001)
        raise AssertionError("visual service condition was not met")

    @staticmethod
    def _drain_type(node: CommunicationNode, message_type: str) -> list[NetworkEvent]:
        return [
            event for event in node.drain_events(500) if event.envelope.type == message_type
        ]

    def _publish_robot_frame(
        self,
        trace_id: str,
        joints: tuple[float, ...],
        tcp: tuple[float, float, float],
        gripper: str,
    ) -> None:
        self.robot.publish_state(
            "robot.joint_state",
            {"position_rad": list(joints), "velocity_rad_s": [0.0] * 6},
            trace_id=trace_id,
        )
        self.robot.publish_state(
            "robot.tcp_state",
            {
                "position_m": list(tcp),
                "quaternion_xyzw": [0.0, 0.70710678, 0.0, 0.70710678],
            },
            trace_id=trace_id,
        )
        self.robot.publish_state(
            "robot.gripper_state",
            {"state": gripper, "width_m": 0.02 if gripper == "closed" else 0.08, "attached_box_id": None},
            trace_id=trace_id,
        )
        self.robot.publish_state(
            "robot.execution_state",
            {"state": "Busy", "program_number": 1, "done": False, "fault_code": None},
            trace_id=trace_id,
        )

    def test_sensor_robot_attachment_release_and_target_over_real_zmq(self) -> None:
        trace_id = self.service.spawn_box(BoxKind.HIGH)
        plc_events: list[NetworkEvent] = []

        def loading_received() -> bool:
            plc_events.extend(self.plc.drain_events(500))
            types = {event.envelope.type for event in plc_events}
            return {"sensor.height_detected", "sensor.loading_complete"}.issubset(types)

        self._tick_until(loading_received)
        height = next(
            event for event in plc_events if event.envelope.type == "sensor.height_detected"
        )
        self.assertTrue(bool(height.envelope.payload["is_high"]))
        self.assertEqual(height.envelope.trace_id, trace_id)

        changed_joints = list(self.scene.geometry.home_joints)
        changed_joints[0] += 0.25
        pick = self.scene.geometry.named_tcp["pick_tcp"]
        self._publish_robot_frame(trace_id, tuple(changed_joints), pick.position_m, "closed")
        self._tick_until(
            lambda: bool(self.scene.snapshot().box and self.scene.snapshot().box.attached)
        )
        self.assertEqual(self.scene.snapshot().robot_joints[0], changed_joints[0])

        place = self.scene.geometry.named_tcp["right_place_tcp"]
        self._publish_robot_frame(trace_id, tuple(changed_joints), place.position_m, "closed")
        self._tick_until(
            lambda: bool(
                self.scene.snapshot().box
                and abs(self.scene.snapshot().box.position_m[1] - place.position_m[1]) < 0.13
            )
        )
        self._publish_robot_frame(trace_id, tuple(changed_joints), place.position_m, "open")
        target_events: list[NetworkEvent] = []

        def target_received() -> bool:
            target_events.extend(self.plc.drain_events(500))
            return any(event.envelope.type == "sensor.target_reached" for event in target_events)

        self._tick_until(target_received)
        target = next(
            event for event in target_events if event.envelope.type == "sensor.target_reached"
        )
        self.assertEqual(target.envelope.payload["target"], "right")
        self.assertEqual(target.envelope.trace_id, trace_id)
        self.assertFalse(self.scene.snapshot().box.attached)  # type: ignore[union-attr]


if __name__ == "__main__":
    unittest.main()
