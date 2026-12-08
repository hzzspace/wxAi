# wxAi — 微信 PC 端智能客服（硬件在环 RPA）

> 一句话定位：**使用「截图感知 + 大模型决策 + ESP32 硬件 HID 执行」的黑盒方案，在不注入、不读内存、不调用微信任何私有接口的前提下，实现微信群/单聊的 @ 触发式智能客服应答。**

---

## 0. 先看结论（TL;DR）

| 问题 | 结论 |
|---|---|
| 你的 ESP32 方案方向对不对？ | **对，而且是对的那一半。** 硬件 HID 能规避 `SendInput` 注入标记，这是纯软件 RPA 的死穴。但它**只解决"输入层"**，解决不了微信**服务端行为风控**（这才是封号主因）。 |
| 最大风险是什么？ | 不是"被检测到用了外挂"，而是**被群成员举报**和**高频/同质化群发**。服务端风控看不见你的硬件。 |
| 你方案里最需要改的三点 | ① 中文输入必须走**剪贴板 + 硬件 Ctrl+V**（HID 打不出中文）；② **@人必须点选候选浮层**，不能只打字；③ 固定坐标必须换成**锚点模板匹配 + 相对坐标**。 |
| 高并发怎么解？ | 单号单机。并发 = **账号池 × 单号安全速率**。一台 PC 一个号，一台 ESP32-S3 控一台 PC，中央调度。不要多开。 |
| 隔离怎么选？ | **L2 半隔离**：ESP32-S3 走 WiFi 收指令 + USB HID 出真实键鼠，PC 只跑一个无害的采集进程。见 `docs/14`。 |
| 怎么防 AI 乱答？ | **检索 → 受控生成 → 异源校验 → 证据不足就弃答**。价格/时效走模板槽位，订单/工单走实时 API，绝不让模型编。见 `docs/13`。 |
| 合规兜底 | 个人微信自动化违反《微信个人账号使用规范》，**有封号风险**。能上企业微信/微信客服官方 API 的场景优先走官方。本方案定位为**内部客服提效 + 人工兜底**。 |
| 文档/开发用哪个模型？ | 见 [`docs/12-模型选型建议.md`](docs/12-模型选型建议.md)。 |

---

## 1. 文档索引

| 文档 | 内容 |
|---|---|
| [01-可行性分析与风险评估](docs/01-可行性分析与风险评估.md) | 方案逐条点评、可行/不可行边界、成本与时延预算、替代方案对比 |
| [02-微信PC端风控分析与应对](docs/02-微信PC端风控分析与应对.md) | 客户端检测面矩阵、服务端风控模型、硬件方案能力边界、分档隔离策略 |
| [03-总体架构](docs/03-总体架构.md) | 七层架构、核心数据流、关键子系统、时序图 |
| [04-硬件与ESP32方案](docs/04-硬件与ESP32方案.md) | 选型（S3/P4/RP2040）、复合设备、通信协议、固件设计、故障安全 |
| [05-视觉识别与OCR](docs/05-视觉识别与OCR.md) | 两级触发、模板匹配、校准算法、OCR 选型与双引擎、消息气泡解析 |
| [06-流程引擎设计](docs/06-流程引擎设计.md) | 节点模型、DSL、断点/单步、回放、校准节点、执行语义 |
| [07-控制台前端设计](docs/07-控制台前端设计.md) | 技术选型、设计语言、页面级线框、组件清单、动效规范 |
| [08-数据模型与API](docs/08-数据模型与API.md) | ER 图、表结构、REST/WS 接口、错误码 |
| [09-并发调度与风控策略](docs/09-并发调度与风控策略.md) | 账号池、令牌桶、优先级队列、拟人化策略、容量模型 |
| [10-部署运维与合规](docs/10-部署运维与合规.md) | 部署拓扑、可观测性、告警、灾备、合规清单 |
| [11-开发路线图](docs/11-开发路线图.md) | 分阶段里程碑、验收标准、人力估算、风险登记册 |
| [12-模型选型建议](docs/12-模型选型建议.md) | 写文档/写代码/做 OCR 分别推荐什么模型 |
| [13-Zoho知识库集成与防幻觉设计](docs/13-Zoho知识库集成与防幻觉设计.md) | **核心质量线**：四层防御、三档回答、Zoho 同步、检索、校验、评测 |
| [14-隔离档位L1L2L3说明](docs/14-隔离档位L1L2L3说明.md) | 三档隔离是什么、差在哪、为什么选 L2 |
| [15-决策记录ADR](docs/15-决策记录ADR.md) | 已拍板决策 + 待确认清单 |

