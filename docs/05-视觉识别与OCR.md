# 05 · 视觉识别与 OCR

> 目标：**在 10ms 内判断"要不要干活"，在 150ms 内准确读出"新消息是谁说的、说了什么"。**
> 核心思想：**不做全屏 OCR，只对"变化的那一小块"做识别。**

---

## 1. 感知流水线

```
Frame(截图)
   │
   ├─[1] 窗口定位 & 坐标归一化
   │
   ├─[2] 帧差 / pHash  ── 无变化 ──▶ 丢弃（<1ms，占 90% 的帧）
   │
   ├─[3] 一级触发：会话列表模板匹配
   │        · 红色未读角标
   │        · "[有人@我]" 红字
   │        · 目标群名称
   │     未命中 ──▶ 等待下一帧
   │
   ├─[4] 切换/进入会话 → 等待渲染稳定（pHash 连续 2 帧一致）
   │
   ├─[5] 聊天区气泡分割（行投影 + 颜色连通域）
   │
   ├─[6] 新增气泡 → 裁剪 → OCR（rec-only）
   │
   ├─[7] 结构化：发送者 / 文本 / 时间 / 引用 / 类型 / 置信度
   │
   └─▶ IncomingMessage
```

---

## 2. 截图（Capture）工程细节

### 2.1 API 选型

| API | 后台捕获 | 遮挡 | 性能 | 备注 |
|---|---|---|---|---|
| `BitBlt` (GDI) | ✅ | ❌ 拍到遮挡物 | 中 | 简单，但会被遮挡 |
| `PrintWindow` | ✅ | ✅(部分) | 慢 | 微信 4.x 硬件加速下可能**黑屏** |
| **DXGI Desktop Duplication** | ❌ 需窗口可见 | ❌ | **最快** | 推荐，需处理"最小化" |
| `Windows.Graphics.Capture` | ✅ | ✅ | 快 | Win10 1903+，推荐 |

**推荐组合**：

```
主：Windows.Graphics.Capture（按窗口捕获，可后台、可被遮挡）
备：DXGI Desktop Duplication（全屏，快）
兜底：PrintWindow(PW_RENDERFULLCONTENT)（需关闭微信硬件加速）
```

### 2.2 必须处理的坑

| 坑 | 表现 | 解决 |
|---|---|---|
| DPI 缩放 | 125%/150% 下坐标全错 | 进程声明 `PerMonitorV2` DPI 感知；所有坐标用物理像素 |
| 微信硬件加速 | `PrintWindow` 黑图 | 关微信「设置 → 通用 → 使用硬件加速」；或改用 DGC |
| 窗口最小化 | 截图失败 | 禁止最小化；检测到即告警 + 自动还原 |
| 锁屏 | 截图全黑 | 禁用锁屏/休眠（见 10） |
| 多显示器 | 坐标偏移 | 明确目标显示器；`GetWindowRect` 是虚拟桌面坐标 |
| 窗口被遮挡 | 拍到别的窗口 | 窗口置顶 或 独立虚拟桌面（推荐后者，见 10） |
| 动画未结束 | 截到半透明过渡 | 等待 pHash 连续 2 帧稳定再识别 |

### 2.3 截图节流

```ts
// 每 300ms 一帧，但如果上一帧处理未完成则跳过（背压）
if (busy) return;
// 最小化/不可见直接跳过
if (!isWindowVisible(hwnd)) return;
```

---

## 3. 坐标与校准

### 3.1 三套坐标

```
Screen(物理像素)  ←→  Window(逻辑)  ←→  Normalized(0~1)
      ↑ 用于 ESP32                        ↑ 用于存储模板/ROI
```

```ts
function normToScreen(p: Point, win: Rect, dpi: number): Point {
  return {
    x: win.left + Math.round(p.x * win.width * dpi),
    y: win.top  + Math.round(p.y * win.height * dpi),
  };
}
```

### 3.2 锚点（Anchor）定位

不要用固定坐标。用 2~3 个**永远存在**的视觉锚点建立变换：

