# -*- coding: utf-8 -*-
"""生成《电赛小车视觉速成手册》DOCX。"""
from __future__ import annotations

import os

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 学习资料放在工程外面，和代码彻底分开
OUT = os.path.join(os.path.dirname(ROOT), "视觉学习资料")
IMG = os.path.join(ROOT, "out")

BODY_EA = "微软雅黑"
BODY_LATIN = "Segoe UI"
CODE_FONT = "Consolas"
NAVY = "1F3864"
BLUE = "2E5496"
GREY = "595959"
RED = "C00000"
LIGHT = "EEF3F9"
CODE_BG = "F4F4F4"


# ---------------------------------------------------------------- 基础工具
def _shade(paragraph, fill):
    pPr = paragraph._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    pPr.append(shd)


def _cell_shade(cell, fill):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    tcPr.append(shd)


def _run_font(run, size, bold=False, color=None, latin=BODY_LATIN, ea=BODY_EA):
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.name = latin
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:ascii"), latin)
    rfonts.set(qn("w:hAnsi"), latin)
    rfonts.set(qn("w:eastAsia"), ea)
    if color:
        run.font.color.rgb = RGBColor.from_string(color)


def _set_spacing(p, before=0, after=4, line=1.35):
    pf = p.paragraph_format
    pf.space_before = Pt(before)
    pf.space_after = Pt(after)
    pf.line_spacing = line


def h1(doc, text, page_break=True):
    if page_break:
        doc.add_page_break()
    p = doc.add_heading(level=1)
    r = p.add_run(text)
    _run_font(r, 17, True, NAVY)
    _set_spacing(p, before=6, after=10, line=1.2)
    # 下划细线
    pPr = p._p.get_or_add_pPr()
    pbdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "8")
    bottom.set(qn("w:space"), "4")
    bottom.set(qn("w:color"), NAVY)
    pbdr.append(bottom)
    pPr.append(pbdr)
    return p


def h2(doc, text):
    p = doc.add_heading(level=2)
    r = p.add_run(text)
    _run_font(r, 13, True, BLUE)
    _set_spacing(p, before=10, after=5, line=1.2)
    return p


def h3(doc, text):
    p = doc.add_heading(level=3)
    r = p.add_run(text)
    _run_font(r, 11, True, "333333")
    _set_spacing(p, before=8, after=3, line=1.2)
    return p


def para(doc, text, size=10.5, bold=False, color=None, indent=0, after=5, align=None):
    p = doc.add_paragraph()
    r = p.add_run(text)
    _run_font(r, size, bold, color)
    _set_spacing(p, after=after)
    if indent:
        p.paragraph_format.left_indent = Cm(indent)
    if align:
        p.alignment = align
    return p


def rich(doc, chunks, size=10.5, indent=0, after=5):
    p = doc.add_paragraph()
    for text, bold, color in chunks:
        r = p.add_run(text)
        _run_font(r, size, bold, color)
    _set_spacing(p, after=after)
    if indent:
        p.paragraph_format.left_indent = Cm(indent)
    return p


def bullets(doc, items, size=10.5, indent=0.4):
    for it in items:
        p = doc.add_paragraph(style="List Bullet")
        if isinstance(it, tuple):
            bold_prefix, text = it
        else:
            text, bold_prefix = it, None
        if bold_prefix:
            r0 = p.add_run(bold_prefix + " ")
            _run_font(r0, size, True, NAVY)
        else:
            r = p.add_run(" ")
            _run_font(r, size)
        r = p.add_run(text)
        _run_font(r, size)
        _set_spacing(p, after=2, line=1.3)
        p.paragraph_format.left_indent = Cm(indent + 0.4)
        p.paragraph_format.first_line_indent = Cm(-0.4)
    return


def _table_borders(t, color="D0D7E2", sz="6"):
    tblPr = t._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement("w:%s" % edge)
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), sz)
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), color)
        borders.append(el)
    tblPr.append(borders)


def _no_borders(t):
    tblPr = t._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement("w:%s" % edge)
        el.set(qn("w:val"), "nil")
        borders.append(el)
    tblPr.append(borders)


def code(doc, text, size=8.5):
    t = doc.add_table(rows=1, cols=1)
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    _no_borders(t)
    cell = t.cell(0, 0)
    cell.width = Cm(16.4)
    _cell_shade(cell, CODE_BG)
    lines = text.split("\n")
    for i, line in enumerate(lines):
        p = cell.paragraphs[0] if i == 0 else cell.add_paragraph()
        r = p.add_run(line if line else " ")
        _run_font(r, size, False, "1A1A1A", latin=CODE_FONT, ea=CODE_FONT)
        pf = p.paragraph_format
        pf.space_before = Pt(0)
        pf.space_after = Pt(0)
        pf.line_spacing = 1.0
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


def table(doc, headers, rows, widths, font=9, header_bg=NAVY, zebra=True, align_center=False):
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    hdr = t.rows[0].cells
    for i, h in enumerate(headers):
        hdr[i].text = ""
        p = hdr[i].paragraphs[0]
        r = p.add_run(h)
        _run_font(r, font, True, "FFFFFF")
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _set_spacing(p, before=1, after=1, line=1.1)
        _cell_shade(hdr[i], header_bg)
    for ri, row in enumerate(rows):
        cells = t.add_row().cells
        for ci, val in enumerate(row):
            cells[ci].text = ""
            p = cells[ci].paragraphs[0]
            r = p.add_run(str(val))
            _run_font(r, font, False, "262626")
            _set_spacing(p, before=1, after=1, line=1.15)
            if align_center and ci > 0:
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            if zebra and ri % 2 == 1:
                _cell_shade(cells[ci], LIGHT)

    # 固定列宽 + 表头跨页重复 + 行内不断页
    tblPr = t._tbl.tblPr
    layout = OxmlElement("w:tblLayout")
    layout.set(qn("w:type"), "fixed")
    tblPr.append(layout)
    for i, w in enumerate(widths):
        t.columns[i].width = Cm(w)
    for row in t.rows:
        for i, w in enumerate(widths):
            row.cells[i].width = Cm(w)
        trPr = row._tr.get_or_add_trPr()
        cant = OxmlElement("w:cantSplit")
        trPr.append(cant)
    hdr_trPr = t.rows[0]._tr.get_or_add_trPr()
    th = OxmlElement("w:tblHeader")
    th.set(qn("w:val"), "true")
    hdr_trPr.append(th)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)
    return t


