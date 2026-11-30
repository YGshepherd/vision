# 电赛小车视觉：目标识别与跟踪（可跑通的参考实现）

面向电赛小车（云台/小车跟随）的一套最小可用视觉链路：
**采集 → 检测 → 多目标跟踪 → 稳定性判定 → 瞄准控制 → 串口下发**。
不依赖 ROS2、不依赖 GPU，Windows / Linux / 树莓派都能跑；装 ultralytics 后可切 YOLO。

配套教程：`docs/电赛小车视觉速成手册.docx`（先看这个，2 小时能建立全局概念）。

## 环境（已经配好了）

项目自带虚拟环境 `.venv\`（Python 3.14 + opencv-python 5.1 GUI 版 + numpy + pyserial + pillow），
**不用**动系统 Python。所有命令前面加 `run.cmd` 就是用它跑：

```powershell
run.cmd scripts\selftest.py        # 8 项自检
run.cmd scripts\run_sim.py         # 仿真闭环，出视频/指标
```

换电脑或环境坏了：双击/运行 `setup_env.cmd` 重建。

> 没装 .venv 时才会用到系统 Python；本机 `python` 命令指向 Microsoft Store 的占位程序，
> 所以请一律用 `run.cmd`，不要直接敲 `python`。

## 用 VSCode 打开（推荐）

1. **打开文件夹** `C:\Users\Levi\Desktop\视觉学习`（不要只打开某个 .py 文件）；
2. `Ctrl+Shift+P` → `Python: Select Interpreter` → 选 `.\.venv\Scripts\python.exe`；
3. 按 **F5**，在弹出列表里选配置即可运行。

已经配好、不用手动改：

| 文件 | 作用 |
|---|---|
| `.vscode/settings.json` | 锁定解释器为 `.venv`，排除 `.venv/.pydeps` 搜索干扰，UTF-8 |
| `.vscode/launch.json` | 7 个调试配置：自检 / 实时摄像头 / 颜色调参 / 找摄像头 / 仿真 / 回放录像 / 当前文件 |
| `.vscode/tasks.json` | `Ctrl+Shift+B` 默认跑自检；任务菜单里还有摄像头、仿真、重建环境 |
| `.vscode/extensions.json` | 推荐装 Python + Pylance + debugpy |

两个使用提醒：

- 打断点会暂停取帧，摄像头预览会“冻住”，这是正常的；调实时链路时先加 `--duration 5`。
- 集成终端里仍然建议用 `run.cmd ...`，避免它自动激活错解释器。

## 用笔记本摄像头先跑起来（摄像头模块没到货时）

```powershell
run.cmd scripts\check_camera.py                       # 先找摄像头编号 + 存样张
run.cmd scripts\tune_color.py --index 0               # 拖滑块调颜色阈值，按 s 保存
run.cmd scripts\run_camera.py --index 0               # 实时识别 + 跟踪（带窗口）
run.cmd scripts\run_camera.py --index 0 --record out\a.mp4
```

要点：

- 笔记本摄像头 **640×480 才有 30fps**，720p 往往只有 10fps；默认配置已经是 640×480。
- 室内暖光下**皮肤会被误判成红色**，默认阈值已收紧（H≤7 / H≥173，S≥140）；
  真要稳定，还是拿目标物料跑一遍 `tune_color.py`，按 s 写进配置。
- 没有窗口（headless OpenCV）时用 `--no-show --record out\a.mp4` 录出来看。
- 画面过曝（`check_camera.py` 报亮度 > 215）就加 `--exposure -5` 压一档；
  恢复自动曝光用 `--auto-exposure`。这两个参数只影响本次运行，不改配置文件。

颜色阈值必须现场标定（不要照抄默认值）：

```powershell
run.cmd scripts\calibrate_color.py --camera --color RED
```

## 目录

```
vision/            视觉库（可直接 import，也可拆进 ROS2 节点）
  config.py        全部可调参数（JSON 配置，现场改参不用改代码）
  color.py         HSV/LAB 双通道颜色判定
  detector.py      颜色检测 + YOLO 检测，同一接口
  kalman.py        卡尔曼滤波（位置/速度）
  tracker.py       多目标跟踪：IoU 关联 + ID 复用
  stability.py     稳定性判定 + 状态机 + 主目标选择
  control.py       像素→角度→角速度（PD + 前馈 + 死区）
  protocol.py      串口帧编解码 + 非阻塞发送线程
  pipeline.py      主流程
  overlay.py       调试可视化