| 锚点 | 位置 | 稳定性 |
|---|---|---|
| 左上角微信 Logo/标题 | 顶部 | 高 |
| 搜索框放大镜 | 列表顶部 | 高 |
| 底部输入框「表情」图标 | 底部 | 高（4.x 改版需新模板） |
| 右上角「+」/窗口按钮 | 顶部右侧 | 中（3.9/4.x 不同） |

```python
def locate_layout(frame, anchors):
    pts = []
    for a in anchors:
        roi = crop_norm(frame, a.searchNorm)
        res = cv2.matchTemplate(roi, a.template, cv2.TM_CCOEFF_NORMED)
        _, score, _, loc = cv2.minMaxLoc(res)
        if score < a.matchThreshold:   # 0.85
            return None                # 布局漂移
        pts.append((loc[0] + roi.x, loc[1] + roi.y))
    # 2 点定相似变换，3 点定仿射
    return estimate_affine(pts, anchors_ref_points)
```

**多尺度**：`for s in [0.9, 0.95, 1.0, 1.05, 1.1]`，取最高分。窗口大小变化时靠这个兜住。
**多模板**：浅色/深色主题、3.9/4.x 各一套，按版本选择。

**漂移处理**：分数低 → 暂停该账号 → 控制台提示"请重新校准" → 不允许盲点。

### 3.3 校准流程（控制台操作）

```
1. 选择账号 → 点击「自动校准」
2. 系统自动找到微信窗口并截图
3. 依次高亮每个 ROI（会话列表 / 聊天区 / 输入框 / @弹层 / 发送按钮）
   运营确认或拖拽微调
4. 从 ROI 内自动提取锚点模板（也可手动框选）
5. 做 5 次随机位置/缩放测试，验证模板命中率 ≥ 95%
6. 保存 Calibration{version, resolution, dpi, anchors, rois}
7. 记录校准截图作为基线，用于漂移对比
```

**校准失败最常见原因**：微信窗口大小变了但没重新校准。对策：监控窗口尺寸，变化 > 2% 自动提示。

---

## 4. @ 触发检测（一级触发，性能关键）

### 4.1 三个信号，按可靠性排序

| 信号 | 位置 | 识别方式 | 可靠性 |
|---|---|---|---|
| **`[有人@我]`** 红字 | 会话列表预览行 | 模板匹配（红字区域）+ 颜色阈值 | ★★★★★ |
| **红色未读角标** | 会话列表头像右上 | 颜色 + 圆点形状 | ★★★★（不区分是否@） |
| **聊天区 @ 高亮** | 消息气泡内 | 颜色（微信 @ 你时是橙色/红色） | ★★★ |

### 4.2 实现

```python
# 1) 红字模板：预先从"真的被@的会话"截取 "[有人@我]" 的红色像素掩码
# 2) 只扫描会话列表区域，逐行模板匹配
def scan_at_badge(list_img, badge_templates):
    hits = []
    for tpl in badge_templates:
        res = cv2.matchTemplate(list_img, tpl, cv2.TM_CCOEFF_NORMED)
        ys, xs = np.where(res >= 0.82)
        for y, x in zip(ys, xs):
            hits.append(ConversationHit(y=int(y), score=float(res[y, x])))
    return merge_overlaps(hits)
```

**为什么不用 OCR 找 @**：全列表 OCR 每帧 100ms+，且"@我"三个字很小易错。模板匹配 < 5ms。

### 4.3 触发词

触发词在**消息文本**里，必须 OCR 后判断：

```ts
const fired =
  msg.isAtMe ||                                   // 真 @
  triggers.some(t => msg.text.includes(t)) ||     // 配置的触发词，如 "客服"、"人工"、"怎么"
  (msg.convType === 'private' && rule.autoReplyPrivate);
```

触发词支持：包含 / 正则 / 前缀 / 精确匹配；支持排除词；支持"仅白名单群"。

---

## 5. OCR 方案

### 5.1 双引擎架构

```
气泡裁剪图
   │
   ├─[快] RapidOCR / PP-OCRv5 (rec-only)  ── 置信度 ≥ 0.85 ──▶ 采用
   │        ~20-60ms
   │
   └─[准] VLM (Qwen3-VL / PaddleOCR-VL) ── 低置信度/复杂版面 ──▶ 兜底
            ~300-1200ms（仅 <10% 调用）
```

