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

export default function Logs() {
  const logs = useUI((s) => s.logs);
  const paused = useUI((s) => s.logPaused);
  const setPaused = useUI((s) => s.setLogPaused);
  const clear = useUI((s) => s.clearLogs);
  const [q, setQ] = useState('');
  const [level, setLevel] = useState<string>('ALL');
  const [autoScroll, setAutoScroll] = useState(true);
  const [follow, setFollow] = useState(true);
  const boxRef = useRef<HTMLDivElement>(null);

  const filtered = useMemo(() => {
    return logs.filter((l) => {
      if (level !== 'ALL' && l.level !== level) return false;
      if (q && !(`${l.msg} ${l.account} ${l.node} ${l.traceId}`.includes(q))) return false;
      return true;
    });
  }, [logs, q, level]);

  useEffect(() => {
    if (!autoScroll || !follow) return;
    const el = boxRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [filtered, autoScroll, follow]);

  const exportLogs = () => {
    const text = filtered
      .map((l) => `${fmtTime(l.ts)} ${l.level} ${l.account} ${l.node} ${l.msg} [${l.traceId}]`)
      .join('\n');
    const blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `wxai-logs-${Date.now()}.log`;
    a.click();
    URL.revokeObjectURL(a.href);
  };

  return (
    <>
      <div className="page-title">
        <div>
          <h2>实时日志</h2>
          <div className="page-sub">
            端到端 trace 贯通 · 当前缓冲 {logs.length} 条
            {paused && (
              <Tag color="orange" style={{ marginLeft: 8 }}>
                已暂停
              </Tag>
            )}
          </div>
        </div>
        <Space>
          <Switch
            checkedChildren="自动滚动"
            unCheckedChildren="自动滚动"
            checked={autoScroll}
            onChange={setAutoScroll}
          />
          <Button
            icon={paused ? <PlayCircleOutlined /> : <PauseCircleOutlined />}
            onClick={() => setPaused(!paused)}
          >
            {paused ? '继续' : '暂停'}
          </Button>
          <Button icon={<DownloadOutlined />} onClick={exportLogs}>
            导出
          </Button>
          <Button danger icon={<DeleteOutlined />} onClick={clear}>
            清空
          </Button>
        </Space>
      </div>

      <div className="panel" style={{ overflow: 'hidden' }}>
        <div className="log-toolbar">
          <Input
            prefix={<SearchOutlined />}
            placeholder="搜索消息 / traceId / 群名"
            allowClear
            value={q}
            onChange={(e) => setQ(e.target.value)}
            style={{ width: 260 }}
          />
          <Select
            value={level}
            onChange={setLevel}
            style={{ width: 120 }}
            options={[
              { value: 'ALL', label: '全部级别' },
              ...LEVELS.map((l) => ({ value: l, label: l })),
            ]}
          />
          <Select
            value="ALL"
            style={{ width: 140 }}
            options={[
              { value: 'ALL', label: '全部账号' },
              { value: '胡了', label: '胡了' },
              { value: '系统', label: '系统' },
            ]}
          />
          <Space style={{ marginLeft: 'auto' }}>
            <Tag color="blue">共 {filtered.length} 条</Tag>
            <Switch
              checkedChildren="跟随执行"
              unCheckedChildren="跟随执行"
              checked={follow}
              onChange={setFollow}
            />
          </Space>
        </div>

        <div className="log-stream" ref={boxRef}>
          {filtered.length === 0 && (
            <Empty description="暂无日志" style={{ marginTop: 80 }} />
          )}
          {filtered.map((l) => (
            <div key={l.id} className={`log-row lv-row-${l.level}`}>
              <span className="log-time mono">{fmtTime(l.ts)}</span>
              <span className={`log-level mono lv-${l.level}`}>{l.level}</span>
              <span className="log-account">{l.account}</span>
              <span className="log-node">{l.node}</span>
              <span className="log-msg">{l.msg}</span>
              <span className="mono" style={{ color: 'var(--text-4)' }}>
                {l.traceId}
              </span>
            </div>
          ))}
        </div>

        <div
          style={{
            padding: '8px 16px',
            borderTop: '1px solid var(--border-light)',
            fontSize: 12,
            color: 'var(--text-3)',
            display: 'flex',
            justifyContent: 'space-between',
          }}
        >
          <span>
            缓冲区 {logs.length} 条 · 丢失 0 · WebSocket 已连接
          </span>
          <span>采样：DEBUG 10:1 · 保留 7 天</span>
        </div>
      </div>
    </>
  );
}
