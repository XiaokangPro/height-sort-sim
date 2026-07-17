"""Robot controller factory, REQ/REP command gate, and continuous state publisher."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, replace
from typing import Any

from robot_app.robot import (
    AABB,
    CollisionChecker,
    CommandResult,
    IKError,
    Pose,
    RobotController,
    RobotKinematics,
    RobotState,
    RuckigTrajectoryPlanner,
    load_robot_config,
)
from shared.communication import CommunicationNode, NetworkEvent, NodeSettings
from shared.logging import configure_json_logging
from shared.protocol import MessageEnvelope


def build_robot_controller(*, fault_injection: str = "none") -> RobotController:
    if fault_injection not in {"none", "not_ready", "ik_failure", "collision"}:
        raise ValueError(f"unsupported robot fault injection: {fault_injection}")
    config = load_robot_config()
    kinematics = RobotKinematics(config)
    controller = RobotController(
        config,
        kinematics,
        RuckigTrajectoryPlanner(config),
        CollisionChecker(config, kinematics),
    )
    result = controller.initialize()
    if not result.accepted:
        raise RuntimeError(f"robot initialization failed: {result.reason}")
    if fault_injection == "not_ready":
        controller.fault("NOT_READY_INJECTED", "Stage-5 injected robot NotReady state")
    elif fault_injection == "collision":
        tcp = controller.snapshot().tcp_pose.position_m
        half_size = 0.025
        controller.collision_checker.obstacles = (
            *controller.collision_checker.obstacles,
            AABB(
                "stage5_injected_obstacle",
                tuple(value - half_size for value in tcp),  # type: ignore[arg-type]
                tuple(value + half_size for value in tcp),  # type: ignore[arg-type]
            ),
        )
    return controller


class RobotCommandGate:
    """Validate and reserve robot.start before the REP acknowledgement is emitted."""

    def __init__(self, controller: RobotController, *, fault_injection: str = "none") -> None:
        self.controller = controller
        self.fault_injection = fault_injection

    def accept(self, envelope: MessageEnvelope) -> tuple[bool, str]:
        if envelope.type != "robot.start":
            return True, "accepted"
        if self.fault_injection == "ik_failure":
            probe_config = replace(
                self.controller.config,
                ik=replace(self.controller.config.ik, max_iterations=2),
            )
            try:
                RobotKinematics(probe_config).inverse(
                    Pose((10.0, 10.0, 10.0), (0.0, 0.0, 0.0, 1.0)),
                    current_joints=self.controller.snapshot().joints,
                )
            except IKError as exc:
                reason = f"injected unreachable pose: {exc}"
            else:
                reason = "injected unreachable pose unexpectedly returned an IK candidate"
            self.controller.fault("IK_FAILED", reason)
            return False, reason
        result = self.controller.start(
            int(envelope.payload["program_number"]), envelope.trace_id
        )
        return result.accepted, result.reason


@dataclass(frozen=True, slots=True)
class RobotServiceSnapshot:
    last_business_message: str
    published_frames: int
    last_error: str


class RobotApplicationService:
    def __init__(
        self,
        node: CommunicationNode,
        controller: RobotController,
        *,
        publish_hz: float,
    ) -> None:
        if publish_hz <= 0.0:
            raise ValueError("publish_hz must be positive")
        self.node = node
        self.controller = controller
        self.publish_period_s = 1.0 / publish_hz
        self._publish_elapsed_s = self.publish_period_s
        self._last_state: RobotState | None = None
        self._published_frames = 0
        self._last_business_message = "机器人Ready，等待程序号"
        self._last_error = ""
        self._plc_seen_online = False

    def tick(self, delta_time_s: float) -> None:
        if delta_time_s <= 0.0:
            raise ValueError("delta_time_s must be positive")
        for event in self.node.drain_events(200):
            self._handle_event(event)
        self.controller.update(delta_time_s)
        plc_peer = self.node.snapshot().peers.get("plc_app")
        if plc_peer is not None and plc_peer.state == "在线":
            self._plc_seen_online = True
        elif (
            plc_peer is not None
            and plc_peer.state == "超时"
            and self._plc_seen_online
            and self.controller.state in (RobotState.BUSY, RobotState.PAUSED)
        ):
            self.controller.fault("COMM_TIMEOUT", "PLC heartbeat timed out during active program")
        self._publish_elapsed_s += delta_time_s
        state = self.controller.state
        state_changed = state != self._last_state
        if state_changed or self._publish_elapsed_s >= self.publish_period_s:
            self.publish_state_frame()
            self._publish_elapsed_s %= self.publish_period_s
        if state_changed:
            if state == RobotState.FAULT:
                snapshot = self.controller.snapshot()
                self.node.publish_state(
                    "system.fault",
                    {
                        "code": snapshot.fault_code or "ROBOT_FAULT",
                        "message": snapshot.fault_message,
                        "recoverable": True,
                    },
                    trace_id=snapshot.trace_id,
                )
                self._last_error = snapshot.fault_message
            self._last_state = state

    def publish_state_frame(self) -> None:
        snapshot = self.controller.snapshot()
        trace_id = snapshot.trace_id or self.node.factory.process_session_id
        self.node.publish_state(
            "robot.joint_state",
            {
                "position_rad": list(snapshot.joints),
                "velocity_rad_s": list(snapshot.velocity_rad_s),
            },
            trace_id=trace_id,
        )
        self.node.publish_state(
            "robot.tcp_state",
            {
                "position_m": list(snapshot.tcp_pose.position_m),
                "quaternion_xyzw": list(snapshot.tcp_pose.quaternion_xyzw),
            },
            trace_id=trace_id,
        )
        self.node.publish_state(
            "robot.gripper_state",
            {
                "state": snapshot.gripper_state,
                "width_m": snapshot.gripper_width_m,
                "attached_box_id": None,
            },
            trace_id=trace_id,
        )
        self.node.publish_state(
            "robot.execution_state",
            {
                "state": snapshot.state.value,
                "program_number": snapshot.program_number,
                "done": snapshot.done,
                "fault_code": snapshot.fault_code,
            },
            trace_id=trace_id,
        )
        self.node.publish_state(
            "system.ready",
            {
                "ready": snapshot.state == RobotState.READY,
                "reason": snapshot.state.value,
            },
            trace_id=trace_id,
        )
        self._published_frames += 1

    def snapshot(self) -> RobotServiceSnapshot:
        return RobotServiceSnapshot(
            self._last_business_message,
            self._published_frames,
            self._last_error,
        )

    def _handle_event(self, event: NetworkEvent) -> None:
        envelope = event.envelope
        if envelope.type == "robot.start":
            self._last_business_message = (
                f"已ACK并启动程序号 {envelope.payload['program_number']}，"
                f"trace={envelope.trace_id}"
            )
            return
        if envelope.type == "system.reset":
            result = self.controller.reset()
            self._last_business_message = result.reason
            if not result.accepted:
                self._last_error = result.reason
            return
        if envelope.type == "system.fault" and envelope.source in ("visual_app", "plc_app"):
            self.controller.fault(
                str(envelope.payload["code"]), str(envelope.payload["message"])
            )
            self._last_error = str(envelope.payload["message"])


def run_robot_headless(
    duration_s: float = 0.0,
    *,
    fault_injection: str = "none",
    simulation_speed: float = 1.0,
) -> int:
    from shared.config import load_json_config

    runtime = load_json_config("config/runtime.json")
    if simulation_speed <= 0.0:
        raise ValueError("simulation_speed must be positive")
    controller = build_robot_controller(fault_injection=fault_injection)
    gate = RobotCommandGate(controller, fault_injection=fault_injection)
    node = CommunicationNode(
        NodeSettings.from_project_config("robot_app"),
        configure_json_logging("robot_app"),
        command_acceptor=gate.accept,
    )
    service = RobotApplicationService(
        node, controller, publish_hz=float(runtime["robot_state_publish_hz"])
    )
    node.start()
    started = time.monotonic()
    previous = started
    try:
        while duration_s <= 0.0 or time.monotonic() - started < duration_s:
            now = time.monotonic()
            service.tick(min(0.05, max(0.001, now - previous)) * simulation_speed)
            previous = now
            time.sleep(0.005)
    except KeyboardInterrupt:
        pass
    finally:
        node.stop()
    return 0


def run_robot_auto_test(cycles: int) -> int:
    if cycles <= 0:
        raise ValueError("cycles must be positive")
    controller = build_robot_controller()
    started = time.perf_counter()
    for cycle in range(cycles):
        program = 1 if cycle % 2 == 0 else 2
        result = controller.start(program, f"auto-{cycle:04d}")
        if not result.accepted:
            raise RuntimeError(result.reason)
        for _ in range(30000):
            controller.update(0.02)
            if controller.state in (RobotState.DONE, RobotState.FAULT):
                break
        snapshot = controller.snapshot()
        if snapshot.state != RobotState.DONE:
            raise RuntimeError(
                f"cycle {cycle} failed: {snapshot.fault_code} {snapshot.fault_message}"
            )
        reset = controller.reset()
        if not reset.accepted:
            raise RuntimeError(reset.reason)
    final = controller.snapshot()
    report: dict[str, Any] = {
        "status": "passed",
        "cycles": cycles,
        "completed_cycles": final.completed_cycles,
        "final_state": final.state.value,
        "elapsed_s": round(time.perf_counter() - started, 6),
        "model": controller.config.model,
    }
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0
