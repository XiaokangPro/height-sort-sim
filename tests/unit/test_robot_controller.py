"""Stage-3 robot execution state-machine acceptance tests."""

from __future__ import annotations

import unittest
from dataclasses import replace

from robot_app.robot import (
    AABB,
    CollisionChecker,
    RobotController,
    RobotKinematics,
    RobotState,
    RuckigTrajectoryPlanner,
    load_robot_config,
)


class RobotControllerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_robot_config()
        self.kinematics = RobotKinematics(self.config)
        self.planner = RuckigTrajectoryPlanner(self.config, sample_period_s=0.01)
        self.controller = RobotController(
            self.config,
            self.kinematics,
            self.planner,
            CollisionChecker(self.config, self.kinematics),
        )
        self.assertTrue(self.controller.initialize().accepted)

    def _run_to_terminal(self, controller: RobotController, limit: int = 20000) -> None:
        for _ in range(limit):
            controller.update(0.02)
            if controller.state in (RobotState.DONE, RobotState.FAULT):
                return
        self.fail("robot controller did not reach terminal state")

    def test_program_mapping_gripper_sequence_and_twenty_cycles(self) -> None:
        for cycle in range(20):
            program = 1 if cycle % 2 == 0 else 2
            result = self.controller.start(program, f"trace-{cycle}")
            self.assertTrue(result.accepted, result.reason)
            self._run_to_terminal(self.controller)
            snapshot = self.controller.snapshot()
            self.assertEqual(snapshot.state, RobotState.DONE)
            self.assertEqual(snapshot.program_number, program)
            self.assertEqual(snapshot.completed_cycles, cycle + 1)
            self.assertEqual(snapshot.joints, self.config.home_joints)
            self.assertEqual(snapshot.gripper_state, "open")
            expected_place = "right_place_tcp" if program == 1 else "left_place_tcp"
            self.assertIn(expected_place, snapshot.completed_steps)
            self.assertTrue(self.controller.reset().accepted)
            self.assertEqual(self.controller.state, RobotState.READY)

    def test_pause_resume_stop_estop_and_reset(self) -> None:
        self.assertTrue(self.controller.start(1, "trace-controls").accepted)
        for _ in range(10):
            self.controller.update(0.02)
        before_pause = self.controller.snapshot().joints
        self.assertTrue(self.controller.pause().accepted)
        self.assertEqual(self.controller.state, RobotState.PAUSED)
        for _ in range(20):
            self.controller.update(0.02)
        self.assertEqual(self.controller.snapshot().joints, before_pause)
        self.assertTrue(self.controller.resume().accepted)
        self.assertEqual(self.controller.state, RobotState.BUSY)
        self.assertTrue(self.controller.stop().accepted)
        self.assertEqual(self.controller.state, RobotState.READY)
        self.assertFalse(self.controller.snapshot().done)

        self.assertTrue(self.controller.start(2, "trace-estop").accepted)
        self.assertTrue(self.controller.emergency_stop().accepted)
        self.assertEqual(self.controller.state, RobotState.FAULT)
        self.assertEqual(self.controller.snapshot().fault_code, "ESTOP")
        self.assertTrue(self.controller.reset().accepted)
        self.assertEqual(self.controller.state, RobotState.READY)

    def test_collision_enters_fault_and_never_reports_done(self) -> None:
        pick = self.config.named_poses["pick_tcp"].position_m
        obstacle = AABB(
            "blocked-pick",
            (pick[0] - 0.1, pick[1] - 0.1, pick[2] - 0.1),
            (pick[0] + 0.1, pick[1] + 0.1, pick[2] + 0.1),
        )
        controller = RobotController(
            self.config,
            self.kinematics,
            self.planner,
            CollisionChecker(self.config, self.kinematics, obstacles=(obstacle,)),
        )
        self.assertTrue(controller.initialize().accepted)
        result = controller.start(1, "trace-collision")
        self.assertFalse(result.accepted)
        self.assertEqual(controller.state, RobotState.FAULT)
        self.assertFalse(controller.snapshot().done)
        self.assertEqual(controller.snapshot().fault_code, "COLLISION")

    def test_ik_failure_and_joint_limit_violation_enter_fault(self) -> None:
        unreachable = self.config.named_poses["pick_tcp"].with_position((4.0, 0.0, 4.0))
        named = dict(self.config.named_poses)
        named["pick_tcp"] = unreachable
        bad_config = replace(self.config, named_poses=named)
        bad_kinematics = RobotKinematics(bad_config)
        bad_controller = RobotController(
            bad_config,
            bad_kinematics,
            RuckigTrajectoryPlanner(bad_config, sample_period_s=0.01),
            CollisionChecker(bad_config, bad_kinematics),
        )
        self.assertFalse(bad_controller.initialize().accepted)
        self.assertEqual(bad_controller.state, RobotState.FAULT)
        self.assertEqual(bad_controller.snapshot().fault_code, "IK_FAILED")
        self.assertFalse(bad_controller.snapshot().done)

        invalid = list(self.config.home_joints)
        invalid[0] = self.config.joints[0].upper_rad + 0.5
        result = self.controller.set_joint_state(tuple(invalid))
        self.assertFalse(result.accepted)
        self.assertEqual(self.controller.state, RobotState.FAULT)
        self.assertEqual(self.controller.snapshot().fault_code, "JOINT_LIMIT")


if __name__ == "__main__":
    unittest.main()
