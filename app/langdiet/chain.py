"""LangDiet-Qwen：规则链 + 实体词典 + CQL 模板 + LangChain 大模型兜底。

报告把这一步称作「LangChain 多链协同」：模板链负责高置信度的确定性判定，大模型链只处理
模板链判不准的残余样本。这样做的直接收益是**省 token**——判得准的句子根本不发给模型。

三链结构：
1. ``TemplateChain``  模板匹配 + 实体词典 + 词槽填充（零调用，微秒级）
2. ``CQLTemplates``   词槽 -> Cypher，把自然语言变成图谱可执行指令
3. ``LangChainLLM``   低置信度时才触发的 Qwen 兜底链，支持批量合并请求
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Iterable

from app.conversation.intent import IntentAction
from app.langdiet.cql import CQLQuery, CQLTemplates
from app.langdiet.dictionary import EntityDictionary
from app.langdiet.templates import Candidate, TemplateChain
from app.llm import bailian_models, bailian_text_mode, text_endpoint

# 模板链达到这个分数就不再问模型。0.75 是「看一眼就知道」与「需要语义理解」的分界，
# 低于它的样本才真正需要大模型。
RULE_THRESHOLD = float(os.getenv("LANGDIET_RULE_THRESHOLD", "0.75"))
# 规则链达到这个分数才「完全信任、不再问模型」。低于它的样本一律进兜底链，
# 因为规则的分数量级集中在 0.86~0.96，0.96 以下往往是「猜对了但没把握」。
RULE_TRUST_THRESHOLD = float(os.getenv("LANGDIET_RULE_TRUST", "0.96"))

INTENT_LABELS: dict[str, str] = {
    "INITIAL_PLAN": "发起一次配餐（没说具体条件，就是要一顿饭）",
    "ADD_CONSTRAINT": "在已有基础上追加约束（再加一条：不要牛肉）",
    "UPDATE_CONSTRAINT": "改写已有约束的数值或枚举（人数改成五个）",
    "REMOVE_CONSTRAINT": "撤销一条已有约束（时间限制不用了）",
    "INCLUDE_INGREDIENT": "要求菜里出现某食材（想加点虾）",
    "EXCLUDE_INGREDIENT": "要求排除某食材（不要香菜）",
    "INCLUDE_TASTE": "要求某种口味（想吃辣一点）",
    "EXCLUDE_TASTE": "排除某种口味（不要太咸）",
    "REPLACE_ONE": "换掉其中一道菜，没说换哪道（换一个）",
    "REPLACE_SPECIFIC_DISH": "换掉指定的某道菜（把红烧肉换掉）",
    "REPLACE_MATCHING_DISHES": "换掉满足条件的一批菜（所有的汤都换掉）",
    "ADD_DISH": "增加菜品数量（再加一个菜）",
    "REMOVE_DISH": "减少菜品数量（菜太多了，减两个）",
    "REJECT_DISH": "对某道菜表达不满但没要求替换（这个我不喜欢）",
    "REJECT_PLAN": "对整份方案表达不满但没要求重排（整份都不满意）",
    "REPLAN_ALL": "要求整体重新规划（重新配一版）",
    "UNDO": "撤销上一步操作（退回上一步）",
    "ROLLBACK": "回到某个历史版本或初始状态（回到最开始）",
    "QUERY_PLAN": "询问当前菜单内容（现在有哪些菜）",
    "ASK_ABOUT_DISH": "询问某道菜的具体属性（这道菜辣吗）",
    "ASK_ABOUT_MENU": "询问整桌菜的营养或合理性（这桌菜均衡吗）",
    "CONFIRM": "认可当前方案（就这样）",
    "GENERAL_CHAT": "与配餐无关的闲聊或寒暄（你好、谢谢）",
    "CLARIFY": "表示没听懂，要求解释（什么意思）",
}

SYSTEM_PROMPT = """你是「LangDiet-Qwen」的意图识别链，服务于家庭膳食规划智能体。
把用户这句话归到下面唯一一个意图标签上，并抽取词槽。

可用意图标签：
{labels}

