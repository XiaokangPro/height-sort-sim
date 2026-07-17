"""Real TCP ZeroMQ integration tests for the Stage-3 robot service."""

from __future__ import annotations

import socket
import tempfile
import time
import unittest
from pathlib import Path
from typing import Callable

from robot_app.robot import RobotState
from robot_app.service import (
    RobotApplicationService,
    RobotCommandGate,
    build_robot_controller,
)
from shared.communication import CommunicationNode, NetworkEvent, NodeSettings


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


class RobotStage3IntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        ports = _free_ports(6)
        names = ("plc_app", "robot_app", "visual_app")
        command = {name: f"tcp://127.0.0.1:{ports[index]}" for index, name in enumerate(names)}
        state = {
            name: f"tcp://127.0.0.1:{ports[index + 3]}" for index, name in enumerate(names)
        }
        self.settings = {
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
        self.controller = build_robot_controller()
        gate = RobotCommandGate(self.controller)
        self.plc = CommunicationNode(self.settings["plc_app"])
        self.visual = CommunicationNode(self.settings["visual_app"])
        self.robot = CommunicationNode(
            self.settings["robot_app"], command_acceptor=gate.accept
        )
        self.nodes = (self.plc, self.robot, self.visual)
        for node in self.nodes:
            node.start()
        self.service = RobotApplicationService(
            self.robot, self.controller, publish_hz=5.0
        )
        _wait_until(
            lambda: all(
                peer.state == "在线" for peer in self.robot.snapshot().peers.values()
            )
        )

    def tearDown(self) -> None:
        for node in reversed(self.nodes):
            node.stop()
        self.temp.cleanup()

    @staticmethod
    def _take_events(
        node: CommunicationNode, message_type: str, expected: int = 1
    ) -> list[NetworkEvent]:
        found: list[NetworkEvent] = []
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and len(found) < expected:
            found.extend(
                event
                for event in node.drain_events(500)
                if event.envelope.type == message_type
            )
            if len(found) < expected:
                time.sleep(0.01)
        return found

    def test_ack_gate_busy_rejection_and_continuous_state_publication(self) -> None:
        trace_id = "77777777-7777-4777-8777-777777777777"
        self.plc.send_command(
            "robot_app", "robot.start", {"program_number": 1}, trace_id=trace_id
        )
        accepted_ack = self._take_events(self.plc, "robot.command_ack")
        self.assertEqual(len(accepted_ack), 1)
        self.assertTrue(bool(accepted_ack[0].envelope.payload["accepted"]))
        self.assertEqual(self.controller.state, RobotState.BUSY)

        self.plc.send_command(
            "robot_app",
            "robot.start",
            {"program_number": 2},
            trace_id="88888888-8888-4888-8888-888888888888",
        )
        rejected_ack = self._take_events(self.plc, "robot.command_ack")
        self.assertEqual(len(rejected_ack), 1)
        self.assertFalse(bool(rejected_ack[0].envelope.payload["accepted"]))
        self.assertIn("not Ready", str(rejected_ack[0].envelope.payload["reason"]))

        for index in range(30000):
            self.service.tick(0.02)
            if index % 25 == 0:
                time.sleep(0.001)
            if self.controller.state in (RobotState.DONE, RobotState.FAULT):
                break
        self.assertEqual(self.controller.state, RobotState.DONE)

        received: list[NetworkEvent] = []

        def all_state_types_received() -> bool:
            received.extend(self.visual.drain_events(1000))
            types = {event.envelope.type for event in received}
            done_seen = any(
                event.envelope.type == "robot.execution_state"
                and bool(event.envelope.payload["done"])
                for event in received
            )
            return done_seen and {
                "robot.joint_state",
                "robot.tcp_state",
                "robot.gripper_state",
            }.issubset(types)

        _wait_until(all_state_types_received)
        execution_events = [
            event for event in received if event.envelope.type == "robot.execution_state"
        ]
        joint_events = [event for event in received if event.envelope.type == "robot.joint_state"]
        tcp_events = [event for event in received if event.envelope.type == "robot.tcp_state"]
        gripper_events = [
            event for event in received if event.envelope.type == "robot.gripper_state"
        ]
        self.assertTrue(any(bool(event.envelope.payload["done"]) for event in execution_events))
        self.assertTrue(joint_events)
        self.assertTrue(tcp_events)
        self.assertTrue(gripper_events)
        self.assertTrue(
            all(event.envelope.trace_id == trace_id for event in execution_events)
        )

    def test_plc_heartbeat_timeout_during_motion_latches_fault(self) -> None:
        self.plc.send_command(
            "robot_app",
            "robot.start",
            {"program_number": 1},
            trace_id="99999999-9999-4999-8999-999999999999",
        )
        ack = self._take_events(self.plc, "robot.command_ack")
        self.assertTrue(bool(ack[0].envelope.payload["accepted"]))
        self.assertEqual(self.controller.state, RobotState.BUSY)
        self.service.tick(0.02)
        self.plc.stop()

        def faulted() -> bool:
            self.service.tick(0.02)
            return self.controller.state == RobotState.FAULT

        _wait_until(faulted, timeout_s=3.0)
        snapshot = self.controller.snapshot()
        self.assertEqual(snapshot.fault_code, "COMM_TIMEOUT")
        self.assertFalse(snapshot.done)


if __name__ == "__main__":
    unittest.main()
