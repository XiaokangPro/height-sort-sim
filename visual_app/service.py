"""ZeroMQ bridge for the deterministic Stage-4/5 production-line scene."""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shared.communication import CommunicationNode, NetworkEvent, NodeSettings
from shared.logging import configure_json_logging
from visual_app.simulation import (
    BoxKind,
    ProductionLineScene,
    RobotVisualGeometry,
    VisualPose,
    load_scene_config,
)


def build_scene() -> ProductionLineScene:
    return ProductionLineScene(
        load_scene_config(), RobotVisualGeometry.from_project_config()
    )


@dataclass(frozen=True, slots=True)
class VisualServiceSnapshot:
    last_business_message: str
    expected_direction: str | None
    cycle_complete: bool
    last_error: str
    scene_events: int
    robot_ready: bool
    completed_cycles: int
    fault_code: str | None


class VisualApplicationService:
    def __init__(
        self,
        node: CommunicationNode,
        scene: ProductionLineScene,
        *,
        fault_injection: str = "none",
        sensor_delay_s: float = 0.0,
    ) -> None:
        if fault_injection not in {"none", "box_drop", "target_missing"}:
            raise ValueError(f"unsupported visual fault injection: {fault_injection}")
        if sensor_delay_s < 0.0:
            raise ValueError("sensor_delay_s must not be negative")
        self.node = node
        self.scene = scene
        snapshot = scene.snapshot()
        self._latest_joints = snapshot.robot_joints
        self._latest_tcp = snapshot.tcp_pose
        self._gripper_closed = snapshot.gripper_closed
        self._robot_state = snapshot.robot_state
        self._expected_direction: str | None = None
        self._cycle_complete = False
        self._last_business_message = "等待生成高箱或低箱"
        self._last_error = ""
        self._scene_events = 0
        self._fault_injection = fault_injection
        self._sensor_delay_s = sensor_delay_s
        self._delayed_sensor_events: list[
            tuple[float, str, str, dict[str, Any]]
        ] = []
        self._box_drop_injected = False
        self._robot_ready = False
        self._completed_cycles = 0
        self._completed_traces: set[str] = set()
        self._fault_code: str | None = None

    def spawn_box(self, kind: BoxKind) -> str:
        trace_id = str(uuid.uuid4())
        box_id = self.scene.spawn_box(kind, trace_id)
        box = self.scene.snapshot().box
        assert box is not None
        config = self.scene.config.boxes[kind]
        self.node.publish_state(
            "scene.spawn_box",
            {
                "box_id": box_id,
                "height_class": kind.value,
                "dimensions_m": list(box.size_m),
                "mass_kg": config.mass_kg,
            },
            trace_id=trace_id,
        )
        self._expected_direction = None
        self._cycle_complete = False
        self._fault_code = None
        self._box_drop_injected = False
        self._last_error = ""
        self._last_business_message = f"已生成{kind.value}箱体 {box_id}"
        return trace_id

    def reset(self, reason: str = "operator scene reset") -> None:
        self._reset_local()
        self.node.publish_state(
            "system.reset",
            {"reason": reason},
            trace_id=str(uuid.uuid4()),
        )

    def tick(self, delta_time_s: float) -> None:
        if delta_time_s <= 0.0:
            raise ValueError("delta_time_s must be positive")
        for event in self.node.drain_events(500):
            self._handle_network_event(event)
        self._flush_delayed_sensor_events()
        for event in self.scene.step(delta_time_s):
            self._scene_events += 1
            self._dispatch_scene_event(event.type, event.trace_id, dict(event.payload))
        scene_snapshot = self.scene.snapshot()
        if (
            self._fault_injection == "box_drop"
            and not self._box_drop_injected
            and scene_snapshot.box is not None
            and scene_snapshot.box.attached
        ):
            self.scene.force_drop()
            self._box_drop_injected = True

    def snapshot(self) -> VisualServiceSnapshot:
        return VisualServiceSnapshot(
            self._last_business_message,
            self._expected_direction,
            self._cycle_complete,
            self._last_error,
            self._scene_events,
            self._robot_ready,
            self._completed_cycles,
            self._fault_code,
        )

    def _handle_network_event(self, event: NetworkEvent) -> None:
        envelope = event.envelope
        active_trace = self.scene.snapshot().trace_id
        if envelope.type.startswith("robot.") and active_trace is not None:
            if envelope.trace_id != active_trace:
                return
        changed = False
        if envelope.type == "robot.joint_state":
            self._latest_joints = tuple(
                float(value) for value in envelope.payload["position_rad"]
            )  # type: ignore[assignment]
            changed = True
        elif envelope.type == "robot.tcp_state":
            self._latest_tcp = VisualPose(
                tuple(float(value) for value in envelope.payload["position_m"]),  # type: ignore[arg-type]
                tuple(float(value) for value in envelope.payload["quaternion_xyzw"]),  # type: ignore[arg-type]
            )
            changed = True
        elif envelope.type == "robot.gripper_state":
            self._gripper_closed = str(envelope.payload["state"]) == "closed"
            changed = True
        elif envelope.type == "robot.execution_state":
            self._robot_state = str(envelope.payload["state"])
            changed = True
            if self._robot_state == "Fault":
                self._last_error = f"机器人故障: {envelope.payload['fault_code']}"
        elif envelope.type == "system.ready" and envelope.source == "robot_app":
            self._robot_ready = bool(envelope.payload["ready"])
        elif envelope.type == "plc.sort_decision":
            if active_trace is None or envelope.trace_id == active_trace:
                self._expected_direction = str(envelope.payload["direction"])
                self._last_business_message = f"PLC决策：{self._expected_direction}"
        elif envelope.type == "cycle.complete":
            if active_trace is None or envelope.trace_id == active_trace:
                self._cycle_complete = bool(envelope.payload["completed"])
                if (
                    self._cycle_complete
                    and envelope.trace_id not in self._completed_traces
                ):
                    self._completed_traces.add(envelope.trace_id)
                    self._completed_cycles += 1
                self._last_business_message = (
                    f"周期完成：{envelope.payload['box_id']} -> "
                    f"{envelope.payload['direction']}"
                )
        elif envelope.type == "system.reset":
            self._reset_local(preserve_completion=True)
            self._last_business_message = "收到系统复位"
        elif envelope.type == "system.fault":
            if active_trace is not None and envelope.trace_id == active_trace:
                self._fault_code = str(envelope.payload["code"])
                self._last_error = (
                    f"{self._fault_code}: {envelope.payload['message']}"
                )
        if changed:
            self.scene.update_robot(
                self._latest_joints,
                self._latest_tcp,
                gripper_closed=self._gripper_closed,
                robot_state=self._robot_state,
                sample_dt_s=1.0 / 30.0,
            )

    def _dispatch_scene_event(
        self, event_type: str, trace_id: str, payload: dict[str, Any]
    ) -> None:
        if event_type in (
            "sensor.height_detected",
            "sensor.loading_complete",
            "sensor.target_reached",
        ):
            if (
                event_type == "sensor.target_reached"
                and self._fault_injection == "target_missing"
            ):
                self._last_business_message = "Stage-5已抑制目标到位信号"
                return
            if self._sensor_delay_s > 0.0:
                self._delayed_sensor_events.append(
                    (
                        time.monotonic() + self._sensor_delay_s,
                        event_type,
                        trace_id,
                        payload,
                    )
                )
                self._last_business_message = f"延迟发送 {event_type}"
                return
            self.node.send_command("plc_app", event_type, payload, trace_id=trace_id)
            self._last_business_message = f"发送 {event_type}: {payload}"
            return
        if event_type == "system.fault":
            self.node.publish_state(event_type, payload, trace_id=trace_id)
            self._fault_code = str(payload["code"])
            self._last_error = f"{payload['code']}: {payload['message']}"
            return
        if event_type == "box.attached":
            self._last_business_message = f"箱体已附着：{payload['box_id']}"
        elif event_type == "box.released":
            self._last_business_message = f"箱体已释放：{payload['box_id']}"

    def _flush_delayed_sensor_events(self) -> None:
        now = time.monotonic()
        pending: list[tuple[float, str, str, dict[str, Any]]] = []
        for due_at, event_type, trace_id, payload in self._delayed_sensor_events:
            if due_at > now:
                pending.append((due_at, event_type, trace_id, payload))
                continue
            self.node.send_command("plc_app", event_type, payload, trace_id=trace_id)
            self._last_business_message = f"已发送延迟消息 {event_type}"
        self._delayed_sensor_events = pending

    def _reset_local(self, *, preserve_completion: bool = False) -> None:
        self.scene.reset()
        snapshot = self.scene.snapshot()
        self._latest_joints = snapshot.robot_joints
        self._latest_tcp = snapshot.tcp_pose
        self._gripper_closed = False
        self._robot_state = "Ready"
        self._expected_direction = None
        if not preserve_completion:
            self._cycle_complete = False
        self._fault_code = None
        self._box_drop_injected = False
        self._delayed_sensor_events = []
        self._last_error = ""
        self._last_business_message = "场景已复位"


