import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Card, Col, Row, Tag, Space, Empty, Button, Divider } from 'antd';
import { ReloadOutlined, FileTextOutlined } from '@ant-design/icons';

const API = 'http://127.0.0.1:8000/api/v1';

export default function LogsBoard() {
  const nav = useNavigate();
  const [stats, setStats] = useState<any>({ total: 0, byLevel: {}, byDevice: {}, recentErrors: [] });

  const load = () =>
    fetch(`${API}/logs/stats`)
      .then((r) => r.json())
      .then((j) => j.data && setStats(j.data))
      .catch(() => undefined);

  useEffect(() => {
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, []);

  const lv = stats.byLevel || {};

  return (
    <>
      <div className="page-title">
        <div>
          <h2>日志看板</h2>
          <div className="page-sub">全局聚合：按级别 / 按设备 / 最近错误 · 详细逐条见「实时日志」</div>
        </div>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>
          <Button type="primary" icon={<FileTextOutlined />} onClick={() => nav('/logs')}>实时日志</Button>
        </Space>
      </div>

      <Row gutter={16} style={{ marginBottom: 16 }}>
        {[
          ['总数', stats.total ?? 0, '#3370ff'],
          ['INFO', lv.INFO ?? 0, '#3370ff'],
          ['WARN', lv.WARN ?? 0, '#ff7d00'],
          ['ERROR', (lv.ERROR ?? 0) + (lv.CRITICAL ?? 0), '#f53f3f'],
        ].map(([label, value, color]) => (
          <Col span={6} key={String(label)}>
            <Card size="small" style={{ borderRadius: 12 }}>
              <div className="text-sub">{label}</div>
              <div style={{ fontSize: 26, fontWeight: 700, color: color as string }}>{value as number}</div>
            </Card>
          </Col>
        ))}
      </Row>

      <Row gutter={16}>
        <Col xs={24} lg={12}>
          <Card title="按设备" style={{ borderRadius: 12 }}>
            {Object.keys(stats.byDevice || {}).length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无日志" />
            ) : (
              Object.entries(stats.byDevice).map(([k, v]) => (
                <div key={k} style={{ display: 'flex', justifyContent: 'space-between', padding: '6px 0' }}>
                  <Space><Tag className="mono">{k}</Tag></Space>
                  <span className="mono">{v as number}</span>
                </div>
              ))
            )}
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card title="最近错误" style={{ borderRadius: 12 }}>
            {(stats.recentErrors || []).length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无错误" />
            ) : (
              (stats.recentErrors || []).slice().reverse().slice(0, 12).map((l: any) => (
                <div key={l.id}>
                  <div style={{ display: 'flex', gap: 8, fontFamily: 'monospace', fontSize: 12, padding: '3px 0' }}>
                    <span className="text-sub" style={{ width: 64 }}>{new Date(l.ts).toLocaleTimeString()}</span>
                    <Tag color="red" style={{ marginInlineEnd: 0 }}>{l.device || l.node}</Tag>
                    <span style={{ flex: 1 }}>{l.msg}</span>
                  </div>
                  <Divider style={{ margin: '2px 0' }} />
                </div>
              ))
            )}
          </Card>
        </Col>
      </Row>
    </>
  );
}
