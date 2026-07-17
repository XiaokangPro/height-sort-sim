"""Stage-4 deterministic production-line simulation."""

from .config import AABB, BoxKind, SceneConfig, VisualPose, load_scene_config
from .geometry import RobotVisualGeometry
from .scene import BoxSnapshot, ProductionLineScene, SceneEvent, SceneSnapshot

__all__ = [
    "AABB",
    "BoxKind",
    "BoxSnapshot",
    "ProductionLineScene",
    "RobotVisualGeometry",
    "SceneConfig",
    "SceneEvent",
    "SceneSnapshot",
    "VisualPose",
    "load_scene_config",
]
