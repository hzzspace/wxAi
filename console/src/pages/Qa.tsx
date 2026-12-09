import { useEffect, useRef, useState } from 'react';
import {
  Button,
  Card,
  Descriptions,
  Divider,
  Input,
  message,
  Popconfirm,
  Select,
  Space,
  Tag,
  Typography,
} from 'antd';
import {
  CloudUploadOutlined,
  DatabaseOutlined,
  DeleteOutlined,
  ExperimentOutlined,
  QuestionCircleOutlined,
  SendOutlined,
} from '@ant-design/icons';

const BRAIN = '/brain';

type ModelCfg = {
  provider: string;
  model: string;
  baseUrl: string;
  hasKey: boolean;
  chunks: number;
  syncedAt?: string;
};

type Answer = {
  decision: string;
  text: string;
  tier?: string;
  intent?: string;
  evidenceScore?: number;
  citations?: { title?: string; url?: string; id?: string }[];
  issues?: string[];
  latencyMs?: number;
  route?: any;
};

const DECISION: Record<string, { color: string; label: string }> = {
  answer: { color: 'green', label: '回答' },
  abstain: { color: 'orange', label: '拒答/转人工' },
  handoff: { color: 'blue', label: '转人工' },
};

export default function Qa() {
  const [question, setQuestion] = useState('专业版的标准响应时效是多久？');
  const [asking, setAsking] = useState(false);
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [cfg, setCfg] = useState<ModelCfg | null>(null);
  const [provider, setProvider] = useState('static');
  const [baseUrl, setBaseUrl] = useState('');
  const [model, setModel] = useState('');
  const [apiKey, setApiKey] = useState('');
  const [docTitle, setDocTitle] = useState('');
  const [uploading, setUploading] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const loadModels = () =>
    fetch(`${BRAIN}/models`)
      .then((r) => r.json())
      .then((j) => {
        setCfg(j);
        setProvider(j.provider || 'static');
        setBaseUrl(j.baseUrl || '');
        setModel(j.model || '');
      })
      .catch(() => message.error('Brain 未启动（8100）'));

  useEffect(() => {
    loadModels();
  }, []);

  const ask = async () => {
    if (!question.trim()) return;
    setAsking(true);
    setAnswer(null);
    try {
      const r = await fetch(`${BRAIN}/answer`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          question,
          conv_id: 'qa-console',
          group: '控制台测试',
          account: '测试',
          history: [],
        }),
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      setAnswer(await r.json());
    } catch (e: any) {
      message.error(`提问失败：${e.message || e}`);
    } finally {
      setAsking(false);
    }
  };

  const applyModel = async () => {
    try {
      const r = await fetch(`${BRAIN}/model`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ provider, base_url: baseUrl, api_key: apiKey, model }),
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      message.success('模型已切换（仅当前进程有效）');
      setApiKey('');
      loadModels();
    } catch (e: any) {
      message.error(`切换失败：${e.message || e}`);
    }
  };

  const upload = async () => {
    const f = fileRef.current?.files?.[0];
    if (!f) {
      message.warning('先选择文件（txt / md / jsonl / csv）');
      return;
    }
    setUploading(true);
    try {
      const text = await f.text();
      const r = await fetch(`${BRAIN}/ingest/text`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title: docTitle || f.name, text, source: 'upload' }),
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const j = await r.json();
      message.success(`已入库 ${j.ingested} 块，共 ${j.chunks} 块`);
      setDocTitle('');
      if (fileRef.current) fileRef.current.value = '';
      loadModels();
    } catch (e: any) {
      message.error(`上传失败：${e.message || e}`);
    } finally {
      setUploading(false);
    }
  };

  const resetKb = async () => {
    try {
      await fetch(`${BRAIN}/kb/reset`, { method: 'POST' });
      message.success('知识库已清空');
      loadModels();
    } catch {
      message.error('清空失败');
    }
  };

  const d = answer ? DECISION[answer.decision] || { color: 'default', label: answer.decision } : null;

  return (
    <>
      <div className="page-title">
        <div>
          <h2>知识库问答</h2>
          <div className="page-sub">
            直接调用 Brain（8100）· 可切换模型 · 上传文件即时入库；同一套引擎就是群里回复用的
          </div>
        </div>
        <Space>
          <Tag icon={<DatabaseOutlined />}>知识块 {cfg?.chunks ?? '-'}</Tag>
          <Tag color={cfg?.provider === 'static' ? 'default' : 'green'}>
            模型 {cfg?.provider || '-'} {cfg?.model ? `/ ${cfg.model}` : ''}
          </Tag>
          <Popconfirm title="清空知识库（含内置样例）？" onConfirm={resetKb} okText="清空" cancelText="取消">
            <Button danger size="small" icon={<DeleteOutlined />}>清空知识库</Button>
          </Popconfirm>
        </Space>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1.4fr) minmax(320px, 1fr)', gap: 16 }}>
        <div>
          <Card size="small" title={<Space><QuestionCircleOutlined />提问</Space>} style={{ borderRadius: 12 }}>
            <Input.TextArea
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              autoSize={{ minRows: 3, maxRows: 8 }}
              placeholder="输入问题，例如：专业版的标准响应时效是多久？"
              onPressEnter={(e) => {
                if (!e.shiftKey) {
                  e.preventDefault();
                  ask();
                }
              }}
            />
            <Space style={{ marginTop: 10 }}>
              <Button type="primary" icon={<SendOutlined />} loading={asking} onClick={ask}>提问</Button>
              <span className="text-sub">Enter 发送，Shift+Enter 换行</span>
            </Space>
          </Card>

          <Card
            size="small"
            title={<Space><ExperimentOutlined />回答</Space>}
            style={{ borderRadius: 12, marginTop: 16, minHeight: 200 }}
          >
            {!answer ? (
              <div className="text-sub">还没有提问结果</div>
            ) : (
              <>
                <Space wrap style={{ marginBottom: 10 }}>
                  <Tag color={d?.color}>{d?.label}</Tag>
                  {answer.tier && <Tag>{answer.tier}</Tag>}
                  {typeof answer.evidenceScore === 'number' && (
                    <Tag color={answer.evidenceScore >= 0.4 ? 'green' : 'orange'}>
                      证据分 {answer.evidenceScore.toFixed(2)}
                    </Tag>
                  )}
                  {answer.issues?.length ? <Tag color="volcano">{answer.issues.join(', ')}</Tag> : null}
                </Space>
                <Typography.Paragraph style={{ fontSize: 15, lineHeight: 1.8, marginBottom: 12 }}>
                  {answer.text || '（无文本）'}
                </Typography.Paragraph>
                {!!answer.citations?.length && (
                  <>
                    <Divider style={{ margin: '8px 0' }} />
                    <div className="text-sub" style={{ marginBottom: 6 }}>引用</div>
                    {answer.citations.map((c, i) => (
                      <div key={i} style={{ fontSize: 12, marginBottom: 4 }}>
                        <Tag>来源</Tag>
                        {c.url ? <a href={c.url} target="_blank" rel="noreferrer">{c.title || c.url}</a> : (c.title || c.id)}
                      </div>
                    ))}
                  </>
                )}
                <Divider style={{ margin: '8px 0' }} />
                <Descriptions size="small" column={2} items={[
                  { key: 'intent', label: '意图', children: answer.intent || '-' },
                  { key: 'decision', label: '决策', children: answer.decision },
                ]} />
              </>
            )}
          </Card>
        </div>

        <div>
          <Card size="small" title="模型" style={{ borderRadius: 12 }}>
            <Space direction="vertical" style={{ width: '100%' }} size={10}>
              <Select
                value={provider}
                onChange={setProvider}
                style={{ width: '100%' }}
                options={[
                  { value: 'static', label: '内置提取式（不调模型，最稳）' },
                  { value: 'compatible', label: 'OpenAI 兼容（DeepSeek / Ollama / vLLM）' },
                  { value: 'openai', label: 'OpenAI' },
                  { value: 'anthropic', label: 'Anthropic Claude' },
                ]}
              />
              {provider !== 'static' && (
                <>
                  <Input
                    value={baseUrl}
                    onChange={(e) => setBaseUrl(e.target.value)}
                    placeholder="Base URL，例如 https://api.deepseek.com/v1"
                  />
                  <Input
                    value={model}
                    onChange={(e) => setModel(e.target.value)}
                    placeholder="模型名，例如 deepseek-chat"
                  />
                  <Input.Password
                    value={apiKey}
                    onChange={(e) => setApiKey(e.target.value)}
                    placeholder="API Key（只存在当前进程内存）"
                  />
                </>
              )}
              <Button type="primary" block onClick={applyModel}>应用模型</Button>
              <div className="text-sub" style={{ fontSize: 11 }}>
                说明：不填 Key 时仅「内置提取式」可用；切换只影响当前 Brain 进程，重启恢复环境变量配置。
              </div>
            </Space>
          </Card>

          <Card size="small" title={<Space><CloudUploadOutlined />上传知识库</Space>} style={{ borderRadius: 12, marginTop: 16 }}>
            <Space direction="vertical" style={{ width: '100%' }} size={10}>
              <Input
                value={docTitle}
                onChange={(e) => setDocTitle(e.target.value)}
                placeholder="文档标题（留空用文件名）"
              />
              <input ref={fileRef} type="file" accept=".txt,.md,.markdown,.jsonl,.csv" />
              <Button type="primary" block icon={<CloudUploadOutlined />} loading={uploading} onClick={upload}>
                上传并入库
              </Button>
              <div className="text-sub" style={{ fontSize: 11 }}>
                支持 txt / md / jsonl / csv（UTF-8）。入库后立即参与检索；同一套知识库供群回复使用。
              </div>
            </Space>
          </Card>
        </div>
      </div>
    </>
  );
}
