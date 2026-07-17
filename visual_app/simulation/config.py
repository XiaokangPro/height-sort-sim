"""Typed SI-unit configuration for the Stage-4 production-line scene."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping, Sequence

from shared.config import load_json_config

Vector3 = tuple[float, float, float]
Quaternion = tuple[float, float, float, float]
JointVector = tuple[float, float, float, float, float, float]


class BoxKind(str, Enum):
    HIGH = "high"
    LOW = "low"


def vector3(value: Sequence[Any], name: str) -> Vector3:
    if len(value) != 3:
        raise ValueError(f"{name} must contain three values")
    result = tuple(float(item) for item in value)
    if not all(math.isfinite(item) for item in result):
        raise ValueError(f"{name} contains a non-finite value")
    return result  # type: ignore[return-value]


def quaternion(value: Sequence[Any], name: str) -> Quaternion:
    if len(value) != 4:
        raise ValueError(f"{name} must contain four values")
    result = tuple(float(item) for item in value)
    length = math.sqrt(sum(item * item for item in result))
    if length <= 1e-12:
        raise ValueError(f"{name} must not be zero")
    normalized = tuple(item / length for item in result)
    if normalized[3] < 0.0:
        normalized = tuple(-item for item in normalized)
    return normalized  # type: ignore[return-value]


@dataclass(frozen=True, slots=True)
class VisualPose:
    position_m: Vector3
    quaternion_xyzw: Quaternion


@dataclass(frozen=True, slots=True)
class AABB:
    name: str
    minimum_m: Vector3
    maximum_m: Vector3

    def __post_init__(self) -> None:
        if any(a >= b for a, b in zip(self.minimum_m, self.maximum_m, strict=True)):
            raise ValueError(f"AABB {self.name} minimum must be below maximum")

    @property
    def center_m(self) -> Vector3:
        return tuple((a + b) / 2.0 for a, b in zip(self.minimum_m, self.maximum_m, strict=True))  # type: ignore[return-value]

    @property
    def size_m(self) -> Vector3:
        return tuple(b - a for a, b in zip(self.minimum_m, self.maximum_m, strict=True))  # type: ignore[return-value]


@dataclass(frozen=True, slots=True)
class PlatformConfig:
    name: str
    center_m: Vector3
    size_m: Vector3

    @property
    def top_z_m(self) -> float:
        return self.center_m[2] + self.size_m[2] / 2.0

    @property
    def aabb(self) -> AABB:
        half = tuple(value / 2.0 for value in self.size_m)
        return AABB(
            self.name,
            tuple(self.center_m[i] - half[i] for i in range(3)),  # type: ignore[arg-type]
            tuple(self.center_m[i] + half[i] for i in range(3)),  # type: ignore[arg-type]
        )


@dataclass(frozen=True, slots=True)
class ConveyorConfig:
    platform: PlatformConfig
    belt_speed_m_s: float
    spawn_x_m: float
    loading_x_m: float


@dataclass(frozen=True, slots=True)
class BoxConfig:
    size_m: Vector3
    mass_kg: float


@dataclass(frozen=True, slots=True)
class SensorConfig:
    name: str
    volume: AABB


@dataclass(frozen=True, slots=True)
class CameraConfig:
    target_m: Vector3
    distance_m: float
    azimuth_deg: float
    elevation_deg: float
    near_m: float
    far_m: float


@dataclass(frozen=True, slots=True)
class SceneConfig:
    schema_version: str
    fixed_step_s: float
    max_frame_steps: int
    gravity_m_s2: Vector3
    conveyor: ConveyorConfig
    targets: Mapping[str, PlatformConfig]
    boxes: Mapping[BoxKind, BoxConfig]
    sensors: Mapping[str, SensorConfig]
    high_threshold_m: float
    max_tcp_box_distance_m: float
    drop_bottom_z_m: float
    robot_link_radius_m: float
    camera: CameraConfig


def _positive(value: Any, name: str) -> float:
    result = float(value)
    if not math.isfinite(result) or result <= 0.0:
        raise ValueError(f"{name} must be positive")
    return result


def _platform(name: str, value: Mapping[str, Any]) -> PlatformConfig:
    return PlatformConfig(
        name,
        vector3(value["center_m"], f"{name}.center_m"),
        vector3(value["size_m"], f"{name}.size_m"),
    )


def _sensor(name: str, value: Mapping[str, Any]) -> SensorConfig:
    center = vector3(value["center_m"], f"sensor.{name}.center_m")
    size = vector3(value["size_m"], f"sensor.{name}.size_m")
    half = tuple(item / 2.0 for item in size)
    return SensorConfig(
        name,
        AABB(
            name,
            tuple(center[index] - half[index] for index in range(3)),  # type: ignore[arg-type]
            tuple(center[index] + half[index] for index in range(3)),  # type: ignore[arg-type]
        ),
    )


def load_scene_config() -> SceneConfig:
    document = load_json_config("config/scene.json")
    if str(document.get("schema_version")) != "1.0":
        raise ValueError("unsupported scene schema_version")
    units = document["units"]
    if units != {"length": "meter", "mass": "kilogram", "time": "second"}:
        raise ValueError("scene units must be meter/kilogram/second")
    if str(document["world"]["up_axis"]) != "+Z":
        raise ValueError("scene world must use +Z up")
    conveyor_row = document["conveyor"]
    conveyor_platform = _platform("input_conveyor", conveyor_row)
    box_rows = document["boxes"]
    sensor_rows = document["sensors"]
    camera = document["camera"]
    config = SceneConfig(
        "1.0",
        _positive(document["fixed_step_s"], "fixed_step_s"),
        int(document["max_frame_steps"]),
        vector3(document["world"]["gravity_m_s2"], "gravity_m_s2"),
        ConveyorConfig(
            conveyor_platform,
            _positive(conveyor_row["belt_speed_m_s"], "belt_speed_m_s"),
            float(conveyor_row["spawn_x_m"]),
            float(conveyor_row["loading_x_m"]),
        ),
        {
            name: _platform(f"{name}_target", value)
            for name, value in document["targets"].items()
        },
        {
            BoxKind(name): BoxConfig(
                vector3(value["size_m"], f"box.{name}.size_m"),
                _positive(value["mass_kg"], f"box.{name}.mass_kg"),
            )
            for name, value in box_rows.items()
        },
        {name: _sensor(name, value) for name, value in sensor_rows.items()},
        _positive(sensor_rows["height"]["high_threshold_m"], "high_threshold_m"),
        _positive(
            document["attachment"]["max_tcp_box_distance_m"],
            "max_tcp_box_distance_m",
        ),
        float(document["drop_bottom_z_m"]),
        _positive(document["robot_link_radius_m"], "robot_link_radius_m"),
        CameraConfig(
            vector3(camera["target_m"], "camera.target_m"),
            _positive(camera["distance_m"], "camera.distance_m"),
            float(camera["azimuth_deg"]),
            float(camera["elevation_deg"]),
            _positive(camera["near_m"], "camera.near_m"),
            _positive(camera["far_m"], "camera.far_m"),
        ),
    )
    if config.max_frame_steps <= 0:
        raise ValueError("max_frame_steps must be positive")
    return config
