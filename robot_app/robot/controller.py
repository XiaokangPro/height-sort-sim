"""Deterministic robot execution state machine and pick/place programs."""

from __future__ import annotations

import collections
import threading
from dataclasses import dataclass
from enum import Enum

from .collision import CollisionChecker, TrajectoryCollisionError
from .kinematics import IKError, JointLimitError, RobotKinematics
from .model import JointVector, Pose, RobotConfig
from .trajectory import (
    JointTrajectory,
    RuckigTrajectoryPlanner,
    TrajectoryPlanningError,
)


class RobotState(str, Enum):
    NOT_READY = "NotReady"
    READY = "Ready"
    BUSY = "Busy"
    DONE = "Done"
    FAULT = "Fault"
    PAUSED = "Paused"


@dataclass(frozen=True, slots=True)
class CommandResult:
    accepted: bool
    reason: str


@dataclass(frozen=True, slots=True)
class MotionStep:
    name: str
    trajectory: JointTrajectory


@dataclass(frozen=True, slots=True)
class GripperStep:
    name: str
    close: bool


ProgramStep = MotionStep | GripperStep


@dataclass(frozen=True, slots=True)
class RobotSnapshot:
    state: RobotState
    program_number: int | None
    trace_id: str | None
    joints: JointVector
    velocity_rad_s: JointVector
    tcp_pose: Pose
    gripper_state: str
    gripper_width_m: float
    done: bool
    fault_code: str | None
    fault_message: str
    active_step: str
    progress: float
    completed_cycles: int
    completed_steps: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class HistoryPoint:
    elapsed_s: float
    joints: JointVector
    state: RobotState
    step: str


