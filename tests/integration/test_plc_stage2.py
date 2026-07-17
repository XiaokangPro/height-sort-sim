"""Real TCP integration tests for the phase-2 PLC service."""

from __future__ import annotations

import socket
import tempfile
import time
import unittest
from pathlib import Path
from typing import Callable

from plc_app.service import PLCApplicationService
from shared.communication import CommunicationNode, NetworkEvent, NodeSettings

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


class PLCStage2IntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        ports = _free_ports(6)
        names = ("plc_app", "robot_app", "visual_app")
        command = {name: f"tcp://127.0.0.1:{ports[index]}" for index, name in enumerate(names)}
        state = {
            name: f"tcp://127.0.0.1:{ports[index + 3]}" for index, name in enumerate(names)
        }
        self.nodes = {
            name: CommunicationNode(
                NodeSettings(
                    app_name=name,
                    command_bind=command[name],
                    state_bind=state[name],
                    command_connect=command,
                    state_connect=state,
                    heartbeat_interval_s=0.05,
                    heartbeat_timeout_s=0.3,
                    command_timeout_s=0.15,
                    command_max_attempts=3,
                    poll_interval_ms=5,
                    dedup_cache_size=64,
                    log_directory=Path(self.temp.name) / "messages",
                    dedup_state_path=Path(self.temp.name) / "dedup" / f"{name}.json",
                )
            )
            for name in names
        }
        for node in self.nodes.values():
            node.start()
        _wait_until(
            lambda: all(
                peer.state == "在线"
                for peer in self.nodes["plc_app"].snapshot().peers.values()
            )
        )
        self.service = PLCApplicationService.from_st_file(
            self.nodes["plc_app"],
            PROJECT_ROOT / "plc_app" / "examples" / "height_sort.st",
            scan_period_s=0.02,
            scan_log_path=Path(self.temp.name) / "plc-scans.jsonl",
        )

    def tearDown(self) -> None:
        self.service.close()
        for node in reversed(tuple(self.nodes.values())):
            node.stop()
        self.temp.cleanup()

    def _service_until(self, predicate: Callable[[], bool], timeout_s: float = 5.0) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            self.service.tick_once()
            if predicate():
                return
            time.sleep(0.02)
        raise AssertionError("PLC service condition was not met before timeout")

    @staticmethod
    def _events(node: CommunicationNode, event_type: str) -> list[NetworkEvent]:
        return [event for event in node.drain_events(200) if event.envelope.type == event_type]

    def _start_box(self, box_id: str, is_high: bool, trace_id: str) -> int:
        visual = self.nodes["visual_app"]
        visual.send_command(
            "plc_app",
            "sensor.height_detected",
            {
                "sensor_id": "height-stage2",
                "box_id": box_id,
                "height_m": 0.30 if is_high else 0.12,
                "is_high": is_high,
            },
            trace_id=trace_id,
        )
        visual.send_command(
            "plc_app",
            "sensor.loading_complete",
            {"box_id": box_id, "complete": True},
            trace_id=trace_id,
        )
        robot = self.nodes["robot_app"]
        starts: list[NetworkEvent] = []

        def received_start() -> bool:
            starts.extend(self._events(robot, "robot.start"))
            return bool(starts)

        self._service_until(received_start)
        return int(starts[0].envelope.payload["program_number"])

    def _finish_box(self, box_id: str, direction: str, program: int, trace_id: str) -> None:
        robot = self.nodes["robot_app"]
        visual = self.nodes["visual_app"]
        robot.publish_state(
            "robot.execution_state",
            {"state": "Done", "program_number": program, "done": True, "fault_code": None},
            trace_id=trace_id,
        )
        for _ in range(5):
            self.service.tick_once()
            time.sleep(0.02)
        self.assertFalse(self._events(visual, "cycle.complete"))

        visual.send_command(
            "plc_app",
            "sensor.target_reached",
            {"box_id": box_id, "target": direction, "reached": True},
            trace_id=trace_id,
        )
        completed: list[NetworkEvent] = []

        def received_completion() -> bool:
            completed.extend(self._events(visual, "cycle.complete"))
            return bool(completed)

        self._service_until(received_completion)
        self.assertEqual(completed[0].envelope.trace_id, trace_id)
        self.assertEqual(completed[0].envelope.payload["direction"], direction)

    def test_high_then_low_cycles_over_real_zmq(self) -> None:
        high_trace = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        self.assertEqual(self._start_box("B-HIGH", True, high_trace), 1)
        self._finish_box("B-HIGH", "right", 1, high_trace)

        self.service.reset_cycle()
        low_trace = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
        self.assertEqual(self._start_box("B-LOW", False, low_trace), 2)
        self._finish_box("B-LOW", "left", 2, low_trace)


if __name__ == "__main__":
    unittest.main()
