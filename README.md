# 校赛 A 题视觉：靶纸黑框识别 + 激光标绘

**赛场上视觉只干一件事：在 1.5 m 外认出 A4 靶纸的四条黑胶布边框，定出 P1~P4 和纸面坐标系。**
剩下的打靶、画正弦、画圆，都是在这套坐标上算角度、按时间播出去。

颜色识别、YOLO 这些赛场用不到，放在文末备份，别在赛场上浪费时间调它们。

---

## 零、参数调试（先看这里）

全部参数只有一个文件：**`config/default.json`**，改完存盘，重跑脚本即可，不用改代码。

### 0.1 调参顺序（别跳步）

```
① 画面对不对  →  ② 黑框检得出  →  ③ 角点稳不稳  →  ④ 打靶落点准不准  →  ⑤ 图形画得直不直
   曝光/帧率        面积/灰度阈值      长宽比/尺寸         激光同轴/网格         前馈/预跑
```

前面的没搞定就别往后调：曝光不对，后面所有阈值都是在给一团糊图调参。

### 0.2 症状 → 改哪个参数

| 症状 | 改什么 | 怎么改 | 副作用 |
|---|---|---|---|
| 画面过曝、纸面一片白 | `camera.exposure` | `tune_exposure.py` 扫到推荐值，再 `--apply -9 --save` | 太暗会丢胶布 |
| 画面发灰、对比度低 | 先改环境（避开窗/灯），再锁曝光 | 别靠调阈值硬扛 | — |
| **完全检不出黑框** | `paper.dark_thresh` | 默认 80，**±20 试**；先确认纸在画面里且不过曝 | 太小→胶布断裂，太大→整片背景变黑 |
| 远处检不出 | `paper.min_area_ratio` | 0.008 → 0.005 | 太小会把远处杂物当纸 |
| 平板/窗框被当成靶纸 | `paper.aspect_tol` | 0.18 → 0.10 | 斜看时容易漏检 |
| 检出了但角点飘、`reproj` 大 | `paper.dark_thresh` 收紧；`paper.close_kernel` 7 → 9 | 让胶布更"实" | 核太大角点会被磨圆 |
| 纸面亮度不够被判否 | `paper.paper_min_brightness` | 110 → 90 | 暗环境下误检变多 |
| 打靶落点系统性偏移 | 先标定 `calibrate.py laser`，再 `grid` | 别用参数补，补不回来 | — |
| 正弦幅值偏小 | `--lead` 0.05 → 0.07 | 补链路延时 | 太大会过冲 |
| 圆首尾不闭合 | `--lead-in` 0.35 → 0.5 | 让云台先匀速 | 起步变慢 |

### 0.3 常用参数速查

| 参数 | 默认 | 说明 |
|---|---|---|
| `paper.dark_thresh` | `80` | **最常用**。黑框二值化阈值，光照一变就先动它 |
| `paper.min_contrast` | `25` | 纸面与胶布的灰度差下限，误检就调大 |
| `paper.min_area_ratio` | `0.008` | 纸面最小占屏比（1.5 m 处实测 3.1%） |
| `paper.max_area_ratio` | `0.90` | 几乎糊满画面时判否 |
| `paper.aspect_tol` | `0.18` | A4 长宽比容差（内框 0.686 / 横放 1.458） |
| `paper.close_kernel` | `7` | 把断开的胶布接成闭环 |
| `camera.exposure` | `-9` | 锁定曝光，**必须锁** |
| `camera.backend` | `"msmf"` | 外接相机 720P 只有 MSMF 能给 30 fps |
| `camera.flip` | `"hv"` | 倒装摄像头转 180° |
| `--dwell` / `--travel` | 0.25 / 0.35 s | 打靶停留 / 点到点移动（停留须 ≥0.2 且 <0.5 s） |
| `--lead` / `--lead-in` | 0.05 / 0.35 s | 时间前馈 / 绘图前预跑 |
| `--rate` | 100 Hz | `$G` 下发频率 |

