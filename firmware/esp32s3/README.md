# firmware/esp32s3 — USB HID 桥

对应设计：[`docs/04-硬件与ESP32方案.md`](../../docs/04-硬件与ESP32方案.md)、[`docs/03-总体架构.md`](../../docs/03-总体架构.md)。

ESP32-S3 通过 WiFi 接收 PC 指令，用 TinyUSB 伪装成 **键盘 + 绝对坐标鼠标**，向 Windows/微信注入真实 HID 事件。PC 端不调用任何本地输入 API。

```
agent-pc ──TCP 3232──▶ ESP32-S3 ──USB HID──▶ Windows ──▶ 微信
   │                        │
   └── 只发「移动/点击/按键」 └── 断链 2s 内释放所有按键
```

## 1. 为什么鼠标是绝对坐标

Windows 对**相对** HID 鼠标默认应用「提高指针精确度」（指针加速）：发送 `dx=200` 不保证指针移动 200px，且随速度变化。OCR 定位后点某条消息时，这会直接导致点错。

本工程用绝对 HID：`X/Y` 逻辑范围 `0..32767` 映射到虚拟桌面。PC 在连接后下发：

```json
{"cmd":"screen","x":0,"y":0,"w":2560,"h":1440}
```

固件据此把屏幕像素换算成绝对坐标，无加速、可复现。多屏时 `x/y` 可为负，`w/h` 为整个虚拟桌面尺寸。

## 2. 硬件与引脚

| 项目 | 要求 |
|---|---|
| 芯片 | ESP32-S3（带原生 USB-OTG，GPIO19=D-、GPIO20=D+） |
| USB | 直连 PC 的 USB 口；**不要**经过无供电 Hub |
| 供电 | USB 总线供电即可；如需外接，注意共地 |
| 串口 | 用 UART 口看日志（USB-OTG 已被 HID 占用） |

> 原型 VID/PID 用 `0x303A:0x8A01`（Espressif）。量产需申请自己的 VID/PID，否则可能与其他设备冲突。

## 3. 编译

需要 ESP-IDF **v5.1+**（推荐 5.3/5.4）。

```powershell
# 一次性：进入 IDF 环境（按你的安装路径）
. $env:IDF_PATH\export.ps1

cd firmware\esp32s3
idf.py set-target esp32s3
idf.py menuconfig
```

在 `menuconfig → wxAi Bridge` 配置：

| 配置项 | 说明 |
|---|---|
| `WXAI_WIFI_SSID` / `WXAI_WIFI_PASSWORD` | 办公 WiFi；建议单独 VLAN |
| `WXAI_TCP_PORT` | 默认 `3232` |
| `WXAI_TOKEN` | **每台设备唯一**，必须与 `agent-pc` 的 `esp32_token` 一致 |
| `WXAI_IDLE_RELEASE_MS` | 空闲释放按键阈值，默认 `2000` |
| `WXAI_PERSONA` | `safe` / `standard` / `fast` |

```powershell
idf.py build
idf.py -p COM5 flash monitor
```

串口应看到：

```
I (xxx) wxai.hid: USB HID 已启动 serial=WXAI-A1B2C3
I (xxx) wxai.wifi: 已连接 WiFi，IP=192.168.1.50
I (xxx) wxai.main: TCP 监听 0.0.0.0:3232（单连接，符合一机一号一 ESP32）
```

PC 首次插入会枚举出 `wxAi HID Bridge`。若被识别成「未知设备」，优先检查 USB 线是否只供电不通数据、以及是否误把 USB-OTG 当串口占用。

## 4. 协议

与 [`agent-pc/agent/protocol.py`](../../agent-pc/agent/protocol.py) 完全一致：

```
+------+---------+------+--------+--------+---------+------+
| 'W''A' | ver=1 | type | seq u16 | len u16 | payload | crc16 |
+------+---------+------+--------+--------+---------+------+
```

- CRC16-CCITT-FALSE（poly `0x1021`, init `0xFFFF`），覆盖 `ver..payload`；
- payload 为 UTF-8 JSON，单帧 ≤ 4096B；
- 坏 magic 逐字节重同步，坏 CRC 整帧丢弃；
- ACK 原样带回 `seq`，避免 ACK 错配。

命令：

| cmd | 字段 | 说明 |
|---|---|---|
| `hello` | `token`,`account` | 鉴权；失败即断开 |
| `ping` | — | 链路探测（允许未鉴权） |
| `status` | — | persona / mounted / active / uptime |
| `persona` | `level` | `safe`/`standard`/`fast` |
| `screen` | `x,y,w,h` | 虚拟桌面范围，绝对鼠标必需 |
| `move` | `x,y,abs` | 绝对坐标移动（`abs=false` 时按增量） |
| `move_rel` | `dx,dy` | 相对移动（调试用） |
| `click` | `button`,`count` | `left`/`right`/`middle`，1~3 连击 |
| `wheel` | `delta` | 滚轮 ±127 |
| `key` | `code`,`mods`,`hold` | 组合键，如 `{"code":"V","mods":["ctrl"]}` |
| `key_down` / `key_up` | `code` | 长按类操作 |
| `release_all` | — | 释放所有按键/按钮 |

## 5. 故障安全

| 场景 | 行为 |
|---|---|
| TCP 断开 | `hid_release_all()`，PC 侧同时停止后续动作 |
| 空闲超过 `IDLE_RELEASE_MS` 仍有键按下 | 强制释放 |
| token 不匹配 | 拒绝会话并 `shutdown` |
| USB 未枚举（`tud_mounted()==false`） | 命令仍 ACK，但不产生输入（PC 的发送后校验会发现并中止） |
| 看门狗复位 | 重启后先 `hid_release_all()` |

## 6. 目录

| 文件 | 作用 |
|---|---|
| `main/main.c` | WiFi、TCP 服务、帧分发、看门狗、鉴权 |
| `main/protocol.c/.h` | CRC16、帧编解码（与 PC 端同构） |
| `main/hid.c/.h` | TinyUSB 复合 HID、绝对鼠标、按键状态机、persona |
| `main/wifi.c/.h` | STA 连接与重连 |
| `main/Kconfig.projbuild` | menuconfig 配置项 |
| `sdkconfig.defaults` | 目标/分区/日志/USB 控制台默认值 |
| `main/idf_component.yml` | `espressif/esp_tinyusb` 依赖（固定 1.4.x） |

## 7. 已知限制

- 单连接：同一时刻只接受一台 PC。符合「一机一号一 ESP32」，也避免指令串台。
- USB HID 无反馈：固件不知道微信是否真的接收了按键，**最终以 PC 的截图/OCR 校验为准**。
- 绝对坐标依赖 PC 下发的虚拟桌面尺寸；换显示器/改分辨率后需要重新 `screen`（agent 每次连接都会自动发）。
- 不提供 OTA / 配网页面；量产前建议加 NVS 配网与签名固件。
