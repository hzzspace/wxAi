"""agent-pc 入口。

    # 环境自检（不点微信、不发消息）
    python -m agent.main selfcheck --config config.json

    # 端到端演练：不连微信、不连 ESP32，只打 Brain
    python -m agent.main mock --brain http://127.0.0.1:8100

    # 实机（默认 dry-run，只记录不发送）
    python -m agent.main run --config config.json

    # 真正发送（确认校准、限速、群名都正确后再用）
    python -m agent.main run --config config.json --live
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .api import ApiError, BrainClient, EventClient
from .config import AgentConfig
from .esp32 import Esp32Link
from .pipeline import Pipeline, Stats
from .errors import SafetyAbort

log = logging.getLogger("wxai")


def setup_logging(level: str = "INFO") -> None:
    Path("logs").mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-5s %(name)s | %(message)s", "%H:%M:%S")
    root = logging.getLogger()
    root.setLevel(level.upper())
    root.handlers.clear()
    con = logging.StreamHandler()
    con.setFormatter(fmt)
    root.addHandler(con)
    fh = RotatingFileHandler("logs/agent-pc.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)


def build_real(cfg: AgentConfig):
    from .groups import Registry
    from .ios_app import IosProfile, IosSession
    from .ocr import RapidOcr

    link = Esp32Link(cfg)
    if getattr(cfg, "esp32_transport", "wifi") == "serial":
        import os

        from .serial_link import SerialLink

        # dry-run 默认不碰串口；但指针校准/自动进群需要真实点击。
        # WXAI_SERIAL_IN_DRY=1 时只打开串口执行点按，仍然不发送任何消息。
        force_serial = os.environ.get("WXAI_SERIAL_IN_DRY", "0") == "1"
        link = SerialLink(cfg, dry_run=False if (cfg.dry_run and force_serial) else None)
    if not link.connect() and not cfg.dry_run:
        # 文本回复走 iPhone 键盘扩展，不再依赖 ESP32 回车；ESP32 仅用于点按类操作。
        log.warning("ESP32 不可达：文本回复仍可经键盘扩展发送；点按类操作需 ESP32 在线")

    registry = Registry.load(cfg.groups_file)
    if not registry.enabled:
        raise SafetyAbort(f"群白名单为空或未配置：{cfg.groups_file}（默认拒绝，拒绝启动）")

    ocr = RapidOcr(cfg.ocr_min_conf, cfg.ocr_det_limit)
    session = IosSession(cfg, link, ocr, IosProfile.load(cfg.ios_profile))
    log.info("设备：iPhone 瘦客户端；PC 负责 OCR/决策，回复走键盘扩展 + ESP32 回车")

    brain = BrainClient(cfg.brain_url, cfg.brain_timeout)
    events = EventClient(cfg.orchestrator_url, cfg.account_name, device=getattr(cfg, "ios_device_name", ""))
    pipeline = Pipeline(cfg=cfg, session=session, brain=brain, events=events, registry=registry)
    return pipeline, link


class MockSession:
    """演练用：不截图、不 HID，只记录将要发送的内容。"""

    def __init__(self, cfg: AgentConfig):
        self.cfg = cfg
        self.sent: list[dict] = []

    def send_answer(self, answer: dict, group: str, quote_line=None, style: str | None = None) -> dict:
        if answer.get("decision") != "answer":
            log.warning("[MOCK] 不发送（%s）：%s", answer.get("decision"), answer.get("text"))
            return {"ok": False, "skipped": True}
        text = answer["text"]
        log.warning("[MOCK] → [%s] %s", group, text)
        self.sent.append({"group": group, "text": text, "tier": answer.get("tier"), "citations": answer.get("citations")})
        return {"ok": True, "dryRun": True, "chars": len(text)}


class OfflineBrain:
    """Brain 未启动时的兜底演示，不参与生产。"""

    def ask(self, question: str, conv_id: str, group: str = "", account: str = "", history=None) -> dict:
        if "退款" in question:
            return {
                "decision": "answer",
                "tier": "T1",
                "intent": "refund",
                "text": "退款一般在 7 个工作日内原路退回，具体到账时间以支付渠道处理为准。（本消息由 AI 助手生成）",
                "citations": [{"id": "desk:refund-policy", "title": "Zoho Desk 退款政策"}],
            }
        if "投诉" in question:
            return {"decision": "handoff", "tier": "T0", "intent": "complaint", "text": "非常抱歉，马上转人工处理～"}
        return {
            "decision": "abstain",
            "tier": "ABSTAIN",
            "intent": "other",
            "text": "抱歉，这个我暂时无法确认，已帮您转接人工同事。",
            "issues": ["offline_demo"],
        }


def cmd_selfcheck(cfg: AgentConfig) -> int:
    import platform

    ok = True
    print(f"OS            : {platform.platform()}")
    print(f"账号          : {cfg.account_name} / {cfg.account_id}")
    print(f"微信版本      : {cfg.wechat_version}")
    print(f"dry_run       : {cfg.dry_run}")

    try:
        brain = BrainClient(cfg.brain_url, timeout=3)
        h = brain.health()
        print(f"Brain         : OK {h}")
    except ApiError as exc:
        print(f"Brain         : FAIL {exc}")
        ok = False

    from .discover import discover

    devs = discover(timeout=2.0, port=cfg.esp32_discovery_port)
    if devs:
        for d in devs:
            print(f"ESP32 发现    : {d.get('serial')} @ {d.get('ip')}:{d.get('port')}")
    else:
        print(f"ESP32 发现    : 未发现（UDP {cfg.esp32_discovery_port}）")

    if cfg.dry_run:
        print("ESP32 连接    : SKIP（dry-run）")
    else:
        link = Esp32Link(cfg)
        if link.connect(attempts=1):
            try:
                print(f"ESP32 连接    : OK {link.host}:{link.port} {link.ping()}")
            finally:
                link.close()
        else:
            print(f"ESP32 连接    : FAIL（host={cfg.esp32_host}）")
            ok = False

    from .groups import Registry

    reg = Registry.load(cfg.groups_file)
    if reg.enabled:
        names = ", ".join(f"{g.name}{'✓' if g.enabled else '✗'}" for g in reg.groups)
        print(f"群白名单      : OK {len(reg.enabled)} 个启用（{names}）")
    else:
        print(f"群白名单      : FAIL {cfg.groups_file} 无启用群（默认拒绝，无法工作）")
        ok = False

    return 0 if ok else 1


def cmd_mock(cfg: AgentConfig, brain_url: str, questions: list[str]) -> int:
    from dataclasses import replace

    # 演练不模拟限速，保证每条问题都能走完整链路
    cfg = replace(cfg, per_minute=1000, per_group_seconds=0, dry_run=True)
    brain = BrainClient(brain_url, cfg.brain_timeout)
    try:
        brain.health()
    except ApiError:
        log.warning("Brain 未启动，使用离线演示回答")
        brain = OfflineBrain()

    session = MockSession(cfg)
    pipeline = Pipeline(cfg=cfg, session=session, brain=brain, stats=Stats())
    group = "Zoho 售后 1 群"
    for q in questions:
        print(f"\nQ: {q}")
        res = pipeline.handle(q, group)
        if res.get("decision") == "answer":
            print(f"   tier={res['answer'].get('tier')} citations={len(res['answer'].get('citations') or [])}")
        else:
            print(f"   {res.get('decision') or res.get('skipped') or res.get('error')}")
    print(f"\n统计：{pipeline.stats}")
    return 0


def cmd_run(cfg: AgentConfig, once: bool) -> int:
    pipeline, link = build_real(cfg)
    try:
        import os
        from .control_server import start as start_control

        calib = Path("profiles") / f"calib_{getattr(cfg, 'ios_device_name', 'iphone12')}.json"
        start_control(
            link,
            calib,
            int(os.environ.get("WXAI_CONTROL_PORT", "8011")),
            base=getattr(cfg, "ios_url", "http://127.0.0.1:8000"),
            device=getattr(cfg, "ios_device_name", "iphone12"),
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("本地控制口未启动（不影响回复）：%s", exc)

    if getattr(cfg, "calibrate", False):
        log.info("校准模式：只打开串口与控制口，不轮询、不发送；完成校准后 Ctrl+C 退出")
        try:
            import time

            while True:
                time.sleep(1.0)
        except KeyboardInterrupt:
            pass
        finally:
            try:
                link.release_all()
            except Exception:  # noqa: BLE001
                pass
        return 0

    if pipeline.events:
        esp32 = bool(getattr(link, "physical", False))
        ble = None
        try:
            if esp32:
                ble = bool((link.status() or {}).get("mounted"))
        except Exception:  # noqa: BLE001
            ble = None
        pipeline.events.heartbeat(
            online=True, device=esp32, esp32=esp32, ble=ble, adapter=cfg.device, dryRun=cfg.dry_run
        )
    if not cfg.dry_run and pipeline.brain.health().get("engine") != "ready":
        raise SafetyAbort("Brain 未就绪，拒绝进入可发送状态")
    groups = pipeline.registry.enabled
    if groups:
        if getattr(cfg, "patrol_mode", True):
            try:
                ok = pipeline.session.go_list()
            except Exception:  # noqa: BLE001
                ok = False
            log.info("巡检模式：停留在微信会话列表（%s）", "OK" if ok else "请手动切到微信消息列表")
        elif cfg.dry_run:
            log.info("dry-run：iPhone 会话只记录不发送；请保持 iPhone 停在「%s」", groups[0].name)
        else:
            ok = pipeline.session.ensure_group(groups[0].name)
            log.info("启动聚焦群「%s」：%s", groups[0].name, "OK" if ok else "未切换（等待人工）")
    try:
        if once:
            worked = pipeline.run_once()
            if not worked:
                log.info(
                    "本轮没有可处理的客户侧触发消息：若最新消息是「胡了」自己发的会被过滤；"
                    "请让群里其他成员发「@胡了 ...」"
                )
        else:
            pipeline.run_forever()
    except KeyboardInterrupt:
        log.info("收到中断，释放按键")
    finally:
        if pipeline.events:
            pipeline.events.heartbeat(online=False)
        try:
            link.release_all()
        except Exception:
            pass
        link.close()
    return 0


def cmd_inspect(cfg: AgentConfig) -> int:
    """巡检队列执行器：从 orchestrator 取队列，按配置逐步处理。默认 dry-run。"""
    from .inspector import DryRunController, Inspector, LinkController, QueueClient

    queue = QueueClient(cfg.orchestrator_url)
    brain = BrainClient(cfg.brain_url, cfg.brain_timeout)

    def reply_fn(item: dict) -> str:
        text = (item.get("text") or "").strip()
        if not text:
            return ""
        try:
            answer = brain.ask(text, "inspect", group=item.get("groupTitle", ""),
                               account=cfg.account_name)
        except ApiError as exc:
            log.warning("Brain 调用失败：%s", exc)
            return ""
        if answer.get("decision") != "answer":
            return ""
        return str(answer.get("text") or "")

    if cfg.dry_run:
        controller = DryRunController()
        log.info("巡检：dry-run（不触碰 ESP32；只推进队列与日志）")
    else:
        pipeline, link = build_real(cfg)
        session = pipeline.session
        screen = (1170, 2532)
        try:
            frame = session.frame()
            screen = (frame.width, frame.height)
        except Exception:  # noqa: BLE001
            pass
        import json as _json
        import urllib.request as _rq
        try:
            with _rq.urlopen(f"{cfg.orchestrator_url.rstrip('/')}/api/v1/ios/features", timeout=3) as resp:
                features = _json.loads(resp.read().decode("utf-8")).get("data") or {}
        except Exception:  # noqa: BLE001
            features = {}
        controller = LinkController(session, link, features, screen)

    inspector = Inspector(queue=queue, controller=controller, reply_fn=reply_fn)
    try:
        inspector.run_forever()
    except KeyboardInterrupt:
        log.info("巡检中断")
    return 0


def cmd_discover(cfg: AgentConfig) -> int:
    from .discover import discover

    print(f"UDP {cfg.esp32_discovery_port} 广播发现中…")
    devs = discover(timeout=3.0, port=cfg.esp32_discovery_port)
    if not devs:
        print("未发现 ESP32。检查：同一 WiFi / 固件已启动 / UDP 3233 未被防火墙拦截")
        return 1
    for d in devs:
        print(f"  {d.get('serial')}  {d.get('ip')}:{d.get('port')}  fw={d.get('fw', '?')}")
    return 0


def cmd_hwtest(cfg: AgentConfig, expected: str) -> int:
    from .hwtest import run

    cfg.dry_run = False
    link = Esp32Link(cfg, dry_run=False)
    if not link.connect(attempts=1):
        print("ESP32 连接失败，无法做硬件闭环自检")
        return 1
    try:
        res = run(link, expected=expected)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        print("\n结论：", "PASS ✅ 闭环成立" if res["ok"] else "FAIL ❌ 见上方明细")
        return 0 if res["ok"] else 1
    finally:
        try:
            link.release_all()
        except Exception:  # noqa: BLE001
            pass
        link.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="wxAi PC agent (L2)")
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--dry-run", action="store_true", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("selfcheck", help="环境自检")
    pm = sub.add_parser("mock", help="不连微信的端到端演练")
    pm.add_argument("--brain", default="http://127.0.0.1:8100")
    pm.add_argument("--q", action="append", default=None, help="可重复，追加问题")
    pr = sub.add_parser("run", help="实机轮询")
    pr.add_argument("--live", action="store_true", help="真正发送（默认 dry-run）")
    pr.add_argument("--calibrate", action="store_true", help="只开串口+控制口做指针校准，不轮询不发送")
    pr.add_argument("--once", action="store_true", help="只轮询一次")
    pr.add_argument("--device", choices=["ios_app"], default="ios_app", help="设备适配器（仅 iPhone）")
    sub.add_parser("inspect", help="巡检队列执行器（默认 dry-run）")
    sub.add_parser("discover", help="UDP 广播发现 ESP32")
    ph = sub.add_parser("hwtest", help="硬件闭环自检：绝对鼠标 + 点击 + HID 键盘（会真实操作）")
    ph.add_argument("--host", default=None, help="ESP32 IP；默认读配置/自动发现")
    ph.add_argument("--token", default=None, help="覆盖配置里的 token")
    ph.add_argument("--expected", default="0123456789", help="键盘回读的期望文本")

    args = ap.parse_args(argv)
    cfg = AgentConfig.load(args.config)
    cfg.config_file = args.config or "config.json"
    if args.dry_run is not None:
        cfg.dry_run = args.dry_run
    if getattr(args, "live", False):
        cfg.dry_run = False
    if getattr(args, "calibrate", False):
        cfg.calibrate = True
        # 校准需要真实串口；cmd_run 在启动控制口后直接阻塞，不会轮询/发送
        cfg.dry_run = False
    if getattr(args, "device", None):
        cfg.device = args.device
    if getattr(args, "host", None):
        cfg.esp32_host = args.host
    if getattr(args, "token", None):
        cfg.esp32_token = args.token
    setup_logging(cfg.log_level)

    if args.cmd == "selfcheck":
        return cmd_selfcheck(cfg)
    if args.cmd == "mock":
        qs = args.q or [
            "退款多久能到账？",
            "我要投诉，订单还没发货",
            "Zoho CRM 怎么从 Excel 导入客户？",
            "你们公司有几个员工？",
        ]
        return cmd_mock(cfg, args.brain, qs)
    if args.cmd == "run":
        return cmd_run(cfg, args.once)
    if args.cmd == "inspect":
        return cmd_inspect(cfg)
    if args.cmd == "discover":
        return cmd_discover(cfg)
    if args.cmd == "hwtest":
        return cmd_hwtest(cfg, args.expected)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
