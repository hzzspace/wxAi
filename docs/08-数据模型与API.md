# 08 · 数据模型与 API

## 1. ER 概览

```
accounts ──1:1── devices(esp32)
   │
   ├──1:N── groups(监听群)
   │           └──N:1── workflows
   │
   ├──1:N── conversations ──1:N── messages ──1:1── replies
   │
   ├──1:N── calibrations(版本化)
   └──1:N── account_metrics(时序)

workflows ──1:N── workflow_versions ──1:N── runs ──1:N── node_runs
templates(特征模板库)   audit_logs   alerts   users/roles
```

---

## 2. 表结构（PostgreSQL）

> 命名：蛇形；主键 `id`；时间统一 `timestamptz`；软删除 `deleted_at`。

### 2.1 accounts

```sql
CREATE TABLE accounts (
  id            TEXT PRIMARY KEY,              -- acc_xxx
  display_name  TEXT NOT NULL,                 -- "小助1"
  wx_nickname   TEXT,                          -- 微信昵称（OCR/手填）
  wx_version    TEXT,                          -- "4.0.6"
  status        TEXT NOT NULL DEFAULT 'offline', -- offline|online|busy|paused|banned
  risk_score    SMALLINT NOT NULL DEFAULT 0,   -- 0~100
  weight        SMALLINT NOT NULL DEFAULT 50,  -- 账号权重 0~100（老号高）
  device_id     TEXT REFERENCES devices(id),
  calibration_id TEXT REFERENCES calibrations(id),
  daily_quota   INT NOT NULL DEFAULT 800,
  note          TEXT,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at    TIMESTAMPTZ
);
```

### 2.2 devices

```sql
CREATE TABLE devices (
  id            TEXT PRIMARY KEY,              -- WXAI-A1B2
  serial        TEXT UNIQUE NOT NULL,
  fw_version    TEXT,
  ip            TEXT,
  account_id    TEXT REFERENCES accounts(id),
  last_seen_at  TIMESTAMPTZ,
  status        TEXT DEFAULT 'offline',        -- offline|online|error
  rtt_ms        INT,
  cpu_pct       SMALLINT,
  config        JSONB DEFAULT '{}'             -- persona 参数等
);
```

### 2.3 groups

```sql
CREATE TABLE groups (
  id            TEXT PRIMARY KEY,
  conv_key      TEXT NOT NULL,                 -- sha1(account + title)
  title         TEXT NOT NULL,                 -- 群名
  account_id    TEXT REFERENCES accounts(id),
  workflow_id   TEXT REFERENCES workflows(id),
  trigger_mode  TEXT NOT NULL DEFAULT 'at+keyword', -- at|keyword|at+keyword|all
  keywords      TEXT[] DEFAULT '{}',
  exclude_words TEXT[] DEFAULT '{}',
  reply_style   TEXT DEFAULT 'quote',          -- quote|at
  rate_per_min  INT DEFAULT 6,
  rate_per_20s  INT DEFAULT 1,
  business_hours JSONB DEFAULT '{"start":"09:00","end":"22:00","tz":"Asia/Shanghai"}',
  enabled       BOOLEAN DEFAULT true,
  created_at    TIMESTAMPTZ DEFAULT now()
);
```

### 2.4 conversations / messages / replies

