from pathlib import Path

# iOS presets use auto codec (H.264 when available) instead of forcing JPEG
p = Path("ios/wxAi/AppModels.swift")
s = p.read_text("utf-8")
s = s.replace('codec: "jpeg"))', 'codec: "auto"))')
p.write_text(s, "utf-8")

p = Path("ios/wxAi/DashboardView.swift")
s = p.read_text("utf-8")
s = s.replace('jpegQuality: quality, codec: "jpeg")', 'jpegQuality: quality, codec: "auto")')
p.write_text(s, "utf-8")

p = Path("console/src/pages/DeviceDetail.tsx")
s = p.read_text("utf-8")
s = s.replace("jpegQuality: 0.35, codec: 'jpeg' }", "jpegQuality: 0.35, codec: 'auto' }")
s = s.replace(
    "({ fps: 20, maxWidth: 480, jpegQuality: 0.45, codec: 'auto', bitrate: 0 })",
    "({ fps: 30, maxWidth: 600, jpegQuality: 0.45, codec: 'auto', bitrate: 0 })",
)
p.write_text(s, "utf-8")
print("ok")