**关键优化：rec-only**。因为我们已经通过气泡分割拿到了精确文本框，**跳过文本检测（det）**，直接把裁剪图送识别（rec），速度提升 2~3 倍。

### 5.2 模型选型

| 模型 | 中文精度 | 速度(单气泡) | 部署 | 适用 |
|---|---|---|---|---|
| **PP-OCRv5 server (det+rec)** | ★★★★★ | 60~150ms (GPU) | Paddle | 高精度基线 |
| **PP-OCRv5 mobile** | ★★★★ | 20~50ms (CPU) | Paddle/ONNX | 边缘/CPU |
| **RapidOCR (ONNX, PP-OCRv4/v5)** | ★★★★☆ | 40~100ms (CPU) | 纯 ONNX，**无 Paddle 依赖** | **推荐工程落地** |
| PaddleOCR-VL (0.9B) | ★★★★★ | 400~900ms | GPU | 复杂版面/表格 |
| Qwen3-VL-4B/8B | ★★★★★ | 300~1200ms | vLLM/Ollama | 兜底 + 端到端读屏 |
| 腾讯云/阿里云 OCR | ★★★★★ | 100~300ms + 网络 | 云 | ❌ 隐私不允许（聊天内容出境） |

**推荐组合**：
- **主**：RapidOCR（ONNX，CPU 即可，单机 30~60ms/气泡，无重依赖）
- **加速**：有 GPU 的节点用 PP-OCRv5 server
- **兜底**：本地 Qwen3-VL-4B（4bit 量化，显存 4~6GB），仅低置信度时调用

### 5.3 精度提升技巧

```python
def preprocess(bubble_img):
    img = to_gray_if_low_contrast(bubble_img)      # 屏幕文字一般不用二值化
    img = cv2.resize(img, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)  # 2x 放大
    return img
```

- **2x 放大**：对 12~14px 小字提升最明显
- **不要二值化**：屏幕文字有抗锯齿，二值化反而丢信息
- **去掉气泡背景**：微信绿色气泡 #95EC69、白色 #FFFFFF，先做背景归一化
- **多帧融合**：同一气泡截 2 帧，取置信度高的
- **词典约束**：把商品名/SKU/常见问题词加入热词表（PaddleOCR 支持 `custom_dict`）

### 5.4 置信度策略

| 置信度 | 动作 |
|---|---|
| ≥ 0.90 | 直接采用 |
| 0.75~0.90 | 二次截图确认，一致则采用 |
| 0.60~0.75 | VLM 兜底 |
| < 0.60 | 不回复，进 pending 人工队列 |

---

## 6. 消息结构化

### 6.1 气泡分割

微信聊天区特征（浅色主题）：

| 元素 | 颜色/特征 |
|---|---|
| 背景 | 浅灰 `#F5F5F5` 左右 |
| 自己气泡 | 绿 `#95EC69`，**靠右** |
| 对方气泡 | 白 `#FFFFFF`，**靠左** |
| 头像 | 固定宽 36~40px 的方形圆角 |
| 群昵称 | 气泡上方 12px 灰色小字 |
| 时间条 | 居中，灰色小字 |

```python
def segment_bubbles(chat_img, bg_color):
    # 1) 行投影：找出非背景的行段（气泡纵向区间）
    row_mask = (np.abs(chat_img.astype(int) - bg_color).sum(2) > 12).any(1)
    rows = group_consecutive(row_mask, min_gap=4)
    # 2) 每个行段内做列投影，找左右两个簇（头像列 / 气泡列）
    # 3) 颜色判定归属：绿色=自己，白色=对方
    # 4) 用左上角头像位置区分"不同发送者"
    return bubbles
```

### 6.2 发送者归属（群聊）

```
对于每个"对方"气泡：
  · 气泡上方若有灰色昵称行 → 该昵称就是发送者
  · 若无昵称行 → 与上一个气泡合并（同一个人连续发言）
  · 头像区域做 pHash，相同头像归为同一人（辅助）
```