```sql
CREATE TABLE conversations (
  id          TEXT PRIMARY KEY,
  account_id  TEXT REFERENCES accounts(id),
  conv_key    TEXT NOT NULL,
  conv_type   TEXT NOT NULL,                   -- group|private
  title       TEXT,
  last_msg_at TIMESTAMPTZ,
  UNIQUE (account_id, conv_key)
);

CREATE TABLE messages (
  id           TEXT PRIMARY KEY,
  conv_id      TEXT REFERENCES conversations(id),
  fingerprint  TEXT NOT NULL,                  -- 去重
  sender       TEXT,
  is_self      BOOLEAN DEFAULT false,
  is_at_me     BOOLEAN DEFAULT false,
  text         TEXT,
  quote        JSONB,
  msg_type     TEXT DEFAULT 'text',
  confidence   REAL,
  screenshot_key TEXT,                         -- MinIO key
  captured_at  TIMESTAMPTZ,
  created_at   TIMESTAMPTZ DEFAULT now(),
  UNIQUE (conv_id, fingerprint)
);
CREATE INDEX idx_messages_conv_time ON messages(conv_id, captured_at DESC);

CREATE TABLE replies (
  id            TEXT PRIMARY KEY,
  message_id    TEXT REFERENCES messages(id),
  run_id        TEXT REFERENCES runs(id),
  text          TEXT NOT NULL,
  intent        TEXT,
  confidence    REAL,
  status        TEXT NOT NULL,                 -- queued|sent|failed|skipped|human
  sent_at       TIMESTAMPTZ,
  verify_result JSONB,
  error         TEXT
);
```

### 2.5 workflows / versions / runs

```sql
CREATE TABLE workflows (
  id          TEXT PRIMARY KEY,
  name        TEXT NOT NULL,
  description TEXT,
  status      TEXT DEFAULT 'draft',            -- draft|published|archived
  current_version INT DEFAULT 0,
  created_at  TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE workflow_versions (
  id          TEXT PRIMARY KEY,
  workflow_id TEXT REFERENCES workflows(id),
  version     INT NOT NULL,
  dsl         JSONB NOT NULL,                  -- 见 06 文档
  changelog   TEXT,
  published_at TIMESTAMPTZ,
  published_by TEXT,
  UNIQUE (workflow_id, version)
);

CREATE TABLE runs (
  id          TEXT PRIMARY KEY,
  workflow_id TEXT,
  version     INT,
  account_id  TEXT,
  conv_key    TEXT,
  trigger_msg_id TEXT,
  status      TEXT,                            -- running|paused|success|failed|aborted
  started_at  TIMESTAMPTZ,
  ended_at    TIMESTAMPTZ,
  duration_ms INT,
  error       TEXT,
  context     JSONB                            -- 运行变量快照
);

CREATE TABLE node_runs (
  id          BIGSERIAL PRIMARY KEY,
  run_id      TEXT REFERENCES runs(id),
  node_id     TEXT,
  node_kind   TEXT,
  status      TEXT,                            -- ok|error|skipped
  duration_ms INT,
  input       JSONB,
  output      JSONB,
  screenshot_key TEXT,
  error       TEXT,
  seq         INT
);
CREATE INDEX idx_node_runs_run ON node_runs(run_id, seq);
```

### 2.6 calibrations / templates

```sql
CREATE TABLE calibrations (
  id           TEXT PRIMARY KEY,
  account_id   TEXT REFERENCES accounts(id),
  wx_version   TEXT,
  screen_w     INT,
  screen_h     INT,
  dpi          INT,
  window_w     INT,
  window_h     INT,
  data         JSONB NOT NULL,                 -- {anchors, rois}
  baseline_key TEXT,                           -- 基线截图
  score        REAL,
  created_at   TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE templates (
  id         TEXT PRIMARY KEY,                 -- "btn_send@4.0.6@1x"
  feature_id TEXT NOT NULL,                    -- btn_send / at_badge_text ...
  wx_version TEXT,
  scale      REAL DEFAULT 1.0,
  image_key  TEXT NOT NULL,                    -- MinIO
  meta       JSONB,                            -- {w,h,offset}
  created_at TIMESTAMPTZ DEFAULT now()
);
```

### 2.7 运维表

