"""探针：截取微信 4.x 窗口并跑 OCR，验证「截图 → OCR」这一段是否真的可用。

    python tools/probe_wechat.py [--out artifacts]

输出：
- artifacts/wechat_capture.png   原始截图（便于人工核对）
- 控制台打印窗口信息、亮度/颜色统计（判断 BitBlt 是否黑屏）、OCR 行
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.capture import (  # noqa: E402
    Win32Capture,
    enable_dpi_awareness,
    find_window,
    list_windows,
    virtual_screen,
)


def save_png(frame, path: Path) -> None:
    import numpy as np
    from PIL import Image

    img = np.frombuffer(frame.bgra, dtype=np.uint8).reshape((frame.height, frame.width, 4))
    Image.fromarray(img[:, :, 2::-1]).save(path)  # BGRA -> RGB


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="artifacts")
    ap.add_argument("--title", default="微信")
    args = ap.parse_args()

    enable_dpi_awareness()
    print("虚拟桌面:", virtual_screen())

    wins = [w for w in list_windows() if args.title in w.title or "WeChat" in w.title]
    print(f"匹配窗口 {len(wins)} 个：")
    for w in wins:
        print(f"  hwnd={w.hwnd} class={w.class_name} {w.width}x{w.height} at {w.x},{w.y} title={w.title!r}")

    win = find_window(args.title)
    if not win:
        print("找不到微信窗口。请先打开微信主窗口。")
        return 1
    print(f"选中: hwnd={win.hwnd} {win.width}x{win.height}")

    frame = Win32Capture().grab(win)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    png = out_dir / "wechat_capture.png"
    save_png(frame, png)
    print(f"截图已保存: {png} ({frame.width}x{frame.height})")

    import numpy as np

    img = np.frombuffer(frame.bgra, dtype=np.uint8).reshape((frame.height, frame.width, 4))
    rgb = img[:, :, :3]
    print(f"平均亮度={rgb.mean():.1f} 最大={rgb.max()} 唯一色≈{len(np.unique(rgb.reshape(-1, 3), axis=0))}")
    if rgb.mean() < 3:
        print("⚠ 疑似黑屏：BitBlt 抓不到 GPU 渲染窗口。需要启用窗口捕获兜底。")
        return 2

    print("OCR 中…")
    from agent.ocr import RapidOcr, rebuild_lines

    items = RapidOcr(min_conf=0.5).read(frame)
    print(f"OCR 框 {len(items)} 个")
    for it in items[:60]:
        print(f"  [{it.rect.x:4d},{it.rect.y:4d} {it.rect.w:3d}x{it.rect.h:3d}] {it.conf:.2f} {it.text}")

    lines = rebuild_lines(items, frame.width, frame.height, min_conf=0.5)
    print(f"\n重建行 {len(lines)} 条（is_self 表示靠右）：")
    for ln in lines:
        print(f"  {'我' if ln.is_self else '客'} [{ln.rect.x:4d},{ln.rect.y:4d}] {ln.text}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