### 0.4 改完必须验证

```powershell
.\run.cmd scripts\test_paper.py            # 黑框识别 4 个场景，全过才算改对
.\run.cmd scripts\test_mission.py          # 打靶/正弦/画的落点精度 11 项
.\run.cmd scripts\test_auto.py             # 自动标定锁定逻辑 5 项（不接摄像头）
.\run.cmd scripts\run_camera.py --paper    # 肉眼确认绿框贴住胶布内沿
```

> 改参数只信**实测**：`reproj_mm` 越小越好，落点误差对照 5 mm 判定线。
> 别凭"看起来还行"就上赛场。

### 0.5 调参命令清单

**看 / 改配置**（不用手编 JSON，改完自动按原类型解析，写回前会校验键名）

```powershell
.\run.cmd scripts\config_set.py --list                     # 列出所有键 + 当前值 + 类型
.\run.cmd scripts\config_set.py --get paper                # 看一整段
.\run.cmd scripts\config_set.py --get paper.dark_thresh    # 看一个键
.\run.cmd scripts\config_set.py paper.dark_thresh 70       # 改一个键
.\run.cmd scripts\config_set.py paper.aspect_tol 0.22
.\run.cmd scripts\config_set.py camera.flip hv
```

**曝光**（第一步永远先做这个）

```powershell
.\run.cmd scripts\tune_exposure.py                     # 扫 11 档，给推荐值
.\run.cmd scripts\tune_exposure.py --live              # 滑条实时调
.\run.cmd scripts\tune_exposure.py --apply -8 --save   # 锁定并写回配置
.\run.cmd scripts\check_controls.py                    # 相机不认手动曝光时诊断
```

**黑框阈值**（改完必须验证）

```powershell
.\run.cmd scripts\run_camera.py --paper    # 实时看绿框贴没贴住
.\run.cmd scripts\test_paper.py            # 4 个场景回归，全过才算改对
```

**打靶 / 绘图**（命令行参数直接覆盖配置，不写盘，适合赛前试）

```powershell
.\run.cmd scripts\run_mission.py --mode target --dwell 0.3 --travel 0.4 --sim
.\run.cmd scripts\run_mission.py --mode sine --amplitude 30 --period 1.0 --sim
.\run.cmd scripts\run_mission.py --mode circle --radius 80 --circle-period 8 --sim
.\run.cmd scripts\run_mission.py --mode circle --lead 0.07 --lead-in 0.5 --sim
.\run.cmd scripts\test_mission.py                       # 11 项精度回归
```

**标定**（不在调参范围，但落点系统性偏就先查这里）

```powershell
.\run.cmd scripts\calibrate.py check                      # 看当前标定状态
.\run.cmd scripts\calibrate.py laser                      # 激光同轴偏差
.\run.cmd scripts\calibrate.py grid --csv calib\grid.csv --save
```

---

## 一、赛题要点（写代码的唯一依据）

| 项 | 规则 |
|---|---|
| 靶纸 | A4 紫外纸 **210×297 mm**，四周 **10 mm 黑胶布** |
| 相机距离 | **1.5 m** |
| 四个角点 | P1~P4 = 黑框**内角**，打靶目标 |
| 打靶 | 四点顺序 P1→P2→P3→P4，总时长 **≤5 s**，每点偏差 **≤10 mm** 且保持 **≥0.2 s**，不得拖线，激光单点常亮 **≤0.5 s** |
| 正弦 | 幅值 A=**10~30 mm**，周期 T=**1~2 s**，画 **2 个周期**，总时长 **≤30 s** |
| 画圆 | 半径 R=**30~80 mm**，**≤50 s**，首尾闭合、从起点出发回到起点，半径/闭合误差 **≤5 mm** |

> 黑胶布在灯下不是"纯黑"，HSV 阈值会飘，**所以不用颜色检测**。
> 走灰度：二值化找"暗色闭环"，再用 A4 长宽比 + "内亮外暗" 两条硬约束确认。

---

