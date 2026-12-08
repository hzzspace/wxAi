# 18 · iPhone 12 自定义 App 方案（SideStore / LiveContainer）

> 目标：利用 iPhone 12 的算力做 **屏幕采集 + 端侧 OCR**，PC 只做触发/决策/日志；
> 中文回复通过 **自定义键盘扩展** 写进微信输入框；ESP32 只负责 BLE HID 点按/回车。
>
> 重要边界：iOS 沙箱下，App **不能直接读取微信数据、不能点击微信按钮**。
> ReplayKit 只能在用户主动开始“屏幕广播”后拿到屏幕帧；键盘扩展只能往当前输入框 `insertText`。
> 点按/发送仍然需要 ESP32 BLE HID。

---

## 1. 为什么值得做

相比 EveryCord RTMP：

| 维度 | EveryCord RTMP | wxAi App |
|---|---|---|
| 延迟 | 1~3s | **100~300ms**（局域网 WebSocket） |
| 画质 | 二次编码 | 原始帧，可裁剪 ROI |
| 端侧算力 | 无 | **Vision OCR 在手机跑** |
| PC CPU | 每帧 OCR | 只做触发/决策（或兜底 OCR） |
| 中文输入 | 拼音/剪贴板 | **键盘扩展直接 insertText** |
| 依赖 | MediaMTX/RTMP | 只需要局域网 WebSocket |

RTMP 保留为 fallback；App 模式是主路径。

---

## 2. App 组成

三个 target：

```
wxAi.app
├─ 主 App：配置 PC IP、显示广播/WS/键盘状态、测试连接、校准入口
├─ Broadcast Upload Extension：ReplayKit 屏幕帧 → Vision OCR → WebSocket
└─ wxAi Keyboard Extension：收 PC 文本 → textDocumentProxy.insertText
```

共享：

- App Group：`group.com.wxai.bridge`
  - PC IP/端口
  - 校准 ROI（contentRect、chat、input、keyboard state）
  - 设备 token
- 网络：`URLSessionWebSocketTask`（局域网 ws://PC:8770）

---

## 3. 数据流

```
ReplayKit 屏幕帧
   │  (Broadcast Extension)
   ▼
裁剪 chat ROI → 帧差 → Vision OCR（zh-Hans）
   │
   ├─ JSON: {title, state, lines:[{text, side, box}], ts}
   ▼
WebSocket ws://PC:8770  ──▶ agent-pc ios_app adapter
                              │
                              ├─ 触发/白名单/快捷回复/AI/护栏
                              ▼
                        ESP32 BLE HID：点输入框 / 回车 / 点发送
                              ▲
PC 回复文本 ── ws://PC:8771 ──▶ wxAi Keyboard Extension
                              └─ insertText(reply)
```

- 端侧只做“读”：标题、消息文本、左右、键盘状态。
- PC 做业务：白名单、触发词、快捷回复、Brain、限速、日志。
- 发送：键盘扩展写文字，ESP32 回车/点发送。
- 不再需要 RTMP/MediaMTX（保留可选）。

---

## 4. 端侧识别（Vision）

- `VNRecognizeTextRequest`
  - `recognitionLevel = .accurate`
  - `recognitionLanguages = ["zh-Hans", "en-US"]`
  - `usesLanguageCorrection = true`
- 只 OCR 聊天区 ROI + 底部变化区域，避免整屏。
- 左右判定：文本框中心 x 与聊天区中线比较。
- 多行气泡合并：同一侧、x 接近、纵向间距小 → 合并。
- 键盘状态：底部 45% 匹配 `kb_top` 模板，或检测键盘背景/候选栏。
- 输出 JSON 示例：

```json
{
  "type": "frame",
  "ts": 1730000000123,
  "state": "keyboard_closed",
  "title": "固件群(3)",
  "lines": [
    {"text": "@胡了 版本多少", "side": "other", "x": 0.08, "y": 0.62, "w": 0.55, "h": 0.04, "conf": 0.98}
  ]
}
```

