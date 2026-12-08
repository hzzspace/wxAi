import { useEffect, useMemo, useRef, useState } from 'react';
import { Input, Select, Switch, Button, Space, Tag, Empty } from 'antd';
import {
  PauseCircleOutlined,
  PlayCircleOutlined,
  DeleteOutlined,
  DownloadOutlined,
  SearchOutlined,
} from '@ant-design/icons';
import { fmtTime, useUI, type LogLevel } from '../store';

const LEVELS: LogLevel[] = ['DEBUG', 'INFO', 'WARN', 'ERROR'];
const API = 'http://127.0.0.1:8000/api/v1';

export default function Logs() {
  const logs = useUI((s) => s.logs);
  const paused = useUI((s) => s.logPaused);
  const setPaused = useUI((s) => s.setLogPaused);
  const clear = useUI((s) => s.clearLogs);
  const realtime = useUI((s) => s.realtime);
  const [q, setQ] = useState('');
  const [level, setLevel] = useState<string>('ALL');
  const [device, setDevice] = useState<string>('ALL');
  const [autoScroll, setAutoScroll] = useState(true);
  const [follow, setFollow] = useState(true);
  const [stats, setStats] = useState<any>({ total: 0, byLevel: {} });
  const [devices, setDevices] = useState<string[]>([]);
  const boxRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const load = async () => {
      try {
        const [s, d] = await Promise.all([
          fetch(`${API}/logs/stats`).then((r) => r.json()),
          fetch(`${API}/ios/devices`).then((r) => r.json()),
        ]);
        if (s?.data) setStats(s.data);
        if (Array.isArray(d?.data)) setDevices(d.data.map((x: any) => x.id));
      } catch {
        /* offline */
      }
    };
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, []);

  const filtered = useMemo(() => {
    return logs.filter((l) => {
      const dev = (l as any).device || l.account;
      if (device !== 'ALL' && dev !== device) return false;
      if (level !== 'ALL' && l.level !== level) return false;
      if (q && !`${l.msg} ${l.account} ${l.node} ${l.traceId} ${dev}`.includes(q)) return false;
      return true;
    });
  }, [logs, q, level, device]);

  useEffect(() => {
    if (!autoScroll || !follow) return;
    const el = boxRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [filtered, autoScroll, follow]);

  const exportLogs = () => {
    const text = filtered
      .map((l) => `${fmtTime(l.ts)} ${l.level} ${(l as any).device || l.account} ${l.node} ${l.msg} [${l.traceId}]`)
      .join('\n');
    const blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `wxai-logs-${Date.now()}.log`;
    a.click();
    URL.revokeObjectURL(a.href);
  };

  const lv = stats.byLevel || {};

  return (
    <>
      <div className="page-title">
        <div>
          <h2>日志</h2>
          <div className="page-sub">实时流 + 聚合概览 · 缓冲 {logs.length} 条 · {realtime === 'online' ? 'WebSocket 已连接' : 'WebSocket 未连接'}</div>
        </div>
        <Space>
          <Button icon={paused ? <PlayCircleOutlined /> : <PauseCircleOutlined />} onClick={() => setPaused(!paused)}>
            {paused ? '继续' : '暂停'}
          </Button>
          <Button icon={<DownloadOutlined />} onClick={exportLogs}>导出</Button>
          <Button danger icon={<DeleteOutlined />} onClick={clear}>清空</Button>
        </Space>
      </div>

      <div className="panel" style={{ padding: '10px 16px', marginBottom: 12, display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
        <Tag color="blue">总数 {stats.total ?? 0}</Tag>
        <Tag>INFO {lv.INFO ?? 0}</Tag>
        <Tag color="orange">WARN {lv.WARN ?? 0}</Tag>
        <Tag color="red">ERROR {(lv.ERROR ?? 0) + (lv.CRITICAL ?? 0)}</Tag>
        <span style={{ flex: 1 }} />
        <Switch checkedChildren="自动滚动" unCheckedChildren="自动滚动" checked={autoScroll} onChange={setAutoScroll} />
        <Switch checkedChildren="跟随" unCheckedChildren="跟随" checked={follow} onChange={setFollow} />
      </div>

      <div className="panel" style={{ overflow: 'hidden' }}>
        <div className="log-toolbar">
          <Input
            prefix={<SearchOutlined />}
            placeholder="搜索消息 / traceId / 群名"
            allowClear
            value={q}
            onChange={(e) => setQ(e.target.value)}
            style={{ width: 240 }}
          />
          <Select
            value={device}
            onChange={setDevice}
            style={{ width: 150 }}
            options={[{ value: 'ALL', label: '全部设备' }, ...devices.map((d) => ({ value: d, label: d }))]}
          />
          <Select
            value={level}
            onChange={setLevel}
            style={{ width: 120 }}
            options={[{ value: 'ALL', label: '全部级别' }, ...LEVELS.map((l) => ({ value: l, label: l }))]}
          />
          <Space style={{ marginLeft: 'auto' }}>
            <Tag color="blue">共 {filtered.length} 条</Tag>
          </Space>
        </div>

        <div className="log-stream" ref={boxRef}>
          {filtered.length === 0 && <Empty description="暂无日志" style={{ marginTop: 80 }} />}
          {filtered.map((l) => (
            <div key={l.id} className={`log-row lv-row-${l.level}`}>
              <span className="log-time mono">{fmtTime(l.ts)}</span>
              <span className={`log-level mono lv-${l.level}`}>{l.level}</span>
              <span className="log-account">{(l as any).device || l.account}</span>
              <span className="log-node">{l.node}</span>
              <span className="log-msg">{l.msg}</span>
              <span className="mono" style={{ color: 'var(--text-4)' }}>{l.traceId}</span>
            </div>
          ))}
        </div>
      </div>
    </>
  );
}
