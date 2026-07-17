"""Local point-to-point time parameterization using the audited Ruckig wheel."""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass

import ruckig

from .kinematics import JointLimitError
from .model import JointVector, RobotConfig


class TrajectoryPlanningError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class TrajectoryPoint:
    time_s: float
    position: JointVector
    velocity: JointVector
    acceleration: JointVector


@dataclass(frozen=True, slots=True)
class JointTrajectory:
    points: tuple[TrajectoryPoint, ...]
    duration_s: float

    def sample(self, time_s: float) -> TrajectoryPoint:
        if time_s <= 0.0:
            return self.points[0]
        if time_s >= self.duration_s:
            return self.points[-1]
        times = [point.time_s for point in self.points]
        right_index = bisect.bisect_right(times, time_s)
        left = self.points[right_index - 1]
        right = self.points[right_index]
        fraction = (time_s - left.time_s) / (right.time_s - left.time_s)

        def blend(a: JointVector, b: JointVector) -> JointVector:
            return tuple(
                left_value + (right_value - left_value) * fraction
                for left_value, right_value in zip(a, b, strict=True)
            )  # type: ignore[return-value]

        return TrajectoryPoint(
            time_s,
            blend(left.position, right.position),
            blend(left.velocity, right.velocity),
            blend(left.acceleration, right.acceleration),
        )


class RuckigTrajectoryPlanner:
    def __init__(self, config: RobotConfig, *, sample_period_s: float | None = None) -> None:
        self.config = config
        self.sample_period_s = sample_period_s or config.trajectory.sample_period_s
        if self.sample_period_s <= 0.0:
            raise ValueError("trajectory sample period must be positive")

    def plan(
        self,
        start: JointVector,
        target: JointVector,
        *,
        start_velocity: JointVector | None = None,
    ) -> JointTrajectory:
        self._check_limits(start)
        self._check_limits(target)
        if all(abs(a - b) <= 1e-12 for a, b in zip(start, target, strict=True)):
            zero: JointVector = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
            point = TrajectoryPoint(0.0, start, zero, zero)
            return JointTrajectory((point,), 0.0)

        dof = 6
        input_parameter = ruckig.InputParameter(dof)
        trajectory = ruckig.Trajectory(dof)
        input_parameter.current_position = list(start)
        input_parameter.current_velocity = list(start_velocity or (0.0,) * dof)
        input_parameter.current_acceleration = [0.0] * dof
        input_parameter.target_position = list(target)
        input_parameter.target_velocity = [0.0] * dof
        input_parameter.target_acceleration = [0.0] * dof
        input_parameter.max_velocity = [joint.max_velocity_rad_s for joint in self.config.joints]
        input_parameter.max_acceleration = [
            joint.max_acceleration_rad_s2 for joint in self.config.joints
        ]
        input_parameter.max_jerk = [joint.max_jerk_rad_s3 for joint in self.config.joints]
        input_parameter.min_position = [joint.lower_rad for joint in self.config.joints]
        input_parameter.max_position = [joint.upper_rad for joint in self.config.joints]
        result = ruckig.Ruckig(dof, self.sample_period_s).calculate(
            input_parameter, trajectory
        )
        if result not in (ruckig.Result.Working, ruckig.Result.Finished):
            raise TrajectoryPlanningError(f"Ruckig failed with {result}")
        duration = float(trajectory.duration)
        if not math.isfinite(duration) or duration <= 0.0:
            raise TrajectoryPlanningError(f"Ruckig returned invalid duration {duration}")
        sample_count = max(1, math.ceil(duration / self.sample_period_s))
        times = [index * self.sample_period_s for index in range(sample_count)] + [duration]
        points: list[TrajectoryPoint] = []
        for time_s in times:
            position, velocity, acceleration = trajectory.at_time(time_s)
            if abs(time_s - duration) <= 1e-12:
                position = list(target)
                velocity = [0.0] * dof
                acceleration = [0.0] * dof
            point = TrajectoryPoint(
                float(time_s),
                tuple(float(value) for value in position),  # type: ignore[arg-type]
                tuple(float(value) for value in velocity),  # type: ignore[arg-type]
                tuple(float(value) for value in acceleration),  # type: ignore[arg-type]
            )
            self._validate_point(point)
            points.append(point)
        return JointTrajectory(tuple(points), duration)

    def _check_limits(self, joints: JointVector) -> None:
        for value, spec in zip(joints, self.config.joints, strict=True):
            if value < spec.lower_rad - 1e-9 or value > spec.upper_rad + 1e-9:
                raise JointLimitError(f"trajectory position violates {spec.name} limit")

    def _validate_point(self, point: TrajectoryPoint) -> None:
        self._check_limits(point.position)
        for index, spec in enumerate(self.config.joints):
            if abs(point.velocity[index]) > spec.max_velocity_rad_s + 1e-7:
                raise TrajectoryPlanningError(f"Ruckig velocity violates {spec.name} limit")
            if abs(point.acceleration[index]) > spec.max_acceleration_rad_s2 + 1e-7:
                raise TrajectoryPlanningError(f"Ruckig acceleration violates {spec.name} limit")
