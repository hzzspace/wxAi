import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Alert,
  Button,
  Divider,
  Drawer,
  InputNumber,
  List,
  Space,
  Switch,
  Tag,
  Tooltip,
  message,
} from 'antd';
import {
  ReloadOutlined,
  DiffOutlined,
  CheckCircleFilled,
  CloseCircleFilled,
  EyeOutlined,
  CloseOutlined,
  ScanOutlined,
} from '@ant-design/icons';

const API = 'http://127.0.0.1:8765';

type Region = {
  id: string;
  label: string;
  kind: string;
  x: number;
  y: number;
  w: number;
  h: number;
  sx: number;
  sy: number;
  score: number | null;
  exists?: boolean;
};

type Layout = Record<string, number>;

type Calib = {
  window: { hwnd: number; className: string; title: string; x: number; y: number; width: number; height: number };
  frame: { width: number; height: number };
  screen: { x: number; y: number; width: number; height: number };
  group: { title: string; name: string; members: number | null; matched: boolean; matchedName: string; triggers: string[] };
  regions: Region[];
  layout: Layout;
  settings: { read_self: boolean; allow_self_dry_run: boolean };
  capturedAt: number;
};

type Perception = {
  title: string;
  ocrMs?: number;
  nearBottom?: boolean;
  chat: { text: string; side: 'self' | 'other'; x: number; y: number; w: number; h: number; conf: number }[];
  conversations: { name: string; snippet: string; time: string; x: number; y: number; w: number; h: number }[];
};

const LAYOUT_GROUPS: { title: string; fields: [string, string][] }[] = [
  { title: '会话列表', fields: [['conv_x', 'X'], ['conv_w', '宽'], ['header_h', '顶部高']] },
  {
    title: '聊天区 / 输入区',
    fields: [
      ['chat_x', '聊天区 X'],
      ['input_from_bottom', '输入区距底'],
      ['input_h', '输入区高'],
    ],
  },
  {
    title: '发送按钮',
    fields: [
      ['send_from_right', '距右'],
      ['send_from_bottom', '距底'],
    ],
  },
  {
    title: '群标题',
    fields: [
      ['title_x', 'X'],
      ['title_y', 'Y'],
      ['title_w', '宽'],
      ['title_h', '高'],
    ],
  },
];

function buildRegions(layout: Layout, fw: number, fh: number): Region[] {
  const r = (id: string, label: string, x: number, y: number, w: number, h: number, kind = 'region'): Region => ({
    id,
    label,
    kind,
    x,
    y,
    w,
    h,
    sx: 0,
    sy: 0,
    score: null,
  });
  const sx = fw - (layout.send_from_right ?? 45);
  const sy = fh - (layout.send_from_bottom ?? 32);
  return [
    r('conv_list', '会话列表', layout.conv_x ?? 76, layout.header_h ?? 70, layout.conv_w ?? 242, fh - (layout.header_h ?? 70)),
    r('chat_area', '聊天区', layout.chat_x ?? 306, layout.header_h ?? 70, fw - (layout.chat_x ?? 306), fh - (layout.input_from_bottom ?? 195) - (layout.header_h ?? 70)),
    r('input_box', '输入框', (layout.chat_x ?? 306) + 10, fh - (layout.input_from_bottom ?? 195), fw - (layout.chat_x ?? 306) - 20, layout.input_h ?? 150),
    r('title', '群标题', layout.title_x ?? 316, layout.title_y ?? 36, Math.min(layout.title_w ?? 600, fw - (layout.title_x ?? 316)), layout.title_h ?? 40),
    r('send_btn', '发送按钮', sx - 16, sy - 16, 32, 32, 'point'),
  ];
}

function ScoreTag({ r }: { r: Region }) {
  if (r.kind === 'template') {
    return r.exists ? (
      <Tag color="blue" icon={<CheckCircleFilled />}>模板存在</Tag>
    ) : (
      <Tag color="red" icon={<CloseCircleFilled />}>未采集</Tag>
    );
  }
  return (
    <Tag color="green" icon={<CheckCircleFilled />}>
      已定位
    </Tag>
  );
}

