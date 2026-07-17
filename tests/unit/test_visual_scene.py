"""Stage-4 deterministic production-line scene acceptance tests."""

from __future__ import annotations

import unittest

from visual_app.simulation import (
    AABB,
    BoxKind,
    ProductionLineScene,
    RobotVisualGeometry,
    VisualPose,
    load_scene_config,
)


class VisualSceneTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_scene_config()
        self.geometry = RobotVisualGeometry.from_project_config()
        self.scene = ProductionLineScene(self.config, self.geometry)

    def _run_until(self, event_type: str, limit: int = 3000) -> object:
        for _ in range(limit):
            for event in self.scene.step(self.config.fixed_step_s):
                if event.type == event_type:
                    return event
        self.fail(f"scene event {event_type} was not emitted")

    def test_high_and_low_boxes_are_detected_and_conveyed_to_loading(self) -> None:
        for kind, expected_high in ((BoxKind.HIGH, True), (BoxKind.LOW, False)):
            with self.subTest(kind=kind.value):
                self.scene.reset()
                self.scene.spawn_box(kind, f"trace-{kind.value}")
                height = self._run_until("sensor.height_detected")
                self.assertEqual(bool(height.payload["is_high"]), expected_high)
                self.assertAlmostEqual(
                    float(height.payload["height_m"]),
                    self.config.boxes[kind].size_m[2],
                )
                loading = self._run_until("sensor.loading_complete")
                self.assertTrue(bool(loading.payload["complete"]))
                snapshot = self.scene.snapshot()
                self.assertIsNotNone(snapshot.box)
                assert snapshot.box is not None
                self.assertAlmostEqual(
                    snapshot.box.position_m[0], self.config.conveyor.loading_x_m, places=4
                )
                self.assertFalse(snapshot.box.dropped)

    def test_robot_link_geometry_changes_with_joint_state(self) -> None:
        home = self.geometry.home_joints
        changed = list(home)
        changed[0] += 0.5
        home_points = self.geometry.link_points(home)
        changed_points = self.geometry.link_points(tuple(changed))
        self.assertNotEqual(home_points[-1], changed_points[-1])
        self.assertEqual(len(home_points), 8)

    def test_gripper_attachment_follow_release_and_right_target(self) -> None:
        self.scene.spawn_box(BoxKind.HIGH, "trace-attach")
        self._run_until("sensor.loading_complete")
        pick = self.geometry.named_tcp["pick_tcp"]
        self.scene.update_robot(
            self.geometry.home_joints,
            pick,
            gripper_closed=True,
            robot_state="Busy",
            sample_dt_s=1.0 / 30.0,
        )
        attached = self.scene.step(self.config.fixed_step_s)
        self.assertTrue(any(event.type == "box.attached" for event in attached))
        self.assertTrue(self.scene.snapshot().box.attached)  # type: ignore[union-attr]

        place = self.geometry.named_tcp["right_place_tcp"]
        self.scene.update_robot(
            tuple(value + 0.01 for value in self.geometry.home_joints),
            place,
            gripper_closed=True,
            robot_state="Busy",
            sample_dt_s=1.0,
        )
        self.scene.step(self.config.fixed_step_s)
        box = self.scene.snapshot().box
        assert box is not None
        self.assertAlmostEqual(box.position_m[0], place.position_m[0], delta=0.13)
        self.assertAlmostEqual(box.position_m[1], place.position_m[1], delta=0.13)

        self.scene.update_robot(
            self.geometry.home_joints,
            place,
            gripper_closed=False,
            robot_state="Busy",
            sample_dt_s=1.0 / 30.0,
        )
        release_events = self.scene.step(self.config.fixed_step_s)
        self.assertTrue(any(event.type == "box.released" for event in release_events))
        target = next(
            (
                event
                for event in release_events
                if event.type == "sensor.target_reached"
            ),
            None,
        )
        if target is None:
            target = self._run_until("sensor.target_reached")
        self.assertEqual(target.payload["target"], "right")
        self.assertFalse(self.scene.snapshot().box.attached)  # type: ignore[union-attr]

    def test_dropped_box_never_triggers_target(self) -> None:
        self.scene.spawn_box(BoxKind.LOW, "trace-drop")
        self._run_until("sensor.loading_complete")
        pick = self.geometry.named_tcp["pick_tcp"]
        self.scene.update_robot(
            self.geometry.home_joints,
            pick,
            gripper_closed=True,
            robot_state="Busy",
            sample_dt_s=0.03,
        )
        self.scene.step(self.config.fixed_step_s)
        outside = VisualPose((1.7, 1.2, 0.25), pick.quaternion_xyzw)
        self.scene.update_robot(
            self.geometry.home_joints,
            outside,
            gripper_closed=True,
            robot_state="Busy",
            sample_dt_s=1.0,
        )
        self.scene.step(self.config.fixed_step_s)
        self.scene.update_robot(
            self.geometry.home_joints,
            outside,
            gripper_closed=False,
            robot_state="Busy",
            sample_dt_s=0.03,
        )
        observed: list[str] = []
        for _ in range(1000):
            observed.extend(event.type for event in self.scene.step(self.config.fixed_step_s))
            if "system.fault" in observed:
                break
        self.assertIn("system.fault", observed)
        self.assertNotIn("sensor.target_reached", observed)
        self.assertTrue(self.scene.snapshot().box.dropped)  # type: ignore[union-attr]

    def test_robot_scene_collision_fault_and_reset(self) -> None:
        points = self.geometry.link_points(self.geometry.home_joints)
        point = points[3]
        self.scene.add_collision_obstacle(
            AABB(
                "injected",
                (point[0] - 0.04, point[1] - 0.04, point[2] - 0.04),
                (point[0] + 0.04, point[1] + 0.04, point[2] + 0.04),
            )
        )
        self.scene.update_robot(
            self.geometry.home_joints,
            self.geometry.named_tcp["pick_tcp"],
            gripper_closed=False,
            robot_state="Busy",
            sample_dt_s=0.03,
        )
        events = self.scene.step(self.config.fixed_step_s)
        self.assertTrue(any(event.type == "system.fault" for event in events))
        self.assertEqual(self.scene.snapshot().fault_code, "SCENE_COLLISION")
        self.scene.reset()
        self.assertIsNone(self.scene.snapshot().fault_code)


if __name__ == "__main__":
    unittest.main()
