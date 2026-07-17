"""Forward and multi-seed damped-least-squares inverse kinematics."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .math3d import (
    Matrix3,
    add,
    axis_angle,
    cross,
    mat_mul,
    mat_vec,
    matrix_to_quaternion,
    norm,
    orientation_error,
    quaternion_to_matrix,
    scale,
    solve_linear,
    subtract,
)
from .model import JointVector, Pose, RobotConfig, Vector3


class IKError(RuntimeError):
    pass


class JointLimitError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class ForwardDetails:
    pose: Pose
    joint_origins_m: tuple[Vector3, ...]
    joint_axes_world: tuple[Vector3, ...]
    link_points_m: tuple[Vector3, ...]


@dataclass(frozen=True, slots=True)
class IKResult:
    joints: JointVector
    candidates: tuple[JointVector, ...]
    position_error_m: float
    orientation_error_rad: float


class RobotKinematics:
    def __init__(self, config: RobotConfig) -> None:
        self.config = config

    def check_joint_limits(self, joints: JointVector) -> None:
        if len(joints) != 6:
            raise JointLimitError("expected six joint values")
        for value, spec in zip(joints, self.config.joints, strict=True):
            if not math.isfinite(value):
                raise JointLimitError(f"{spec.name} is not finite")
            if value < spec.lower_rad - 1e-10 or value > spec.upper_rad + 1e-10:
                raise JointLimitError(
                    f"{spec.name}={value:.6f} outside [{spec.lower_rad:.6f}, {spec.upper_rad:.6f}]"
                )

    def forward(self, joints: JointVector) -> Pose:
        return self.forward_details(joints).pose

    def forward_details(self, joints: JointVector) -> ForwardDetails:
        self.check_joint_limits(joints)
        position = self.config.base_pose.position_m
        rotation = quaternion_to_matrix(self.config.base_pose.quaternion_xyzw)
        origins: list[Vector3] = []
        axes: list[Vector3] = []
        points: list[Vector3] = [position]
        for value, spec in zip(joints, self.config.joints, strict=True):
            origins.append(position)
            axes.append(mat_vec(rotation, spec.axis))
            rotation = mat_mul(rotation, axis_angle(spec.axis, value))
            position = add(position, mat_vec(rotation, spec.link_offset_m))
            points.append(position)
        position = add(position, mat_vec(rotation, self.config.tool_pose.position_m))
        rotation = mat_mul(rotation, quaternion_to_matrix(self.config.tool_pose.quaternion_xyzw))
        points.append(position)
        return ForwardDetails(
            Pose(position, matrix_to_quaternion(rotation)),
            tuple(origins),
            tuple(axes),
            tuple(points),
        )

    def pose_error(self, current: Pose, target: Pose) -> tuple[float, float]:
        return (
            norm(subtract(target.position_m, current.position_m)),
            norm(orientation_error(current.quaternion_xyzw, target.quaternion_xyzw)),
        )

    def inverse(self, target: Pose, *, current_joints: JointVector) -> IKResult:
        self.check_joint_limits(current_joints)
        candidates: list[JointVector] = []
        best_error = (math.inf, math.inf)
        for seed in self._seeds(target, current_joints):
            solution, errors = self._solve_seed(target, seed)
            if errors < best_error:
                best_error = errors
            if solution is None:
                continue
            if not any(self._joint_distance(solution, item) < 1e-4 for item in candidates):
                candidates.append(solution)
        if not candidates:
            raise IKError(
                "inverse kinematics failed: "
                f"best position error={best_error[0]:.6f} m, "
                f"orientation error={best_error[1]:.6f} rad"
            )
        selected = min(candidates, key=lambda item: self._selection_cost(item, current_joints))
        position_error, orientation_error_rad = self.pose_error(self.forward(selected), target)
        return IKResult(
            selected,
            tuple(candidates),
            position_error,
            orientation_error_rad,
        )

    def _solve_seed(
        self, target: Pose, seed: JointVector
    ) -> tuple[JointVector | None, tuple[float, float]]:
        joints = list(seed)
        settings = self.config.ik
        best = (math.inf, math.inf)
        for _ in range(settings.max_iterations):
            details = self.forward_details(tuple(joints))  # type: ignore[arg-type]
            position_delta = subtract(target.position_m, details.pose.position_m)
            orientation_delta = orientation_error(
                details.pose.quaternion_xyzw, target.quaternion_xyzw
            )
            position_error = norm(position_delta)
            orientation_error_rad = norm(orientation_delta)
            best = min(best, (position_error, orientation_error_rad))
            if (
                position_error <= settings.position_tolerance_m
                and orientation_error_rad <= settings.orientation_tolerance_rad
            ):
                result: JointVector = tuple(joints)  # type: ignore[assignment]
                return result, (position_error, orientation_error_rad)

            tcp = details.pose.position_m
            jacobian = [[0.0] * 6 for _ in range(6)]
            for column, (origin, axis) in enumerate(
                zip(details.joint_origins_m, details.joint_axes_world, strict=True)
            ):
                linear = cross(axis, subtract(tcp, origin))
                for row in range(3):
                    jacobian[row][column] = linear[row]
                    jacobian[row + 3][column] = axis[row] * settings.orientation_weight
            error = [*position_delta, *scale(orientation_delta, settings.orientation_weight)]
            system = [[0.0] * 6 for _ in range(6)]
            for row in range(6):
                for column in range(6):
                    system[row][column] = sum(
                        jacobian[row][index] * jacobian[column][index]
                        for index in range(6)
                    )
                system[row][row] += settings.damping * settings.damping
            try:
                intermediate = solve_linear(system, error)
            except ArithmeticError:
                return None, best
            delta = [
                sum(jacobian[row][column] * intermediate[row] for row in range(6))
                for column in range(6)
            ]
            magnitude = max(abs(value) for value in delta)
            if magnitude > settings.max_step_rad:
                factor = settings.max_step_rad / magnitude
                delta = [value * factor for value in delta]
            for index, (value, spec) in enumerate(zip(delta, self.config.joints, strict=True)):
                joints[index] = min(spec.upper_rad, max(spec.lower_rad, joints[index] + value))
        return None, best

    def _seeds(self, target: Pose, current: JointVector) -> tuple[JointVector, ...]:
        home = self.config.home_joints
        base = self.config.base_pose.position_m
        azimuth = math.atan2(target.position_m[1] - base[1], target.position_m[0] - base[0])
        seeds: list[JointVector] = [current, home]
        for shoulder in self.config.ik.seed_shoulder_rad:
            for elbow in self.config.ik.seed_elbow_rad:
                raw = (azimuth, shoulder, elbow, home[3], home[4], home[5])
                seeds.append(self._clamp(raw))
                seeds.append(self._clamp((azimuth, shoulder, elbow, math.pi, -home[4], -math.pi)))
        seeds.append(self._clamp((-azimuth, -current[1], -current[2], -current[3], -current[4], -current[5])))
        unique: list[JointVector] = []
        for seed in seeds:
            if not any(self._joint_distance(seed, item) < 1e-8 for item in unique):
                unique.append(seed)
        return tuple(unique)

    def _clamp(self, values: tuple[float, ...]) -> JointVector:
        return tuple(
            min(spec.upper_rad, max(spec.lower_rad, value))
            for value, spec in zip(values, self.config.joints, strict=True)
        )  # type: ignore[return-value]

    @staticmethod
    def _joint_distance(left: JointVector, right: JointVector) -> float:
        return math.sqrt(sum((a - b) ** 2 for a, b in zip(left, right, strict=True)))

    def _selection_cost(self, candidate: JointVector, current: JointVector) -> float:
        motion = sum((a - b) ** 2 for a, b in zip(candidate, current, strict=True))
        center_penalty = 0.0
        for value, spec in zip(candidate, self.config.joints, strict=True):
            half_range = (spec.upper_rad - spec.lower_rad) / 2.0
            center = (spec.upper_rad + spec.lower_rad) / 2.0
            center_penalty += ((value - center) / half_range) ** 4
        return motion + 0.002 * center_penalty
