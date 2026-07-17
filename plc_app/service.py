"""Bridge validated ZeroMQ events to the finite PLC input/output image."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol

from plc_app.plc import PLCExecutor, PLCScanController, ScanState, compile_st
from shared.communication import NetworkEvent
from shared.protocol import MessageEnvelope


class CommunicationPort(Protocol):
    def drain_events(self, limit: int = 100) -> list[NetworkEvent]: ...

    def snapshot(self) -> Any: ...

    def send_command(
        self,
        target: str,
        message_type: str,
        payload: Mapping[str, Any],
        *,
        trace_id: str | None = None,
    ) -> MessageEnvelope: ...

    def publish_state(
        self,
        message_type: str,
        payload: Mapping[str, Any],
        *,
        target: str = "broadcast",
        trace_id: str | None = None,
    ) -> MessageEnvelope: ...


@dataclass(frozen=True, slots=True)
class PLCServiceSnapshot:
    scan_state: ScanState
    trace_id: str | None
    box_id: str | None
    direction: str | None
    command_sent: bool
    completion_sent: bool
    last_business_message: str
    last_error: str
    fault_code: str | None
    completed_cycles: int


class PLCApplicationService:
    """PLC domain service shared by the Tk window, headless mode, and tests."""

    def __init__(
        self,
        node: CommunicationPort,
        executor: PLCExecutor,
        *,
        scan_period_s: float,
        automatic_cycle_reset: bool = False,
        fault_timeout_s: float = 2.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if fault_timeout_s <= 0:
            raise ValueError("fault_timeout_s must be positive")
        self.node = node
        self.executor = executor
        self.controller = PLCScanController(executor, scan_period_s)
        self._automatic_cycle_reset = automatic_cycle_reset
        self._fault_timeout_s = fault_timeout_s
        self._clock = clock
        self._controller_started = False
        self._closed = False
        self._trace_id: str | None = None
        self._box_id: str | None = None
        self._direction: str | None = None
        self._command_sent = False
        self._completion_sent = False
        self._robot_ready_signal: bool | None = None
        self._loading_received_at: float | None = None
        self._robot_done_received_at: float | None = None
        self._fault_code: str | None = None
        self._completed_cycles = 0
        self._last_business_message = "等待高度与装载信号"
        self._last_error = ""

    @classmethod
    def from_st_file(
        cls,
        node: CommunicationPort,
        path: Path,
        *,
        scan_period_s: float,
        scan_log_path: Path | None = None,
        automatic_cycle_reset: bool = False,
        fault_timeout_s: float = 2.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> PLCApplicationService:
        source = path.read_text(encoding="utf-8")
        return cls(
            node,
            PLCExecutor(compile_st(source), scan_log_path),
            scan_period_s=scan_period_s,
            automatic_cycle_reset=automatic_cycle_reset,
            fault_timeout_s=fault_timeout_s,
            clock=clock,
        )

    def start(self, *, running: bool = True) -> None:
        if self._closed:
            raise RuntimeError("PLC service is closed")
        self.controller.start()
        self._controller_started = True
        if running:
            self.controller.run()

    def run(self) -> None:
        self._require_started()
        self.controller.run()

    def pause(self) -> None:
        self._require_started()
        self.controller.pause()

    def step(self) -> None:
        self._require_started()
        self.controller.step()

    def process_network(self) -> int:
        """Apply queued validated messages to the next PLC input image."""
        events = self.node.drain_events(200)
        for event in events:
            self._handle_event(event.envelope)
        self._update_robot_ready()
        self._check_timeouts()
        return len(events)

    def dispatch_outputs(self) -> None:
        """Translate latched output changes into protocol messages exactly once."""
        if self._fault_code is not None:
            return
        snapshot = self.executor.snapshot()
        values = {name.casefold(): item.value for name, item in snapshot.variables.items()}
        start_robot = bool(values.get("start_robot", False))
        cycle_complete = bool(values.get("cycle_complete", False))
        program_number = int(values.get("program_no", 0))

        if start_robot and not self._command_sent:
            if self._trace_id is None or self._box_id is None:
                self._last_error = "PLC输出启动，但当前周期缺少trace_id或box_id"
                return
            if program_number not in (1, 2):
                self._last_error = f"PLC输出了无效机器人程序号: {program_number}"
                return
            self._direction = "right" if program_number == 1 else "left"
            self.node.publish_state(
                "plc.sort_decision",
                {"program_number": program_number, "direction": self._direction},
                trace_id=self._trace_id,
            )
            self.node.send_command(
                "robot_app",
                "robot.start",
                {"program_number": program_number},
                trace_id=self._trace_id,
            )
            self._command_sent = True
            self._last_business_message = (
                f"已决定向{self._direction}分拣，发送机器人程序号{program_number}"
            )

        if cycle_complete and not self._completion_sent:
            if self._trace_id is None or self._box_id is None or self._direction is None:
                self._last_error = "PLC输出周期完成，但周期上下文不完整"
                return
            completed_trace = self._trace_id
            completed_box = self._box_id
            completed_direction = self._direction
            self.node.publish_state(
                "cycle.complete",
                {
                    "box_id": completed_box,
                    "direction": completed_direction,
                    "completed": True,
                },
                trace_id=completed_trace,
            )
            self._completion_sent = True
            self._completed_cycles += 1
            self._last_business_message = (
                f"周期完成：{completed_box} -> {completed_direction}"
            )
            if self._automatic_cycle_reset:
                self.node.publish_state(
                    "system.reset",
                    {"reason": "PLC verified robot_done and target_reached"},
                    trace_id=completed_trace,
                )
                self.reset_cycle()

    def tick_once(self) -> None:
        """Deterministic non-threaded service tick for tests and diagnostics."""
        if self._controller_started:
            raise RuntimeError("tick_once cannot be used while the scan controller is started")
        self.process_network()
        self.executor.scan_once()
        self.dispatch_outputs()

    def reset_cycle(self) -> None:
        was_running = (
            self._controller_started and self.controller.state == ScanState.RUNNING
        )
        if self._controller_started:
            self.controller.reset()
            if was_running:
                self.controller.run()
        else:
            self.executor.reset()
        self._trace_id = None
        self._box_id = None
        self._direction = None
        self._command_sent = False
        self._completion_sent = False
        self._robot_ready_signal = None
        self._loading_received_at = None
        self._robot_done_received_at = None
        self._fault_code = None
        self._last_business_message = "PLC已复位，等待下一周期"
        self._last_error = ""

    def snapshot(self) -> PLCServiceSnapshot:
        state = self.controller.state if self._controller_started else ScanState.STOPPED
        error = self.controller.last_error or self._last_error
        return PLCServiceSnapshot(
            state,
            self._trace_id,
            self._box_id,
            self._direction,
            self._command_sent,
            self._completion_sent,
            self._last_business_message,
            error,
            self._fault_code,
            self._completed_cycles,
        )

    def close(self) -> None:
        if self._closed:
            return
        if self._controller_started:
            self.controller.stop()
        else:
            self.executor.close()
        self._closed = True

    def _handle_event(self, envelope: MessageEnvelope) -> None:
        payload = envelope.payload
        if envelope.type == "sensor.height_detected":
            box_id = str(payload["box_id"])
            if self._trace_id is not None and (
                envelope.trace_id != self._trace_id or box_id != self._box_id
            ):
                self._last_error = "当前周期尚未复位，已拒绝新箱体高度信号"
                return
            self._trace_id = envelope.trace_id
            self._box_id = box_id
            self.executor.set_input("height_high", bool(payload["is_high"]))
            self._last_business_message = (
                f"收到箱体 {box_id} 高度 {float(payload['height_m']):.3f} m"
            )
            return
        if envelope.type == "sensor.loading_complete":
            if not self._matches_cycle(envelope, str(payload["box_id"])):
                self._last_error = "装载信号与当前trace_id或box_id不匹配"
                return
            complete = bool(payload["complete"])
            self.executor.set_input("loading_complete", complete)
            if complete:
                self._loading_received_at = self._clock()
            self._last_business_message = f"箱体 {self._box_id} 装载到位"
            return
        if envelope.type == "sensor.target_reached":
            target = str(payload["target"])
            if not self._matches_cycle(envelope, str(payload["box_id"])):
                self._last_error = "目标到位信号与当前trace_id或box_id不匹配"
                return
            if self._direction is None or target != self._direction:
                self._last_error = f"目标到位方向 {target} 与PLC决策不匹配"
                return
            self.executor.set_input("target_reached", bool(payload["reached"]))
            self._last_business_message = f"收到{target}目标到位信号"
            return
        if envelope.type == "robot.execution_state":
            if envelope.trace_id != self._trace_id:
                return
            state = str(payload["state"])
            done = bool(payload["done"]) and state == "Done"
            self.executor.set_input("robot_done", done)
            if done and self._robot_done_received_at is None:
                self._robot_done_received_at = self._clock()
            if state == "Fault":
                self._robot_ready_signal = False
                self._enter_fault(
                    str(payload.get("fault_code") or "ROBOT_FAULT"),
                    "机器人报告Fault状态",
                    publish=False,
                )
            else:
                self._last_business_message = f"机器人状态：{state}"
            return
        if envelope.type == "system.ready" and envelope.source == "robot_app":
            self._robot_ready_signal = bool(payload["ready"])
            if not self._robot_ready_signal:
                self._last_error = f"机器人未Ready: {payload['reason']}"
            return
        if envelope.type == "robot.command_ack":
            if envelope.trace_id != self._trace_id:
                return
            if not bool(payload["accepted"]):
                self._robot_ready_signal = False
                reason = str(payload["reason"])
                normalized_reason = reason.casefold()
                if "collision" in normalized_reason:
                    code = "COLLISION"
                elif "unreachable" in normalized_reason or "kinematic" in normalized_reason:
                    code = "IK_FAILED"
                else:
                    code = "ROBOT_START_REJECTED"
                self._enter_fault(
                    code,
                    f"机器人拒绝启动命令: {reason}",
                )
            return
        if envelope.type == "system.fault":
            if self._trace_id is not None and envelope.trace_id == self._trace_id:
                self._enter_fault(
                    str(payload["code"]),
                    str(payload["message"]),
                    publish=False,
                )
            return
        if envelope.type == "system.reset":
            self.reset_cycle()

    def _matches_cycle(self, envelope: MessageEnvelope, box_id: str) -> bool:
        return envelope.trace_id == self._trace_id and box_id == self._box_id

    def _update_robot_ready(self) -> None:
        peer = self.node.snapshot().peers.get("robot_app")
        online = peer is not None and peer.state == "在线"
        ready = online and self._robot_ready_signal is not False
        self.executor.set_input("robot_ready", ready)

    def _check_timeouts(self) -> None:
        if self._fault_code is not None or self._trace_id is None:
            return
        now = self._clock()
        if (
            self._loading_received_at is not None
            and not self._command_sent
            and now - self._loading_received_at >= self._fault_timeout_s
        ):
            self._enter_fault(
                "ROBOT_NOT_READY",
                "装载完成后机器人未在规定时间内接受启动",
            )
            return
        if self._command_sent:
            peer = self.node.snapshot().peers.get("robot_app")
            if peer is not None and peer.state == "超时":
                self._enter_fault("COMM_TIMEOUT", "机器人心跳超时")
                return
        if (
            self._robot_done_received_at is not None
            and not bool(self.executor.snapshot().variables["target_reached"].value)
            and now - self._robot_done_received_at >= self._fault_timeout_s
        ):
            self._enter_fault(
                "TARGET_TIMEOUT",
                "机器人已Done，但目标传感器未在规定时间内触发",
            )

    def _enter_fault(self, code: str, message: str, *, publish: bool = True) -> None:
        if self._fault_code is not None:
            return
        self._fault_code = code
        self.executor.set_input("robot_done", False)
        self._last_error = f"系统故障 {code}: {message}"
        self._last_business_message = "周期已进入Fault，等待人工复位"
        if publish:
            self.node.publish_state(
                "system.fault",
                {"code": code, "message": message, "recoverable": True},
                trace_id=self._trace_id,
            )

    def _require_started(self) -> None:
        if not self._controller_started:
            raise RuntimeError("PLC scan controller has not been started")
