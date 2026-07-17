"""Stage-3 tests for the parameterized six-axis robot kinematics."""

from __future__ import annotations

import math
import unittest

from robot_app.robot import IKError, JointLimitError, RobotKinematics, load_robot_config
from visual_app.simulation import load_scene_config


class RobotKinematicsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_robot_config()
        cls.kinematics = RobotKinematics(cls.config)

    def test_model_is_parameterized_six_axis_and_not_commercial_asset(self) -> None:
        self.assertEqual(self.config.model, "a0_generic_6axis")
        self.assertEqual(len(self.config.joints), 6)
        self.assertFalse(self.config.provisional)
        for joint in self.config.joints:
            norm = math.sqrt(sum(value * value for value in joint.axis))
            self.assertAlmostEqual(norm, 1.0, places=9)
            self.assertLess(joint.lower_rad, joint.upper_rad)
            self.assertGreater(joint.max_velocity_rad_s, 0.0)
            self.assertGreater(joint.max_acceleration_rad_s2, 0.0)

    def test_robot_base_is_beyond_conveyor_path_with_safety_clearance(self) -> None:
        scene = load_scene_config()
        conveyor_end_x = scene.conveyor.platform.aabb.maximum_m[0]
        self.assertGreaterEqual(
            self.config.base_pose.position_m[0],
            conveyor_end_x + 0.15,
            "robot base must not occupy the incoming box path",
        )

    def test_home_pose_is_raised_and_retracted_from_conveyor(self) -> None:
        scene = load_scene_config()
        conveyor_end_x = scene.conveyor.platform.aabb.maximum_m[0]
        details = self.kinematics.forward_details(self.config.home_joints)
        moving_points = details.link_points_m[1:]
        self.assertGreaterEqual(
            min(point[0] for point in moving_points),
            conveyor_end_x + 0.025,
            "Home links must remain beyond the end of the conveyor",
        )
        self.assertGreaterEqual(
            details.pose.position_m[2],
            0.90,
            "Home TCP must be visibly raised above the box transport plane",
        )

    def test_home_pick_left_and_right_are_reachable_within_tolerance(self) -> None:
        home = self.config.home_joints
        named_poses = {
            "Home": self.kinematics.forward(home),
            "Pick": self.config.named_poses["pick_tcp"],
            "LeftPlace": self.config.named_poses["left_place_tcp"],
            "RightPlace": self.config.named_poses["right_place_tcp"],
        }
        current = home
        for name, target in named_poses.items():
            with self.subTest(target=name):
                result = self.kinematics.inverse(target, current_joints=current)
                self.assertLessEqual(result.position_error_m, self.config.ik.position_tolerance_m)
                self.assertLessEqual(
                    result.orientation_error_rad, self.config.ik.orientation_tolerance_rad
                )
                self.kinematics.check_joint_limits(result.joints)
                current = result.joints

    def test_fk_ik_round_trip_and_candidate_selection_prefers_current_pose(self) -> None:
        source = (0.45, -0.9, 1.1, 0.35, 0.75, -0.25)
        target = self.kinematics.forward(source)
        result = self.kinematics.inverse(target, current_joints=source)
        self.assertGreater(len(result.candidates), 1)
        selected_cost = sum((a - b) ** 2 for a, b in zip(result.joints, source, strict=True))
        for candidate in result.candidates:
            candidate_cost = sum((a - b) ** 2 for a, b in zip(candidate, source, strict=True))
            self.assertLessEqual(selected_cost, candidate_cost + 1e-10)
        reconstructed = self.kinematics.forward(result.joints)
        position_error, orientation_error = self.kinematics.pose_error(reconstructed, target)
        self.assertLessEqual(position_error, self.config.ik.position_tolerance_m)
        self.assertLessEqual(orientation_error, self.config.ik.orientation_tolerance_rad)

    def test_unreachable_pose_and_joint_limit_violation_are_explicit(self) -> None:
        unreachable = self.config.named_poses["pick_tcp"].with_position((4.0, 0.0, 4.0))
        with self.assertRaises(IKError):
            self.kinematics.inverse(unreachable, current_joints=self.config.home_joints)
        invalid = list(self.config.home_joints)
        invalid[1] = self.config.joints[1].upper_rad + 0.1
        with self.assertRaises(JointLimitError):
            self.kinematics.check_joint_limits(tuple(invalid))


if __name__ == "__main__":
    unittest.main()
