import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Badge,
  Button,
  Card,
  Col,
  Empty,
  InputNumber,
  Row,
  Space,
  Steps,
  Switch,
  Table,
  Tag,
  Tooltip,
  Typography,
  message,
} from 'antd';
import {
  DeleteOutlined,
  ReloadOutlined,
  ThunderboltOutlined,
  ClockCircleOutlined,
} from '@ant-design/icons';
import { Popconfirm } from 'antd';

const API = 'http://127.0.0.1:8000/api/v1';

interface QItem {
  id: string;
  groupTitle: string;
  sender: string;
  text: string;
  matched: string;
  status: 'pending' | 'running' | 'done' | 'failed' | 'skipped';
  createdAt: number;
  finishedAt: number | null;
  attempts: number;
  error: string;
  reply: string;
  steps: { name: string; note: string; waitMs: number; at: number }[];
}

interface Flag {
  name: string;
  label: string;
  enabled: boolean;
  usage: number;
  implemented?: boolean;
}

const STATUS_COLOR: Record<string, string> = {
  pending: 'default',
  running: 'processing',
  done: 'success',
  failed: 'error',
  skipped: 'warning',
};

const TIMING_LABELS: Record<string, string> = {
  enterGroupMs: '进群后等待',
  waitChatMs: '等待聊天页',
  openInputMs: '唤起输入框',
  typeReplyMs: '写入前等待',
  submitMs: '发送后等待',
  backToListMs: '返回列表',
  swipeMs: '滑动一次',
  maxSwipe: '最多滑动次数',
};

