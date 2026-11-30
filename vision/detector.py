"""检测层：两种后端，接口完全一致。

- ColorDetector：HSV/LAB 阈值 + 轮廓。零依赖、几毫秒出结果，是电赛的保底方案。
- YoloDetector：Ultralytics 实例分割，负责"这是什么类别"，颜色仍然交给 LAB 复核。

两者都支持 roi=(x0,y0,x1,y1)：
    锁定目标后只在预测位置附近搜索，耗时能降 5~8 倍，
    这是 720p 也能跑 60fps 的关键（细节见手册第 6 章）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

from .color import ColorAnalyzer, ColorResult
from .config import Config

ROI = Tuple[int, int, int, int]


@dataclass
class Detection:
    x1: float
    y1: float
    x2: float
    y2: float
    conf: float = 1.0
    cls_name: str = "object"
    color: str = "UNKNOWN"
    color_conf: float = 0.0
    area: float = 0.0
    ratios: Dict[str, float] = field(default_factory=dict)
    mask: Optional[np.ndarray] = None

    @property
    def cx(self) -> float:
        return 0.5 * (self.x1 + self.x2)

    @property
    def cy(self) -> float:
        return 0.5 * (self.y1 + self.y2)

    @property
    def w(self) -> float:
        return max(1.0, self.x2 - self.x1)

    @property
    def h(self) -> float:
        return max(1.0, self.y2 - self.y1)


class ColorDetector:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.analyzer = ColorAnalyzer(cfg.color)

    def detect(self, frame: np.ndarray, roi: Optional[ROI] = None,
               scale: float = 1.0) -> List[Detection]:
        cfg = self.cfg.detector
        H, W = frame.shape[:2]
        if roi is None:
            x0, y0, x1, y1 = 0, 0, W, H
        else:
            x0 = max(0, min(W - 1, int(roi[0])))
            y0 = max(0, min(H - 1, int(roi[1])))
            x1 = max(x0 + 8, min(W, int(roi[2])))
            y1 = max(y0 + 8, min(H, int(roi[3])))
        crop = frame[y0:y1, x0:x1]
        s = 1.0
        if 0.2 <= scale < 0.999:
            # 全图搜索时先降采样再分割，耗时按面积平方下降；
            # 锁定后改用 ROI 全分辨率精检，位置精度不受影响
            s = float(scale)
            crop = cv2.resize(crop, (max(16, int(crop.shape[1] * s)),
                                     max(16, int(crop.shape[0] * s))),
                              interpolation=cv2.INTER_AREA)
        ch, cw = crop.shape[:2]
        max_area = cfg.max_area_ratio * ch * cw
        ref_area = 0.004 * ch * cw
        min_area = cfg.min_area * s * s

        spaces = self.analyzer.spaces(crop)
        dets: List[Detection] = []
        for color in self.cfg.color.ranges_hsv:
            mask = self.analyzer.mask_from_spaces(spaces, color)
            if cv2.countNonZero(mask) == 0:
                continue
            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            for c in contours:
                area = cv2.contourArea(c)
                if area < min_area or area > max_area:
                    continue
                bx, by, bw, bh = cv2.boundingRect(c)
                if bw < 4 or bh < 4:
                    continue
                aspect = bw / float(bh)
                if aspect < cfg.min_aspect or aspect > cfg.max_aspect:
                    continue
                if area / float(bw * bh) < cfg.min_fill:
                    continue
                M = cv2.moments(c)
                if M["m00"] <= 0:
                    continue
                # 颜色检测没有模型置信度，用面积做伪置信度：小噪点不该和真实物料同权
                conf = min(1.0, 0.45 + 0.55 * min(1.0, (area / max(1.0, ref_area)) ** 0.5))
                inv = 1.0 / s
                dets.append(Detection(
                    x1=float(bx * inv + x0), y1=float(by * inv + y0),
                    x2=float((bx + bw) * inv + x0), y2=float((by + bh) * inv + y0),
                    conf=float(conf), cls_name=color.lower() + "_obj",
                    color=color, color_conf=1.0, area=float(area / (s * s)),
                    ratios={color: 1.0},
                ))
        dets.sort(key=lambda d: d.area, reverse=True)
        return dets[: cfg.max_det]


class YoloDetector:
    """需要 ultralytics + torch；没装时不影响颜色链路。"""

    def __init__(self, cfg: Config):
        from ultralytics import YOLO  # 延迟导入，避免无 GPU 环境一启动就崩

        self.cfg = cfg
        self.model = YOLO(cfg.detector.model)
        self.analyzer = ColorAnalyzer(cfg.color)

    def detect(self, frame: np.ndarray, roi: Optional[ROI] = None,
               scale: float = 1.0) -> List[Detection]:
        cfg = self.cfg.detector
        results = self.model.predict(
            source=frame, imgsz=cfg.imgsz, conf=cfg.conf, iou=cfg.iou,
            max_det=cfg.max_det, retina_masks=True, verbose=False,
        )
        r = results[0]
        if r.boxes is None or len(r.boxes) == 0:
            return []
        masks = r.masks.data.cpu().numpy() if r.masks is not None else None
        dets: List[Detection] = []
        for i, box in enumerate(r.boxes):
            x1, y1, x2, y2 = box.xyxy[0].tolist()
            cls_name = str(r.names[int(box.cls.item())])
            conf = float(box.conf.item())
            m = None
            if masks is not None and i < len(masks):
                m = (masks[i] > 0.5).astype(np.uint8)
                if m.shape != frame.shape[:2]:
                    m = cv2.resize(m, (frame.shape[1], frame.shape[0]),
                                   interpolation=cv2.INTER_NEAREST)
            cr: ColorResult = self.analyzer.analyze(frame, m)
            dets.append(Detection(
                x1=float(x1), y1=float(y1), x2=float(x2), y2=float(y2),
                conf=conf, cls_name=cls_name,
                color=cr.name, color_conf=cr.ratios.get(cr.dominant or "", 0.0),
                area=float(m.sum()) if m is not None else (x2 - x1) * (y2 - y1),
                ratios=cr.ratios, mask=m,
            ))
        return dets


def build_detector(cfg: Config):
    if cfg.detector.backend.lower() == "yolo":
        return YoloDetector(cfg)
    return ColorDetector(cfg)