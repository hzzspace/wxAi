import { useEffect, useRef } from 'react';

/** 通过 WebSocket 接收帧：优先 H.264(WebCodecs)，兼容 JPEG 兜底。 */
export default function FrameView({ device, onLatency }: { device: string; onLatency?: (ms: number) => void }) {
  const ref = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    let alive = true;
    let ws: WebSocket | undefined;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let decoder: any = null;
    let needKey = true;
    let lastSeq = -1;
    let slow = 0;
    let latencyBase = Number.POSITIVE_INFINITY;

    const reportLatency = (captureMs: number) => {
      if (!onLatency) return;
      // 必须是 epoch 毫秒；旧版/CMTime/0 一律忽略，避免算出 1.79e12ms 这种假延迟
      if (!captureMs || captureMs < 1_000_000_000_000) return;
      const raw = Date.now() - captureMs;
      if (raw < -5000 || raw > 300_000) return;
      if (raw < latencyBase) latencyBase = raw;
      const queue = Math.max(0, raw - latencyBase);
      onLatency(Math.round(queue));
    };

    const canvas = () => ref.current;
    const drawBitmap = async (blob: Blob, ts: number) => {
      if (ts && Date.now() - ts > 1500) {
        slow += 1;
        if (slow >= 3) {
          slow = 0;
          try {
            ws?.close();
          } catch {
            /* noop */
          }
        }
        return;
      }
      slow = 0;
      try {
        const bmp = await createImageBitmap(blob);
        const c = canvas();
        if (c) {
          if (c.width !== bmp.width || c.height !== bmp.height) {
            c.width = bmp.width;
            c.height = bmp.height;
          }
          c.getContext('2d', { alpha: false })?.drawImage(bmp, 0, 0);
        }
        bmp.close();
      } catch {
        /* skip */
      }
    };

    const setupDecoder = (cfg: any) => {
      const VD = (window as any).VideoDecoder;
      if (!VD) {
        console.warn('[preview] WebCodecs 不可用，请在设备页把画面编码切回 JPEG');
        return;
      }
      try {
        decoder?.close?.();
      } catch {
        /* noop */
      }
      try {
        const bytes = Uint8Array.from(atob(cfg.description || ''), (ch) => ch.charCodeAt(0));
        decoder = new VD({
          output: (frame: any) => {
            const c = canvas();
            if (c) {
              if (c.width !== frame.displayWidth || c.height !== frame.displayHeight) {
                c.width = frame.displayWidth;
                c.height = frame.displayHeight;
              }
              c.getContext('2d', { alpha: false })?.drawImage(frame, 0, 0);
            }
            frame.close();
          },
          error: () => {
            decoder = null;
            needKey = true;
            try {
              ws?.close();
            } catch {
              /* noop */
            }
          },
        });
        decoder.configure({
          codec: cfg.codec,
          description: bytes,
          optimizeForLatency: true,
          hardwareAcceleration: 'prefer-hardware',
        });
        needKey = true;
        lastSeq = -1;
        console.info('[preview] H.264 decoder', cfg.codec, cfg.width, cfg.height);
      } catch (e) {
        console.warn('[preview] configure failed', e);
        decoder = null;
      }
    };

    const handleVideo = async (blob: Blob) => {
      const head = new DataView(await blob.slice(0, 28).arrayBuffer());
      if (head.byteLength < 28) return;
      const seq = head.getUint32(4, true);
      if (seq <= lastSeq) return; // 乱序/重复
      lastSeq = seq;
      const ts = Number(head.getBigUint64(8, true));
      const key = (head.getUint32(24, true) & 1) === 1;
      if (!decoder) return;
      if (needKey && !key) return;
      if (decoder.decodeQueueSize > 12 && !key) return;
      const data = await blob.slice(28).arrayBuffer();
      try {
        decoder.decode(
          new (window as any).EncodedVideoChunk({
            type: key ? 'key' : 'delta',
            timestamp: ts * 1000,
            data,
          }),
        );
        if (key) needKey = false;
      } catch {
        /* drop */
      }
    };

    const handleJpeg = async (blob: Blob) => {
      const head = new Uint8Array(await blob.slice(0, 20).arrayBuffer());
      const magic = head.length >= 4 ? String.fromCharCode(head[0], head[1], head[2], head[3]) : '';
      if (magic === 'WXP2' && head.length >= 20) {
        const view = new DataView(head.buffer);
        const serverTs = Number(view.getBigUint64(4, true));
        const captureMs = Number(view.getBigUint64(12, true));
        reportLatency(captureMs);
        await drawBitmap(blob.slice(20), serverTs);
      } else if (magic === 'WXP1' && head.length >= 12) {
        const serverTs = Number(new DataView(head.buffer).getBigUint64(4, true));
        await drawBitmap(blob.slice(12), serverTs);
      } else {
        await drawBitmap(blob, 0);
      }
    };

    const connect = () => {
      if (!alive) return;
      lastSeq = -1;
      needKey = true;
      const proto = location.protocol === 'https:' ? 'wss' : 'ws';
      ws = new WebSocket(`${proto}://${location.host}/ws/ios/preview?device=${encodeURIComponent(device)}`);
      ws.binaryType = 'blob';
      let decoding = false;
      let pending: Blob | null = null;

      ws.onmessage = (ev) => {
        if (!alive) return;
        if (typeof ev.data === 'string') {
          try {
            const cfg = JSON.parse(ev.data);
            if (cfg.type === 'video-config') setupDecoder(cfg);
          } catch {
            /* ignore */
          }
          return;
        }
        // 只保留最新一帧的 JPEG；H.264 若来不及解码，丢弃并等下一个关键帧
        if (pending) needKey = true;
        pending = ev.data as Blob;
        if (decoding) return;
        decoding = true;
        (async () => {
          while (alive && pending) {
            const blob = pending;
            pending = null;
            const head = new Uint8Array(await blob.slice(0, 4).arrayBuffer());
            const magic = String.fromCharCode(...head);
            if (magic === 'WXH1') {
              await handleVideo(blob);
            } else {
              await handleJpeg(blob);
            }
          }
          decoding = false;
        })();
      };
      ws.onclose = () => {
        if (alive) retry = setTimeout(connect, 700);
      };
      ws.onerror = () => {
        try {
          ws?.close();
        } catch {
          /* noop */
        }
      };
    };

    connect();
    return () => {
      alive = false;
      if (retry) clearTimeout(retry);
      try {
        ws?.close();
      } catch {
        /* noop */
      }
      try {
        decoder?.close?.();
      } catch {
        /* noop */
      }
    };
  }, [device]);

  return <canvas ref={ref} style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }} />;
}