## 二、三步跑起来

```powershell
# 1) 看黑框识别（窗口里应该有绿框套住纸、四角标 P1~P4）
.\run.cmd scripts\run_camera.py --paper

# 2) 四点打靶（先用虚拟云台验精度，不接硬件）
.\run.cmd scripts\run_mission.py --mode target --sim

# 3) 接真下位机
.\run.cmd scripts\run_mission.py --mode target --detect --serial COM3
```

跑之前确认摄像头对的是外接那台（配置里已经是 `index: 1`），并且画面**不过曝**。

---

## 三、黑框识别（核心功能）

### 3.1 判据

| 约束 | 值 | 作用 |
|---|---|---|
| 暗色闭环 | `paper.dark_thresh = 80` | 二值化找黑胶布 |
| 面积占比 | `0.008 ~ 0.90` | 1.5 m 处实测只占 **3.1%**，阈值不能按"看起来很大"设 |
| 长宽比 | 内框 **190:277 ≈ 0.686**（横放 1.458），容差 **18%** | 平板、窗框、桌面都会被拒 |
| 内亮外暗 | 纸面 ≥ `110`，且 纸面−胶布 ≥ `25` | 胶布采样按 **10 mm 实际宽度**换算，不是固定像素 |
| 重投影 | 报 `reproj_mm` | 越小越可信，> 3 mm 说明角点没抓准 |

两个容易踩的坑（都已在代码里修正）：

1. **面积阈值**：1.5 m 处 A4 内框只占画面 2.9~3.1%，早期设成 3% 会临界丢检。
2. **胶布采样带宽**：10 mm 胶布在 1.5 m 处只有 **7 像素**厚。用固定的 17/31 像素核会把**背景**当成胶布量——同一个场景，白墙背景测出来对比度 21（判不过），按物理宽度换算后是 208。

### 3.2 验收

```powershell
.\run.cmd scripts\test_paper.py
```

四个场景，必须全过：

| 场景 | 期望 | 实测 |
|---|---|---|
| A 近景大靶纸 | 检出，角点误差 < 6 px | 2.43 px，占屏 25% |
| B **1.5 m 真实尺度** | 检出 | 2.42 px，占屏 3.1% |
| C **1.5 m + 明亮背景** | 检出 | 2.42 px（旧算法此场景失败） |
| D 16:9 白底黑框 | **拒绝** | 长宽比 1.91，判"不像 A4" |

> A/B/C 是合成靶纸（严格按 210×297 mm、10 mm 胶布画的），实拍请现场再确认一次：
> 窗口里绿框要贴住胶布内沿，`reproj` 越小越好。

### 3.3 现场调参

只有一个参数需要动：`config/default.json` 里的 `paper.dark_thresh`。

- 检不出来 → 先看是不是过曝（`tune_exposure.py`），再 ±20 试 `dark_thresh`
- 误检桌面/窗框 → 调大 `paper.min_contrast` 或调小 `aspect_tol`
- 斜看角度大导致漏检 → `aspect_tol` 放到 0.25

---

## 四、打靶 / 画正弦 / 画圆

走**绝对角度开环播放**（`$G` 帧，100 Hz）。不闭环的原因很直接：正弦 T=1~2 s 是 0.5~1 Hz 的运动，视觉只有 30 fps，闭环必然滞后；仿真里 30 ms 滞后就让 A=30 mm 的正弦偏 4.8 mm，而判定线是 5 mm。

```powershell
.\run.cmd scripts\run_mission.py --mode target --sim           # 四点打靶
.\run.cmd scripts\run_mission.py --mode sine --amplitude 30 --period 1.5 --sim
.\run.cmd scripts\run_mission.py --mode circle --radius 80 --sim
.\run.cmd scripts\run_mission.py --mode target --detect        # 摄像头现场找纸 + 预览
.\run.cmd scripts\run_mission.py --mode circle --serial COM3   # 接真下位机
```

