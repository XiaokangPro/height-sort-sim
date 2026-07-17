"""Stage-3 tests for time parameterization and collision validation."""

from __future__ import annotations

import unittest

from robot_app.robot import (
    AABB,
    CollisionChecker,
    RobotKinematics,
    RuckigTrajectoryPlanner,
    TrajectoryCollisionError,
    load_robot_config,
)


class RobotTrajectoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_robot_config()
        cls.kinematics = RobotKinematics(cls.config)
        cls.planner = RuckigTrajectoryPlanner(cls.config, sample_period_s=0.01)
        cls.targets = {
            name: cls.kinematics.inverse(pose, current_joints=cls.config.home_joints).joints
            for name, pose in cls.config.named_poses.items()
        }

    def test_ruckig_trajectory_is_continuous_and_respects_limits(self) -> None:
        for name, target in self.targets.items():
            with self.subTest(target=name):
                trajectory = self.planner.plan(self.config.home_joints, target)
                self.assertGreater(trajectory.duration_s, 0.0)
                self.assertEqual(trajectory.points[0].position, self.config.home_joints)
                for point in trajectory.points:
                    self.kinematics.check_joint_limits(point.position)
                    for index, joint in enumerate(self.config.joints):
                        self.assertLessEqual(
                            abs(point.velocity[index]), joint.max_velocity_rad_s + 1e-8
                        )
                        self.assertLessEqual(
                            abs(point.acceleration[index]),
                            joint.max_acceleration_rad_s2 + 1e-8,
                        )
                for left, right in zip(trajectory.points, trajectory.points[1:], strict=False):
                    self.assertGreater(right.time_s, left.time_s)
                    self.assertLessEqual(right.time_s - left.time_s, 0.0100001)

    def test_default_named_paths_are_collision_free(self) -> None:
        checker = CollisionChecker(self.config, self.kinematics)
        for name, target in self.targets.items():
            trajectory = self.planner.plan(self.config.home_joints, target)
            checker.validate_trajectory(trajectory)

    def test_injected_obstacle_is_detected_and_stops_validation(self) -> None:
        target = self.targets["pick_tcp"]
        tcp = self.kinematics.forward(target).position_m
        obstacle = AABB(
            "fault-box",
            (tcp[0] - 0.08, tcp[1] - 0.08, tcp[2] - 0.08),
            (tcp[0] + 0.08, tcp[1] + 0.08, tcp[2] + 0.08),
        )
        checker = CollisionChecker(self.config, self.kinematics, obstacles=(obstacle,))
        trajectory = self.planner.plan(self.config.home_joints, target)
        with self.assertRaises(TrajectoryCollisionError):
            checker.validate_trajectory(trajectory)


if __name__ == "__main__":
    unittest.main()
