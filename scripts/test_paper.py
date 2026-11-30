"""纸面标定自测：合成一张「带透视的 A4 靶纸」，检验角点检测与坐标换算。

    run.cmd scripts\\test_paper.py

不用真纸也能验证几何：先按 2 像素/mm 画一张标准靶纸，
再做透视变换模拟斜着看，最后看检测出的角点/坐标误差。
"""
from __future__ import annotations

import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, ".pydeps"))

from vision import Config                                  # noqa: E402
from vision.paper import detect_paper, draw_paper_debug, paper_corner_mm, warp_paper  # noqa: E402

OUT = os.path.join(ROOT, "out")


def make_paper(cfg, ppm: int = 3) -> tuple[np.ndarray, np.ndarray]:
    """画一张标准靶纸（俯视）。返回图像和四个内角像素坐标（TL,TR,BR,BL）。

    注意：不能用 cv2.rectangle(..., thickness=b) 画边框——那样的边框是
    以线为中心向两侧各扩 b/2，内边并不在 b 处，会把"真值"算错。
    这里用「整块涂黑 + 再填白」，内边严格等于 b。
    """
    w = int(cfg.paper_w_mm * ppm)
    h = int(cfg.paper_h_mm * ppm)
    b = int(round(cfg.border_mm * ppm))
    img = np.full((h, w, 3), 245, np.uint8)                  # 纸面白
    cv2.rectangle(img, (0, 0), (w - 1, h - 1), (25, 25, 25), -1)   # 整块黑
    cv2.rectangle(img, (b, b), (w - 1 - b, h - 1 - b), (245, 245, 245), -1)  # 填白

    # 1cm 网格（只画在纸面内，别盖到黑框上）
    for x in range(b, w - b, 10 * ppm):
        cv2.line(img, (x, b), (x, h - b), (205, 205, 205), 1)
    for y in range(b, h - b, 10 * ppm):
        cv2.line(img, (b, y), (w - b, y), (205, 205, 205), 1)
    # 中心十字
    cv2.line(img, (w // 2, b), (w // 2, h - b), (120, 120, 120), 2)
    cv2.line(img, (b, h // 2), (w - b, h // 2), (120, 120, 120), 2)

    corners = np.array([[b, b], [w - 1 - b, b], [w - 1 - b, h - 1 - b], [b, h - 1 - b]],
                       np.float32)
    return img, corners


def perspective_wrap(img: np.ndarray, corners: np.ndarray, canvas=(1280, 720)):
    """把靶纸贴到一张大画布上，带一点透视和旋转。"""
    W, H = canvas
    src = corners.astype(np.float32)
    # 目标位置：竖放的 A4（长宽比接近 1.414，带一点透视和倾斜）
    dst = np.array([[430, 60], [880, 105], [845, 690], [385, 650]], np.float32)
    M = cv2.getPerspectiveTransform(src, dst)
    out = np.full((H, W, 3), 70, np.uint8)                 # 桌子/地面
    cv2.warpPerspective(img, M, (W, H), dst=out, flags=cv2.INTER_LINEAR,
                        borderMode=cv2.BORDER_TRANSPARENT)
    return out, dst


def main() -> int:
    cfg = Config.load(os.path.join(ROOT, "config", "default.json"))
    paper, pcorners = make_paper(cfg.paper)
    scene, truth = perspective_wrap(paper, pcorners)
    os.makedirs(OUT, exist_ok=True)
    cv2.imwrite(os.path.join(OUT, "paper_scene.jpg"), scene)

    calib, info = detect_paper(scene, cfg.paper)
    print("检测信息:", {k: v for k, v in info.items() if k != "quad"})
    if calib is None:
        cv2.imwrite(os.path.join(OUT, "paper_debug.jpg"),
                    draw_paper_debug(scene, None, info, cfg.paper))
        print("FAIL: 没检测到纸")
        return 1

    # 1) 角点误差（相对于透视变换的真值）
    err_px = np.linalg.norm(calib.corners - truth, axis=1)
    print("角点误差 px:", np.round(err_px, 2))

    # 2) 纸面坐标往返误差
    pts_mm = np.array([[0, 0], [50, 80], [-60, -90], [95, 130], [-95, -130]], np.float64)
    round_trip = []
    for x, y in pts_mm:
        u, v = calib.to_pixel(x, y)
        bx, by = calib.to_paper(u, v)
        round_trip.append(np.hypot(bx - x, by - y))
    print("坐标往返误差 mm:", np.round(round_trip, 3))

    # 3) 用像素反算四个角点，验证 mm 映射是否一致
    print("四角纸面坐标 mm:", np.round(paper_corner_mm(cfg.paper), 1).tolist())

    ok = err_px.max() < 6.0 and max(round_trip) < 0.5
    cv2.imwrite(os.path.join(OUT, "paper_debug.jpg"),
                draw_paper_debug(scene, calib, info, cfg.paper))
    rect = warp_paper(scene, calib, cfg.paper, px_per_mm=2)
    cv2.imwrite(os.path.join(OUT, "paper_rectified.jpg"), rect)
    print("拉正图尺寸:", rect.shape)
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())