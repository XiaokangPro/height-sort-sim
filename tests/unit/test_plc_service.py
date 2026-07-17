"""PLC application service tests using an in-memory communication node."""

from __future__ import annotations

import tempfile
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping

from plc_app.service import PLCApplicationService
from shared.communication import NetworkEvent
from shared.protocol import MessageEnvelope, MessageFactory

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class _FakeNode:
    def __init__(self) -> None:
        self.factory = MessageFactory("plc_app")
        self.events: deque[NetworkEvent] = deque()
        self.commands: list[tuple[str, str, Mapping[str, Any], str | None]] = []
        self.states: list[tuple[str, Mapping[str, Any], str | None]] = []
        self.robot_online = True

    def drain_events(self, limit: int = 100) -> list[NetworkEvent]:
        result: list[NetworkEvent] = []
        for _ in range(limit):
            if not self.events:
                break
            result.append(self.events.popleft())
        return result

    def snapshot(self) -> Any:
        state = "在线" if self.robot_online else "超时"
        return SimpleNamespace(peers={"robot_app": SimpleNamespace(state=state)})

    def send_command(
        self,
        target: str,
        message_type: str,
        payload: Mapping[str, Any],
        *,
        trace_id: str | None = None,
    ) -> MessageEnvelope:
        self.commands.append((target, message_type, dict(payload), trace_id))
        return self.factory.create(message_type, target, payload, trace_id=trace_id)

    def publish_state(
        self,
        message_type: str,
        payload: Mapping[str, Any],
        *,
        target: str = "broadcast",
        trace_id: str | None = None,
    ) -> MessageEnvelope:
        self.states.append((message_type, dict(payload), trace_id))
        return self.factory.create(message_type, target, payload, trace_id=trace_id)


class PLCApplicationServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.node = _FakeNode()
        self.visual_factory = MessageFactory("visual_app")
        self.robot_factory = MessageFactory("robot_app")
        self.service = PLCApplicationService.from_st_file(
            self.node,
            PROJECT_ROOT / "plc_app" / "examples" / "height_sort.st",
            scan_period_s=0.02,
            scan_log_path=Path(self.temp.name) / "scan.jsonl",
        )

    def tearDown(self) -> None:
        self.service.close()
        self.temp.cleanup()

    def _push(
        self,
        factory: MessageFactory,
        message_type: str,
        payload: Mapping[str, Any],
        trace_id: str,
    ) -> None:
        envelope = factory.create(message_type, "plc_app", payload, trace_id=trace_id)
        self.node.events.append(NetworkEvent(envelope, "test"))

    def test_high_cycle_requires_done_and_matching_target(self) -> None:
        trace_id = "11111111-1111-4111-8111-111111111111"
        self._push(
            self.visual_factory,
            "sensor.height_detected",
            {"sensor_id": "H1", "box_id": "B1", "height_m": 0.30, "is_high": True},
            trace_id,
        )
        self._push(
            self.visual_factory,
            "sensor.loading_complete",
            {"box_id": "B1", "complete": True},
            trace_id,
        )
        self.service.tick_once()

        starts = [item for item in self.node.commands if item[1] == "robot.start"]
        decisions = [item for item in self.node.states if item[0] == "plc.sort_decision"]
        self.assertEqual(len(starts), 1)
        self.assertEqual(starts[0][2], {"program_number": 1})
        self.assertEqual(starts[0][3], trace_id)
        self.assertEqual(decisions[0][1], {"program_number": 1, "direction": "right"})

        self._push(
            self.robot_factory,
            "robot.execution_state",
            {"state": "Done", "program_number": 1, "done": True, "fault_code": None},
            trace_id,
        )
        self.service.tick_once()
        self.assertFalse(any(item[0] == "cycle.complete" for item in self.node.states))

        self._push(
            self.visual_factory,
            "sensor.target_reached",
            {"box_id": "B1", "target": "right", "reached": True},
            trace_id,
        )
        self.service.tick_once()
        completes = [item for item in self.node.states if item[0] == "cycle.complete"]
        self.assertEqual(len(completes), 1)
        self.assertEqual(completes[0][1], {"box_id": "B1", "direction": "right", "completed": True})

        self.service.tick_once()
        self.assertEqual(len([item for item in self.node.commands if item[1] == "robot.start"]), 1)
        self.assertEqual(len([item for item in self.node.states if item[0] == "cycle.complete"]), 1)

    def test_low_cycle_and_wrong_trace_or_target_are_rejected(self) -> None:
        trace_id = "22222222-2222-4222-8222-222222222222"
        self._push(
            self.visual_factory,
            "sensor.height_detected",
            {"sensor_id": "H1", "box_id": "B2", "height_m": 0.12, "is_high": False},
            trace_id,
        )
        self._push(
            self.visual_factory,
            "sensor.loading_complete",
            {"box_id": "B2", "complete": True},
            trace_id,
        )
        self.service.tick_once()
        self.assertEqual(self.node.commands[-1][2], {"program_number": 2})

        self._push(
            self.robot_factory,
            "robot.execution_state",
            {"state": "Done", "program_number": 2, "done": True, "fault_code": None},
            "33333333-3333-4333-8333-333333333333",
        )
        self._push(
            self.visual_factory,
            "sensor.target_reached",
            {"box_id": "B2", "target": "right", "reached": True},
            trace_id,
        )
        self.service.tick_once()
        self.assertFalse(any(item[0] == "cycle.complete" for item in self.node.states))

    def test_offline_robot_prevents_start_until_new_loading_edge(self) -> None:
        trace_id = "44444444-4444-4444-8444-444444444444"
        self.node.robot_online = False
        self._push(
            self.visual_factory,
            "sensor.height_detected",
            {"sensor_id": "H1", "box_id": "B4", "height_m": 0.30, "is_high": True},
            trace_id,
        )
        self._push(
            self.visual_factory,
            "sensor.loading_complete",
            {"box_id": "B4", "complete": True},
            trace_id,
        )
        self.service.tick_once()
        self.assertFalse(self.node.commands)

        self.node.robot_online = True
        self.service.tick_once()
        self.assertFalse(self.node.commands, "R_TRIG must not fire again while loading remains true")

    def test_rejected_robot_ack_clears_ready_and_never_completes(self) -> None:
        trace_id = "55555555-5555-4555-8555-555555555555"
        self._push(
            self.visual_factory,
            "sensor.height_detected",
            {"sensor_id": "H1", "box_id": "B5", "height_m": 0.30, "is_high": True},
            trace_id,
        )
        self._push(
            self.visual_factory,
            "sensor.loading_complete",
            {"box_id": "B5", "complete": True},
            trace_id,
        )
        self.service.tick_once()
        self._push(
            self.robot_factory,
            "robot.command_ack",
            {
                "command_message_id": "66666666-6666-4666-8666-666666666666",
                "accepted": False,
                "reason": "not ready",
                "duplicate": False,
                "program_number": 1,
            },
            trace_id,
        )
        self.service.tick_once()
        values = self.service.executor.snapshot().variables
        self.assertFalse(bool(values["robot_ready"].value))
        self.assertIn("拒绝", self.service.snapshot().last_error)
        self.assertFalse(any(item[0] == "cycle.complete" for item in self.node.states))

    def test_reset_preserves_running_scan_state(self) -> None:
        self.service.start(running=True)
        self.assertEqual(self.service.controller.state.value, "RUNNING")
        self.service.reset_cycle()
        self.assertEqual(self.service.controller.state.value, "RUNNING")

    def test_automatic_reset_allows_two_verified_cycles(self) -> None:
        self.service.close()
        self.service = PLCApplicationService.from_st_file(
            self.node,
            PROJECT_ROOT / "plc_app" / "examples" / "height_sort.st",
            scan_period_s=0.02,
            scan_log_path=Path(self.temp.name) / "auto-scan.jsonl",
            automatic_cycle_reset=True,
        )
        for index, (is_high, direction, program_number) in enumerate(
            ((True, "right", 1), (False, "left", 2)), start=1
        ):
            trace_id = f"00000000-0000-4000-8000-{index:012d}"
            box_id = f"AUTO-{index}"
            self._push(
                self.visual_factory,
                "sensor.height_detected",
                {
                    "sensor_id": "H1",
                    "box_id": box_id,
                    "height_m": 0.30 if is_high else 0.12,
                    "is_high": is_high,
                },
                trace_id,
            )
            self._push(
                self.visual_factory,
                "sensor.loading_complete",
                {"box_id": box_id, "complete": True},
                trace_id,
            )
            self.service.tick_once()
            self.assertEqual(self.node.commands[-1][2], {"program_number": program_number})
            self._push(
                self.robot_factory,
                "robot.execution_state",
                {
                    "state": "Done",
                    "program_number": program_number,
                    "done": True,
                    "fault_code": None,
                },
                trace_id,
            )
            self._push(
                self.visual_factory,
                "sensor.target_reached",
                {"box_id": box_id, "target": direction, "reached": True},
                trace_id,
            )
            self.service.tick_once()
            self.assertIsNone(self.service.snapshot().trace_id)

        self.assertEqual(self.service.snapshot().completed_cycles, 2)
        self.assertEqual(len([state for state in self.node.states if state[0] == "cycle.complete"]), 2)
        self.assertEqual(len([state for state in self.node.states if state[0] == "system.reset"]), 2)

    def test_robot_not_ready_and_missing_target_latch_faults(self) -> None:
        now = [10.0]
        self.service.close()
        self.service = PLCApplicationService.from_st_file(
            self.node,
            PROJECT_ROOT / "plc_app" / "examples" / "height_sort.st",
            scan_period_s=0.02,
            fault_timeout_s=1.0,
            clock=lambda: now[0],
        )
        self.node.robot_online = False
        trace_id = "77777777-7777-4777-8777-777777777777"
        self._push(
            self.visual_factory,
            "sensor.height_detected",
            {"sensor_id": "H1", "box_id": "B7", "height_m": 0.30, "is_high": True},
            trace_id,
        )
        self._push(
            self.visual_factory,
            "sensor.loading_complete",
            {"box_id": "B7", "complete": True},
            trace_id,
        )
        self.service.tick_once()
        now[0] += 0.6
        self._push(
            self.robot_factory,
            "robot.execution_state",
            {"state": "Done", "program_number": 2, "done": True, "fault_code": None},
            trace_id,
        )
        self.service.tick_once()
        now[0] += 0.5
        self.service.process_network()
        self.assertEqual(self.service.snapshot().fault_code, "ROBOT_NOT_READY")
        self.assertFalse(any(item[0] == "cycle.complete" for item in self.node.states))

        self.service.reset_cycle()
        self.node.robot_online = True
        trace_id = "88888888-8888-4888-8888-888888888888"
        self._push(
            self.visual_factory,
            "sensor.height_detected",
            {"sensor_id": "H1", "box_id": "B8", "height_m": 0.12, "is_high": False},
            trace_id,
        )
        self._push(
            self.visual_factory,
            "sensor.loading_complete",
            {"box_id": "B8", "complete": True},
            trace_id,
        )
        self.service.tick_once()
        self._push(
            self.robot_factory,
            "robot.execution_state",
            {"state": "Done", "program_number": 2, "done": True, "fault_code": None},
            trace_id,
        )
        self.service.tick_once()
        now[0] += 1.1
        self.service.process_network()
        self.assertEqual(self.service.snapshot().fault_code, "TARGET_TIMEOUT")
        self.assertFalse(any(item[0] == "cycle.complete" for item in self.node.states))


if __name__ == "__main__":
    unittest.main()
