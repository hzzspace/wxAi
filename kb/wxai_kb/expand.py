"""查询扩展：把口语化问题改写成知识库更容易命中的检索词。

为什么需要：客户问「专业版响应时效」，文档里写的是「Professional 为 4 小时」。
纯词面检索会漏；向量模型能解决，但本机没有 embedding 服务时，
用「规则同义词 + LLM 改写」成本最低、效果最直接。

- ``RuleExpander``：确定性词典，零延迟、零成本，先跑。
- ``LLMExpander``：调用对话模型补同义词/英文名；失败自动降级为规则。
"""

from __future__ import annotations

import logging
import re

log = logging.getLogger("wxai.expand")

# 中文口语 -> 文档常见写法。只加词，不改原问题。
_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"专业版|专业套餐"), "Professional"),
    (re.compile(r"企业版|企业套餐"), "Enterprise"),
    (re.compile(r"标准版|标准套餐"), "Standard"),
    (re.compile(r"免费版|免费套餐|免费"), "Express free"),
    (re.compile(r"旗舰版|终极版|最高版"), "Ultimate"),
    (re.compile(r"时效|响应时间|多久(?:能)?响应|多长时间响应|几个工作日"), "SLA response time 小时"),
    (re.compile(r"多少钱|价格|费用|报价|收费|贵不贵"), "price pricing 美元 每坐席"),
    (re.compile(r"容量|多大|空间"), "capacity GB 存储"),
    (re.compile(r"调用次数|调用限额|限流|配额"), "API limit quota 429"),
    (re.compile(r"双因素|两步验证|二次验证|2FA", re.I), "two-factor authentication TOTP"),
    (re.compile(r"退款|退钱|退费"), "refund 退款"),
    (re.compile(r"迁移|搬家"), "migration migrate 迁移"),
    (re.compile(r"导入|上传|录入"), "import importing upload 导入"),
    (re.compile(r"导出|下载|备份"), "export exporting download backup 导出"),
    (re.compile(r"合并|拼接|归并"), "merge merging combine 合并"),
    (re.compile(r"工单|ticket", re.I), "ticket tickets 工单"),
    (re.compile(r"客户|联系人|线索|商机"), "customer contact lead deal 客户"),
    (re.compile(r"字段|列|属性"), "field fields column 字段"),
    (re.compile(r"模板"), "template 模板"),
    (re.compile(r"权限|角色|岗位"), "permission role profile 权限"),
    (re.compile(r"通知|提醒|告警"), "notification alert 通知"),
    (re.compile(r"报表|仪表盘|统计"), "report dashboard analytics 报表"),
    (re.compile(r"工作流|自动化|触发器"), "workflow automation trigger 自动化"),
    (re.compile(r"蓝图|流程"), "blueprint process 流程"),
    (re.compile(r"布局|页面布局"), "layout 布局"),
    (re.compile(r"自定义"), "customize custom 自定义"),
    (re.compile(r"邮件|邮箱"), "email mail 邮件"),
    (re.compile(r"删除|回收站|恢复"), "delete recycle bin restore 删除"),
    (re.compile(r"审批"), "approval 审批"),
    (re.compile(r"手机|移动端|app", re.I), "mobile app iOS Android 移动端"),
    (re.compile(r"自动分配|工单分配|指派"), "assignment 分配 规则"),
    (re.compile(r"发票|开票|税率"), "invoice 发票 税"),
    (re.compile(r"附件"), "attachment 附件 MB"),
    (re.compile(r"坐席|席位"), "seat 坐席"),
    (re.compile(r"年付|按年|包年"), "annual 年付 折扣"),
]

_EN_STOP = {"the", "a", "an", "is", "are", "to", "of", "and", "or", "for", "in", "on"}


class RuleExpander:
    def __init__(self) -> None:
        self.rules = _RULES

    def expand(self, question: str) -> str:
        extras: list[str] = []
        for rx, add in self.rules:
            if rx.search(question):
                extras.append(add)
        if not extras:
            return ""
        return " ".join(extras)


class LLMExpander:
    """规则扩展 + LLM 改写。输出一行检索关键词，不产出答案。"""

    PROMPT = (
        "你是知识库检索词改写器。把用户问题改写成适合检索的关键词："
        "补充同义词、英文产品名/版本名、英文功能术语（如 import、merge、assignment、workflow）；"
        "不要回答问题，不要解释。只输出一行关键词，用空格分隔，最多 60 个字。"
    )

    def __init__(self, generator, rules: RuleExpander | None = None, max_tokens: int = 1200):
        import copy

        try:
            gen = copy.copy(generator)
            gen.max_tokens = max(int(getattr(gen, "max_tokens", 400)), max_tokens)
        except Exception:  # noqa: BLE001
            gen = generator
        self.generator = gen
        self.rules = rules or RuleExpander()
        self.max_tokens = max_tokens
        self._cache: dict[str, str] = {}

    def expand(self, question: str) -> str:
        base = self.rules.expand(question)
        if question in self._cache:
            return self._cache[question]
        llm = ""
        try:
            llm = self.generator.generate(self.PROMPT, f"用户问题：{question}").strip()
            llm = re.sub(r"[\r\n]+", " ", llm)[:160]
        except Exception as exc:  # noqa: BLE001
            log.info("查询改写失败（用规则）：%s", exc)
        out = " ".join(x for x in (base, llm) if x).strip()
        # 太长的改写没有意义，反而稀释词面权重
        if len(out) > 200:
            out = out[:200]
        self._cache[question] = out
        if len(self._cache) > 500:
            self._cache.clear()
        return out
