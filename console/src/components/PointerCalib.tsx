import { useEffect, useRef, useState } from 'react';
import type { MouseEvent as ReactMouseEvent } from 'react';
import { Button, Card, Empty, Input, InputNumber, message, Space, Table, Tag } from 'antd';
import {
  AimOutlined,
  ArrowDownOutlined,
  ArrowLeftOutlined,
  ArrowRightOutlined,
  ArrowUpOutlined,
  ReloadOutlined,
  SaveOutlined,
} from '@ant-design/icons';

const API = '/api/v1';

type Anchor = { name: string; px: number; py: number; dx: number; dy: number };

export default function PointerCalib({ device, frameSrc }: { device: string; frameSrc: string }) {
  const [anchors, setAnchors] = useState<Anchor[]>([]);
  const [dx, setDx] = useState(0);
  const [dy, setDy] = useState(0);
  const [step, setStep] = useState(8);
  const [name, setName] = useState('chatInput');
  const [px, setPx] = useState(0);
  const [py, setPy] = useState(0);
  const [online, setOnline] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [cursor, setCursor] = useState<{ x: number; y: number; width?: number; height?: number } | null>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const holdRef = useRef<number | null>(null);

  const load = () =>
    Promise.all([
      fetch(`${API}/ios/${device}/calib`).then((r) => r.json()).then((j) => setAnchors(j.data?.anchors || [])),
      fetch(`${API}/ios/${device}/pointer/state`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
        .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
        .then((j) => {
          setOnline(true);
          setDx(j.data?.dx ?? 0);
          setDy(j.data?.dy ?? 0);
        })
        .catch(() => setOnline(false)),
      fetch(`${API}/ios/${device}/cursor`, { method: 'POST' })
        .then((r) => r.json())
        .then((j) => {
          if (j.data) setCursor(j.data);
        })
        .catch(() => undefined),
    ]).catch(() => undefined);

  useEffect(() => {
    load();
    const t = setInterval(load, 4000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [device]);

  const post = async (action: string, body: any = {}) => {
    setBusy(true);
    try {
      const r = await fetch(`${API}/ios/${device}/pointer/${action}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.detail || j.error || `HTTP ${r.status}`);
      if (j.data && typeof j.data.dx === 'number') {
        setDx(j.data.dx);
        setDy(j.data.dy);
      }
      return j.data;
    } finally {
      setBusy(false);
    }
  };

  const nudge = (sx: number, sy: number) =>
    post('nudge', { dx: sx * step, dy: sy * step }).catch((e) => message.error(String(e.message || e)));

  const stopHold = () => {
    if (holdRef.current !== null) {
      window.clearInterval(holdRef.current);
      holdRef.current = null;
    }
  };

  const startHold = (sx: number, sy: number) => {
    stopHold();
    nudge(sx, sy);
    holdRef.current = window.setInterval(() => nudge(sx, sy), 140);
  };

  useEffect(() => () => stopHold(), []);

  const home = () => post('home').then(() => message.success('已归位（右上角）')).catch((e) => message.error(String(e.message || e)));

  const clickTest = () => post('click').catch((e) => message.error(String(e.message || e)));

  const autoCalib = async () => {
    setBusy(true);
    try {
      const r = await fetch(`${API}/ios/${device}/autocalib`, { method: 'POST' });
      const j = await r.json();
      if (j?.data?.ok) {
        message.success(`自动校准完成：${j.data.points} 个点`);
        load();
      } else {
        message.error(j?.data?.error || '自动校准失败（手机是否锁屏/指针隐藏？）');
      }
    } catch (e) {
      message.error(String((e as Error).message || e));
    } finally {
      setBusy(false);
    }
  };

  const record = async () => {
    if (!name.trim()) {
      message.warning('先给这个点起个名字');
      return;
    }
    let rx = px;
    let ry = py;
    if (!rx && !ry) {
      try {
        const c = await fetch(`${API}/ios/${device}/cursor`, { method: 'POST' }).then((r) => r.json());
        if (c.data) {
          rx = c.data.x;
          ry = c.data.y;
          setCursor(c.data);
        }
      } catch {
        rx = cursor?.x || 0;
        ry = cursor?.y || 0;
      }
    }
    const next = [...anchors.filter((a) => a.name !== name.trim()), { name: name.trim(), px: rx, py: ry, dx, dy }];
    const r = await fetch(`${API}/ios/${device}/calib`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        width: imgRef.current?.naturalWidth || cursor?.width || 0,
        height: imgRef.current?.naturalHeight || cursor?.height || 0,
        anchors: next,
      }),
    });
    if (r.ok) {
      setAnchors(next);
      setPx(rx);
      setPy(ry);
      message.success(`已记录 ${name}：(${rx},${ry}) → (${dx},${dy})`);
    } else {
      message.error('保存失败');
    }
  };

  const tapAnchor = (a: Anchor) =>
    post('tap_counts', { dx: a.dx, dy: a.dy }).then(() => message.success(`已点按 ${a.name}`)).catch((e) => message.error(String(e.message || e)));

  const remove = async (n: string) => {
    const r = await fetch(`${API}/ios/${device}/calib/anchor/${encodeURIComponent(n)}`, { method: 'DELETE' });
    if (r.ok) {
      setAnchors((xs) => xs.filter((x) => x.name !== n));
      message.success('已删除');
    }
  };

  const pick = (e: ReactMouseEvent<HTMLImageElement>) => {
    const img = imgRef.current;
    if (!img) return;
    const r = img.getBoundingClientRect();
    const nx = (e.clientX - r.left) / r.width;
    const ny = (e.clientY - r.top) / r.height;
    setPx(Math.round(nx * img.naturalWidth));
    setPy(Math.round(ny * img.naturalHeight));
  };

  const has = (n: string) => anchors.some((a) => a.name === n);
  const auto = anchors.some((a) => a.name.startsWith('auto_'));
  const inputReady = auto || has('inputOpen') || has('chatInput');
  const mentionReady = auto || (inputReady && has('mentionSearch') && has('mentionFirst'));
  const h = imgRef.current?.naturalHeight || 1384;
  const ys = anchors.map((a) => a.py);
  const quoteReady =
    mentionReady && ys.length > 0 && Math.min(...ys) < h * 0.4 && Math.max(...ys) > h * 0.6;

  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'minmax(260px, 340px) minmax(320px, 1fr)', gap: 16 }}>
      <Card size="small" title="预览（点选目标像素）" style={{ borderRadius: 10 }}>
        {frameSrc ? (
          <img ref={imgRef} src={frameSrc} onClick={pick} style={{ width: '100%', borderRadius: 8, cursor: 'crosshair' }} alt="preview" />
        ) : (
          <Empty description="无画面" />
        )}
        <div className="text-sub" style={{ marginTop: 8 }}>
          目标像素：<b>({px}, {py})</b>
          <Button size="small" type="link" icon={<AimOutlined />} onClick={() => { setPx(0); setPy(0); }}>
            清除
          </Button>
        </div>
      </Card>

      <div>
        <Card size="small" title="指针（相对鼠标，先归位再挪）" style={{ borderRadius: 10, marginBottom: 12 }}>
          <Space wrap style={{ marginBottom: 10 }}>
            <Tag color={online ? 'green' : 'red'}>{online ? 'ESP32 控制口在线' : '控制口离线（agent 未运行或非串口）'}</Tag>
            <span className="text-sub">当前计数：({dx}, {dy})</span>
            <span className="text-sub">指针像素：({cursor?.x ?? '-'}, {cursor?.y ?? '-'})</span>
            <Button size="small" icon={<ReloadOutlined />} onClick={load}>刷新</Button>
          </Space>
          <Space wrap style={{ marginBottom: 12 }}>
            <Button onClick={home} disabled={busy}>归位（右上角）</Button>
            <Button type="primary" onClick={autoCalib} disabled={busy}>自动校准（5 点）</Button>
            <Button onClick={clickTest} disabled={busy}>单击测试</Button>
            <span className="text-sub">步长</span>
            <InputNumber min={1} max={64} value={step} onChange={(v) => setStep(Number(v) || 8)} style={{ width: 70 }} />
          </Space>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 56px)', gap: 8, justifyContent: 'start' }}>
            <span />
            <Button icon={<ArrowUpOutlined />} onPointerDown={(e) => { e.preventDefault(); startHold(0, -1); }} onPointerUp={stopHold} onPointerLeave={stopHold} onPointerCancel={stopHold} style={{ touchAction: 'none' }} />
            <span />
            <Button icon={<ArrowLeftOutlined />} onPointerDown={(e) => { e.preventDefault(); startHold(-1, 0); }} onPointerUp={stopHold} onPointerLeave={stopHold} onPointerCancel={stopHold} style={{ touchAction: 'none' }} />
            <span />
            <Button icon={<ArrowRightOutlined />} onPointerDown={(e) => { e.preventDefault(); startHold(1, 0); }} onPointerUp={stopHold} onPointerLeave={stopHold} onPointerCancel={stopHold} style={{ touchAction: 'none' }} />
            <span />
            <Button icon={<ArrowDownOutlined />} onPointerDown={(e) => { e.preventDefault(); startHold(0, 1); }} onPointerUp={stopHold} onPointerLeave={stopHold} onPointerCancel={stopHold} style={{ touchAction: 'none' }} />
            <span />
          </div>
          <div className="text-sub" style={{ marginTop: 8 }}>
            按住方向键持续移动；不点预览也可以，记录时会自动识别当前指针像素。
          </div>
        </Card>

        <Card size="small" title="记录当前指针位置" style={{ borderRadius: 10, marginBottom: 12 }}>
          <Space wrap>
            <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="名称" style={{ width: 180 }} />
            <Button type="primary" icon={<SaveOutlined />} onClick={record} disabled={busy}>记录锚点</Button>
          </Space>
          <div className="text-sub" style={{ marginTop: 8 }}>
            点「自动校准（5 点）」即可：归位后自动采样红点，不需要手点预览。
            手动锚点只在想微调时再记；自动进群/引用已内置闭环修正。
          </div>
          <Space style={{ marginTop: 8 }} wrap>
            <Tag color={mentionReady ? 'green' : 'orange'}>
              {mentionReady ? (auto ? '反@ 自动校准就绪' : '反@ 锚点就绪') : '反@ 缺 inputOpen/Search/First'}
            </Tag>
            <Tag color={quoteReady ? 'green' : 'orange'}>{quoteReady ? '引用 映射就绪' : '引用 映射不足'}</Tag>
          </Space>
        </Card>

        <Card size="small" title={`已记录（${anchors.length}）`} style={{ borderRadius: 10 }}>
          <Table
            size="small"
            rowKey="name"
            pagination={false}
            dataSource={anchors}
            columns={[
              { title: '名称', dataIndex: 'name' },
              { title: '像素', render: (_, a) => `(${a.px},${a.py})` },
              { title: '计数', render: (_, a) => `(${a.dx},${a.dy})` },
              {
                title: '操作',
                render: (_, a) => (
                  <Space>
                    <Button size="small" onClick={() => tapAnchor(a)} disabled={busy}>点按</Button>
                    <Button size="small" danger onClick={() => remove(a.name)}>删除</Button>
                  </Space>
                ),
              },
            ]}
          />
        </Card>
      </div>
    </div>
  );
}
