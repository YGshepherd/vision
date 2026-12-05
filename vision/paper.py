"""A4 靶纸检测与纸面坐标标定。

题目要的是：识别 A4 纸四周的黑色胶布边框，取四个角点 P1~P4，
建立「纸面毫米坐标 ↔ 图像像素」的映射，后续打靶/画图都在这套坐标里算。

坐标系约定（全项目统一）：
    纸面：原点在纸中心，x 向右，y **向上**，单位 mm。
          于是「画正弦」就是 y = A·sin(2πt/T)，不用在代码里到处翻符号。
    图像：u 向右，v 向下（OpenCV 原生）。

四角点顺序统一为：P1=左上, P2=右上, P3=右下, P4=左下（图像里顺时针）。
题目里的 P1→P2→P3→P4 打靶顺序就是绕纸一圈。

为什么取「内角」而不是「外角」：
    黑胶布宽 10mm，外角到内角差 10√2≈14mm，超过 10mm 的判定阈值；
    打在外角会落在胶布上（不是感光纸）。所以标定用内边缘的四个角。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

import cv2
import numpy as np

from .config import PaperCfg


@dataclass
class PaperCalib:
    corners: np.ndarray            # (4,2) 像素坐标，顺序 TL,TR,BR,BL
    H: np.ndarray                  # 纸面 mm -> 像素
    Hinv: np.ndarray               # 像素 -> 纸面 mm
    reproj_err_mm: float = 0.0
    info: Dict = field(default_factory=dict)

    def to_pixel(self, x_mm: float, y_mm: float) -> Tuple[float, float]:
        p = self.H @ np.array([x_mm, y_mm, 1.0])
        return float(p[0] / p[2]), float(p[1] / p[2])

    def to_paper(self, u: float, v: float) -> Tuple[float, float]:
        p = self.Hinv @ np.array([u, v, 1.0])
        return float(p[0] / p[2]), float(p[1] / p[2])

    def polygon(self) -> np.ndarray:
        return self.corners.astype(np.int32).reshape(-1, 1, 2)


def paper_corner_mm(cfg: PaperCfg) -> np.ndarray:
    """四个内角在纸面坐标系里的理论位置（mm，原点纸中心，y 向上）。

    数组顺序 = 图像的 左上/右上/右下/左下，和 order_quad() 一一对应，
    单应就是用这个顺序解出来的，**不要改顺序**。

    角点编号按赛题图 2：竖放、y 朝上时
        P4 左上    P3 右上
        P1 左下    P2 右下
    也就是 P1→P2→P3→P4 是逆时针（左下→右下→右上→左上）。
    打靶的下发顺序在 mission.make_plan() 里换算，见那里的 P_ORDER。
    """
    w, h, m = cfg.paper_w_mm / 2.0, cfg.paper_h_mm / 2.0, cfg.border_mm
    return np.array([
        [-w + m,  h - m],   # 左上 = P4
        [ w - m,  h - m],   # 右上 = P3
        [ w - m, -h + m],   # 右下 = P2
        [-w + m, -h + m],   # 左下 = P1
    ], dtype=np.float64)


def order_quad(pts: np.ndarray) -> np.ndarray:
    """把任意顺序的四个点排成 TL,TR,BR,BL（图像坐标，y 向下）。"""
    pts = np.asarray(pts, dtype=np.float64).reshape(4, 2)
    c = pts.mean(axis=0)
    ang = np.arctan2(pts[:, 1] - c[1], pts[:, 0] - c[0])   # 图像 y 向下 → 顺时针为正
    pts = pts[np.argsort(ang)]
    start = int(np.argmin(pts.sum(axis=1)))                # x+y 最小 = 左上
    return np.roll(pts, -start, axis=0)


def _intersect(l1, l2) -> Optional[np.ndarray]:
    """两条直线（点向式）求交。"""
    vx1, vy1, x1, y1 = l1
    vx2, vy2, x2, y2 = l2
    den = vx1 * vy2 - vy1 * vx2
    if abs(den) < 1e-9:
        return None
    t = ((x2 - x1) * vy2 - (y2 - y1) * vx2) / den
    return np.array([x1 + t * vx1, y1 + t * vy1], dtype=np.float64)


def _refine_quad(cnt: np.ndarray, quad: np.ndarray, band: float = 6.0) -> np.ndarray:
    """用轮廓点拟合四条边再求交点，把 approxPolyDP 削掉的角补回来。

    approxPolyDP 的角点一定在真实角的内侧（弦切角），2% 周长能差出几十像素；
    对打靶来说 20px 就是好几毫米，必须修正。
    """
    pts = cnt.reshape(-1, 2).astype(np.float64)
    lines = []
    for i in range(4):
        a, b = quad[i], quad[(i + 1) % 4]
        ab = b - a
        n = np.linalg.norm(ab)
        if n < 1e-6:
            return quad
        # numpy 2.x 不再支持二维 np.cross，手写叉积
        cross = ab[0] * (pts[:, 1] - a[1]) - ab[1] * (pts[:, 0] - a[0])
        dist = np.abs(cross) / n
        sel = pts[dist < band]
        if len(sel) < 10:
            return quad
        vx, vy, x0, y0 = cv2.fitLine(sel.astype(np.float32), cv2.DIST_L2,
                                     0, 0.01, 0.01).ravel()
        lines.append((vx, vy, x0, y0))
    corners = []
    for i in range(4):
        p = _intersect(lines[(i - 1) % 4], lines[i])
        if p is None:
            return quad
        corners.append(p)
    out = np.array(corners, dtype=np.float64)
    # 交点跑飞（比如边上有点噪声）就退回原四边形
    if not np.all(np.isfinite(out)) or cv2.contourArea(out.astype(np.float32)) < \
            0.8 * cv2.contourArea(quad.astype(np.float32)):
        return quad
    return out


def _quad_from_contour(cnt: np.ndarray, eps_ratio: float) -> Optional[np.ndarray]:
    peri = cv2.arcLength(cnt, True)
    for eps in (eps_ratio, eps_ratio * 2, 0.05):
        approx = cv2.approxPolyDP(cnt, eps * peri, True)
        if len(approx) == 4:
            quad = approx.reshape(4, 2).astype(np.float64)
            return order_quad(_refine_quad(cnt, order_quad(quad)))
    rect = cv2.minAreaRect(cnt)
    if rect[1][0] < 5 or rect[1][1] < 5:
        return None
    return cv2.boxPoints(rect).astype(np.float64)


def _band_means(gray: np.ndarray, quad: np.ndarray,
                cfg: PaperCfg) -> Tuple[float, float]:
    """返回 (纸面平均灰度, 黑胶布平均灰度)。

    这是判"是不是靶纸"的关键：透视会让长宽比变得不可靠，
    但"里面亮、外面一圈黑"这个物理事实在任何视角下都成立。

    采样带宽度**必须按物理尺寸换算**，不能用固定像素：
    10 mm 胶布在 0.5 m 处有 20 多像素厚，在赛规的 1.5 m 处只有 7 像素。
    用固定 17/31 像素的核，远距离会把背景当成胶布量，判据就废了。

    只在四边形外接框附近做运算（不再对整幅 1280×720 做大核形态学）：
    候选一多，全图大核腐蚀能把帧率从 30 拖到 22。
    """
    d = lambda a, b: float(np.linalg.norm(quad[a] - quad[b]))
    w_px = 0.5 * (d(0, 1) + d(3, 2))
    h_px = 0.5 * (d(1, 2) + d(0, 3))
    inner_w_mm = max(1.0, cfg.paper_w_mm - 2.0 * cfg.border_mm)
    inner_h_mm = max(1.0, cfg.paper_h_mm - 2.0 * cfg.border_mm)
    px_per_mm = min(w_px / inner_w_mm, h_px / inner_h_mm)
    tape_px = min(80.0, max(2.0, cfg.border_mm * px_per_mm))

    k_in = max(2, int(round(0.30 * tape_px)))          # 避开纸与胶布的交界
    k_out = max(k_in + 2, int(round(0.85 * tape_px)))  # 不越出胶布外沿
    ki, ko = 2 * k_in + 1, 2 * k_out + 1

    # 只在四边形外接框 + 一点余量上运算
    x0 = int(max(0, np.floor(quad[:, 0].min()) - ko - 2))
    x1 = int(min(gray.shape[1], np.ceil(quad[:, 0].max()) + ko + 2))
    y0 = int(max(0, np.floor(quad[:, 1].min()) - ko - 2))
    y1 = int(min(gray.shape[0], np.ceil(quad[:, 1].max()) + ko + 2))
    if x1 - x0 < 8 or y1 - y0 < 8:
        return 0.0, 255.0
    sub = gray[y0:y1, x0:x1]
    q = quad - np.array([x0, y0], dtype=np.float64)

    m = np.zeros(sub.shape[:2], np.uint8)
    cv2.fillPoly(m, [q.astype(np.int32)], 255)
    inner = cv2.erode(m, np.ones((ki, ki), np.uint8))
    ring = cv2.subtract(cv2.dilate(m, np.ones((ko, ko), np.uint8)),
                        cv2.dilate(m, np.ones((ki, ki), np.uint8)))
    inside = float(cv2.mean(sub, mask=inner)[0]) if inner.any() else 0.0
    tape = float(cv2.mean(sub, mask=ring)[0]) if ring.any() else 255.0
    return inside, tape


def _refine_corners(gray: np.ndarray, quad: np.ndarray, cfg: PaperCfg) -> np.ndarray:
    """把整数像素的角点细化到亚像素。

    为什么必须做：quad 来自 cv2.approxPolyDP 作用在整数轮廓上，角点只能是整像素，
    静止画面下相邻两帧会在"第 100 列 / 第 101 列"之间来回翻——实测帧间跳变中位数
    正好 1.00 px。1.5 m 外 720p 下 1 px ≈ 2.4 mm，打靶判定线才 10 mm。

    cornerSubPix 在**原始灰度图**（不是二值化的那张）上用梯度找角点，
    是连续量，所以能把 1 px 的跳格压掉。

    安全阀：细化结果离原始角点超过 subpix_max_jump 就退回原值——
    胶布内角偶尔有圆角/毛刺，别让细化把它拽跑。
    """
    if not getattr(cfg, "subpix", True):
        return quad
    pts = np.asarray(quad, dtype=np.float32).reshape(-1, 1, 2)
    win = max(1, int(getattr(cfg, "subpix_win", 3)))
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.01)
    try:
        out = cv2.cornerSubPix(gray, pts.copy(), (win, win), (-1, -1), crit)
    except cv2.error:
        return quad
    out = out.reshape(-1, 2)
    jump = np.linalg.norm(out - pts.reshape(-1, 2), axis=1)
    lim = float(getattr(cfg, "subpix_max_jump", 2.0))
    bad = jump > lim
    if bad.any():
        out[bad] = pts.reshape(-1, 2)[bad]
    return out.astype(np.float64)


def _quad_aspect(quad: np.ndarray) -> float:
    """四边形长宽比（用对边平均值，抗透视）。顺序 TL,TR,BR,BL。"""
    d = lambda a, b: float(np.linalg.norm(quad[a] - quad[b]))
    w = 0.5 * (d(0, 1) + d(3, 2))
    h = 0.5 * (d(1, 2) + d(0, 3))
    return w / max(h, 1e-6)


def _aspect_ok(aspect: float, cfg: PaperCfg) -> bool:
    """长宽比要对得上「内框」而不是整张纸。

    检测用的 quad 是黑胶布的内边界，所以基准是
    (210-2×10) : (297-2×10) = 190:277 ≈ 0.686，横放取倒数 1.458。
    """
    iw = max(1.0, cfg.paper_w_mm - 2.0 * cfg.border_mm)
    ih = max(1.0, cfg.paper_h_mm - 2.0 * cfg.border_mm)
    r = iw / ih
    tol = max(0.02, cfg.aspect_tol)
    return any(abs(aspect - t) <= tol * t for t in (r, 1.0 / r))


def detect_paper(frame: np.ndarray, cfg: PaperCfg) -> Tuple[Optional[PaperCalib], Dict]:
    """检测 A4 黑框，返回标定结果和诊断信息（info 里永远有 reason）。"""
    info: Dict = {"reason": "", "quad": None, "area_ratio": 0.0}
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)

    h, w = frame.shape[:2]
    frame_area = float(h * w)
    k = max(3, cfg.close_kernel | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (k, k))

    # 多阈值：同一个边框在自动曝光下灰度会漂（实测同一张纸从 118 漂到 155），
    # 固定阈值就会"这一帧检得出、下一帧检不出"。这里从 cfg.dark_thresh 起
    # 往上多试几档，每个候选**仍然要走完整的筛选**（长宽比 / 内部亮度 / 对比度），
    # 最后取得分最高的那个——不是简单地把阈值调松。
    thresholds = sorted({int(cfg.dark_thresh),
                         int(cfg.dark_thresh) + 30,
                         int(cfg.dark_thresh) + 55,
                         int(cfg.dark_thresh) + 75})
    thresholds = [t for t in thresholds if 0 < t < 255]

    best = None          # (score, -area), quad, detail, area
    rejected = []
    used_thresh = None
    found_any_dark = False

    for thresh in thresholds:
        _, th = cv2.threshold(blur, thresh, 255, cv2.THRESH_BINARY_INV)
        th = cv2.morphologyEx(th, cv2.MORPH_CLOSE, kernel)

        contours, hierarchy = cv2.findContours(th, cv2.RETR_CCOMP,
                                               cv2.CHAIN_APPROX_SIMPLE)
        if hierarchy is None:
            continue
        found_any_dark = True

        # 遍历每个暗区的**所有**内孔（原来只看第一个子轮廓 hierarchy[0][i][2]，
        # 一旦胶布和地面阴影连成一片，纸的内框就会是那个大暗区的第 N 个洞，
        # 永远轮不到，实测就是这么漏检的）。
        # 这里把孔当作"纸面区域"，再验证孔外一圈是不是黑胶布——即"直接找黑胶布"。
        holes = []
        for i in range(len(contours)):
            ch = hierarchy[0][i][2]
            while ch >= 0:
                holes.append(ch)
                ch = hierarchy[0][ch][0]      # 下一个兄弟 = 同一暗区的下一个洞

        for idx in holes:
            child = contours[idx]
            area = cv2.contourArea(child)
            if area < cfg.min_area_ratio * frame_area:
                continue
            if area > cfg.max_area_ratio * frame_area:
                continue
            quad = _quad_from_contour(child, 0.02)
            if quad is None:
                continue
            quad = order_quad(quad)
            aspect = _quad_aspect(quad)
            detail = {"area_ratio": round(area / frame_area, 3),
                      "aspect": round(aspect, 3), "thresh": thresh}
            # 长宽比是最便宜的筛子，放在形态学采样之前：候选一多，
            # 每个都做大核腐蚀会让帧率明显下降。
            if not _aspect_ok(aspect, cfg):
                detail["reject"] = "长宽比 %.2f 不像 A4" % aspect
                rejected.append(detail)
                continue
            inside, tape = _band_means(gray, quad, cfg)
            score = inside - tape
            detail.update({"inside": round(inside, 1), "tape": round(tape, 1),
                           "score": round(score, 1)})
            if inside < cfg.paper_min_brightness or score < cfg.min_contrast:
                detail["reject"] = "里面不够亮/胶布不够黑（内部 %.0f 胶布 %.0f 差 %.0f）" % (
                    inside, tape, score)
                rejected.append(detail)
                continue
            key = (score, -area)
            if best is None or key > best[0]:
                best = (key, quad, detail, area)
                used_thresh = thresh

    if best is None:
        info["reason"] = ("没找到任何暗区" if not found_any_dark
                          else "没找到合格的靶纸（要有黑框 + 里面是亮的白纸）")
        info["rejected"] = rejected[:3]
        return None, info
    info["dark_thresh_used"] = used_thresh

    _, quad, detail, area = best
    # 亚像素细化只对选中的那一个做：候选可能有 2~3 个，每个都细化要多花
    # 2/3 的时间（实测 30 fps → 25.6）。细化放在筛选之后，结果完全一样。
    quad = _refine_corners(gray, quad, cfg)
    info.update(detail)
    info["reason"] = "ok"

    # 朝向：默认竖放（长边竖直）。纸是自家准备的，摆放方向固定即可。
    dst_mm = paper_corner_mm(cfg)
    H = cv2.getPerspectiveTransform(dst_mm.astype(np.float32), quad.astype(np.float32))
    Hinv = np.linalg.inv(H)

    proj = np.array([PaperCalib(quad, H, Hinv).to_pixel(x, y) for x, y in dst_mm])
    err = float(np.mean(np.linalg.norm(proj - quad, axis=1)))
    info["reproj_mm"] = round(err, 3)
    return PaperCalib(quad, H, Hinv, err, info), info


def warp_paper(frame: np.ndarray, calib: PaperCalib, cfg: PaperCfg,
               px_per_mm: float = 4.0) -> np.ndarray:
    """把纸面拉正成俯视图（调试、打印坐标用）。"""
    w = int(round(cfg.paper_w_mm * px_per_mm))
    h = int(round(cfg.paper_h_mm * px_per_mm))
    M = cv2.getPerspectiveTransform(
        paper_corner_mm(cfg).astype(np.float32),
        np.array([[0, 0], [w, 0], [w, h], [0, h]], dtype=np.float32))
    # 注意：这里角点是内角，所以直接映射到整幅会少一圈；调试够用
    return cv2.warpPerspective(frame, M, (w, h))


def draw_paper_debug(frame: np.ndarray, calib: Optional[PaperCalib],
                     info: Dict, cfg: PaperCfg) -> np.ndarray:
    out = frame.copy()
    if calib is None:
        cv2.putText(out, "PAPER: " + info.get("reason", "?"), (10, 24),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2, cv2.LINE_AA)
        return out
    cv2.polylines(out, [calib.polygon()], True, (0, 255, 0), 2, cv2.LINE_AA)
    names = ["P1", "P2", "P3", "P4"]
    for i, (u, v) in enumerate(calib.corners):
        cv2.circle(out, (int(u), int(v)), 5, (0, 0, 255), -1, cv2.LINE_AA)
        cv2.putText(out, names[i], (int(u) + 6, int(v) - 6),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2, cv2.LINE_AA)
    # 纸面原点（中心）与坐标轴
    o = calib.to_pixel(0, 0)
    ax = calib.to_pixel(20, 0)
    ay = calib.to_pixel(0, 20)
    cv2.circle(out, (int(o[0]), int(o[1])), 4, (255, 0, 0), -1)
    cv2.line(out, (int(o[0]), int(o[1])), (int(ax[0]), int(ax[1])), (255, 0, 0), 2)
    cv2.line(out, (int(o[0]), int(o[1])), (int(ay[0]), int(ay[1])), (0, 0, 255), 2)
    cv2.putText(out, "reproj %.2f mm" % calib.reproj_err_mm, (10, 24),
                cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 0), 2, cv2.LINE_AA)
    return out


def synthetic_paper(width: int = 1280, height: int = 720, scale: float = 0.72,
                    skew: float = 8.0, shrink: float = 0.04,
                    cfg: Optional[PaperCfg] = None) -> PaperCalib:
    """造一张"1.5 m 外、略微斜看"的 A4 标定，用于没有硬件时的仿真与回归测试。

    0.72 px/mm ≈ A4 长边 214 px，对应 1280x720、62° 视场在 1.5 m 处（1 px ≈ 1.4 mm）。
    skew/shrink 让四边形不是完美矩形——真实标定从来不会那么正，
    只有四边形带点透视，才能暴露出"以为是对角线其实是长边"这类错误。
    """
    if cfg is None:
        from .config import PaperCfg
        cfg = PaperCfg()
    mm = paper_corner_mm(cfg)
    cx, cy = width / 2.0, height / 2.0
    px = np.array([[cx + x * scale, cy + y * scale] for x, y in mm], dtype=np.float32)
    top = px[:, 1] == px[:, 1].max()
    px[top, 0] += skew
    px[top, 0] = px[top, 0] * (1.0 - shrink) + cx * shrink
    H = cv2.getPerspectiveTransform(mm.astype(np.float32), px)
    return PaperCalib(px.astype(np.float64), H, np.linalg.inv(H), 0.0,
                      {"reason": "synthetic"})