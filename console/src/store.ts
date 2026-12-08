import { create } from 'zustand';
import dayjs from 'dayjs';

export type LogLevel = 'DEBUG' | 'INFO' | 'WARN' | 'ERROR';
export type NodeStatus = 'idle' | 'running' | 'ok' | 'error' | 'paused';
export type RunStatus = 'idle' | 'running' | 'paused' | 'done';

export interface LogEntry {
  id: string;
  ts: number;
  level: LogLevel;
  account: string;
  node: string;
  msg: string;
  traceId: string;
}

export interface WfNodeData {
  kind: string;
  title: string;
  summary: string;
  category: 'trigger' | 'perceive' | 'logic' | 'ai' | 'act' | 'human';
  status: NodeStatus;
  bp: boolean;
  [k: string]: any;
}

export const WORKFLOW_SEQUENCE = [
  'n1', 'n2', 'n3', 'n4', 'n5', 'n6', 'n7', 'n8', 'n9', 'n10', 'n11',
];

// 流程图「整链预演」只驱动节点高亮，不产生任何日志/指标/真实动作。
let noiseTimer: ReturnType<typeof setInterval> | null = null;
let realtimeSocket: WebSocket | null = null;
let realtimeRetry: ReturnType<typeof setTimeout> | null = null;

const API_BASE = 'http://127.0.0.1:8000';
const WS_URL = 'ws://127.0.0.1:8000/ws';

function mapServerLog(d: any): LogEntry {
  const level = String(d?.level || 'INFO').toUpperCase();
  return {
    id: d?.id || `srv_${Date.now()}_${Math.random().toString(16).slice(2, 8)}`,
    ts: Number(d?.ts) || Date.now(),
    level: (['DEBUG', 'INFO', 'WARN', 'ERROR'].includes(level) ? level : 'INFO') as LogLevel,
    account: d?.account || '系统',
    node: d?.node || '调度',
    msg: d?.msg || '',
    traceId: d?.traceId || '',
  };
}


interface UIState {
  theme: 'light' | 'dark';
  toggleTheme: () => void;

  logs: LogEntry[];
  logPaused: boolean;
  pushLog: (l: LogEntry) => void;
  clearLogs: () => void;
  setLogPaused: (v: boolean) => void;
  startLogSim: () => void;

  realtime: 'connecting' | 'online' | 'offline';
  connectRealtime: () => void;

  runStatus: RunStatus;
  activeNode: string | null;
  nodeStatus: Record<string, NodeStatus>;
  startRun: () => void;
  pauseRun: () => void;
  resumeRun: () => void;
  stepRun: () => void;
  stopRun: () => void;
  toggleBreakpoint: (id: string) => void;
  breakpoints: Record<string, boolean>;
}

let runTimer: ReturnType<typeof setTimeout> | null = null;
let runIdx = 0;

