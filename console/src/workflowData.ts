import type { Node, Edge } from '@xyflow/react';
import { MarkerType } from '@xyflow/react';
import type { WfNodeData } from './store';

export const CATEGORY_COLOR: Record<string, string> = {
  trigger: '#3370ff',
  perceive: '#7b5bff',
  logic: '#ff7d00',
  ai: '#00b42a',
  act: '#13c2c2',
  human: '#f53f3f',
};

export const CATEGORY_LABEL: Record<string, string> = {
  trigger: '触发',
  perceive: '感知',
  logic: '逻辑',
  ai: 'AI',
  act: '动作',
  human: '人工',
};

function n(
  id: string,
  kind: string,
  title: string,
  summary: string,
  category: WfNodeData['category'],
  x: number,
  y: number,
): Node {
  return {
    id,
    type: 'wf',
    position: { x, y },
    data: { kind, title, summary, category, status: 'idle', bp: false },
  };
}

export const initialNodes: Node[] = [
  n('n1', 'trigger.atBadge', '监听 @ 角标', '每 300ms · 会话列表', 'trigger', 40, 0),
  n('n2', 'perceive.locateLayout', '定位窗口布局', '锚点模板 · 阈值 0.85', 'perceive', 40, 120),
  n('n3', 'perceive.readConversation', '读取会话新消息', 'OCR · 最多 10 条', 'perceive', 40, 240),
  n('n4', 'logic.if', '是否 @我 / 触发词', 'isAtMe || keyword', 'logic', 40, 360),
  n('n5', 'ai.callAgent', '调用知识库 Agent', 'Zoho · timeout 8s · 引用', 'ai', 320, 360),
  n('n6', 'ai.guard', '输出护栏', '数字/实体/承诺/隐私', 'ai', 320, 480),
  n('n7', 'act.findAnchor', '定位输入框', 'feature=input_box', 'act', 320, 600),
  n('n8', 'act.click', '点击输入框', '绝对坐标 · 校验', 'act', 320, 720),
  n('n9', 'act.paste', '粘贴回复', '剪贴板 · Ctrl+V', 'act', 320, 840),
  n('n10', 'act.atMention', '引用/@ 发送者', '弹层识别 · 二次校验', 'act', 320, 960),
  n('n11', 'act.send', '发送并校验', 'Enter · inputEmpty', 'act', 320, 1080),
  n('n12', 'human.transfer', '转人工', 'false 分支', 'human', 600, 360),
];

const edge = (id: string, s: string, t: string, label?: string): Edge => ({
  id,
  source: s,
  target: t,
  label,
  type: 'smoothstep',
  markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16 },
  style: { stroke: 'var(--border)', strokeWidth: 1.6 },
  labelStyle: { fontSize: 11, fill: 'var(--text-3)' },
  labelBgStyle: { fill: 'var(--bg-container)' },
});

export const initialEdges: Edge[] = [
  edge('e1', 'n1', 'n2'),
  edge('e2', 'n2', 'n3'),
  edge('e3', 'n3', 'n4'),
  edge('e4', 'n4', 'n5', 'true'),
  edge('e5', 'n4', 'n12', 'false'),
  edge('e6', 'n5', 'n6'),
  edge('e7', 'n6', 'n7'),
  edge('e8', 'n7', 'n8'),
  edge('e9', 'n8', 'n9'),
  edge('e10', 'n9', 'n10'),
  edge('e11', 'n10', 'n11'),
];

export const NODE_PARAMS: Record<string, Array<{ key: string; label: string; value: string }>> = {
  n1: [
    { key: 'pollMs', label: '轮询间隔(ms)', value: '300' },
    { key: 'accountId', label: '账号', value: '$ctx.accountId' },
  ],
  n2: [
    { key: 'requireScore', label: '最低分数', value: '0.85' },
    { key: 'calibrationId', label: '校准版本', value: '$account.calibrationId' },
  ],
  n3: [
    { key: 'maxMessages', label: '最多条数', value: '10' },
    { key: 'sinceSeq', label: '起始序号', value: '$ctx.lastSeq' },
  ],
  n4: [{ key: 'expr', label: '表达式', value: 'last.isAtMe || triggers.some(...)' }],
  n5: [
    { key: 'endpoint', label: 'Agent 地址', value: '$env.AGENT_URL' },
    { key: 'timeoutMs', label: '超时(ms)', value: '8000' },
    { key: 'needCitations', label: '强制引用', value: 'true' },
  ],
  n6: [
    { key: 'maxLen', label: '最大长度', value: '300' },
    { key: 'block', label: '拦截规则', value: '数字/实体/承诺/隐私' },
  ],
  n9: [{ key: 'text', label: '内容', value: '$n6.text' }],
  n10: [
    { key: 'style', label: '方式', value: 'quote' },
    { key: 'verify', label: '二次校验', value: 'true' },
  ],
  n11: [
    { key: 'key', label: '发送键', value: 'ENTER' },
    { key: 'verify', label: '校验', value: 'inputEmpty|newBubble' },
  ],
};
