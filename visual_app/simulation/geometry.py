"""Display-only robot link geometry derived from the shared robot JSON parameters."""

from __future__ import annotations

import math
from dataclasses import dataclass

from shared.config import load_json_config

from .config import JointVector, Vector3, VisualPose, quaternion, vector3

Matrix3 = tuple[Vector3, Vector3, Vector3]


def _dot(left: Vector3, right: Vector3) -> float:
    return sum(a * b for a, b in zip(left, right, strict=True))


def _mat_vec(matrix: Matrix3, vector: Vector3) -> Vector3:
    return tuple(_dot(row, vector) for row in matrix)  # type: ignore[return-value]


def _mat_mul(left: Matrix3, right: Matrix3) -> Matrix3:
    columns = tuple(zip(*right, strict=True))
    return tuple(tuple(_dot(row, column) for column in columns) for row in left)  # type: ignore[return-value]


def _rotation(axis: Vector3, angle: float) -> Matrix3:
    x, y, z = axis
    c, s, t = math.cos(angle), math.sin(angle), 1.0 - math.cos(angle)
    return (
        (c + x * x * t, x * y * t - z * s, x * z * t + y * s),
        (y * x * t + z * s, c + y * y * t, y * z * t - x * s),
        (z * x * t - y * s, z * y * t + x * s, c + z * z * t),
    )


def _quaternion_matrix(value: tuple[float, float, float, float]) -> Matrix3:
    x, y, z, w = value
    return (
        (1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)),
        (2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)),
        (2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)),
    )


@dataclass(frozen=True, slots=True)
class RobotVisualGeometry:
    base_pose: VisualPose
    tool_pose: VisualPose
    axes: tuple[Vector3, ...]
    offsets_m: tuple[Vector3, ...]
    home_joints: JointVector
    named_tcp: dict[str, VisualPose]

    @classmethod
    def from_project_config(cls) -> RobotVisualGeometry:
        document = load_json_config("config/robot.json")
        base = document["base_frame"]
        tool = document["tool_frame"]
        targets = document["named_targets"]
        joints = document["joints"]
        return cls(
            VisualPose(
                vector3(base["position_m"], "base.position_m"),
                quaternion(base["quaternion_xyzw"], "base.quaternion"),
            ),
            VisualPose(
                vector3(tool["position_m"], "tool.position_m"),
                quaternion(tool["quaternion_xyzw"], "tool.quaternion"),
            ),
            tuple(vector3(item["axis"], "joint.axis") for item in joints),
            tuple(vector3(item["link_offset_m"], "joint.offset") for item in joints),
            tuple(float(value) for value in targets["home_joint_rad"]),  # type: ignore[arg-type]
            {
                name: VisualPose(
                    vector3(targets[name]["position_m"], f"{name}.position"),
                    quaternion(targets[name]["quaternion_xyzw"], f"{name}.quaternion"),
                )
                for name in ("pick_tcp", "left_place_tcp", "right_place_tcp")
            },
        )

    def link_points(self, joints: JointVector) -> tuple[Vector3, ...]:
        if len(joints) != 6:
            raise ValueError("robot display requires six joint values")
        position = self.base_pose.position_m
        rotation = _quaternion_matrix(self.base_pose.quaternion_xyzw)
        points: list[Vector3] = [position]
        for value, axis, offset in zip(joints, self.axes, self.offsets_m, strict=True):
            rotation = _mat_mul(rotation, _rotation(axis, value))
            delta = _mat_vec(rotation, offset)
            position = tuple(position[index] + delta[index] for index in range(3))  # type: ignore[assignment]
            points.append(position)
        tool_delta = _mat_vec(rotation, self.tool_pose.position_m)
        position = tuple(position[index] + tool_delta[index] for index in range(3))  # type: ignore[assignment]
        points.append(position)
        return tuple(points)