| 参数 | 默认 | 规则 |
|---|---|---|
| `--dwell` | 0.25 s | 每点保持 ≥0.2 s 且 <0.5 s |
| `--travel` | 0.35 s | 点到点移动时间 |
| `--amplitude` | 20 mm | 10~30 mm |
| `--period` | 1.5 s | 1~2 s |
| `--radius` | 50 mm | 30~80 mm |
| `--circle-period` | 8 s | 上限 50 s |
| `--lead` | 0.05 s | 时间前馈，补链路延时 |
| `--lead-in` | 0.35 s | 绘图前激光关闭的预跑段 |

三处时序补偿（不做就会画歪，已在代码里实现）：

| 补偿 | 不做的后果 |
|---|---|
| 预跑段 0.35 s（激光关） | 起步追不上初速度，起点歪 3.5 mm，圆画不闭合 |
| 到位等 0.12 s 再点激光 | 指令到位≠物理停稳，光斑从几毫米外滑进判定圈 |
| 时间前馈 50 ms | 20 ms 延时在 A=30 mm 正弦上就是 1.2 mm |

**验收**：

```powershell
.\run.cmd scripts\test_mission.py     # 11 项：帧格式 / 几何 / 可行性 / 落点精度
```

---

## 五、标定（精度全靠这一步）

顺序不能反，详见 `..\视觉学习资料\精度与标定检查单.md`：

```powershell
.\run.cmd scripts\measure_fov.py --dist 1500 --save              # ⓪ 实测视场角（先做这个）
.\run.cmd scripts\calibrate.py intrinsics --images calib\chess   # ① 相机内参（棋盘格）
.\run.cmd scripts\calibrate.py laser                             # ② 激光同轴偏差
.\run.cmd scripts\calibrate.py grid --demo                       # ③ 网格补偿（先看效果）
.\run.cmd scripts\calibrate.py grid --csv calib\grid.csv --save  #    用实测数据生成
.\run.cmd scripts\calibrate.py check                             # 查看当前标定状态
```

> **⓪ 视场角必须实测**：纸面坐标→云台角度全靠它换算。这颗镜头实测 **92.6°**，
> 而默认值写的是 62°——用错会让角度算小 1.5 倍，打靶整体偏出去且越靠边越偏。
> 方法是把纸放正、量准距离（如 1.5 m），程序用 A4 内框像素宽度反推焦距和视场角。

产物写到 `config/calib.json`，`PaperTargeter` 启动自动加载，**标定完不用改代码**。
`--demo` 只演示算法不写盘，避免假系数污染现场数据。

---

## 六、给下位机发数据

**打靶/绘图只用 `$G`**（绝对角度，100 Hz）：

```
$G,seq,mode,yaw_cdeg,pitch_cdeg,laser,flags*XX
$G,1024,2,-1830,450,1,1*64
```

| 字段 | 含义 |
|---|---|
| `mode` | 1=四点打靶 2=正弦 3=画圆 4=回中 |
| `yaw_cdeg`/`pitch_cdeg` | **绝对角度**，0.01°，相对标定零点 |
| `laser` | 0=灭 1=亮，直接驱动激光 |
| `flags` | bit0=本帧有效 |

下位机必须做四件事：位置环（≤5 ms）、激光开关、**100 ms 无有效帧就停转+关激光**（激光常亮是判负项）、失步检测。

没接硬件也能看帧：

```powershell
.\run.cmd scripts\run_mission.py --mode target --record
```

下位机的参考解析代码在 `firmware\protocol_parser.c` + `.h`（`$V` 和 `$G` 都支持，
`firmware\test_protocol.c` 自测 25 项），直接搬进 F407 工程即可。
串口先自测一遍（TX-RX 短接）：

```powershell
.\run.cmd scripts\test_serial.py --port COM8 --loopback     # 期望：✓ 回环一致
.\run.cmd scripts\test_serial.py --port loop:// --loopback  # 没硬件时的干跑
```