只输出 JSON，不要解释，不要 markdown：
{{"intent": "<标签>", "confidence": 0.0-1.0, "slots": {{"meal_type": "", "people_count": 0,
"dish_count": 0, "minutes": 0, "include_ingredients": [], "exclude_ingredients": [],
"include_tastes": [], "exclude_tastes": [], "recipe_names": []}}}}

判定要点：
- 说「不要X」且 X 是食材 -> EXCLUDE_INGREDIENT；X 是口味 -> EXCLUDE_TASTE。
- 说「取消某某限制/不用管时间了」-> REMOVE_CONSTRAINT，不是 EXCLUDE_INGREDIENT。
- 「换一个」没说换哪道 -> REPLACE_ONE；指名菜 -> REPLACE_SPECIFIC_DISH；「所有/全部X都换」-> REPLACE_MATCHING_DISHES。
- 「重新来一版」-> REPLAN_ALL；「上一步撤了」-> UNDO；「回到最开始」-> ROLLBACK。
- 只是表达不满、没说要换 -> REJECT_DISH / REJECT_PLAN。
- 寒暄、道谢、问你是谁 -> GENERAL_CHAT；说「没听懂/什么意思」-> CLARIFY。
没提到的词槽就不要填，不要臆造。"""

FEW_SHOT: list[tuple[str, dict[str, Any]]] = [
    ("别放香菜", {"intent": "EXCLUDE_INGREDIENT", "confidence": 0.95,
                "slots": {"exclude_ingredients": ["香菜"]}}),
    ("时间限制不用了", {"intent": "REMOVE_CONSTRAINT", "confidence": 0.93, "slots": {}}),
    ("把所有的汤都换掉", {"intent": "REPLACE_MATCHING_DISHES", "confidence": 0.92, "slots": {}}),
]


@dataclass
class RecognitionResult:
    intent: IntentAction
    confidence: float
    source: str
    slots: dict[str, Any] = field(default_factory=dict)
    cql: CQLQuery | None = None
    candidates: list[dict[str, Any]] = field(default_factory=list)
    latency_ms: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent.value,
            "confidence": round(self.confidence, 3),
            "source": self.source,
            "slots": self.slots,
            "cql": self.cql.as_dict() if self.cql else None,
            "candidates": self.candidates,
            "latency_ms": round(self.latency_ms, 2),
        }


def _coerce_intent(value: str) -> IntentAction | None:
    token = (value or "").strip().upper()
    if not token:
        return None
    for action in IntentAction:
        if action.value == token:
            return action
    aliases = {"REJECT": "REJECT_DISH", "QUERY": "QUERY_PLAN", "CHITCHAT": "GENERAL_CHAT",
               "GREETING": "GENERAL_CHAT", "UNKNOWN": "CLARIFY", "ASK": "ASK_ABOUT_MENU"}
    if token in aliases:
        return IntentAction(aliases[token])
    return None


BATCH_SYSTEM_PROMPT = """你是「LangDiet-Qwen」的意图识别链，服务于家庭膳食规划智能体。
逐条判定下面每条用户消息的意图，标签只能从给定列表里选。

可用意图标签：
{labels}

判定规则：
- 「不要X」且 X 是食材 -> EXCLUDE_INGREDIENT；X 是口味 -> EXCLUDE_TASTE。
- 「取消某某限制 / 不用管时间了 / 那条不作数了」-> REMOVE_CONSTRAINT。
- 「换一个」没说换哪道 -> REPLACE_ONE；指名某道菜 -> REPLACE_SPECIFIC_DISH；「所有/凡是X都换」-> REPLACE_MATCHING_DISHES。
- 「重新出一版 / 推倒重来」-> REPLAN_ALL；「回退一步 / 撤回 / 刚才那步撤掉」-> UNDO；「回到最初 / 还原」-> ROLLBACK。
- 只表达不满、没说要换 -> REJECT_DISH（说某道菜）/ REJECT_PLAN（说整桌）。
- 寒暄道谢 -> GENERAL_CHAT；「没听懂 / 什么意思」-> CLARIFY。
- 只是补一句约束（另外/还有/补充/顺便）而没有增减菜品 -> ADD_CONSTRAINT；明确要增减菜品 -> ADD_DISH / REMOVE_DISH。

