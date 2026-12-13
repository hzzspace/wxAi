import { useEffect, useRef, useState } from 'react';
import {
  Button,
  Card,
  Descriptions,
  Divider,
  Input,
  InputNumber,
  message,
  Popconfirm,
  Select,
  Space,
  Switch,
  Tag,
  Typography,
  Alert,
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

  const [embedProvider, setEmbedProvider] = useState('dashscope');
  const [embedModel, setEmbedModel] = useState('text-embedding-v3');
  const [embedKey, setEmbedKey] = useState('');
  const [rerankProvider, setRerankProvider] = useState('llm');
  const [rerankModel, setRerankModel] = useState('gte-rerank-v2');
  const [rerankKey, setRerankKey] = useState('');
  const [providers, setProviders] = useState<any>(null);
  const [savingProviders, setSavingProviders] = useState(false);
  const [expandQuery, setExpandQuery] = useState(true);
  const [zoho, setZoho] = useState({
    dc: 'com',
    sources: 'desk_kb,crm_solutions,crm_products',
    since: '',
    client_id: '',
    client_secret: '',
    refresh_token: '',
    org_id: '',
  });
  const [sync, setSync] = useState<any>(null);
  const [syncing, setSyncing] = useState(false);
  const [webProducts, setWebProducts] = useState<string[]>(['desk', 'crm']);
  const [webLocale, setWebLocale] = useState('en');
  const [webLimit, setWebLimit] = useState<number>(300);
  const [webRefresh, setWebRefresh] = useState<number>(0);
  const [webSync, setWebSync] = useState<any>(null);
  const [redirectUri, setRedirectUri] = useState('http://localhost:8100/sync/zoho/callback');
  const [zohoCfg, setZohoCfg] = useState<any>(null);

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

  const loadProviders = () =>
    fetch(`${BRAIN}/providers`)
      .then((r) => r.json())
      .then((j) => {
        setProviders(j);
        if (j.config) {
          setEmbedProvider(j.config.embed_provider || 'dashscope');
          setEmbedModel(j.config.embed_model || 'text-embedding-v3');
          setRerankProvider(j.config.rerank_provider || 'llm');
          setRerankModel(j.config.rerank_model || 'gte-rerank-v2');
          setExpandQuery(j.config.expand_query !== false);
        }
      })
      .catch(() => undefined);

  const loadSync = () =>
    fetch(`${BRAIN}/sync/status`)
      .then((r) => r.json())
      .then((j) => {
        setSync(j);
        setSyncing(!!j.running);
      })
      .catch(() => undefined);

  const loadZohoCfg = () =>
    fetch(`${BRAIN}/sync/zoho/config`)
      .then((r) => r.json())
      .then((j) => {
        setZohoCfg(j);
        if (j.redirect_uri) setRedirectUri(j.redirect_uri);
        setZoho((z) => ({
          ...z,
          dc: j.dc || z.dc,
          client_id: j.client_id || z.client_id,
          org_id: j.org_id || z.org_id,
        }));
      })
      .catch(() => undefined);

  const openZohoAuth = async () => {
    try {
      const r = await fetch(`${BRAIN}/sync/zoho/auth-url`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          dc: zoho.dc,
          client_id: zoho.client_id,
          client_secret: zoho.client_secret,
          redirect_uri: redirectUri,
        }),
      });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || '生成授权链接失败');
      window.open(j.url, '_blank');
    } catch (e: any) {
      message.error(String(e.message || e));
    }
  };

  const loadWebSync = () =>
    fetch(`${BRAIN}/sync/web/status`)
      .then((r) => r.json())
      .then(setWebSync)
      .catch(() => undefined);

  const startWebSync = async () => {
    if (!webProducts.length) {
      message.warning('至少选一个产品');
      return;
    }
    try {
      const r = await fetch(`${BRAIN}/sync/web`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          products: webProducts,
          locale: webLocale,
          limit: webLimit || 300,
          refresh_days: webRefresh || 0,
        }),
      });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || '启动失败');
      message.success('官方文档同步已启动（后台）');
      loadWebSync();
    } catch (e: any) {
      message.error(String(e.message || e));
    }
  };

  const resetWeb = async () => {
    try {
      await fetch(`${BRAIN}/sync/web/reset`, { method: 'POST' });
      message.success('官方文档索引已清空');
      loadWebSync();
      loadModels();
    } catch {
      message.error('清空失败');
    }
  };

  useEffect(() => {
    loadModels();
    loadProviders();
    loadSync();
    loadZohoCfg();
    loadWebSync();
    const t = setInterval(() => {
      loadProviders();
      loadSync();
      loadWebSync();
    }, 4000);
    return () => clearInterval(t);
  }, []);

  const saveProviders = async () => {
    setSavingProviders(true);
    try {
      const payload: any = {
        embed_provider: embedProvider,
        embed_model: embedModel,
        rerank_provider: rerankProvider,
        rerank_model: rerankModel,
        expand_query: expandQuery,
      };
      if (embedKey) payload.embed_api_key = embedKey;
      if (rerankKey) payload.rerank_api_key = rerankKey;
      const r = await fetch(`${BRAIN}/providers`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || '保存失败');
      message.success('已保存，正在重建向量索引（后台）');
      setEmbedKey('');
      setRerankKey('');
      loadProviders();
    } catch (e: any) {
      message.error(String(e.message || e));
    } finally {
      setSavingProviders(false);
    }
  };

  const startSync = async () => {
    setSyncing(true);
    try {
      const r = await fetch(`${BRAIN}/sync/zoho`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(zoho),
      });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || '启动失败');
      message.success('Zoho 同步已启动（后台）');
      loadSync();
    } catch (e: any) {
      setSyncing(false);
      message.error(String(e.message || e));
    }
  };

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
                  <Space wrap size={6}>
                    <Button size="small" onClick={() => { setProvider('compatible'); setBaseUrl('https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1'); setModel('deepseek-v4.1-flash'); }}>
                      阿里云 Token Plan
                    </Button>
                    <Button size="small" onClick={() => { setProvider('compatible'); setBaseUrl('https://dashscope.aliyuncs.com/compatible-mode/v1'); setModel('qwen-plus'); }}>
                      百炼
                    </Button>
                    <Button size="small" onClick={() => { setProvider('compatible'); setBaseUrl('https://api.deepseek.com/v1'); setModel('deepseek-chat'); }}>
                      DeepSeek
                    </Button>
                  </Space>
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
                    placeholder="API Key（会保存到本机 kb/data/providers.json）"
                  />
                </>
              )}
              <Button type="primary" block onClick={applyModel}>应用模型</Button>
              <div className="text-sub" style={{ fontSize: 11 }}>
                说明：不填 Key 时仅「内置提取式」可用；保存后会自动重建重排/改写（都复用同一个模型）。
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
          <Card size="small" title="检索增强（Embedding / Rerank）" style={{ borderRadius: 12, marginTop: 16 }}>
            <Space direction="vertical" style={{ width: '100%' }} size={10}>
              <div className="text-sub" style={{ fontSize: 11 }}>
                当前向量：{providers?.dense ?? 0} 条 · 状态：
                <Tag color={providers?.embedding?.status === 'ready' ? 'green' : providers?.embedding?.status === 'error' ? 'red' : 'default'}>
                  {providers?.embedding?.status || '-'}
                </Tag>
                {providers?.embedding?.error ? <span style={{ color: '#cf1322' }}>{providers.embedding.error}</span> : null}
              </div>
              <Select
                value={embedProvider}
                onChange={setEmbedProvider}
                style={{ width: '100%' }}
                options={[
                  { value: 'dashscope', label: 'Embedding · 阿里云百炼（text-embedding-v3）' },
                  { value: 'siliconflow', label: 'Embedding · SiliconFlow（bge-m3）' },
                  { value: 'openai', label: 'Embedding · OpenAI' },
                  { value: 'compatible', label: 'Embedding · 其他 OpenAI 兼容' },
                  { value: 'none', label: '不启用向量（仅词面检索）' },
                ]}
              />
              {embedProvider !== 'none' && (
                <>
                  <Input value={embedModel} onChange={(e) => setEmbedModel(e.target.value)} placeholder="Embedding 模型名" />
                  <Input.Password
                    value={embedKey}
                    onChange={(e) => setEmbedKey(e.target.value)}
                    placeholder={providers?.config?.embed_api_key ? `Key 已保存（${providers.config.embed_api_key}），留空不修改` : 'Embedding API Key'}
                  />
                </>
              )}
              <Select
                value={rerankProvider}
                onChange={setRerankProvider}
                style={{ width: '100%' }}
                options={[
                  { value: 'llm', label: 'Rerank · 用当前对话模型重排（无需额外 Key，推荐）' },
                  { value: 'dashscope', label: 'Rerank · 百炼（gte-rerank-v2）' },
                  { value: 'siliconflow', label: 'Rerank · SiliconFlow（bge-reranker-v2-m3）' },
                  { value: 'compatible', label: 'Rerank · 其他兼容接口' },
                  { value: 'none', label: '不启用重排（仅 RRF）' },
                ]}
              />
              {rerankProvider !== 'none' && (
                <>
                  <Input value={rerankModel} onChange={(e) => setRerankModel(e.target.value)} placeholder="Rerank 模型名" />
                  <Input.Password
                    value={rerankKey}
                    onChange={(e) => setRerankKey(e.target.value)}
                    placeholder={providers?.config?.rerank_api_key ? `Key 已保存（${providers.config.rerank_api_key}），留空不修改` : 'Rerank API Key'}
                  />
                </>
              )}
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <span style={{ fontSize: 12 }}>口语问法自动改写（专业版→Professional 等）</span>
                <Switch checked={expandQuery} onChange={setExpandQuery} />
              </div>
              <div className="text-sub" style={{ fontSize: 11 }}>
                当前重排：{providers?.rerank?.provider === 'llm' ? `对话模型（${providers?.rerank?.model || '未配置'}）` : (providers?.rerank?.provider || '未配置')}
              </div>
              <Button type="primary" block loading={savingProviders} onClick={saveProviders}>
                保存并重建向量
              </Button>
              <div className="text-sub" style={{ fontSize: 11 }}>
                准确率关键：混合检索（BM25+向量）→ 重排 → 只按引用回答。密钥只存在本机 kb/data/providers.json。
              </div>
            </Space>
          </Card>

          <Card size="small" title="Zoho 官方文档同步（推荐 · 无需 OAuth）" style={{ borderRadius: 12, marginTop: 16 }}>
            <Space direction="vertical" style={{ width: '100%' }} size={10}>
              <Select
                mode="multiple"
                value={webProducts}
                onChange={setWebProducts}
                style={{ width: '100%' }}
                maxTagCount="responsive"
                options={[
                  { value: 'desk', label: 'Zoho Desk' },
                  { value: 'crm', label: 'Zoho CRM' },
                  { value: 'books', label: 'Zoho Books' },
                  { value: 'invoice', label: 'Zoho Invoice' },
                  { value: 'inventory', label: 'Zoho Inventory' },
                  { value: 'people', label: 'Zoho People' },
                  { value: 'recruit', label: 'Zoho Recruit' },
                  { value: 'projects', label: 'Zoho Projects' },
                  { value: 'sprints', label: 'Zoho Sprints' },
                  { value: 'mail', label: 'Zoho Mail' },
                  { value: 'workplace', label: 'Zoho Workplace' },
                  { value: 'creator', label: 'Zoho Creator' },
                  { value: 'campaigns', label: 'Zoho Campaigns' },
                  { value: 'assist', label: 'Zoho Assist' },
                  { value: 'meeting', label: 'Zoho Meeting' },
                  { value: 'notebook', label: 'Zoho Notebook' },
                  { value: 'payments', label: 'Zoho Payments' },
                  { value: 'sites', label: 'Zoho Sites' },
                  { value: 'workdrive', label: 'Zoho WorkDrive' },
                  { value: 'catalyst', label: 'Zoho Catalyst' },
                  { value: 'analytics', label: 'Zoho Analytics' },
                  { value: 'flow', label: 'Zoho Flow' },
                  { value: 'salesiq', label: 'Zoho SalesIQ' },
                  { value: 'teaminbox', label: 'Zoho TeamInbox' },
                  { value: 'forms', label: 'Zoho Forms' },
                  { value: 'survey', label: 'Zoho Survey' },
                  { value: 'sign', label: 'Zoho Sign' },
                  { value: 'learn', label: 'Zoho Learn' },
                  { value: 'commerce', label: 'Zoho Commerce' },
                  { value: 'billing', label: 'Zoho Billing' },
                ]}
              />
              <Space wrap>
                <Select
                  value={webLocale}
                  onChange={setWebLocale}
                  style={{ width: 150 }}
                  options={[
                    { value: 'en', label: '国际版英文（最新，推荐）' },
                    { value: 'zh', label: '仅中文（更新较慢）' },
                    { value: 'auto', label: '中文优先（自动）' },
                  ]}
                />
                <InputNumber
                  min={10}
                  max={5000}
                  value={webLimit}
                  onChange={(v) => setWebLimit(Number(v || 300))}
                  style={{ width: 150 }}
                  placeholder="本次最多篇数"
                />
                <InputNumber
                  min={0}
                  max={365}
                  value={webRefresh}
                  onChange={(v) => setWebRefresh(Number(v || 0))}
                  style={{ width: 170 }}
                  placeholder="重抓 N 天前（0=不重抓）"
                />
              </Space>
              <Space wrap>
                <Button type="primary" loading={!!webSync?.running} onClick={startWebSync}>
                  开始同步官方文档
                </Button>
                <Popconfirm title="清空已抓取的官方文档？" onConfirm={resetWeb} okText="清空" cancelText="取消">
                  <Button danger>清空官方文档</Button>
                </Popconfirm>
              </Space>
              {webSync?.running && (
                <Alert
                  type="info"
                  showIcon
                  message={
                    webSync?.progress?.phase === 'discover'
                      ? `正在遍历官方文档分类：已发现 ${webSync?.progress?.discovered ?? 0} 篇（已扫 ${webSync?.progress?.categories ?? 0} 个分类）`
                      : `同步中 ${webSync?.progress?.done ?? 0}/${webSync?.progress?.total ?? 0} · 已更新 ${webSync?.progress?.changed ?? 0} · 失败 ${webSync?.progress?.failed ?? 0}`
                  }
                />
              )}
              {webSync?.error && <Alert type="error" showIcon message={webSync.error} />}
              {webSync?.result && (
                <div className="text-sub" style={{ fontSize: 11 }}>
                  上次同步：发现 {webSync.result.discovered} 篇 · 抓取 {webSync.result.fetched} 篇 · 更新{' '}
                  {webSync.result.changed} 篇 · 新增块 {webSync.result.chunks} · 文档总量 {webSync.result.docsTotal} ·
                  知识块 {webSync.result.chunksTotal} · 耗时 {webSync.result.seconds}s
                  {webSync.result.errors?.length ? ` · 错误 ${webSync.result.errors.length}` : ''}
                </div>
              )}
              <div className="text-sub" style={{ fontSize: 11 }}>
                国际版（help.zoho.com）更新最快，中文帮助中心（help.zoho.com.cn）内容较旧且不少文章只有截图。
                Desk / CRM 只有英文官方文档，回答时由模型用中文表达。首次先选 Desk + CRM、上限 900 篇，跑不完再点一次会续传。
              </div>
            </Space>
          </Card>

          <Card size="small" title="私有 Desk 知识（可选 · 需要 OAuth）" style={{ borderRadius: 12, marginTop: 16 }}>
            <Space direction="vertical" style={{ width: '100%' }} size={10}>
              <Space wrap>
                <Select
                  value={zoho.dc}
                  onChange={(v) => setZoho((z) => ({ ...z, dc: v }))}
                  style={{ width: 110 }}
                  options={[
                    { value: 'com', label: 'zoho.com' },
                    { value: 'com.cn', label: 'zoho.com.cn' },
                    { value: 'eu', label: 'zoho.eu' },
                    { value: 'in', label: 'zoho.in' },
                    { value: 'com.au', label: 'zoho.com.au' },
                    { value: 'jp', label: 'zoho.jp' },
                    { value: 'ca', label: 'zoho.ca' },
                  ]}
                />
                <Input
                  value={zoho.sources}
                  onChange={(e) => setZoho((z) => ({ ...z, sources: e.target.value }))}
                  placeholder="sources: desk_kb,crm_solutions"
                  style={{ width: 240 }}
                />
                <Input
                  value={zoho.since}
                  onChange={(e) => setZoho((z) => ({ ...z, since: e.target.value }))}
                  placeholder="since（可选，ISO 时间）"
                  style={{ width: 190 }}
                />
              </Space>
              <Input value={zoho.client_id} onChange={(e) => setZoho((z) => ({ ...z, client_id: e.target.value }))} placeholder="Zoho Client ID" />
              <Input.Password value={zoho.client_secret} onChange={(e) => setZoho((z) => ({ ...z, client_secret: e.target.value }))} placeholder="Zoho Client Secret" />
              <Input.Password value={zoho.refresh_token} onChange={(e) => setZoho((z) => ({ ...z, refresh_token: e.target.value }))} placeholder="Zoho Refresh Token" />
              <Input value={zoho.org_id} onChange={(e) => setZoho((z) => ({ ...z, org_id: e.target.value }))} placeholder="Desk Org ID" />
              <Input
                value={redirectUri}
                onChange={(e) => setRedirectUri(e.target.value)}
                placeholder="OAuth Redirect URI（必须与 Zoho API Console 完全一致）"
              />
              <Space wrap>
                <Button onClick={openZohoAuth}>① 打开 Zoho 授权页</Button>
                <Tag color={zohoCfg?.has_refresh ? 'green' : 'default'}>
                  {zohoCfg?.has_refresh ? '已授权' : '未授权'}
                </Tag>
                <span className="text-sub" style={{ fontSize: 11 }}>授权成功会自动回填 refresh_token</span>
              </Space>
              <Button type="primary" block loading={syncing} onClick={startSync}>
                开始同步 Zoho 知识
              </Button>
              {sync?.running && <Alert type="info" showIcon message="正在同步（后台），完成后自动入库并向量化" />}
              {sync?.error && <Alert type="error" showIcon message={sync.error} />}
              {sync?.result && (
                <div className="text-sub" style={{ fontSize: 11 }}>
                  上次同步：文档 {sync.result.docs ?? '-'} · 新增块 {sync.result.chunks ?? '-'} · 总块 {sync.result.chunksTotal ?? '-'}
                  {sync.result.errors?.length ? ` · 错误 ${sync.result.errors.length}` : ''}
                </div>
              )}
              <div className="text-sub" style={{ fontSize: 11 }}>
                Zoho 的正式知识走 Desk Articles / CRM 模块，需要 OAuth（client_id/secret/refresh_token）。
              </div>
            </Space>
          </Card>
        </div>
      </div>
    </>
  );
}
