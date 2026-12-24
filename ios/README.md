# wxAi iPhone 瘦客户端（v1）

> 目标：iPhone 只做 **屏幕采集 + 发帧 + 键盘注入 + 状态上报**；
> OCR / 触发 / AI / 护栏 / 校准 / 日志全部在 PC。
>
> **不录像、不写文件、不请求相册。**

## 0.5.5 更新

- 画面改由电脑 Mirrorfox USB 投屏提供；App 不再要求开启 ReplayKit 广播。
- 主机默认 192.168.1.2，自动纠正旧 USB 热点地址；键盘仍走 WiFi。
- WiFi 广播降级为备用入口。

## 0.5.2 更新

- 概览页重做：真实扩展状态、PC 往返延迟、排队延迟、实测帧率、画质、流量、四步链路自检、可操作的问题提示。
- 自动发现 PC：设置页扫描 /24 网段的 8118 端口，不需要手抄 IP。
- 广播扩展：回执只统计不阻塞（避免回执异常时卡成 0.6fps）、H.264 时间戳改为 epoch、状态写入限频 2 次/秒。
- H.264 自动协商：扩展连接时发 `hello`，服务端自动切 H.264；不支持时回退 JPEG。
- 画质预设：流畅 / 均衡 / 清晰，直接从手机下发到 PC 再热更新扩展。
- 主 App 前台常亮，不再因为自动锁屏中断操作。


## 组成

```
wxAi.app                 主 App：配置、状态、使用引导
wxAiBroadcast.appex      ReplayKit 广播扩展：抓屏 → 裁剪 → 缩放 → JPEG → WebSocket
wxAiKeyboard.appex       键盘扩展：收 PC 文本 → insertText
Shared/                  App Group 配置、协议、WebSocket 客户端
```

- App Group：`group.com.wxai.bridge`
- 默认 PC：`ws://192.168.1.2:8118`
- 帧端点：`/ws/ios/frame?token=wxai-local&device=iphone12`
- 键盘端点：`/ws/ios/keyboard?token=wxai-local&device=iphone12`

## 构建（不需要 Mac）

1. 把 `ios/` 和 `.github/workflows/ios-build.yml` 推到 GitHub 仓库。
2. Actions → `ios-build` → Run workflow。
3. 下载 artifact：`wxAi-unsigned-ipa`。
4. 用 **SideStore** 签名安装。
5. 在 iPhone 设置里信任开发者证书（如需要）。

> 这是 **unsigned IPA**，SideStore 负责签名。  
> App Extension 会随主 App 一起打包；SideStore 需要能签嵌套扩展，建议用付费开发者账号，免费账号 7 天续签。

## 使用

### 1. 主 App

- 填 PC IP：`192.168.1.2`
- 端口：`8118`
- Token：`wxai-local`（与 PC 端 `WXAI_IOS_TOKEN` 一致）
- 设置帧率、最大宽度、JPEG 质量、聊天区裁剪
- 点「测试 PC 连接」

### 2. 开始广播

1. 控制中心 → 屏幕录制 → 选择 **wxAi**
2. 开始广播
3. 回到微信「固件群」，保持前台
4. PC 控制台「设备管理」应能看到 iPhone 画面

### 3. 键盘

1. 设置 → 通用 → 键盘 → 键盘 → 添加新键盘 → **wxAi Keyboard**
2. 点 wxAi Keyboard → 打开「允许完全访问」
3. 在微信输入框切换到 wxAi Keyboard
4. PC 回复文本后，键盘扩展会 `insertText` 到输入框

> 键盘扩展只负责写文字，不能点微信「发送」；发送仍由 ESP32 BLE HID 回车/点按钮。

## 当前 v1 范围

- ✅ ReplayKit 抓屏，不落盘
- ✅ 帧率限制、帧差、ROI 裁剪、缩放、JPEG
- ✅ WebSocket 发帧 + 状态
- ✅ 键盘扩展 insertText
- ✅ 主 App 配置/状态
- ⏳ PC 端 OCR/adapter（下一步）
- ⏳ 端侧 Vision OCR（可选 v2）
- ⏳ ESP32 BLE HID 发送（独立固件）

## 常见问题

**广播扩展不出现**
- 确认主 App 已安装且至少打开过一次
- 控制中心长按录屏按钮，选择 wxAi
- 免费签名过期后需要重新签名安装

**连接不上 PC**
- iPhone 和 PC 同一局域网
- PC 防火墙放行 `8118/tcp`
- 主 App 的「测试 PC 连接」先通过
- 首次连接会弹「本地网络」权限，必须允许

**键盘不联网**
- 设置 → 通用 → 键盘 → wxAi Keyboard → 允许完全访问
- 否则 `URLSession` 无法连接

**App Group 报错**
- 免费 Apple ID 对 App Group 支持不稳定；如扩展读不到配置，建议用付费开发者账号，或把 host/port 直接写死在 `Shared/AppConfig.swift` 的默认值里

## 文件

- `project.yml`：XcodeGen 工程定义
- `Shared/AppConfig.swift`：App Group 配置
- `Shared/Models.swift`：帧/键盘协议
- `Shared/WSClient.swift`：WebSocket 客户端
- `wxAi/`：主 App
- `wxAiBroadcast/SampleHandler.swift`：抓屏发帧
- `wxAiKeyboard/KeyboardViewController.swift`：键盘注入
- `.github/workflows/ios-build.yml`：GitHub Actions 构建 unsigned IPA

<!-- rebuild trigger 2026-12-24: default port 8118 -->

<!-- rebuild trigger 2: runner capacity retry -->
