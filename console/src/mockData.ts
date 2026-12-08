// 真实试点数据（固件群 / 胡了 / ESP32-S3）。
// 这里是「后端不可用时的兜底」；概览页会优先从 Orchestrator 拉实时数据。
// 不再放任何模拟账号、模拟群、模拟告警。

export interface Account {
  id: string;
  name: string;
  wxNick: string;
  version: string;
  status: 'online' | 'offline' | 'busy' | 'paused' | 'banned';
  risk: number;
  weight: number;
  sentToday: number;
  quota: number;
  device: string;
  groups: number;
  lastActive: string;
}

export const accounts: Account[] = [
  {
    id: 'acc_1',
    name: '胡了',
    wxNick: '胡了',
    version: '4.2.1.11',
    status: 'online',
    risk: 0,
    weight: 100,
    sentToday: 0,
    quota: 800,
    device: 'WXAI-ESP32S3',
    groups: 1,
    lastActive: '刚刚',
  },
];

export interface Group {
  id: string;
  title: string;
  account: string;
  trigger: string;
  keywords: string[];
  policy: string;
  rate: string;
  status: 'online' | 'paused';
  convKey: string;
  aiTag: boolean;
  quickReplies?: { match: string; reply: string; mode?: string }[];
}

export const groups: Group[] = [
  {
    id: 'g_firmware',
    title: '固件群',
    account: '胡了',
    trigger: '仅 @',
    keywords: ['@胡了'],
    policy: 'Zoho KB · 白名单',
    rate: '6/分',
    status: 'online',
    convKey: 'firmware',
    aiTag: true,
  },
];

export interface Device {
  id: string;
  serial: string;
  account: string;
  fw: string;
  online: boolean;
  rtt: number;
  cpu: number;
  model: string;
}

export const devices: Device[] = [
  {
    id: 'WXAI-ESP32S3',
    serial: 'cc:ba:97:0d:ad:40',
    account: '胡了',
    fw: '未烧录',
    online: false,
    rtt: 0,
    cpu: 0,
    model: 'ESP32-S3 (QFN56, 8MB PSRAM, COM5)',
  },
];

export interface Alert {
  id: number;
  level: 'info' | 'warn' | 'error' | 'critical';
  code: string;
  message: string;
  account?: string;
  time: string;
}

export const alerts: Alert[] = [];

export const kpi = {
  online: 1,
  total: 1,
  replies: 0,
  repliesTrend: 0,
  aiRate: 0,
  aiTrend: 0,
  human: 0,
  humanTrend: 0,
  p95: 0,
  p95Trend: 0,
};

export const traffic24h = {
  hours: Array.from({ length: 24 }, (_, i) => `${String(i).padStart(2, '0')}:00`),
  received: Array(24).fill(0) as number[],
  replied: Array(24).fill(0) as number[],
  p95: Array(24).fill(0) as number[],
};

export const intentDist: { name: string; value: number }[] = [];