export default function Inspect() {
  const [queue, setQueue] = useState<QItem[]>([]);
  const [timing, setTiming] = useState<Record<string, number>>({});
  const [flags, setFlags] = useState<Flag[]>([]);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    try {
      const [q, c] = await Promise.all([
        fetch(`${API}/inspect/queue`).then((r) => r.json()),
        fetch(`${API}/inspect/config`).then((r) => r.json()),
      ]);
      setQueue(q.data || []);
      setTiming(c.data?.timing || {});
      setFlags(c.data?.flags || []);
    } catch {
      /* offline */
    }
  }, []);

  useEffect(() => {
    setLoading(true);
    load().finally(() => setLoading(false));
    const t = setInterval(load, 2500);
    return () => clearInterval(t);
  }, [load]);

  const summary = useMemo(() => {
    const s: Record<string, number> = { pending: 0, running: 0, done: 0, failed: 0, skipped: 0 };
    queue.forEach((x) => (s[x.status] = (s[x.status] || 0) + 1));
    return s;
  }, [queue]);

  const saveTiming = async (key: string, value: number) => {
    const next = { ...timing, [key]: value };
    setTiming(next);
    try {
      await fetch(`${API}/inspect/config`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ timing: next, flags: {} }),
      });
    } catch {
      message.error('保存失败（后端未启动？）');
    }
  };

  const toggleFlag = async (name: string, enabled: boolean) => {
    setFlags((fs) => fs.map((f) => (f.name === name ? { ...f, enabled } : f)));
    try {
      const r = await fetch(`${API}/inspect/flags/${name}/toggle`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled }),
      });
      const j = await r.json();
      if (j?.data) setFlags(j.data);
    } catch {
      message.error('切换失败');
    }
  };

  const clearFinished = async () => {
    try {
      await fetch(`${API}/inspect/queue`, { method: 'DELETE' });
      message.success('已清理已完成的记录');
      load();
    } catch {
      message.error('清理失败');
    }
  };

  const clearAll = async () => {
    try {
      await fetch(`${API}/inspect/queue?all=true`, { method: 'DELETE' });
      message.success('队列已清空');
      load();
    } catch {
      message.error('清空失败');
    }
  };

  return (
    <>
      <div className="page-title">
        <div>
          <h2>巡检队列</h2>
          <div className="page-sub">白名单内每个群都是巡检目标 · 命中 [有人@我]+触发词才入队 · 有序处理并标记完成</div>
        </div>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={load} loading={loading}>
            刷新
          </Button>
          <Button icon={<DeleteOutlined />} danger onClick={clearFinished}>
            清理已完成
          </Button>
          <Popconfirm title="清空整个队列（含待处理）？" onConfirm={clearAll} okText="清空" cancelText="取消">
            <Button danger type="primary" icon={<DeleteOutlined />}>
              清空队列
            </Button>
          </Popconfirm>
        </Space>
      </div>

      <Row gutter={16} style={{ marginBottom: 16 }}>
        {[
          ['待处理', summary.pending, '#3370ff'],
          ['进行中', summary.running, '#722ed1'],
          ['已完成', summary.done, '#00b42a'],
          ['失败', summary.failed, '#f53f3f'],
          ['跳过', summary.skipped, '#ff7d00'],
        ].map(([label, value, color]) => (
          <Col span={Math.floor(24 / 5)} key={String(label)}>
            <Card size="small" bordered={false} style={{ borderRadius: 12 }}>
              <div className="text-sub">{label}</div>
              <div style={{ fontSize: 26, fontWeight: 700, color: color as string }}>{value as number}</div>
            </Card>
          </Col>
        ))}
      </Row>

      <Row gutter={16}>
        <Col xs={24} lg={15}>
          <Card
            title={
              <Space>
                <ThunderboltOutlined /> 队列
              </Space>
            }
            bordered={false}
            style={{ borderRadius: 12 }}
            styles={{ body: { padding: 0 } }}
          >
            {queue.length === 0 ? (
              <Empty
                style={{ padding: 40 }}
                description="暂无巡检任务。命中触发词后会自动入队，或在 iPhone 桥接页手动测试。"
              />
            ) : (
              <Table<QItem>
                rowKey="id"
                size="small"
                dataSource={[...queue].reverse()}
                pagination={{ pageSize: 8, size: 'small' }}
                expandable={{
                  expandedRowRender: (row) => (
                    <Steps
                      size="small"
                      direction="vertical"
                      current={row.steps.length}
                      items={row.steps.map((s) => ({
                        title: s.name,
                        description: `${s.note || ''} · 等待 ${s.waitMs}ms`,
                      }))}
                    />
                  ),
                }}
                columns={[
                  {
                    title: '状态',
                    dataIndex: 'status',
                    width: 90,
                    render: (v: string) => <Tag color={STATUS_COLOR[v]}>{v}</Tag>,
                  },
                  { title: '群', dataIndex: 'groupTitle', width: 130, ellipsis: true },
                  { title: '消息', dataIndex: 'text', ellipsis: true },
                  {
                    title: '结果',
                    dataIndex: 'reply',
                    ellipsis: true,
                    render: (v: string, r) =>
                      r.error ? (
                        <Tooltip title={r.error}>
                          <Typography.Text type="danger">失败</Typography.Text>
                        </Tooltip>
                      ) : (
                        v || '-'
                      ),
                  },
                  {
                    title: '时间',
                    dataIndex: 'createdAt',
                    width: 84,
                    render: (v: number) => new Date(v * 1000).toLocaleTimeString(),
                  },
                ]}
              />
            )}
          </Card>
        </Col>

        <Col xs={24} lg={9}>
          <Card
            title={
              <Space>
                <ClockCircleOutlined /> 步骤时序（毫秒）
              </Space>
            }
            bordered={false}
            style={{ borderRadius: 12, marginBottom: 16 }}
            size="small"
          >
            <Row gutter={[12, 10]}>
              {Object.keys(TIMING_LABELS).map((key) => (
                <Col span={12} key={key}>
                  <div className="text-sub" style={{ fontSize: 12, marginBottom: 2 }}>
                    {TIMING_LABELS[key]}
                  </div>
                  <InputNumber
                    size="small"
                    min={0}
                    step={50}
                    value={timing[key] ?? 0}
                    onChange={(v) => saveTiming(key, Number(v) || 0)}
                    style={{ width: '100%' }}
                  />
                </Col>
              ))}
            </Row>
            <div className="text-sub" style={{ fontSize: 11, marginTop: 8 }}>
              数值越大越慢越稳；实机可先按默认，出问题再调大。
            </div>
          </Card>

          <Card title="功能开关" bordered={false} style={{ borderRadius: 12 }} size="small">
            {flags.map((f) => (
              <div
                key={f.name}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  padding: '7px 0',
                  borderBottom: '1px solid var(--line, #f0f0f0)',
                }}
              >
                <Space>
                  <Badge color={f.enabled ? '#00b42a' : '#c9cdd4'} />
                  <span>{f.label}</span>
                  <Tag style={{ marginInlineEnd: 0 }}>用 {f.usage}</Tag>
                  {f.implemented === false && <Tag color="default">未接入</Tag>}
                </Space>
                <Switch
                  size="small"
                  checked={f.enabled}
                  disabled={f.implemented === false}
                  onChange={(v) => toggleFlag(f.name, v)}
                />
              </div>
            ))}
            <div className="text-sub" style={{ fontSize: 11, marginTop: 8 }}>
              「用」是该功能被真实调用的次数；标了「未接入」的开关当前不影响实机（等执行器接上），避免误以为生效。
            </div>
          </Card>
        </Col>
      </Row>
    </>
  );
}