---

## 2. 系统全景（30 秒版）

```
┌────────────────────────── 控制台 (Web, Ant Design 5 + React Flow) ──────────────────────────┐
│  概览 · 实时日志 · 监听群组 · 流程管理(节点画布/断点/校准) · 设备 · 风控看板 · 系统设置      │
└───────────────────────────────────────┬─────────────────────────────────────────────────────┘
                                        │ REST + WebSocket
┌───────────────────────────────────────▼─────────────────────────────────────────────────────┐
│  Orchestrator（编排/调度/账号池/令牌桶/流程引擎/断点调试）                                    │
└───┬───────────────┬──────────────────────────┬───────────────────────────┬──────────────────┘
    │               │                          │                           │
┌───▼─────┐   ┌─────▼──────┐            ┌──────▼───────┐            ┌──────▼────────┐
│ Capture │   │ Perception │            │   Brain      │            │   Actuator    │
│ DXGI截屏│──▶│ 模板匹配   │───事件────▶│ 规则引擎     │───动作────▶│ ESP32 网关    │
│ 帧差/pHash│  │ OCR 双引擎 │            │ AI Agent 调用│            │ (WiFi/TCP)    │
└─────────┘   └────────────┘            └──────────────┘            └──────┬────────┘
                                                                          │ USB HID
                                                                    ┌─────▼─────┐
                                                                    │ 微信 PC   │
                                                                    │ (真实输入)│
                                                                    └───────────┘
```

---

## 3. 代码落地状态

| 模块 | 技术栈 | 状态 | 说明 |
|---|---|---|---|
| `console/` | React 18 + Vite + Ant Design 5 + @xyflow/react + ECharts | ✅ 可运行 / 可构建 | 概览、实时日志、群组、流程画布（断点/单步/时间线）、校准、设备、风控、设置 |
| `orchestrator/` | Python 3.11 + FastAPI | ✅ 可运行 | 账号池、群组、设备、告警、流程、运行、日志、指标、WebSocket、Agent 事件上报 |
| `kb/` | Python + `wxai_kb` | ✅ 45 条单测 + HTTP 服务 | 清洗、Zoho 同步适配、混合检索、T0/T1/T2/T3、护栏、异源校验、弃答 |
| `agent-pc/` | Python 3.11 + ctypes + 标准库 | ✅ 26 条单测 | 截屏、OCR、模板匹配、剪贴板、ESP32 帧协议、发送五道闸、限速熔断 |
| `firmware/esp32s3/` | ESP-IDF 5.x + TinyUSB | 🧩 工程完整，待硬件编译验证 | 复合 HID（键盘 + **绝对鼠标**）、WiFi/TCP、鉴权、断链释放 |

> 说明：固件需要 ESP-IDF 工具链，当前环境未安装，因此「代码完整」不等于「已烧录验证」。首次上机请按 `firmware/esp32s3/README.md` 的步骤编译，并先用 `status` / `ping` 验证链路，再开 `dry_run`。

---

## 4. 目录结构

```
wxAi/
├─ docs/                    # 01–15 设计与决策文档
├─ console/                 # 前端控制台（React 18 + Vite）
├─ orchestrator/            # FastAPI 编排层（当前为内存实现）
├─ kb/                      # 知识库 / 防幻觉问答（wxai_kb + service.py）
├─ agent-pc/                # L2 PC 代理（只读感知 + 调 Brain + 发指令给 ESP32）
├─ firmware/esp32s3/        # ESP32-S3 USB HID 桥（ESP-IDF）
└─ README.md
```

