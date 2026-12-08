import { useEffect, useState } from 'react';
import { Outlet, useLocation, useNavigate } from 'react-router-dom';
import { Layout, Menu, Avatar, Badge, Button, Tooltip, Tag } from 'antd';
import {
  DashboardOutlined,
  FileTextOutlined,
  TeamOutlined,
  PartitionOutlined,
  AimOutlined,
  ApiOutlined,
  MobileOutlined,
  SafetyCertificateOutlined,
  SettingOutlined,
  SunOutlined,
  MoonOutlined,
  BellOutlined,
  UserOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  ThunderboltFilled,
  ThunderboltOutlined,
} from '@ant-design/icons';
import { useUI } from '../store';

const { Sider, Header, Content } = Layout;
const API = 'http://127.0.0.1:8000/api/v1';
const BRAIN = 'http://127.0.0.1:8100';

const items = [
  { key: '/dashboard', icon: <DashboardOutlined />, label: '概览' },
  { key: '/logs', icon: <FileTextOutlined />, label: '实时日志' },
  { key: '/groups', icon: <TeamOutlined />, label: '监听群组' },
  { key: '/workflow', icon: <PartitionOutlined />, label: '流程管理' },
  { key: '/calibration', icon: <AimOutlined />, label: '校准中心' },
  { key: '/devices', icon: <ApiOutlined />, label: '设备管理' },
  { key: '/ios', icon: <MobileOutlined />, label: 'iPhone 桥接' },
  { key: '/inspect', icon: <ThunderboltOutlined />, label: '巡检队列' },
  { key: '/risk', icon: <SafetyCertificateOutlined />, label: '风控看板' },
  { key: '/settings', icon: <SettingOutlined />, label: '系统设置' },
];

export default function AppLayout() {
  const [collapsed, setCollapsed] = useState(false);
  const nav = useNavigate();
  const loc = useLocation();
  const theme = useUI((s) => s.theme);
  const toggleTheme = useUI((s) => s.toggleTheme);
  const startLogSim = useUI((s) => s.startLogSim);
  const connectRealtime = useUI((s) => s.connectRealtime);
  const realtime = useUI((s) => s.realtime);
  const logs = useUI((s) => s.logs);
  const [live, setLive] = useState<{ online: number; total: number; replies: number; p95: number } | null>(null);
  const [brainOk, setBrainOk] = useState<boolean | null>(null);
  const [dryRun, setDryRun] = useState<boolean | null>(null);

  useEffect(() => {
    startLogSim();
    connectRealtime();
  }, [startLogSim, connectRealtime]);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const r = await fetch(`${API}/metrics/overview`).then((x) => x.json());
        if (alive) setLive(r.data);
      } catch {
        if (alive) setLive(null);
      }
      try {
        const h = await fetch(`${BRAIN}/health`).then((x) => x.json());
        if (alive) setBrainOk(!!h?.engine);
      } catch {
        if (alive) setBrainOk(false);
      }
      try {
        const a = await fetch(`${API}/accounts`).then((x) => x.json());
        const acc = a?.data?.[0];
        if (alive) setDryRun(acc && acc.status === 'online' ? !!acc.dryRun : null);
      } catch {
        if (alive) setDryRun(null);
      }
    };
    load();
    const t = setInterval(load, 5000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, []);

  const errors = logs.filter((l) => l.level === 'ERROR' || l.level === 'WARN').length;

  return (
    <Layout style={{ height: '100vh' }}>
      <Sider
        width={200}
        collapsedWidth={64}
        collapsible
        collapsed={collapsed}
        trigger={null}
        className="app-sider"
      >
        <div className="app-logo">
          <div className="app-logo-mark">
            <ThunderboltFilled />
          </div>
          {!collapsed && <span>wxAi Console</span>}
        </div>
        <Menu
          mode="inline"
          selectedKeys={[loc.pathname]}
          items={items}
          onClick={(e) => nav(e.key)}
          style={{ borderInlineEnd: 'none', padding: '4px 8px' }}
        />
      </Sider>

      <Layout>
        <Header className="app-header">
          <Button
            type="text"
            icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
            onClick={() => setCollapsed((v) => !v)}
          />
          <Tag color="blue" style={{ borderRadius: 999, margin: 0 }}>
            L2 · 半隔离
          </Tag>
          {dryRun !== null && (
            <Tag color={dryRun ? 'orange' : 'green'} style={{ borderRadius: 999, margin: 0 }}>
              {dryRun ? 'DRY-RUN · 不发送' : 'LIVE · 会真实发送'}
            </Tag>
          )}
          <Tag color={brainOk ? 'green' : 'default'} style={{ borderRadius: 999, margin: 0 }}>
            {brainOk === null ? 'Zoho KB · 检测中' : brainOk ? 'Zoho KB · 在线' : 'Zoho KB · 离线'}
          </Tag>
          <Tag
            color={realtime === 'online' ? 'green' : realtime === 'connecting' ? 'orange' : 'default'}
            style={{ borderRadius: 999, margin: 0 }}
          >
            {realtime === 'online' ? 'API 在线' : realtime === 'connecting' ? 'API 连接中' : 'API 离线'}
          </Tag>

          <div className="header-spacer" />

          <div className="header-stat">
            <b>{live?.online ?? 0}/{live?.total ?? 0}</b> 节点在线
          </div>
          <div className="header-stat">
            <b>{(live?.replies ?? 0).toLocaleString()}</b> 今日回复
          </div>
          <div className="header-stat">
            <b>{live?.p95 ?? 0}s</b> P95
          </div>

          <Tooltip title={theme === 'light' ? '切换深色' : '切换浅色'}>
            <Button
              type="text"
              icon={theme === 'light' ? <MoonOutlined /> : <SunOutlined />}
              onClick={toggleTheme}
            />
          </Tooltip>
          <Badge count={errors} size="small" offset={[-2, 2]}>
            <Button type="text" icon={<BellOutlined />} onClick={() => nav('/risk')} />
          </Badge>
          <Avatar size={30} icon={<UserOutlined />} style={{ background: '#3370ff' }} />
        </Header>

        <Content className="app-content">
          <Outlet />
        </Content>
      </Layout>
    </Layout>
  );
}
