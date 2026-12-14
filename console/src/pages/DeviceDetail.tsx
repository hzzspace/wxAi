import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { Card, Tag, Space, Button, Tabs, Slider, Empty, message, Divider, Select, InputNumber } from 'antd';
import PointerCalib from '../components/PointerCalib';
import FrameView from '../components/FrameView';
import {
  ArrowLeftOutlined,
  ReloadOutlined,
  ThunderboltOutlined,
  MobileOutlined,
  SaveOutlined,
  SendOutlined,
  FullscreenOutlined,
} from '@ant-design/icons';

const API = 'http://127.0.0.1:8000/api/v1';

const ROI: { key: string; label: string; color: string }[] = [
  { key: 'title', label: '群标题', color: '#722ed1' },
  { key: 'chat', label: '聊天区', color: '#00b42a' },
  { key: 'input', label: '输入框', color: '#ff7d00' },
];

const FEATURES: { key: string; label: string }[] = [
  { key: 'listBack', label: '列表页 · 返回' },
  { key: 'listItem', label: '列表页 · 项' },
  { key: 'listSearch', label: '列表页 · 搜索' },
  { key: 'chatBack', label: '聊天页 · 返回' },
  { key: 'chatInput', label: '输入框（键盘收起）' },
  { key: 'chatSend', label: '发送（键盘收起）' },
  { key: 'chatInputKb', label: '输入框（键盘弹出）' },
  { key: 'chatSendKb', label: '发送（键盘弹出）' },
  { key: 'atBadge', label: '列表页 · @ 角标' },
];

function Dot({ ok, warn }: { ok: boolean; warn?: boolean }) {
  return (
    <span
      style={{
        display: 'inline-block',
        width: 8,
        height: 8,
        borderRadius: 4,
        background: ok ? '#00b42a' : warn ? '#ff7d00' : '#c9cdd4',
      }}
    />
  );
}

function SliderRow({
  label,
  value,
  onChange,
  tint = '#3370ff',
}: {
  label: string;
  value: number;
  onChange: (v: number) => void;
  tint?: string;
}) {
  return (
    <div style={{ marginBottom: 2 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12 }}>
        <span className="text-sub">{label}</span>
        <span className="mono">{Number(value).toFixed(3)}</span>
      </div>
      <Slider min={0} max={1} step={0.005} value={value} onChange={onChange} tooltip={{ open: false }} styles={{ track: { background: tint } }} />
    </div>
  );
}

