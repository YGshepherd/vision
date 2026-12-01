"""电赛小车视觉工具包（可独立运行，也可被 ROS2 节点导入）。"""
from .config import Config
from .control import AimCommand, AimController
from .detector import ColorDetector, Detection, YoloDetector, build_detector
from .gcode import MODE_CIRCLE, MODE_HOME, MODE_SINE, MODE_TARGET, VirtualTurret, encode_g
from .mission import Compiled, MissionRunner, compile_plan, make_plan, verify_geometry
from .paper import (PaperCalib, detect_paper, draw_paper_debug, paper_corner_mm,
                    synthetic_paper, warp_paper)
from .pipeline import FrameResult, VisionPipeline, apply_flip, open_camera, read_frame
from .preview import LiveView
from .stability import State, TargetManager, TargetStatus
from .targeting import Mount, PaperTargeter
from .tracker import MultiObjectTracker, Track, iou

__all__ = [
    "Config", "AimCommand", "AimController", "ColorDetector", "Detection",
    "YoloDetector", "build_detector", "FrameResult", "VisionPipeline",
    "open_camera", "read_frame", "State", "TargetManager", "TargetStatus",
    "MultiObjectTracker", "Track", "iou",
    "PaperCalib", "detect_paper", "paper_corner_mm", "warp_paper", "draw_paper_debug",
    "synthetic_paper", "Mount", "PaperTargeter",
    "encode_g", "VirtualTurret", "MODE_TARGET", "MODE_SINE", "MODE_CIRCLE", "MODE_HOME",
    "compile_plan", "make_plan", "verify_geometry", "Compiled", "MissionRunner",
    "apply_flip", "LiveView",
]
__version__ = "1.2.0"