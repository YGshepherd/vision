# 电赛小车视觉：目标识别跟踪 + 靶纸打靶绘图

面向电赛小车的一套最小可用视觉链路，两条主线：

- **跟踪**：采集 → 检测 → 多目标跟踪 → 稳定性判定 → 瞄准控制 → 串口下发（`$V` 帧，50 Hz 闭环）
- **打靶/绘图**（校赛 A 题）：靶纸四角标定 → 纸面坐标 → 云台角度 → 开环播放（`$G` 帧，100 Hz）

不依赖 ROS2、不依赖 GPU，Windows / Linux 都能跑；装 ultralytics 后可切 YOLO。

配套学习资料在 `..\视觉学习资料\`（和工程分开存放）：
速成手册 docx、两周学习手册 md、**精度与标定检查单 md**。

## 环境（已经配好了）

项目自带虚拟环境 `.venv\`（Python 3.14 + opencv-python 5.1 GUI 版 + numpy + pyserial + pillow），
**不用**动系统 Python。所有命令前面加 `run.cmd` 就是用它跑：

```powershell
run.cmd scripts\selftest.py        # 8 项自检
run.cmd scripts\run_sim.py         # 仿真闭环，出视频/指标
```

换电脑或环境坏了：运行 `setup_env.cmd` 重建。

> 本机 `python` 命令指向 Microsoft Store 的占位程序，所以请一律用 `run.cmd`，不要直接敲 `python`。

## 用 VSCode 打开

1. **打开文件夹** `C:\Users\Levi\Desktop\视觉学习`（不要只打开某个 .py 文件）；
2. `Ctrl+Shift+P` → `Python: Select Interpreter` → 选 `.\.venv\Scripts\python.exe`；
3. 按 **F5**，在弹出列表里选配置即可运行。

| 文件 | 作用 |
|---|---|
| `.vscode/settings.json` | 锁定解释器为 `.venv`，排除 `.venv/.pydeps` 搜索干扰，UTF-8 |
| `.vscode/launch.json` | **11 个**调试配置：自检 / 实时摄像头 / 颜色调参 / 找摄像头 / 仿真 / 回放 / 打靶仿真 / 打靶找纸 / 画圆 / 曝光标定 / 当前文件 |
| `.vscode/tasks.json` | `Ctrl+Shift+B` 默认跑自检；另有摄像头、仿真、打靶、画圆、任务层回归、重建环境 |
| `.vscode/extensions.json` | 推荐装 Python + Pylance + debugpy |

两个使用提醒：

- 打断点会暂停取帧，摄像头预览会“冻住”，这是正常的；调实时链路时先加 `--duration 5`。
- 集成终端里仍然建议用 `run.cmd ...`，避免它自动激活错解释器。

## 摄像头（当前是外接 USB 相机）

`config/default.json` 现在配的就是外接那台：

| 项 | 值 | 为什么这么配 |
|---|---|---|
| `camera.index` | `1` | 0 是笔记本内置相机，1 是外接 HD Webcam |
| `camera.backend` | `"msmf"` | 同一台相机 DSHOW 跑 720P 只有 **10 fps**，MSMF 有 **30 fps** |
| `camera.width/height` | `1280×720` | 1.5 m 外 1 px ≈ 1.4 mm；640×480 只有 2.8 mm，精度差一倍 |
| `camera.flip` | `"hv"` | 摄像头倒装 → 转 180°。正装改 `false`，单侧镜像改 `"h"` |
| `camera.lock_exposure` | `true`，`exposure: -9` | 现场光照固定，必须锁曝光，否则白纸一进画面 HSV 阈值就漂 |

换设备先确认编号：

```powershell
Get-PnpDevice -Class Camera,Image | Select-Object FriendlyName
run.cmd scripts\check_camera.py --max 3        # 看分辨率/帧率区分哪台是哪台
```

**过曝先锁曝光，别先调颜色阈值**：

```powershell
run.cmd scripts\tune_exposure.py                    # 跟随配置，扫 11 档给推荐值
run.cmd scripts\tune_exposure.py --apply -9 --save  # 锁定并写回配置
run.cmd scripts\tune_exposure.py --live             # 滑条手调
run.cmd scripts\check_controls.py                   # 某些驱动不认手动曝光，用它查
```

颜色阈值必须现场标定（不要照抄默认值）：

```powershell
run.cmd scripts\tune_color.py                       # 拖滑块，按 s 写回配置
run.cmd scripts\calibrate_color.py --camera --color RED
```

支持的颜色：`RED` / `GREEN` / `BLUE` / `YELLOW`（只放赛题会用到的目标颜色）。

> **靶纸黑框不走颜色检测**。黑胶布在光照下不是"纯黑"，色相/饱和度都没有意义，
> 用 HSV 阈值反而飘。黑框走 `vision/paper.py` 的**灰度检测**：二值化找"暗色闭环"，
> 再用两条硬约束确认真是靶纸——
> ① 内框长宽比必须是 A4 比例（190:277，横放取倒数，容差 18%）；
> ② 框内必须亮、框上（10 mm 胶布）必须暗，且对比度 ≥ 25。
> 窗口打开方式：`run.cmd scripts\run_camera.py --paper`。
>
> 回归测试（4 个场景，含赛规 1.5 m 尺度）：`run.cmd scripts\test_paper.py`

### 用笔记本内置摄像头（外接坏了/没带）

```powershell
run.cmd scripts\run_camera.py --index 0 --width 640 --height 480
```

内置相机 **640×480 才有 30 fps**，720p 只有 10 fps；另外室内暖光下
**皮肤会被误判成红色**，默认阈值已收紧（H≤7 / H≥173，S≥140）。

## 实时识别 + 跟踪（带窗口）

```powershell
run.cmd scripts\run_camera.py                       # 默认开预览窗口
run.cmd scripts\run_camera.py --color RED          # 只跟踪红色（默认 RED）
run.cmd scripts\run_camera.py --paper              # 靶纸黑框模式：标出 P1~P4
run.cmd scripts\run_camera.py --color ""            # 不限颜色，看到什么都跟
run.cmd scripts\run_camera.py --duration 10         # 跑 10 秒自动退出
run.cmd scripts\run_camera.py --record out\a.mp4    # 把叠加画面录下来
run.cmd scripts\run_camera.py --no-show             # 无显示器/远程时关窗口
```

窗口里：黄框=目标、状态机文字（SEARCHING/DETECTED/TRACKING/STABLE/LOCKED/LOST）、
中心黄色十字=激光光轴。按 `q` 退出、`s` 存图、`r` 重置跟踪。

## 校赛 A 题：打靶 / 画正弦 / 画圆

**绝对角度开环播放**（`$G` 帧，100 Hz），不是跟踪那种闭环——规则要求正弦
T=1~2 s，0.5~1 Hz 的运动用 30 fps 闭环必然滞后，仿真里 30 ms 滞后就让
A=30 mm 的正弦偏 4.8 mm，而判定线只有 5 mm。

```powershell
run.cmd scripts\run_mission.py --mode target --sim                      # 四点打靶
run.cmd scripts\run_mission.py --mode sine --amplitude 30 --period 1.5 --sim
run.cmd scripts\run_mission.py --mode circle --radius 80 --sim
run.cmd scripts\run_mission.py --mode target --detect                   # 摄像头找纸 + 预览
run.cmd scripts\run_mission.py --mode circle --serial COM3              # 接真下位机
```

常用参数：`--amplitude`（10~30 mm）、`--period`（1~2 s）、`--radius`（30~80 mm）、
`--circle-period`（默认 8 s，上限 50 s）、`--dwell`（0.25 s，需 ≥0.2 且 <0.5）、
`--lead`（时间前馈 50 ms）、`--lead-in`（预跑 0.35 s）、`--rate`（下发 100 Hz）。

`--sim` 用**虚拟云台**（20 ms 延时 + 0.007° 微步量化 + 30 ms 位置环滞后）跑一遍并报误差，
不需要任何硬件。回归测试：

```powershell
run.cmd scripts\test_mission.py      # 11 项：帧格式 / 几何 / 可行性 / 落点精度
```

**预览窗口**（`run_camera.py` 和 `run_mission.py` 默认都开）：

- 中心**黄色十字**是激光光轴方向，能直接看云台跟没跟上；
- 检测到靶纸时画绿色四边形和 P1~P4，纸心蓝点、坐标轴 20 mm；
- 检出激光光斑时画橙圈，并显示光斑偏离画面中心多少像素（查同轴标定用）；
- `q` 只关窗口，不打断正在播放的轨迹；无显示器加 `--no-show`。

## 标定（精度全靠这一步）

顺序不能反，每一步的验收阈值见 `..\视觉学习资料\精度与标定检查单.md`：

```powershell
run.cmd scripts\calibrate.py intrinsics --images calib\chess   # ① 相机内参（棋盘格）
run.cmd scripts\calibrate.py laser                             # ② 激光同轴偏差
run.cmd scripts\calibrate.py grid --demo                       # ③ 网格补偿（先看效果）
run.cmd scripts\calibrate.py grid --csv calib\grid.csv --save  #    用实测数据生成
run.cmd scripts\calibrate.py check                             # 查看当前标定状态
```

产物统一写到 `config/calib.json`，`PaperTargeter` 启动时自动加载，
所以**标定完不用改代码**。`--demo` 只演示算法、不写盘，避免假系数污染现场数据。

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
  protocol.py      `$V` 帧（跟踪）编解码 + 非阻塞发送线程
  pipeline.py      主流程 + 摄像头打开/翻转
  overlay.py       调试可视化
  metrics.py       FPS / 端到端延迟 / 丢失次数统计（看 p95，别看平均值）
  paper.py         A4 黑框检测 → 纸面毫米坐标标定
  targeting.py     纸面 ↔ 云台角度 ↔ 激光落点
  trajectory.py    打靶/正弦/圆的纸面航点生成
  mission.py       航点 → 角度序列，编译/校验/100 Hz 播放
  gcode.py         `$G` 帧（绘图绝对角度）+ 虚拟云台
  calib.py         内参 / 激光同轴偏差 / 网格补偿
  laser.py         激光光斑检测
  preview.py       实时预览窗口（叠加纸面/光斑/状态）
  wifi.py          ESP32-S3 中转：MJPEG 收流 + UDP 下发/回传
sim/               仿真：场景渲染 + 云台模型（无硬件验证）
firmware/          下位机侧代码
  protocol_parser.c        STM32 解析 `$V` 示例
  esp32s3_bridge/          ESP32-S3 WiFi↔UART 中转固件（ESP-IDF 工程）
docs/              对接文档、ESP32-S3 接线说明、手册生成脚本
scripts/           自检、仿真、摄像头、标定、任务、网络、模拟板
config/            default.json（全部参数）、calib.json（标定产物）
out/               指标、曲线、视频、动图、样张
```

