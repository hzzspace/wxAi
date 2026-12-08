"""群白名单：只监听、只回复明确授权的群。

为什么必须白名单而不是黑名单：
- 微信个人号一旦给陌生群自动回复，等同于群发，风控直接命中；
- 客户群、家人群、内部群混在同一个会话列表里，靠「排除」永远漏；
- 白名单是**默认拒绝**，配置错了最多不回复，不会误发。

群的识别用三重特征，任一不匹配就不认：
1. **群名**（OCR 标题，去掉成员数后缀）
2. **成员数**（标题里的 ``(3)``，可选校验）
3. **群头像 dHash**（可选；防止同名群/改名群冒充）

配置示例见 ``groups.example.json``。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger("wxai.groups")

# 标题里的成员数：全角/半角括号、空格都要兼容
_MEMBER_RE = re.compile(r"[（(]\s*(\d+)\s*[)）]\s*$")
_SPACE_RE = re.compile(r"\s+")


def normalize_name(name: str) -> str:
    """去掉空白、统一全角括号，用于宽松比对。"""
    t = _SPACE_RE.sub("", name or "")
    return t.replace("（", "(").replace("）", ")")


def parse_title(title: str) -> tuple[str, int | None]:
    """``固件群 (3)`` → ``("固件群", 3)``；没有成员数则返回 None。"""
    t = (title or "").strip()
    m = _MEMBER_RE.search(t)
    if not m:
        return t, None
    return t[: m.start()].strip(), int(m.group(1))


def dhash(image, size: int = 8) -> str:
    """感知哈希（差值哈希）。image 需为灰度 numpy 数组。"""
    import cv2
    import numpy as np

    if image is None or getattr(image, "size", 0) == 0:
        return ""
    small = cv2.resize(image, (size + 1, size), interpolation=cv2.INTER_AREA)
    diff = small[:, 1:] > small[:, :-1]
    bits = 0
    for i, v in enumerate(diff.flatten()):
        if v:
            bits |= 1 << i
    return f"{bits:0{size * size // 4}x}"


def hamming_hex(a: str, b: str) -> int:
    if not a or not b:
        return 999
    try:
        return (int(a, 16) ^ int(b, 16)).bit_count()
    except ValueError:
        return 999


@dataclass
class QuickReply:
    """固定快捷回复：命中后直接发送，不调用 AI。"""

    match: str
    reply: str
    mode: str = "contains"  # contains / exact / regex

    # 匹配前忽略的常见语气词/客套词，避免「1提交了吗」匹配不到「1都提交了吗」
    FILLERS = ("已经", "都", "请问", "一下", "帮我", "麻烦", "能不能", "可以", "呢", "啊", "呀", "哦", "嘛")
    PUNCT = "，。！？、,.!?;；:： \t\r\n"

    @classmethod
    def _normalize(cls, text: str, fillers: bool = True) -> str:
        import unicodedata

        t = unicodedata.normalize("NFKC", text or "").casefold()
        if fillers:
            for f in cls.FILLERS:
                t = t.replace(f, "")
        return "".join(ch for ch in t if ch not in cls.PUNCT)

    def matches(self, text: str) -> bool:
        if not self.match or not text:
            return False
        if self.mode == "regex":
            try:
                return re.search(self.match, text, re.IGNORECASE) is not None
            except re.error:
                return False
        if self.mode == "exact":
            return self._normalize(text, fillers=False) == self._normalize(self.match, fillers=False)
        needle = self._normalize(self.match)
        hay = self._normalize(text)
        if not needle:
            return False
        return needle in hay


@dataclass
class GroupSpec:
    id: str
    name: str
    enabled: bool = True
    aliases: list[str] = field(default_factory=list)
    member_count: int | None = None
    avatar_hash: str = ""
    reply_style: str = "quote"
    triggers: list[str] = field(default_factory=list)
    require_at: bool = True
    ai_tag: bool = True
    quick_replies: list[QuickReply] = field(default_factory=list)
    note: str = ""

    def names(self) -> list[str]:
        return [self.name, *self.aliases]

    def match_quick_reply(self, text: str) -> QuickReply | None:
        for qr in self.quick_replies:
            if qr.matches(text):
                return qr
        return None

    def matches_name(self, actual: str) -> bool:
        want = {normalize_name(n) for n in self.names() if n}
        return normalize_name(actual) in want

    def matches(self, actual_name: str, actual_members: int | None, avatar_hash: str = "") -> tuple[bool, str]:
        if not self.enabled:
            return False, "disabled"
        if not self.matches_name(actual_name):
            return False, f"name:{actual_name}"
        if self.member_count is not None and actual_members is not None:
            if actual_members != self.member_count:
                return False, f"members:{actual_members}!={self.member_count}"
        if self.avatar_hash and avatar_hash:
            dist = hamming_hex(self.avatar_hash, avatar_hash)
            if dist > 12:
                return False, f"avatar:{dist}"
        return True, "ok"


@dataclass
class Registry:
    account_nickname: str = ""
    groups: list[GroupSpec] = field(default_factory=list)
    strict: bool = True  # 没有配置文件时是否拒绝一切

    @classmethod
    def load(cls, path: str | Path | None) -> "Registry":
        p = Path(path) if path else None
        if not p or not p.exists():
            log.warning("未找到群白名单 %s：默认拒绝所有群（安全优先）", p)
            return cls(strict=True)
        raw = json.loads(p.read_text("utf-8"))
        account = raw.get("account") or {}
        groups = []
        for g in raw.get("groups", []):
            groups.append(
                GroupSpec(
                    id=str(g.get("id") or g.get("name")),
                    name=str(g.get("name", "")),
                    enabled=bool(g.get("enabled", True)),
                    aliases=list(g.get("aliases") or []),
                    member_count=g.get("memberCount"),
                    avatar_hash=str(g.get("avatarHash") or ""),
                    reply_style=str(g.get("replyStyle") or "quote"),
                    triggers=list(g.get("triggers") or []),
                    require_at=bool(g.get("requireAt", True)),
                    ai_tag=bool(g.get("aiTag", True)),
                    quick_replies=[
                        QuickReply(
                            match=str(qr.get("match") or qr.get("pattern") or ""),
                            reply=str(qr.get("reply") or ""),
                            mode=str(qr.get("mode") or "contains"),
                        )
                        for qr in (g.get("quickReplies") or [])
                        if (qr.get("match") or qr.get("pattern")) and qr.get("reply")
                    ],
                    note=str(g.get("note") or ""),
                )
            )
        return cls(
            account_nickname=str(account.get("nickname") or ""),
            groups=groups,
            strict=bool(raw.get("strict", True)),
        )

    def save(self, path: str | Path) -> None:
        data = {
            "version": 1,
            "strict": self.strict,
            "account": {"nickname": self.account_nickname},
            "groups": [
                {
                    "id": g.id,
                    "name": g.name,
                    "enabled": g.enabled,
                    "aliases": g.aliases,
                    "memberCount": g.member_count,
                    "avatarHash": g.avatar_hash,
                    "replyStyle": g.reply_style,
                    "triggers": g.triggers,
                    "requireAt": g.require_at,
                    "aiTag": g.ai_tag,
                    "quickReplies": [
                        {"match": q.match, "reply": q.reply, "mode": q.mode} for q in g.quick_replies
                    ],
                    "note": g.note,
                }
                for g in self.groups
            ],
        }
        Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")

    @property
    def enabled(self) -> list[GroupSpec]:
        return [g for g in self.groups if g.enabled]

    def resolve(self, title: str, avatar_hash: str = "") -> GroupSpec | None:
        name, members = parse_title(title)
        for g in self.enabled:
            ok, why = g.matches(name, members, avatar_hash)
            if ok:
                return g
            log.debug("群不匹配 %s：%s", g.name, why)
        return None

    def resolve_group(self, title: str, avatar_hash: str = "") -> GroupSpec | None:
        """只看群身份，不看触发词。"""
        return self.resolve(title, avatar_hash)

    def resolve_question(self, title: str, text: str, avatar_hash: str = "") -> tuple[GroupSpec | None, str]:
        """返回 (群, 原因)。原因用于日志，便于排查为什么没回。"""
        name, members = parse_title(title)
        if not name:
            return None, "无标题"
        for g in self.enabled:
            ok, why = g.matches(name, members, avatar_hash)
            if not ok:
                continue
            if g.triggers and not any(t and t in text for t in g.triggers):
                return None, f"未命中触发词 {g.triggers}"
            return g, "ok"
        if not self.enabled:
            return None, "白名单为空"
        return None, f"群不在白名单：{name}"
