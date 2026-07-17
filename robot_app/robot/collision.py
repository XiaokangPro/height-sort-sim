"""Deterministic link-capsule, ground, and AABB collision checks."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .kinematics import RobotKinematics
from .math3d import add, dot, norm, scale, subtract
from .model import JointVector, RobotConfig, Vector3
from .trajectory import JointTrajectory


class TrajectoryCollisionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class AABB:
    name: str
    minimum_m: Vector3
    maximum_m: Vector3

    def __post_init__(self) -> None:
        if any(a >= b for a, b in zip(self.minimum_m, self.maximum_m, strict=True)):
            raise ValueError(f"AABB {self.name} minimum must be below maximum")


@dataclass(frozen=True, slots=True)
class CollisionResult:
    colliding: bool
    reason: str = ""


class CollisionChecker:
    def __init__(
        self,
        config: RobotConfig,
        kinematics: RobotKinematics,
        *,
        obstacles: tuple[AABB, ...] | None = None,
    ) -> None:
        self.config = config
        self.kinematics = kinematics
        self.obstacles = obstacles or tuple(
            AABB(item.name, item.minimum_m, item.maximum_m)
            for item in config.collision.static_aabbs
        )

    def check(self, joints: JointVector) -> CollisionResult:
        details = self.kinematics.forward_details(joints)
        points = details.link_points_m
        radius = self.config.collision.link_radius_m
        ground_limit = (
            self.config.collision.ground_z_m + self.config.collision.ground_clearance_m
        )
        for index, point in enumerate(points[1:], start=1):
            if point[2] - radius < ground_limit:
                return CollisionResult(True, f"link point {index} intersects ground")

        segments = tuple(zip(points, points[1:], strict=False))
        self_limit = 2.0 * radius + self.config.collision.self_collision_margin_m
        for left_index, left in enumerate(segments):
            for right_index in range(left_index + 2, len(segments)):
                if left_index == 0 and right_index == 2:
                    continue
                distance = _segment_distance(left[0], left[1], segments[right_index][0], segments[right_index][1])
                if distance < self_limit:
                    return CollisionResult(
                        True,
                        f"self collision between links {left_index} and {right_index}",
                    )

        for segment_index, (start, end) in enumerate(segments):
            for obstacle in self.obstacles:
                if _segment_aabb_distance(start, end, obstacle, radius) <= radius:
                    return CollisionResult(
                        True, f"link {segment_index} intersects obstacle {obstacle.name}"
                    )
        return CollisionResult(False)

    def validate_trajectory(self, trajectory: JointTrajectory) -> None:
        stride = max(1, self.config.trajectory.collision_sample_stride)
        selected = list(trajectory.points[::stride])
        if not selected or selected[-1] is not trajectory.points[-1]:
            selected.append(trajectory.points[-1])
        for point in selected:
            result = self.check(point.position)
            if result.colliding:
                raise TrajectoryCollisionError(
                    f"collision at t={point.time_s:.4f}s: {result.reason}"
                )


def _segment_distance(p1: Vector3, q1: Vector3, p2: Vector3, q2: Vector3) -> float:
    direction1 = subtract(q1, p1)
    direction2 = subtract(q2, p2)
    between = subtract(p1, p2)
    a = dot(direction1, direction1)
    e = dot(direction2, direction2)
    epsilon = 1e-12
    if a <= epsilon and e <= epsilon:
        return norm(subtract(p1, p2))
    if a <= epsilon:
        s = 0.0
        t = min(1.0, max(0.0, dot(direction2, between) / e))
    else:
        c = dot(direction1, between)
        if e <= epsilon:
            t = 0.0
            s = min(1.0, max(0.0, -c / a))
        else:
            b = dot(direction1, direction2)
            denominator = a * e - b * b
            s = 0.0 if abs(denominator) <= epsilon else min(1.0, max(0.0, (b * dot(direction2, between) - c * e) / denominator))
            t = (b * s + dot(direction2, between)) / e
            if t < 0.0:
                t = 0.0
                s = min(1.0, max(0.0, -c / a))
            elif t > 1.0:
                t = 1.0
                s = min(1.0, max(0.0, (b - c) / a))
    closest1 = add(p1, scale(direction1, s))
    closest2 = add(p2, scale(direction2, t))
    return norm(subtract(closest1, closest2))


def _point_aabb_distance(point: Vector3, obstacle: AABB) -> float:
    squared = 0.0
    for value, lower, upper in zip(point, obstacle.minimum_m, obstacle.maximum_m, strict=True):
        if value < lower:
            squared += (lower - value) ** 2
        elif value > upper:
            squared += (value - upper) ** 2
    return math.sqrt(squared)


def _segment_aabb_distance(
    start: Vector3, end: Vector3, obstacle: AABB, radius: float
) -> float:
    length = norm(subtract(end, start))
    sample_count = max(2, math.ceil(length / max(0.005, radius * 0.5)))
    direction = subtract(end, start)
    return min(
        _point_aabb_distance(add(start, scale(direction, index / sample_count)), obstacle)
        for index in range(sample_count + 1)
    )
