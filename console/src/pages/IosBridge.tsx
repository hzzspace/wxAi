import { useEffect, useMemo, useState } from 'react';
import {
  Alert,
  Button,
  Divider,
  Empty,
  Input,
  InputNumber,
  Modal,
  Space,
  Steps,
  Tag,
  Tooltip,
  message,
} from 'antd';
import {
  CheckCircleFilled,
  CloseCircleFilled,
  FullscreenOutlined,
  MobileOutlined,
  PauseCircleOutlined,
  PlayCircleOutlined,
  ReloadOutlined,
  SendOutlined,
  SettingOutlined,
} from '@ant-design/icons';

const API = 'http://127.0.0.1:8000/api/v1';

const ROI_META: { key: string; label: string; color: string }[] = [
  { key: 'title', label: '群标题', color: '#722ed1' },
  { key: 'chat', label: '聊天区', color: '#00b42a' },
  { key: 'input', label: '输入框', color: '#ff7d00' },
];

function Dot({ ok }: { ok: boolean }) {
  return ok ? (
    <CheckCircleFilled style={{ color: '#00b42a' }} />
  ) : (
    <CloseCircleFilled style={{ color: '#c9cdd4' }} />
  );
}

export default function IosBridge() {
  const [status, setStatus] = useState<any>(null);
  const [profile, setProfile] = useState<any>({
    title: { x: 0.22, y: 0.035, w: 0.56, h: 0.07 },
    chat: { x: 0.0, y: 0.1, w: 0.82, h: 0.7 },
    input: { x: 0.0, y: 0.8, w: 1.0, h: 0.1 },
    selfThreshold: 0.55,
  });
  const [tick, setTick] = useState(0);
  const [busy, setBusy] = useState('');
  const [testText, setTestText] = useState('wxAi 测试文本：链路正常。');
  const [guideOpen, setGuideOpen] = useState(false);
  const [logs, setLogs] = useState<any[]>([]);

  const loadStatus = async () => {
    try {
      const r = await fetch(`${API}/control/status`, { cache: 'no-store' });
      const j = await r.json();
      if (r.ok) setStatus(j.data);
    } catch {
      /* offline */
    }
  };

  const loadProfile = async () => {
    try {
      const r = await fetch(`${API}/ios/profile`, { cache: 'no-store' });
      const j = await r.json();
      if (r.ok && j.data && j.data.chat) setProfile(j.data);
    } catch {
      /* offline */
    }
  };

  const loadLogs = async () => {
    try {
      const r = await fetch(`${API}/logs?limit=40`, { cache: 'no-store' });
      const j = await r.json();
      if (r.ok && Array.isArray(j.data)) setLogs(j.data);
    } catch {
      /* offline */
    }
  };

  useEffect(() => {
    loadStatus();
    loadProfile();
    loadLogs();
    const t1 = setInterval(() => {
      loadStatus();
      setTick((x) => x + 1);
    }, 2000);
    const t2 = setInterval(loadLogs, 5000);
    return () => {
      clearInterval(t1);
      clearInterval(t2);
    };
  }, []);

  const post = async (path: string, body?: any) => {
    const r = await fetch(`${API}${path}`, {
      method: 'POST',
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j?.detail || `HTTP ${r.status}`);
    return j;
  };

  const startAll = async () => {
    setBusy('start');
    try {
      await post('/control/stream/start').catch(() => undefined);
      await post('/control/ios/start', { device: 'ios_app' });
      setGuideOpen(true);
      message.success('PC 侧已启动，等待 iPhone 画面');
      await loadStatus();
    } catch (e: any) {
      message.error(`启动失败：${e?.message || e}`);
    } finally {
      setBusy('');
    }
  };

  const stopAgent = async () => {
    setBusy('stop');
    try {
      await post('/control/ios/stop');
      message.info('已停止 iPhone agent');
      await loadStatus();
    } catch (e: any) {
      message.error(`停止失败：${e?.message || e}`);
    } finally {
      setBusy('');
    }
  };

  const restartAgent = async () => {
    setBusy('restart');
    try {
      await post('/control/ios/stop').catch(() => undefined);
      await new Promise((r) => setTimeout(r, 600));
      await post('/control/ios/start', { device: 'ios_app' });
      message.success('agent 已重启');
      await loadStatus();
    } catch (e: any) {
      message.error(`重启失败：${e?.message || e}`);
    } finally {
      setBusy('');
    }
  };

  const sendTest = async () => {
    try {
      const j = await post('/ios/keyboard', { text: testText });
      const n = j?.data?.sent ?? 0;
      if (n > 0) message.success(`已发送到 ${n} 个 wxAi 键盘`);
      else message.warning('没有键盘客户端；请先在微信里切到 wxAi Keyboard');
    } catch (e: any) {
      message.error(`发送失败：${e?.message || e}`);
    }
  };

  const saveProfile = async () => {
    try {
      const r = await fetch(`${API}/ios/profile`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(profile),
      });
      const j = await r.json();
      if (!r.ok) throw new Error(j?.detail || `HTTP ${r.status}`);
      message.success('校准已保存，agent 会自动热加载');
    } catch (e: any) {
      message.error(`保存失败：${e?.message || e}`);
    }
  };

  const ios = status?.ios || {};
  const agent = status?.agent || {};
  const services = status?.services || {};
  const frameOk = ios.age != null && ios.age < 8;
  const width = ios.width || 720;
  const height = ios.height || 1280;

  const lastLogs = useMemo(() => logs.slice(0, 8), [logs]);

  const updateRoi = (key: string, field: string, value: number) => {
    setProfile((p: any) => ({
      ...p,
      [key]: { ...(p[key] || {}), [field]: value },
    }));
  };

  return (
    <>
      <div className="page-title">
        <div>
          <h2>iPhone 桥接</h2>
          <div className="page-sub">
            iPhone 只发帧/注入键盘 · OCR 与 AI 在 PC · 不落盘
          </div>
        </div>
        <Space wrap>
          <Button
            type="primary"
            icon={<PlayCircleOutlined />}
            loading={busy === 'start'}
            onClick={startAll}
          >
            一键启动 PC 侧
          </Button>
          <Button icon={<PauseCircleOutlined />} loading={busy === 'stop'} onClick={stopAgent}>
            停止 Agent
          </Button>
          <Button icon={<ReloadOutlined />} loading={busy === 'restart'} onClick={restartAgent}>
            重启 Agent
          </Button>
          <Button icon={<SettingOutlined />} onClick={() => setGuideOpen(true)}>
            使用步骤
          </Button>
        </Space>
      </div>

      <div className="grid-4" style={{ marginBottom: 16 }}>
        <div className="panel" style={{ padding: 16 }}>
          <div className="text-sub">画面</div>
          <div style={{ fontSize: 22, fontWeight: 600, marginTop: 6 }}>
            {frameOk ? `${width}×${height}` : '等待中'}
          </div>
          <div className="text-sub" style={{ marginTop: 4 }}>
            {ios.age != null ? `${Number(ios.age).toFixed(1)}s 前` : '无帧'}
          </div>
        </div>
        <div className="panel" style={{ padding: 16 }}>
          <div className="text-sub">键盘扩展</div>
          <div style={{ fontSize: 22, fontWeight: 600, marginTop: 6 }}>
            {ios.keyboardClients ?? 0}
          </div>
          <div className="text-sub" style={{ marginTop: 4 }}>
            wxAi Keyboard 客户端
          </div>
        </div>
        <div className="panel" style={{ padding: 16 }}>
          <div className="text-sub">Agent</div>
          <div style={{ fontSize: 22, fontWeight: 600, marginTop: 6 }}>
            {agent.online ? '在线' : '离线'}
          </div>
          <div className="text-sub" style={{ marginTop: 4 }}>
            {agent.device || 'pc'} · {agent.dryRun ? 'dry-run' : 'LIVE'}
          </div>
        </div>
        <div className="panel" style={{ padding: 16 }}>
          <div className="text-sub">推流接收</div>
          <div style={{ fontSize: 22, fontWeight: 600, marginTop: 6 }}>
            {services.stream ? '运行中' : '未启动'}
          </div>
          <div className="text-sub" style={{ marginTop: 4 }}>
            MediaMTX / RTMP 1935
          </div>
        </div>
      </div>

      <div style={{ display: 'flex', gap: 16, alignItems: 'flex-start', flexWrap: 'wrap' }}>
        <div className="panel" style={{ flex: '1 1 520px', padding: 16, minWidth: 360 }}>
          <div className="panel-head" style={{ padding: 0, marginBottom: 10 }}>
            <span>实时画面</span>
            <Space>
              <Tag color={frameOk ? 'green' : 'default'}>{frameOk ? 'LIVE' : '等待帧'}</Tag>
              <Tooltip title="新窗口查看原图">
                <Button
                  size="small"
                  type="text"
                  icon={<FullscreenOutlined />}
                  onClick={() => window.open(`${API}/ios/frame.jpg?t=${Date.now()}`, '_blank')}
                />
              </Tooltip>
            </Space>
          </div>
          <div
            style={{
              background: '#0b0b0c',
              borderRadius: 10,
              minHeight: 360,
              display: 'grid',
              placeItems: 'center',
              overflow: 'hidden',
            }}
          >
            {frameOk ? (
              <div style={{ position: 'relative', width: '100%', maxWidth: 380 }}>
                <img
                  src={`${API}/ios/frame.jpg?t=${tick}`}
                  alt="iPhone 实时画面"
                  style={{ width: '100%', display: 'block' }}
                />
                {ROI_META.map((m) => {
                  const r = profile?.[m.key];
                  if (!r) return null;
                  return (
                    <div
                      key={m.key}
                      className="roi"
                      style={{
                        left: `${r.x * 100}%`,
                        top: `${r.y * 100}%`,
                        width: `${r.w * 100}%`,
                        height: `${r.h * 100}%`,
                        borderColor: m.color,
                        color: m.color,
                        background: `${m.color}14`,
                      }}
                    >
                      {m.label}
                    </div>
                  );
                })}
              </div>
            ) : (
              <div style={{ textAlign: 'center', padding: 30 }}>
                <MobileOutlined style={{ fontSize: 42, color: '#5c6b8a' }} />
                <div style={{ color: '#c9d1e3', marginTop: 12 }}>
                  在 iPhone 控制中心开始 wxAi 屏幕广播
                </div>
                <Button
                  type="primary"
                  style={{ marginTop: 14 }}
                  onClick={() => setGuideOpen(true)}
                >
                  查看步骤
                </Button>
              </div>
            )}
          </div>
          <div className="text-sub" style={{ marginTop: 10, fontSize: 12 }}>
            方框是 PC 侧 OCR 使用的 ROI（标题/聊天区/输入框），保存后 agent 自动热加载。
          </div>
        </div>

        <div style={{ flex: '1 1 420px', minWidth: 340, display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div className="panel" style={{ padding: 16 }}>
            <div className="panel-head" style={{ padding: 0, marginBottom: 10 }}>
              <span>服务状态</span>
              <Button size="small" type="text" icon={<ReloadOutlined />} onClick={loadStatus} />
            </div>
            {[
              ['Orchestrator', services.orchestrator],
              ['知识库', services.kb],
              ['控制台', services.console],
              ['MediaMTX', services.stream],
            ].map(([name, ok]) => (
              <div
                key={String(name)}
                style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '6px 0' }}
              >
                <Space>
                  <Dot ok={!!ok} />
                  <span>{name}</span>
                </Space>
                <span className="text-sub">{ok ? '正常' : '离线'}</span>
              </div>
            ))}
            <Divider style={{ margin: '10px 0' }} />
            <div className="text-sub" style={{ fontSize: 12 }}>
              Agent：{agent.online ? `在线（${agent.device}）` : '离线'} ·{' '}
              {agent.age != null ? `${agent.age}s 前心跳` : '无心跳'}
            </div>
          </div>

          <div className="panel" style={{ padding: 16 }}>
            <div className="panel-head" style={{ padding: 0, marginBottom: 10 }}>
              <span>键盘注入</span>
              <Tag color={(ios.keyboardClients ?? 0) > 0 ? 'blue' : 'default'}>
                {ios.keyboardClients ?? 0} 个客户端
              </Tag>
            </div>
            <Space.Compact style={{ width: '100%' }}>
              <Input
                value={testText}
                onChange={(e) => setTestText(e.target.value)}
                placeholder="发给微信输入框的文本"
              />
              <Button type="primary" icon={<SendOutlined />} onClick={sendTest}>
                发送
              </Button>
            </Space.Compact>
            <div className="text-sub" style={{ marginTop: 8, fontSize: 12 }}>
              发送前请先在微信输入框切换到 wxAi Keyboard；ESP32 负责回车发送。
            </div>
          </div>

          <div className="panel" style={{ padding: 16 }}>
            <div className="panel-head" style={{ padding: 0, marginBottom: 10 }}>
              <span>iPhone 校准</span>
              <Button size="small" type="primary" onClick={saveProfile}>
                保存
              </Button>
            </div>
            {ROI_META.map((m) => (
              <div key={m.key} style={{ marginBottom: 10 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
                  <span style={{ width: 8, height: 8, borderRadius: 2, background: m.color }} />
                  <b style={{ fontSize: 13 }}>{m.label}</b>
                </div>
                <Space size={6} wrap>
                  {(['x', 'y', 'w', 'h'] as const).map((f) => (
                    <InputNumber
                      key={f}
                      size="small"
                      min={0}
                      max={1}
                      step={0.01}
                      value={profile?.[m.key]?.[f] ?? 0}
                      onChange={(v) => updateRoi(m.key, f, Number(v) || 0)}
                      prefix={<span style={{ color: 'var(--text-3)' }}>{f.toUpperCase()}</span>}
                      precision={2}
                      style={{ width: 108 }}
                    />
                  ))}
                </Space>
              </div>
            ))}
          </div>
        </div>
      </div>

      <div className="panel" style={{ padding: 16, marginTop: 16 }}>
        <div className="panel-head" style={{ padding: 0, marginBottom: 10 }}>
          <span>最近日志</span>
          <a href="/logs">查看全部</a>
        </div>
        {lastLogs.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无日志" />
        ) : (
          lastLogs.map((l) => (
            <div
              key={l.id}
              style={{ display: 'flex', gap: 10, padding: '4px 0', fontFamily: 'monospace', fontSize: 12 }}
            >
              <span style={{ color: 'var(--text-3)', width: 74 }}>
                {new Date(l.ts).toLocaleTimeString()}
              </span>
              <Tag
                color={l.level === 'ERROR' ? 'red' : l.level === 'WARN' ? 'orange' : 'blue'}
                style={{ marginInlineEnd: 0 }}
              >
                {l.node}
              </Tag>
              <span style={{ flex: 1 }}>{l.msg}</span>
            </div>
          ))
        )}
      </div>

      <Modal
        title="iPhone 使用步骤"
        open={guideOpen}
        onCancel={() => setGuideOpen(false)}
        footer={[
          <Button key="close" onClick={() => setGuideOpen(false)}>
            关闭
          </Button>,
          <Button key="check" type="primary" onClick={loadStatus}>
            检查连接
          </Button>,
        ]}
      >
        <Alert
          type="info"
          showIcon
          message="iOS 不允许网页启动录屏；必须由你在 iPhone 上开始广播。"
          style={{ marginBottom: 16 }}
        />
        <Steps
          direction="vertical"
          size="small"
          current={frameOk ? 2 : 1}
          items={[
            { title: 'PC 侧已启动', description: 'Orchestrator / MediaMTX / agent' },
            {
              title: 'iPhone 开始广播',
              description: '控制中心 → 屏幕录制 → 选择 wxAi → 开始广播',
            },
            {
              title: '回到微信「固件群」',
              description: '保持前台，等待 PC 收到第一帧',
            },
            {
              title: '切换 wxAi Keyboard',
              description: '微信输入框 → 键盘 → wxAi Keyboard（需完全访问）',
            },
          ]}
        />
        <div className="text-sub" style={{ marginTop: 12 }}>
          当前画面：{frameOk ? '已连接' : '等待中'} · 键盘：{ios.keyboardClients ?? 0} 个
        </div>
      </Modal>
    </>
  );
}
