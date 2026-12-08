import { useEffect, useState } from 'react';
import {
  Tabs,
  Form,
  Input,
  Select,
  Switch,
  Slider,
  InputNumber,
  Row,
  Col,
  Button,
  Space,
  Tag,
  Alert,
  Radio,
  Table,
  Divider,
  message,
} from 'antd';
import { SaveOutlined, ApiOutlined, SyncOutlined, CheckCircleFilled } from '@ant-design/icons';

const { TextArea } = Input;

function Section({ title, desc, children }: { title: string; desc?: string; children: any }) {
  return (
    <div style={{ marginBottom: 22 }}>
      <div style={{ fontWeight: 600, marginBottom: 4 }}>{title}</div>
      {desc && <div className="text-sub" style={{ marginBottom: 10 }}>{desc}</div>}
      {children}
    </div>
  );
}

export default function Settings() {
  const [tab, setTab] = useState('trigger');
  const [temp, setTemp] = useState(0.1);
  const [threshold, setThreshold] = useState(0.85);
  const [kb, setKb] = useState<any>(null);

  useEffect(() => {
    let alive = true;
    fetch('http://127.0.0.1:8100/health')
      .then((r) => r.json())
      .then((j) => {
        if (alive) setKb(j);
      })
      .catch(() => {
        if (alive) setKb({ engine: 'offline' });
      });
    return () => {
      alive = false;
    };
  }, []);

  const items = [
    {
      key: 'trigger',
      label: '触发与话术',
      children: (
        <Form layout="vertical" style={{ maxWidth: 760 }}>
          <Section title="@ 触发词" desc="命中任意一个即触发；支持包含 / 正则 / 前缀 / 精确">
            <Select mode="tags" defaultValue={['@胡了']} />
          </Section>
          <Section title="转人工关键词" desc="命中后不自动回复，直接转人工">
            <Select
              mode="tags"
              defaultValue={['投诉', '举报', '差评', '起诉', '人工']}
              status="warning"
            />
          </Section>
          <Section title="兜底话术" desc="AI 置信度低或超时使用">
            <TextArea rows={2} defaultValue="稍等，我帮您确认一下，马上回复您～" />
          </Section>
          <Section title="AI 标识" desc="开关在产品层；标识由发送前确定性注入，不依赖提示词">
            <Space size={24} wrap>
              <span>
                启用 <Switch defaultChecked />
              </span>
              <Radio.Group defaultValue="suffix">
                <Radio value="prefix">前缀 [AI 助手]</Radio>
                <Radio value="suffix">后缀说明</Radio>
                <Radio value="firstOnly">仅首次</Radio>
              </Radio.Group>
            </Space>
          </Section>
          <Section title="回复方式">
            <Radio.Group defaultValue="quote">
              <Radio value="quote">引用回复（推荐）</Radio>
              <Radio value="at">@ 发送者（需 @ 弹层校准）</Radio>
            </Radio.Group>
          </Section>
          <Button type="primary" icon={<SaveOutlined />} onClick={() => message.warning('设置持久化未接入：请修改 agent-pc/config.json 或 groups.json')}>
            保存
          </Button>
        </Form>
      ),
    },
    {
      key: 'zoho',
      label: 'Zoho 知识库',
      children: (
        <Form layout="vertical" style={{ maxWidth: 760 }}>
          <Alert
            type={kb && kb.engine && kb.engine !== 'offline' ? 'success' : 'warning'}
            showIcon
            icon={kb && kb.engine && kb.engine !== 'offline' ? <CheckCircleFilled /> : undefined}
            message={
              kb && kb.engine && kb.engine !== 'offline'
                ? `本地知识库已就绪 · ${kb.docs ?? '?'} 篇 / 引擎 ${kb.engine}`
                : '本地知识库未连接（127.0.0.1:8100）'
            }
            description={
              kb && kb.engine && kb.engine !== 'offline'
                ? '当前为本地 KB 检索模式；Zoho OAuth 接入后替换数据源。'
                : '请先启动 kb 服务；未就绪时高风险问题一律转人工。'
            }
            style={{ marginBottom: 18 }}
          />
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item label="数据中心">
                <Select
                  defaultValue="com"
                  options={[
                    { value: 'com', label: '国际版 .com（默认）' },
                    { value: 'eu', label: '欧洲 .eu' },
                    { value: 'in', label: '印度 .in' },
                    { value: 'com.cn', label: '中国 .com.cn' },
                  ]}
                />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item label="同步间隔">
                <Select
                  defaultValue="15"
                  options={[
                    { value: '5', label: '5 分钟' },
                    { value: '15', label: '15 分钟（推荐）' },
                    { value: '30', label: '30 分钟' },
                    { value: '60', label: '1 小时' },
                  ]}
                />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item label="知识库范围">
            <Select
              mode="multiple"
              defaultValue={['desk_kb', 'crm_products', 'crm_solutions']}
              options={[
                { value: 'desk_kb', label: 'Zoho Desk · Knowledge Base' },
                { value: 'crm_products', label: 'Zoho CRM · Products / Price Books' },
                { value: 'crm_solutions', label: 'Zoho CRM · Solutions' },
                { value: 'learn', label: 'Zoho Learn' },
                { value: 'tickets', label: '历史工单（仅用于评测/缺口）' },
              ]}
            />
          </Form.Item>
          <Form.Item label="Client ID">
            <Input defaultValue="1000.XXXXXXXXXXXXXXXX" className="mono" />
          </Form.Item>
          <Form.Item label="Client Secret">
            <Input.Password defaultValue="••••••••••••••••" />
          </Form.Item>
          <Space>
            <Button
              icon={<ApiOutlined />}
              onClick={() => {
                if (kb && kb.engine && kb.engine !== 'offline') message.success(`知识库在线：${kb.docs ?? '?'} 篇`);
                else message.error('知识库离线，请先启动 kb 服务');
              }}
            >
              测试连接
            </Button>
            <Button icon={<SyncOutlined />} onClick={() => message.warning('全量同步需在 kb 服务执行 ingest')}>
              立即全量同步
            </Button>
            <Tag color={kb && kb.engine && kb.engine !== 'offline' ? 'green' : 'default'}>
              {kb && kb.engine && kb.engine !== 'offline' ? '知识库在线' : '未连接'}
            </Tag>
          </Space>
          <Divider />
          <Section title="新鲜度保护" desc="同步失败超过阈值时，高风险问题自动转人工">
            <Space>
              <span className="text-sub">告警</span>
              <InputNumber defaultValue={30} addonAfter="分钟" />
              <span className="text-sub">强制转人工</span>
              <InputNumber defaultValue={120} addonAfter="分钟" />
            </Space>
          </Section>
        </Form>
      ),
    },
    {
      key: 'ai',
      label: 'AI 与防幻觉',
      children: (
        <Form layout="vertical" style={{ maxWidth: 760 }}>
          <Alert
            type="info"
            showIcon
            message="生产/校验异源"
            description="生成与校验使用不同厂商模型，避免同源自洽错误。检索与重排在本机运行，成本低且无隐私顾虑。"
            style={{ marginBottom: 18 }}
          />
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item label="生成模型">
                <Select
                  defaultValue="claude-sonnet"
                  options={[
                    { value: 'claude-sonnet', label: 'Claude Sonnet 4.5' },
                    { value: 'gpt-5', label: 'GPT-5.x' },
                    { value: 'qwen3-32b', label: '本地 Qwen3-32B（兜底）' },
                  ]}
                />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item label="校验模型（异源）">
                <Select
                  defaultValue="gpt-5"
                  options={[
                    { value: 'gpt-5', label: 'GPT-5.x' },
                    { value: 'claude-opus', label: 'Claude Opus 4.5' },
                    { value: 'qwen3-32b', label: '本地 Qwen3-32B' },
                  ]}
                />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item label={`温度（${temp}）`}>
                <Slider min={0} max={1} step={0.05} value={temp} onChange={setTemp} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item label={`证据阈值（${threshold}）`}>
                <Slider min={0.2} max={0.95} step={0.01} value={threshold} onChange={setThreshold} />
              </Form.Item>
            </Col>
          </Row>
          <Section title="回答分级">
            <Space direction="vertical">
              <span>
                T1 模板槽位（价格 / 退款 / 时效 / 保修） <Switch defaultChecked />
              </span>
              <span>
                T2 抽取式（步骤 / FAQ） <Switch defaultChecked />
              </span>
              <span>
                T3 受控生成（解释 / 寒暄） <Switch defaultChecked />
              </span>
            </Space>
          </Section>
          <Section title="硬校验" desc="任一不通过 → 重写一次 → 仍不过则转人工">
            <Space wrap size={[24, 8]}>
              <span>数字白名单 <Switch defaultChecked /></span>
              <span>实体校验 <Switch defaultChecked /></span>
              <span>承诺词 <Switch defaultChecked /></span>
              <span>链接白名单 <Switch defaultChecked /></span>
              <span>隐私脱敏 <Switch defaultChecked /></span>
              <span>强制引用 <Switch defaultChecked /></span>
            </Space>
          </Section>
          <Section title="弃答策略">
            <Radio.Group defaultValue="human">
              <Radio value="human">直接转人工（推荐）</Radio>
              <Radio value="clarify">先澄清一次</Radio>
              <Radio value="fallback">发兜底话术</Radio>
            </Radio.Group>
          </Section>
          <Button type="primary" icon={<SaveOutlined />} onClick={() => message.warning('设置持久化未接入：请修改 agent-pc/config.json 或 groups.json')}>
            保存
          </Button>
        </Form>
      ),
    },
    {
      key: 'perceive',
      label: '感知参数',
      children: (
        <Form layout="vertical" style={{ maxWidth: 760 }}>
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item label="轮询间隔">
                <InputNumber defaultValue={300} addonAfter="ms" style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item label="OCR 置信度阈值">
                <InputNumber defaultValue={0.85} step={0.01} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item label="模板匹配阈值">
                <InputNumber defaultValue={0.85} step={0.01} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item label="截图方式">
                <Select
                  defaultValue="printwindow"
                  options={[
                    { value: 'printwindow', label: 'PrintWindow(PW_RENDERFULLCONTENT)（微信 4.x 实测可用）' },
                    { value: 'bitblt', label: 'BitBlt（4.x 可能空白，仅兜底）' },
                    { value: 'dgc', label: 'Windows.Graphics.Capture（未实现）' },
                  ]}
                />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item label="OCR 引擎">
            <Select
              defaultValue="rapidocr"
              options={[
                { value: 'rapidocr', label: 'RapidOCR（ONNX · CPU）' },
                { value: 'ppocrv5', label: 'PP-OCRv5 server（GPU）' },
                { value: 'hybrid', label: '双引擎 + VLM 兜底（推荐）' },
              ]}
            />
          </Form.Item>
          <Form.Item label="模板库版本">
            <Select
              defaultValue="wx4.2"
              options={[
                { value: 'wx4.2', label: '微信 4.2.x' },
                { value: 'wx4.0', label: '微信 4.0.x' },
                { value: 'wx3.9', label: '微信 3.9.x' },
              ]}
            />
          </Form.Item>
          <Button type="primary" icon={<SaveOutlined />} onClick={() => message.warning('设置持久化未接入：请修改 agent-pc/config.json 或 groups.json')}>
            保存
          </Button>
        </Form>
      ),
    },
    {
      key: 'act',
      label: '执行参数',
      children: (
        <Form layout="vertical" style={{ maxWidth: 760 }}>
          <Section title="拟人化强度">
            <Radio.Group defaultValue="standard" optionType="button" buttonStyle="solid">
              <Radio.Button value="safe">保守</Radio.Button>
              <Radio.Button value="standard">标准</Radio.Button>
              <Radio.Button value="fast">激进（不推荐）</Radio.Button>
            </Radio.Group>
          </Section>
          <Row gutter={16}>
            <Col span={8}>
              <Form.Item label="动作超时">
                <InputNumber defaultValue={3000} addonAfter="ms" style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item label="点击按下时长">
                <InputNumber defaultValue={80} addonAfter="ms" style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item label="按键间隔">
                <InputNumber defaultValue={45} addonAfter="ms" style={{ width: '100%' }} />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item label="失败重试">
            <InputNumber defaultValue={1} addonAfter="次（动作类不自动重试）" style={{ width: 280 }} />
          </Form.Item>
          <Form.Item label="发送前二次校验">
            <Space direction="vertical">
              <span>会话一致 <Switch defaultChecked /></span>
              <span>输入框为空 <Switch defaultChecked /></span>
              <span>@ / 引用对象一致 <Switch defaultChecked /></span>
            </Space>
          </Form.Item>
          <Button type="primary" icon={<SaveOutlined />} onClick={() => message.warning('设置持久化未接入：请修改 agent-pc/config.json 或 groups.json')}>
            保存
          </Button>
        </Form>
      ),
    },
    {
      key: 'rate',
      label: '限速与安全',
      children: (
        <Form layout="vertical" style={{ maxWidth: 760 }}>
          <Alert
            type="warning"
            showIcon
            message="单号突破速率 = 封号；账号池 + 限速 = 容量"
            description="以下为起步值，观察 2 周后再逐步上调（每次不超过 10%）。"
            style={{ marginBottom: 18 }}
          />
          <Row gutter={16}>
            <Col span={8}>
              <Form.Item label="单号 / 分钟">
                <InputNumber defaultValue={6} min={1} max={12} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item label="单号 / 小时">
                <InputNumber defaultValue={60} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item label="单号 / 天">
                <InputNumber defaultValue={600} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item label="单群 / 20 秒">
                <InputNumber defaultValue={1} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item label="同一人 / 天">
                <InputNumber defaultValue={3} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item label="熔断风险分">
                <InputNumber defaultValue={85} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item label="营业时间">
            <Space>
              <InputNumber defaultValue={9} min={0} max={23} />:00
              <span>至</span>
              <InputNumber defaultValue={22} min={0} max={23} />:00
              <span className="text-sub">（其余时间仅 P0，延迟 ×2）</span>
            </Space>
          </Form.Item>
          <Form.Item label="自动熔断">
            <Space direction="vertical">
              <span>收到安全提醒 <Switch defaultChecked /></span>
              <span>发送失败率 &gt; 30% <Switch defaultChecked /></span>
              <span>风险分 &gt; 85 <Switch defaultChecked /></span>
            </Space>
          </Form.Item>
          <Button type="primary" icon={<SaveOutlined />} onClick={() => message.warning('设置持久化未接入：请修改 agent-pc/config.json 或 groups.json')}>
            保存
          </Button>
        </Form>
      ),
    },
    {
      key: 'notify',
      label: '通知与权限',
      children: (
        <Form layout="vertical" style={{ maxWidth: 760 }}>
          <Section title="告警渠道">
            <Space direction="vertical">
              <span>企业微信机器人 <Switch defaultChecked /></span>
              <span>邮件 <Switch defaultChecked /></span>
              <span>短信（critical） <Switch defaultChecked /></span>
            </Space>
          </Section>
          <Divider />
          <Section title="角色">
            <Table
              size="small"
              pagination={false}
              rowKey="role"
              dataSource={[
                { role: '管理员', scope: '全部' },
                { role: '运营', scope: '群组 / 流程 / 校准 / 日志' },
                { role: '只读', scope: '查看' },
                { role: '审计', scope: '审计日志' },
              ]}
              columns={[
                { title: '角色', dataIndex: 'role' },
                { title: '权限', dataIndex: 'scope' },
              ]}
            />
          </Section>
          <Button type="primary" icon={<SaveOutlined />} onClick={() => message.warning('设置持久化未接入：请修改 agent-pc/config.json 或 groups.json')}>
            保存
          </Button>
        </Form>
      ),
    },
  ];

  return (
    <>
      <div className="page-title">
        <div>
          <h2>系统设置</h2>
          <div className="page-sub">配置热更新 · 高风险操作需二次确认并记录审计</div>
        </div>
        <Space>
          <Tag color="blue">v0.1.0</Tag>
          <Button onClick={() => message.warning('设置持久化未接入：请修改配置文件')}>保存全部</Button>
        </Space>
      </div>

      <div className="panel" style={{ padding: '4px 20px 20px' }}>
        <Tabs activeKey={tab} onChange={setTab} items={items} />
      </div>
    </>
  );
}
