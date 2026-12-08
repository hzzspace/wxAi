import { useEffect, useState } from 'react';
import { Table, Tag, Space, Button, Modal, message, Descriptions, Alert } from 'antd';
import {
  ReloadOutlined,
  CloudUploadOutlined,
  WifiOutlined,
  ExperimentOutlined,
} from '@ant-design/icons';
import { devices as seed } from '../mockData';

const API = 'http://127.0.0.1:8000/api/v1';

export default function Devices() {
  const [testOpen, setTestOpen] = useState(false);
  const [current, setCurrent] = useState<any>(null);
  const [devices, setDevices] = useState<any[]>(seed);
  const [ios, setIos] = useState<any>(null);
  const [iosTick, setIosTick] = useState(0);

  useEffect(() => {
    let alive = true;
    const load = () =>
      fetch(`${API}/devices`)
        .then((r) => r.json())
        .then((j) => {
          if (alive && Array.isArray(j.data)) setDevices(j.data);
        })
        .catch(() => {
          /* 后端离线时保留兜底设备信息 */
        });
    load();
    const t = setInterval(load, 5000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, []);

  const test = (d: any) => {
    setCurrent(d);
    setTestOpen(true);
  };

  useEffect(() => {
    let alive = true;
    const load = () =>
      fetch(`${API}/ios/status`)
        .then((r) => r.json())
        .then((j) => {
          if (alive) setIos(j.data);
        })
        .catch(() => {
          if (alive) setIos(null);
        });
    load();
    const t = setInterval(() => {
      load();
      setIosTick((x) => x + 1);
    }, 2000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, []);

  const sendIosTest = async () => {
    try {
      const r = await fetch(`${API}/ios/keyboard`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: 'wxAi 测试文本：当前链路正常。' }),
      });
      const j = await r.json();
      if (!r.ok) throw new Error(String(r.status));
      message.success(`已发送到 ${j?.data?.sent ?? 0} 个 wxAi 键盘`);
    } catch {
      message.error('发送失败：后端未启动或键盘未连接');
    }
  };

  const cols: any[] = [
    {
      title: '设备 ID',
      dataIndex: 'id',
      render: (v: string, r: any) => (
        <Space>
          <span
            className={`status-dot ${r.online ? 'status-online' : 'status-offline'}`}
          />
          <b className="mono">{v}</b>
        </Space>
      ),
    },
    {
      title: '绑定账号',
      dataIndex: 'account',
      render: (v: string) => v || <span className="text-sub">未绑定</span>,
    },
    { title: '型号', dataIndex: 'model', width: 190 },
    { title: '序列号', dataIndex: 'serial', width: 150, render: (v: string) => <span className="mono text-sub">{v}</span> },
    {
      title: '固件',
      dataIndex: 'fw',
      width: 90,
      render: (v: string) => <Tag className="mono">{v}</Tag>,
    },
    {
      title: '在线',
      dataIndex: 'online',
      width: 80,
      render: (v: boolean) => (
        <Tag color={v ? 'green' : 'default'} icon={<WifiOutlined />}>
          {v ? '在线' : '离线'}
        </Tag>
      ),
    },
    {
      title: 'RTT',
      dataIndex: 'rtt',
      width: 80,
      render: (v: number) => <span className="mono">{v ? `${v}ms` : '—'}</span>,
    },
    {
      title: 'CPU',
      dataIndex: 'cpu',
      width: 80,
      render: (v: number) => <span className="mono">{v ? `${v}%` : '—'}</span>,
    },
    {
      title: '操作',
      width: 240,
      render: (_: any, r: any) => (
        <Space>
          <Button size="small" icon={<ExperimentOutlined />} onClick={() => test(r)}>
            自测
          </Button>
          <Button size="small" icon={<ReloadOutlined />} onClick={() => message.warning(`重启需经 agent-pc 发送 ESP32 指令`)}>
            重启
          </Button>
          <Button size="small" icon={<CloudUploadOutlined />} onClick={() => message.warning(`OTA 需先编译并烧录固件（当前未烧录）`)}>
            OTA
          </Button>
        </Space>
      ),
    },
  ];

  return (
    <>
      <div className="page-title">
        <div>
          <h2>设备管理</h2>
          <div className="page-sub">
            ESP32-S3 · USB HID + WiFi 指令通道 · 一机一密
          </div>
        </div>
        <Space>
          <Tag className="mono" color="default">固件 · 未烧录</Tag>
          <Button type="primary" onClick={() => message.warning('配网需在 ESP32 上电后通过 USB 串口执行')}>
            配网
          </Button>
        </Space>
      </div>

      <Alert
        className="mb-12"
        type="info"
        showIcon
        message="L2 半隔离：键鼠走 USB HID（真实输入，无注入标记），控制指令走 WiFi，PC 上不装串口驱动。"
        style={{ marginBottom: 16 }}
      />

      <div className="panel" style={{ padding: 16, marginBottom: 16 }}>
        <div className="panel-head" style={{ padding: 0, marginBottom: 10 }}>
          <span>iPhone 12 · Wi-Fi 瘦客户端</span>
          <span className="text-sub">只发帧、不落盘 · OCR/AI 在 PC</span>
        </div>
        <Space wrap>
          <Tag color={ios?.frameConnected ? 'green' : 'default'}>
            {ios?.frameConnected ? '广播已连接' : '未连接'}
          </Tag>
          <Tag color={ios?.keyboardClients ? 'blue' : 'default'}>
            键盘 {ios?.keyboardClients ?? 0}
          </Tag>
          <Tag className="mono">
            {ios?.width && ios?.height ? `${ios.width}×${ios.height}` : '—'}
          </Tag>
          <Tag className="mono">
            {ios?.age != null ? `${Number(ios.age).toFixed(1)}s 前` : '无帧'}
          </Tag>
          <Tag className="mono">seq {ios?.seq ?? 0}</Tag>
        </Space>
        <div style={{ display: 'flex', gap: 16, marginTop: 12, flexWrap: 'wrap' }}>
          <div
            style={{
              width: 220,
              minHeight: 120,
              background: '#111',
              borderRadius: 8,
              overflow: 'hidden',
              display: 'grid',
              placeItems: 'center',
            }}
          >
            {ios?.age != null && ios.age < 5 ? (
              <img
                src={`${API}/ios/frame.jpg?t=${iosTick}`}
                alt="iPhone 画面"
                style={{ width: '100%', display: 'block' }}
              />
            ) : (
              <span className="text-sub">等待 iPhone 画面…</span>
            )}
          </div>
          <div style={{ flex: 1, minWidth: 260 }}>
            <div className="text-sub">
              在 iPhone 控制中心开始 wxAi 广播，并保持微信「固件群」在前台。
            </div>
            <Space wrap style={{ marginTop: 8 }}>
              <Button size="small" onClick={sendIosTest}>
                发送测试文本到键盘
              </Button>
              <Button
                size="small"
                onClick={() => window.open(`${API}/ios/frame.jpg?t=${Date.now()}`, '_blank')}
              >
                查看大图
              </Button>
            </Space>
            <div className="text-sub" style={{ marginTop: 8, fontSize: 12 }}>
              键盘扩展安装后，在微信输入框切到「wxAi Keyboard」；PC 回复会直接写入输入框。
            </div>
          </div>
        </div>
      </div>

      <div className="panel" style={{ padding: 16 }}>
        <Table rowKey="id" columns={cols} dataSource={devices} pagination={false} size="middle" />
      </div>

      <Modal
        title={`硬件自测 · ${current?.id || ''}`}
        open={testOpen}
        onCancel={() => setTestOpen(false)}
        footer={null}
      >
        <Descriptions column={1} size="small" bordered style={{ marginBottom: 16 }}>
          <Descriptions.Item label="设备">{current?.id}</Descriptions.Item>
          <Descriptions.Item label="固件">{current?.fw}</Descriptions.Item>
          <Descriptions.Item label="延迟">{current?.rtt} ms</Descriptions.Item>
          <Descriptions.Item label="模式">HID Keyboard + Mouse（绝对/相对）</Descriptions.Item>
        </Descriptions>
        <Space wrap>
          <Button onClick={() => message.warning('需先连接 ESP32 并运行 agent-pc hwtest')}>
            移动 +200px
          </Button>
          <Button onClick={() => message.warning('需先连接 ESP32 并运行 agent-pc hwtest')}>单击左键</Button>
          <Button onClick={() => message.warning('需先连接 ESP32 并运行 agent-pc hwtest')}>Ctrl+V</Button>
          <Button onClick={() => message.warning('需先连接 ESP32 并运行 agent-pc hwtest')} danger>
            释放所有按键
          </Button>
        </Space>
        <div className="text-sub mt-12">
          提示：自测时请确保微信窗口不在关键操作位置；断链 2s 内固件会自动释放所有按键。
        </div>
      </Modal>
    </>
  );
}