class RobotController:
    def __init__(
        self,
        config: RobotConfig,
        kinematics: RobotKinematics,
        planner: RuckigTrajectoryPlanner,
        collision_checker: CollisionChecker,
    ) -> None:
        self.config = config
        self.kinematics = kinematics
        self.planner = planner
        self.collision_checker = collision_checker
        self._lock = threading.RLock()
        self._state = RobotState.NOT_READY
        self._joints = config.home_joints
        self._velocity: JointVector = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        self._program_number: int | None = None
        self._trace_id: str | None = None
        self._done = False
        self._fault_code: str | None = None
        self._fault_message = ""
        self._gripper_closed = False
        self._steps: tuple[ProgramStep, ...] = ()
        self._step_index = 0
        self._step_elapsed_s = 0.0
        self._program_elapsed_s = 0.0
        self._completed_cycles = 0
        self._completed_steps: list[str] = []
        self._named_joints: dict[str, JointVector] = {}
        self._history: collections.deque[HistoryPoint] = collections.deque(maxlen=3000)

    @property
    def state(self) -> RobotState:
        with self._lock:
            return self._state

    def initialize(self) -> CommandResult:
        with self._lock:
            try:
                self.kinematics.check_joint_limits(self.config.home_joints)
                self._solve_named_waypoints()
            except (IKError, JointLimitError) as exc:
                self._enter_fault("IK_FAILED", str(exc))
                return CommandResult(False, self._fault_message)
            self._joints = self.config.home_joints
            self._velocity = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
            self._state = RobotState.READY
            self._fault_code = None
            self._fault_message = ""
            return CommandResult(True, "robot initialized and ready")

    def can_start(self, program_number: int) -> CommandResult:
        with self._lock:
            if program_number not in self.config.programs:
                return CommandResult(False, f"unsupported program number {program_number}")
            if self._state != RobotState.READY:
                return CommandResult(False, f"robot state is {self._state.value}, not Ready")
            return CommandResult(True, "accepted")

    def start(self, program_number: int, trace_id: str) -> CommandResult:
        with self._lock:
            decision = self.can_start(program_number)
            if not decision.accepted:
                return decision
            try:
                steps = self._build_program(program_number)
            except IKError as exc:
                self._enter_fault("IK_FAILED", str(exc))
                return CommandResult(False, self._fault_message)
            except JointLimitError as exc:
                self._enter_fault("JOINT_LIMIT", str(exc))
                return CommandResult(False, self._fault_message)
            except TrajectoryCollisionError as exc:
                self._enter_fault("COLLISION", str(exc))
                return CommandResult(False, self._fault_message)
            except TrajectoryPlanningError as exc:
                self._enter_fault("TRAJECTORY", str(exc))
                return CommandResult(False, self._fault_message)
            self._steps = steps
            self._step_index = 0
            self._step_elapsed_s = 0.0
            self._program_elapsed_s = 0.0
            self._program_number = program_number
            self._trace_id = trace_id
            self._done = False
            self._fault_code = None
            self._fault_message = ""
            self._completed_steps = []
            self._state = RobotState.BUSY
            return CommandResult(True, "program started")

    def update(self, delta_time_s: float) -> None:
        if delta_time_s <= 0.0:
            raise ValueError("delta_time_s must be positive")
        with self._lock:
            if self._state != RobotState.BUSY:
                return
            self._program_elapsed_s += delta_time_s
            while self._state == RobotState.BUSY and self._step_index < len(self._steps):
                step = self._steps[self._step_index]
                if isinstance(step, GripperStep):
                    self._gripper_closed = step.close
                    self._completed_steps.append(step.name)
                    self._step_index += 1
                    self._step_elapsed_s = 0.0
                    continue
                self._step_elapsed_s += delta_time_s
                point = step.trajectory.sample(self._step_elapsed_s)
                try:
                    self.kinematics.check_joint_limits(point.position)
                except JointLimitError as exc:
                    self._enter_fault("JOINT_LIMIT", str(exc))
                    return
                collision = self.collision_checker.check(point.position)
                if collision.colliding:
                    self._enter_fault("COLLISION", collision.reason)
                    return
                self._joints = point.position
                self._velocity = point.velocity
                self._history.append(
                    HistoryPoint(
                        self._program_elapsed_s,
                        self._joints,
                        self._state,
                        step.name,
                    )
                )
                if self._step_elapsed_s + 1e-12 < step.trajectory.duration_s:
                    return
                self._joints = step.trajectory.points[-1].position
                self._velocity = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
                self._completed_steps.append(step.name)
                self._step_index += 1
                self._step_elapsed_s = 0.0
                return
            if self._state == RobotState.BUSY and self._step_index >= len(self._steps):
                self._state = RobotState.DONE
                self._done = True
                self._completed_cycles += 1

    def pause(self) -> CommandResult:
        with self._lock:
            if self._state != RobotState.BUSY:
                return CommandResult(False, "pause requires Busy state")
            self._state = RobotState.PAUSED
            self._velocity = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
            return CommandResult(True, "paused")

    def resume(self) -> CommandResult:
        with self._lock:
            if self._state != RobotState.PAUSED:
                return CommandResult(False, "resume requires Paused state")
            self._state = RobotState.BUSY
            return CommandResult(True, "resumed")

    def stop(self) -> CommandResult:
        with self._lock:
            if self._state not in (RobotState.BUSY, RobotState.PAUSED):
                return CommandResult(False, "stop requires Busy or Paused state")
            self._steps = ()
            self._step_index = 0
            self._velocity = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
            self._done = False
            self._state = RobotState.READY
            return CommandResult(True, "program stopped without Done")

    def emergency_stop(self) -> CommandResult:
        with self._lock:
            if self._state == RobotState.NOT_READY:
                return CommandResult(False, "robot is not initialized")
            self._enter_fault("ESTOP", "emergency stop activated")
            return CommandResult(True, "emergency stop activated")

    def fault(self, code: str, message: str) -> None:
        if not code:
            raise ValueError("fault code must not be empty")
        with self._lock:
            self._enter_fault(code, message)

    def reset(self) -> CommandResult:
        with self._lock:
            home_collision = self.collision_checker.check(self.config.home_joints)
            if home_collision.colliding:
                return CommandResult(False, f"home is not safe: {home_collision.reason}")
            self._joints = self.config.home_joints
            self._velocity = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
            self._program_number = None
            self._trace_id = None
            self._done = False
            self._fault_code = None
            self._fault_message = ""
            self._gripper_closed = False
            self._steps = ()
            self._step_index = 0
            self._step_elapsed_s = 0.0
            self._completed_steps = []
            self._state = RobotState.READY
            return CommandResult(True, "robot reset to Home and Ready")

    def set_joint_state(self, joints: JointVector) -> CommandResult:
        with self._lock:
            try:
                self.kinematics.check_joint_limits(joints)
            except JointLimitError as exc:
                self._enter_fault("JOINT_LIMIT", str(exc))
                return CommandResult(False, str(exc))
            collision = self.collision_checker.check(joints)
            if collision.colliding:
                self._enter_fault("COLLISION", collision.reason)
                return CommandResult(False, collision.reason)
            self._joints = joints
            return CommandResult(True, "joint state accepted")

    def snapshot(self) -> RobotSnapshot:
        with self._lock:
            active_step = ""
            progress = 0.0
            if self._step_index < len(self._steps):
                step = self._steps[self._step_index]
                active_step = step.name
                if isinstance(step, MotionStep) and step.trajectory.duration_s > 0.0:
                    progress = min(1.0, self._step_elapsed_s / step.trajectory.duration_s)
            return RobotSnapshot(
                self._state,
                self._program_number,
                self._trace_id,
                self._joints,
                self._velocity,
                self.kinematics.forward(self._joints),
                "closed" if self._gripper_closed else "open",
                (
                    self.config.motion.gripper_closed_width_m
                    if self._gripper_closed
                    else self.config.motion.gripper_open_width_m
                ),
                self._done,
                self._fault_code,
                self._fault_message,
                active_step,
                progress,
                self._completed_cycles,
                tuple(self._completed_steps),
            )

    def history(self) -> tuple[HistoryPoint, ...]:
        with self._lock:
            return tuple(self._history)

    def _solve_named_waypoints(self) -> None:
        clearance = self.config.motion.approach_clearance_m
        pick = self.config.named_poses["pick_tcp"]
        pick_approach = pick.with_position(
            (pick.position_m[0], pick.position_m[1], pick.position_m[2] + clearance)
        )
        current = self.config.home_joints
        self._named_joints["pick_approach"] = self.kinematics.inverse(
            pick_approach, current_joints=current
        ).joints
        self._named_joints["pick_tcp"] = self.kinematics.inverse(
            pick, current_joints=self._named_joints["pick_approach"]
        ).joints
        for side in ("left", "right"):
            pose = self.config.named_poses[f"{side}_place_tcp"]
            approach = pose.with_position(
                (pose.position_m[0], pose.position_m[1], pose.position_m[2] + clearance)
            )
            self._named_joints[f"{side}_place_approach"] = self.kinematics.inverse(
                approach, current_joints=self._named_joints["pick_approach"]
            ).joints
            self._named_joints[f"{side}_place_tcp"] = self.kinematics.inverse(
                pose, current_joints=self._named_joints[f"{side}_place_approach"]
            ).joints

    def _build_program(self, program_number: int) -> tuple[ProgramStep, ...]:
        direction = self.config.programs[program_number]
        waypoints = (
            ("home", self.config.home_joints),
            ("pick_approach", self._named_joints["pick_approach"]),
            ("pick_tcp", self._named_joints["pick_tcp"]),
        )
        steps: list[ProgramStep] = []
        current = self._joints
        for name, target in waypoints:
            steps.append(self._validated_motion(name, current, target))
            current = target
        steps.append(GripperStep("gripper_close", True))
        steps.append(
            self._validated_motion(
                "lift", current, self._named_joints["pick_approach"]
            )
        )
        current = self._named_joints["pick_approach"]
        approach_name = f"{direction}_place_approach"
        place_name = f"{direction}_place_tcp"
        steps.append(self._validated_motion(approach_name, current, self._named_joints[approach_name]))
        current = self._named_joints[approach_name]
        steps.append(self._validated_motion(place_name, current, self._named_joints[place_name]))
        current = self._named_joints[place_name]
        steps.append(GripperStep("gripper_open", False))
        steps.append(self._validated_motion("retreat", current, self._named_joints[approach_name]))
        current = self._named_joints[approach_name]
        steps.append(self._validated_motion("home", current, self.config.home_joints))
        return tuple(steps)

    def _validated_motion(
        self, name: str, start: JointVector, target: JointVector
    ) -> MotionStep:
        trajectory = self.planner.plan(start, target)
        self.collision_checker.validate_trajectory(trajectory)
        return MotionStep(name, trajectory)

    def _enter_fault(self, code: str, message: str) -> None:
        self._state = RobotState.FAULT
        self._fault_code = code
        self._fault_message = message
        self._done = False
        self._velocity = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