def note(doc, text, color=RED, label="注意"):
    p = doc.add_paragraph()
    r0 = p.add_run("【%s】" % label)
    _run_font(r0, 10, True, color)
    r = p.add_run(text)
    _run_font(r, 10, False, "333333")
    _set_spacing(p, before=2, after=6, line=1.35)
    p.paragraph_format.left_indent = Cm(0.3)
    _shade(p, "FFF6E5")
    return p


def picture(doc, path, width_cm, caption):
    if not os.path.exists(path):
        return
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.add_run().add_picture(path, width=Cm(width_cm))
    _set_spacing(p, before=4, after=2)
    cap = doc.add_paragraph()
    cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = cap.add_run(caption)
    _run_font(r, 9, False, GREY)
    _set_spacing(cap, after=8)


def add_page_number(section):
    footer = section.footer
    p = footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run("第 ")
    _run_font(r, 8.5, False, GREY)
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), "PAGE")
    run_el = OxmlElement("w:r")
    rpr = OxmlElement("w:rPr")
    sz = OxmlElement("w:sz")
    sz.set(qn("w:val"), "17")
    rpr.append(sz)
    run_el.append(rpr)
    t = OxmlElement("w:t")
    t.text = "1"
    run_el.append(t)
    fld.append(run_el)
    p._p.append(fld)
    r2 = p.add_run(" 页")
    _run_font(r2, 8.5, False, GREY)


