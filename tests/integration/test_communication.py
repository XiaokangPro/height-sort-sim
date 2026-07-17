"""Real TCP ZeroMQ integration tests for phase 1."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Callable

import zmq

from shared.communication import CommunicationNode, NetworkEvent, NodeSettings
from shared.protocol import ProtocolCodec
from tools.message_replay import replay_commands

PROJECT_ROOT = Path(__file__).resolve().parents[2]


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
        time.sleep(0.02)
    raise AssertionError("condition was not met before timeout")


class CommunicationIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        ports = _free_ports(6)
        self.command = {
            name: f"tcp://127.0.0.1:{ports[index]}"
            for index, name in enumerate(("plc_app", "robot_app", "visual_app"))
        }
        self.state = {
            name: f"tcp://127.0.0.1:{ports[index + 3]}"
            for index, name in enumerate(("plc_app", "robot_app", "visual_app"))
        }
        self.settings = {
            name: NodeSettings(
                app_name=name,
                command_bind=self.command[name],
                state_bind=self.state[name],
                command_connect=self.command,
                state_connect=self.state,
                heartbeat_interval_s=0.05,
                heartbeat_timeout_s=0.3,
                command_timeout_s=0.15,
                command_max_attempts=3,
                poll_interval_ms=5,
                dedup_cache_size=64,
                log_directory=Path(self.temp.name) / "logs",
            )
            for name in ("plc_app", "robot_app", "visual_app")
        }
        self.nodes: list[CommunicationNode] = []

    def tearDown(self) -> None:
        for node in reversed(self.nodes):
            try:
                node.stop()
            except TimeoutError:
                pass
        self.temp.cleanup()

    def _start(self, name: str) -> CommunicationNode:
        node = CommunicationNode(self.settings[name])
        node.start()
        self.nodes.append(node)
        return node

    def _online(self, node: CommunicationNode, peers: set[str]) -> bool:
        snapshot = node.snapshot()
        return all(snapshot.peers[peer].state == "在线" for peer in peers)

    @staticmethod
    def _take_events(
        node: CommunicationNode, event_type: str, expected: int = 1
    ) -> list[NetworkEvent]:
        found: list[NetworkEvent] = []
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and len(found) < expected:
            found.extend(
                event for event in node.drain_events() if event.envelope.type == event_type
            )
            if len(found) < expected:
                time.sleep(0.02)
        return found

    def test_arbitrary_start_order_commands_state_sensor_invalid_and_duplicate(self) -> None:
        visual = self._start("visual_app")
        plc = self._start("plc_app")
        robot = self._start("robot_app")
        _wait_until(lambda: self._online(plc, {"robot_app", "visual_app"}))

        command = plc.send_command("robot_app", "robot.start", {"program_number": 1})
        robot_events = self._take_events(robot, "robot.start")
        ack_events = self._take_events(plc, "robot.command_ack")
        self.assertEqual(len(robot_events), 1)
        self.assertEqual(robot_events[0].envelope.payload["program_number"], 1)
        self.assertEqual(ack_events[0].envelope.payload["command_message_id"], command.message_id)

        replay_summary = replay_commands(
            plc.record_path,
            self.command,
            renew_ids=True,
            only_message_id=command.message_id,
        )
        self.assertEqual(replay_summary.replayed_commands, 1)
        self.assertEqual(len(self._take_events(robot, "robot.start")), 1)

        duplicate = plc.factory.create("robot.start", "robot_app", {"program_number": 1})
        plc.send_command_envelope(duplicate)
        plc.send_command_envelope(duplicate)
        delivered = self._take_events(robot, "robot.start")
        duplicate_acks = self._take_events(plc, "robot.command_ack", expected=2)
        self.assertEqual(len(delivered), 1)
        self.assertEqual(len(duplicate_acks), 2)
        self.assertTrue(any(bool(event.envelope.payload["duplicate"]) for event in duplicate_acks))

        robot.publish_state(
            "robot.joint_state",
            {"position_rad": [0.1] * 6, "velocity_rad_s": [0.0] * 6},
        )
        joint_events = self._take_events(visual, "robot.joint_state")
        self.assertEqual(joint_events[0].envelope.payload["position_rad"], [0.1] * 6)

        visual.send_command(
            "plc_app",
            "sensor.height_detected",
            {"sensor_id": "S1", "box_id": "B1", "height_m": 0.3, "is_high": True},
        )
        sensor_events = self._take_events(plc, "sensor.height_detected")
        self.assertEqual(sensor_events[0].envelope.payload["box_id"], "B1")
        self.assertEqual(len(self._take_events(visual, "system.command_ack")), 1)

        context = zmq.Context()
        raw_request = context.socket(zmq.REQ)
        raw_request.setsockopt(zmq.LINGER, 0)
        raw_request.connect(self.command["plc_app"])
        raw_request.send(b"{invalid-json")
        self.assertTrue(raw_request.poll(2000, zmq.POLLIN))
        nack = ProtocolCodec().decode(raw_request.recv())
        self.assertEqual(nack.type, "system.command_ack")
        self.assertFalse(nack.payload["accepted"])
        raw_request.close(0)
        context.term()
        _wait_until(lambda: plc.snapshot().invalid_count >= 1)

    def test_each_application_timeout_and_restart_recovers(self) -> None:
        nodes = {name: self._start(name) for name in ("plc_app", "robot_app", "visual_app")}
        _wait_until(
            lambda: all(
                self._online(node, set(nodes) - {name}) for name, node in nodes.items()
            )
        )
        observers = {
            "plc_app": "robot_app",
            "robot_app": "plc_app",
            "visual_app": "plc_app",
        }
        for target, observer_name in observers.items():
            observer = nodes[observer_name]
            old_session = observer.snapshot().peers[target].process_session_id
            old_node = nodes[target]
            old_node.stop()
            self.nodes.remove(old_node)
            _wait_until(lambda: observer.snapshot().peers[target].state == "超时")
            nodes[target] = self._start(target)
            _wait_until(
                lambda: observer.snapshot().peers[target].state == "在线"
                and observer.snapshot().peers[target].process_session_id != old_session
            )

        nodes["plc_app"].send_command(
            "robot_app", "robot.start", {"program_number": 1}
        )
        self.assertEqual(len(self._take_events(nodes["robot_app"], "robot.start")), 1)
        self.assertEqual(len(self._take_events(nodes["plc_app"], "robot.command_ack")), 1)

    def test_duplicate_command_is_not_redelivered_after_receiver_restart(self) -> None:
        plc = self._start("plc_app")
        robot = self._start("robot_app")
        _wait_until(lambda: self._online(plc, {"robot_app"}))
        command = plc.factory.create("robot.start", "robot_app", {"program_number": 1})
        plc.send_command_envelope(command)
        self.assertEqual(len(self._take_events(robot, "robot.start")), 1)
        self.assertEqual(len(self._take_events(plc, "robot.command_ack")), 1)

        robot.stop()
        self.nodes.remove(robot)
        replacement = self._start("robot_app")
        _wait_until(lambda: plc.snapshot().peers["robot_app"].state == "在线")
        plc.send_command_envelope(command)
        duplicate_ack = self._take_events(plc, "robot.command_ack")
        self.assertEqual(replacement.drain_events(), [])
        self.assertEqual(len(duplicate_ack), 1)
        self.assertTrue(bool(duplicate_ack[0].envelope.payload["duplicate"]))

    def test_send_api_does_not_block_when_peer_is_absent(self) -> None:
        plc = self._start("plc_app")
        started = time.monotonic()
        plc.send_command("robot_app", "robot.start", {"program_number": 1})
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.05)

    def test_abnormal_subprocess_exit_and_restart_is_detected(self) -> None:
        plc = self._start("plc_app")
        endpoint_document = {
            "schema_version": "1.0",
            "command": {
                name: {"bind": self.command[name], "connect": self.command[name]}
                for name in self.command
            },
            "state": {
                name: {"bind": self.state[name], "connect": self.state[name]}
                for name in self.state
            },
            "heartbeat_interval_ms": 50,
            "heartbeat_timeout_ms": 300,
            "command_timeout_ms": 150,
            "command_max_attempts": 3,
            "poll_interval_ms": 5,
            "dedup_cache_size": 64,
        }
        endpoint_path = Path(self.temp.name) / "endpoints.json"
        endpoint_path.write_text(json.dumps(endpoint_document), encoding="utf-8")
        env = os.environ.copy()
        env["HEIGHT_SORT_ENDPOINTS_FILE"] = str(endpoint_path)
        env["HEIGHT_SORT_LOG_DIRECTORY"] = str(Path(self.temp.name) / "subprocess-logs")

        def start_robot() -> subprocess.Popen[str]:
            return subprocess.Popen(
                [sys.executable, "-m", "robot_app", "--headless"],
                cwd=PROJECT_ROOT,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                text=True,
            )

        process = start_robot()
        try:
            _wait_until(
                lambda: plc.snapshot().peers["robot_app"].state == "在线",
                timeout_s=15.0,
            )
            first_session = plc.snapshot().peers["robot_app"].process_session_id
            process.kill()
            process.wait(timeout=5)
            _wait_until(lambda: plc.snapshot().peers["robot_app"].state == "超时")
            process = start_robot()
            _wait_until(
                lambda: plc.snapshot().peers["robot_app"].state == "在线"
                and plc.snapshot().peers["robot_app"].process_session_id != first_session,
                timeout_s=15.0,
            )
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