- 端侧 OCR 失败/超时 → 降级发送 JPEG（2fps），PC 用 RapidOCR 兜底。
- Broadcast Extension 内存限制约 50MB：不保留多帧、ROI 裁剪、按需 OCR。

---

## 5. 键盘扩展

- 自定义键盘 `wxAi Keyboard`，需要 **Allow Full Access** 才能联网。
- 连接 `ws://PC:8771`，收到：

```json
{"type":"insert","text":"当前版本 V1"}
```

- 调用 `textDocumentProxy.insertText(text)`。
- 可在键盘上提供“发送”键：
  - 先 `insertText`，再尝试 `insertText("\n")`；
  - 若微信回车不发送，则由 ESP32 点发送按钮。
- 优点：无跨 App 粘贴弹窗；中文直接写入。
- 备选：BLE 拼音（无 App，但慢）。

---

## 6. 控制点：ESP32 BLE HID

App 不能点微信，所以：

- BLE HID 键盘 + 相对鼠标。
- 任务：
  1. 点输入框（大目标，容错高）
  2. 回车发送 / 点发送按钮
  3. 必要时滚动、关闭弹层
- 鼠标相对位移：归零 → 慢速步进 → 截图确认。
- 文本不通过 BLE 打中文（慢），交给键盘扩展。

---

## 7. PC 侧适配器

新增 `ios_app` adapter：

- `capture()`：如果 App 发 JSON，直接返回结构化行；如果发 JPEG，走 PC OCR。
- `detect_state()`：用 App 的 `state` 字段；缺失时用模板。
- `tap/type_text/press_send`：BLE HID + 键盘扩展 WebSocket。
- 健康指标：广播中、WS 连接、端侧 OCR 耗时、帧率、延迟。

Console 设备页显示：

```
iPhone 12 (App)
  广播：进行中    WS：已连接    OCR：端侧 120ms
  键盘扩展：已启用  BLE：已连接  COM5
  [设为当前] [校准] [禁用] [卸载]
```

切换 `ios_app` / `ios_rtmp` / `pc_win` 不需要改 Pipeline。

---

## 8. 构建与签名（SideStore / LiveContainer）

- 需要 **macOS + Xcode** 构建；Windows 不能直接编译 iOS App。
- 无 Mac 时：
  - 用 GitHub Actions `macos-latest` 构建 **unsigned IPA**；
  - SideStore 在 iPhone 上用自己的 Apple ID 签名安装。
- 三个 bundle ID：
  - `com.wxai.bridge`
  - `com.wxai.bridge.broadcast`
  - `com.wxai.bridge.keyboard`
- App Group + 键盘 Full Access entitlements 必须配置。
- **LiveContainer**：
  - 适合跑主 App；
  - 但 **App Extension（广播/键盘）通常不被 LiveContainer 支持**；
  - 建议三个 target 都用 SideStore 正常安装，不要只放 LiveContainer。
- 免费 Apple ID：扩展会占用 App ID 名额，7 天需续签；长期稳定建议付费开发者账号。

---

## 9. 阶段

| 阶段 | 内容 |
|---|---|
| A0 | 确认 Mac/Xcode 或 GitHub Actions 构建路线 |
| A1 | 主 App + WebSocket 连通 + 测试帧 |
| A2 | Broadcast Extension + Vision OCR + JSON 上报 |
| A3 | PC `ios_app` adapter + 控制台设备页 |
| A4 | 键盘扩展 + 文本注入 |
| A5 | ESP32 BLE HID + 点按/回车闭环 |
| A6 | 校准页（键盘双状态）+ 插件卸载 |

---

## 10. 风险

| 风险 | 对策 |
|---|---|
| ReplayKit 扩展内存 50MB | 小 ROI、低帧率、及时释放 |
| 广播被系统打断 | 关闭自动锁屏、充电、引导式访问 |
| 键盘扩展被杀 | 只在输入时连接、快速重连 |
| SideStore 7 天过期 | 定期续签/付费账号 |
| 微信风控 | 低速率、转人工、测试号 |
| App 不能点微信 | ESP32 BLE HID 兜底 |