## 关键参数（`config/default.json`）

| 参数 | 含义 | 现场怎么调 |
|---|---|---|
| `camera.backend` | 摄像头后端 | 外接 USB 卡 10 fps 就填 `"msmf"` |
| `camera.flip` | 翻转 | 倒装 `"hv"`，正装 `false` |
| `camera.exposure` | 锁定曝光 | 用 `tune_exposure.py` 扫，别手猜 |
| `paper.dark_thresh` | 黑框灰度阈值 | 纸面检测不到就 ±20 试 |
| `paper.min_contrast` | 纸面与黑胶布的灰度差 | 光太暗导致误检就调大 |
| `paper.aspect_tol` | A4 长宽比容差 | 斜看角度大导致漏检就调到 0.25 |
| `paper.min_area_ratio` | 纸面最小占屏比 | 默认 0.008；1.5 m 处实测 3.1% |
| `stability.preferred_color` | 只跟踪指定颜色 | 赛题说红球就填 `RED` |
| `detector.conf` | 置信度阈值 | 漏检→降，误检→升 |
| `color.ranges_hsv` | 颜色阈值 | 必须用 `tune_color.py` 标定 |
| `control.hfov_deg` | 摄像头水平视场角 | 实测：已知距离拍标尺反算 |
| `control.kp/kd` | 控制增益 | 抖动→降 kp，跟不上→升 kp |
| `serial.port` | 下位机串口 | `COM3` / `/dev/ttyUSB0` |

