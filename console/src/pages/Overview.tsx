import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Card, Col, Row, Tag, Space, Empty, Button } from 'antd';
import { MobileOutlined, ThunderboltOutlined, ReloadOutlined } from '@ant-design/icons';

const API = 'http://127.0.0.1:8000/api/v1';

function Dot({ ok, warn }: { ok: boolean; warn?: boolean }) {
  return (
    <span
      className="status-dot"
      style={{ background: ok ? '#00b42a' : warn ? '#ff7d00' : '#c9cdd4', display: 'inline-block', width: 8, height: 8, borderRadius: 4 }}
    />
  );
}

export default function Overview() {
  const nav = useNavigate();
  const [devices, setDevices] = useState<any[]>([]);
  const [control, setControl] = useState<any>(null);
  const [stats, setStats] = useState<any>(null);
  const [summary, setSummary] = useState<any>(null);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const [d, c, s, q] = await Promise.all([
          fetch(`${API}/ios/devices`).then((r) => r.json()),
          fetch(`${API}/control/status`).then((r) => r.json()),
          fetch(`${API}/logs/stats`).then((r) => r.json()),
          fetch(`${API}/inspect/summary`).then((r) => r.json()),
        ]);
        if (!alive) return;
        setDevices(Array.isArray(d.data) ? d.data : []);
        setControl(c.data);
        setStats(s.data);
        setSummary(q.data);
      } catch {
        /* offline */
      }
    };
    load();
    const t = setInterval(load, 3000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, []);

  const liveDevices = devices.filter((x) => x.frameConnected && (x.age ?? 999) < 10);
  const esp32 = control?.esp32 || {};

  return (
    <>
      <div className="page-title">
        <div>
          <h2>总览</h2>
          <div className="page-sub">单/多 iPhone · PC —WiFi→ ESP32 —BLE→ iPhone · 全链路状态</div>
        </div>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={() => nav('/devices')}>
            设备列表
          </Button>
        </Space>
      </div>

      <Row gutter={16} style={{ marginBottom: 16 }}>
        {[
          ['iPhone 直播中', `${liveDevices.length}/${devices.length}`, '#00b42a'],
          ['PC ↔ ESP32', esp32.connected ? '已连接' : '未连接', esp32.connected ? '#00b42a' : '#f53f3f'],
          ['ESP32 ↔ iPhone', esp32.ble === true ? 'BLE 已连' : esp32.ble === false ? 'BLE 断开' : '未知', esp32.ble ? '#00b42a' : '#ff7d00'],
          ['巡检待处理', `${summary?.pending ?? 0}`, '#3370ff'],
        ].map(([label, value, color]) => (
          <Col span={6} key={String(label)}>
            <Card size="small" style={{ borderRadius: 12 }}>
              <div className="text-sub">{label}</div>
              <div style={{ fontSize: 24, fontWeight: 700, color: color as string }}>{value as string}</div>
            </Card>
          </Col>
        ))}
      </Row>

      <Row gutter={16}>
        <Col xs={24} lg={16}>
          <Card
            title="iPhone 设备"
            style={{ borderRadius: 12 }}
            extra={<a onClick={() => nav('/devices')}>全部设备 →</a>}
          >
            {devices.length === 0 ? (
              <Empty description="暂无 iPhone 上报。在 iPhone 上打开 wxAi Bridge 开始广播。" style={{ padding: 24 }} />
            ) : (
              <Row gutter={[12, 12]}>
                {devices.map((d) => {
                  const live = d.frameConnected && (d.age ?? 999) < 10;
                  return (
                    <Col span={8} key={d.id}>
                      <div
                        className="panel"
                        style={{ padding: 14, cursor: 'pointer', borderRadius: 12 }}
                        onClick={() => nav(`/devices/${d.id}`)}
                      >
                        <Space>
                          <MobileOutlined style={{ color: live ? '#00b42a' : '#86909c' }} />
                          <b className="mono">{d.id}</b>
                        </Space>
                        <div className="text-sub" style={{ marginTop: 8, fontSize: 12 }}>
                          {live ? `画面 ${d.width}×${d.height} · ${Number(d.age).toFixed(1)}s` : '无画面'}
                        </div>
                        <div className="text-sub" style={{ fontSize: 12 }}>
                          键盘 {d.keyboardClients ?? 0} · seq {d.seq ?? '-'}
                        </div>
                        <Tag color={live ? 'green' : 'default'} style={{ marginTop: 8 }}>
                          {live ? 'LIVE' : '待命'}
                        </Tag>
                      </div>
                    </Col>
                  );
                })}
              </Row>
            )}
          </Card>

          <Card title="最近错误" style={{ borderRadius: 12, marginTop: 16 }}>
            {(stats?.recentErrors || []).length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无错误" />
            ) : (
              (stats.recentErrors || []).slice().reverse().slice(0, 8).map((l: any) => (
                <div key={l.id} style={{ display: 'flex', gap: 8, padding: '4px 0', fontFamily: 'monospace', fontSize: 12 }}>
                  <Tag color="red" style={{ marginInlineEnd: 0 }}>{l.device || l.node}</Tag>
                  <span style={{ flex: 1 }}>{l.msg}</span>
                </div>
              ))
            )}
          </Card>
        </Col>

        <Col xs={24} lg={8}>
          <Card title="链路与服务" style={{ borderRadius: 12 }}>
            {[
              ['Orchestrator', control?.services?.orchestrator],
              ['知识库', control?.services?.kb],
              ['控制台', control?.services?.console],
              ['推流接收', control?.services?.stream],
            ].map(([name, ok]) => (
              <div key={String(name)} style={{ display: 'flex', justifyContent: 'space-between', padding: '6px 0' }}>
                <Space><Dot ok={!!ok} /> {name as string}</Space>
                <span className="text-sub">{ok ? '正常' : '离线'}</span>
              </div>
            ))}
            <div className="panel-head" style={{ padding: 0, marginTop: 12, marginBottom: 6 }}>链路</div>
            <div style={{ display: 'flex', justifyContent: 'space-between', padding: '4px 0' }}>
              <Space><Dot ok={!!esp32.connected} /> PC ↔ ESP32</Space>
              <span className="text-sub">{esp32.connected ? 'WiFi/TCP' : '未连'}</span>
            </div>
            <div style={{ display: 'flex', justifyContent: 'space-between', padding: '4px 0' }}>
              <Space><Dot ok={esp32.ble === true} warn={esp32.ble == null} /> ESP32 ↔ iPhone</Space>
              <span className="text-sub">{esp32.ble === true ? 'BLE HID' : esp32.ble === false ? '断开' : '未知'}</span>
            </div>
            <div className="panel-head" style={{ padding: 0, marginTop: 12, marginBottom: 6 }}>巡检队列</div>
            <Space wrap>
              <Tag color="blue">待处理 {summary?.pending ?? 0}</Tag>
              <Tag color="green">完成 {summary?.done ?? 0}</Tag>
              <Tag color="red">失败 {summary?.failed ?? 0}</Tag>
              <Button size="small" type="link" onClick={() => nav('/inspect')} icon={<ThunderboltOutlined />}>
                去队列
              </Button>
            </Space>
          </Card>

          <Card title="日志概览" style={{ borderRadius: 12, marginTop: 16 }}>
            <Space wrap>
              {Object.entries(stats?.byLevel || {}).map(([k, v]) => (
                <Tag key={k} color={k === 'ERROR' ? 'red' : k === 'WARN' ? 'orange' : 'blue'}>
                  {k} {v as number}
                </Tag>
              ))}
            </Space>
            <div style={{ marginTop: 10 }}>
              <Button size="small" type="link" onClick={() => nav('/logs/board')}>
                日志看板 →
              </Button>
              <Button size="small" type="link" onClick={() => nav('/logs')}>
                实时日志 →
              </Button>
            </div>
          </Card>
        </Col>
      </Row>
    </>
  );
}
