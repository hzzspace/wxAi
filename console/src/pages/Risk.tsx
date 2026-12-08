import { Progress, Table, Tag, Space, Button, Alert, Tooltip, message } from 'antd';
import {
  WarningOutlined,
  StopOutlined,
  CustomerServiceOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons';
import { accounts, alerts } from '../mockData';
import { StatusDot } from '../components/Common';

const similarity = [{ g: '固件群', v: 0 }];

export default function Risk() {
  const cols: any[] = [
    {
      title: '账号',
      dataIndex: 'name',
      render: (_: any, r: any) => (
        <Space>
          <StatusDot status={r.status} />
          <b>{r.name}</b>
          <span className="text-sub">{r.wxNick}</span>
        </Space>
      ),
    },
    {
      title: '风险分',
      dataIndex: 'risk',
      width: 220,
      render: (v: number) => (
        <Progress
          percent={v}
          size="small"
          strokeColor={v > 70 ? '#f53f3f' : v > 40 ? '#ff7d00' : '#00b42a'}
          format={(p) => <span className="mono">{p}</span>}
        />
      ),
    },
    {
      title: '今日发送',
      width: 130,
      render: (_: any, r: any) => (
        <span className="mono">{r.sentToday} 条 / 配额 {r.quota}</span>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      width: 100,
      render: (v: string) => {
        const map: any = {
          online: ['green', '在线'],
          busy: ['orange', '处理中'],
          paused: ['orange', '已暂停'],
          offline: ['default', '离线'],
          banned: ['red', '封禁'],
        };
        return <Tag color={map[v][0]}>{map[v][1]}</Tag>;
      },
    },
    {
      title: '操作',
      width: 260,
      render: (_: any, r: any) => (
        <Space>
          <Tooltip title="速率减半运行 24h">
            <Button size="small" icon={<ThunderboltOutlined />} onClick={() => message.warning('降速需在 agent-pc 配置中调整 per_minute')}>
              降速
            </Button>
          </Tooltip>
          <Button
            size="small"
            danger
            icon={<StopOutlined />}
            onClick={async () => {
              try {
                await fetch(`http://127.0.0.1:8000/api/v1/accounts/${r.id}/pause`, { method: 'POST' });
                message.warning(`${r.name} 已暂停（真实生效）`);
              } catch {
                message.error('后端未启动，未执行');
              }
            }}
          >
            停号
          </Button>
          <Button size="small" icon={<CustomerServiceOutlined />} onClick={() => message.info('转人工：请在微信群内直接人工回复')}>
            转人工
          </Button>
        </Space>
      ),
    },
  ];

  return (
    <>
      <div className="page-title">
        <div>
          <h2>风控看板</h2>
          <div className="page-sub">
            硬件解决输入层，服务端风控靠策略：限速 / 多样化 / 人工兜底 / 举报预防
          </div>
        </div>
        <Button
          danger
          onClick={async () => {
            try {
              await Promise.all(
                accounts.map((a) =>
                  fetch(`http://127.0.0.1:8000/api/v1/accounts/${a.id}/pause`, { method: 'POST' }),
                ),
              );
              message.error('已触发全局急停：所有账号已暂停');
            } catch {
              message.error('后端未启动，未执行');
            }
          }}
        >
          一键全停
        </Button>
      </div>

      <Alert
        style={{ marginBottom: 16 }}
        type="warning"
        showIcon
        icon={<WarningOutlined />}
        message="最高权重风险 = 被群成员举报"
        description="请确保群公告已声明 AI 助手、投诉/退款/差评类消息 100% 转人工、不做主动营销与群发。"
      />

      <div className="grid-4">
        {[
          { label: '单号速率（最高）', value: 4.2, max: 6, unit: '条/分', color: '#3370ff' },
          { label: '内容相似度（7d）', value: 62, max: 100, unit: '%', color: '#ff7d00' },
          { label: '发送失败率', value: 2.1, max: 100, unit: '%', color: '#00b42a' },
          { label: '最高风险分', value: 73, max: 100, unit: '', color: '#f53f3f' },
        ].map((m) => (
          <div className="metric-card" key={m.label} style={{ display: 'flex', gap: 16, alignItems: 'center' }}>
            <Progress
              type="dashboard"
              percent={(m.value / m.max) * 100}
              size={78}
              strokeColor={m.color}
              format={() => (
                <span style={{ fontSize: 14, fontWeight: 600 }}>
                  {m.value}
                  <span style={{ fontSize: 10, color: 'var(--text-3)' }}>{m.unit}</span>
                </span>
              )}
            />
            <div>
              <div className="metric-label">{m.label}</div>
              <div className="text-sub" style={{ marginTop: 6 }}>
                阈值 {m.max}
                {m.unit}
              </div>
            </div>
          </div>
        ))}
      </div>

      <div className="grid-2 mt-16">
        <div className="panel">
          <div className="panel-head">
            <span>账号风险</span>
            <span className="text-sub">自动降速 / 熔断阈值 85</span>
          </div>
          <Table rowKey="id" size="small" pagination={false} columns={cols} dataSource={accounts} />
        </div>

        <div>
          <div className="panel">
            <div className="panel-head">
              <span>内容相似度（近 7 天）</span>
              <span className="text-sub">大于 0.60 建议换话术</span>
            </div>
            <div className="panel-body">
              {similarity.map((s) => (
                <div key={s.g} style={{ marginBottom: 12 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12.5 }}>
                    <span>{s.g}</span>
                    <span className="mono" style={{ color: s.v > 0.6 ? '#f53f3f' : 'var(--text-2)' }}>
                      {s.v.toFixed(2)}
                    </span>
                  </div>
                  <Progress
                    percent={s.v * 100}
                    showInfo={false}
                    size="small"
                    strokeColor={s.v > 0.6 ? '#f53f3f' : s.v > 0.4 ? '#ff7d00' : '#00b42a'}
                  />
                </div>
              ))}
            </div>
          </div>

          <div className="panel mt-16">
            <div className="panel-head">
              <span>告警</span>
              <span className="text-sub">未处理 3</span>
            </div>
            <div className="panel-body" style={{ paddingTop: 4 }}>
              {alerts.slice(0, 4).map((a) => (
                <div className="alert-row" key={a.id}>
                  <Tag color={a.level === 'critical' ? 'red' : a.level === 'warn' ? 'orange' : 'blue'}>
                    {a.level}
                  </Tag>
                  <div style={{ flex: 1 }}>
                    {a.message}
                    <div className="text-sub">{a.time}</div>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </>
  );
}
