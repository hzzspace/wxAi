# orchestrator — 编排 / 调度 / 调试 API

当前是**内存实现**，用于 M0/M1 联调；接口契约与 [`docs/08-数据模型与API.md`](../docs/08-数据模型与API.md) 对齐，生产替换 PostgreSQL + Redis 即可。

## 运行

```powershell
D:\python\python.exe -m pip install --user -r requirements.txt
cd orchestrator
D:\python\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

打开 <http://127.0.0.1:8000/docs> 可交互调试。

## 能力

| 前缀 | 作用 |
|---|---|
| `GET /api/v1/health` | 健康检查 |
| `GET/POST /api/v1/accounts` | 账号池、暂停/恢复 |
| `GET/PATCH /api/v1/groups` | 群组、触发词、限速、AI 标识策略 |
| `GET/POST /api/v1/devices` | ESP32 设备、重启/OTA 占位 |
| `GET/POST /api/v1/alerts` | 告警、确认 |
| `GET/PUT/POST /api/v1/workflows` | 流程读取、草稿、发布 |
| `POST /api/v1/runs` | 启动一次模拟运行（WebSocket 推送节点进度） |
| `GET /api/v1/logs` | 最近日志（内存环形缓冲，1000 条） |
| `GET /api/v1/metrics/overview` | 概览指标 |
| `POST /api/v1/agent/event` | **agent-pc 上报**（触发/发送/中止/护栏） |
| `POST /api/v1/demo/at-event` | 演示一次完整 @ 回复链路 |
| `WS /ws` | 实时通道：`log` / `run` / `account` / `group` / `device` |

## 与 agent-pc 的契约

`agent-pc/agent/api.py` 每次动作会 POST：

```json
{
  "level": "INFO",
  "node": "执行",
  "msg": "[Zoho 售后 1 群] 已发送 tier=T1 q=退款多久",
  "account": "小助1",
  "traceId": "a1b2c3d4",
  "group": "Zoho 售后 1 群",
  "tier": "T1",
  "citations": 2
}
```

控制台通过 `/ws` 收到 `{"ch":"log","data":{...}}`，实时日志页直接渲染。

## 已知限制

- 全部数据在进程内存里，重启即清空；不适合生产。
- 流程执行是**模拟**的，尚未与 `agent-pc` 的真实节点对接。
- 无鉴权 / 无租户隔离；只监听 `127.0.0.1`，不要直接暴露公网。
