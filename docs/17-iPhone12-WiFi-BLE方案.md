# 17 · iPhone 12（EveryCord WiFi 推流）+ ESP32 BLE 方案

> 适用：**没有 Lightning→HDMI 线**，iPhone 12 用 **EveryCord** 通过 WiFi 把屏幕推到 PC；
> ESP32-S3 通过 **BLE HID** 模拟键盘/鼠标控制 iPhone。
>
> 结论：可行，但比 HDMI 采集多一层 **RTMP 推流 + 本地接收**，延迟约 **1~2 秒**；
> 适合客服（不是秒回场景），不适合抢购/游戏类操作。

---

## 1. 链路

```
iPhone 12
  ├─ EveryCord（ReplayKit 屏幕广播）── WiFi/RTMP ──▶ PC: MediaMTX（1935）
  │                                                   └─ RTSP 8554 / WebRTC 8889
  │                                                        │
  │                                                        ▼
  │                                              agent-pc: OpenCV 读 RTSP
  │                                              OCR / 布局 / 触发 / 决策
  │
  └─ BLE HID（键盘 + 相对鼠标）◀── ESP32-S3 ◀── CH340 串口 ── PC
```

- **视频**：EveryCord 自定义 RTMP 推到 PC；PC 用 MediaMTX 接收并转 RTSP；agent-pc 用 OpenCV 读 RTSP。
- **控制**：ESP32-S3 BLE HID；ESP32 插在 PC 上供电，同时用 CH340 串口收命令（比 WiFi 稳，避免 BLE/WiFi 抢射频）。
- **不需要** Lightning→HDMI 转接头或采集卡。

---

## 2. EveryCord 接入

### 2.1 PC 侧准备

1. 固定 PC 有线 IP：当前是 **192.168.1.2**（WiFi 路由器同网段）。
2. 本地 RTMP 服务器 **MediaMTX** 已放在：
   - `F:\_project\wxAi\tools\mediamtx\mediamtx.exe`
   - 双击 `tools\mediamtx\start-mediamtx.bat` 启动
   - RTMP `1935` / RTSP `8554` / WebRTC `8889`
3. Windows 防火墙已添加入站 `1935/tcp` 规则。
4. 路由器关闭 **AP 隔离**（Client Isolation），否则 iPhone 连不到 PC。

> 如果 EveryCord 的 Custom RTMP 是「URL + Stream Key」两个输入框：
> URL 填 `rtmp://192.168.1.2:1935/live`，Key 填 `iphone`。
> 如果只有一个 URL 输入框：填 `rtmp://192.168.1.2:1935/live/iphone`。

### 2.2 EveryCord 设置

- 输出：**Custom RTMP**
- URL：`rtmp://192.168.1.2:1935/live/iphone`
- Stream Key：留空（路径已在 URL 里）
- 分辨率：**1080p**，30fps
- 码率：**4~6 Mbps**
- 开始广播：控制中心 → 屏幕录制 → EveryCord → Start Broadcast

### 2.3 PC 拉流

- MediaMTX 会把 RTMP 转成：
  - `rtsp://127.0.0.1:8554/live/iphone`
  - `http://127.0.0.1:8889/live/iphone`（WebRTC 调试页）
- agent-pc 用 OpenCV（FFmpeg 后端）读 RTSP：
  - `rtsp_transport=tcp`
  - `fflags=nobuffer`、`flags=low_delay`
- 实测延迟预估：**1~2 秒**（RTMP 编码/上传 + 转封装 + 解码）。

### 2.4 画面注意

- iPhone 竖屏流可能是 720×1280 / 1080×1920 / 1080×2340，先读实际分辨率。
- 顶部有广播红条/状态栏，底部有 Home Indicator，都要裁掉。
- `contentRect` 在校准页采集，后续所有 ROI 用 `contentRect` 内归一化坐标。

---

## 3. ESP32 BLE HID

### 3.1 固件

- 当前固件是 **USB HID**（PC 用）；新增 **BLE HID 模式**：
  - BLE 键盘 + 相对鼠标复合设备
  - 名称：`wxAi-Bridge`
  - 保留 USB HID 模式，按配置/命令切换
- 命令通道：
  - 优先 **CH340 串口**（COM5，115200）
  - WiFi TCP 作为兜底
- `agent-pc` 增加 `esp32_transport: "serial" | "tcp"`，默认串口。

### 3.2 iPhone 配对

1. iPhone 设置 → 蓝牙 → 连接 `wxAi-Bridge`
2. 设置 → 辅助功能 → 触控 → 辅助触控 → 设备 → 确认鼠标
3. 关闭自动锁屏、通知横幅；建议引导式访问锁定微信

### 3.3 鼠标

- iOS 蓝牙鼠标是**相对指针**，有加速、会漂移。
- 控制策略：
  1. 先向一个角落连续移动归零；
  2. 用**慢速固定步长**移动（降低加速影响）；
  3. 按设备标定 `像素/步` 曲线；
  4. 点击前截图确认目标模板命中；
  5. 失败则重新归零，不盲点。
- 输入框/发送按钮都是大目标；发送优先测试 **回车键是否直接发送**，不行再点发送按钮。