sim/               仿真：场景渲染 + 云台模型（无硬件验证）
scripts/           自检、仿真、摄像头、录像、标定
config/            default.json（全部参数）
out/               指标、曲线、视频、动图
```

## 关键参数（`config/default.json`）

| 参数 | 含义 | 现场怎么调 |
|---|---|---|
| `stability.preferred_color` | 只跟踪指定颜色 | 赛题说红球就填 `RED` |
| `detector.conf` | 置信度阈值 | 漏检→降，误检→升 |
| `color.ranges_hsv` | 颜色阈值 | 必须用 `calibrate_color.py` 标定 |
| `control.hfov_deg` | 摄像头水平视场角 | 实测：已知距离拍标尺反算 |
| `control.kp/kd` | 控制增益 | 抖动→降 kp，跟不上→升 kp |
| `tracker.max_age` | 轨迹存活帧数 | 遮挡多→适当加大 |
| `serial.port` | 下位机串口 | `COM3` / `/dev/ttyUSB0` |

## 已验证的指标（Windows + 本机 Python 3.12，960×540 仿真）

| 指标 | 数值 |
|---|---|
| 单帧处理耗时 | 2.8 ms（p95 7.4 ms，p95 来自每 15 帧一次的全图复查） |
| 首次锁定 | 0.15 s |
| 稳态跟踪误差 | RMS 1.87°，最大 5.6° |
| 遮挡 0.45 s 后重捕 | 0.47 s |
| ID 切换 | 0 次 |
| 锁定占比 | 644/720 帧 |

> 仿真数字只说明算法链路正确，真实精度取决于标定、曝光锁定和机械延迟。

## 换成 YOLO

```json
{ "detector": { "backend": "yolo", "model": "yolo26n-seg.pt", "imgsz": 416 } }
```

`pip install ultralytics` 后即可；颜色判定仍走 LAB 复核（`YoloDetector` 已接好）。

## 给下位机发位置

视觉往下位机推的是一行 ASCII、50 Hz、带异或校验的帧（`vision/protocol.py`）：

```
$V,seq,state,id,cls,color,u,v,ex_cdeg,ey_cdeg,yaw_cdeg,pitch_cdeg,conf,age,flags*XX\r\n
$V,1243,4,7,red_obj,RED,247,358,-235,108,-4512,7368,0.94,4,1*6B
```

| 字段 | 含义 | 怎么用 |
|---|---|---|
| `ex_cdeg` / `ey_cdeg` | 目标相对光轴的角度偏差，0.01° | **位置环**直接拿它做 PID |
| `yaw_cdeg` / `pitch_cdeg` | 视觉算好的角速度指令，0.01°/s | **速度环**或小车差速 |
| `u,v` | 瞄准点像素（已做延迟补偿） | 调试、画图、复核 |
| `state` / `flags` | 0 搜索 … 4 锁定；bit0=可执行 | 只有 `flags&1` 才动 |

没接硬件也能先看协议长什么样：

```powershell
run.cmd scripts\run_camera.py --index 0 --serial-echo          # 打印要发的帧
run.cmd scripts\run_camera.py --index 0 --serial COM3          # 真发
run.cmd scripts\run_camera.py --index 0 --serial COM3 --serial-log out\tx.log
```

接线（USB-TTL，3.3V TTL 电平）：`TX→RX`、`RX→TX`、`GND↔GND`，**不要接 5V**，115200 8N1。
MCU 侧解析示例见 `firmware/protocol_parser.c`（含校验、超时 200ms 停机）。

> 视觉只能给「相对光轴的偏差」，给不出「云台绝对角度」——绝对角度要靠编码器或步数累计。

## 先电脑、后香橙派

现在：PC + 笔记本摄像头，用 `run.cmd`。

香橙派 4 Pro 到货后：

```bash
# 1) 装系统级 OpenCV（PyPI 没有 aarch64 的 opencv-python wheel，pip 会失败）
sudo apt update && sudo apt install -y python3-opencv python3-numpy python3-serial python3-pil

# 2) 串口权限（拔插后生效）
sudo usermod -aG dialout $USER

# 3) 跑（run.sh 会自动挑可用的解释器）
./run.sh scripts/run_camera.py --index 0 --serial /dev/ttyUSB0
```

到货后要改的只有三处：`camera.index`（USB 摄像头一般是 0）、`serial.port`（`/dev/ttyUSB0` 或 `/dev/ttyS*`）、
以及重新标一次颜色阈值（`tune_color.py`）。代码里的摄像头后端会按平台自动选 V4L2 / DirectShow，不用改。
RK3399 比笔记本慢 3~5 倍，720P 大概率跑不到 30fps，建议先按 640×480 调。