def run_visual_headless(
    duration_s: float = 0.0,
    *,
    cycles: int = 0,
    box_mode: str = "alternating",
    fault_injection: str = "none",
    sensor_delay_s: float = 0.0,
    simulation_speed: float = 1.0,
    result_file: Path | None = None,
    recover_after_fault: bool = False,
) -> int:
    if cycles < 0:
        raise ValueError("cycles must not be negative")
    if box_mode not in {"high", "low", "alternating"}:
        raise ValueError(f"unsupported box mode: {box_mode}")
    if simulation_speed <= 0.0:
        raise ValueError("simulation_speed must be positive")
    node = CommunicationNode(
        NodeSettings.from_project_config("visual_app"),
        configure_json_logging("visual_app"),
    )
    scene = build_scene()
    service = VisualApplicationService(
        node,
        scene,
        fault_injection=fault_injection,
        sensor_delay_s=sensor_delay_s,
    )
    node.start()
    started = time.monotonic()
    previous = started
    peers_online_since: float | None = None
    spawned = 0
    traces: list[str] = []
    observed_fault_codes: list[str] = []
    recovered_after_fault = False
    status = "idle"
    try:
        while duration_s <= 0.0 or time.monotonic() - started < duration_s:
            now = time.monotonic()
            service.tick(
                min(0.05, max(0.001, now - previous)) * simulation_speed
            )
            previous = now
            if cycles > 0:
                peers = node.snapshot().peers
                both_online = all(
                    peers.get(name) is not None and peers[name].state == "在线"
                    for name in ("plc_app", "robot_app")
                )
                if both_online:
                    peers_online_since = peers_online_since or now
                else:
                    peers_online_since = None
                active_trace = scene.snapshot().trace_id
                if (
                    spawned < cycles
                    and active_trace is None
                    and service.snapshot().completed_cycles == spawned
                    and peers_online_since is not None
                    and now - peers_online_since >= 0.5
                ):
                    if box_mode == "high":
                        kind = BoxKind.HIGH
                    elif box_mode == "low":
                        kind = BoxKind.LOW
                    else:
                        kind = BoxKind.HIGH if spawned % 2 == 0 else BoxKind.LOW
                    traces.append(service.spawn_box(kind))
                    spawned += 1
                snapshot = service.snapshot()
                if snapshot.fault_code is not None:
                    if snapshot.fault_code not in observed_fault_codes:
                        observed_fault_codes.append(snapshot.fault_code)
                    if recover_after_fault and not recovered_after_fault:
                        if both_online and snapshot.robot_ready:
                            service.reset("Stage-5 manual reset after process restart")
                            spawned -= 1
                            recovered_after_fault = True
                            peers_online_since = now
                    else:
                        status = "fault"
                        break
                if snapshot.completed_cycles >= cycles:
                    status = "passed"
                    break
            time.sleep(0.005)
        else:
            status = "timeout" if cycles > 0 else "idle"
    except KeyboardInterrupt:
        status = "interrupted"
    finally:
        final = service.snapshot()
        node.stop()
    report: dict[str, Any] = {
        "status": status,
        "requested_cycles": cycles,
        "spawned_cycles": spawned,
        "completed_cycles": final.completed_cycles,
        "fault_code": final.fault_code,
        "last_error": final.last_error,
        "trace_ids": traces,
        "observed_fault_codes": observed_fault_codes,
        "recovered_after_fault": recovered_after_fault,
        "elapsed_s": round(time.monotonic() - started, 6),
    }
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True)
    if result_file is not None:
        result_file.parent.mkdir(parents=True, exist_ok=True)
        result_file.write_text(encoded + "\n", encoding="utf-8")
    print(encoded)
    return 0 if status in {"passed", "fault", "idle", "interrupted"} else 1