## 实测指标

跟踪链路（`selftest.py`，640×480）：

| 指标 | 数值 |
|---|---|
| 单帧处理耗时 | 2.4 ms（p95 5.8 ms） |
| 首次锁定 | 0.15 s |
| 稳态跟踪误差 | RMS 1.58°，最大 2.70° |
| ID 切换 | 0 次 |
| 卡尔曼收敛后速度误差 | 1 px（600 px/s 目标） |

实时链路（外接相机 1280×720，`run_camera.py`）：

| 指标 | 数值 |
|---|---|
| 帧率 | **30.0 fps** |
| 单帧处理耗时 | 11.1 ms（p95 16.5 ms），33 ms 预算内余量充足 |

A 题几何（虚拟云台，`test_mission.py`）：

| 任务 | 落点误差 | 几何指标 |
|---|---|---|
| 四点打靶 | 0.32 mm | 3.19 s 完成（限 5 s） |
| 正弦 A=30 T=1.5 | 2.68 mm | 幅值 29.78 mm |
| 正弦 A=30 T=1.0（最严苛） | 3.12 mm | 幅值 29.69 mm |
| 画圆 R=80 | 1.53 mm | R=79.92，闭合 2.08 mm |

标定相关（合成数据）：

| 项 | 数值 |
|---|---|
| 靶纸四角检测误差 | 1.95~2.33 px |
| 激光光斑质心误差 | 0.38 px ≈ 0.17 mm |
| 网格补偿 | 1.36 mm → 0.53 mm（降 61%） |

