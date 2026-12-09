import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Table,
  Button,
  Input,
  Select,
  Tag,
  Switch,
  Space,
  Drawer,
  Form,
  InputNumber,
  Checkbox,
  message,
  Popconfirm,
  Alert,
} from 'antd';
import {
  PlusOutlined,
  MinusCircleOutlined,
  SearchOutlined,
  EditOutlined,
  DeleteOutlined,
  HistoryOutlined,
} from '@ant-design/icons';
import { groups as seed, type Group } from '../mockData';
import { StatusDot } from '../components/Common';

const TRIGGERS = ['@+关键词', '仅 @', '全部消息'];
const API = 'http://127.0.0.1:8000/api/v1';

export default function Groups() {
  const [rows, setRows] = useState<Group[]>(seed);
  const [q, setQ] = useState('');
  const [status, setStatus] = useState('ALL');
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<Group | null>(null);
  const [form] = Form.useForm();
  const nav = useNavigate();

  const patch = async (id: string, body: Partial<Group>) => {
    setRows((rs) => rs.map((x) => (x.id === id ? { ...x, ...body } : x)));
    try {
      const r = await fetch(`${API}/groups/${id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      if (!r.ok) throw new Error(String(r.status));
    } catch {
      message.error('后端未启动，修改未保存');
      // 失败时回滚：重新拉一次后端真值
      fetch(`${API}/groups`)
        .then((x) => x.json())
        .then((j) => Array.isArray(j.data) && setRows(j.data))
        .catch(() => undefined);
    }
  };

  const remove = async (id: string) => {
    try {
      const r = await fetch(`${API}/groups/${id}`, { method: 'DELETE' });
      if (!r.ok) throw new Error(String(r.status));
      setRows((rs) => rs.filter((x) => x.id !== id));
      message.success('已删除（groups.json 已同步）');
    } catch {
      message.error('删除失败：后端未启动');
    }
  };

  useEffect(() => {
    let alive = true;
    const load = () =>
      fetch(`${API}/groups`)
        .then((r) => r.json())
        .then((j) => {
          if (alive && Array.isArray(j.data)) setRows(j.data);
        })
        .catch(() => {
          /* 后端离线时保留兜底群配置 */
        });
    load();
    const t = setInterval(load, 5000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, []);

  const data = useMemo(
    () =>
      rows.filter(
        (r) =>
          (status === 'ALL' || r.status === status) &&
          (!q || r.title.includes(q) || r.account.includes(q)),
      ),
    [rows, q, status],
  );

  const openEdit = (row?: Group) => {
    setEditing(row || null);
    form.resetFields();
    if (row) form.setFieldsValue(row);
    else
      form.setFieldsValue({
        trigger: '@+关键词',
        rate: '6/分',
        policy: 'Zoho KB · 全球',
        aiTag: true,
        keywords: [],
        quickReplies: [],
      });
    setOpen(true);
  };

  const save = async () => {
    const v = await form.validateFields();
    if (editing) {
      try {
        const r = await fetch(`${API}/groups/${editing.id}`, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(v),
        });
        if (!r.ok) throw new Error(String(r.status));
        setRows((rs) => rs.map((x) => (x.id === editing.id ? { ...x, ...v } : x)));
        message.success('已保存（后端已生效）');
      } catch {
        message.error('后端未启动，未保存');
        return;
      }
    } else {
      try {
        const r = await fetch(`${API}/groups`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(v),
        });
        if (!r.ok) throw new Error(String(r.status));
        const j = await r.json();
        setRows((rs) => [j.data as Group, ...rs]);
        message.success('已新增群组（后端已生效）');
      } catch {
        message.error('后端未启动，未新增');
        return;
      }
    }
    setOpen(false);
  };

  const cols: any[] = [
    {
      title: '群名称',
      dataIndex: 'title',
      width: 260,
      render: (v: string, r: Group) => (
        <div>
          <Space>
            <StatusDot status={r.status} />
            <span style={{ fontWeight: 500 }}>{v}</span>
          </Space>
          <div className="text-sub mono" style={{ marginLeft: 14 }}>
            {r.convKey} · {r.account}
          </div>
        </div>
      ),
    },
    {
      title: '触发方式',
      dataIndex: 'trigger',
      width: 130,
      render: (v: string) => <Tag color={v === '全部消息' ? 'orange' : 'blue'}>{v}</Tag>,
    },
    {
      title: '关键词',
      dataIndex: 'keywords',
      width: 220,
      render: (ks: string[]) =>
        ks.length ? (
          <Space size={[4, 4]} wrap>
            {ks.map((k) => (
              <Tag key={k} style={{ marginInlineEnd: 0 }}>
                {k}
              </Tag>
            ))}
          </Space>
        ) : (
          <span className="text-sub">—</span>
        ),
    },
    { title: '回复策略', dataIndex: 'policy', width: 150 },
    {
      title: '快捷回复',
      dataIndex: 'quickReplies',
      width: 110,
      render: (qs: any[]) =>
        qs?.length ? <Tag color="purple">{qs.length} 条</Tag> : <span className="text-sub">—</span>,
    },
    { title: '限速', dataIndex: 'rate', width: 90 },
    {
      title: '回复方式',
      dataIndex: 'replyStyle',
      width: 130,
      render: (v: string, r: Group) => {
        const val = v || 'quote';
        return (
          <Select
            size="small"
            value={val}
            style={{ width: 110 }}
            onChange={(next) => patch(r.id, { replyStyle: next } as any)}
            options={[
              { value: 'at', label: '反@提问人' },
              { value: 'quote', label: '引用+反@' },
              { value: 'plain', label: '纯文本' },
            ]}
          />
        );
      },
    },
    {
      title: 'AI 标识',
      dataIndex: 'aiTag',
      width: 100,
      render: (v: boolean, r: Group) => (
        <Switch
          size="small"
          checked={v}
          onChange={(checked) => patch(r.id, { aiTag: checked })}
        />
      ),
    },
    {
      title: '巡检',
      dataIndex: 'status',
      width: 110,
      render: (v: string, r: Group) => (
        <Switch
          size="small"
          checked={v === 'online'}
          checkedChildren="开"
          unCheckedChildren="关"
          onChange={(checked) => patch(r.id, { status: checked ? 'online' : 'paused' })}
        />
      ),
    },
    {
      title: '操作',
      width: 160,
      render: (_: any, r: Group) => (
        <Space>
          <Button type="link" size="small" icon={<EditOutlined />} onClick={() => openEdit(r)}>
            编辑
          </Button>
          <Button type="link" size="small" icon={<HistoryOutlined />} onClick={() => nav('/logs')}>
            日志
          </Button>
          <Popconfirm title="删除该群组？" onConfirm={() => remove(r.id)}>
            <Button type="link" size="small" danger icon={<DeleteOutlined />} />
          </Popconfirm>
        </Space>
      ),
    },
  ];

  return (
    <>
      <div className="page-title">
        <div>
          <h2>监听群组</h2>
          <div className="page-sub">
            共 {rows.length} 个群 · 巡检开 {rows.filter((r) => r.status === 'online').length} 个 ·
            「巡检」开关关掉后该群不读消息、不回复；触发词与限速热更新
          </div>
        </div>
        <Space>
          <Button>批量导入</Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => openEdit()}>
            新增群组
          </Button>
        </Space>
      </div>

      <div className="panel" style={{ padding: 16 }}>
        <Space style={{ marginBottom: 14 }} wrap>
          <Input
            prefix={<SearchOutlined />}
            placeholder="搜索群名 / 账号"
            allowClear
            value={q}
            onChange={(e) => setQ(e.target.value)}
            style={{ width: 240 }}
          />
          <Select
            value={status}
            onChange={setStatus}
            style={{ width: 120 }}
            options={[
              { value: 'ALL', label: '全部状态' },
              { value: 'online', label: '在线' },
              { value: 'paused', label: '暂停' },
            ]}
          />
          <Select
            defaultValue="ALL"
            style={{ width: 140 }}
            options={[
              { value: 'ALL', label: '全部账号' },
              { value: '胡了', label: '胡了' },
            ]}
          />
        </Space>

        <Table
          rowKey="id"
          columns={cols}
          dataSource={data}
          pagination={{ pageSize: 10, showSizeChanger: false }}
          size="middle"
          scroll={{ x: 1240 }}
        />
      </div>

      <Drawer
        title={editing ? `编辑群组 · ${editing.title}` : '新增监听群组'}
        width={520}
        open={open}
        onClose={() => setOpen(false)}
        extra={
          <Space>
            <Button onClick={() => setOpen(false)}>取消</Button>
            <Button type="primary" onClick={save}>
              保存
            </Button>
          </Space>
        }
      >
        <Alert
          type="warning"
          showIcon
          className="mb-12"
          message="默认拒绝：群名 + 成员数 + 头像 dHash 任一不匹配都不会回复"
          description="新增群后请先在 agent-pc 采集该群的头像 dHash 与成员数，否则同名群也可能被误认。保存会写回 agent-pc/groups.json 并热加载。"
          style={{ marginBottom: 16 }}
        />
        <Form form={form} layout="vertical">
          <Form.Item name="title" label="群名称" rules={[{ required: true }]}>
            <Input placeholder="例如：固件群" />
          </Form.Item>
          <Form.Item name="account" label="绑定账号" rules={[{ required: true }]}>
            <Select
              options={['胡了'].map((v) => ({
                value: v,
                label: v,
              }))}
            />
          </Form.Item>
          <Form.Item name="trigger" label="触发方式" rules={[{ required: true }]}>
            <Select options={TRIGGERS.map((v) => ({ value: v, label: v }))} />
          </Form.Item>
          <Form.Item name="keywords" label="关键词（回车添加）">
            <Select mode="tags" placeholder="客服 / 人工 / 退款" />
          </Form.Item>

          <div style={{ fontWeight: 600, margin: '4px 0 6px' }}>固定快捷回复</div>
          <div className="text-sub" style={{ marginBottom: 8, fontSize: 12 }}>
            命中后直接发固定内容，不调用 AI。匹配方式是「包含」，会自动忽略「都 / 已经 / 请问 / 一下」等语气词；例如匹配「版本」会命中「@胡了 版本多少」。
          </div>
          <Form.List name="quickReplies">
            {(fields, { add, remove }) => (
              <>
                {fields.map(({ key, name, ...rest }) => (
                  <Space key={key} align="baseline" style={{ width: '100%', marginBottom: 6 }}>
                    <Form.Item
                      {...rest}
                      name={[name, 'match']}
                      rules={[{ required: true, message: '匹配词' }]}
                      style={{ marginBottom: 0 }}
                    >
                      <Input placeholder="匹配词，如：版本" style={{ width: 150 }} />
                    </Form.Item>
                    <Form.Item
                      {...rest}
                      name={[name, 'reply']}
                      rules={[{ required: true, message: '回复内容' }]}
                      style={{ marginBottom: 0 }}
                    >
                      <Input placeholder="固定回复，如：当前版本 V1" style={{ width: 230 }} />
                    </Form.Item>
                    <Button
                      type="text"
                      danger
                      icon={<MinusCircleOutlined />}
                      onClick={() => remove(name)}
                    />
                  </Space>
                ))}
                <Button
                  type="dashed"
                  block
                  icon={<PlusOutlined />}
                  onClick={() => add({ match: '', reply: '', mode: 'contains' })}
                >
                  添加快捷回复
                </Button>
              </>
            )}
          </Form.List>
          <Form.Item name="exclude" label="排除词">
            <Select mode="tags" placeholder="投诉 / 举报 / 差评" />
          </Form.Item>
          <Form.Item name="policy" label="回复策略">
            <Select
              options={[
                'Zoho KB · 全球',
                'Zoho KB · CRM',
                'Zoho KB · Desk',
                'Zoho KB · EU',
                'Zoho KB · 报价',
                '固定话术',
              ].map((v) => ({ value: v, label: v }))}
            />
          </Form.Item>
          <Form.Item name="replyStyle" label="回复方式" initialValue="quote">
            <Select
              options={[
                { value: 'quote', label: '引用回复（推荐）' },
                { value: 'at', label: '@ 发送者' },
              ]}
            />
          </Form.Item>
          <Form.Item name="rate" label="限速">
            <Input placeholder="6/分" />
          </Form.Item>
          <Form.Item name="aiTag" label="AI 标识" valuePropName="checked">
            <Switch />
          </Form.Item>
          <Form.Item label="转人工条件">
            <Checkbox.Group
              defaultValue={['lowConf', 'complaint']}
              options={[
                { value: 'lowConf', label: '置信度 < 0.6' },
                { value: 'complaint', label: '命中投诉/退款/差评' },
                { value: 'loop', label: '连续 3 轮未解决' },
              ]}
            />
          </Form.Item>
          <Form.Item label="营业时间">
            <Space>
              <InputNumber defaultValue={9} min={0} max={23} />:00
              <span>至</span>
              <InputNumber defaultValue={22} min={0} max={23} />:00
            </Space>
          </Form.Item>
        </Form>
      </Drawer>
    </>
  );
}
