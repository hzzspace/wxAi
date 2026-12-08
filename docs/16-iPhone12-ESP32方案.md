# 16 · iPhone 12 + ESP32 微信智能客服方案

> 目标：以 **iPhone 12** 为主设备，ESP32-S3 做外部输入，PC 做视觉/决策/控制；
> 控制台可切换 PC / iPhone / Android 适配器，支持按平台启用、禁用、一键卸载。
>
> 结论先说：**iOS 沙箱不允许自定义 App 读取或点击微信**。
> 可行且相对稳定的链路是：**HDMI 采集看屏幕 + ESP32 BLE HID 点按 + 可选 iOS 键盘扩展输入中文**。
> 纯自定义 App 只能做“输入法扩展/状态面板”，不能直接控制微信。

---

## 1. 推荐架构

```
┌──────────────┐   Lightning→HDMI   ┌──────────────┐   USB/UVC   ┌────────────────────┐
│  iPhone 12   │ ─────────────────▶ │ HDMI 采集卡  │ ──────────▶ │ PC: agent-pc        │
│  WeChat      │                    └──────────────┘             │  · 截图/OCR/布局     │
│              │                                                 │  · 状态机/触发/决策   │
│              │ ◀──── BLE HID ───── ┌──────────────┐ CH340/WiFi │  · 校准/日志/控制台   │
│  Assistive   │  键盘 + 相对鼠标    │  ESP32-S3    │ ◀───────── │                    │
│  Touch 指针  │                    │  BLE + WiFi  │            └────────────────────┘
└──────────────┘                    └──────────────┘
        ▲
        │ 可选：wxAi 键盘扩展（WiFi 收文本 → insertText）
        └──────────────────────────────────────────────
```

- **视觉**：iPhone 12 → Apple Lightning Digital AV 转接头 → HDMI → USB 采集卡（UVC）→ PC。
  - 实时、稳定、无需越狱/装 App；微信不是 DRM 内容，不会被 HDCP 黑屏。
  - 采集卡在 PC 上就是摄像头，OpenCV 直接读；注意画面有黑边，必须校准 `contentRect`。
- **控制**：ESP32-S3 作为 **BLE HID 键盘 + 相对鼠标**，iPhone 通过蓝牙配对。
  - iOS 支持蓝牙键盘/鼠标（AssistiveTouch）；指针是相对的，不能直接下绝对坐标。
  - 用“视觉闭环 + 归零/分段移动”解决：先移到角落归零，再按标定曲线移动到目标，截图确认后点击。
  - **命令通道优先走 CH340 串口**（ESP32 插在 PC 上），WiFi TCP 作兜底；这样 BLE 与 WiFi 不抢 2.4G 射频，稳定性更好。
- **中文输入**（三选一）：
  1. **wxAi 键盘扩展（推荐）**：自定义 iOS 键盘，WiFi 收文本，`textDocumentProxy.insertText` 注入；无跨 App 粘贴弹窗。
  2. BLE HID 拼音输入：无需装 App，但每字要选候选，慢（1~2s/字）。
  3. 剪贴板 + Cmd+V：需要 helper App 写剪贴板，iOS 16+ 可能弹“允许粘贴”，不稳定。
- **发送**：优先测试微信键盘的“发送”回车键是否可直接发送；不行则用 BLE 鼠标点发送按钮（模板匹配）。
- **兜底**：当前 PC 端链路继续保留，作为 iPhone 方案失败时的回退。

---

## 2. 为什么不能只靠“自定义 App”

| 能力 | iOS 自定义 App | 结论 |
|---|---|---|
| 读取微信聊天内容 | ❌ 沙箱隔离，无法截取其他 App 画面 | 只能用外部采集 |
| 点击微信按钮 | ❌ 无 Accessibility 注入权限 | 只能 BLE HID / 越狱 |
| 读取微信数据库 | ❌ 沙箱 | 不可行 |
| 往微信输入框写文字 | ✅ 键盘扩展 `insertText` | 可行，需签名安装 |
| 显示状态/二维码 | ✅ 普通 App | 可选，不是核心 |