---

## 4. 校准（iPhone 双状态）

每套布局包含：

| 字段 | 说明 |
|---|---|
| `contentRect` | 推流画面里 iPhone 实际内容区域 |
| `chat` | 聊天区（键盘收起/展开不同高度） |
| `input` | 输入框 |
| `send` / `plus` | 发送 / 加号 |
| `convList` | 会话列表 |
| `kb_top.png` | 键盘顶栏模板，判断键盘状态 |
| `send_btn.png` | 发送按钮模板 |

状态机：

1. 拉一帧；
2. 底部 45% 匹配 `kb_top.png`；
3. 命中 → `keyboard_open`，否则 `keyboard_closed`；
4. 用对应布局计算 ROI；
5. 动作前再次确认状态，避免键盘弹起/收起导致坐标错位。

---

## 5. 中文输入与发送

| 方案 | 是否需要装 App | 速度 | 稳定性 | 说明 |
|---|---|---|---|---|
| **wxAi 键盘扩展** | 是（Xcode 签名） | 快 | 高 | WiFi 收文本 → `insertText`，无粘贴弹窗 |
| BLE 拼音 | 否 | 慢（1~2s/字） | 中 | 需要中文拼音键盘 + 选候选 |
| 剪贴板 + Cmd+V | 是（helper） | 快 | 中 | iOS 16+ 可能弹“允许粘贴” |
| 越狱注入 | 越狱 | 快 | 高 | 不推荐 |

建议：
- 先用 **BLE 拼音**跑通闭环；
- 再上 **wxAi 键盘扩展**（如果你有 Xcode/Apple ID）。
- 发送：先测微信 iOS 键盘回车；不行再点发送按钮。

---

## 6. 控制台

- **顶部设备切换**：PC / iPhone 12（WiFi+BLE） / Android（预留）
- **设备管理**：
  - 采集：RTSP 地址、FPS、分辨率、延迟、丢帧
  - 控制：BLE 已连接、串口 COM5、鼠标模式
  - 操作：设为当前 / 校准 / 禁用 / 卸载
- **校准中心**：
  - 设备 + 键盘状态页签
  - 实时 RTSP 预览 + ROI 方框
  - 采集 `kb_top` / `send_btn` 模板
  - 保存到 `profiles/ios_iphone12_wifi.json`
- **插件管理 / 一键卸载**：
  - 禁用：停 adapter，保留配置
  - 卸载：停 adapter → 删 profile/模板 → 从 `plugins.json` 移除 → 提示 iPhone 手动取消蓝牙配对/移除键盘扩展
  - PC 功能不受影响

---

## 7. 延迟预算

| 环节 | 预估 |
|---|---|
| EveryCord 编码 + RTMP 上传 | 300~800ms |
| MediaMTX 转 RTSP | 50~150ms |
| OpenCV 解码 | 30~80ms |
| OCR（ROI + 640 检测长边） | 150~300ms |
| 决策/护栏 | 20~100ms |
| BLE HID 动作 | 30~80ms |
| 发送后校验 | 300~500ms |
| **合计** | **约 1~2 秒** |

优化：MediaMTX 低延迟参数、EveryCord 1080p/30、只 OCR 左侧+底部变化区域。

---

## 8. 风险

| 风险 | 对策 |
|---|---|
| WiFi 抖动/丢帧 | 5GHz、PC 有线、码率 4~6 Mbps、MediaMTX 重连 |
| RTMP 延迟波动 | 低延迟参数、固定 GOP、监控 FPS |
| 屏幕锁定/广播中断 | 关闭自动锁屏、充电、引导式访问 |
| 通知横幅遮挡 | 关闭横幅/专注模式 |
| BLE 指针漂移 | 归零 + 慢速步进 + 截图确认 |
| 中文输入慢 | 键盘扩展优先，拼音兜底 |
| 个人微信风控 | 低速率、转人工、测试号；正式优先企业微信 API |

---

## 9. 实施阶段

| 阶段 | 内容 |
|---|---|
| M0 | 安装 MediaMTX；EveryCord 推流到 `rtmp://192.168.1.2:1935/live/iphone`；OpenCV 能读 RTSP |
| M1 | 多设备 adapter 抽象 + profile + 控制台设备切换 |
| M2 | iPhone 校准页（双状态）+ 模板采集 + OCR |
| M3 | ESP32 BLE HID 固件 + 串口命令 + 归零/点击 |
| M4 | 中文输入（拼音兜底 → 键盘扩展）+ 发送校验 |
| M5 | 插件管理 + 一键卸载 + 连续运行 |

---

## 10. 现在需要你做的

1. 在 EveryCord 里把 **Custom RTMP** 设为 `rtmp://192.168.1.2:1935/live/iphone`，分辨率 1080p/30，开始广播。
2. 确认 iPhone 和 PC 在同一路由器、AP 隔离已关闭；iPhone 关闭自动锁屏/通知横幅。
3. 告诉我你是否要上 **wxAi 键盘扩展**（需要 Xcode/Apple ID），还是先用 BLE 拼音兜底。
4. 确认 ESP32 当前接的是 CH340 串口（COM5），我们会把 BLE HID 固件烧进去。