# ---------------------------------------------------------------- 文档
def build():
    doc = Document()
    sec = doc.sections[0]
    sec.page_height = Cm(29.7)
    sec.page_width = Cm(21.0)
    sec.top_margin = Cm(2.0)
    sec.bottom_margin = Cm(1.8)
    sec.left_margin = Cm(2.2)
    sec.right_margin = Cm(2.2)
    add_page_number(sec)

    style = doc.styles["Normal"]
    style.font.name = BODY_LATIN
    style.font.size = Pt(10.5)
    style.element.rPr.rFonts.set(qn("w:eastAsia"), BODY_EA)

    # ---------------- 封面
    for _ in range(3):
        doc.add_paragraph()
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    r = p.add_run("电赛小车机器视觉速成手册")
    _run_font(r, 28, True, NAVY)
    _set_spacing(p, after=6, line=1.1)

    p = doc.add_paragraph()
    r = p.add_run("从「看得见」到「跟得住」：目标识别与追踪的 5 天冲刺")
    _run_font(r, 13, False, BLUE)
    _set_spacing(p, after=18)

    p = doc.add_paragraph()
    r = p.add_run("对照《视觉工程师｜第三周自学清单》《第四周任务书》重新编排")
    _run_font(r, 10, False, GREY)
    _set_spacing(p, after=30)

    table(doc,
          ["项目", "内容"],
          [["适用对象", "要在电赛小车上实现目标识别 / 云台追踪 / 小车跟随的本科生"],
           ["前置要求", "会 Python 基础语法；会接线、会烧程序；不需要学过机器学习"],
           ["硬件假设", "摄像头（USB / OpenMV / K230 / 树莓派）+ 小车或二轴云台 + 下位机"],
           ["配套代码", "vision/ 视觉库、sim/ 仿真、scripts/ 自检与运行脚本"],
           ["实测环境", "Windows 11、Python 3.12、OpenCV 5.1、1280×720 摄像头思路同源"],
           ["版本", "v1.0"]],
          widths=[3.2, 13.0], font=9.5)

    doc.add_paragraph()
    note(doc, "本手册不是「机器视觉教材」，而是一份作战手册：只讲电赛用得上、"
              "且能在两周内练熟的部分。所有数字都来自配套代码的实测，可复现。",
         color=BLUE, label="怎么用")

    # ---------------- 目录
    h1(doc, "目录")
    toc = [
        ("第 0 章", "先想清楚三件事：延迟、稳定性、坐标系"),
        ("第 1 章", "5 天速成路线（与原任务书对照）"),
        ("第 2 章", "图像处理只学这 20%"),
        ("第 3 章", "检测选型：颜色优先，YOLO 兜底"),
        ("第 4 章", "多目标跟踪：让 ID 稳定下来"),
        ("第 5 章", "稳定性判定：什么时候可以相信结果"),
        ("第 6 章", "从像素到转角：标定与控制"),
        ("第 7 章", "和下位机对接：协议与 fail-safe"),
        ("第 8 章", "性能工程与现场 checklist"),
        ("第 9 章", "你们第三、四周任务书的取舍建议"),
        ("第 10 章", "20 个自测问题（附答案要点）"),
        ("附录", "参数速查 / 复现命令 / 术语表"),
    ]
    table(doc, ["章节", "内容"], toc, widths=[2.6, 13.6], font=9.5)

    # ---------------- 第 0 章
    h1(doc, "第 0 章  先想清楚三件事")
    para(doc, "很多人学机器视觉的顺序是错的：先啃卷积神经网络，再学 YOLO，最后发现小车上"
              "根本跑不动、跑动了也对不准。正确的顺序是反过来——先定义「输出什么」，"
              "再倒推需要什么算法。")
    para(doc, "对电赛小车来说，视觉模块的输出永远只有一句话：目标在画面里的位置，以及这个位置"
              "可不可信。剩下的都是这句话的工程化。")

    h2(doc, "0.1 一条链路，三个指标")
    para(doc, "从光线进镜头到电机转动，中间有 6 个环节，每个环节都在消耗时间和精度：")
    code(doc,
         "光 -> 镜头 -> 传感器(曝光) -> USB/CSI 传输 -> 解码 -> 检测 -> 跟踪 -> 稳定性 -> 控制 -> 串口 -> 电机")
    para(doc, "评价这套链路，只看三个指标，其他都是次要的：")
    table(doc,
          ["指标", "含义", "电赛里的红线", "怎么量"],
          [["端到端延迟", "目标动一下，电机多久反应", "≤ 50 ms（云台）\n≤ 100 ms（小车）", "拍高速秒表 / 打点计时，数帧"],
           ["稳定性", "结果抖不抖、ID 跳不跳", "锁定后 ID 切换 = 0", "连续跑 10 分钟看日志"],
           ["坐标系", "像素怎么变成角度/距离", "误差 ≤ 0.5°", "固定角度拍标尺反算"]],
          widths=[2.6, 5.0, 4.6, 4.0], font=9)

    h2(doc, "0.2 三类赛题，三种打法")
    para(doc, "电赛里的视觉题看似五花八门，落到实现上只有三类。先对号入座，再决定学什么：")
    table(doc,
          ["题型", "典型要求", "核心难点", "推荐方案"],
          [["云台追踪", "激光笔/摄像头对准移动目标（如 2023 年 E 题）", "延迟与超调，慢一拍就追不上", "颜色阈值 + 卡尔曼 + PD 云台"],
           ["小车跟随", "保持距离/角度跟随前方目标", "距离估计与速度环耦合", "颜色/模板 + 单目测距 + 串级 PID"],
           ["定点识别", "识别物块颜色/类别并分拣", "类别判断与坐标精度", "YOLO 分类 + LAB 复核 + 标定"]],
          widths=[2.6, 6.4, 4.0, 3.6], font=9)
    note(doc, "云台题占了电赛视觉题的一半以上，而它的胜负手不是「识别得多准」，"
              "而是「延迟有多小、抖动有多小」。这也是本手册把 60% 的篇幅放在跟踪与控制上的原因。")

    h2(doc, "0.3 硬件怎么选")
    table(doc,
          ["平台", "算力", "能否跑 YOLO", "典型延迟", "适合"],
          [["OpenMV H7 / RT", "MCU 级", "否（只能跑轻量网络）", "20–40 ms", "纯色块追踪、循迹、入门"],
           ["K230 / CanMV", "NPU 1 TOPS 级", "能（n 模型，小分辨率）", "30–60 ms", "电赛主流，性价比高"],
           ["MaixCam / 树莓派", "ARM + 轻 NPU", "能（n/s 模型）", "40–80 ms", "需要多类别识别"],
           ["笔记本 + 图传", "CPU/GPU", "轻松", "80–150 ms（无线）", "算法验证、临时方案"],
           ["Jetson Orin Nano", "GPU", "很轻松", "20–40 ms", "预算充足、要多路"]],
          widths=[4.0, 3.6, 4.4, 3.2, 3.4], font=9)
    para(doc, "结论：只想追一个纯色目标，OpenMV/K230 足够；要认多种物体，K230 起步；"
              "不要在比赛前两周换平台——换平台的调试成本远大于算法收益。", size=10)

    h2(doc, "0.4 新手最常踩的 6 个坑")
    table(doc,
          ["坑", "现象", "后果", "正确做法"],
          [["直接用单帧结果控制", "云台抖、来回摆", "烧舵机、丢目标", "连续 N 帧确认 + 状态机"],
           ["不锁曝光/白平衡", "上午调好的阈值下午失效", "现场翻车", "手动曝光 + 固定色温"],
           ["分辨率越高越好", "1080P 掉帧", "延迟翻倍", "640×480 或 720P，够用即可"],
           ["忽略视场角", "画面边缘对不准", "静态准、动态偏", "用 atan 映射并实测 FOV"],
           ["串口写在主循环里", "偶发卡顿 200 ms", "云台甩一下", "独立线程 + 只发最新帧"],
           ["像素当物理坐标", "换距离就偏", "抓取失败", "标定 + 深度/查表"]],
          widths=[4.2, 4.4, 3.6, 4.4], font=9)

    # ---------------- 第 1 章
    h1(doc, "第 1 章  5 天速成路线")
    para(doc, "下面这条路线假设你每天能投入 4–5 小时，且手上有摄像头和小车/云台。"
              "每天都有可验收的产出，做完打勾，做不完不许进下一天——这是速成唯一有效的方式。")
    table(doc,
          ["天", "目标", "动手做", "验收标准", "对应原任务书"],
          [["D1", "跑通「看到→画出框」", "装环境；读图/读摄像头；颜色阈值分割；画框和中心点",
            "能对着红色物体稳定画出框，中心点误差 < 5 px", "第三周 D1–D2"],
           ["D2", "跑通「框→角度」", "标定视场角；像素转角度；串口发角度给下位机",
            "转动摄像头，串口打印的角度与实际角度差 < 0.5°", "第四周 D2 部分"],
           ["D3", "跑通「角度→闭环」", "接云台/小车；PD 控制；调死区和限速；观察振荡",
            "云台能跟上手动移动的色块，无明显振荡", "无（新增）"],
           ["D4", "加上跟踪与稳定判定", "卡尔曼；ID 管理；状态机；记录 CSV",
            "目标被遮挡 0.3 s 后能重新捕获，ID 不跳", "第四周 D3–D4"],
           ["D5", "上路实测与加固", "长稳 10 分钟；断线保护；现场参数固化",
            "连续跑 10 分钟无崩溃、无 ID 跳变、p95 延迟达标", "第四周 D5"]],
          widths=[1.4, 3.6, 5.6, 4.6, 2.6], font=8.5)
    para(doc, "如果只有 3 天：合并 D1+D2，D3 必须保留，D4 只做「卡尔曼 + 简单状态机」，D5 压缩成 2 小时长稳测试。")

    h2(doc, "1.1 开局准备（半天内搞定，别拖到 D1）")
    bullets(doc, [
        "Python 3.9+ 环境，装好 numpy / opencv-python / pyserial；",
        "确认摄像头能在自己电脑上出图（能出图 = 成功一半）；",
        "确认串口能收到下位机数据（USB-TTL 先回环测试）；",
        "把配套代码跑起来：python scripts/selftest.py 全绿再往下走；",
        "准备一张 A4 纸、一把卷尺、一个手电筒——标定和排查都要用。",
    ])

    h2(doc, "1.2 每天 4 小时怎么分")
    table(doc,
          ["时段", "做什么", "为什么这样分"],
          [["前 40 min", "看手册对应章节 + 跑配套示例", "先建立直觉，别一上来就改代码"],
           ["中间 2 h", "改参数、看现象、记录数据", "工程能力是调出来的，不是看出来的"],
           ["后 40 min", "写 5 行结论 + 录一段视频", "结论要能复述，视频是复盘证据"],
           ["收尾 20 min", "把当天参数存成 json", "现场换环境时能一键回滚"]],
          widths=[3.0, 7.2, 6.2], font=9)
    note(doc, "不要用「看了多少教程」衡量进度，只用「今天能不能跑出一个可演示的现象」衡量。"
              "跑不出来，说明还没学会，跟看了几小时无关。")

    # ---------------- 第 2 章
    h1(doc, "第 2 章  图像处理只学这 20%")
    para(doc, "电赛不需要你会写滤波器、会推导傅里叶。你需要的是：把「我要的那个颜色」"
              "从画面里干净地抠出来，并且知道它在哪里、有多大。")

    h2(doc, "2.1 图像就是三个数组")
    para(doc, "OpenCV 读进来的是 numpy 数组，形状 (高, 宽, 3)，顺序是 BGR 不是 RGB，"
              "数值 0–255 的 uint8。这一句话能解释 80% 的新手 bug：")
    code(doc,
         "img.shape        # (480, 640, 3) -> 高 480, 宽 640\n"
         "img[0, 0]        # 左上角像素，[B, G, R]\n"
         "img[100:200, 300:400]   # 切片就是 ROI，先切再算，快 5~10 倍")

    h2(doc, "2.2 颜色空间：什么时候用哪个")
    table(doc,
          ["空间", "三个通道", "优点", "缺点", "适用"],
          [["BGR", "蓝绿红", "就是原始数据，不用转换", "亮度一变，三个通道全变", "显示、画图"],
           ["HSV", "色相/饱和度/明度", "把「颜色」和「亮度」分开，阈值直观", "明度低时色相不稳", "首选，90% 场景够用"],
           ["LAB", "亮度/a/绿红/b/蓝黄", "对光照变化最稳，色度单独成通道", "通道数值不直观", "光照复杂时复核"]],
          widths=[2.2, 4.2, 4.4, 4.0, 3.2], font=8.8)
    para(doc, "本手册的默认策略是「双通道投票」：HSV 和 LAB 都判成红色才算红色，"
              "不一致就输出 UNKNOWN。宁可不动，也不要乱动——这是机器人视觉和 demo 的根本区别。")

    h2(doc, "2.3 一条龙：阈值 → 形态学 → 轮廓 → 矩")
    code(doc,
         "hsv  = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)\n"
         "mask = cv2.inRange(hsv, (0, 120, 70), (10, 255, 255)) | \\\n"
         "       cv2.inRange(hsv, (170, 120, 70), (179, 255, 255))   # 红色要两段\n"
         "mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)      # 去噪点\n"
         "mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)     # 补空洞\n"
         "cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)\n"
         "c = max(cnts, key=cv2.contourArea)\n"
         "M = cv2.moments(c)\n"
         "cx, cy = M['m10'] / M['m00'], M['m01'] / M['m00']   # 质心，不是框中心")
    para(doc, "为什么用质心而不是外接框中心？因为物体被部分遮挡、或形状不对称时，"
              "外接框中心会偏，质心更接近真实几何中心。对云台瞄准来说，差 5 px 就是 0.3°。")

    h2(doc, "2.4 阈值必须现场标定")
    para(doc, "网上抄来的 HSV 阈值，换一个灯、换一块桌布就废。正确流程是：")
    bullets(doc, [
        "把物料放在比赛现场的光照和高度上，不要拿回宿舍调；",
        "锁死摄像头曝光与白平衡（否则后面全白干）；",
        "用配套脚本采样：python scripts/calibrate_color.py --camera --color RED；",
        "采 5–8 次，覆盖不同朝向，取交集；宁窄勿宽；",
        "把结果写进配置文件，并把配置文件纳入版本管理。",
    ])
    note(doc, "红色是特例：色相在 0 和 180 两侧是连通的，必须拆成两段阈值，"
              "否则目标转到某个角度就会「突然消失」。")

    h2(doc, "2.5 摄像头参数：三个必须手动锁")
    table(doc,
          ["参数", "推荐", "原因"],
          [["分辨率", "640×480 或 1280×720", "1080P 的检测耗时是 720P 的 2 倍，收益却很小"],
           ["曝光", "手动，按现场调到略暗", "自动曝光会在目标进入时把画面压暗，阈值全漂"],
           ["白平衡", "手动，固定色温（如 4600K）", "自动白平衡会让红色变橙色"],
           ["增益", "尽量低", "高增益噪声大，形态学压不住"],
           ["帧率", "30 或 60", "60 fps 对云台更友好，但带宽翻倍"]],
          widths=[2.6, 5.2, 9.0], font=9)

    # ---------------- 第 3 章
    h1(doc, "第 3 章  检测选型：颜色优先，YOLO 兜底")
    para(doc, "新手最容易犯的错是「上来就 YOLO」。YOLO 很强，但它解决的是「这是什么」，"
              "而电赛追踪题真正需要的是「它在哪、动得多快」。这两件事的代价差一个数量级。")

    h2(doc, "3.1 先问三个问题再选型")
    table(doc,
          ["问题", "答「是」", "答「否」"],
          [["目标是纯色 / 高对比吗？", "颜色阈值，2–6 ms", "继续问"],
           ["需要区分多个类别吗？", "YOLO 分类 + 颜色复核", "模板匹配 / 特征点"],
           ["板子算力 ≥ 1 TOPS 吗？", "YOLO n 模型可行", "只能颜色或轻量网络"]],
          widths=[7.0, 5.4, 5.0], font=9)
    para(doc, "实测对比（1280×720，本机 CPU）：颜色阈值全图扫描 14.6 ms，锁定后走 ROI 只要 3.3 ms；"
              "YOLO26n 在 CPU 上 80–150 ms。差了一个数量级，而云台的控制周期只有 16 ms。")

    h2(doc, "3.2 最小可用的 YOLO 代码")
    code(doc,
         "from ultralytics import YOLO\n"
         "model = YOLO('yolo26n-seg.pt')          # 首次会自动下载\n"
         "r = model.predict(frame, imgsz=416, conf=0.4, retina_masks=True, verbose=False)[0]\n"
         "for i, box in enumerate(r.boxes):\n"
         "    x1, y1, x2, y2 = box.xyxy[0].tolist()\n"
         "    cls_name = r.names[int(box.cls)]\n"
         "    conf = float(box.conf)\n"
         "    mask = (r.masks.data[i] > 0.5).numpy() if r.masks is not None else None")
    para(doc, "三个容易踩的点：")
    bullets(doc, [
        ("索引必须对齐。", "masks 与 boxes 是一一对应的，用同一个 i，不要分开遍历。"),
        ("mask 尺寸未必等于原图。", "不开 retina_masks 时 mask 是模型输入尺寸，要缩放回去。"),
        ("imgsz 要和部署一致。", "训练/验证用 640、部署用 416，精度会掉，现场要复测。"),
    ])

    h2(doc, "3.3 如果要训练自己的模型")
    bullets(doc, [
        "每类 100–200 张起步，覆盖正面/侧面/斜视/远近/逆光/部分遮挡；",
        "划分数据集按「场景」划分，不要按帧随机划分——否则测试集里全是几乎一样的帧，精度虚高；",
        "用多边形标注（分割）而不是只画框，抓取/测量场景才用得上轮廓；",
        "训练完必须导出并实测：onnx / ncnn / rknn，不同后端精度可能差 2–3 个点；",
        "现场用 conf 阈值调召回：宁可多检几个再靠跟踪筛掉，也不要漏检。",
    ])

    h2(doc, "3.4 统一数据结构")
    para(doc, "不管后端是颜色还是 YOLO，向上层只暴露一种结构。这是让代码可替换的关键：")
    code(doc,
         "@dataclass\n"
         "class Detection:\n"
         "    x1: float; y1: float; x2: float; y2: float\n"
         "    conf: float = 1.0\n"
         "    cls_name: str = 'object'\n"
         "    color: str = 'UNKNOWN'\n"
         "    mask: np.ndarray | None = None\n"
         "    @property\n"
         "    def cx(self): return (self.x1 + self.x2) / 2")

    para(doc, "有了这一层，后面所有模块都只认 Detection：换检测器不用改跟踪，换跟踪不用改串口，"
              "换下位机不用改检测。电赛现场最缺的就是时间，任何一处改动都不应该牵连三个文件。")
    para(doc, "再往上再包一层「目标信息」，就是发给下位机/写日志的东西。字段固定为："
              "时间戳、ID、类别、颜色、置信度、中心点、框、是否稳定、是否有效。"
              "这九个字段足够支撑调试、录像复盘和赛后申诉。")
    note(doc, "别在代码里到处传 tuple 和 dict。一个 dataclass 的成本是 10 行，"
              "回报是半天的调试时间。", color=BLUE, label="经验")

    # ---------------- 第 4 章
    h1(doc, "第 4 章  多目标跟踪：让 ID 稳定下来")
    para(doc, "检测是「这一帧它在哪」，跟踪是「它还是上一帧那个它吗」。云台不怕漏一帧，"
              "怕的是 ID 每帧都换——那等于每帧都在重新捕获。")

    h2(doc, "4.1 卡尔曼滤波：为什么必须有速度")
    para(doc, "卡尔曼在这里只做一件事：用「位置 + 速度」预测下一帧在哪，从而"
              "①平滑抖动 ②补偿延迟 ③遮挡时盲跟几帧。")
    para(doc, "最容易调错的是初始协方差。如果速度方差给小了，滤波器会坚信目标静止，"
              "要 20 帧才追上 600 px/s，这 20 帧里 IoU 早就掉到 0，轨迹断成一串新 ID。")
    table(doc,
          ["参数", "建议值", "作用", "调错的后果"],
          [["P0 速度方差", "1e4", "让滤波器快速学会速度", "太小：ID 频繁重建"],
           ["过程噪声 accel_noise", "150–400", "允许目标机动", "太小：匀速转弯跟不上"],
           ["观测噪声 meas_noise", "4–6 px", "信任检测的程度", "太大：位置滞后；太小：抖动"]],
          widths=[4.4, 3.2, 5.0, 4.8], font=9)

    h2(doc, "4.2 关联：IoU 不够，再加一层中心距")
    para(doc, "两个框重叠度（IoU）是最自然的关联依据，但小目标、快运动时 IoU 会掉到 0。"
              "所以再加一层兜底：中心距在「目标尺寸 + 150 ms 机动量」之内，且颜色/类别不冲突，"
              "也算匹配。")
    code(doc,
         "gate = max(0.35 * dist_gate_px, 1.1 * max(w, h), 0.15 * speed_px_s)\n"
         "if dist <= gate and not conflict(track, det):\n"
         "    candidate(score=0.45 * (1 - dist / gate))")
    note(doc, "兜底门限绝不能设成固定 120 px。固定门限会让一条「鬼影轨迹」跨半个画面去抢别人的检测框，"
              "表现为画面里凭空多出好几个 ID。")

    h2(doc, "4.3 ID 复用：目标回来时还是原来那个")
    para(doc, "轨迹被删除后，把「最后位置、类别、颜色、时间」存进一个短期注册表。"
              "新检测出现时，如果在 30 帧内、140 px 内、类别一致，就复用旧 ID。"
              "这一步对电赛记分很重要——裁判看的是「它有没有一直跟着同一个物体」。")
    table(doc,
          ["参数", "默认", "说明"],
          [["max_age", "8 帧", "连丢 8 帧就删轨迹；太小易断，太大留鬼影"],
           ["min_hits", "3 帧", "连续命中 3 帧才算确认，滤掉一闪而过的误检"],
           ["id_reuse_gap", "30 帧", "0.5 s 内重现视为同一目标"],
           ["id_reuse_px", "140 px", "重现位置与消失位置的最大距离"]],
          widths=[3.6, 2.8, 11.0], font=9)

    h2(doc, "4.4 故障对照表")
    table(doc,
          ["现象", "最可能的原因", "处理"],
          [["ID 每几帧就换一次", "卡尔曼速度没收敛 / 关联门限太小", "加大 P0 速度方差；门限随速度自适应"],
           ["画面里凭空多出 ID", "鬼影轨迹抢检测框", "缩小距离门限；缩短 max_age；限制速度上限"],
           ["两个同色目标互换 ID", "交叉时 IoU 同时匹配", "加颜色/面积一致性检查；提高切换迟滞"],
           ["目标静止时也抖", "检测质心跳动 + 无滤波", "卡尔曼 + 死区 + 多帧确认"],
           ["遮挡后 ID 变了", "轨迹已删除且超出复用窗口", "加大 id_reuse_gap / id_reuse_px"]],
          widths=[5.2, 6.6, 6.4], font=9)

    # ---------------- 第 5 章
    h1(doc, "第 5 章  稳定性判定：什么时候可以相信结果")
    para(doc, "单帧检测结果永远是脏的：偶尔漏检、偶尔误检、框会跳 3–5 px。直接把单帧结果"
              "送给控制器，等于把噪声放大后送给电机。")

    h2(doc, "5.1 抖动要用「拟合残差」，不是标准差")
    para(doc, "如果直接算最近 30 帧中心点的标准差，一个匀速直线运动的目标会被判成「很抖」——"
              "因为它确实在移动。正确做法是先做一次线性拟合，再看残差：")
    code(doc,
         "coef = np.polyfit(frames, xs, 1)      # 一次拟合，得到速度\n"
         "resid = xs - np.polyval(coef, frames) # 残差才是真正的抖动\n"
         "jitter = np.sqrt(np.mean(resid ** 2))")
    para(doc, "这样匀速运动残差≈0，来回抖动残差很大，判断才准。")

    h2(doc, "5.2 状态机：五个状态就够")
    table(doc,
          ["状态", "进入条件", "退出条件", "对外行为"],
          [["SEARCHING", "无候选目标", "出现确认轨迹", "云台低速扫描 / 保持"],
           ["DETECTED", "刚选中目标", "连续命中 3 帧", "只显示，不输出有效目标"],
           ["TRACKING", "轨迹稳定", "命中率 ≥ 65%、抖动 ≤ 10 px", "可以给控制，但只给一半增益"],
           ["STABLE", "质量达标", "连续 5 帧更严的门限（80%、6 px）", "全增益控制"],
           ["LOCKED", "STABLE 保持 5 帧", "命中率/置信度下降或超时", "输出 valid=1，允许执行"],
           ["LOST", "超时 0.4 s 未命中", "重新捕获", "立即撤销锁定，输出 invalid"]],
          widths=[2.6, 4.4, 5.6, 5.4], font=8.8)

    h2(doc, "5.3 主目标选择：必须有迟滞")
    para(doc, "画面里有多个目标时，每一帧都选「分数最高的」会导致目标来回横跳。工程做法是：")
    bullets(doc, [
        "颜色过滤：赛题说追红球，就只让 RED 参与竞争；",
        "锁定加分：当前主目标分数 +0.15；",
        "切换迟滞：挑战者必须高出 35%，且连续 4 帧才算数；",
        "短暂丢失先「守」0.5 s，不要一帧漏检就换目标。",
    ])
    para(doc, "实测：在仿真里同时存在红球、绿块、蓝块、灰块，锁定红球后 ID 切换 0 次。")

    # ---------------- 第 6 章
    h1(doc, "第 6 章  从像素到转角：标定与控制")
    para(doc, "这一步决定「准不准」。很多队识别很稳，但云台就是瞄不准，问题都出在这里。")

    h2(doc, "6.1 先标定视场角")
    para(doc, "公式只有一行：焦距 f = (W/2) / tan(HFOV/2)。 HFOV 必须实测：")
    bullets(doc, [
        "方法一（推荐）：把摄像头固定，量出到墙面距离 D，在墙上量出画面左右边缘的实际宽度 S；",
        "HFOV = 2 · atan(S / (2D))；",
        "方法二：让一个点光源从画面左边缘走到右边缘，记录云台转过的角度；",
        "垂直视场角不用量：VFOV = 2 · atan(tan(HFOV/2) · H / W)。",
    ])

    h2(doc, "6.2 用 atan，不要用线性比例")
    para(doc, "直接把像素差乘以一个常数，在画面中心是准的，到边缘就会偏 10% 以上。"
              "正确映射是：")
    code(doc,
         "yaw_deg   = degrees(atan2(u - cx, fx))\n"
         "pitch_deg = degrees(atan2(v - cy, fy))")
    para(doc, "以 62° 水平视场、1280 宽为例：中心 1° 对应 20.8 px，边缘 1° 只对应 13.9 px。"
              "用线性系数必然边缘过冲。")

    h2(doc, "6.3 控制律：PD + 前馈 + 死区 + 限速")
    code(doc,
         "e  = angle_error                      # 角度误差（度）\n"
         "yaw = kp * e + kd * d_lpf + ff * target_rate\n"
         "yaw = clamp(yaw, +-max_rate)          # 限幅保护舵机\n"
         "yaw = slew(yaw, last, 2400 * dt)      # 加速度限幅，防指令跳变")
    para(doc, "四个细节决定成败：")
    bullets(doc, [
        ("微分必须低通。", "检测抖动被微分放大后会变成云台嗡鸣，用一阶低通压住。"),
        ("死区必须有。", "0.05–0.1° 的死区能消掉 90% 的静止抖动。"),
        ("积分要慎用。", "遮挡时积分会饱和，目标一出现就猛甩。实测加了 I 之后 RMS 只降 0.05°，却多了 3 次 ID 切换。"),
        ("限速保护机械。", "指令从 +240 跳到 −240，舵机齿轮会先坏。"),
    ])

    h2(doc, "6.4 调参顺序（照着做）")
    table(doc,
          ["步骤", "做什么", "判断标准"],
          [["1", "kp 从 2 开始，每次 +1，直到出现等幅振荡", "记录临界 kp"],
           ["2", "回退到临界值的 60%", "这是安全的 kp"],
           ["3", "加 kd（从 0.02 起），直到超调消失", "阶跃响应无过冲"],
           ["4", "加死区 0.05°，看静止时是否还抖", "静止不抖"],
           ["5", "加 lead_ms（端到端延迟的一半左右）", "匀速跟踪误差明显下降"],
           ["6", "全程录像，回头逐帧看", "眼睛会骗人，帧不会"]],
          widths=[1.4, 9.0, 7.0], font=9)

    picture(doc, os.path.join(IMG, "control_compare.png"), 15.6,
            "图 6-1  三组控制参数的实测对比：kp=12 直接失稳（红），kp=6 稳定（绿），"
            "加积分略有改善但引入目标切换（蓝）")
    para(doc, "上图的教训很直接：kp 从 6 加到 12 不是「更跟手」，而是直接发散。"
              "根因是 33 ms 的链路延迟——增益乘以延迟超过 0.3 就危险。")

    h2(doc, "6.5 延迟补偿")
    para(doc, "链路延迟 D 会让匀速运动的目标产生 D·ω 的位置误差。已知延迟时，"
              "把瞄准点沿速度方向前推 D/2 到 D，误差能降一半以上。"
              "配套代码里用卡尔曼速度做前推（lead_ms），默认 30 ms。")

    # ---------------- 第 7 章
    h1(doc, "第 7 章  和下位机对接：协议与 fail-safe")
    para(doc, "视觉再准，串口一卡就全废。这一章的目标是：让下位机在任何异常下都能安全停下。")

    h2(doc, "7.1 四条设计原则")
    bullets(doc, [
        ("可读。", "用 ASCII，不要二进制——现场串口助手直接能看懂，出问题不用猜字节序。"),
        ("可校验。", "异或校验即可，能挡住 99% 的错帧。"),
        ("可超时。", "超过 200 ms 没收到新帧，必须停机；这是电赛最容易忽略、也最容易扣分的一条。"),
        ("不阻塞。", "发送放在独立线程，只发最新帧，视觉主循环绝不等串口。"),
    ])

    h2(doc, "7.2 帧格式")
    code(doc, "$V,seq,state,id,cls,color,u,v,ex_cdeg,ey_cdeg,yaw_cdeg,pitch_cdeg,conf,age,flags*XX\\r\\n")
    para(doc, "帧示例（数值为演示数据，校验位可直接用下面的）——下位机照这个写解析就行：")
    code(doc, "$V,1243,4,7,red_obj,RED,247,358,-235,108,-4512,7368,940,4,1*7B")
    table(doc,
          ["字段", "类型", "单位", "说明"],
          [["seq", "uint16", "-", "帧序号，用来算丢帧率"],
           ["state", "uint8", "-", "0 搜索 1 发现 2 跟踪 3 稳定 4 锁定 5 丢失"],
           ["id", "int16", "-", "轨迹 ID，−1 表示无目标"],
           ["u, v", "int16", "px", "瞄准点（已做延迟补偿），−32768 无效"],
           ["ex_cdeg", "int16", "0.01°", "目标相对光轴的水平角偏差，正=偏右"],
           ["ey_cdeg", "int16", "0.01°", "竖直角偏差，正=偏下"],
           ["yaw_cdeg", "int16", "0.01°/s", "角速度指令，正=右转"],
           ["pitch_cdeg", "int16", "0.01°/s", "角速度指令，正=下转"],
           ["conf", "uint16", "-", "置信度 ×1000"],
           ["age", "uint16", "ms", "该帧的视觉处理耗时"],
           ["flags", "uint8", "-", "bit0 有效 bit1 搜索 bit2 颜色未知"]],
          widths=[3.0, 2.2, 2.4, 9.8], font=8.8)
    para(doc, "两套指令怎么选，是很多人第一次联调时最纠结的地方：")
    bullets(doc, [
        ("位置环用它：", "ex_cdeg / ey_cdeg 直接就是角度偏差，舵机云台拿它做 PID 最省事，"
                        "下位机不用知道焦距、不用算三角函数。"),
        ("速度环用它：", "yaw_cdeg / pitch_cdeg 是视觉端已经算好的角速度（含 PD 和前馈），"
                        "适合舵机速度模式或小车差速转向。"),
        ("别两个都用。", "同时把角度和角速度各乘一个增益再相加，等于把 PID 串联两次，"
                        "极易振荡。先只用角度，调稳了再考虑加速度前馈。"),
    ])
    note(doc, "视觉端只能给出「相对光轴的偏差」，给不出「云台绝对角度」——"
              "绝对角度要靠编码器或步进电机的步数累计。所以别指望视觉直接告诉你云台该转到 37.5°。")

    h2(doc, "7.3 联调顺序（别跳步）")
    table(doc,
          ["步骤", "做什么", "成功标志"],
          [["1", "只发不收：视觉端 50 Hz 打印帧", "串口助手能看到连续、无乱码的帧"],
           ["2", "下位机解析 + 回传序号", "上位机看到丢帧率 < 1%"],
           ["3", "开环：手动给定角度，看机械是否跟", "角度与指令一致，无卡顿"],
           ["4", "闭环低速：kp 取正常值的 30%", "不振荡，能大致跟上"],
           ["5", "闭环正常速度 + 遮挡/拔线测试", "断线 0.2 s 内停机"]],
          widths=[1.4, 8.6, 7.4], font=9)

    # ---------------- 第 8 章
    h1(doc, "第 8 章  性能工程与现场 checklist")
    h2(doc, "8.1 延迟预算")
    table(doc,
          ["环节", "典型耗时", "怎么压"],
          [["曝光", "8–16 ms", "提高照度、缩短曝光（牺牲亮度）"],
           ["USB 传输", "3–8 ms", "用 USB3/CSI；关闭其它 USB 设备"],
           ["解码", "1–3 ms", "MJPG 比 YUY2 快，但画质差"],
           ["检测", "5–20 ms", "降分辨率、ROI、颜色空间、跳帧"],
           ["跟踪+状态机", "< 1 ms", "别再优化了"],
           ["串口", "0–20 ms", "50 Hz 推送，别 10 Hz"],
           ["执行机构", "10–30 ms", "舵机选高速型；步进细分别太高"]],
          widths=[3.4, 4.0, 9.2], font=9)

    h2(doc, "8.2 提速：先换分辨率，再上 ROI")
    table(doc,
          ["分辨率", "全图扫描", "锁定后 ROI", "ROI 模式的 p95"],
          [["640×480", "7.5 ms", "3.4 ms", "6.3 ms"],
           ["960×540", "12.2 ms", "4.0 ms", "10.6 ms"],
           ["1280×720", "14.6 ms", "3.3 ms", "13.6 ms"],
           ["1920×1080", "36.4 ms", "4.5 ms", "35.9 ms"]],
          widths=[4.0, 4.2, 4.2, 4.2], font=9, align_center=True)
    para(doc, "配套代码默认就开着 ROI：锁定后只在预测位置附近搜索，全图扫描则按 0.75 降采样。"
              "这样 1080P 也能跑进 5 ms——但 p95 仍然是「一次全图扫描」的耗时，"
              "因为每隔 15 帧要做一次全图复查，防止只盯着一个目标。")
    note(doc, "如果要求每一帧都稳定在 16 ms 以内，把 rescan_frames 从 15 调到 30，"
              "或者干脆把分辨率降到 720P 以下。1080P 在电赛里几乎没有收益，只有代价。")

    h2(doc, "8.3 长稳测试：跑 10 分钟，记录 7 个数")
    bullets(doc, [
        "平均 / p95 / 最大单帧耗时；",
        "丢帧数与断流次数；",
        "目标丢失次数与重捕时间；",
        "ID 切换次数；",
        "内存占用是否持续上涨（泄漏）；",
        "CPU 温度与降频（树莓派/笔记本都会）；",
        "程序异常退出次数。",
    ])

    h2(doc, "8.4 进场前 checklist")
    table(doc,
          ["类别", "检查项"],
          [["光学", "镜头擦干净；锁曝光；锁白平衡；避免逆光；补光灯固定"],
           ["参数", "颜色阈值现场重标；conf 阈值；FOV；串口号"],
           ["机械", "云台限位；线缆不干涉；重心；减震（很重要）"],
           ["电气", "供电余量；共地；串口电平匹配；急停"],
           ["软件", "开机自启；断线重连；异常不崩；日志落盘"],
           ["预案", "备用摄像头；备用串口线；一键切回纯颜色模式"]],
          widths=[2.6, 13.6], font=9)

    # ---------------- 第 9 章
    h1(doc, "第 9 章  你们任务书的取舍建议")
    para(doc, "你们手上的第三、四周任务书是为「ROS2 智能搬运机器人」写的，"
              "和电赛小车有 60% 重合。下面是逐条取舍，别平均用力。")
    table(doc,
          ["任务书内容", "对电赛小车的价值", "建议"],
          [["第三周：YOLO 检测/分割调用、结果解析", "中", "会用即可，不必深究原理"],
           ["第三周：自定义数据集训练", "低（除非要认多种物料）", "赛前没时间就别训，先用颜色"],
           ["第四周 Day2：YOLO + LAB 颜色融合", "高", "强烈建议做，颜色判断更稳"],
           ["第四周 Day3：ByteTrack / ID 管理", "高", "思想必学，实现可用本手册的轻量版"],
           ["第四周 Day4：稳定性判定 + 状态机", "极高", "直接决定云台稳不稳，重点投入"],
           ["第四周 Day5：ROS2 接口 / JSON", "低（电赛用串口）", "只保留 JSON 结构，ROS2 可跳过"],
           ["第五周：深度估计 / 手眼标定", "中（测距题才需要）", "电赛没有测距要求就延后"]],
          widths=[7.4, 4.4, 5.0], font=8.8)
    note(doc, "一句话：把 80% 的时间投在「稳定性判定 + 控制闭环 + 现场标定」上，"
              "这三件事决定名次；YOLO 训练和 ROS2 决定的是作业分数。", color=BLUE, label="结论")

    # ---------------- 第 10 章
    h1(doc, "第 10 章  20 个自测问题")
    para(doc, "能不看资料答出 15 个以上，说明你已经具备上场能力。答案要点在括号里。")
    qa = [
        ("YOLO 检测和模板匹配的本质区别？", "前者学特征做泛化分类，后者靠像素相关性；前者贵、后者怕形变"),
        ("为什么实例分割比矩形框更适合抓取？", "框里有背景，质心和面积会被背景污染；mask 只含目标像素"),
        ("HSV 和 LAB 各自适合什么场景？", "HSV 直观、快；LAB 对光照更稳，适合复核"),
        ("红色阈值为什么要两段？", "色相 0 与 180 连通，单段会漏掉一半"),
        ("形态学开运算和闭运算分别解决什么？", "开去小噪点，闭补小空洞"),
        ("为什么用质心而不是框中心？", "遮挡/不对称时框中心偏，质心更稳"),
        ("卡尔曼的速度方差给小了会怎样？", "收敛慢，IoU 掉零，轨迹断成多个 ID"),
        ("IoU 关联在什么情况下失效？", "小目标、快运动、遮挡后重现"),
        ("ID 复用解决什么问题？", "目标短暂消失后仍被视为同一物体，避免重新捕获"),
        ("为什么不能拿单帧结果控制云台？", "噪声被放大成抖动，误检会导致乱甩"),
        ("抖动为什么要用拟合残差？", "标准差会把匀速运动误判为抖动"),
        ("状态机里 LOCKED 和 STABLE 的区别？", "LOCKED 才对外输出有效目标，STABLE 只是质量达标"),
        ("主目标切换为什么要有迟滞？", "避免多个目标分数接近时来回横跳"),
        ("像素转角度为什么用 atan？", "线性映射在画面边缘误差可达 10% 以上"),
        ("FOV 怎么实测？", "已知距离拍标尺，量画面宽度反算"),
        ("kp 加到多大算过大？", "出现等幅振荡即为临界，取 60%"),
        ("积分项在什么场景下有害？", "遮挡/丢失时饱和，重现时猛甩"),
        ("串口为什么必须独立线程？", "阻塞会让视觉帧率抖动，p95 延迟飙升"),
        ("视觉断流时下位机应该怎么办？", "200 ms 超时立即停机，不能保持上一条指令"),
        ("为什么不能把像素坐标直接当物理坐标？", "像素只反映角度，距离变化时同一像素对应不同物理位移"),
    ]
    table(doc, ["#", "问题", "答案要点"],
          [[str(i + 1), q, a] for i, (q, a) in enumerate(qa)],
          widths=[0.9, 7.4, 8.5], font=8.4)

    # ---------------- 附录
    h1(doc, "附录")
    h2(doc, "A. 参数速查")
    table(doc,
          ["参数", "默认", "什么时候改"],
          [["preferred_color", "RED", "赛题指定其它颜色"],
           ["conf", "0.35", "漏检降、误检升"],
           ["min_area", "300", "目标很小时调小"],
           ["max_age", "8", "遮挡多时加大"],
           ["switch_margin", "1.35", "目标横跳时加大"],
           ["window / lock_frames", "30 / 5", "要求更稳就加大"],
           ["kp / kd", "6.0 / 0.06", "按第 6 章流程调"],
           ["deadband_deg", "0.08", "静止抖动时加大"],
           ["lead_ms", "30", "约等于端到端延迟的一半"],
           ["max_rate_dps", "240", "按云台能力设"]],
          widths=[4.6, 3.2, 8.4], font=9)

    h2(doc, "B. 复现本手册的数据")
    code(doc,
         "python scripts/selftest.py            # 8 项自检\n"
         "python scripts/run_sim.py             # 闭环仿真：视频 + 指标 + 曲线\n"
         "python scripts/run_sim.py --compare   # 三组控制参数对比（图 6-1）\n"
         "python tools/bench.py                 # 分辨率/颜色空间性能基线\n"
         "python scripts/calibrate_color.py --camera --color RED")

    h2(doc, "C. 术语表")
    table(doc,
          ["术语", "一句话解释"],
          [["ROI", "感兴趣区域，只在图像的一块里计算，省时间"],
           ["IoU", "两个框的交集面积除以并集面积，衡量重叠度"],
           ["NMS", "非极大值抑制，去掉同一目标的重复框"],
           ["Mask", "像素级掩码，标出目标占哪些像素"],
           ["Track ID", "给同一个目标在连续帧里分配的编号"],
           ["ID Switch", "同一目标被换成了另一个编号，跟踪的大忌"],
           ["Fail-safe", "异常时进入安全状态（停机），而不是保持动作"],
           ["p95 延迟", "95% 的帧都快于这个值，比平均值更能反映卡顿"]],
          widths=[3.8, 12.4], font=9)

    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, "电赛小车视觉速成手册.docx")
    doc.save(path)
    print("saved:", path)
    return path


if __name__ == "__main__":
    build()