```sql
CREATE TABLE alerts (
  id BIGSERIAL PRIMARY KEY,
  level TEXT NOT NULL,                         -- info|warn|error|critical
  code TEXT NOT NULL,
  account_id TEXT,
  message TEXT,
  payload JSONB,
  acked_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE audit_logs (
  id BIGSERIAL PRIMARY KEY,
  actor_id TEXT,
  action TEXT NOT NULL,
  target TEXT,
  before JSONB,
  after JSONB,
  ip TEXT,
  created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE account_metrics (
  account_id TEXT,
  ts TIMESTAMPTZ,
  sent INT, replied INT, failed INT, at_received INT,
  p95_latency_ms INT,
  PRIMARY KEY (account_id, ts)
);  -- 按天分区 / TimescaleDB 可选
```

---

## 3. REST API

前缀 `/api/v1`；鉴权 `Authorization: Bearer <jwt>`；统一响应：

```json
{ "code": 0, "data": {...}, "traceId": "..." }
```

错误：

```json
{ "code": 40021, "message": "校准分数低于阈值", "details": {"score":0.78,"threshold":0.85}, "traceId":"..." }
```

### 3.1 账号 / 设备

| Method | Path | 说明 |
|---|---|---|
| GET | `/accounts` | 列表（分页/筛选） |
| POST | `/accounts` | 新建 |
| PATCH | `/accounts/:id` | 更新 |
| POST | `/accounts/:id/pause` | 暂停 |
| POST | `/accounts/:id/resume` | 恢复 |
| GET | `/devices` | 设备列表 |
| POST | `/devices/:id/reboot` | 重启 |
| POST | `/devices/:id/ota` | OTA |
| POST | `/devices/:id/test-action` | 硬件自测（移动/点击） |
| POST | `/devices/provision` | 生成配网码 |

### 3.2 群组

| Method | Path | 说明 |
|---|---|---|
| GET | `/groups` | 列表 |
| POST | `/groups` | 新增 |
| PATCH | `/groups/:id` | 更新（触发词/限速/策略） |
| POST | `/groups/bulk` | 批量导入 |
| POST | `/groups/:id/toggle` | 启停 |
| GET | `/groups/:id/stats` | 统计 |

### 3.3 流程

| Method | Path | 说明 |
|---|---|---|
| GET | `/workflows` | 列表 |
| POST | `/workflows` | 新建 |
| GET | `/workflows/:id` | 详情（含 draft） |
| PUT | `/workflows/:id/draft` | 保存草稿（DSL） |
| POST | `/workflows/:id/publish` | 发布（生成版本） |
| POST | `/workflows/:id/rollback` | 回滚到指定版本 |
| GET | `/workflows/:id/versions` | 版本列表 |
| POST | `/workflows/:id/validate` | 校验 DSL（连线/必填/环） |
| POST | `/workflows/:id/test-node` | 单节点测试 |
| POST | `/runs` | 手动触发一次运行 |
| GET | `/runs/:id` | 运行详情（含 node_runs） |
| POST | `/runs/:id/pause` \| `/resume` \| `/stop` \| `/step` | 控制 |
| GET | `/runs/:id/replay` | 回放（dry-run） |

### 3.4 校准

| Method | Path | 说明 |
|---|---|---|
| GET | `/calibrations?accountId=` | 列表 |
| POST | `/calibrations/auto` | 自动校准（返回建议） |
| POST | `/calibrations` | 保存 |
| POST | `/calibrations/:id/validate` | 批量验证 |
| GET | `/calibrations/:id/baseline.png` | 基线截图 |
| POST | `/screenshots/capture?accountId=` | 实时截图（校准用） |
| GET | `/templates?featureId=` | 特征模板列表 |

### 3.5 日志 / 指标 / 告警

| Method | Path | 说明 |
|---|---|---|
| GET | `/logs?level=&accountId=&traceId=&from=&to=&cursor=` | 分页日志（游标） |
| GET | `/metrics/overview?range=24h` | 概览指标 |
| GET | `/metrics/accounts?range=24h` | 账号维度 |
| GET | `/metrics/risk?range=7d` | 风控指标 |
| GET | `/alerts?acked=false` | 未处理告警 |
| POST | `/alerts/:id/ack` | 确认 |

