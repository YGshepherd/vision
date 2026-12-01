"""靶纸黑框识别自测（严格按校赛 A 题参数）。

    run.cmd scripts\\test_paper.py

赛规：A4 紫外纸 210×297 mm、四周 10 mm 黑胶布、相机距纸 1.5 m。
四个场景：
    [A] 近景大靶纸（深色背景）——基本功能
    [B] **1.5 m 真实尺度**（深色背景）——面积只有画面的 2.9%，过去会被面积阈值卡掉
    [C] 1.5 m + **明亮背景**——检验"量的是胶布还是背景"，这是采样带宽度的关键
    [D] 16:9 的白底黑框矩形——必须被判为"不像 A4"而拒绝

不用真纸也能验证几何：先按 ppm 像素/mm 画标准靶纸，再做透视变换模拟斜看。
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
from vision.paper import (detect_paper, draw_paper_debug,  # noqa: E402
                          paper_corner_mm, warp_paper)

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
    cv2.line(img, (w // 2, b), (w // 2, h - b), (120, 120, 120), 1)
    cv2.line(img, (b, h // 2), (w - b, h // 2), (120, 120, 120), 1)

    corners = np.array([[b, b], [w - 1 - b, b], [w - 1 - b, h - 1 - b], [b, h - 1 - b]],
                       np.float32)
    return img, corners


def place(cfg, dst_outer, canvas=(1280, 720), bg: int = 70, ppm: int = 3):
    """把标准靶纸贴到画布上，返回 (场景图, 内角真值)。"""
    paper, pcorners = make_paper(cfg.paper, ppm)
    ph, pw = paper.shape[:2]
    src = np.array([[0, 0], [pw - 1, 0], [pw - 1, ph - 1], [0, ph - 1]], np.float32)
    M = cv2.getPerspectiveTransform(src, np.array(dst_outer, np.float32))
    out = np.full((canvas[1], canvas[0], 3), bg, np.uint8)
    cv2.warpPerspective(paper, M, canvas, dst=out, flags=cv2.INTER_LINEAR,
                        borderMode=cv2.BORDER_TRANSPARENT)
    truth = cv2.perspectiveTransform(pcorners.reshape(-1, 1, 2), M).reshape(-1, 2)
    return out, truth.astype(np.float64)


def perspective_wrap(img: np.ndarray, corners: np.ndarray, canvas=(1280, 720)):
    """把靶纸贴到画布上，返回 (场景图, 内角真值)。

    保留这个旧接口：test_targeting.py 靠它造"现场检测成功那一刻"的标定。
    corners 是纸图里的内角，直接映射到 dst，所以 dst 就是内角真值。
    """
    W, H = canvas
    dst = np.array([[430, 60], [880, 105], [845, 690], [385, 650]], np.float32)
    M = cv2.getPerspectiveTransform(corners.astype(np.float32), dst)
    out = np.full((H, W, 3), 70, np.uint8)
    cv2.warpPerspective(img, M, (W, H), dst=out, flags=cv2.INTER_LINEAR,
                        borderMode=cv2.BORDER_TRANSPARENT)
    return out, dst


def rect_scene(canvas=(1280, 720), outer=(500, 280), bg: int = 70):
    """白底黑框的 16:9 矩形（像平板/窗框），长宽比不是 A4，必须被拒。"""
    ow, oh = outer
    cx, cy = canvas[0] // 2, canvas[1] // 2
    x0, y0 = cx - ow // 2, cy - oh // 2
    img = np.full((canvas[1], canvas[0], 3), bg, np.uint8)
    cv2.rectangle(img, (x0, y0), (x0 + ow, y0 + oh), (25, 25, 25), -1)
    cv2.rectangle(img, (x0 + 20, y0 + 20), (x0 + ow - 20, y0 + oh - 20),
                  (245, 245, 245), -1)
    return img


def run_case(name: str, scene, truth=None, expect: bool = True,
             save: str | None = None) -> bool:
    cfg = Config.load(os.path.join(ROOT, "config", "default.json"))
    calib, info = detect_paper(scene, cfg.paper)
    if save:
        os.makedirs(OUT, exist_ok=True)
        cv2.imwrite(os.path.join(OUT, save),
                    draw_paper_debug(scene, calib, info, cfg.paper))
    got = calib is not None
    line = "%-26s 检出=%-5s" % (name, "是" if got else "否")
    ok = got == expect
    if got and truth is not None:
        err = float(np.linalg.norm(calib.corners - truth, axis=1).max())
        line += "  角点最大误差 %.2f px" % err
        ok = ok and err < 6.0
    if got:
        line += "  面积占比 %.1f%%" % (100.0 * info.get("area_ratio", 0.0))
        line += "  长宽比 %.3f" % info.get("aspect", 0.0)
    else:
        line += "  原因: %s" % info.get("reason", "")
        rej = info.get("rejected") or []
        if rej:
            line += " | %s" % rej[0].get("reject", "")
    print(("[PASS] " if ok else "[FAIL] ") + line)
    return ok


def main() -> int:
    cfg = Config.load(os.path.join(ROOT, "config", "default.json"))
    results = []

    # [A] 近景大靶纸
    scene, truth = place(cfg, [[430, 60], [880, 105], [845, 690], [385, 650]], bg=70)
    results.append(run_case("A 近景大靶纸", scene, truth, True, "paper_debug.jpg"))
    calib, _ = detect_paper(scene, cfg.paper)
    if calib is not None:
        rect = warp_paper(scene, calib, cfg.paper, px_per_mm=2)
        cv2.imwrite(os.path.join(OUT, "paper_rectified.jpg"), rect)
        pts_mm = np.array([[0, 0], [50, 80], [-60, -90], [95, 130], [-95, -130]])
        rt = [np.hypot(*(np.array(calib.to_paper(*calib.to_pixel(x, y))) - (x, y)))
              for x, y in pts_mm]
        print("      坐标往返误差 max %.3f mm" % max(rt))

    # [B] 1.5 m 真实尺度：内框约 135×197 px，占画面 2.9%
    far = [[566, 254], [715, 251], [719, 462], [562, 465]]
    scene_b, truth_b = place(cfg, far, bg=70)
    cv2.imwrite(os.path.join(OUT, "paper_far.jpg"), scene_b)
    results.append(run_case("B 1.5 m 深色背景", scene_b, truth_b, True, "paper_far_debug.jpg"))

    # [C] 1.5 m + 明亮背景：采样带若按固定像素就会量到背景，这里会暴露
    #     背景取 235（白墙/窗户）：旧算法量到的是背景 → 对比度 245-235=10，判不过
    scene_c, truth_c = place(cfg, far, bg=235)
    results.append(run_case("C 1.5 m 明亮背景", scene_c, truth_c, True, "paper_far_bright.jpg"))

    # [D] 16:9 白底黑框，必须拒绝
    results.append(run_case("D 16:9 矩形（应拒绝）", rect_scene(), None, False))

    print("-" * 70)
    print("四角纸面坐标 mm:", np.round(paper_corner_mm(cfg.paper), 1).tolist())
    passed = sum(1 for r in results if r)
    print("通过 %d/%d" % (passed, len(results)))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())