所以“自定义 App”应定位为 **wxAi 键盘扩展 + 状态面板**，而不是控制器。

---

## 3. 校准：iPhone 与 PC 的差异

iPhone 上必须按 **状态 + 方向** 维护多套布局：

| 维度 | 取值 |
|---|---|
| 设备 | iPhone 12 |
| 方向 | portrait / landscape |
| 键盘 | `keyboard_closed` / `keyboard_open` |
| 页面 | 群聊 / 会话列表 / 搜索 |

每套布局包含：

- `contentRect`：HDMI 采集画面里 iPhone 实际内容的矩形（去黑边）
- `conv_list`：会话列表 ROI（左头像/中名称+片段/右时间）
- `chat`：聊天区 ROI（键盘收起/展开不同）
- `input`：输入框 ROI
- `send` / `plus`：发送按钮 / 加号按钮
- `templates`：`kb_top`（键盘顶栏，用于状态识别）、`send_btn`、`plus_btn`
- `timing`：点击前后等待、发送后校验延时

**状态识别**：
1. 在画面底部 45% 区域匹配 `kb_top.png`；
2. 命中 → `keyboard_open`，否则 `keyboard_closed`；
3. 方向由 `contentRect` 宽高比判断；
4. 每次动作前重新识别一次，避免键盘弹起/收起导致坐标错位。

**坐标**：统一用 `contentRect` 内的**归一化坐标 0..1**，采集分辨率变化不影响；
控制层再把归一化坐标换算成 BLE 相对位移。

---

## 4. 控制台改版（wxAi Console）

### 4.1 顶部设备切换

Header 增加设备选择器：

```
[设备：iPhone 12 ▾]   BLE 已连接 · 采集 30fps · 键盘：收起
```

- 同一账号同一时间只允许一个“发送设备”，避免 PC 和 iPhone 双回复。
- 切换设备时，agent 重新加载对应 adapter + profile。

### 4.2 设备管理页

卡片式：

| 设备 | 平台 | 采集 | 控制 | 状态 | 操作 |
|---|---|---|---|---|---|
| PC 微信 | Windows | PrintWindow | USB HID | 运行中 | 设为当前 / 校准 / 禁用 |
| iPhone 12 | iOS | HDMI/UVC | BLE HID | 待校准 | 设为当前 / 校准 / 卸载 |
| Android（预留） | Android | scrcpy/minicap | ADB | 未安装 | 安装 / 说明 |

“添加设备”向导：平台 → 采集源 → 控制通道 → 选择/新建 profile。

### 4.3 校准中心

- 设备下拉：PC / iPhone 12
- 状态页签：`键盘收起` / `键盘展开`（iPhone 专属）
- 实时预览：HDMI 采集画面 + ROI 方框
- 右侧参数：contentRect、chat、input、send、模板
- 按钮：`采集键盘顶栏模板`、`采集发送按钮模板`、`显示方框`、`关闭方框`、`保存布局`
- 保存写入 `profiles/ios_iphone12.json`，agent 热加载

### 4.4 功能开关（按设备）

- OCR 触发 / 快捷回复 / AI 回复 / AI 标识
- 识别自己消息
- 自动滚动到底部
- 发送方式：BLE 回车 / 点发送按钮 / 键盘扩展
- 限速、营业时间、转人工策略

### 4.5 插件管理 / 一键卸载

`plugins.json`：

```json
{
  "active": "ios_iphone12",
  "installed": [
    { "id": "pc_win", "enabled": true, "version": "0.1.0" },
    { "id": "ios_iphone12", "enabled": true, "version": "0.1.0" },
    { "id": "android_adb", "enabled": false, "version": "0.0.0" }
  ]
}
```

- **禁用**：停止该 adapter，保留 profile/模板/日志。
- **卸载**：停止 adapter → 从 `installed` 移除 → 删除该设备 profile/模板（可选保留日志）→ 给出 iPhone 手动清单（取消蓝牙配对、移除键盘扩展）。
- 不影响其他平台；PC 功能始终可用。

---

## 5. 代码结构（演进方向）