def run_visual_auto_test(cycles: int) -> int:
    if cycles <= 0:
        raise ValueError("cycles must be positive")
    scene = build_scene()
    geometry = scene.geometry
    started = time.perf_counter()
    completed = 0
    for cycle in range(cycles):
        kind = BoxKind.HIGH if cycle % 2 == 0 else BoxKind.LOW
        target = "right" if kind == BoxKind.HIGH else "left"
        scene.spawn_box(kind, f"auto-{cycle:04d}")
        loading = False
        for _ in range(5000):
            events = scene.step(scene.config.fixed_step_s)
            if any(event.type == "sensor.loading_complete" for event in events):
                loading = True
                break
        if not loading:
            raise RuntimeError(f"cycle {cycle}: box did not reach loading sensor")
        pick = geometry.named_tcp["pick_tcp"]
        scene.update_robot(
            geometry.home_joints,
            pick,
            gripper_closed=True,
            robot_state="Busy",
            sample_dt_s=1.0 / 30.0,
        )
        scene.step(scene.config.fixed_step_s)
        place = geometry.named_tcp[f"{target}_place_tcp"]
        scene.update_robot(
            geometry.home_joints,
            place,
            gripper_closed=True,
            robot_state="Busy",
            sample_dt_s=1.0,
        )
        scene.step(scene.config.fixed_step_s)
        scene.update_robot(
            geometry.home_joints,
            place,
            gripper_closed=False,
            robot_state="Busy",
            sample_dt_s=1.0 / 30.0,
        )
        target_seen = False
        for _ in range(1000):
            if any(
                event.type == "sensor.target_reached"
                and event.payload["target"] == target
                for event in scene.step(scene.config.fixed_step_s)
            ):
                target_seen = True
                break
        if not target_seen:
            raise RuntimeError(f"cycle {cycle}: target sensor did not trigger")
        completed += 1
        scene.reset()
    print(
        json.dumps(
            {
                "status": "passed",
                "cycles": cycles,
                "completed_cycles": completed,
                "elapsed_s": round(time.perf_counter() - started, 6),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0
