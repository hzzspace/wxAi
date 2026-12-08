# agent-pc — L2 半隔离 PC 代理

对应设计：[`docs/03-总体架构.md`](../docs/03-总体架构.md)、[`docs/04-硬件与ESP32方案.md`](../docs/04-硬件与ESP32方案.md)、[`docs/05-视觉识别与OCR.md`](../docs/05-视觉识别与OCR.md)。

## 1. 它做什么 / 不做什么

| 做 | 不做 |
|---|---|
| 截屏、模板匹配、OCR、读会话 | 不注入 DLL、不读微信内存、不调私有 API |
| 调 Brain 拿回答 | 不直接调大模型（避免密钥散落在客服 PC） |
| 写剪贴板（中文） | 不调用 `SendInput` / `keybd_event` / `mouse_event` |
| 把动作编码成指令发给 ESP32 | 不自己合成键鼠事件 |
| 发送前/后校验、限速、去重 | 不在低置信度时盲点 |

```
┌────────── agent-pc ──────────┐        WiFi/TCP          ┌──────── ESP32-S3 ────────┐
│ 截图 → OCR → 触发判断         │ ───────────────────────▶ │ 解析帧 → TinyUSB HID      │
│ 调 Brain → 护栏后的回答        │ ◀─────────────────────── │ ACK / 事件 / 断链释放按键  │
│ 写剪贴板 → 发 Ctrl+V 指令      │                          │ 真实键盘鼠标 → 微信窗口    │
└──────────────────────────────┘                          └──────────────────────────┘
```

## 2. 快速开始

```powershell
cd agent-pc
copy config.example.json config.json
# 先启动 Brain（另一个窗口）
cd ..\kb
D:\python\python.exe -m uvicorn service:app --port 8100
# 回到 agent-pc
D:\python\python.exe -m agent.main --config config.json selfcheck
D:\python\python.exe -m agent.main --config config.json mock --brain http://127.0.0.1:8100
```

`mock` 不截屏、不连 ESP32、不发消息，只验证「触发 → Brain → 决策」链路。

实机：

```powershell
# 默认 dry_run=true：真正截屏/OCR/定位，但到发送前就停
D:\python\python.exe -m agent.main --config config.json run

# 确认模板、群名、限速都正确后，才允许真实发送
D:\python\python.exe -m agent.main --config config.json run --live
```

## 3. 模板与校准

`templates/` 需要按你的微信 4.2.1.11、分辨率、缩放比例采集：

| 文件 | 用途 | 缺失后果 |
|---|---|---|
| `at_badge.png` | 会话列表里的「[有人@我]」角标 | 不会触发（安全） |
| `quote_menu.png` | 右键菜单里的「引用」 | 降级为普通回复 |
| `at_popup.png` | ＠ 成员弹层 | 不执行 @，降级引用/普通 |
| `at_first.png` | ＠ 候选第一行 | 不执行 @ |
| `send_btn.png` | 发送按钮（备用） | 用 Enter 发送 |

坐标不写死：`calibration.example.json` 是归一化布局，复制为 `calibration.json` 后按控制台「校准中心」的结果覆盖。窗口移动、换分辨率不需要改代码。

采集建议：

1. 微信窗口固定大小、固定位置、置顶，不要最小化（BitBlt 只能截可见客户区）。
2. Windows 缩放 100% 最稳；125% 也能用，因为全部走归一化 + DPI aware。
3. 模板只截**图标本体**，不要带背景；同一元素采集 2~3 张不同状态更稳。
4. 每次微信升级后重新跑 `selfcheck` 和「校准中心」批量验证。

## 4. 安全链路（发送前 5 道闸）

```
群名一致 → 输入框锚点命中 → 剪贴板回读一致 → 粘贴后 OCR 校验 → 发送后输入框为空
   失败         失败              失败                失败               失败
    └────────────┴─────────────────┴──────────────────┴──────────────────┘
                         中止，不按 Enter；连续 3 次自动停机
```

另外：

- **数字/实体护栏在 Brain 侧**，agent 只负责执行已经通过校验的文本。
- `decision != answer`（handoff / clarify / abstain）**绝不自动发送**。
- 鼠标使用**绝对 HID**（固件 0..32767 映射虚拟桌面）；连接后自动下发 `screen` 尺寸，避免 Windows 指针加速导致点错。
- 单号 `6 条/分`、单群 `20 秒/条`，可配置；超限直接跳过，不排队补发。
- 消息签名去重，防止同一条 @ 被重复回复。
- `Esc` / `Ctrl+C` 退出时调用 `release_all`，固件另有 2s 断链释放兜底。

## 5. 目录

| 文件 | 作用 |
|---|---|
| `agent/protocol.py` | 帧格式、CRC16、增量解析 |
| `agent/esp32.py` | TCP 链路、ACK 关联、危险动作不重试 |
| `agent/capture.py` | 窗口发现、BitBlt 截屏、pHash 帧差 |
| `agent/vision.py` | 归一化坐标、锚点匹配、贝塞尔轨迹 |
| `agent/ocr.py` | RapidOCR 适配、行重建、左右判定 |
| `agent/clipboard.py` | 写/回读剪贴板 |
| `agent/wechat.py` | 读会话、引用回复、发送校验 |
| `agent/api.py` | Brain / Orchestrator 客户端（纯 urllib） |
| `agent/pipeline.py` | 主循环、限速、去重、熔断 |
| `agent/main.py` | CLI：`selfcheck` / `mock` / `run` |

## 6. 单测

```powershell
cd agent-pc
D:\python\python.exe -m unittest discover -s tests -v
```

覆盖：CRC/分帧/坏帧重同步、归一化坐标、锚点阈值、贝塞尔端点、OCR 行合并、限速、连续失败熔断。共 26 条。

## 7. 已知限制

- BitBlt 要求微信窗口可见；被其他窗口完全遮挡时截到的是遮挡物。生产可切 Windows.Graphics.Capture（需另写 C++/WinRT 适配）。
- 群成员昵称 OCR 未纳入 MVP，因此 `reply_style=at` 暂不可用；默认 `quote`，失败自动降级普通回复。
- 切换群依赖 `open_group()` 的会话列表 OCR；MVP 建议人工保持目标群在前台，或由 orchestrator 串行调度。
- 微信 4.2.x 的控件布局与大版本强相关；升级后必须重新校准模板。
