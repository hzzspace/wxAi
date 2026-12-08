import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Card, Col, Row, Tag, Space, Empty, Button, Input, message } from 'antd';
import { MobileOutlined, ReloadOutlined, SearchOutlined } from '@ant-design/icons';

const API = 'http://127.0.0.1:8000/api/v1';

export default function Devices() {
  const nav = useNavigate();
  const [devices, setDevices] = useState<any[]>([]);
  const [q, setQ] = useState('');

  const load = () =>
    fetch(`${API}/ios/devices`)
      .then((r) => r.json())
      .then((j) => Array.isArray(j.data) && setDevices(j.data))
      .catch(() => undefined);

  useEffect(() => {
    load();
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, []);

  const filtered = devices.filter((d) => !q || String(d.id).includes(q));

  return (
    <>
      <div className="page-title">
        <div>
          <h2>设备</h2>
          <div className="page-sub">每台 iPhone 一个设备详情：链路、画面、校准、日志</div>
        </div>
        <Space>
          <Input
            prefix={<SearchOutlined />}
            placeholder="搜索设备名"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            style={{ width: 180 }}
            allowClear
          />
          <Button icon={<ReloadOutlined />} onClick={load}>
            刷新
          </Button>
        </Space>
      </div>

      {filtered.length === 0 ? (
        <div className="panel" style={{ padding: 40 }}>
          <Empty description="暂无 iPhone 上报" />
          <div className="text-sub" style={{ textAlign: 'center', marginTop: 8 }}>
            在 iPhone 打开 wxAi Bridge →「一键开始广播」，设备会自动出现在这里。
          </div>
        </div>
      ) : (
        <Row gutter={[16, 16]}>
          {filtered.map((d) => {
            const live = d.frameConnected && (d.age ?? 999) < 10;
            return (
              <Col xs={24} sm={12} lg={8} xl={6} key={d.id}>
                <Card
                  hoverable
                  style={{ borderRadius: 14 }}
                  onClick={() => nav(`/devices/${d.id}`)}
                  cover={
                    <div
                      style={{
                        height: 150,
                        background: '#0b0b0c',
                        display: 'grid',
                        placeItems: 'center',
                        overflow: 'hidden',
                      }}
                    >
                      {live ? (
                        <img
                          src={`${API}/ios/${d.id}/frame.jpg?t=${Date.now()}`}
                          alt={d.id}
                          style={{ height: '100%', objectFit: 'cover' }}
                        />
                      ) : (
                        <MobileOutlined style={{ fontSize: 40, color: '#4e5969' }} />
                      )}
                    </div>
                  }
                >
                  <Card.Meta
                    title={
                      <Space>
                        <b className="mono">{d.id}</b>
                        <Tag color={live ? 'green' : 'default'}>{live ? 'LIVE' : '待命'}</Tag>
                      </Space>
                    }
                    description={
                      <div className="text-sub" style={{ fontSize: 12 }}>
                        {live ? `画面 ${d.width}×${d.height} · ${Number(d.age).toFixed(1)}s 前` : '无画面'}
                        <br />
                        键盘 {d.keyboardClients ?? 0} · seq {d.seq ?? '-'}
                      </div>
                    }
                  />
                </Card>
              </Col>
            );
          })}
        </Row>
      )}
    </>
  );
}
