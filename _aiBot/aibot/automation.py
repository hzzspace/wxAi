"""回复状态机：进群 → 找目标消息 → 长按引用 → @ 选人 → 输入 HH:MM 收到 → 发送 → 回读确认 → 回列表。"""

from __future__ import annotations

import re
import time

from .logs import get_log


class SkipTask(RuntimeError):
    pass


class AutomationError(RuntimeError):
    pass


def _short(s: str, n: int = 40) -> str:
    t = (s or "").replace("\n", " ").strip()
    return t if len(t) <= n else t[: n - 1] + "…"


class Automation:
    def __init__(self, runner):
        self.runner = runner
        self.cfg_store = runner.cfg_store
        self.phone = runner.phone
        self.queue = runner.queue
        self.groups = runner.groups
        self.kb = runner.kb
        self.log = get_log("回复")

    # ------------------------------------------------------------------ 文本
    def ack_text(self) -> str:
        try:
            tpl = str(self.cfg_store.get().get("ack_template") or "{time} 收到")
        except Exception:  # noqa: BLE001
            tpl = "{time} 收到"
        now = time.localtime()
        return (
            tpl.replace("{time}", time.strftime("%H:%M", now))
            .replace("{datetime}", time.strftime("%Y-%m-%d %H:%M", now))
            .strip()
        )

    def triggers_for(self, group_name: str) -> list[str]:
        g = self.groups.resolve(group_name) or {}
        own = [t for t in (g.get("triggers") or []) if t]
        if own:
            return own
        return [t for t in (self.cfg_store.get().get("universal_triggers") or []) if t]

    # ------------------------------------------------------------------ 目标消息
    def _pick_target(self, lines, task, triggers):
        sender_want = (task.sender or "").strip()
        cands = []
        for ln in reversed(lines):
            if ln.is_self:
                continue
            norm = re.sub(r"\s+", "", ln.text).replace("＠", "@")
            hit = any(t and re.sub(r"\s+", "", t) in norm for t in triggers)
            if not hit:
                continue
            cands.append(ln)
        if not cands:
            return None
        if sender_want:
            want_norm = re.sub(r"\s+", "", sender_want)
            for ln in cands:
                ls_norm = re.sub(r"\s+", "", (ln.sender or "").strip())
                if ls_norm and (want_norm in ls_norm or ls_norm in want_norm):
                    return ln
            # 发送人标签没识别到：优先无标签的候选，否则用最新的触发消息
            for ln in cands:
                if not (ln.sender or "").strip():
                    return ln
            return cands[0]
        return cands[0]

    # ------------------------------------------------------------------ 输入清理
    def _cleanup_input(self) -> None:
        phone = self.phone
        try:
            kb_open = phone.kb_clients() > 0
            phone.tap_px_verified(*phone._input_point(phone.frame(), keyboard_open=kb_open))
            time.sleep(0.25)
            phone.kb_clear(60)
            time.sleep(0.2)
            phone.typed_partial = False
        except Exception as exc:  # noqa: BLE001
            self.log.debug(f"清理输入框失败：{exc}")

    # ------------------------------------------------------------------ 主流程
    def handle(self, task) -> bool:
        q = self.queue
        phone = self.phone
        q.set_status(task.id, "running")
        self.log.step(f"处理 {task.id}：{task.group} ← {task.sender or '?'}「{_short(task.preview, 36)}」")
        ok = False
        try:
            if not phone.ensure_pointer():
                raise AutomationError("指针未校准且自动校准失败")
            if not phone.enter_group(task.group):
                raise AutomationError(f"进入群「{task.group}」失败")
            q.step(task.id, "进群", task.group)

            group = self.groups.resolve(task.group) or {}
            triggers = self.triggers_for(task.group)
            line = None
            for attempt in range(2):
                time.sleep(phone._ms("after_tap_ms", 420) if attempt == 0 else 0.5)
                frame = phone.fresh_frame(phone.hub.seq(), 0.8)
                lines = phone.read_lines(frame)
                line = self._pick_target(lines, task, triggers)
                if line is not None:
                    break
            if line is None:
                raise SkipTask("聊天区没找到目标触发消息（可能已读/滚出屏幕/预览失真）")
            sender = (line.sender or task.sender or "").strip()
            q.step(task.id, "定位消息", f"{_short(line.text, 34)} @({line.rect.cx},{line.rect.cy})")
            self.log.info(f"目标消息：{_short(line.text, 40)}（发送人 {sender or '未识别'}）")

            text = self.ack_text()
            if not text:
                raise AutomationError("回复模板为空")
            style = str(group.get("replyStyle") or self.cfg_store.get().get("reply_style") or "quote")
            ok, via, actual = self._reply(task, line, sender, text, style)
            if not ok:
                raise AutomationError("发送未确认成功")
            final = actual or text
            q.set_status(task.id, "done", reply=final)
            q.step(task.id, "已发送", f"{final}（{via}）")
            self.log.ok(f"已回复【{task.group}】{sender or ''}：{final}")
        except SkipTask as exc:
            q.set_status(task.id, "skipped", error=str(exc))
            q.step(task.id, "跳过", str(exc))
            self.log.warn(f"跳过 {task.id}：{exc}")
        except Exception as exc:  # noqa: BLE001
            q.set_status(task.id, "failed", error=str(exc)[:200])
            q.step(task.id, "失败", str(exc)[:120])
            self.log.error(f"失败 {task.id}：{exc}")
        finally:
            try:
                if phone.typed_partial:
                    self._cleanup_input()
            except Exception:  # noqa: BLE001
                pass
            phone.typed_partial = False
            try:
                if not phone.is_list_page():
                    phone.to_list()
            except Exception as exc:  # noqa: BLE001
                self.log.debug(f"回列表失败：{exc}")
        return ok

    # ------------------------------------------------------------------ 发送
    def _reply(self, task, line, sender, text, style):
        phone = self.phone
        q = self.queue
        rich = False
        actual = None
        via = "plain"
        phone.typed_partial = False
        if style in ("quote", "at") and sender and phone.ensure_pointer():
            try:
                if style == "quote":
                    actual = self._quote_reply(task, line, sender, text)
                else:
                    actual = self._mention_reply(task, sender, text)
            except Exception as exc:  # noqa: BLE001
                self.log.warn(f"引用/@ 流程异常：{exc}")
                actual = None
            if not actual and style == "quote" and not phone.typed_partial:
                try:
                    self.log.info("引用失败，改为 @ 发送者")
                    actual = self._mention_reply(task, sender, text)
                except Exception as exc:  # noqa: BLE001
                    self.log.warn(f"@ 流程异常：{exc}")
                    actual = None
            if actual:
                rich = True
                via = "quote" if style == "quote" else "at"
        if not rich:
            if phone.typed_partial:
                self.log.warn("反@/引用未完成，清理输入框残留后改发纯文本")
                self._cleanup_input()
            phone.typed_partial = False
            if not phone.prepare_keyboard():
                raise AutomationError("键盘扩展未连接（请在微信里切换到 wxAi Keyboard）")
            if phone.insert(text) <= 0:
                raise AutomationError("键盘扩展未连接：insert 失败")
            time.sleep(0.14)
            if phone.kb_send() <= 0:
                raise AutomationError("键盘扩展未连接：send 失败")
            actual = text
            via = "plain"
            self.log.info("已通过键盘发送纯文本")
        sent_ok = self._verify_sent(text, task)
        return sent_ok, via, actual

    def _mention_reply(self, task, sender: str, text: str) -> str | None:
        """真实 @：输入 @ → 点面板搜索框 → 输入昵称 → 点结果 → 空格 → 正文 → 发送。"""
        phone = self.phone
        q = self.queue
        if not phone.prepare_keyboard():
            self.log.warn("键盘未就绪，跳过真实 @")
            return None
        q.step(task.id, "输入@", "唤起 @ 面板")
        frame = phone.frame()
        try:
            phone.tap_px_verified(*phone._input_point(frame, keyboard_open=True))
        except Exception as exc:  # noqa: BLE001
            self.log.debug(f"点输入框异常：{exc}")
        time.sleep(0.15)
        if phone.insert("@") <= 0:
            return None
        phone.typed_partial = True
        time.sleep(0.5)
        frame = phone.fresh_frame(phone.hub.seq(), 0.8)
        panel = phone._region_pairs(frame, 0.26, 0.74)
        search = None
        for t, r in panel:
            if "搜索" in t.strip() and len(t.strip()) <= 8:
                search = r
                break
        if search is not None:
            sx, sy = search.cx, search.cy
        else:
            sx, sy = int(frame.width * 0.5), int(frame.height * 0.42)
        self.log.info(f"点 @ 面板搜索框 ({sx},{sy})")
        if not phone.tap_px_verified(sx, sy):
            return None
        time.sleep(0.22)
        if sender:
            if phone.insert(sender) <= 0:
                return None
            q.step(task.id, "搜索@", sender)
            time.sleep(0.55)
            frame = phone.fresh_frame(phone.hub.seq(), 0.8)
            panel = phone._region_pairs(frame, 0.26, 0.84)
            hits = []
            for t, r in panel:
                ts = t.strip()
                if sender in ts and not ts.startswith("@") and len(ts) <= 30 and r.cy > sy + 22:
                    hits.append((ts, r))
            if hits:
                target = min(hits, key=lambda tr: tr[1].y)
                self.log.info(f"点 @ 结果「{_short(target[0], 16)}」({target[1].cx},{target[1].cy})")
                phone.tap_px_verified(target[1].cx, target[1].cy)
            else:
                self.log.info(f"@ 结果未 OCR 到「{sender}」，点搜索框下方第一个结果")
                phone.tap_px_verified(sx, sy + int(frame.height * 0.06))
        else:
            phone.tap_px_verified(sx, sy + int(frame.height * 0.06))
        time.sleep(0.3)
        frame = phone.fresh_frame(phone.hub.seq(), 0.7)
        still_panel = any(
            "搜索" in t.strip() and len(t.strip()) <= 8 for t, _r in phone._region_pairs(frame, 0.26, 0.74)
        )
        if still_panel:
            self.log.warn("@ 面板没有关闭（可能没点中结果），放弃本次发送")
            return None
        if phone.insert(" ") <= 0:
            return None
        if phone.insert(text) <= 0:
            return None
        time.sleep(0.12)
        if phone.kb_send() <= 0:
            return None
        phone.typed_partial = False
        q.step(task.id, "@选人", f"@{sender}")
        self.log.ok(f"@ 完成：@{sender} {text}")
        return f"@{sender} {text}" if sender else text

    def _quote_reply(self, task, line, sender: str, text: str) -> str | None:
        """长按原消息 → 点「引用」→ 再真实 @ 发送人 → 正文 → 发送。"""
        phone = self.phone
        q = self.queue
        if line is None:
            return None
        cx, cy = line.rect.cx, line.rect.cy
        q.step(task.id, "长按", f"({cx},{cy})")
        if not phone.press_px_verified(cx, cy, hold_ms=900):
            return None
        time.sleep(0.65)
        frame = phone.fresh_frame(phone.hub.seq(), 0.8)
        found = None
        for y0, y1 in ((0.10, 0.90), (0.05, 0.98)):
            for t, r in phone._region_pairs(frame, y0, y1):
                tt = t.replace(" ", "").strip()
                if "引用" in tt and len(tt) <= 6:
                    found = (tt, r)
                    break
            if found:
                break
        if found is None:
            self.log.warn("长按后没找到「引用」菜单项，取消引用")
            try:
                phone.tap_px_verified(*phone._input_point(frame, keyboard_open=phone.kb_clients() > 0))
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.25)
            return None
        self.log.info(f"点「引用」({found[1].cx},{found[1].cy})")
        if not phone.tap_px_verified(found[1].cx, found[1].cy):
            return None
        time.sleep(phone._ms("after_quote_ms", 450))
        q.step(task.id, "引用", "已点引用")
        return self._mention_reply(task, sender, text)

    # ------------------------------------------------------------------ 发送确认
    def _verify_sent(self, text: str, task) -> bool:
        phone = self.phone
        q = self.queue
        time.sleep(phone._ms("after_send_ms", 700))
        compact_target = text.replace(" ", "").replace("\n", "")
        for attempt in range(3):
            try:
                frame = phone.fresh_frame(phone.hub.seq(), 0.6)
                lines = phone.read_lines(frame, include_self=True)
            except Exception as exc:  # noqa: BLE001
                self.log.debug(f"发送确认读帧失败：{exc}")
                time.sleep(0.3)
                continue
            own = [ln for ln in lines if ln.is_self]
            for ln in reversed(own[-4:]):
                s = ln.text.replace(" ", "").replace("\n", "")
                if ("收到" in compact_target and "收到" in s) or (compact_target and compact_target in s):
                    q.step(task.id, "确认发送", "聊天区已出现自己的回复")
                    return True
            if attempt == 0:
                # 回车没发出去：找「发送」按钮点一下
                sent_btn = None
                for t, r in phone._region_pairs(frame, 0.58, 0.995):
                    if t.strip() in ("发送", "Send"):
                        sent_btn = r
                        break
                if sent_btn is not None:
                    self.log.info("聊天区还没出现自己的回复，改点「发送」按钮")
                    try:
                        phone.tap_px_verified(sent_btn.cx, sent_btn.cy)
                    except Exception:  # noqa: BLE001
                        pass
                    time.sleep(0.55)
                else:
                    time.sleep(0.4)
            else:
                time.sleep(0.4)
        self.log.warn("发送后未在聊天区确认到回复文本")
        return False