---

## 5. 快速开始（本机联调，不需要硬件）

准备：Python 3.11（本机 `D:\python\python.exe`）、Node 22。

```powershell
# 0) 安装依赖（--user 避免 Python 装在受保护目录）
D:\python\python.exe -m pip install --user fastapi "uvicorn[standard]" httpx

# 1) 编排层（窗口 A）
cd orchestrator
D:\python\python.exe -m uvicorn app.main:app --port 8000

# 2) 知识库 Brain（窗口 B）
cd kb
D:\python\python.exe -m uvicorn service:app --port 8100

# 3) 控制台（窗口 C）
cd console
npm.cmd install
npm.cmd run dev        # http://localhost:5173
```

验证后端：

```powershell
# 健康检查
curl http://127.0.0.1:8000/api/v1/health
curl http://127.0.0.1:8100/health

# 问答（应返回 T1 模板答案，并带 AI 标识）
curl -X POST http://127.0.0.1:8100/answer ^
  -H "Content-Type: application/json" ^
  -d "{\"question\":\"退款多久能到账？\",\"group\":\"Zoho 售后 1 群\"}"
```

`agent-pc` 端到端演练（不截屏、不连 ESP32、不发消息）：

```powershell
cd agent-pc
D:\python\python.exe -m agent.main selfcheck
D:\python\python.exe -m agent.main mock --brain http://127.0.0.1:8100
```

预期输出：退款 → `T1`；投诉 → `handoff`；Excel 导入 → `T2`；无关问题 → `abstain`。

---

## 6. 实机链路（需要 Windows + ESP32-S3）

```powershell
cd agent-pc
copy config.example.json config.json
# 编辑 config.json：esp32_host / esp32_token / 账号 / 限速

# 1) 先只读：截屏 + OCR + 定位，到发送前停住
D:\python\python.exe -m agent.main run --config config.json

# 2) 确认群名、模板、限速都正确后，才允许真实发送
D:\python\python.exe -m agent.main run --config config.json --live
```

发送前有五道闸：**群名一致 → 输入框锚点命中 → 剪贴板回读一致 → 粘贴后 OCR 校验 → 发送后输入框为空**。任一步失败都中止，不按 Enter；连续 3 次失败自动停机。

中文输入走「PC 写剪贴板 → ESP32 按 Ctrl+V」；鼠标使用绝对 HID，避免 Windows 指针加速导致点错。

---

## 7. 测试

```powershell
# 知识库（45 条）
cd kb
$env:PYTHONIOENCODING='utf-8'
D:\python\python.exe -m unittest discover -s tests -v

# PC 代理（26 条）
cd ..\agent-pc
D:\python\python.exe -m unittest discover -s tests -v

# 前端构建
cd ..\console
npm.cmd run build
```

---

## 8. 关键边界（务必先读）

- **合规**：个人微信自动化违反《微信个人账号使用规范》，有封号风险。能走企业微信/微信客服官方 API 的场景优先走官方。本方案定位为**内部客服提效 + 人工兜底**。
- **不做群发/主动营销**：只回应自己客户群里被 @ 或被触发词命中的消息。
- **AI 标识可开关，但由确定性后处理添加**：不依赖 Prompt 让模型「自觉」声明。
- **动态事实只走工具**：订单、工单、库存、保修等一律查 Zoho API，不让模型生成。
- **证据不足就弃答/转人工**：宁可少答，不可编答。

---

## 9. 文档入口

- 架构：[03-总体架构](docs/03-总体架构.md)
- 风控：[02-微信PC端风控分析与应对](docs/02-微信PC端风控分析与应对.md)
- 硬件：[04-硬件与ESP32方案](docs/04-硬件与ESP32方案.md)
- 视觉：[05-视觉识别与OCR](docs/05-视觉识别与OCR.md)
- 防幻觉（核心）：[13-Zoho知识库集成与防幻觉设计](docs/13-Zoho知识库集成与防幻觉设计.md)
- 决策记录：[15-决策记录ADR](docs/15-决策记录ADR.md)