### 3.6 设置

| Method | Path | 说明 |
|---|---|---|
| GET/PUT | `/settings` | 全局设置（分 section） |
| GET/PUT | `/settings/ai` | AI Agent 配置 |
| POST | `/settings/ai/test` | 探活 |
| GET/PUT | `/settings/rate-limit` | 限速 |
| GET/PUT | `/settings/persona` | 拟人化强度 |

---

## 4. WebSocket 协议

连接：`wss://host/ws?token=<jwt>`

```ts
// 客户端 → 服务端
{ "op": "sub",   "ch": "log",    "filter": { "accountId": "acc_1", "level": "INFO" } }
{ "op": "unsub", "ch": "log" }
{ "op": "ping" }

// 服务端 → 客户端
{ "ch": "log",    "ts": 1733380000000, "data": { "level":"INFO", "accountId":"acc_1", "node":"n3", "msg":"OCR 3条", "traceId":"..." } }
{ "ch": "run",    "data": { "runId":"r1", "nodeId":"n5", "status":"running", "ms": 120 } }
{ "ch": "metric", "data": { "accountId":"acc_1", "sentPerMin": 4.2, "p95": 2100 } }
{ "ch": "alert",  "data": { "id": 12, "level":"warn", "code":"RATE_HIGH", "message":"..." } }
{ "ch": "device", "data": { "deviceId":"WXAI-A1B2", "status":"online", "rttMs": 14 } }
{ "ch": "calib",  "data": { "accountId":"acc_1", "status":"drift", "score":0.71 } }
```

限流：每连接每秒最多 200 条，超出丢弃 DEBUG 并计数。

---

## 5. 内部协议（Orchestrator ↔ agent-pc）

gRPC 或 WS + Protobuf（推荐 gRPC，强类型）：

```proto
service AgentPc {
  rpc Heartbeat(HeartbeatReq) returns (HeartbeatResp);
  rpc Capture(CaptureReq) returns (Frame);
  rpc Locate(LocateReq) returns (LocateResp);
  rpc Ocr(OcrReq) returns (OcrResp);
  rpc ReadConversation(ReadReq) returns (ConversationSnapshot);
  rpc Execute(ActionBatch) returns (ExecuteResp);
  rpc Screenshot(ScreenshotReq) returns (Frame);
}
```

`ActionBatch` 是一组原子动作，agent-pc 逐条转发给 ESP32 并逐步校验，任一失败即中断。

---

## 6. 错误码

| 段 | 含义 |
|---|---|
| 400xx | 参数/校验 |
| 401xx | 鉴权 |
| 403xx | 权限 |
| 409xx | 冲突/幂等 |
| 422xx | 业务规则 |
| 500xx | 内部错误 |

| Code | 含义 |
|---|---|
| 40021 | 校准分数低于阈值 |
| 40022 | 锚点缺失/布局漂移 |
| 40901 | 消息已处理（幂等命中） |
| 40902 | 会话锁被占用 |
| 42201 | AI 置信度过低 |
| 42202 | 输出护栏拦截 |
| 42203 | 发送校验失败 |
| 42204 | 命中转人工规则 |
| 50001 | 设备离线 |
| 50002 | 设备指令超时 |
| 50003 | OCR 服务不可用 |

---

## 7. 数据保留与隐私

| 数据 | 保留 |
|---|---|
| 消息文本 | 90 天（可配） |
| 截图 | 30 天（证据），脱敏后长期 |
| 运行 trace | 30 天 |
| 审计日志 | 1 年 |
| 账号/群配置 | 永久（软删） |

- 截图与消息含个人信息，**必须加密存储**（MinIO SSE + 访问审计）
- 导出需审批 + 水印
- 支持按 `conv_key` / 用户昵称 删除（GDPR/PIPL 合规）
