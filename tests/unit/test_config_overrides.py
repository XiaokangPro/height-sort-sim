"""Deployment configuration override tests."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from shared.config import load_json_config


class ConfigOverrideTests(unittest.TestCase):
    def test_runtime_robot_and_scene_paths_can_be_overridden(self) -> None:
        mapping = {
            "config/runtime.json": "HEIGHT_SORT_RUNTIME_FILE",
            "config/robot.json": "HEIGHT_SORT_ROBOT_FILE",
            "config/scene.json": "HEIGHT_SORT_SCENE_FILE",
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for index, (relative_path, environment_name) in enumerate(mapping.items()):
                override = root / f"override-{index}.json"
                override.write_text(
                    json.dumps({"marker": environment_name}), encoding="utf-8"
                )
                with self.subTest(relative_path=relative_path), patch.dict(
                    os.environ, {environment_name: str(override)}, clear=False
                ):
                    self.assertEqual(
                        load_json_config(relative_path), {"marker": environment_name}
                    )

    def test_unknown_config_still_rejects_project_escape(self) -> None:
        with self.assertRaises(ValueError):
            load_json_config("../outside.json")


if __name__ == "__main__":
    unittest.main()