> 仿真数字只说明链路正确。真机精度还得加激光同轴偏差（≤3 mm）和网格残差，
> 所以**标定不能省**，否则会顶到 5 mm 判定线。

## 给下位机发数据

两条链路，别混：

### `$V`：跟踪（50 Hz，相对偏差，闭环）

```
$V,seq,state,id,cls,color,u,v,ex_cdeg,ey_cdeg,yaw_cdeg,pitch_cdeg,conf,age,flags*XX
$V,1243,4,7,red_obj,RED,247,358,-235,108,-4512,7368,940,4,1*7B
```

| 字段 | 含义 | 怎么用 |
|---|---|---|
| `ex_cdeg` / `ey_cdeg` | 目标相对光轴的角度偏差，0.01° | **位置环**直接拿它做 PID |
| `yaw_cdeg` / `pitch_cdeg` | 视觉算好的角速度指令，0.01°/s | **速度环**或小车差速 |
| `u,v` | 瞄准点像素（已做延迟补偿） | 调试、画图、复核 |
| `conf` | 置信度，**千分比**（940 = 94%） | 小于 500 建议不动 |
| `age` | 目标丢失时长 ms | 判断是否在滑行预测 |
| `state` / `flags` | 0 搜索 … 4 锁定；bit0=可执行 | 只有 `flags&1` 才动 |

### `$G`：打靶/绘图（100 Hz，绝对角度，开环）

```
$G,seq,mode,yaw_cdeg,pitch_cdeg,laser,flags*XX
$G,1024,2,-1830,450,1,1*64
```

`mode` 1=打靶 2=正弦 3=画圆 4=回中；`laser` 直接驱动激光；
100 ms 无有效帧必须**停转 + 关激光**（激光常亮是判负项）。
完整约定见 `docs\视觉-下位机对接.md` 第 8 节。

没接硬件也能先看帧长什么样：

```powershell
run.cmd scripts\run_camera.py --serial-echo                     # 打印 $V
run.cmd scripts\run_mission.py --mode target --record           # 打印 $G 样例
```

接线（USB-TTL，3.3V TTL 电平）：`TX→RX`、`RX→TX`、`GND↔GND`，**不要接 5V**，115200 8N1。
MCU 侧解析示例见 `firmware/protocol_parser.c`。

## ESP32-S3 中转（WiFi 无线下发）

摄像头接电脑，电脑做视觉，控制帧经 **WiFi** 发给 ESP32-S3，再由它转成 **UART** 给 STM32F407：

