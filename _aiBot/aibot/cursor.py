"""红点指针识别（iOS 外接鼠标的红色指针点）。

阈值按画面宽度自适应：校准/闭环在 440~1170 宽的画面下都能用。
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
    fw = img.shape[1]
    min_side = max(5, int(round(fw * 0.013)))
    max_side = max(14, int(round(fw * 0.09)))
    min_area = max(24, int(round(fw * fw * 0.00022)))
    max_area = max(400, int(round(fw * fw * 0.0075)))
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (0, 140, 90), (10, 255, 255)) | cv2.inRange(hsv, (170, 140, 90), (180, 255, 255))
    n, _labels, stats, cents = cv2.connectedComponentsWithStats(mask, 8)
    cands = []
    for i in range(1, n):
        area = int(stats[i, 4])
        w = int(stats[i, 2])
        h = int(stats[i, 3])
        if area < min_area or area > max_area or w < min_side or h < min_side or w > max_side or h > max_side:
            continue
        ratio = w / max(1, h)
        if ratio < 0.55 or ratio > 1.8:
            continue
        cands.append((int(cents[i][0]), int(cents[i][1]), area))
    if not cands:
        return None
    best = max(cands, key=lambda c: c[2])
    if hint is not None:
        nearest = min(cands, key=lambda c: (c[0] - hint[0]) ** 2 + (c[1] - hint[1]) ** 2)
        dist2 = (nearest[0] - hint[0]) ** 2 + (nearest[1] - hint[1]) ** 2
        if dist2 <= (fw * 0.4) ** 2:
            best = nearest
    return {
        "x": best[0],
        "y": best[1],
        "area": best[2],
        "width": img.shape[1],
        "height": img.shape[0],
    }
