# ESP32-S3 上位机（视觉）

香橙派烧了之后换的方案：用 ESP32-S3 当上位机，跑视觉 + 发 `$G` 给 F407。

**当前进度：阶段 1 完成** —— 只验链路，不接摄像头。

---

## 现在这个固件干什么

上电后每 8 秒重复一次：

```
云台走一个 ±5° 的方形：左下 → 右下 → 右上 → 左上
每个角停 0.25 s 并点亮激光，移动途中激光灭
```

跑通了说明「ESP32-S3 → 100 Hz `$G` → F407 → 云台」整条路是通的，后面再往里塞视觉。

同时它也在收上行的 `$S`（下位机状态）和 `$K`（按键），每秒打一次日志：

```
I (12345) vision: 发 300 帧(错 0) | 收 36 行: $S 36, $K 0, 校验错 0 | 下位机实测 yaw 0.12° pitch -0.03° flags 0x21
```

---

## 接线

| ESP32-S3 | F407 |
|---|---|
| GPIO17 (TX) | USART RX |
| GPIO18 (RX) | USART TX |
| GND | GND |

**GND 必须接**，否则收不到任何东西。电平两边都是 3.3 V，直连。

波特率 115200 8N1，引脚在 `main/uart_link.h` 里改。

---

## 构建

```bat
cd esp32

build.cmd set-target esp32s3     REM 只有第一次需要
build.cmd build
```

烧录（板子插上后看是 COM 几）：

```bat
build.cmd -p COM8 flash monitor
```

### 两个坑（已经在 build.cmd 里绕过去了）

1. **ESP-IDF 的 `.bat` 是 LF 换行**，CMD 只认 CRLF，直接 `call export.bat` 会报
   `cannot find the batch label specified`。
   → `tools/idf_env.py` 用 Python 直接配环境变量再调 `idf.py`。

2. **xtensa 工具链不认非 ASCII 路径**，工程放中文目录下会报
   `cannot read spec file '.../\x0a/...'`。
   → 所以这个工程所在的目录**必须全英文**（当初从 `视觉学习` 改名成 `vision` 就是为这个）。

### 换机器要改的

`build.cmd` 里的 `PY`（IDF 的 venv python）和 `tools/idf_env.py` 顶部的
`IDF_PATH` / `TOOLS_PATH` / `PYTHON_ENV` 三行。

---

## 代码结构

```
esp32/
├─ CMakeLists.txt
├─ sdkconfig.defaults        目标 esp32s3、8 MB flash、1 kHz tick
├─ build.cmd                 构建入口（见上面两个坑）
├─ tools/idf_env.py          绕开 export.bat 的启动器
└─ main/
   ├─ main.c                 主循环：按 100 Hz 播放轨迹、每秒打日志
   ├─ track.c/.h             轨迹编译（现在是方形，将来换成视觉算的真实角度）
   └─ uart_link.c/.h         `$G` 发送 + `$S`/`$K` 接收解析
```

---

## 路线图

| 阶段 | 内容 | 状态 |
|---|---|---|
| 1 | 链路：100 Hz `$G`、`$S`/`$K` 收发 | ✅ 完成 |
| 2 | 摄像头：esp32-camera + PSRAM，出图、曝光锁定 | 待做 |
| 3 | 视觉：找黑框纸 → 四角 → 单应 → 目标角 | 待做 |
| 4 | 轨迹：正弦 / 圆 / 四点，替换 `track_build_square()` | 待做 |
| 5 | 整机联调：键盘选模式、`--auto` 式流程 | 待做 |

阶段 3 是**最大的风险点**：PC 上的 OpenCV 版本角点误差 0.47 px（≈1.1 mm），
用 C 在 ESP32-S3 上重写能不能保住这个精度，需要先验证。

**验证办法**：把 ESP32 拍到的图存下来，用 PC 上的 Python 版本跑一遍作为基准，
再用 C 版本跑同一批图对比角点坐标——这样算法调试不用反复烧板子。