export const useUI = create<UIState>((set, get) => ({
  theme: 'light',
  toggleTheme: () => set((s) => ({ theme: s.theme === 'light' ? 'dark' : 'light' })),

  logs: [],
  logPaused: false,
  pushLog: (l) =>
    set((s) => ({ logs: [...s.logs.slice(-1999), l] })),
  clearLogs: () => set({ logs: [] }),
  setLogPaused: (v) => set({ logPaused: v }),
  // 不再生成任何模拟日志：后端离线时就是「离线」，日志列表保持为空。
  startLogSim: () => {
    if (noiseTimer) {
      clearInterval(noiseTimer);
      noiseTimer = null;
    }
  },

  realtime: 'offline',
  connectRealtime: () => {
    if (realtimeSocket) return;
    set({ realtime: 'connecting' });

    let opened = false;
    let ws: WebSocket;
    try {
      ws = new WebSocket(WS_URL);
    } catch {
      set({ realtime: 'offline' });
      return;
    }
    realtimeSocket = ws;

    const guard = setTimeout(() => {
      if (!opened) {
        try {
          ws.close();
        } catch {
          /* noop */
        }
      }
    }, 2500);

    ws.onopen = () => {
      opened = true;
      clearTimeout(guard);
      if (noiseTimer) {
        clearInterval(noiseTimer);
        noiseTimer = null;
      }
      set({ realtime: 'online' });
      get().clearLogs();
      fetch(`${API_BASE}/api/v1/logs?limit=200`)
        .then((r) => r.json())
        .then((j) => {
          const items = (j?.data || []).slice().reverse().map(mapServerLog);
          items.forEach((l: LogEntry) => get().pushLog(l));
        })
        .catch(() => {
          /* 初始日志失败不影响实时流 */
        });
    };

    ws.onmessage = (ev) => {
      try {
        const m = JSON.parse(ev.data);
        if (m?.ch === 'log') {
          const s = get();
          if (!s.logPaused) s.pushLog(mapServerLog(m.data));
        }
      } catch {
        /* 忽略非 JSON */
      }
    };

    ws.onclose = () => {
      realtimeSocket = null;
      clearTimeout(guard);
      set({ realtime: 'offline' });
      if (!realtimeRetry) {
        realtimeRetry = setTimeout(() => {
          realtimeRetry = null;
          get().connectRealtime();
        }, 5000);
      }
    };

    ws.onerror = () => {
      if (!opened) set({ realtime: 'offline' });
    };
  },

  runStatus: 'idle',
  activeNode: null,
  nodeStatus: {},
  breakpoints: {},

  toggleBreakpoint: (id) =>
    set((s) => ({ breakpoints: { ...s.breakpoints, [id]: !s.breakpoints[id] } })),

  startRun: () => {
    if (runTimer) clearTimeout(runTimer);
    runTimer = null;
    runIdx = 0;
    const status: Record<string, NodeStatus> = {};
    WORKFLOW_SEQUENCE.forEach((id) => (status[id] = 'idle'));
    status['n12'] = 'idle';
    set({ runStatus: 'running', activeNode: null, nodeStatus: status });

    const tick = () => {
      const s = get();
      if (s.runStatus !== 'running') return;
      if (runIdx >= WORKFLOW_SEQUENCE.length) {
        set({ runStatus: 'done', activeNode: null });
        return;
      }
      const id = WORKFLOW_SEQUENCE[runIdx];
      const status = { ...s.nodeStatus, [id]: 'running' as NodeStatus };
      set({ nodeStatus: status, activeNode: id });

      runTimer = setTimeout(() => {
        const cur = get();
        cur.nodeStatus[id] = 'ok';
        set({ nodeStatus: { ...cur.nodeStatus } });
        if (cur.breakpoints[id]) {
          set({ runStatus: 'paused', nodeStatus: { ...cur.nodeStatus, [id]: 'paused' } });
          return;
        }
        runIdx += 1;
        tick();
      }, 480 + Math.random() * 380);
    };
    tick();
  },

  pauseRun: () => {
    if (get().runStatus !== 'running') return;
    set({ runStatus: 'paused' });
  },

  resumeRun: () => {
    if (get().runStatus !== 'paused') return;
    set({ runStatus: 'running' });
    const s = get();
    if (runIdx < WORKFLOW_SEQUENCE.length) {
      const id = WORKFLOW_SEQUENCE[runIdx];
      s.nodeStatus[id] = 'ok';
      set({ nodeStatus: { ...s.nodeStatus } });
      runIdx += 1;
    }
    const tick = () => {
      const cur = get();
      if (cur.runStatus !== 'running') return;
      if (runIdx >= WORKFLOW_SEQUENCE.length) {
        set({ runStatus: 'done', activeNode: null });
        return;
      }
      const id = WORKFLOW_SEQUENCE[runIdx];
      set({
        nodeStatus: { ...cur.nodeStatus, [id]: 'running' },
        activeNode: id,
      });
      runTimer = setTimeout(() => {
        const c = get();
        c.nodeStatus[id] = 'ok';
        set({ nodeStatus: { ...c.nodeStatus } });
        if (c.breakpoints[id]) {
          set({ runStatus: 'paused', nodeStatus: { ...c.nodeStatus, [id]: 'paused' } });
          return;
        }
        runIdx += 1;
        tick();
      }, 480 + Math.random() * 380);
    };
    tick();
  },

  stepRun: () => {
    const s = get();
    if (s.runStatus === 'running') {
      set({ runStatus: 'paused' });
    }
    if (runIdx >= WORKFLOW_SEQUENCE.length) return;
    const id = WORKFLOW_SEQUENCE[runIdx];
    set({
      runStatus: 'paused',
      activeNode: id,
      nodeStatus: { ...s.nodeStatus, [id]: 'ok' },
    });
    runIdx += 1;
  },

  stopRun: () => {
    if (runTimer) clearTimeout(runTimer);
    runTimer = null;
    runIdx = 0;
    set({ runStatus: 'idle', activeNode: null, nodeStatus: {} });
  },
}));

export function fmtTime(ts: number) {
  return dayjs(ts).format('HH:mm:ss.SSS');
}
