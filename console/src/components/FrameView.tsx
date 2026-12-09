import { useEffect, useRef } from 'react';

/** 通过 WebSocket 接收二进制 JPEG，直接画到 canvas，避免 HTTP 轮询的卡顿。 */
export default function FrameView({ device }: { device: string }) {
  const ref = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    let alive = true;
    let ws: WebSocket | undefined;
    let retry: ReturnType<typeof setTimeout> | undefined;

    const connect = () => {
      if (!alive) return;
      const proto = location.protocol === 'https:' ? 'wss' : 'ws';
      ws = new WebSocket(`${proto}://${location.host}/ws/ios/preview?device=${encodeURIComponent(device)}`);
      ws.binaryType = 'blob';
      let decoding = false;
      let pending: Blob | null = null;
      let slow = 0;

      const parse = async (blob: Blob): Promise<{ img: Blob; ts: number }> => {
        if (blob.size < 12) return { img: blob, ts: 0 };
        const head = new Uint8Array(await blob.slice(0, 12).arrayBuffer());
        if (head[0] === 0x57 && head[1] === 0x58 && head[2] === 0x50 && head[3] === 0x31) {
          const dv = new DataView(head.buffer);
          return { img: blob.slice(12), ts: Number(dv.getBigUint64(4, true)) };
        }
        return { img: blob, ts: 0 };
      };

      const draw = async (blob: Blob) => {
        try {
          const bmp = await createImageBitmap(blob);
          const c = ref.current;
          if (c) {
            if (c.width !== bmp.width || c.height !== bmp.height) {
              c.width = bmp.width;
              c.height = bmp.height;
            }
            c.getContext('2d')?.drawImage(bmp, 0, 0);
          }
          bmp.close();
        } catch {
          /* skip broken frame */
        }
      };

      const pump = async () => {
        if (decoding) return;
        decoding = true;
        try {
          while (alive && pending) {
            const blob = pending;
            pending = null;
            const { img, ts } = await parse(blob);
            if (ts && Date.now() - ts > 1500) {
              // 显示链路已经积压：丢弃旧帧；连续积压就重连，直接从最新帧开始
              slow += 1;
              if (slow >= 3) {
                slow = 0;
                try {
                  ws?.close();
                } catch {
                  /* noop */
                }
                return;
              }
              continue;
            }
            slow = 0;
            await draw(img);
          }
        } finally {
          decoding = false;
        }
      };

      ws.onmessage = (ev) => {
        if (!alive) return;
        // 只保留最新一帧；解码慢时丢中间帧，避免越积越慢（20 秒延迟就是这么来的）
        pending = ev.data as Blob;
        void pump();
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
    };
  }, [device]);

  return <canvas ref={ref} style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }} />;
}