```
摄像头 → 电脑(视觉) ──WiFi/UDP──> ESP32-S3 ──UART2──> STM32F407
                    <──$S 回传──
```

固件在 `firmware/esp32s3_bridge/`（标准 ESP-IDF 工程），接线和联调细节见
[docs/ESP32S3-中转接线.md](docs/ESP32S3-中转接线.md)。

```powershell
# 电脑连上 ESP32 的热点 CAR-VISION / 12345678（IP 192.168.4.1）
run.cmd scripts\run_camera.py --net 192.168.4.1                 # $V 50 Hz
run.cmd scripts\run_mission.py --mode target --net 192.168.4.1  # $G 100 Hz
```

| 端口 | 方向 | 内容 |
|---|---|---|
| 5001 | 电脑 → 板 | `$V` |
| 5002 | 电脑 → 板 | `$G` |
| 5003 | 板 → 电脑 | `$S` |

**没有硬件也能测**：`run.cmd scripts\mock_esp32.py` 是软件模拟板，
再跑 `run_mission.py --mode target --net 127.0.0.1` 即可端到端验证。

> 为什么摄像头不接 ESP32：这块板子的 USB1/USB2 只有供电没有数据线，
> 且 ESP32-S3 的 USB 主机不支持等时传输，多数 UVC 摄像头本来也跑不起来。
> 走中转只传控制帧，数据量 4.5 kB/s，比传视频稳得多。

> ⚠️ 串口线要接 **UART2（丝印 18/19）**，不要接 UART0（36/37）——
> 板载 CH340 就挂在 UART0 上，两边 TX 会对着打。

## 换成 YOLO

```json
{ "detector": { "backend": "yolo", "model": "yolo26n-seg.pt", "imgsz": 416 } }
```

`pip install ultralytics` 后即可；颜色判定仍走 LAB 复核（`YoloDetector` 已接好）。

## 香橙派到货后

现在：PC + 外接 USB 摄像头，`run.cmd`。

香橙派 4 Pro 到货后：

```bash
# 1) 装系统级 OpenCV（PyPI 没有 aarch64 的 opencv-python wheel，pip 会失败）
sudo apt update && sudo apt install -y python3-opencv python3-numpy python3-serial python3-pil

# 2) 串口权限（拔插后生效）
sudo usermod -aG dialout $USER

# 3) 跑（run.sh 会自动挑可用的解释器）
./run.sh scripts/run_camera.py --serial /dev/ttyUSB0
```

要改的只有：`camera.index`（USB 相机一般是 0）、`camera.backend`（Linux 走 V4L2，
填 `"auto"` 即可）、`serial.port`、重新标一次颜色阈值和曝光。
RK3399 比笔记本慢 3~5 倍，720P 大概率到不了 30 fps，建议先按 640×480 调。

## 已知的坑

| 现象 | 原因 | 处理 |
|---|---|---|
| `python` 打不开/弹应用商店 | PATH 指向 Microsoft Store 占位程序 | 一律用 `run.cmd` |
| 外接相机只有 10 fps | DSHOW 按 YUY2 协商带宽不够 | `camera.backend` 改成 `"msmf"` |
| 画面上下颠倒 | 摄像头倒装 | `camera.flip` 改 `"hv"` |
| 颜色时判得出时判不出 | 自动曝光在漂 | `tune_exposure.py` 锁曝光 |
| 靶纸 1.5 m 外检不出 | 面积阈值 3% 而真实只占 2.9%，且胶布采样用了固定像素 | 已按赛规修正：`min_area_ratio` 0.008、采样带按 10 mm 胶布换算 |
| 平板/窗框被当成靶纸 | 只判了"里面有亮外面黑" | 加了 A4 长宽比硬约束（0.686 / 1.458，容差 18%） |
| `imshow` 报错/没窗口 | 加载到了 `.pydeps` 里的 headless OpenCV | 新脚本必须**先 `import cv2`**，再 `sys.path.insert(.pydeps)` |
| 摄像头打不开 | 被微信/腾讯会议/浏览器占用 | 关掉占用程序再试 |