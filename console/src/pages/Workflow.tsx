import { useCallback, useMemo, useState, type DragEvent, type ReactNode } from 'react';
import {
  ReactFlow,
  ReactFlowProvider,
  Background,
  Controls,
  MiniMap,
  useNodesState,
  useEdgesState,
  useReactFlow,
  addEdge,
  Handle,
  Position,
  MarkerType,
  type Node,
  type Edge,
  type NodeProps,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import {
  Button,
  Space,
  Tag,
  Input,
  Switch,
  Divider,
  Tooltip,
  Segmented,
  message,
} from 'antd';
import {
  CaretRightOutlined,
  PauseOutlined,
  StepForwardOutlined,
  StopOutlined,
  SaveOutlined,
  CloudUploadOutlined,
  ApiOutlined,
  RobotOutlined,
  BranchesOutlined,
  ScanOutlined,
  ThunderboltOutlined,
  AimOutlined,
  UserOutlined,
  ExperimentOutlined,
} from '@ant-design/icons';
import { useUI, WORKFLOW_SEQUENCE } from '../store';
import {
  initialNodes,
  initialEdges,
  CATEGORY_COLOR,
  CATEGORY_LABEL,
  NODE_PARAMS,
} from '../workflowData';

const ICONS: Record<string, ReactNode> = {
  trigger: <ThunderboltOutlined />,
  perceive: <ScanOutlined />,
  logic: <BranchesOutlined />,
  ai: <RobotOutlined />,
  act: <AimOutlined />,
  human: <UserOutlined />,
};

function WfNode({ data, selected }: NodeProps) {
  const d = data as any;
  return (
    <div
      className={`wf-node st-${d.status || 'idle'} ${selected ? 'selected' : ''}`}
      style={{ position: 'relative' }}
    >
      {d.bp && <div className="wf-node-bp" title="断点" />}
      <Handle type="target" position={Position.Top} style={{ opacity: 0 }} />
      <div className="wf-node-head">
        <div
          className="wf-node-icon"
          style={{ background: CATEGORY_COLOR[d.category] || '#3370ff' }}
        >
          {ICONS[d.category]}
        </div>
        <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis' }}>
          {d.title}
        </span>
        <span style={{ color: 'var(--text-4)', fontSize: 12 }}>⋮</span>
      </div>
      <div className="wf-node-body">{d.summary}</div>
      <Handle type="source" position={Position.Bottom} style={{ opacity: 0 }} />
    </div>
  );
}

const nodeTypes = { wf: WfNode };

const PALETTE: Array<{ cat: string; items: Array<[string, string]> }> = [
  {
    cat: '触发',
    items: [
      ['trigger.atBadge', '监听 @ 角标'],
      ['trigger.keyword', '关键词触发'],
      ['trigger.schedule', '定时巡检'],
    ],
  },
  {
    cat: '感知',
    items: [
      ['perceive.capture', '截图'],
      ['perceive.locateLayout', '定位布局'],
      ['perceive.templateMatch', '模板匹配'],
      ['perceive.ocr', 'OCR 识别'],
      ['perceive.readConversation', '读取会话'],
    ],
  },
  {
    cat: '逻辑',
    items: [
      ['logic.if', '条件分支'],
      ['logic.loop', '循环'],
      ['logic.delay', '延时'],
      ['logic.setVar', '变量赋值'],
    ],
  },
  {
    cat: 'AI',
    items: [
      ['ai.callAgent', '调用 Agent'],
      ['ai.guard', '输出护栏'],
      ['ai.retrieve', '知识检索'],
    ],
  },
  {
    cat: '动作',
    items: [
      ['act.findAnchor', '定位特征'],
      ['act.click', '点击'],
      ['act.paste', '粘贴'],
      ['act.atMention', '@ / 引用'],
      ['act.send', '发送'],
    ],
  },
  {
    cat: '人工',
    items: [
      ['human.review', '人工审核'],
      ['human.transfer', '转人工'],
    ],
  },
];

function WorkflowInner() {
  const [nodes, setNodes, onNodesChange] = useNodesState(initialNodes);
  const [edges, setEdges, onEdgesChange] = useEdgesState(initialEdges);
  const [selectedId, setSelectedId] = useState<string>('n5');
  const [zoom, setZoom] = useState(0.75);
  const { screenToFlowPosition, zoomTo } = useReactFlow();

  const status = useUI((s) => s.nodeStatus);
  const bps = useUI((s) => s.breakpoints);
  const runStatus = useUI((s) => s.runStatus);
  const activeNode = useUI((s) => s.activeNode);
  const startRun = useUI((s) => s.startRun);
  const pauseRun = useUI((s) => s.pauseRun);
  const resumeRun = useUI((s) => s.resumeRun);
  const stepRun = useUI((s) => s.stepRun);
  const stopRun = useUI((s) => s.stopRun);
  const toggleBp = useUI((s) => s.toggleBreakpoint);

  const displayNodes = useMemo(
    () =>
      nodes.map((n) => ({
        ...n,
        data: { ...n.data, status: status[n.id] || 'idle', bp: !!bps[n.id] },
      })),
    [nodes, status, bps],
  );

  const displayEdges = useMemo(
    () =>
      edges.map((e) => ({
        ...e,
        className: status[e.target] === 'running' ? 'running' : '',
      })),
    [edges, status],
  );

  const onConnect = useCallback(
    (c: any) => setEdges((eds) => addEdge({ ...c, type: 'smoothstep', markerEnd: { type: MarkerType.ArrowClosed } }, eds)),
    [setEdges],
  );

  const onDrop = useCallback(
    (ev: DragEvent) => {
      ev.preventDefault();
      const raw = ev.dataTransfer.getData('application/wxai-node');
      if (!raw) return;
      const def = JSON.parse(raw);
      const pos = screenToFlowPosition({ x: ev.clientX, y: ev.clientY });
      const id = `n_${Date.now()}`;
      setNodes((ns) => [
        ...ns,
        {
          id,
          type: 'wf',
          position: pos,
          data: {
            kind: def.kind,
            title: def.title,
            summary: '未配置',
            category: def.category,
            status: 'idle',
            bp: false,
          },
        } as Node,
      ]);
      message.success(`已添加节点：${def.title}`);
    },
    [screenToFlowPosition, setNodes],
  );

  const selected = nodes.find((n) => n.id === selectedId);
  const params = selected ? NODE_PARAMS[selected.id] || [] : [];
  const titleMap = useMemo(() => {
    const m: Record<string, string> = {};
    initialNodes.forEach((n) => (m[n.id] = (n.data as any).title));
    return m;
  }, []);

  const onTestNode = () => {
    if (!selected) return;
    message.info(`已高亮「${(selected.data as any).title}」的目标位置（试运行不产生副作用）`);
  };

  return (
    <div className="wf-root">
      <div className="wf-toolbar">
        <b style={{ fontSize: 14 }}>@触发-知识库自动回复</b>
        <Tag color="blue">本地编辑</Tag>
        <Tag>未接入实机执行</Tag>
        <Divider type="vertical" />
        {runStatus === 'running' ? (
          <Button icon={<PauseOutlined />} onClick={pauseRun}>
            暂停
          </Button>
        ) : (
          <Button
            type="primary"
            icon={<CaretRightOutlined />}
            onClick={runStatus === 'paused' ? resumeRun : startRun}
          >
            {runStatus === 'paused' ? '继续' : '运行'}
          </Button>
        )}
        <Button icon={<StepForwardOutlined />} onClick={stepRun}>
          单步
        </Button>
        <Button danger icon={<StopOutlined />} onClick={stopRun}>
          停止
        </Button>
        <Divider type="vertical" />
        <Tag color={runStatus === 'running' ? 'processing' : runStatus === 'paused' ? 'orange' : runStatus === 'done' ? 'green' : 'default'}>
          {runStatus === 'running'
            ? 'RUNNING'
            : runStatus === 'paused'
              ? `PAUSED @ ${activeNode || '-'}`
              : runStatus === 'done'
                ? 'DONE'
                : 'IDLE'}
        </Tag>
        {runStatus !== 'idle' && (
          <span className="text-sub mono">当前：{activeNode || '—'}</span>
        )}
        <div style={{ flex: 1 }} />
        <Segmented
          size="small"
          value={zoom}
          onChange={(v) => {
            setZoom(v as number);
            zoomTo(v as number, { duration: 200 });
          }}
          options={[
            { label: '50%', value: 0.5 },
            { label: '75%', value: 0.75 },
            { label: '100%', value: 1 },
            { label: '125%', value: 1.25 },
          ]}
        />
        <Button icon={<SaveOutlined />}>保存</Button>
        <Button type="primary" icon={<CloudUploadOutlined />}>
          发布
        </Button>
      </div>

      <div className="wf-palette">
        {PALETTE.map((g) => (
          <div key={g.cat}>
            <div className="wf-palette-group">{g.cat}</div>
            {g.items.map(([kind, title]) => (
              <div
                key={kind}
                className="wf-palette-item"
                draggable
                onDragStart={(e) => {
                  e.dataTransfer.setData(
                    'application/wxai-node',
                    JSON.stringify({ kind, title, category: kind.split('.')[0] }),
                  );
                  e.dataTransfer.effectAllowed = 'move';
                }}
                onClick={() => message.info(`拖拽「${title}」到画布`)}
              >
                <span
                  style={{
                    width: 18,
                    height: 18,
                    borderRadius: 5,
                    background: CATEGORY_COLOR[kind.split('.')[0]],
                    display: 'grid',
                    placeItems: 'center',
                    color: '#fff',
                    fontSize: 10,
                  }}
                >
                  {ICONS[kind.split('.')[0]]}
                </span>
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{title}</span>
              </div>
            ))}
          </div>
        ))}
      </div>

      <div className="wf-canvas" onDrop={onDrop} onDragOver={(e) => e.preventDefault()}>
        <ReactFlow
          nodes={displayNodes}
          edges={displayEdges}
          nodeTypes={nodeTypes}
          onNodesChange={onNodesChange}
          onEdgesChange={onEdgesChange}
          onConnect={onConnect}
          onNodeClick={(_, n) => setSelectedId(n.id)}
          onPaneClick={() => setSelectedId('')}
          fitView
          minZoom={0.25}
          maxZoom={2}
          proOptions={{ hideAttribution: true }}
        >
          <Background gap={16} size={1} color="var(--border-light)" />
          <Controls showInteractive={false} />
          <MiniMap
            pannable
            zoomable
            nodeColor={(n: any) => CATEGORY_COLOR[(n.data as any)?.category] || '#c9cdd4'}
            style={{ background: 'var(--bg-container)', width: 150, height: 100 }}
          />
        </ReactFlow>
      </div>

      <div className="wf-inspector">
        {!selected && (
          <div className="text-sub" style={{ paddingTop: 20 }}>
            选择一个节点查看属性
          </div>
        )}
        {selected && (
          <>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <span
                style={{
                  width: 22,
                  height: 22,
                  borderRadius: 6,
                  background: CATEGORY_COLOR[(selected.data as any).category],
                  display: 'grid',
                  placeItems: 'center',
                  color: '#fff',
                  fontSize: 11,
                }}
              >
                {ICONS[(selected.data as any).category]}
              </span>
              <b>{(selected.data as any).title}</b>
            </div>
            <div className="text-sub mono" style={{ marginTop: 4 }}>
              {selected.id} · {CATEGORY_LABEL[(selected.data as any).category]}
            </div>

            <Divider style={{ margin: '14px 0' }} />

            <div style={{ fontSize: 12, color: 'var(--text-3)', marginBottom: 8 }}>
              参数
            </div>
            {params.length === 0 && <div className="text-sub">该节点暂无参数</div>}
            {params.map((p) => (
              <div key={p.key} style={{ marginBottom: 10 }}>
                <div style={{ fontSize: 12, color: 'var(--text-2)', marginBottom: 4 }}>
                  {p.label}
                </div>
                <Input size="small" defaultValue={p.value} className="mono" />
              </div>
            ))}

            <Divider style={{ margin: '14px 0' }} />

            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span style={{ fontSize: 13 }}>断点</span>
              <Switch
                size="small"
                checked={!!bps[selected.id]}
                onChange={() => toggleBp(selected.id)}
              />
            </div>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 10 }}>
              <span style={{ fontSize: 13 }}>启用</span>
              <Switch size="small" defaultChecked />
            </div>

            <Divider style={{ margin: '14px 0' }} />
            <Space direction="vertical" style={{ width: '100%' }}>
              <Button block icon={<ExperimentOutlined />} onClick={onTestNode}>
                测试此节点（试运行）
              </Button>
              <Button
                block
                icon={<ApiOutlined />}
                onClick={() => message.warning('实机执行需先连接 agent-pc（当前未接入执行通道）')}
              >
                实机执行
              </Button>
            </Space>

            <Divider style={{ margin: '14px 0' }} />
            <div style={{ fontSize: 12, color: 'var(--text-3)', marginBottom: 6 }}>
              上次运行
            </div>
            <div className="mono" style={{ fontSize: 12, color: 'var(--text-2)' }}>
              暂无运行记录
            </div>
          </>
        )}
      </div>

      <div className="wf-timeline">
        <span className="text-sub" style={{ flex: '0 0 auto', marginRight: 6 }}>
          时间轴
        </span>
        {WORKFLOW_SEQUENCE.map((id) => {
          const st = status[id] || 'idle';
          const cls = st === 'ok' ? 'tl-ok' : st === 'running' ? 'tl-running' : st === 'error' ? 'tl-error' : '';
          return (
            <Tooltip key={id} title={`${id} · ${st}`}>
              <div className={`tl-item ${cls}`} onClick={() => setSelectedId(id)}>
                <b>{titleMap[id] || id}</b>
                {st === 'idle' ? '待执行' : st === 'running' ? '执行中…' : st === 'ok' ? '✓ 完成' : st}
              </div>
            </Tooltip>
          );
        })}
        <Tag color="orange" style={{ marginLeft: 6 }}>
          false → 转人工
        </Tag>
      </div>
    </div>
  );
}

export default function Workflow() {
  return (
    <ReactFlowProvider>
      <WorkflowInner />
    </ReactFlowProvider>
  );
}