接上 F407 后，它会每 100 ms 回一帧 `$S`，里面带 `rx_ok` / `last_g_seq`，
所以"它到底解析成功没有"不用调试器也能看出来：

```powershell
.\run.cmd scripts\test_serial.py --port COM8
#   ✓ 一帧不丢：它解析到的最后一帧，正是我最后发出去的那一帧（seq=299）
```

云台上电后，先手动打一个固定角度验方向和激光，比直接跑整条轨迹安全：

```powershell
.\run.cmd scripts\jog.py --serial COM8 --yaw 3 --pitch 3       # 点亮，看光斑落哪
.\run.cmd scripts\jog.py --serial COM8 --yaw 3 --no-laser      # 只验方向
.\run.cmd scripts\jog.py --serial COM8 --square 4              # 四个角走一圈
```

正负方向取决于云台装配，**第一次给 2~3° 这种小角度**。

### 6.1 比赛当天：一条命令跑完（`--auto`）

规则允许**上电后一次性标定 ≤60 s 且不计入测试时间**，所以把找纸放在计时之前做：

```bash
./run.sh scripts/run_mission.py --auto --mode target --serial /dev/ttyUSB0
```

程序会：找纸（连续 5 帧角点不动才锁定）→ 屏幕显示"标定完成 ✓ 倒计时 3" →
打印 `===== 开始（裁判从这里计时）=====` → 100 Hz 播放。**全程不用按键。**

| 参数 | 默认 | 说明 |
|---|---|---|
| `--calib-timeout` | 60 | 标定最多等几秒（规则上限 60） |
| `--calib-confirm` | 5 | 连续多少帧角点几乎不动才算锁定 |
| `--delay` | `--auto` 时 3 | 开始前倒计时；裁判从复位掐表就给 0 |
| `--wait-key` | 关 | 等车上 4×4 键盘发来的 `$K`（模式+A/T/R），**赛题要求按键切换时用这个** |
| `--key-timeout` | 0 | 等按键最多几秒，0 = 一直等 |

按键选模式的写法（键盘在下位机，经同一条串口回传 `$K`）：

```bash
./run.sh scripts/run_mission.py --auto --wait-key --serial /dev/ttyUSB0
```

屏幕就是键盘的显示屏：操作员按一位、屏幕上跟一位。按键布局和 `$K` 帧格式见
`docs\视觉-下位机对接.md` §5.5。

完整操作步骤见 `docs\比赛当天流程.md`。

完整约定见 `docs\视觉-下位机对接.md` 第 3 节（`$G` 帧）。

---

## 七、摄像头

**只用外接那台，笔记本内置不用了。** 所有脚本（含 `run_mission.py`）都从配置读编号，
没有任何脚本再把 `0` 当默认值写死。

| 项 | 值 | 原因 |
|---|---|---|
| `camera.index` | `1` | 外接 HD Webcam；`0` 是笔记本内置（现在不用） |
| `camera.backend` | `"msmf"` | 同一台相机 DSHOW 跑 720P 只有 **10 fps**，MSMF 有 **30 fps** |
| `camera.width/height` | `1280×720` | 1.5 m 处 1 px ≈ 1.4 mm；640×480 只有 2.8 mm |
| `camera.flip` | `"hv"` | 倒装转 180°；正装改 `false` |
| `camera.exposure` | `-9`，锁定 | 必须锁，否则白纸一进画面阈值就漂 |

```powershell
.\run.cmd scripts\tune_exposure.py              # 过曝先锁曝光，别先调别的
.\run.cmd scripts\check_camera.py --max 3       # 换了 USB 口后编号变了，用它重新确认
```

**编号漂了怎么办**：拔插 USB 后编号可能变（内置=0、外接=1 是当前状态）。
跑 `check_camera.py --max 3`，看哪台支持 1920×1080——那就是外接的，然后把编号写进配置：

```powershell
.\run.cmd scripts\config_set.py camera.index 1
```

> 打开时如果实际分辨率和配置不符，程序会直接打印
> `⚠ 摄像头实际分辨率 … ≠ 配置 …`，说明开错设备了，别忽略这行。

