"""电赛小车视觉工具包（可独立运行，也可被 ROS2 节点导入）。"""
from .config import Config
from .control import AimCommand, AimController
from .detector import ColorDetector, Detection, YoloDetector, build_detector
from .paper import PaperCalib, detect_paper, draw_paper_debug, paper_corner_mm, warp_paper
from .pipeline import FrameResult, VisionPipeline, open_camera, read_frame
from .stability import State, TargetManager, TargetStatus
from .tracker import MultiObjectTracker, Track, iou

__all__ = [
    "Config", "AimCommand", "AimController", "ColorDetector", "Detection",
    "YoloDetector", "build_detector", "FrameResult", "VisionPipeline",
    "open_camera", "read_frame", "State", "TargetManager", "TargetStatus",
    "MultiObjectTracker", "Track", "iou",
    "PaperCalib", "detect_paper", "paper_corner_mm", "warp_paper", "draw_paper_debug",
]
__version__ = "1.1.0"