**注意**：微信群里"同一个人连续发言"时，只有第一条显示头像+昵称。所以"最近一次出现的昵称"要向上继承。

### 6.3 消息类型识别

| 类型 | 特征 | 处理 |
|---|---|---|
| 文本 | 气泡内有文字 | OCR |
| 表情包 | 无文字、图片区域、尺寸小 | 标记 `sticker`，按配置忽略或回固定话术 |
| 图片 | 大图区域 | 标记 `image`，可下载？否（不碰文件系统），回复"请发文字" |
| 文件 | 文件卡片图标 + 文件名 | OCR 文件名，标记 `file` |
| 语音 | 语音条（带秒数） | 标记 `voice`，**无法转文字**（不碰音频），转人工 |
| 引用 | 气泡顶部灰色嵌套块 | 分别 OCR 引用 + 正文 |
| 合并转发 | 卡片"聊天记录" | 标记 `forward`，转人工 |
| 系统消息 | 居中灰字"XX 邀请 XX" | 过滤 |
| 红包/转账 | 橙色卡片 | **转人工**，绝不自动回复金额相关 |

### 6.4 去重

```ts
fingerprint = sha1([convKey, sender, timeText, text.slice(0, 32)].join('|'))
```

- 维护每个会话最近 500 条指纹（Redis Set + TTL 7d）
- 命中即跳过
- 另维护 `lastSeq`：OCR 结果按气泡 y 坐标递增，只处理 `y > lastProcessedY` 的新气泡
- **滚动/重绘**：窗口滚动后 y 坐标全变，需用指纹去重兜底

### 6.5 输出结构

```ts
interface IncomingMessage {
  id: string;                 // 内部 uuid
  convKey: string;            // sha1(accountId + convTitle)
  convType: 'group' | 'private';
  convTitle: string;          // 群名/对方昵称（OCR）
  sender: string;             // 发送者昵称
  isSelf: boolean;
  isAtMe: boolean;
  text: string;
  quote?: { sender: string; text: string };
  msgType: 'text'|'image'|'file'|'voice'|'sticker'|'forward'|'system'|'redpacket';
  timeText?: string;          // 如 "昨天 14:23"
  confidence: number;
  capturedAt: number;
  screenshotKey: string;      // MinIO 对象名，用于回放
}
```

---

## 7. 端到端 VLM 读屏（备选架构）

```
截图 → Qwen3-VL → 提示词："读出最后 3 条消息，输出 JSON"
```

| 优点 | 缺点 |
|---|---|
| 免校准、抗 UI 改版 | 延迟 0.5~2s |
| 能理解引用/图片/表情 | 会幻觉，JSON 不稳定 |
| 开发量小 | 成本高（token） |
| | 不可复现（同图不同结果） |

**建议**：不作为主链路，作为**低置信度兜底**或**校准失败时的应急模式**。

---

## 8. 性能预算（单节点，CPU-only）

| 阶段 | 目标 |
|---|---|
| 截图（DGC） | 15~30ms |
| 帧差 + pHash | 1~3ms |
| 会话列表角标扫描（20 个会话） | 5~10ms |
| 切换会话 + 渲染等待 | 150~300ms |
| 气泡分割（1 屏） | 5~10ms |
| OCR（3 条新消息，RapidOCR CPU） | 60~150ms |
| 结构化 + 去重 | 2~5ms |
| **感知合计（有新消息时）** | **~250~500ms** |
| **感知合计（无新消息帧）** | **< 5ms** |

---

## 9. 验收指标

- [ ] 空帧处理 < 5ms
- [ ] 单气泡 OCR P50 < 60ms（CPU），准确率 > 98%（标准字体）
- [ ] `[有人@我]` 检测召回 > 99%，误报 < 1%
- [ ] 气泡归属准确率 > 99%（含连续发言）
- [ ] 窗口缩放 80%~120% 后，模板命中率 > 95%
- [ ] 3.9 与 4.x 双版本模板均可命中
- [ ] 引用消息解析正确率 > 95%
- [ ] 非文本消息 100% 被识别为"非文本"，不误 OCR