---

## 八、香橙派上位机（车要动时）

电脑跑通之后，把这套搬到香橙派上，车才能边跑边画。**完整步骤见
[`docs/香橙派上机清单.md`](docs/香橙派上机清单.md)**，这里只列最容易踩的三个坑：

| 坑 | 现象 | 处理 |
|---|---|---|
| **摄像头编号变了** | 打不开摄像头 | Linux 上 USB 相机是 `/dev/video0` → `config_set.py camera.index 0`。填错也会自动扫描并提示 |
| **曝光值不能照搬** | 画面全黑或死白 | Windows 的 `-9` 是 log2 写法，V4L2 用绝对值，必须 `tune_exposure.py` 重标 |
| **PyPI 装不了 OpenCV** | `pip install opencv-python` 失败 | aarch64 没有 wheel，`setup_env.sh` 会自动改用 `apt install python3-opencv` |

推送工程（自动排除 210 MB 的 `.venv`）：

```powershell
.\push_to_pi.cmd -PiAddr 172.21.90.20 -DryRun   # 先只打包看大小
.\push_to_pi.cmd -PiAddr 172.21.90.20           # 真传，会提示输入派的开机密码
```

> PowerShell **必须加 `.\`**，否则报 `CommandNotFoundException`。
> 不想加就把目录加进 PATH，或者用 `cmd /c push_to_pi.cmd ...`。

到派上：

```bash
./setup_env.sh
./run.sh scripts/config_set.py camera.index 0
./run.sh scripts/tune_exposure.py
./run.sh scripts/run_camera.py --paper
```

**性能预期**：Orange Pi 4 Pro 是全志 A733 平台（内核 `sun60i`），Ubuntu 22.04 / aarch64。
**实测 1280×720 MJPG + 黑框检测满 30 fps**（锁定曝光 122），不用降分辨率。

帧率上不去，按这三条查（都是我们实际踩过的）：

| 原因 | 现象 | 处理 |
|---|---|---|
| 没设 FOURCC | 协商成 YUYV，720P 只有 10 fps | `config_set.py camera.fourcc MJPG` |
| `BUFFERSIZE=1` | **正好砍半**到 15 fps | Linux 下程序已自动用 ≥2 |
| 曝光 > 330（33 ms） | 帧率随时长线性下降 | 曝光别超过 1/30 s |

---

## 九、目录

```
vision/
  paper.py         A4 黑框检测 → 纸面毫米坐标标定   ← 赛场核心
  targeting.py     纸面 ↔ 云台角度 ↔ 激光落点
  trajectory.py    打靶/正弦/圆的航点生成
  mission.py       航点 → 角度序列，编译/校验/100 Hz 播放
  gcode.py         `$G` 帧 + 虚拟云台
  calib.py         内参 / 激光同轴偏差 / 网格补偿
  laser.py         激光光斑检测
  preview.py       实时预览窗口
  config.py        全部参数
  ---- 以下赛场用不到 ----
  color.py / detector.py / tracker.py / stability.py / control.py / kalman.py / pipeline.py
