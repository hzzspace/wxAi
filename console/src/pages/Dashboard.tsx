import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Table, Tag, Progress, Space, Button, Empty } from 'antd';
import ReactECharts from 'echarts-for-react';
import {
  TeamOutlined,
  MessageOutlined,
  RobotOutlined,
  CustomerServiceOutlined,
  ArrowRightOutlined,
} from '@ant-design/icons';
import { MetricCard, StatusDot } from '../components/Common';
import { accounts, alerts, kpi, traffic24h, type Account, type Alert } from '../mockData';

const API = 'http://127.0.0.1:8000/api/v1';

export default function Dashboard() {
  const nav = useNavigate();
  const [live, setLive] = useState<any>(null);
  const [rows, setRows] = useState<Account[]>(accounts);
  const [alertsLive, setAlertsLive] = useState<Alert[]>(alerts);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const [m, a, al] = await Promise.all([
          fetch(`${API}/metrics/overview`).then((r) => r.json()),
          fetch(`${API}/accounts`).then((r) => r.json()),
          fetch(`${API}/alerts`).then((r) => r.json()),
        ]);
        if (!alive) return;
        setLive(m.data);
        setRows(a.data || []);
        setAlertsLive(al.data || []);
      } catch {
        // 后端未启动时保留兜底数据
      }
    };
    load();
    const t = setInterval(load, 5000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, []);

  const k = live
    ? {
        online: live.online ?? 0,
        total: live.total ?? 0,
        replies: live.replies ?? 0,
        aiRate: live.aiRate ?? 0,
        human: live.human ?? 0,
        p95: live.p95 ?? 0,
      }
    : kpi;
  const traffic = live?.traffic24h ?? traffic24h;

  const option = {
    grid: { left: 44, right: 48, top: 36, bottom: 28 },
    tooltip: { trigger: 'axis' },
    legend: {
      data: ['收到消息', 'AI 回复', 'P95 延迟'],
      right: 8,
      top: 0,
      textStyle: { color: 'var(--text-3)', fontSize: 12 },
      icon: 'roundRect',
      itemWidth: 10,
      itemHeight: 10,
    },
    xAxis: {
      type: 'category',
      data: traffic.hours,
      axisLine: { lineStyle: { color: 'var(--border)' } },
      axisLabel: { color: 'var(--text-3)', fontSize: 11, interval: 3 },
    },
    yAxis: [
      {
        type: 'value',
        name: '条',
        nameTextStyle: { color: 'var(--text-3)', fontSize: 11 },
        splitLine: { lineStyle: { color: 'var(--border-light)' } },
        axisLabel: { color: 'var(--text-3)', fontSize: 11 },
      },
      {
        type: 'value',
        name: '秒',
        nameTextStyle: { color: 'var(--text-3)', fontSize: 11 },
        splitLine: { show: false },
        axisLabel: { color: 'var(--text-3)', fontSize: 11 },
      },
    ],
    series: [
      {
        name: '收到消息',
        type: 'line',
        smooth: true,
        symbol: 'none',
        data: traffic.received,
        lineStyle: { width: 2, color: '#3370ff' },
        areaStyle: { color: 'rgba(51,112,255,0.10)' },
      },
      {
        name: 'AI 回复',
        type: 'line',
        smooth: true,
        symbol: 'none',
        data: traffic.replied,
        lineStyle: { width: 2, color: '#00b42a' },
      },
      {
        name: 'P95 延迟',
        type: 'line',
        smooth: true,
        symbol: 'none',
        yAxisIndex: 1,
        data: traffic.p95,
        lineStyle: { width: 1.5, color: '#ff7d00', type: 'dashed' },
      },
    ],
  };

  const cols = [
    {
      title: '账号',
      dataIndex: 'name',
      render: (_: string, r: Account) => (
        <Space>
          <StatusDot status={r.status} />
          <span style={{ fontWeight: 500 }}>{r.name}</span>
          <span className="text-sub">{r.wxNick}</span>
        </Space>
      ),
    },
    {
      title: '今日 / 配额',
      width: 180,
      render: (_: any, r: Account) => (
        <div style={{ minWidth: 140 }}>
          <div style={{ fontSize: 12, color: 'var(--text-3)', marginBottom: 3 }}>
            {r.sentToday} / {r.quota}
          </div>
          <Progress
            percent={Math.round((r.sentToday / r.quota) * 100)}
            size="small"
            showInfo={false}
            strokeColor={r.risk > 60 ? '#f53f3f' : '#3370ff'}
          />
        </div>
      ),
    },
    {
      title: '风险',
      dataIndex: 'risk',
      width: 90,
      render: (v: number) => (
        <Tag color={v > 70 ? 'red' : v > 40 ? 'orange' : 'green'}>{v}</Tag>
      ),
    },
    { title: '群数', dataIndex: 'groups', width: 70 },
    { title: '最近', dataIndex: 'lastActive', width: 100 },
  ];

  return (
    <>
      <div className="page-title">
        <div>
          <h2>概览</h2>
          <div className="page-sub">
            {new Date().toLocaleDateString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', weekday: 'short' })} · 数据每 5 秒刷新
          </div>
        </div>
        <Space>
          <Button type="primary" icon={<ArrowRightOutlined />} onClick={() => nav('/logs')}>
            查看实时日志
          </Button>
        </Space>
      </div>

      <div className="grid-4">
        <MetricCard
          label="在线账号"
          value={k.online}
          suffix={`/ ${k.total}`}
          icon={<TeamOutlined />}
        />
        <MetricCard
          label="今日 @ 消息"
          value={k.replies.toLocaleString()}
          icon={<MessageOutlined />}
        />
        <MetricCard
          label="AI 自动回复率"
          value={k.aiRate}
          suffix="%"
          icon={<RobotOutlined />}
        />
        <MetricCard
          label="转人工 / P95"
          value={k.human}
          suffix={`条 · ${k.p95}s`}
          icon={<CustomerServiceOutlined />}
        />
      </div>

      <div className="panel mt-16">
        <div className="panel-head">
          <span>吞吐与延迟（24h）</span>
          <span className="text-sub">真实事件聚合 · 每 5 秒刷新</span>
        </div>
        <div className="panel-body">
          <ReactECharts option={option} style={{ height: 280 }} notMerge />
        </div>
      </div>

      <div className="grid-2 mt-16">
        <div className="panel" style={{ minHeight: 330 }}>
          <div className="panel-head">
            <span>账号状态</span>
            <span className="text-sub">一机一号 · L2</span>
          </div>
          <Table
            rowKey="id"
            size="small"
            pagination={false}
            columns={cols as any}
            dataSource={rows.slice(0, 5)}
          />
        </div>

        <div className="panel">
          <div className="panel-head">
            <span>风控告警</span>
            <span className="text-sub">未处理 {alertsLive.length}</span>
          </div>
          <div className="panel-body" style={{ paddingTop: 4 }}>
            {alertsLive.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无告警" />}
            {alertsLive.map((a) => (
              <div className="alert-row" key={a.id}>
                <span
                  style={{
                    width: 7,
                    height: 7,
                    borderRadius: '50%',
                    marginTop: 7,
                    flex: '0 0 auto',
                    background:
                      a.level === 'critical' || a.level === 'error'
                        ? '#f53f3f'
                        : a.level === 'warn'
                          ? '#ff7d00'
                          : '#3370ff',
                  }}
                />
                <div style={{ flex: 1 }}>
                  <div>{a.message}</div>
                  <div className="text-sub" style={{ marginTop: 2 }}>
                    {a.time} · {a.code}
                  </div>
                </div>
                <Tag color={a.level === 'critical' ? 'red' : a.level === 'warn' ? 'orange' : 'blue'}>
                  {a.level}
                </Tag>
              </div>
            ))}
          </div>
        </div>
      </div>
    </>
  );
}
