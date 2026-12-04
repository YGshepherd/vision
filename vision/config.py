"""配置系统：所有可调参数集中在这里，便于电赛现场快速改参。

配置来源优先级：命令行 > config/xxx.json > 代码默认值。
之所以用 JSON 而不是 YAML，是为了不引入额外依赖（现场装包越少越稳）。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, fields, is_dataclass
from typing import Any, Dict, List, Tuple


@dataclass
class CameraCfg:
    index: int = 0
    width: int = 640              # 笔记本摄像头 720P 常只有 10fps，640x480 才是 30fps
    height: int = 480
    fps: int = 30
    buffer_size: int = 1          # 越小延迟越低，但更容易丢帧
    flip: Any = False             # 翻转：False/True(左右镜像)/"v"(上下)/"hv"(转 180°)
    # Windows 上同一个摄像头换后端，帧率能差 3 倍：
    # 外接 USB 相机在 DSHOW 下 720P 只有 10fps，换 MSMF 就是 30fps。
    # auto = 跟随平台默认（Windows 用 DSHOW）；dshow/msmf/any 强制指定。
    backend: str = "auto"
    # USB2 口带宽有限，UVC 相机默认走 YUY2（未压缩）时 720P 只有 10~20 fps；
    # 改成 MJPG（相机内部压缩）通常能翻倍。留空 = 不干预，由驱动自己协商。
    fourcc: str = ""
    # 比赛现场（固定光照）务必锁死曝光/白平衡；用笔记本摄像头调试时先别锁，
    # Windows 上 CAP_PROP_EXPOSURE 是 log2 秒，随手填个 -6 画面就黑成一片。
    lock_exposure: bool = False
    exposure: float = -5.0        # 仅锁曝光时生效；-5 ≈ 1/32 s，室内偏暗就调到 -4
    lock_white_balance: bool = False
    wb_temperature: float = 4600.0


@dataclass
class ColorCfg:
    mode: str = "fused"           # hsv | lab | fused（两路都同意才下结论）
    min_ratio: float = 0.25       # 主色像素占比低于该值判 UNKNOWN
    min_pixels: int = 200         # 目标区域内有效像素太少也不可信
    morph_kernel: int = 3         # 形态学核尺寸（开运算去噪）
    open_iters: int = 1
    close_iters: int = 1
    # 每个颜色可以有多个区间，统一写成 (c1_lo, c2_lo, c3_lo, c1_hi, c2_hi, c3_hi)
    # 红色必须两段：色相在 0 和 180 附近是连通的
    # 只放赛题会用到的目标颜色；靶纸黑框不走颜色，走 paper.py 的灰度检测
    ranges_hsv: Dict[str, List[Tuple[int, ...]]] = field(default_factory=lambda: {
        "RED": [(0, 140, 70, 7, 255, 255), (173, 140, 70, 179, 255, 255)],
        "GREEN": [(40, 80, 60, 85, 255, 255)],
        "BLUE": [(95, 120, 60, 130, 255, 255)],
        "YELLOW": [(20, 100, 100, 35, 255, 255)],
    })
    ranges_lab: Dict[str, List[Tuple[int, ...]]] = field(default_factory=lambda: {
        # OpenCV 8bit Lab: L 0~255, a = a*+128, b = b*+128
        "RED": [(40, 150, 140, 255, 255, 255)],
        "GREEN": [(40, 0, 140, 255, 120, 255)],
        "BLUE": [(30, 90, 0, 255, 160, 110)],
        "YELLOW": [(120, 0, 150, 255, 130, 255)],
    })


@dataclass
class DetectorCfg:
    backend: str = "color"        # color | yolo
    model: str = "yolo26n-seg.pt"
    imgsz: int = 416
    conf: float = 0.35
    iou: float = 0.45
    max_det: int = 8
    min_area: int = 300           # 小于该像素面积的联通域视为噪声
    max_area_ratio: float = 0.5   # 超过画面一半的色块多半是背景
    min_fill: float = 0.35        # 面积 / 外接框面积，过滤细长噪点
    min_aspect: float = 0.25
    max_aspect: float = 4.0
    roi_enable: bool = True       # 锁定后只在预测位置附近搜索
    roi_margin: float = 1.9       # ROI 边长 = 目标尺寸 × 该系数
    roi_min_size: int = 260       # ROI 最小边长（像素）
    rescan_frames: int = 15       # 每隔多少帧全图扫一次，防止只盯一个目标
    scan_scale: float = 0.75      # 全图搜索时先降采样（ROI 精检仍用原分辨率）


@dataclass
class TrackCfg:
    iou_gate: float = 0.2
    dist_gate_px: float = 120.0   # 框太小 IoU 不可靠时用中心距门限
    max_age: int = 8              # 连续丢失多少帧后删除轨迹（0.13s @60fps，宁可重建也不要留鬼影）
    min_hits: int = 3             # 连续命中多少帧才算"确认轨迹"
    id_reuse_gap: int = 30        # 目标消失后多少帧内重现，复用旧 ID
    max_speed_px_s: float = 3000.0  # 速度上限，防止鬼影轨迹被预测到画面外
    id_reuse_px: float = 140.0
    accel_noise: float = 150.0
    meas_noise: float = 6.0


@dataclass
class StabilityCfg:
    window: int = 30              # 观察窗口（帧）
    min_hits_ratio: float = 0.65  # 窗口内命中率
    max_jitter_px: float = 10.0   # 中心点抖动 RMS 上限
    lock_hits_ratio: float = 0.8
    lock_jitter_px: float = 6.0
    lock_frames: int = 5          # 连续满足条件多少帧才锁死
    min_conf: float = 0.5
    color_consistency: float = 0.7
    switch_margin: float = 1.35   # 换目标需要分数高出 35%，防止来回横跳
    hold_s: float = 0.5           # 主目标短暂消失时先"守"这么久，不要立刻换目标
    lock_bonus: float = 0.15      # 当前锁定目标的选择加分（迟滞）
    preferred_color: str = ""     # 赛题指定颜色时填 "RED"/"BLUE"…，留空表示不限
    lost_timeout_s: float = 0.4
    coast_s: float = 0.15          # 短暂遮挡时允许用预测位置继续瞄准的时长
    edge_margin_px: int = 4       # 目标贴边认为不可用于瞄准中心


@dataclass
class ControlCfg:
    hfov_deg: float = 62.0        # 摄像头水平视场角，必须实测
    kp: float = 6.0               # 比例：角度误差(deg) -> 角速度(deg/s)
    ki: float = 0.0               # 积分：消除匀速运动时的固定滞后
    kd: float = 0.06
    i_clamp: float = 4.0          # 积分限幅（deg·s），防止遮挡时积分饱和
    ff_gain: float = 1.0          # 目标角速度前馈
    deadband_deg: float = 0.08
    max_rate_dps: float = 240.0
    d_lpf_alpha: float = 0.3
    lead_ms: float = 30.0         # 按链路延迟做位置前馈
    use_lead: bool = True


@dataclass
class SerialCfg:
    enabled: bool = False
    port: str = "COM3"
    baud: int = 115200
    rate_hz: float = 50.0


@dataclass
class PaperCfg:
    """A4 靶纸标定参数（校赛 A 题）。"""
    paper_w_mm: float = 210.0     # A4 短边
    paper_h_mm: float = 297.0     # A4 长边
    border_mm: float = 10.0       # 黑胶布边框宽度
    dark_thresh: int = 80         # 黑框灰度阈值（现场光照变了就改这个）
    close_kernel: int = 7         # 闭运算核，用来把边框接成闭环
    # 1.5 m + 1280x720 + 62° 视场时，A4 内框只占画面 2.9%，阈值不能设成 3%
    min_area_ratio: float = 0.008  # 纸面至少占画面多少，太小说明太远/看错了
    max_area_ratio: float = 0.90   # 几乎糊满整个画面，多半是把墙/桌面当成纸了
    aspect_tol: float = 0.18       # 长宽比容差：A4 是 210:297，允许 ±18%
    paper_min_brightness: float = 110.0   # 纸面平均灰度下限
    min_contrast: float = 25.0    # 纸面与黑框的灰度差下限（判"里面亮外面黑"）
    # 角点亚像素细化：轮廓是整数像素，不细化的话角点会"整像素跳格"，
    # 1.5 m 外 720p 下 1 px ≈ 2.4 mm，抖动直接吃进打靶判定线。
    subpix: bool = True
    subpix_win: int = 3           # 细化窗口半宽（(2*3+1)^2 = 7x7 像素）
    subpix_max_jump: float = 5.0  # 细化跑偏超过这个像素数就退回原值（安全阀）
                                  # 2 px 太紧：实测有角点本来就需要修 2.5 px，
                                  # 会被误判成"跑飞"而退回，误差反而留在 2.4 px


@dataclass
class Config:
    camera: CameraCfg = field(default_factory=CameraCfg)
    color: ColorCfg = field(default_factory=ColorCfg)
    detector: DetectorCfg = field(default_factory=DetectorCfg)
    tracker: TrackCfg = field(default_factory=TrackCfg)
    stability: StabilityCfg = field(default_factory=StabilityCfg)
    control: ControlCfg = field(default_factory=ControlCfg)
    serial: SerialCfg = field(default_factory=SerialCfg)
    paper: PaperCfg = field(default_factory=PaperCfg)

    # ---------- 读写 ----------
    @staticmethod
    def load(path: str | None = None) -> "Config":
        cfg = Config()
        if path and os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                cfg.merge(json.load(f))
        return cfg

    def merge(self, data: Dict[str, Any]) -> "Config":
        _merge_into(self, data)
        return self

    def to_dict(self) -> Dict[str, Any]:
        return _to_dict(self)

    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)


def _to_dict(obj: Any) -> Any:
    if is_dataclass(obj):
        return {f.name: _to_dict(getattr(obj, f.name)) for f in fields(obj)}
    if isinstance(obj, dict):
        return {k: _to_dict(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_dict(v) for v in obj]
    return obj


def _merge_into(obj: Any, data: Dict[str, Any]) -> None:
    for f in fields(obj):
        if f.name not in data:
            continue
        cur = getattr(obj, f.name)
        val = data[f.name]
        if is_dataclass(cur) and isinstance(val, dict):
            _merge_into(cur, val)
        elif isinstance(val, list) and isinstance(cur, dict):
            # 颜色阈值列表转成元组，保持和默认值同构
            setattr(obj, f.name, [tuple(v) if isinstance(v, list) else v for v in val])
        elif isinstance(val, list) and isinstance(cur, list):
            setattr(obj, f.name, [tuple(v) if isinstance(v, list) else v for v in val])
        else:
            setattr(obj, f.name, val)