export default function Calibration() {
  const [data, setData] = useState<Calib | null>(null);
  const [layout, setLayout] = useState<Layout>({});
  const [error, setError] = useState('');
  const [tick, setTick] = useState(0);
  const [overlayOn, setOverlayOn] = useState(false);
  const [selected, setSelected] = useState('input_box');
  const [busy, setBusy] = useState(false);
  const [readSelf, setReadSelf] = useState(false);
  const [allowSelf, setAllowSelf] = useState(false);
  const [percOpen, setPercOpen] = useState(false);
  const [perc, setPerc] = useState<Perception | null>(null);
  const [percLoading, setPercLoading] = useState(false);
  const prev = useRef<Calib | null>(null);
  const dataRef = useRef<Calib | null>(null);
  const dirty = useRef(false);

  const applyData = (d: Calib) => {
    prev.current = dataRef.current;
    dataRef.current = d;
    setData(d);
    if (!dirty.current) setLayout(d.layout || {});
    setReadSelf(!!d.settings?.read_self);
    setAllowSelf(!!d.settings?.allow_self_dry_run);
    setError('');
    setTick((x) => x + 1);
  };

  const load = async (fresh = false) => {
    try {
      const r = await fetch(`${API}/calibration${fresh ? '?fresh=1' : ''}`, { cache: 'no-store' });
      const j = await r.json();
      if (!r.ok || !j.ok) throw new Error(j.error || `HTTP ${r.status}`);
      applyData(j.data);
    } catch (e: any) {
      setError(String(e?.message || e));
    }
  };

  useEffect(() => {
    load(true);
    const t = setInterval(() => load(), 4000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const showOverlay = async () => {
    setBusy(true);
    try {
      const r = await fetch(`${API}/overlay/show`, { method: 'POST' });
      const j = await r.json();
      if (!r.ok || !j.ok) throw new Error(j.error || `HTTP ${r.status}`);
      setOverlayOn(true);
      message.success('已在微信窗口上显示校准方框');
    } catch (e: any) {
      message.error(`显示失败：${e?.message || e}`);
    } finally {
      setBusy(false);
    }
  };

  const hideOverlay = async () => {
    try {
      await fetch(`${API}/overlay/hide`, { method: 'POST' });
      setOverlayOn(false);
      message.info('已关闭桌面方框');
    } catch {
      message.error('关闭失败：校准服务未启动');
    }
  };

  const saveLayout = async () => {
    setBusy(true);
    try {
      const r = await fetch(`${API}/calibration/save`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ layout }),
      });
      const j = await r.json();
      if (!r.ok || !j.ok) throw new Error(j.error || `HTTP ${r.status}`);
      dirty.current = false;
      setLayout(j.layout);
      await load(true);
      message.success('布局已写入 calibration.json，agent 约 20 轮（6 秒）内热加载');
    } catch (e: any) {
      message.error(`保存失败：${e?.message || e}`);
    } finally {
      setBusy(false);
    }
  };

  const updateSetting = async (key: 'read_self' | 'allow_self_dry_run', value: boolean) => {
    if (key === 'read_self') setReadSelf(value);
    else setAllowSelf(value);
    try {
      const r = await fetch(`${API}/perception/settings`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ [key]: value }),
      });
      const j = await r.json();
      if (!r.ok || !j.ok) throw new Error(j.error || `HTTP ${r.status}`);
      message.success('已写入 config.json，agent 约 20 轮内热加载');
    } catch (e: any) {
      message.error(`保存失败：${e?.message || e}`);
    }
  };

  const runPerception = async () => {
    setPercLoading(true);
    try {
      const r = await fetch(`${API}/perception`, { method: 'POST' });
      const j = await r.json();
      if (!r.ok || !j.ok) throw new Error(j.error || `HTTP ${r.status}`);
      setPerc(j.data);
      setPercOpen(true);
    } catch (e: any) {
      message.error(`识别失败：${e?.message || e}`);
    } finally {
      setPercLoading(false);
    }
  };

  const compare = () => {
    if (!data || !prev.current) {
      message.info('还没有可对比的上一次采集');
      return;
    }
    const before = new Map(prev.current.regions.map((r) => [r.id, r]));
    const changed = data.regions
      .filter((r) => {
        const b = before.get(r.id);
        return b && (b.x !== r.x || b.y !== r.y || b.w !== r.w || b.h !== r.h);
      })
      .map((r) => r.label);
    if (!changed.length) message.success('与上一次采集完全一致');
    else message.warning(`变化：${changed.join('、')}`);
  };

  const fw = data?.frame.width || 1;
  const fh = data?.frame.height || 1;
  const regions = useMemo(
    () => (data && Object.keys(layout).length ? buildRegions(layout, fw, fh) : data?.regions || []),
    [data, layout, fw, fh],
  );

  return (
    <>
      <div className="page-title">
        <div>
          <h2>校准中心</h2>
          <div className="page-sub">
            真实截图 + 可编辑 ROI · 方框直接叠加到微信窗口 · 右侧自己消息默认不识别
          </div>
        </div>
        <Space>
          <Tooltip title="在微信窗口上叠加彩色方框，右上角可关闭">
            <Button type="primary" icon={<EyeOutlined />} loading={busy} onClick={showOverlay}>
              显示方框
            </Button>
          </Tooltip>
          <Button danger icon={<CloseOutlined />} disabled={!overlayOn} onClick={hideOverlay}>
            关闭方框
          </Button>
          <Button icon={<ScanOutlined />} loading={percLoading} onClick={runPerception}>
            识别自检
          </Button>
          <Button icon={<ReloadOutlined />} onClick={() => load(true)}>
            重新采集
          </Button>
          <Button icon={<DiffOutlined />} onClick={compare}>
            对比上次
          </Button>
        </Space>
      </div>

      {error && (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 16 }}
          message="校准服务未连接：127.0.0.1:8765"
          description={
            <span>
              在 <code>agent-pc</code> 目录运行：
              <code style={{ marginLeft: 6 }}>D:\python\python.exe -m agent.calib_server --config config.json</code>
              <br />
              错误：{error}
            </span>
          }
        />
      )}

      <div className="panel" style={{ padding: 16, marginBottom: 16 }}>
        <Space wrap size={[18, 8]}>
          <span className="text-sub">账号</span>
          <Tag className="mono">胡了</Tag>
          <span className="text-sub">窗口</span>
          <Tag className="mono">
            {data ? `${data.window.width}×${data.window.height} @ (${data.window.x},${data.window.y})` : '—'}
          </Tag>
          <span className="text-sub">屏幕</span>
          <Tag className="mono">{data ? `${data.screen.width}×${data.screen.height}` : '—'}</Tag>
          <span className="text-sub">群</span>
          <Tag color={data?.group.matched ? 'green' : 'red'} className="mono">
            {data?.group.title || '—'}
          </Tag>
          <span className="text-sub">触发词</span>
          <Tag className="mono">{data?.group.triggers.join(' / ') || '—'}</Tag>
        </Space>
      </div>

      <div className="calib-wrap">
        <div className="panel" style={{ padding: 16 }}>
          {data ? (
            <div style={{ position: 'relative', borderRadius: 8, overflow: 'hidden', border: '1px solid var(--border)' }}>
              <img
                src={`${API}/screenshot?t=${tick}`}
                alt="微信实时截图"
                style={{ display: 'block', width: '100%', height: 'auto' }}
              />
              {regions.map((r) => {
                if (r.kind === 'template' && !r.w) return null;
                const active = selected === r.id;
                return (
                  <div
                    key={r.id}
                    className="roi"
                    style={{
                      left: `${(r.x / fw) * 100}%`,
                      top: `${(r.y / fh) * 100}%`,
                      width: `${(r.w / fw) * 100}%`,
                      height: `${(r.h / fh) * 100}%`,
                      borderWidth: active ? 2.5 : 1.5,
                      borderColor: active ? '#f53f3f' : undefined,
                      cursor: 'pointer',
                    }}
                    onClick={() => setSelected(r.id)}
                  >
                    {r.label}
                  </div>
                );
              })}
            </div>
          ) : (
            <div style={{ height: 320, display: 'grid', placeItems: 'center' }} className="text-sub">
              等待校准服务…
            </div>
          )}

          <div className="mt-12" style={{ display: 'flex', gap: 12, flexWrap: 'wrap' }}>
            <Tag color={overlayOn ? 'green' : 'default'}>{overlayOn ? '桌面方框：显示中' : '桌面方框：已关闭'}</Tag>
            <Tag color="blue">{data ? `采集于 ${new Date(data.capturedAt).toLocaleTimeString()}` : '未采集'}</Tag>
            <Tag color={data?.group.matched ? 'green' : 'orange'}>
              {data?.group.matched ? `白名单命中：${data.group.matchedName}` : '白名单未命中'}
            </Tag>
            <Tag color={readSelf ? 'orange' : 'green'}>{readSelf ? '识别自己消息：开' : '识别自己消息：关'}</Tag>
          </div>

          <Divider style={{ margin: '14px 0' }} />
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
            <b style={{ fontSize: 14 }}>布局参数（像素）</b>
            <Space>
              <Button
                size="small"
                onClick={() => {
                  dirty.current = false;
                  if (data) setLayout(data.layout || {});
                }}
              >
                还原
              </Button>
              <Button size="small" type="primary" loading={busy} onClick={saveLayout}>
                保存布局
              </Button>
            </Space>
          </div>
          <div className="grid-4" style={{ gap: 12 }}>
            {LAYOUT_GROUPS.map((g) => (
              <div key={g.title} className="panel" style={{ padding: 10 }}>
                <div className="text-sub" style={{ marginBottom: 6 }}>
                  {g.title}
                </div>
                <Space direction="vertical" size={4} style={{ width: '100%' }}>
                  {g.fields.map(([key, label]) => (
                    <div key={key} style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                      <span style={{ fontSize: 12 }}>{label}</span>
                      <InputNumber
                        size="small"
                        min={0}
                        max={4000}
                        value={layout[key] ?? 0}
                        onChange={(v) => {
                          dirty.current = true;
                          setLayout((l) => ({ ...l, [key]: Number(v) || 0 }));
                        }}
                        style={{ width: 96 }}
                      />
                    </div>
                  ))}
                </Space>
              </div>
            ))}
          </div>

          <Alert
            className="mt-12"
            type="info"
            showIcon
            message="改完点「保存布局」"
            description="保存会写回 agent-pc/calibration.json，截图上的方框会立即按新值重画；agent 下次启动时读取同一份布局。方框含义：会话列表（蓝）/ 聊天区（绿）/ 输入框（橙）/ 群标题（紫）/ 发送按钮（红）。"
          />
        </div>

        <div>
          <div className="panel" style={{ padding: 16, marginBottom: 16 }}>
            <b style={{ fontSize: 14 }}>识别范围</b>
            <div className="text-sub" style={{ margin: '6px 0 10px' }}>
              {`右侧 = 本账号发送的消息。默认跳过，省 OCR/解析开销。`}
            </div>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
              <span>识别自己消息</span>
              <Switch checked={readSelf} onChange={(v) => updateSetting('read_self', v)} />
            </div>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <Tooltip title="仅 dry-run 生效，真实发送模式永远忽略自己消息">
                <span>dry-run 自测（允许自己消息触发）</span>
              </Tooltip>
              <Switch checked={allowSelf} onChange={(v) => updateSetting('allow_self_dry_run', v)} />
            </div>
          </div>

          <div className="panel" style={{ padding: 16 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 8 }}>
              <b style={{ fontSize: 14 }}>特征列表</b>
              <span className="text-sub" style={{ fontSize: 12 }}>
                点击查看方框
              </span>
            </div>
            {regions.map((r) => (
              <div
                className="feature-row"
                key={r.id}
                style={{
                  background: selected === r.id ? 'var(--brand-1)' : undefined,
                  cursor: 'pointer',
                  paddingLeft: 6,
                  paddingRight: 6,
                  borderRadius: 6,
                }}
                onClick={() => setSelected(r.id)}
              >
                <div>
                  <div style={{ fontWeight: 500 }}>{r.label}</div>
                  <div className="text-sub mono">
                    {r.kind === 'template'
                      ? r.exists
                        ? 'template · 已采集'
                        : 'template · 未采集'
                      : `x=${r.x} y=${r.y} w=${r.w} h=${r.h}`}
                  </div>
                </div>
                <Space size={4}>
                  <ScoreTag r={r} />
                </Space>
              </div>
            ))}

            <Divider style={{ margin: '14px 0' }} />
            <div className="text-sub" style={{ lineHeight: 1.9 }}>
              · 坐标来源：<b>agent-pc/calibration.json</b>
              <br />· 聊天区只 OCR ROI；画面没变化直接跳过
              <br />· 左侧=客户消息（触发对象），右侧=自己消息（默认跳过）
            </div>
          </div>
        </div>
      </div>

      <Drawer title="识别自检（真实 OCR）" width={640} open={percOpen} onClose={() => setPercOpen(false)}>
        {perc ? (
          <>
            <div style={{ marginBottom: 12 }}>
              <span className="text-sub">标题：</span>
              <Tag className="mono">{perc.title || '—'}</Tag>
              {perc.ocrMs ? <Tag color={perc.ocrMs > 800 ? 'orange' : 'green'}>OCR {perc.ocrMs}ms</Tag> : null}
            </div>
            {perc.nearBottom ? (
              <Alert
                type="warning"
                showIcon
                style={{ marginBottom: 12 }}
                message="聊天区底边贴住了最新消息，可能被裁掉"
                description="到「布局参数」把「输入区距底」调大（例如从 150 调到 170），让方框底边落在最新气泡下方，再点保存布局。"
              />
            ) : null}
            <b>会话列表（{perc.conversations.length}）</b>
            <List
              size="small"
              dataSource={perc.conversations}
              renderItem={(c) => (
                <List.Item>
                  <div style={{ width: '100%' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                      <b>{c.name}</b>
                      <span className="text-sub mono">{c.time}</span>
                    </div>
                    <div className="text-sub">{c.snippet || '（无片段）'}</div>
                  </div>
                </List.Item>
              )}
            />
            <Divider />
            <b>聊天区（{perc.chat.length}）</b>
            <div className="text-sub" style={{ marginBottom: 8 }}>
              左侧=客户（other），右侧=自己（self）。
            </div>
            <List
              size="small"
              dataSource={perc.chat}
              renderItem={(m) => (
                <List.Item>
                  <div style={{ width: '100%' }}>
                    <Space>
                      <Tag color={m.side === 'other' ? 'blue' : 'green'}>
                        {m.side === 'other' ? '客户' : '自己'}
                      </Tag>
                      <span className="text-sub mono" style={{ fontSize: 11 }}>
                        {`x=${m.x} y=${m.y} conf=${m.conf}`}
                      </span>
                    </Space>
                    <div style={{ whiteSpace: 'pre-wrap', marginTop: 4 }}>{m.text}</div>
                  </div>
                </List.Item>
              )}
            />
          </>
        ) : (
          <div className="text-sub">点「识别自检」获取一次真实结果</div>
        )}
      </Drawer>
    </>
  );
}