```
agent-pc/
  adapters/
    base.py          # DeviceAdapter 协议
    pc_win.py        # 现有 WindowSession 包装
    ios_hdmi.py      # UVC 采集 + BLE HID + 键盘扩展
    android_adb.py   # 预留
  profiles/
    pc_win.json
    ios_iphone12.json
    ios_iphone12.example.json
  plugins.json
  agent/
    pipeline.py      # 只依赖 DeviceAdapter，不写平台分支
    ...
```

`DeviceAdapter`：

```python
class DeviceAdapter(Protocol):
    id: str
    platform: str

    def start(self) -> None: ...
    def stop(self) -> None: ...
    def health(self) -> dict: ...
    def capture(self) -> Frame: ...
    def detect_state(self) -> str: ...          # keyboard_open / keyboard_closed
    def read_messages(self) -> list[ChatLine]: ...
    def read_conversations(self) -> list[ConversationItem]: ...
    def tap(self, x: float, y: float) -> None: ...   # 归一化坐标
    def type_text(self, text: str) -> None: ...
    def press_send(self) -> None: ...
    def verify_sent(self) -> bool: ...
    def calibrate(self) -> dict: ...
```

Pipeline 只调用这些方法；平台差异全部封装在 adapter + profile 里。

---

## 6. Profile 示例

见 `agent-pc/profiles/ios_iphone12.example.json`。

坐标全部是 `contentRect` 内的归一化值；`contentRect` 由校准页采集。

---

## 7. 实施阶段

| 阶段 | 内容 | 产出 |
|---|---|---|
| M0 | 完成 ESP-IDF 工具链 + 现有 PC 链路回归 | 可编译固件 |
| M1 | DeviceAdapter 抽象 + profile 模型 + 控制台设备切换 | PC 功能不回退 |
| M2 | iPhone HDMI/UVC 采集 + OCR + 键盘状态识别 + 校准页 | 能读 iPhone 屏幕 |
| M3 | ESP32 BLE HID（键盘 + 相对鼠标）+ 归零/闭环点击 | 能在 iPhone 上点按 |
| M4 | 文本输入（键盘扩展优先，拼音兜底）+ 发送校验 | 能真实回复 |
| M5 | 插件管理 + 一键卸载 + 连续运行测试 | 可切换/可卸载 |

---

## 8. 风险与对策

| 风险 | 说明 | 对策 |
|---|---|---|
| iOS 沙箱 | App 无法读/点微信 | 外置采集 + BLE HID |
| BLE 鼠标相对位移 | iOS 指针有加速/漂移 | 视觉闭环、归零、分段移动、按设备标定 |
| 中文输入 | BLE 键盘不能直接打中文 | 键盘扩展注入；拼音兜底 |
| 粘贴弹窗 | iOS 16+ 跨 App 粘贴确认 | 用键盘扩展，不用剪贴板 |
| HDMI 黑边/HDCP | 采集画面有 letterbox | 校准 contentRect；微信非 DRM |
| 通知遮挡 | 横幅盖住聊天 | 关闭横幅/引导式访问；检测并关闭 |
| 锁屏/省电 | 屏幕熄灭 | 关闭自动锁屏、保持充电、低电量模式关闭 |
| 账号风控 | 自动化违反个人微信使用条款 | 低速率、转人工、测试号；正式场景优先企业微信 API |

---

## 9. 采购/准备清单

- iPhone 12（已有）
- Apple Lightning Digital AV 转接头（原装优先）
- HDMI → USB 采集卡（UVC，1080p30 即可）
- ESP32-S3（已有，需烧 BLE HID 固件）
- 手机支架、供电线（转接头支持边充边用）
- 可选：Xcode + Apple ID（键盘扩展签名；免费证书 7 天需重签）

---

## 10. 待确认

1. 中文输入选 **键盘扩展** 还是先 **拼音兜底**？
2. 是否已有 Lightning→HDMI 转接头 + HDMI 采集卡？
3. 是否有 Xcode / Apple 开发者账号（键盘扩展需要）？
4. iPhone 12 是否只跑这一个微信号？是否允许关闭自动锁屏/通知横幅？
