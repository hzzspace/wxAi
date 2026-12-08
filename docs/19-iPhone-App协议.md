# 19 · iPhone 瘦客户端协议（v1）

> iPhone 只发帧/状态/键盘；OCR、触发、AI、校准在 PC。
> 传输：WebSocket（JSON 文本），不走 RTMP/MediaMTX。

## 1. 帧上报

`ws://<PC>:8000/ws/ios/frame?token=wxai-local&device=iphone12`

PC → iPhone：无（单向）
iPhone → PC：

```json
{
  "type": "frame",
  "device": "iphone12",
  "seq": 12,
  "ts": 1796706399281,
  "width": 720,
  "height": 1024,
  "cropX": 0.0,
  "cropY": 0.05,
  "cropW": 1.0,
  "cropH": 0.8,
  "jpeg": "<base64>",
  "note": null
}
```

- `width/height` 是 **裁剪并缩放后** 的 JPEG 尺寸。
- `crop*` 是相对原始屏幕的归一化裁剪框，PC 用它把 ROI 映射回原屏幕坐标。
- 帧率默认 5fps；画面无变化时不发，最多 5 秒补一帧。
- 不写磁盘；断线只丢帧，不缓存。

## 2. 状态

`GET /api/v1/ios/status`

```json
{
  "code": 0,
  "data": {
    "frameConnected": true,
    "keyboardClients": 1,
    "device": "iphone12",
    "seq": 12,
    "width": 720,
    "height": 1024,
    "bytes": 48213,
    "age": 0.42,
    "receivedAt": 1796706399.28
  }
}
```

`GET /api/v1/ios/frame.jpg` 返回最近一帧 JPEG。

## 3. 键盘注入

`ws://<PC>:8000/ws/ios/keyboard?token=wxai-local&device=iphone12`

PC → iPhone：

```json
{"type": "insert", "text": "当前版本 V1"}
{"type": "send"}
{"type": "delete"}
```

- `insert`：`textDocumentProxy.insertText`
- `send`：插入换行（测试微信回车是否发送）
- `delete`：退格

PC 调用：

`POST /api/v1/ios/keyboard`

```json
{"text": "当前版本 V1"}
```

返回：

```json
{"code": 0, "data": {"sent": 1}}
```

## 4. 鉴权

- 查询参数 `token`，默认 `wxai-local`；PC 环境变量 `WXAI_IOS_TOKEN` 可改。
- 不匹配直接关闭 WebSocket（1008）。
- 仅局域网使用，不要暴露到公网。

## 5. 延迟预算（v1）

| 环节 | 预估 |
|---|---|
| ReplayKit 帧 | 16~33ms |
| JPEG 编码 | 20~50ms |
| WiFi | 5~30ms |
| PC 解码 | 5~15ms |
| PC OCR（ROI） | 150~300ms |
| 决策/护栏 | 20~100ms |
| 键盘注入/ESP32 回车 | 50~150ms |
| **合计** | **约 300~600ms** |

## 6. PC 侧接入（下一步）

- `ios_app` adapter：读最新帧 → 转 `Frame` → 复用现有 OCR/布局/快捷回复/AI。
- 回复：`POST /api/v1/ios/keyboard` + ESP32 BLE HID 回车/点发送。
- 控制台设备页已能预览最新帧与键盘客户端数。