参考判定（这些是易混点，务必对齐）：
- 「汤全部换掉」-> REPLACE_MATCHING_DISHES
- 「随便换一道」-> REPLACE_ONE
- 「把鱼香肉丝换掉」-> REPLACE_SPECIFIC_DISH
- 「再添一道主食」-> ADD_DISH
- 「菜减两个」-> REMOVE_DISH
- 「主食不要了」-> REMOVE_DISH
- 「撤回这次修改」-> UNDO
- 「恢复成最初那版」-> ROLLBACK
- 「少放糖少放盐」-> EXCLUDE_TASTE
- 「行，就这么办」-> CONFIRM

每条都必须给出 index 和 intent，条数要和输入行数一致，一条都不能漏。
只输出 JSON 对象，形如 {{"items":[{{"index":1,"intent":"标签"}}]}}，不要解释，不要 markdown。"""


class LangChainLLM:
    """LangChain 侧的大模型链。懒加载，未配置时不阻塞规则链。"""

    def __init__(self, model: str | None = None, temperature: float = 0.0) -> None:
        self.model = model or bailian_models().intent
        self.temperature = temperature
        self._single = None
        self._batch = None
        self.calls = 0
        self.payload_chars = 0
        self.labels = "\n".join(f"- {key}: {value}" for key, value in INTENT_LABELS.items())

    # ------------------------------------------------------------------ 构建
    def _llm(self):
        from langchain_openai import ChatOpenAI

        endpoint = text_endpoint()
        if not endpoint.api_key:
            return None
        options = dict(api_key=endpoint.api_key, base_url=endpoint.base_url, temperature=self.temperature,
                       timeout=60, max_retries=1,
                       extra_body=endpoint.thinking_options() if bailian_text_mode() != "demo" else None)
        primary = ChatOpenAI(model=self.model, **options)
        models = bailian_models()
        if self.model == models.intent == "deepseek-v4.1-flash" and models.fallback:
            from app.chain.llm import model_with_backup
            return model_with_backup(primary, self.model, ChatOpenAI(model=models.fallback, **options), models.fallback)
        return primary

    def _build_single(self):
        from langchain_core.output_parsers import JsonOutputParser
        from langchain_core.prompts import ChatPromptTemplate

        llm = self._llm()
        if llm is None:
            return None
        # labels 作为模板变量传入，不能先 .format 掉——否则 JSON 示例里的花括号
        # 会被 ChatPromptTemplate 当成占位符，直接报 Invalid format specifier。
        messages: list[tuple[str, str]] = [("system", SYSTEM_PROMPT)]
        for example, answer in FEW_SHOT:
            messages.append(("human", example))
            # few-shot 的答案是 JSON 字面量，里面的花括号必须转义，否则会被当成模板占位符
            literal = json.dumps(answer, ensure_ascii=False).replace("{", "{{").replace("}", "}}")
            messages.append(("ai", literal))
        messages.append(("human", "{message}"))
        prompt = ChatPromptTemplate.from_messages(messages)
        return prompt | llm | JsonOutputParser()

    def _build_batch(self):
        from langchain_core.output_parsers import JsonOutputParser
        from langchain_core.prompts import ChatPromptTemplate

        llm = self._llm()
        if llm is None:
            return None
        prompt = ChatPromptTemplate.from_messages([
            ("system", BATCH_SYSTEM_PROMPT),
            ("human", "{payload}"),
        ])
        return prompt | llm | JsonOutputParser()

    @property
    def chain(self):
        if self._single is None:
            self._single = self._build_single()
        return self._single

    @property
    def batch_chain(self):
        if self._batch is None:
            self._batch = self._build_batch()
        return self._batch

    @property
    def available(self) -> bool:
        return self.chain is not None

    # ------------------------------------------------------------------ 调用
    def classify(self, message: str) -> dict[str, Any] | None:
        if self.chain is None:
            return None
        self.calls += 1
        try:
            payload = self.chain.invoke({"message": message, "labels": self.labels})
        except Exception:  # noqa: BLE001 - 额度/网络问题不应拖垮规则链
            return None
        return payload if isinstance(payload, dict) else None

    def classify_batch(self, messages: list[str], chunk: int = 12,
                       retries: int = 2) -> dict[str, dict[str, Any]]:
        """把多条待判样本合并成一次请求，专门用来省云端额度。

        单条一次调用在 300 条评测集上要 300 次请求；合并成 12 条一批只需 25 次左右。
        模型偶尔会少返回几条，所以按批核对覆盖率，漏掉的用更小的批重问，
        而不是默认接受「静默丢失」——那会让评测数字凭空掉几个点。
        """
        results: dict[str, dict[str, Any]] = {}
        pending = list(dict.fromkeys(text for text in messages if text))
        if self.batch_chain is None or not pending:
            return results

        for attempt in range(retries + 1):
            if not pending:
                break
            size = chunk if attempt == 0 else max(2, chunk // (3 ** attempt))
            missing: list[str] = []
            for start in range(0, len(pending), size):
                batch = pending[start:start + size]
                payload_text = "\n".join(f"{index + 1}. {text}" for index, text in enumerate(batch))
                self.calls += 1
                self.payload_chars += len(payload_text)
                try:
                    payload = self.batch_chain.invoke({"payload": payload_text, "labels": self.labels})
                except Exception:  # noqa: BLE001
                    missing.extend(batch)
                    continue
                items = payload.get("items") if isinstance(payload, dict) else payload
                if not isinstance(items, list):
                    missing.extend(batch)
                    continue
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    index = item.get("index")
                    if isinstance(index, int) and 1 <= index <= len(batch):
                        results[batch[index - 1]] = item
                missing.extend(text for text in batch if text not in results)
            pending = missing
        return results


class LangDietQwen:
    """对外入口：一句话进，意图 + 词槽 + CQL 出。"""

    def __init__(
        self,
        dictionary: EntityDictionary | None = None,
        llm: LangChainLLM | None = None,
        enable_llm: bool = True,
    ) -> None:
        self.dictionary = dictionary or EntityDictionary.build()
        self.templates = TemplateChain(self.dictionary)
        self.category_members: dict[str, set[str]] = {}
        self.cql = CQLTemplates(self.category_members)
        self.llm = llm if llm is not None else (LangChainLLM() if enable_llm else None)

    @classmethod
    def from_repository(cls, repository: Any = None, enable_llm: bool = True) -> LangDietQwen:
        from app.conversation.ontology import FoodCategoryOntology
        from app.core import RecipeRepository

        repository = repository or RecipeRepository.load()
        ontology = FoodCategoryOntology(repository.recipes)
        names, tastes, methods, ingredients = set(), set(), set(), set()
        for recipe in repository.recipes:
            names.add(recipe.name)
            tastes.update(recipe.taste_tags)
            methods.update(recipe.cooking_methods)
            for ingredient in recipe.ingredients:
                if ingredient.canonical_name:
                    ingredients.add(ingredient.canonical_name)
            for item in (recipe.ontology or {}).get("ingredients", []):
                ingredients.add(item)
        dictionary = EntityDictionary.build(
            recipe_names=names, tastes=tastes, methods=methods, ingredients=ingredients,
        )
        model = cls(dictionary=dictionary, enable_llm=enable_llm)
        members: dict[str, set[str]] = {}
        for recipe in repository.recipes:
            for category in ontology.classify(recipe):
                members.setdefault(category, set()).add(recipe.name)
        model.category_members.update(members)
        model.cql.category_members = model.category_members
        return model

    def recognize(self, message: str) -> RecognitionResult:
        started = time.perf_counter()
        candidates = self.templates.run(message)
        candidates.sort(key=lambda item: item.score, reverse=True)
        top = candidates[0] if candidates else None

        if top is not None and top.score >= RULE_THRESHOLD:
            intent, confidence, source, slots = top.intent, top.score, "RULE", top.slots
        else:
            intent, confidence, source, slots = self._llm_or_fallback(message, top)

        query = self.cql.build(intent.value, slots)
        return RecognitionResult(
            intent=intent,
            confidence=confidence,
            source=source,
            slots=slots,
            cql=query,
            candidates=[item.as_dict() for item in candidates[:3]],
            latency_ms=(time.perf_counter() - started) * 1000,
        )

    def _llm_or_fallback(
        self, message: str, top: Candidate | None
    ) -> tuple[IntentAction, float, str, dict[str, Any]]:
        if self.llm is not None and self.llm.available:
            payload = self.llm.classify(message)
            if payload:
                intent = _coerce_intent(str(payload.get("intent", "")))
                if intent is not None:
                    try:
                        confidence = float(payload.get("confidence", 0.9))
                    except (TypeError, ValueError):
                        confidence = 0.9
                    slots = payload.get("slots") or {}
                    merged = dict(top.slots) if top else {}
                    merged.update({key: value for key, value in slots.items() if value not in (None, "", [], 0)})
                    return intent, max(confidence, 0.8), "LLM", merged
        if top is not None:
            return top.intent, top.score, "RULE", top.slots
        return IntentAction.CLARIFY, 0.3, "RULE", {}

    # ------------------------------------------------------------------ 批量
    def describe_for_llm(self, message: str) -> tuple[RecognitionResult, str]:
        """跑一遍规则链，并把「实体 + 规则倾向」拼成给模型的知识提示。

        报告里说的「知识提示」就是这段：模型看到的不是一句裸文本，而是已经过词典和
        图谱对齐的实体列表，以及模板链的判定倾向。模型负责在提示之上做最终裁决。
        """
        result = self.recognize(message)
        entities = self.dictionary.link(message)
        hints: list[str] = []
        for entity in entities[:6]:
            token = f"{entity.value}({entity.type})"
            if token not in hints:
                hints.append(token)
        if result.intent is not IntentAction.CLARIFY:
            hints.append(f"模板倾向={result.intent.value}")
        return result, "｜".join(hints)

    def recognize_batch(
        self, messages: list[str], chunk: int = 12, max_calls: int = 40
    ) -> tuple[list[RecognitionResult], dict[str, Any]]:
        """批量识别：规则链先跑，剩余样本合并成少数几次模型请求。

        这里必须用 ``recognize_many_offline``：如果走 ``recognize``，规则链判成 CLARIFY
        的样本会先各自发一次单条请求，144 条评测集能烧掉 30+ 次额度，批量就没意义了。
        """
        results = self.recognize_many_offline(messages)
        stats: dict[str, Any] = {"requests": 0, "hinted": 0, "covered": 0}
        if self.llm is None or not self.llm.available:
            return results, stats

        pending: list[int] = [
            index for index, result in enumerate(results)
            if result.source != "LLM" and result.confidence < RULE_TRUST_THRESHOLD
        ]
        if not pending:
            return results, stats
        budget = max(1, max_calls) * max(1, chunk)
        pending = pending[:budget]

        payloads: list[str] = []
        for index in pending:
            result = results[index]
            entities = self.dictionary.link(messages[index])
            hints: list[str] = []
            for entity in entities[:6]:
                token = f"{entity.value}({entity.type})"
                if token not in hints:
                    hints.append(token)
            if result.intent is not IntentAction.CLARIFY:
                hints.append(f"模板倾向={result.intent.value}")
            hint_text = "｜".join(hints) or "无"
            payloads.append(f"{messages[index]}｜[提示] {hint_text}")

        mapping = self.llm.classify_batch(payloads, chunk=chunk)
        for payload, index in zip(payloads, pending):
            item = mapping.get(payload)
            if not item:
                continue
            intent = _coerce_intent(str(item.get("intent", "")))
            if intent is None:
                continue
            results[index] = RecognitionResult(
                intent=intent,
                confidence=0.9,
                source="LLM",
                slots=results[index].slots,
                cql=None,
                candidates=results[index].candidates,
                latency_ms=results[index].latency_ms,
            )
            stats["covered"] += 1
        stats["requests"] = self.llm.calls
        stats["hinted"] = len(pending)
        for result in results:
            if result.cql is None:
                result.cql = self.cql.build(result.intent.value, result.slots)
        return results, stats

    # ------------------------------------------------------------------ 评测
    def recognize_many_offline(self, messages: Iterable[str]) -> list[RecognitionResult]:
        """只跑规则链，不发任何请求。评测基线用这个，零云端消耗。"""
        saved, self.llm = self.llm, None
        try:
            return [self.recognize(message) for message in messages]
        finally:
            self.llm = saved


_STRIP = re.compile(r"^[\s\"'`]+|[\s\"'`]+$")


def parse_dataset_line(line: str) -> tuple[str, str]:
    text, _, label = line.partition("\t")
    return _STRIP.sub("", text), _STRIP.sub("", label)
