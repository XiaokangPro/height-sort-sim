"""Typed configuration and public data types for the generic six-axis robot."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from shared.config import PROJECT_ROOT, load_json_config

Vector3 = tuple[float, float, float]
Quaternion = tuple[float, float, float, float]
JointVector = tuple[float, float, float, float, float, float]


def _vector3(value: Sequence[Any], name: str) -> Vector3:
    if len(value) != 3:
        raise ValueError(f"{name} must contain 3 values")
    result = tuple(float(item) for item in value)
    if not all(math.isfinite(item) for item in result):
        raise ValueError(f"{name} contains a non-finite value")
    return result  # type: ignore[return-value]


def _quaternion(value: Sequence[Any], name: str) -> Quaternion:
    if len(value) != 4:
        raise ValueError(f"{name} must contain 4 values")
    result = tuple(float(item) for item in value)
    norm = math.sqrt(sum(item * item for item in result))
    if norm <= 1e-12:
        raise ValueError(f"{name} must not be zero")
    return tuple(item / norm for item in result)  # type: ignore[return-value]


def _joints(value: Sequence[Any], name: str) -> JointVector:
    if len(value) != 6:
        raise ValueError(f"{name} must contain 6 values")
    result = tuple(float(item) for item in value)
    if not all(math.isfinite(item) for item in result):
        raise ValueError(f"{name} contains a non-finite value")
    return result  # type: ignore[return-value]


@dataclass(frozen=True, slots=True)
class Pose:
    position_m: Vector3
    quaternion_xyzw: Quaternion

    def with_position(self, position_m: Vector3) -> Pose:
        return Pose(position_m, self.quaternion_xyzw)


@dataclass(frozen=True, slots=True)
class JointSpec:
    name: str
    axis: Vector3
    link_offset_m: Vector3
    lower_rad: float
    upper_rad: float
    max_velocity_rad_s: float
    max_acceleration_rad_s2: float
    max_jerk_rad_s3: float


@dataclass(frozen=True, slots=True)
class IKSettings:
    position_tolerance_m: float
    orientation_tolerance_rad: float
    max_iterations: int
    damping: float
    max_step_rad: float
    orientation_weight: float
    seed_shoulder_rad: tuple[float, ...]
    seed_elbow_rad: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class TrajectorySettings:
    sample_period_s: float
    collision_sample_stride: int


@dataclass(frozen=True, slots=True)
class MotionSettings:
    approach_clearance_m: float
    gripper_open_width_m: float
    gripper_closed_width_m: float


@dataclass(frozen=True, slots=True)
class AABBSpec:
    name: str
    minimum_m: Vector3
    maximum_m: Vector3


@dataclass(frozen=True, slots=True)
class CollisionSettings:
    link_radius_m: float
    ground_z_m: float
    ground_clearance_m: float
    self_collision_margin_m: float
    static_aabbs: tuple[AABBSpec, ...]


@dataclass(frozen=True, slots=True)
class RobotConfig:
    schema_version: str
    model: str
    provisional: bool
    base_pose: Pose
    tool_pose: Pose
    joints: tuple[JointSpec, ...]
    home_joints: JointVector
    named_poses: Mapping[str, Pose]
    programs: Mapping[int, str]
    ik: IKSettings
    trajectory: TrajectorySettings
    motion: MotionSettings
    collision: CollisionSettings
    source_path: Path


def _positive(value: Any, name: str) -> float:
    result = float(value)
    if not math.isfinite(result) or result <= 0.0:
        raise ValueError(f"{name} must be a finite positive number")
    return result


def load_robot_config(path: Path | None = None) -> RobotConfig:
    source_path = path or PROJECT_ROOT / "config" / "robot.json"
    if path is None:
        document = load_json_config("config/robot.json")
    else:
        import json

        value: Any = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise TypeError("robot configuration must be a JSON object")
        document = value
    if str(document.get("schema_version")) != "1.0":
        raise ValueError("unsupported robot configuration schema_version")

    base = document["base_frame"]
    tool = document["tool_frame"]
    joint_rows = document["joints"]
    if not isinstance(joint_rows, list) or len(joint_rows) != 6:
        raise ValueError("robot configuration must define exactly six joints")
    joints: list[JointSpec] = []
    seen_names: set[str] = set()
    for index, row in enumerate(joint_rows):
        name = str(row["name"])
        if name.casefold() in seen_names:
            raise ValueError(f"duplicate joint name: {name}")
        seen_names.add(name.casefold())
        axis = _vector3(row["axis"], f"joints[{index}].axis")
        axis_norm = math.sqrt(sum(value * value for value in axis))
        if abs(axis_norm - 1.0) > 1e-9:
            raise ValueError(f"joint {name} axis must be normalized")
        limits = row["limit_rad"]
        lower, upper = float(limits[0]), float(limits[1])
        if lower >= upper:
            raise ValueError(f"joint {name} limits are invalid")
        joints.append(
            JointSpec(
                name,
                axis,
                _vector3(row["link_offset_m"], f"joints[{index}].link_offset_m"),
                lower,
                upper,
                _positive(row["max_velocity_rad_s"], f"{name}.max_velocity_rad_s"),
                _positive(row["max_acceleration_rad_s2"], f"{name}.max_acceleration_rad_s2"),
                _positive(row["max_jerk_rad_s3"], f"{name}.max_jerk_rad_s3"),
            )
        )

    targets = document["named_targets"]
    named_poses = {
        name: Pose(
            _vector3(targets[name]["position_m"], f"{name}.position_m"),
            _quaternion(targets[name]["quaternion_xyzw"], f"{name}.quaternion_xyzw"),
        )
        for name in ("pick_tcp", "left_place_tcp", "right_place_tcp")
    }
    ik = document["ik"]
    trajectory = document["trajectory"]
    motion = document["motion"]
    collision = document["collision"]
    static_aabbs = tuple(
        AABBSpec(
            str(item["name"]),
            _vector3(item["minimum_m"], "collision.minimum_m"),
            _vector3(item["maximum_m"], "collision.maximum_m"),
        )
        for item in collision.get("static_aabbs", [])
    )
    config = RobotConfig(
        str(document["schema_version"]),
        str(document["model"]),
        bool(document["provisional_until_kinematics_phase"]),
        Pose(
            _vector3(base["position_m"], "base.position_m"),
            _quaternion(base["quaternion_xyzw"], "base.quaternion_xyzw"),
        ),
        Pose(
            _vector3(tool["position_m"], "tool.position_m"),
            _quaternion(tool["quaternion_xyzw"], "tool.quaternion_xyzw"),
        ),
        tuple(joints),
        _joints(targets["home_joint_rad"], "home_joint_rad"),
        named_poses,
        {int(key): str(value) for key, value in document["programs"].items()},
        IKSettings(
            _positive(ik["position_tolerance_m"], "ik.position_tolerance_m"),
            _positive(ik["orientation_tolerance_rad"], "ik.orientation_tolerance_rad"),
            int(ik["max_iterations"]),
            _positive(ik["damping"], "ik.damping"),
            _positive(ik["max_step_rad"], "ik.max_step_rad"),
            _positive(ik["orientation_weight"], "ik.orientation_weight"),
            tuple(float(value) for value in ik["seed_shoulder_rad"]),
            tuple(float(value) for value in ik["seed_elbow_rad"]),
        ),
        TrajectorySettings(
            _positive(trajectory["sample_period_s"], "trajectory.sample_period_s"),
            int(trajectory["collision_sample_stride"]),
        ),
        MotionSettings(
            _positive(motion["approach_clearance_m"], "motion.approach_clearance_m"),
            _positive(motion["gripper_open_width_m"], "motion.gripper_open_width_m"),
            _positive(motion["gripper_closed_width_m"], "motion.gripper_closed_width_m"),
        ),
        CollisionSettings(
            _positive(collision["link_radius_m"], "collision.link_radius_m"),
            float(collision["ground_z_m"]),
            float(collision["ground_clearance_m"]),
            float(collision["self_collision_margin_m"]),
            static_aabbs,
        ),
        source_path,
    )
    for value, joint in zip(config.home_joints, config.joints, strict=True):
        if value < joint.lower_rad or value > joint.upper_rad:
            raise ValueError(f"home position violates {joint.name} limits")
    if config.programs != {1: "right", 2: "left"}:
        raise ValueError("program mapping must be 1=right and 2=left")
    return config