scripts/           自检、仿真、摄像头、标定、任务
config/            default.json（参数）、calib.json（标定产物）
out/               指标、曲线、样张
```

---

## 十、实测指标

黑框识别（`test_paper.py`，合成靶纸）：

| 项 | 数值 |
|---|---|
| 1.5 m 角点误差 | **2.42 px**（≈3.4 mm） |
| 1.5 m 占屏比 | 3.1% |
| 坐标往返误差 | 0.000 mm |
| 误检防护 | 16:9 矩形被长宽比约束拒绝 |

打靶/绘图（`test_mission.py`，虚拟云台含延时+量化+滞后）：

| 任务 | 落点误差 | 几何指标 |
|---|---|---|
| 四点打靶 | **0.32 mm** | 3.19 s 完成（限 5 s），4 段停留各 0.25 s |
| 正弦 A=30 T=1.5 | **2.68 mm** | 幅值 29.78 mm |
| 正弦 A=30 T=1.0 | **3.12 mm** | 幅值 29.69 mm |
| 画圆 R=80 | **1.53 mm** | R=79.92，闭合 2.08 mm |

实时性：电脑上外接相机 1280×720 **30 fps**，黑框检测单帧 **8.5 ms**（p95 9.3 ms）。

**香橙派 4 Pro 实测**（Ubuntu 22.04 / aarch64，MJPG，锁定曝光 122）：

| 项 | 数值 |
|---|---|
| 采集 | 1280×720 **30.0 fps** |
| 黑框模式整链 | **30 fps**（287 帧 / 10 s，含检测+叠加） |
| `test_paper.py` | 4/4，角点误差 **0.47 px**（亚像素细化后；细化前 2.42 px） |
| `test_mission.py` | 11/11 |
| `test_auto.py` | 5/5 |
| `--auto` 全流程 | 标定 **1.6 s**（连续 5 帧稳定）、倒计时、播放 344 帧 / 3.44 s / 迟到 0 |
| 角点抖动（静止 60 帧） | 细化前 σ 0.3~0.5 px / 跳变 1~2 px → 细化后 **σ 0.06~0.17 px / 跳变 0.50 px**（≈1.2 mm） |
| 亚像素细化的开销 | 帧率无变化（开了也是 23.8 fps，检测每帧都跑） |
| 1920×1080（试过，不用） | 相机能出 30.3 fps 但端到端只有 **20.1 fps**（瓶颈是 CPU），精度也没测出收益 |

自检 `selftest.py` **8/8**。

> 以上是**只含算法和链路**的误差。真机还要加激光同轴偏差（≤3 mm）和网格残差，
> 所以标定不能省，否则会顶到 5 mm 判定线。

---

## 十一、常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 窗口里没有绿框 | 纸不在画面里 / 过曝 / 太远 | 先跑 `scripts\diagnose_paper.py` 看诊断，再 ±20 调 `dark_thresh` |
| 绿框套到了平板、窗框 | 只靠"内亮外暗"会误判 | 已加长宽比约束；仍误检就调小 `aspect_tol` |
| 角点轻微跳动 | 传感器噪声 + MJPG 压缩 + 二值化阈值翻跳，**正常** | `scripts\diagnose_paper.py --frames 60` 量一下，σ<1 px、帧间跳变<2 px 就不用管 |
| 外接相机只有 10 fps | DSHOW 按 YUY2 协商 | `camera.backend` 改 `"msmf"` |
| 画面上下颠倒 | 摄像头倒装 | `camera.flip` 改 `"hv"` |
| `python` 打不开 | PATH 是 Microsoft Store 占位程序 | 一律用 `run.cmd` |

---

## 十二、备用功能（赛题用不到）

万一赛题临时改成"追踪彩色目标"，这里还能用（颜色阈值直接在 `config\default.json`
的 `detect.colors` 里改，没有专门的调参工具了）：

```powershell
.\run.cmd scripts\run_camera.py                 # 实时跟踪 + 预览
.\run.cmd scripts\run_camera.py --color RED     # 只跟指定颜色
.\run.cmd scripts\selftest.py                   # 8 项自检
.\run.cmd scripts\run_sim.py                    # 纯仿真闭环，出视频和指标
```

串口走 `$V` 帧（50 Hz，相对偏差），格式见 `docs\视觉-下位机对接.md` 第 4 节。
换 YOLO：`{"detector": {"backend": "yolo", "model": "yolo26n-seg.pt"}}`，需 `pip install ultralytics`。

---

## 十三、环境

`.venv`（Python 3.14 + opencv 5.1 GUI + numpy + pyserial + pillow）已配好，全部命令用 `run.cmd`。
重建环境跑 `setup_env.cmd`。VSCode 打开本文件夹后按 F5 选配置即可，
调试配置 11 个、任务 9 个（`Ctrl+Shift+B` 默认跑自检）。
