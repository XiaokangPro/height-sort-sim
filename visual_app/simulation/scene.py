"""Fixed-step production-line physics, sensors, attachment, and faults."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping

from .config import AABB, BoxKind, JointVector, SceneConfig, Vector3, VisualPose
from .geometry import RobotVisualGeometry


@dataclass(frozen=True, slots=True)
class SceneEvent:
    type: str
    trace_id: str
    payload: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class BoxSnapshot:
    box_id: str
    kind: BoxKind
    position_m: Vector3
    velocity_m_s: Vector3
    size_m: Vector3
    attached: bool
    dropped: bool


@dataclass(frozen=True, slots=True)
class SceneSnapshot:
    trace_id: str | None
    box: BoxSnapshot | None
    sensors: Mapping[str, bool]
    robot_joints: JointVector
    tcp_pose: VisualPose
    gripper_closed: bool
    robot_state: str
    fault_code: str | None
    fault_message: str
    paused: bool


@dataclass(slots=True)
class _BoxState:
    box_id: str
    kind: BoxKind
    position_m: list[float]
    velocity_m_s: list[float]
    size_m: Vector3
    mass_kg: float
    attached: bool = False
    dropped: bool = False
    attachment_offset_m: Vector3 = (0.0, 0.0, 0.0)


class ProductionLineScene:
    def __init__(self, config: SceneConfig, geometry: RobotVisualGeometry) -> None:
        self.config = config
        self.geometry = geometry
        self._box: _BoxState | None = None
        self._trace_id: str | None = None
        self._spawn_counter = 0
        self._accumulator_s = 0.0
        self._paused = False
        self._sensors = {
            "height": False,
            "loading": False,
            "left_target": False,
            "right_target": False,
        }
        self._emitted: set[str] = set()
        self._pending_events: list[SceneEvent] = []
        self._robot_joints = geometry.home_joints
        home_tcp = geometry.link_points(geometry.home_joints)[-1]
        self._tcp_pose = VisualPose(home_tcp, (0.0, 0.0, 0.0, 1.0))
        self._previous_tcp = home_tcp
        self._tcp_velocity: Vector3 = (0.0, 0.0, 0.0)
        self._gripper_closed = False
        self._robot_state = "Ready"
        self._fault_code: str | None = None
        self._fault_message = ""
        self._collision_obstacles: list[AABB] = []

    def spawn_box(self, kind: BoxKind, trace_id: str) -> str:
        if self._box is not None and not self._box.dropped:
            raise RuntimeError("reset the scene before spawning another box")
        box_config = self.config.boxes[kind]
        self._spawn_counter += 1
        box_id = f"box-{self._spawn_counter:04d}"
        z = self.config.conveyor.platform.top_z_m + box_config.size_m[2] / 2.0
        self._box = _BoxState(
            box_id,
            kind,
            [self.config.conveyor.spawn_x_m, 0.0, z],
            [0.0, 0.0, 0.0],
            box_config.size_m,
            box_config.mass_kg,
        )
        self._trace_id = trace_id
        self._sensors = {name: False for name in self._sensors}
        self._emitted.clear()
        self._fault_code = None
        self._fault_message = ""
        self._pending_events.append(
            SceneEvent(
                "scene.spawn_box",
                trace_id,
                {
                    "box_id": box_id,
                    "height_class": kind.value,
                    "dimensions_m": list(box_config.size_m),
                    "mass_kg": box_config.mass_kg,
                },
            )
        )
        return box_id

    def update_robot(
        self,
        joints: JointVector,
        tcp_pose: VisualPose,
        *,
        gripper_closed: bool,
        robot_state: str,
        sample_dt_s: float,
    ) -> None:
        if sample_dt_s <= 0.0:
            raise ValueError("robot sample_dt_s must be positive")
        self._robot_joints = joints
        self._tcp_velocity = tuple(
            (tcp_pose.position_m[index] - self._previous_tcp[index]) / sample_dt_s
            for index in range(3)
        )  # type: ignore[assignment]
        self._previous_tcp = tcp_pose.position_m
        self._tcp_pose = tcp_pose
        self._robot_state = robot_state
        box = self._box
        if gripper_closed and not self._gripper_closed and box is not None and not box.dropped:
            distance = math.dist(box.position_m, tcp_pose.position_m)
            if self._sensors["loading"] and distance <= self.config.max_tcp_box_distance_m:
                box.attached = True
                box.attachment_offset_m = tuple(
                    box.position_m[index] - tcp_pose.position_m[index] for index in range(3)
                )  # type: ignore[assignment]
                box.velocity_m_s = [0.0, 0.0, 0.0]
                self._queue("box.attached", {"box_id": box.box_id})
        elif not gripper_closed and self._gripper_closed and box is not None and box.attached:
            box.attached = False
            box.velocity_m_s = list(self._tcp_velocity)
            self._queue("box.released", {"box_id": box.box_id})
        self._gripper_closed = gripper_closed

    def add_collision_obstacle(self, obstacle: AABB) -> None:
        self._collision_obstacles.append(obstacle)

    def force_drop(self) -> None:
        """Deterministically release the active box below the safety plane for tests."""
        box = self._box
        if box is None or box.dropped:
            raise RuntimeError("no active box is available for drop injection")
        box.attached = False
        box.position_m[2] = self.config.drop_bottom_z_m - box.size_m[2] / 2.0 - 0.01
        box.velocity_m_s = [0.0, 0.0, -0.2]

    def set_paused(self, paused: bool) -> None:
        self._paused = paused

    def step(self, delta_time_s: float) -> list[SceneEvent]:
        if delta_time_s < 0.0:
            raise ValueError("delta_time_s must not be negative")
        if not self._paused:
            self._accumulator_s += min(delta_time_s, self.config.fixed_step_s * self.config.max_frame_steps)
            steps = 0
            while self._accumulator_s + 1e-12 >= self.config.fixed_step_s:
                self._fixed_step(self.config.fixed_step_s)
                self._accumulator_s -= self.config.fixed_step_s
                steps += 1
                if steps >= self.config.max_frame_steps:
                    self._accumulator_s = 0.0
                    break
        events = self._pending_events
        self._pending_events = []
        return events

    def reset(self) -> None:
        self._box = None
        self._trace_id = None
        self._accumulator_s = 0.0
        self._paused = False
        self._sensors = {name: False for name in self._sensors}
        self._emitted.clear()
        self._pending_events = []
        self._robot_joints = self.geometry.home_joints
        home_tcp = self.geometry.link_points(self.geometry.home_joints)[-1]
        self._tcp_pose = VisualPose(home_tcp, (0.0, 0.0, 0.0, 1.0))
        self._previous_tcp = home_tcp
        self._tcp_velocity = (0.0, 0.0, 0.0)
        self._gripper_closed = False
        self._robot_state = "Ready"
        self._fault_code = None
        self._fault_message = ""
        self._collision_obstacles = []

    def snapshot(self) -> SceneSnapshot:
        box_snapshot = None
        if self._box is not None:
            box_snapshot = BoxSnapshot(
                self._box.box_id,
                self._box.kind,
                tuple(self._box.position_m),  # type: ignore[arg-type]
                tuple(self._box.velocity_m_s),  # type: ignore[arg-type]
                self._box.size_m,
                self._box.attached,
                self._box.dropped,
            )
        return SceneSnapshot(
            self._trace_id,
            box_snapshot,
            dict(self._sensors),
            self._robot_joints,
            self._tcp_pose,
            self._gripper_closed,
            self._robot_state,
            self._fault_code,
            self._fault_message,
            self._paused,
        )

    def _fixed_step(self, delta_time_s: float) -> None:
        box = self._box
        if box is not None and not box.dropped:
            if box.attached:
                box.position_m = [
                    self._tcp_pose.position_m[index] + box.attachment_offset_m[index]
                    for index in range(3)
                ]
                box.velocity_m_s = list(self._tcp_velocity)
            else:
                previous_bottom = box.position_m[2] - box.size_m[2] / 2.0
                box.velocity_m_s[2] += self.config.gravity_m_s2[2] * delta_time_s
                if self._supported_by(box, self.config.conveyor.platform):
                    if not self._sensors["loading"]:
                        box.velocity_m_s[0] = self.config.conveyor.belt_speed_m_s
                for index in range(3):
                    box.position_m[index] += box.velocity_m_s[index] * delta_time_s
                self._resolve_platforms(box, previous_bottom)
            self._update_sensors(box)
            bottom = box.position_m[2] - box.size_m[2] / 2.0
            if not box.attached and bottom < self.config.drop_bottom_z_m:
                box.dropped = True
                self._fault("BOX_DROPPED", f"box {box.box_id} fell below safety plane")
        self._check_robot_collision()

    def _resolve_platforms(self, box: _BoxState, previous_bottom: float) -> None:
        platforms = [self.config.conveyor.platform, *self.config.targets.values()]
        for platform in platforms:
            bounds = platform.aabb
            half_x, half_y, half_z = (value / 2.0 for value in box.size_m)
            overlaps_xy = (
                box.position_m[0] + half_x >= bounds.minimum_m[0]
                and box.position_m[0] - half_x <= bounds.maximum_m[0]
                and box.position_m[1] + half_y >= bounds.minimum_m[1]
                and box.position_m[1] - half_y <= bounds.maximum_m[1]
            )
            bottom = box.position_m[2] - half_z
            if (
                overlaps_xy
                and box.velocity_m_s[2] <= 0.0
                and bottom <= platform.top_z_m
                and previous_bottom >= platform.top_z_m - 0.04
            ):
                box.position_m[2] = platform.top_z_m + half_z
                box.velocity_m_s[2] = 0.0
                if platform.name != "input_conveyor":
                    box.velocity_m_s[0] = 0.0
                    box.velocity_m_s[1] = 0.0
                return

    def _supported_by(self, box: _BoxState, platform: object) -> bool:
        target = platform
        assert hasattr(target, "aabb") and hasattr(target, "top_z_m")
        bounds = target.aabb
        half_x, half_y, half_z = (value / 2.0 for value in box.size_m)
        return (
            box.position_m[0] + half_x >= bounds.minimum_m[0]
            and box.position_m[0] - half_x <= bounds.maximum_m[0]
            and box.position_m[1] + half_y >= bounds.minimum_m[1]
            and box.position_m[1] - half_y <= bounds.maximum_m[1]
            and abs(box.position_m[2] - half_z - target.top_z_m) <= 0.002
        )

    def _update_sensors(self, box: _BoxState) -> None:
        box_bounds = self._box_aabb(box)
        if not self._sensors["height"] and self._intersects(box_bounds, self.config.sensors["height"].volume):
            self._sensors["height"] = True
            self._queue(
                "sensor.height_detected",
                {
                    "sensor_id": "height",
                    "box_id": box.box_id,
                    "height_m": box.size_m[2],
                    "is_high": box.size_m[2] >= self.config.high_threshold_m,
                },
            )
        if not self._sensors["loading"] and self._intersects(box_bounds, self.config.sensors["loading"].volume):
            if box.position_m[0] >= self.config.conveyor.loading_x_m - 0.005:
                box.position_m[0] = self.config.conveyor.loading_x_m
                box.velocity_m_s[0] = 0.0
                self._sensors["loading"] = True
                self._queue(
                    "sensor.loading_complete",
                    {"box_id": box.box_id, "complete": True},
                )
        if box.attached or box.dropped:
            return
        for target in ("left", "right"):
            sensor_name = f"{target}_target"
            if self._sensors[sensor_name]:
                continue
            if self._supported_by(box, self.config.targets[target]) and self._intersects(
                box_bounds, self.config.sensors[sensor_name].volume
            ):
                self._sensors[sensor_name] = True
                self._queue(
                    "sensor.target_reached",
                    {"box_id": box.box_id, "target": target, "reached": True},
                )

    def _check_robot_collision(self) -> None:
        if self._fault_code is not None or self._robot_state not in ("Busy", "Paused"):
            return
        points = self.geometry.link_points(self._robot_joints)
        for obstacle in self._collision_obstacles:
            for index, (start, end) in enumerate(zip(points[1:-2], points[2:-1], strict=False), start=1):
                if self._segment_hits_aabb(start, end, obstacle, self.config.robot_link_radius_m):
                    self._fault(
                        "SCENE_COLLISION",
                        f"robot link {index} intersects {obstacle.name}",
                    )
                    return

    def _fault(self, code: str, message: str) -> None:
        if self._fault_code is not None:
            return
        self._fault_code = code
        self._fault_message = message
        self._queue(
            "system.fault",
            {"code": code, "message": message, "recoverable": True},
        )

    def _queue(self, event_type: str, payload: Mapping[str, Any]) -> None:
        trace_id = self._trace_id
        if trace_id is None and event_type == "system.fault":
            trace_id = "00000000-0000-4000-8000-000000000004"
        if trace_id is None:
            return
        event_key = event_type
        if event_type.startswith("sensor.") or event_type == "system.fault":
            if event_key in self._emitted:
                return
            self._emitted.add(event_key)
        self._pending_events.append(SceneEvent(event_type, trace_id, dict(payload)))

    @staticmethod
    def _box_aabb(box: _BoxState) -> AABB:
        half = tuple(value / 2.0 for value in box.size_m)
        return AABB(
            box.box_id,
            tuple(box.position_m[index] - half[index] for index in range(3)),  # type: ignore[arg-type]
            tuple(box.position_m[index] + half[index] for index in range(3)),  # type: ignore[arg-type]
        )

    @staticmethod
    def _intersects(left: AABB, right: AABB) -> bool:
        return all(
            left.maximum_m[index] >= right.minimum_m[index]
            and left.minimum_m[index] <= right.maximum_m[index]
            for index in range(3)
        )

    @staticmethod
    def _segment_hits_aabb(start: Vector3, end: Vector3, box: AABB, radius: float) -> bool:
        length = math.dist(start, end)
        samples = max(2, math.ceil(length / max(0.01, radius)))
        for sample in range(samples + 1):
            fraction = sample / samples
            point = tuple(start[index] + (end[index] - start[index]) * fraction for index in range(3))
            squared = 0.0
            for value, lower, upper in zip(point, box.minimum_m, box.maximum_m, strict=True):
                if value < lower:
                    squared += (lower - value) ** 2
                elif value > upper:
                    squared += (value - upper) ** 2
            if squared <= radius * radius:
                return True
        return False