export default function DeviceDetail() {
  const { id = '' } = useParams();
  const nav = useNavigate();
  const [status, setStatus] = useState<any>(null);
  const [control, setControl] = useState<any>(null);
  const [profile, setProfile] = useState<any>({
    title: { x: 0.22, y: 0.035, w: 0.56, h: 0.07 },
    chat: { x: 0, y: 0.1, w: 0.82, h: 0.7 },
    input: { x: 0, y: 0.8, w: 1, h: 0.1 },
    selfThreshold: 0.55,
  });
  const [features, setFeatures] = useState<Record<string, any>>({});
  const [logs, setLogs] = useState<any[]>([]);
  const [frameSrc, setFrameSrc] = useState('');
  const [latency, setLatency] = useState<number | null>(null);
  const [tabKey, setTabKey] = useState('roi');
  const [hdmi, setHdmi] = useState<any>(null);
  const [win, setWin] = useState<any>(null);
  const [hdmiScan, setHdmiScan] = useState<any[]>([]);
  const [frameCfg, setFrameCfg] = useState<{ fps: number; maxWidth: number; jpegQuality: number; codec: string; bitrate?: number }>({ fps: 30, maxWidth: 600, jpegQuality: 0.45, codec: 'auto', bitrate: 0 });
  const frameUrlRef = useRef('');

  const loadStatus = () =>
    fetch(`${API}/ios/${id}/status`).then((r) => r.json()).then((j) => {
      setStatus(j.data);
      // 断流/无帧时不要把上一帧的延迟一直挂在界面上
      if (!j.data || j.data.age == null || j.data.age > 2.5 || j.data.seq == null) setLatency(null);
    }).catch(() => undefined);
  const loadHdmi = () =>
    fetch(`${API}/hdmi/status`).then((r) => r.json()).then((j) => setHdmi(j.data)).catch(() => undefined);
  const loadWindow = () =>
    fetch(`${API}/window/status`).then((r) => r.json()).then((j) => setWin(j.data)).catch(() => undefined);
  const startWindow = async () => {
    try {
      const r = await fetch(`${API}/window/start`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title: 'Mirrorfox', fps: 60, quality: 90 }),
      });
      const j = await r.json();
      setWin(j.data);
      if (j.code === 0) message.success('已接管 Mirrorfox USB 投屏画面');
      else message.error(j.data?.error || '未找到 Mirrorfox 窗口');
    } catch {
      message.error('接管失败');
    }
  };
  const stopWindow = async () => {
    try {
      await fetch(`${API}/window/stop`, { method: 'POST' });
      message.success('已停止 USB 投屏采集');
      loadWindow();
    } catch {
      message.error('停止失败');
    }
  };
  const scanHdmi = async () => {
    try {
      const r = await fetch(`${API}/hdmi/scan`, { method: 'POST' });
      const j = await r.json();
      setHdmiScan(j.data || []);
      if (!(j.data || []).length) message.warning('没有检测到采集卡（需要 USB HDMI 采集卡）');
      else message.success(`发现 ${j.data.length} 个采集设备`);
    } catch {
      message.error('扫描失败');
    }
  };
  const startHdmi = async () => {
    try {
      const r = await fetch(`${API}/hdmi/start`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      });
      const j = await r.json();
      setHdmi(j.data);
      if (j.code === 0) message.success('HDMI 采集已启动');
      else message.error(j.data?.error || '未找到采集卡');
    } catch {
      message.error('启动失败');
    }
  };
  const stopHdmi = async () => {
    try {
      await fetch(`${API}/hdmi/stop`, { method: 'POST' });
      message.success('HDMI 采集已停止');
      loadHdmi();
    } catch {
      message.error('停止失败');
    }
  };
  const loadControl = () =>
    fetch(`${API}/control/status`).then((r) => r.json()).then((j) => setControl(j.data)).catch(() => undefined);
  const loadProfile = () =>
    fetch(`${API}/ios/profile`).then((r) => r.json()).then((j) => j.data && j.data.chat && setProfile(j.data)).catch(() => undefined);
  const loadFeatures = () =>
    fetch(`${API}/ios/features`).then((r) => r.json()).then((j) => j.data && setFeatures(j.data)).catch(() => undefined);
  const loadFrameCfg = () =>
    fetch(`${API}/ios/${id}/config`).then((r) => r.json()).then((j) => j.data && setFrameCfg(j.data)).catch(() => undefined);
  const applyFrameCfg = async () => {
    try {
      const r = await fetch(`${API}/ios/${id}/config`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(frameCfg),
      });
      const j = await r.json();
      if (j.data) setFrameCfg(j.data);
      message.success('画面参数已下发（立即生效）');
    } catch {
      message.error('下发失败');
    }
  };
  const loadLogs = () =>
    fetch(`${API}/logs?device=${encodeURIComponent(id)}&limit=100`).then((r) => r.json()).then((j) => setLogs(j.data || [])).catch(() => undefined);

  useEffect(() => {
    loadStatus();
    loadControl();
    loadProfile();
    loadFeatures();
    loadLogs();
    loadFrameCfg();
    loadHdmi();
    loadWindow();
    const t1 = setInterval(() => {
      loadStatus();
      loadControl();
      loadHdmi();
      loadWindow();
    }, 2000);
    const t2 = setInterval(loadLogs, 5000);
    return () => {
      clearInterval(t1);
      clearInterval(t2);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  const live = !!status?.frameConnected && (status?.age ?? 999) < 25;
  const esp32 = control?.esp32 || {};

  // 指针页的静态预览：只在指针页轮询；实时画面由上面的 FrameView 负责
  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      if (tabKey !== 'pointer' || document.hidden) {
        timer = setTimeout(tick, 1000);
        return;
      }
      try {
        const r = await fetch(`${API}/ios/${id}/frame.jpg?t=${Date.now()}`, { cache: 'no-store' });
        if (r.ok && alive) {
          const blob = await r.blob();
          const url = URL.createObjectURL(blob);
          const old = frameUrlRef.current;
          frameUrlRef.current = url;
          setFrameSrc(url);
          if (old) setTimeout(() => URL.revokeObjectURL(old), 800);
        }
      } catch {
        /* keep last frame */
      }
      if (alive) timer = setTimeout(tick, 800);
    };
    tick();
    return () => {
      alive = false;
      if (timer) clearTimeout(timer);
      if (frameUrlRef.current) {
        URL.revokeObjectURL(frameUrlRef.current);
        frameUrlRef.current = '';
      }
    };
  }, [id, tabKey]);

  const pcEspText = esp32.connected
    ? `已连接${esp32.ip ? ' ' + esp32.ip : ''}`
    : String(esp32.reason || '').startsWith('serial_managed')
    ? `串口 ${esp32.ip || ''}（由 agent 管理）`
    : String(esp32.reason || '').startsWith('unreachable')
    ? `PC 不可达${esp32.ip ? ' ' + esp32.ip : ''}`
    : '未连接';
  const bleText =
    esp32.ble === true ? 'BLE 已连' : esp32.ble === false ? 'BLE 断开' : esp32.connected ? '未知' : '需 PC 可达 ESP32';

  const autoCalibrate = async () => {
    try {
      const r = await fetch(`${API}/ios/${id}/autofit`, { method: 'POST' });
      const j = await r.json();
      if (j?.data?.profile) setProfile(j.data.profile);
      if (j?.data?.features) setFeatures(j.data.features);
      message.success('已按当前画面自动适配（可再微调）');
    } catch {
      message.error('自动适配失败');
    }
  };

  const saveProfile = async () => {
    try {
      await fetch(`${API}/ios/profile`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(profile),
      });
      message.success('区域校准已保存');
    } catch {
      message.error('保存失败');
    }
  };

  const saveFeatures = async () => {
    try {
      await fetch(`${API}/ios/features`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(features),
      });
      message.success('特征坐标已保存');
    } catch {
      message.error('保存失败');
    }
  };

  const sendTest = async () => {
    try {
      const r = await fetch(`${API}/ios/${id}/keyboard`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: 'wxAi 测试：链路正常。' }),
      });
      const j = await r.json();
      message.success(`已发送到 ${j?.data?.sent ?? 0} 个键盘`);
    } catch {
      message.error('发送失败：键盘未连接');
    }
  };

  const setRect = (region: string, field: string, v: number) =>
    setProfile((p: any) => ({ ...p, [region]: { ...p[region], [field]: v } }));
  const setPoint = (name: string, axis: string, v: number) =>
    setFeatures((f) => ({ ...f, [name]: { ...(f[name] || { x: 0.5, y: 0.5 }), [axis]: v } }));

  const logList = useMemo(() => logs.slice(0, 40), [logs]);

  const phone = (
    <div style={{ width: 230, margin: '0 auto' }}>
      <div style={{ position: 'relative', borderRadius: 40, padding: 9, background: '#1d1d20', boxShadow: '0 18px 40px rgba(0,0,0,.35)' }}>
        <div style={{ position: 'relative', borderRadius: 32, overflow: 'hidden', aspectRatio: '1170 / 2532', background: '#000' }}>
          <FrameView device={id || 'iphone12'} onLatency={setLatency} />
          {!live && (
            <div style={{ position: 'absolute', inset: 0, background: 'rgba(0,0,0,.55)', display: 'grid', placeItems: 'center', color: '#c9d1e3', textAlign: 'center', padding: 20 }}>
              <div>
                <MobileOutlined style={{ fontSize: 34 }} />
                <div style={{ marginTop: 8, fontSize: 12 }}>等待画面…</div>
              </div>
            </div>
          )}
          <div style={{ position: 'absolute', top: 0, left: '50%', transform: 'translateX(-50%)', width: '46%', height: 18, background: '#1d1d20', borderBottomLeftRadius: 12, borderBottomRightRadius: 12 }} />
        </div>
      </div>
      <div style={{ textAlign: 'center', marginTop: 10 }}>
        <b className="mono">{id}</b>{' '}
        <Tag color={live ? 'green' : 'default'}>{live ? 'LIVE' : '待命'}</Tag>
      </div>
    </div>
  );

  const matrix = (
    <Card size="small" title="链路状态" style={{ borderRadius: 12 }}>
      {[
        ['PC ↔ iPhone（画面）', live, live ? '实时' : status?.frameConnected ? '已连但无帧' : '未连'],
        ['PC ↔ ESP32（USB 串口）', !!esp32.connected, pcEspText],
        ['ESP32 ↔ iPhone（BLE HID）', esp32.ble === true, bleText],
        ['iPhone 键盘扩展', (status?.keyboardClients ?? 0) > 0, `${status?.keyboardClients ?? 0} 个`],
        ['iPhone 投屏线（HDMI 采集）', !!hdmi?.running, hdmi?.running ? `${hdmi.source} · ${hdmi.width}×${hdmi.height}` : (hdmi?.error || '未检测到采集卡')],
        ['USB 投屏（Mirrorfox）', !!(win?.running && !win?.error), win?.running ? (win?.error || `${win.width}×${win.height} · ${Math.round(Number(win.fps) || 0)}fps`) : (win?.error || '未接管')],
      ].map(([label, ok, text]) => (
        <div key={String(label)} style={{ display: 'flex', justifyContent: 'space-between', padding: '6px 0' }}>
          <Space><Dot ok={!!ok} warn={label === 'ESP32 ↔ iPhone（BLE HID）' && esp32.ble == null} /> {label as string}</Space>
          <span className="text-sub">{text as string}</span>
        </div>
      ))}
      <Divider style={{ margin: '8px 0' }} />
      <div className="text-sub" style={{ fontSize: 12 }}>
        画面 {status?.width && status?.height ? `${status.width}×${status.height}` : '—'} · seq {status?.seq ?? '-'} ·{' '}
        {status?.age != null ? `${Number(status.age).toFixed(1)}s 前` : '无帧'}
        {latency != null && latency >= 0 && latency < 5000 && (
          <>
            {' '}· 排队延迟{' '}
            <b style={{ color: latency < 100 ? '#00b42a' : latency < 300 ? '#ff7d00' : '#f53f3f' }}>{latency}ms</b>
          </>
        )}
        {status?.adaptive?.level > 0 && <> · 自动降档 L{status.adaptive.level}</>}
        {status?.ackRttMs != null && (
          <>
            {' '}· 回执{' '}
            <b style={{ color: status.ackRttMs < 200 ? '#00b42a' : status.ackRttMs < 500 ? '#ff7d00' : '#f53f3f' }}>
              {status.ackRttMs}ms
            </b>
          </>
        )}
        {status?.extVersion && <> · 扩展 v{status.extVersion}</>}
      </div>
      {status?.h264Unsupported && (
        <div className="text-sub" style={{ fontSize: 11, color: '#ff7d00', marginTop: 4 }}>
          当前广播扩展不支持 H.264（旧安装包），已自动用 JPEG；重新安装新版扩展可启用 H.264。
        </div>
      )}
      <Space wrap style={{ marginTop: 10 }}>
        <Button size="small" icon={<SendOutlined />} onClick={sendTest}>测试键盘</Button>
        <Button size="small" icon={<FullscreenOutlined />} onClick={() => window.open(`${API}/ios/${id}/frame.jpg?t=${Date.now()}`, '_blank')}>
          查看大图
        </Button>
        <Button size="small" icon={<ReloadOutlined />} onClick={() => { loadStatus(); loadProfile(); loadFeatures(); loadFrameCfg(); loadHdmi(); }}>刷新</Button>
      </Space>
      <Space wrap style={{ marginTop: 8 }}>
        <Button size="small" onClick={scanHdmi}>扫描采集卡</Button>
        {hdmi?.running ? (
          <Button size="small" danger onClick={stopHdmi}>关闭 HDMI</Button>
        ) : (
          <Button size="small" onClick={startHdmi}>启用 HDMI</Button>
        )}
        {hdmiScan.length > 0 && (
          <Tag color="green">采集卡 #{hdmiScan[0].index} · {hdmiScan[0].width}×{hdmiScan[0].height}</Tag>
        )}
      </Space>
      <Space wrap style={{ marginTop: 8 }}>
        {win?.running ? (
          <Button size="small" danger onClick={stopWindow}>停止 USB 投屏</Button>
        ) : (
          <Button size="small" type="primary" onClick={startWindow}>接管 USB 投屏（Mirrorfox）</Button>
        )}
        <span className="text-sub" style={{ fontSize: 11 }}>USB 直连画面，不经过 WiFi / ReplayKit</span>
      </Space>
      <Divider style={{ margin: '8px 0' }} />
      <Space wrap size={8}>
        <span className="text-sub" style={{ fontSize: 12 }}>目标参数</span>
        <Select
          size="small"
          value={frameCfg.codec || 'auto'}
          style={{ width: 150 }}
          onChange={(v) => setFrameCfg((c) => ({ ...c, codec: v }))}
          options={[
            { value: 'auto', label: '编码 自动（推荐）' },
            { value: 'h264', label: 'H.264（新版扩展）' },
            { value: 'jpeg', label: 'JPEG（旧版兼容）' },
          ]}
        />
        <Select
          size="small"
          value={frameCfg.fps}
          style={{ width: 92 }}
          onChange={(v) => setFrameCfg((c) => ({ ...c, fps: v }))}
          options={[
            { value: 15, label: '15 fps' },
            { value: 20, label: '20 fps' },
            { value: 30, label: '30 fps' },
            { value: 40, label: '40 fps' },
            { value: 50, label: '50 fps' },
            { value: 60, label: '60 fps' },
          ]}
        />
        <Select
          size="small"
          value={frameCfg.maxWidth}
          style={{ width: 110 }}
          onChange={(v) => setFrameCfg((c) => ({ ...c, maxWidth: v }))}
          options={[
            { value: 400, label: '400p' },
            { value: 480, label: '480p' },
            { value: 540, label: '540p' },
            { value: 600, label: '600p' },
            { value: 720, label: '720p' },
          ]}
        />
        <Select
          size="small"
          value={frameCfg.bitrate || 0}
          style={{ width: 138 }}
          onChange={(v) => setFrameCfg((c) => ({ ...c, bitrate: v }))}
          options={[
            { value: 0, label: '码率 自动' },
            { value: 2000000, label: '2 Mbps 省流' },
            { value: 3000000, label: '3 Mbps 高清' },
            { value: 4000000, label: '4 Mbps 最高（WiFi）' },
            { value: 6000000, label: '6 Mbps（USB）' },
          ]}
        />
        <InputNumber
          size="small"
          min={0.3}
          max={0.9}
          step={0.02}
          value={frameCfg.jpegQuality}
          onChange={(v) => setFrameCfg((c) => ({ ...c, jpegQuality: Number(v) || 0.52 }))}
          style={{ width: 78 }}
        />
        <Button size="small" type="primary" onClick={applyFrameCfg}>应用</Button>
        <Button
          size="small"
          onClick={async () => {
            const preset = { fps: 15, maxWidth: 400, jpegQuality: 0.35, codec: 'auto' };
            setFrameCfg(preset);
            await fetch(`${API}/ios/${id}/config`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify(preset),
            });
            loadFrameCfg();
            message.success('已切到低延迟预设（15fps / 400p）');
          }}
        >
          低延迟预设
        </Button>
        <span className="text-sub" style={{ fontSize: 11 }}>60fps 自动降到 480p；延迟高会自动降档</span>
      </Space>
      <div className="text-sub" style={{ fontSize: 11, marginTop: 6 }}>
        实际生效：{status?.applied?.maxWidth ?? '—'}p / {status?.applied?.fps ?? '—'}fps / q
        {status?.applied?.jpegQuality ?? '—'} / {status?.applied?.codec ?? '—'}
        {status?.adaptive?.level != null && <> · 自动档位 L{status.adaptive.level}</>}
        {status?.adaptive?.queueDelayMs != null && status.adaptive.queueDelayMs < 5000 && (
          <> · 排队 {status.adaptive.queueDelayMs}ms</>
        )}
      </div>
      {status?.src === 'usb' && (
        <div className="text-sub" style={{ fontSize: 11, marginTop: 4, color: '#00b42a' }}>
          当前画面来自 USB 直连（Mirrorfox），编码参数只影响 WiFi 备用广播。
        </div>
      )}
    </Card>
  );

  return (
    <>
      <div className="page-title">
        <div>
          <Space>
            <Button size="small" icon={<ArrowLeftOutlined />} onClick={() => nav('/devices')}>设备</Button>
            <h2 style={{ margin: 0 }}>{id}</h2>
            <Tag color={live ? 'green' : 'default'}>{live ? 'LIVE' : '待命'}</Tag>
          </Space>
          <div className="page-sub">设备详情 · 链路 / 画面 / 校准 / 日志</div>
        </div>
      </div>

      <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', alignItems: 'flex-start' }}>
        <div className="panel" style={{ padding: 18, flex: '0 0 280px' }}>{phone}</div>
        <div style={{ flex: 1, minWidth: 320 }}>{matrix}</div>
      </div>

      <div className="panel" style={{ padding: 16, marginTop: 16 }}>
        <Tabs
          activeKey={tabKey}
          onChange={setTabKey}
          items={[
            {
              key: 'roi',
              label: '区域校准',
              children: (
                <>
                  <Space style={{ marginBottom: 12 }}>
                    <Button type="primary" icon={<ThunderboltOutlined />} onClick={autoCalibrate}>
                      自动全屏适配
                    </Button>
                    <Button icon={<SaveOutlined />} onClick={saveProfile}>保存区域</Button>
                  </Space>
                  {ROI.map((r) => (
                    <Card key={r.key} size="small" title={<span style={{ color: r.color }}>{r.label}</span>} style={{ marginBottom: 12, borderRadius: 10 }}>
                      {(['x', 'y', 'w', 'h'] as const).map((f) => (
                        <SliderRow key={f} label={f.toUpperCase()} value={profile?.[r.key]?.[f] ?? 0} onChange={(v) => setRect(r.key, f, v)} tint={r.color} />
                      ))}
                    </Card>
                  ))}
                </>
              ),
            },
            {
              key: 'features',
              label: '特征校准',
              children: (
                <>
                  <Space style={{ marginBottom: 12 }}>
                    <Button type="primary" icon={<ThunderboltOutlined />} onClick={autoCalibrate}>
                      自动适配
                    </Button>
                    <Button icon={<SaveOutlined />} onClick={saveFeatures}>保存特征</Button>
                  </Space>
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill,minmax(260px,1fr))', gap: 12 }}>
                    {FEATURES.map((f) => {
                      const p = features?.[f.key] || { x: 0.5, y: 0.5 };
                      return (
                        <Card key={f.key} size="small" title={f.label} style={{ borderRadius: 10 }}>
                          <SliderRow label="X" value={p.x} onChange={(v) => setPoint(f.key, 'x', v)} />
                          <SliderRow label="Y" value={p.y} onChange={(v) => setPoint(f.key, 'y', v)} tint="#722ed1" />
                        </Card>
                      );
                    })}
                  </div>
                </>
              ),
            },
            {
              key: 'pointer',
              label: '指针校准（反@/引用）',
              children: <PointerCalib device={id || 'iphone12'} frameSrc={frameSrc} />,
            },
            {
              key: 'logs',
              label: '设备日志',
              children: logList.length === 0 ? (
                <Empty description="该设备暂无日志" />
              ) : (
                <div style={{ maxHeight: 420, overflow: 'auto' }}>
                  {logList.map((l) => (
                    <div key={l.id} style={{ display: 'flex', gap: 10, padding: '4px 0', fontFamily: 'monospace', fontSize: 12 }}>
                      <span style={{ color: 'var(--text-3)', width: 74 }}>{new Date(l.ts).toLocaleTimeString()}</span>
                      <Tag color={l.level === 'ERROR' ? 'red' : l.level === 'WARN' ? 'orange' : 'blue'} style={{ marginInlineEnd: 0 }}>{l.node}</Tag>
                      <span style={{ flex: 1 }}>{l.msg}</span>
                    </div>
                  ))}
                </div>
              ),
            },
            {
              key: 'guide',
              label: '使用步骤',
              children: (
                <div className="text-sub" style={{ lineHeight: 2 }}>
                  1. iPhone 打开 wxAi Bridge →「一键开始广播」<br />
                  2. 回微信「固件群」，保持前台<br />
                  3. iPhone 设置 → 蓝牙 → 连接 `wxAi HID`（ESP32）<br />
                  4. 微信输入框切到 wxAi Keyboard（需完全访问）<br />
                  5. 自动全屏适配 → 微调 → 保存
                </div>
              ),
            },
          ]}
        />
      </div>
    </>
  );
}
