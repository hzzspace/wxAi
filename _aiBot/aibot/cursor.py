"""鼠标指针识别：iOS 外接鼠标的红色圆点。

- 红色掩码：r 高且明显偏红（兼容半透明/边缘抗锯齿）；
- 尺寸过滤：指针直径约 0.068×画面宽（界面红点角标约 0.047×宽，被过滤掉）；
- 贴边裁剪时（指针顶到屏幕边缘）按最大边判断并允许贴边候选；
- 可选 hint：在 0.45×画面宽范围内就近选择。
"""

from __future__ import annotations


def detect(jpeg_bytes: bytes, hint: tuple[float, float] | None = None) -> dict | None:
    if not jpeg_bytes:
        return None
    try:
        import cv2
        import numpy as np
    except Exception:  # noqa: BLE001
        return None
    img = cv2.imdecode(np.frombuffer(jpeg_bytes, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return None
    h, w = img.shape[:2]
    if h <= 0 or w <= 0:
        return None
    b = img[:, :, 0].astype(np.int16)
    g = img[:, :, 1].astype(np.int16)
    r = img[:, :, 2].astype(np.int16)
    mask = ((r > 130) & ((r - np.maximum(g, b)) > 55)).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    n, _labels, stats, cents = cv2.connectedComponentsWithStats(mask, 8)
    ref = w * 0.068
    min_area = max(30, int(w * w * 0.00035))
    cands = []
    for i in range(1, n):
        x, y, cw, ch, area = (int(stats[i, k]) for k in range(5))
        if area < min_area:
            continue
        ratio = cw / max(1, ch)
        if not (0.40 <= ratio <= 2.5):
            continue
        clipped = x <= 1 or y <= 1 or x + cw >= w - 1 or y + ch >= h - 1
        mx, mn = max(cw, ch), min(cw, ch)
        if mx < w * 0.052 or mx > w * 0.13:
            continue
        if not clipped and mn < w * 0.048:
            continue
        cands.append(
            {
                "x": int(round(cents[i][0])),
                "y": int(round(cents[i][1])),
                "w": cw,
                "h": ch,
                "area": area,
                "clipped": clipped,
                "size": mx,
            }
        )
    if not cands:
        return None
    if hint is not None:
        # 给了预期位置：只在预期附近找；找不到就返回 None（例如指针在输入框上变成工字光标），
        # 绝不拿界面里的其它红色图标冒充指针。
        near = min(cands, key=lambda c: (c["x"] - hint[0]) ** 2 + (c["y"] - hint[1]) ** 2)
        if (near["x"] - hint[0]) ** 2 + (near["y"] - hint[1]) ** 2 <= (w * 0.38) ** 2:
            out = dict(near)
            out.update({"width": w, "height": h})
            return out
        return None
    best = min(cands, key=lambda c: abs(c["size"] - ref))
    out = dict(best)
    out.update({"width": w, "height": h})
    return out
