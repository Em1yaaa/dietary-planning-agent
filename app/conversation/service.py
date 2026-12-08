from __future__ import annotations

import copy
import logging
import math
import os
import re
import threading
import time
from dataclasses import replace

# 每个线程当前这轮的话术模式：model=同步生成 / defer=交给外层流式生成
REPLY_MODE = threading.local()

# 流式过程中的轻量进度：让用户看到在做事情，而不是干等
PROGRESS = threading.local()


def _progress(label):
    cb = getattr(PROGRESS, 'cb', None)
    if cb is not None:
        try:
            cb(label)
        except Exception:
            pass

from itertools import combinations
from typing import Any

from app.conversation import ConversationState, ConversationStore, MinimalChangePlanner
from app.conversation.constraint_reducer import ConstraintReducer
from app.conversation.dish_groups import recipe_matches_dish_group
from app.conversation.intent import (
    ConstraintPatchModel,
    ConversationIntent,
    ConversationIntentParser,
    IntentAction,
    TargetScope,
    normalize_dish_type,
    normalize_ingredient,
    normalize_meal_type,
    normalize_style,
    normalize_sweetness,
)
from app.conversation.interpreter import TurnFrameInterpreter
from app.conversation.menu_diff import calculate_menu_edit_distance
from app.conversation.models import (
    ConstraintKind,
    ConstraintRecord,
    ConversationTraceRecord,
    StateDelta,
    TurnFrame,
    constraint_int_value,
)
from app.conversation.nutrition import QualitativeNutritionEvaluator, is_primary_staple
from app.conversation.taste import QUESTION as TASTE_QUESTION, evidence as taste_evidence, matches as matches_taste, only_taste_request, taste_request
from app.nutrition import (NutritionCalculator, diners, general_meal_request, meal_from_query,
                           plan_nutrition_for, wants_nutrition_planning)
from app.nutrition.ingredients import has_complete_batch
from app.conversation.ontology import FoodCategoryOntology, count_target_matches
from app.conversation.patch import ConversationStatePatcher
from app.conversation.response_formatter import ConversationResponseFormatter
from app.conversation.trace import ConversationTraceStore
from app.conversation.style_evidence import STYLE_LABELS, preferred_cuisine, simple_preparation, temperature
from app.conversation.validation import CurrentMenuValidator, FinalConstraintValidator
from app.core import AllergenValidator, Recipe, RecipeRepository
from app.llm import LLMParseResult, LLMProvider, LLMRequiredError, LocalRuleFallbackProvider
from app.optimization import SharedIngredientOptimizer
from app.planner.composer import MenuComposer, _main_family
from app.planner.dish_profile import COURSE_LABELS, DishProfileBook
from app.planner.structure import (
    DINNER_FORBIDDEN_COURSES,
    build_slots,
    dish_target,
    fit_slots,
    grow_slots,
)
from app.recommendation import RecommendationEligibilityPolicy

logger = logging.getLogger(__name__)

# 只有用户明确说出这些词，对应的"早餐形态"才允许出现在午晚餐。
REQUESTED_FORM_WORDS: dict[str, tuple[str, ...]] = {
    "BUN": ("包子", "馒头", "花卷", "烧麦", "烧卖", "窝头", "发糕", "菜馍", "豆包", "肉包"),
    "PORRIDGE": ("粥", "米糊"),
    "PASTRY": ("蛋糕", "饼干", "蛋挞", "马卡龙", "甜点", "点心", "慕斯", "布丁", "提拉米苏"),
    "BREAD": ("面包", "吐司", "欧包", "三明治"),
    "FLATBREAD": ("饼", "春卷", "煎饼", "手抓饼"),
    "DESSERT": ("甜品", "汤圆", "糖水", "甜汤", "甜品"),
    "BEVERAGE": ("喝点", "来杯", "饮料", "果汁", "豆浆", "奶茶", "咖啡", "奶昔"),
}

# 这些词是"点名要某种菜品形态"，不是食材名。
FORM_REQUEST_COURSES: dict[str, tuple[str, ...]] = {
    "PORRIDGE": ("白粥", "稀饭", "粥", "米糊"),
    "BUN": ("包子", "馒头", "花卷", "窝头"),
    "DUMPLING": ("饺子", "馄饨", "云吞"),
    "NOODLE": ("面条", "拌面", "汤面", "炒面"),
    "RICE": ("米饭", "炒饭", "盖饭", "饭团"),
    "BREAD": ("面包", "吐司"),
}


class ConversationAgentService:
    prefer_measurable_courses = False

    def __init__(self, repository: RecipeRepository, recommender: Any,
                 store: ConversationStore, semantic_provider: LLMProvider | None = None,
                 require_llm: bool = False, generate_model_reply: bool = True) -> None:
        self.repository, self.recommender, self.store = repository, recommender, store
        self.ontology = FoodCategoryOntology(repository.recipes)
        self.parser = ConversationIntentParser(self.ontology)
        self.patcher, self.planner = ConversationStatePatcher(), MinimalChangePlanner()
        self.interpreter = TurnFrameInterpreter(self.ontology)
        self.reducer = ConstraintReducer(self.ontology)
        self.current_validator = CurrentMenuValidator(recommender, self.ontology)
        self.final_validator = FinalConstraintValidator(self.current_validator)
        self.qualitative_nutrition = QualitativeNutritionEvaluator()
        self.response_formatter = ConversationResponseFormatter()
        self.semantic_provider = semantic_provider or LocalRuleFallbackProvider()
        self.require_llm = require_llm
        self.generate_model_reply = generate_model_reply
        self.trace_store = ConversationTraceStore()
        self.book = DishProfileBook.from_repository(repository)
        self.composer = MenuComposer(self.book)
        self._idempotency: dict[tuple[str, str], dict[str, Any]] = {}
        self._idempotency_lock = threading.RLock()
        self._langdiet: Any | None = None
        self._langdiet_lock = threading.Lock()

    def turn(self, conversation_id: str, profile: dict[str, Any], message: str, dish_count: int | None = None,
             client_message_id: str | None = None,
             remove_constraint_id: str | None = None,
             intent_override: "ConversationIntent | None" = None,
             recent_recipe_counts: dict[str, int] | None = None) -> dict[str, Any]:
        turn_started = time.perf_counter()
        if recent_recipe_counts:
            profile = {**profile, "_recent_recipe_counts": dict(recent_recipe_counts)}
        # The raw sentence decides whether a breakfast form like 包子 is legitimately requested.
        self._current_message = message or ""
        cache_key = (conversation_id, client_message_id) if client_message_id else None
        if cache_key:
            with self._idempotency_lock:
                cached = self._idempotency.get(cache_key)
            if cached is not None:
                return copy.deepcopy(cached)
        committed_state = self.store.get(conversation_id)
        state = copy.deepcopy(committed_state)
        state_checkpoint = copy.deepcopy(committed_state)
        family_mode = profile.get("_planning_mode") == "HOUSEHOLD_SHARED_MEAL"
        if family_mode and state.people_count is None:
            state.people_count = max(1, min(30, int(profile.get("participant_count", 1))))
        if family_mode and not state.participant_contexts and profile.get("participant_contexts"):
            state.participant_contexts = copy.deepcopy(list(profile.get("participant_contexts", [])))
        state.profile_context = {key: profile[key] for key in ("id", "过敏食材", "特殊人群", "健康需求", "体检指标", "口味偏好")
                                 if profile.get(key) is not None}
        state_before = state_checkpoint.dump()
        old_ids = list(state.current_menu)
        old_menu = self._recipes(old_ids)
        # LangChain 编排层可以先行给出意图（含规则/模型路由与升级统计）。
        # 传入 override 时跳过本层解析，但**保留** LangDiet 仲裁——它只在
        # 本地规则判成 CLARIFY 时介入，是独立的一道兜底，不能因为换了编排就丢掉。
        intent = intent_override if intent_override is not None else self.parser.parse(
            message, old_menu, bool(old_ids))
        intent = self._arbitrate_with_langdiet(intent, message, old_menu, bool(old_ids))
        semantic_analysis: dict[str, Any] | None = None
        semantic_metrics: dict[str, float | None] = {"llm_ttft_ms": None, "llm_total_ms": 0.0}
        semantic_error: str | None = None
        if self.require_llm and isinstance(self.semantic_provider, LocalRuleFallbackProvider):
            raise LLMRequiredError("智能对话需要调用已配置的模型，请检查后端的模型和密钥配置。")
        # 规则已经明确命中的常见句式（人数/菜数/时长/要汤/忌口/辣度），直接跳过模型解析：
        # 这些字段规则本来就确定，模型只是重复劳动，白花 0.6~1.5s。
        _simple = bool(re.search(r"\d+\s*个?人|\d+\s*道菜|\d+\s*分钟|半个?小时|要个?汤|不要汤|不喝汤|"
                                 r"不吃|过敏|不辣|不要辣|清淡", message or "")) \
            and not re.search(r"换|改|撤回|重新|再来|加一|减一|矛盾|还是|或者", message or "")
        skip_llm_parse = os.getenv("V4_FAST_PARSE", "1").strip() != "0" and _simple
        if not isinstance(self.semantic_provider, LocalRuleFallbackProvider) and not skip_llm_parse:
            try:
                parsed, semantic_metrics = self.semantic_provider.parse_turn(
                    message, self._semantic_context(state, profile, old_menu)
                )
                semantic_analysis = parsed.model_dump()
                intent = self._merge_semantic_intent(intent, parsed, old_menu, bool(old_ids), message)
            except Exception as exc:
                if self.require_llm:
                    raise LLMRequiredError(
                        f"本轮模型调用未成功，未使用本地模板替代，当前菜单已保留。"
                        f"请稍后重试；若持续出现，再检查 API Key、模型和网络配置：{exc}"
                    ) from exc
                semantic_error = type(exc).__name__
                logger.warning("semantic parser failed; fallback=RULE", exc_info=True)
        intent = self._resolve_taste_request(intent, message, state, old_menu)
        frame = self.interpreter.interpret(message, intent, state, old_menu)
        if intent.taste_adjustments and not intent.needs_clarification:
            if frame.ambiguities:
                intent = intent.model_copy(update={"action": IntentAction.CLARIFY, "needs_clarification": True,
                                                   "clarification_question": "想调哪一道菜的口味？可以说菜名或第几道。"})
            else:
                frame.menu_mutation_allowed = True
        turn_id = state.turn_sequence + 1
        state.turn_sequence = turn_id
        focused = next((target.recipe_id for target in frame.targets if target.recipe_id), None)
        if focused:
            state.last_focus = focused
            state.last_mentioned_recipe = focused
        state_delta = StateDelta(reset_mode=frame.reset_mode)

        # ① 用户点名要"过敏/忌口"里的东西：直接拒绝并冻结菜单，绝不偷偷换菜
        _blocked = self._blocked_request(message, profile)
        if _blocked:
            _noun, _allergen = _blocked
            intent = intent.model_copy(update={
                "action": IntentAction.CLARIFY,
                "needs_clarification": True,
                "clarification_question": (
                    "没法加「%s」——你的档案里标注了对「%s」过敏，这是安全红线，菜单保持不动。"
                    "想补蛋白或换个口味，我可以按不碰「%s」的前提帮你挑。" % (_noun, _allergen, _allergen)
                ),
            })

        # ② "全换成辣的/整桌都要辣"：这是重配整桌，不是换一道
        if re.search(r"(?:全|都|整桌|全部).{0,6}换成.{0,6}辣|全都?要辣|整桌.{0,4}辣", message or ""):
            intent = intent.model_copy(update={"action": IntentAction.REPLAN_ALL})

        batch_targets: list[str] = []
        _batch_n = self._parse_replace_count(message, len(old_menu))
        if _batch_n and old_menu:
            if _batch_n >= len(old_menu) and len(old_menu) >= 2:
                intent = intent.model_copy(update={"action": IntentAction.REPLAN_ALL})
            elif _batch_n > 1:
                batch_targets = self._pick_batch_targets(old_menu, _batch_n)
                if batch_targets:
                    # "换三道"不该被当成"你想换哪三道"来追问——数量已经明确，直接批量换
                    intent = intent.model_copy(update={
                        "needs_clarification": False,
                        "clarification_question": None,
                        "action": IntentAction.REPLACE_MATCHING_DISHES,
                        "replace_count": len(batch_targets),
                    })
        single_swap = bool(old_menu) and not batch_targets and (
            intent.action == IntentAction.REPLACE_ONE or
            (intent.action == IntentAction.REPLACE_SPECIFIC_DISH and (intent.replace_count or 1) == 1)
        )
        single_target = None
        ambiguous_swap = False
        missing_named: str | None = None
        if single_swap:
            targets = {target.recipe_id for target in frame.targets if target.recipe_id in old_ids}
            targets = targets or self._intent_targets(intent, old_menu)
            if not targets:
                # 用户原话里点名的菜，优先作为唯一目标（比模糊匹配可靠）
                named_in_menu = {r.recipe_id for r in old_menu if r.name and r.name in message}
                if named_in_menu:
                    targets = named_in_menu
            if not targets:
                # 点名了一道菜谱库里有、但当前菜单没有的菜：不能随便拿一道顶上
                catalog_named = [r.name for r in self.repository.recipes if r.name and r.name in message]
                if catalog_named:
                    missing_named = catalog_named[0]
            if len(targets) == 1:
                single_target = targets.pop()
            elif not targets and intent.action == IntentAction.REPLACE_ONE and not missing_named:
                single_target = self._replacement_slot(old_menu, intent, state)
            else:
                ambiguous_swap = True
        if ambiguous_swap or missing_named or (frame.requires_confirmation and not frame.menu_mutation_allowed):
            if missing_named:
                present = "、".join(r.name for r in old_menu[:6]) or "（空）"
                question = f"菜单里没有「{missing_named}」这道菜。当前菜单是：{present}。你想换其中哪一道？"
            else:
                question = "你想换菜单里的哪一道？可以告诉我菜名或第几道。"
            intent = intent.model_copy(update={
                "action": IntentAction.CLARIFY,
                "needs_clarification": True,
                "clarification_question": question,
            })
        if intent.needs_clarification:
            if not old_menu and intent.action == IntentAction.INITIAL_PLAN:
                explicit_styles = self.parser.semantic.resolve(message)
                confirmed = [c for c in frame.constraints
                             if c.target_type.value == "STYLE" and c.target in explicit_styles]
                if confirmed:
                    state_delta = self.reducer.apply(state, frame.model_copy(update={"constraints": confirmed}), turn_id)
            response = self._response(conversation_id, profile, message, state, intent, old_ids, old_ids, None, state_before)
            response["reason_codes"] = ["CLARIFICATION_REQUIRED"]
            response["commit_status"] = "COMMITTED_NO_MENU_CHANGE"
            return self._finish_turn(response, state, profile, message, semantic_analysis, semantic_metrics,
                                     semantic_error, state_checkpoint, turn_started, frame, state_delta,
                                     client_message_id)

        if not frame.menu_mutation_allowed or intent.action in {
            IntentAction.ASK_ABOUT_DISH,
            IntentAction.ASK_ABOUT_MENU,
            IntentAction.QUERY_PLAN,
            IntentAction.CONFIRM,
            IntentAction.GENERAL_CHAT,
        }:
            response = self._response(
                conversation_id, profile, message, state, intent, old_ids, old_ids, None, state_before
            )
            response["reason_codes"] = ["NO_MUTATION_QUERY"]
            response["commit_status"] = "COMMITTED_NO_MENU_CHANGE"
            return self._finish_turn(
                response, state, profile, message, semantic_analysis, semantic_metrics,
                semantic_error, state_checkpoint, turn_started, frame, state_delta,
                client_message_id,
            )

        if intent.action in {IntentAction.UNDO, IntentAction.ROLLBACK}:
            restored = state.rollback() or old_ids
            response = self._response(conversation_id, profile, message, state, intent, old_ids, restored, None, state_before)
            response["reason_codes"] = ["ROLLBACK"]
            response["commit_status"] = "COMMITTED"
            return self._finish_turn(response, state, profile, message, semantic_analysis, semantic_metrics,
                                     semantic_error, state_checkpoint, turn_started, frame, state_delta,
                                     client_message_id)

        previous_blueprint = dict(state.menu_blueprint or {})
        patch = self.patcher.apply(state, intent, turn_id)
        state_delta = self.reducer.apply(
            state, frame, turn_id, remove_constraint_id=remove_constraint_id, current_menu=old_menu,
        )
        reduced = {t for t, direction in intent.taste_adjustments.items() if direction < 0}
        if reduced:
            self.reducer.relax_tastes(state, reduced, state_delta)
        # 撤销一致性：用户明说"不要清淡了/别太清淡"，风格约束必须真的失效，
        # 而不是只加一道辣菜把原约束留在 active_constraints 里（说的和做的不一致）。
        # 用户主动要辣 = 撤销"清淡"（两者本来就冲突），但保留"家常"等其他风格
        _wants_spicy = bool(re.search(r"想吃辣|来点辣|要辣|换成辣|重辣|加辣|微辣", message or "")) \
            or bool({"辣", "麻辣", "香辣"} & set(intent.include_tastes or []))
        if _wants_spicy and state.style_preferences & {"LIGHT", "LIGHT_FRESH"}:
            state.style_preferences -= {"LIGHT", "LIGHT_FRESH"}
            self.reducer._deactivate(
                state,
                lambda rec: rec.target_type.value == "STYLE" and str(rec.target) in {"LIGHT", "LIGHT_FRESH"},
                state_delta,
            )
        _revoke_light = bool(re.search(r"(?:不要|不用|别|取消|不再)(?:那么|太)?清淡", message or ""))
        _revoke_rich = bool(re.search(r"(?:不要|不用|别|取消|不再)(?:那么|太)?(?:重口|重味|油腻)", message or ""))
        if _revoke_light or _revoke_rich:
            _styles = set()
            if _revoke_light:
                _styles |= {"LIGHT", "LIGHT_FRESH"}
            if _revoke_rich:
                _styles |= {"RICH"}
            state.style_preferences -= _styles
            self.reducer._deactivate(
                state,
                lambda rec: rec.target_type.value == "STYLE" and str(rec.target) in _styles,
                state_delta,
            )
        if intent.action == IntentAction.REMOVE_CONSTRAINT:
            for event in reversed(state.events):
                if event.get("active") and any(term in str(event.get("message", "")) for term in ("不辣", "别做辣", "不吃", "不要")):
                    event["active"] = False
                    break
        if intent.meal_type:
            state.meal_type = intent.meal_type
        previous_people = state.people_count
        if intent.people_count is not None:
            state.people_count = max(1, min(10, intent.people_count))
        people = state.people_count or 1
        # 「不要汤 / 不喝汤 / 别做汤」：压掉模板里的汤位
        state.no_soup = bool(re.search(r"(?:不要|不用|不喝|别做|别上|去掉|不加|免了?)(?:个|碗|道)?(?:汤|汤羹)", message or ""))
        # 「半小时 / 30分钟」通常是整餐限时；只有明说"每道菜"才算单菜限时
        if intent.max_dish_time_minutes and not intent.max_total_time_minutes and "每道" not in (message or ""):
            state.max_dish_time_minutes = None
            state.max_total_time_minutes = int(intent.max_dish_time_minutes)
        # 菜数由人数和餐次决定：一个人也荤素汤齐全，人多按比例加。
        structured_target = dish_target(people, state.meal_type)
        previous_count = state.dish_count
        # 只有人数真的变了才重算菜数。"第二道换成鱼"这类局部要求，
        # 哪怕语义层顺手带了个 people=1，也不能把两个人的两道菜变成四道。
        people_changed = (people != (previous_people or 1))
        if intent.dish_count:
            state.dish_count = intent.dish_count
        elif old_ids and previous_count and not people_changed:
            # 用户上一轮已经定下的菜数，不能因为追问一句"第二道换成鱼"就翻倍。
            state.dish_count = previous_count
        elif dish_count:
            state.dish_count = max(2, min(12, int(dish_count)))
        else:
            state.dish_count = max(2, structured_target)
        if state.dish_count > 12:
            state.dish_count = 12
        if people >= 5 and not intent.dish_count:
            # 五六个人就是一桌席面，不是"一个人四道菜"的放大版。无论这个菜数是
            # 上一轮留下的还是接口默认的，都要按"人数 + 1"撑起来，
            # 否则六个人端三道菜上来，人数改了等于没改。
            state.dish_count = max(state.dish_count, min(12, people + 1))
        # “四道菜一个汤”里的 4 是菜数，汤要另算；按蓝图总数校正。
        blueprint_total = sum(int(value) for value in (state.menu_blueprint or {}).values())
        if blueprint_total:
            # 蓝图是"桌上必须有这些东西"，不是"把桌子缩小到这么多"：
            # 原来已经有两道菜，用户又说"再加一碗汤"，结果应该是 3 道。
            target = max(blueprint_total, len(old_menu))
            if old_ids:
                # 这一轮新点名的角色要额外占一个位子（"再加一碗汤"不是把现有的菜换掉）。
                grew = sum(int(value) for role, value in (state.menu_blueprint or {}).items()
                           if role not in previous_blueprint)
                target = max(target, (previous_count or len(old_menu)) + grew)
            state.dish_count = min(12, max(2, target))
        if single_target:
            state.dish_count = len(old_ids)
        if family_mode:
            profile["participant_count"] = state.people_count or int(profile.get("participant_count", 1))
        state = self._fold_dish_form_requests(state)
        query = self._effective_query(state, message)
        # 候选池 8 倍 → 6 倍：组菜只需要少量候选，池子越大排序越慢（实测省 0.3~0.5s）
        _progress('理解需求完成')
        pool_result = self.recommender.recommend(profile, query, dish_count=max(24, state.dish_count * 6))
        _progress('已检索 %d 道候选' % len(pool_result.get('menu') or []))
        candidate_ids = [x["recipe_id"] for x in pool_result["menu"]]
        # 兜底池：全库补齐候选。但必须先把过敏/忌口/时间不符的菜摘掉，
        # 否则兜底池会把已经过滤掉的菜又放回来（曾导致"对牛奶过敏仍上芝士菜"）。
        from app.core import AllergenValidator as _AV
        _hard_allergens = list(profile.get("过敏食材") or [])
        for _m in re.finditer(r"(?:我对|对|我吃|吃了)?([\u4e00-\u9fa5]{1,6}?)(?:会)?过敏", message or ""):
            _name = re.sub(r"^(?:我|对|吃|了|会|就|一|是)+", "", _m.group(1) or "")
            if _name and _name not in _hard_allergens:
                _hard_allergens.append(_name)
        _time_cap = state.max_total_time_minutes
        _slot_n = max(1, int(state.dish_count or 1))
        _dish_cap = (_time_cap - (_slot_n - 1) * 3) if _time_cap else None
        _seen = set(candidate_ids)
        _fallback_cap = 1200          # 兜底池别把 2000 道全塞进来，校验成本随池子线性上涨
        for _r in self.repository.recipes:
            if len(candidate_ids) >= _fallback_cap:
                break
            if _r.recipe_id in _seen:
                continue
            if _hard_allergens and _AV.validate(_r, _hard_allergens):
                continue
            if _dish_cap and _dish_cap > 0 and _r.estimated_cooking_time > _dish_cap:
                continue
            candidate_ids.append(_r.recipe_id)
        validation_state = state
        if single_target and "LOW_COMPLEXITY" in state.style_preferences and "LOW_COMPLEXITY" not in intent.style_preferences:
            # 局部替换只给新菜排序。以前保留的菜可能不符合今天的简单做法判定。
            # 显式时间上限、忌口及成员约束仍参与整桌校验。
            validation_state = replace(state, style_preferences=state.style_preferences - {"LOW_COMPLEXITY"})
        all_candidate_ids = candidate_ids
        # 风格约束要真的参与选菜，而不是事后在话术里道歉：
        # "家常菜"这类强风格先收窄候选池（池子太小再放开，避免无菜可出）。
        _strong_styles = {x for x in state.style_preferences
                          if x in {"HOME_STYLE", "LIGHT", "LOW_COMPLEXITY", "FAT_LOSS", "PRESENTABLE"}}
        if _strong_styles:
            _styled = []
            for _rid in candidate_ids:
                _rec = self.repository.get(_rid)
                if _rec is not None and all(self.current_validator.supports_style(_rec, _st) for _st in _strong_styles):
                    _styled.append(_rid)
            if len(_styled) >= max(12, (state.dish_count or 3) * 4):
                candidate_ids = _styled
            all_candidate_ids = candidate_ids
        candidate_ids = self._rank_candidates(candidate_ids, intent, state, profile)
        menu_validation = self.current_validator.validate(old_menu, profile, state)
        if intent.taste_adjustments and old_menu:
            target_ids = self._taste_slots(message, old_menu, state)
            if target_ids is None and (state_checkpoint.pending_clarification or {}).get("kind") == "taste_direction":
                target_ids = self._taste_slots(state_checkpoint.pending_clarification.get("request", ""), old_menu, state)
            new_ids = self._adjust_taste(old_menu, candidate_ids, intent.taste_adjustments, validation_state, profile, target_ids)
        elif batch_targets:
            # 逐道替换：每换完一道就以新菜单为基准，保证"换 N 道"是 N 道不同位置
            _cur_ids = [r.recipe_id for r in old_menu]
            for _tid in batch_targets:
                _nxt = self._replace_one_in_place(
                    [self.repository.get(i) for i in _cur_ids if self.repository.get(i)],
                    _tid, candidate_ids, intent, validation_state, profile, message)
                if _nxt and set(_nxt) != set(_cur_ids):
                    _cur_ids = _nxt
            new_ids = _cur_ids
        elif single_target:
            new_ids = self._replace_one_in_place(old_menu, single_target, candidate_ids, intent, validation_state, profile, message)
            destination = re.search(r"(?:换成|换为|改成)([^，,。；;]+)", message)
            if (not new_ids and validation_state is not state and destination
                    and (intent.include_ingredients or self.ontology.detect_mentions(destination[1]))):
                alternatives = self._rank_candidates(all_candidate_ids, intent, validation_state, profile)
                new_ids = self._replace_one_in_place(old_menu, single_target, alternatives, intent, validation_state, profile, message)
        else:
            plan_from = old_menu
            invalid = list(menu_validation.invalid_recipe_ids)
            cuisine = preferred_cuisine(state.style_preferences)
            if (old_menu and cuisine in intent.style_preferences and not intent.target_recipe_names
                    and not intent.desired_dish_types and not intent.menu_blueprint
                    and not re.search(r"(?:加|来|换)(?:一|1)道", message)):
                mismatched = [r.recipe_id for r in old_menu if not self.current_validator.supports_style(r, cuisine)]
                invalid.extend(mismatched)
                if len(mismatched) == len(old_menu):
                    plan_from = []
            new_ids = self._plan_menu(plan_from, candidate_ids, intent, state, profile, invalid,
                                      prefer_more_reuse=bool(re.search(r"大部分|多数|尽量|最好", message)))
        _progress('组菜完成')
        if new_ids and not old_ids and plan_nutrition_for(message, state.meal_type):
            people = diners(profile, state.people_count or int(profile.get("participant_count") or 1),
                            state.participant_contexts)
            nutrition_focus = wants_nutrition_planning(message)
            wide_pool = self.prefer_measurable_courses or nutrition_focus or general_meal_request(message)
            nutrition_pool = candidate_ids if wide_pool else candidate_ids[:60]
            protected_styles = state.style_preferences - ({"BALANCED", "HOME_STYLE"} if nutrition_focus else set())
            keep_variety = (self.prefer_measurable_courses and not nutrition_focus
                            and "SHARED_INGREDIENTS" not in state.style_preferences)
            def compatible(old, new):
                if self.book.of(old).course != self.book.of(new).course:
                    return False
                return not self.prefer_measurable_courses or all(
                    not self.current_validator.supports_style(old, style) or self.current_validator.supports_style(new, style)
                    for style in protected_styles)

            refined = NutritionCalculator().refine_initial(
                self._recipes(new_ids), self._recipes(nutrition_pool), people, state.meal_type,
                compatible,
                lambda trial: self.final_validator.validate(trial, profile, validation_state)["all_passed"],
                keep_variety=keep_variety)
            if self.prefer_measurable_courses or nutrition_focus or all(map(has_complete_batch, refined)):
                new_ids = [r.recipe_id for r in refined]
        final_validation = self.final_validator.validate(self._recipes(new_ids), profile, validation_state)
        if new_ids and not single_swap and not intent.taste_adjustments and not final_validation["desired_tastes_passed"]:
            missing = {t: 1 for t, dishes in final_validation["taste_matches"].items() if not dishes}
            repaired = self._adjust_taste(self._recipes(new_ids), candidate_ids, missing, validation_state,
                                          profile, (set(new_ids) - set(old_ids)) or None)
            if repaired:
                new_ids = repaired
                final_validation = self.final_validator.validate(self._recipes(new_ids), profile, validation_state)
        if ((single_swap or intent.taste_adjustments) and not new_ids) or not self._hard_commit_passed(final_validation):
            rollback_state = copy.deepcopy(state_checkpoint)
            rollback_state.turn_sequence = turn_id
            rollback_state.events.append({
                "turn_id": turn_id,
                "message": message,
                "intent": intent.action.value,
                "active": False,
                "rolled_back": True,
                "constraint_patch": {"added": {}, "removed": {}},
            })
            question = "现有真实菜谱暂时无法在不违反安全和数量要求的前提下完成调整，请换一种要求。"
            if final_validation["member_constraints"]["split_tastes"]:
                reasons = "、".join(final_validation["failure_reasons"])
                question = f"这次没找到能同时满足要求的搭配，卡在{reasons}。这桌菜先保留，你愿意放宽哪项要求？"
            if intent.taste_adjustments:
                tastes = "、".join(intent.taste_adjustments)
                question = f"按现有菜谱，没找到既能按要求调整{tastes}味、又能保留其他要求的同类菜。可以改动哪道菜，或换个口味方向？"
                if old_menu:
                    scoped = [r for r in old_menu if target_ids is None or r.recipe_id in target_ids]
                    absent = [t for t, direction in intent.taste_adjustments.items() if direction < 0 and scoped
                              and not any(taste_evidence(r, t)[0] for r in scoped)]
                    if absent:
                        question = f"菜单先保留。指定范围的菜谱里没有找到明显的{'、'.join(absent)}味依据。哪一道吃起来偏重？我可以单独帮你换。"
            rollback_intent = intent.model_copy(update={
                "action": IntentAction.CLARIFY if intent.taste_adjustments else intent.action,
                "needs_clarification": True,
                "clarification_question": (
                    "保留其他菜时，暂时找不到符合当前要求的替代菜。这桌菜已保留，你想放宽哪项要求？"
                    if single_swap and not intent.taste_adjustments else question
                ),
            })
            response = self._response(
                conversation_id, profile, message, rollback_state, rollback_intent,
                old_ids, old_ids, pool_result, state_before, menu_validation.model_dump(mode="json"),
            )
            response["commit_status"] = "ROLLED_BACK"
            return self._finish_turn(
                response, rollback_state, profile, message, semantic_analysis, semantic_metrics,
                semantic_error, state_checkpoint, turn_started, frame, state_delta, client_message_id,
                violations=final_validation.get("dish_results", []),
            )
        edit_distance = calculate_menu_edit_distance(
            old_ids, new_ids, 1 if single_swap else self._minimal_required_edits(old_menu, state),
            self._reason_codes(intent, old_menu, state),
        )
        delta = edit_distance.model_dump(mode="json")
        if intent.taste_adjustments:
            axes = set(intent.taste_adjustments)
            delta["taste_change"] = {
                "axes": sorted(axes), "previous": sorted(axes & state_checkpoint.desired_tastes),
                "added": [r.constraint_id for r in state_delta.added
                          if r.target_type.value == "TASTE" and r.target in axes and r.type.value == "INCLUDE"],
                "removed": [r.model_dump(mode="json") for r in state_delta.deactivated
                            if r.target_type.value == "TASTE" and r.target in axes and r.type.value == "INCLUDE"],
            }
        state.save_version(new_ids, reason=intent.action.value, delta=delta)
        if edit_distance.added and edit_distance.removed:
            state.last_replaced_recipe = edit_distance.added[-1]
        if single_swap or intent.taste_adjustments:
            state.last_focus = state.last_mentioned_recipe = state.last_replaced_recipe
        state.last_action = intent.action.value
        state.events.append({"turn_id": turn_id, "message": message, "intent": intent.action.value,
                             "active": True, "constraint_patch": {"added": patch.added, "removed": patch.removed}})
        state.previous_intents.append(intent.action.value)
        logger.info("conversation=%s message=%r intent=%s confidence=%.2f patch=%s old=%s keep=%s remove=%s add=%s new=%s",
                    conversation_id, message, intent.action.value, intent.confidence, patch, old_ids,
                    edit_distance.kept, edit_distance.removed, edit_distance.added, new_ids)
        response = self._response(conversation_id, profile, message, state, intent, old_ids, new_ids, pool_result, state_before,
                                  menu_validation.model_dump(mode="json"), final_validation)
        if single_target and validation_state is not state:
            for dish in self._recipes(edit_distance.added):
                if not simple_preparation(dish):
                    response["assistant_message"] += f"这道{dish.name}的做法较费时，预计约 {dish.estimated_cooking_time} 分钟。"
        response["menu_edit_distance"] = edit_distance.model_dump(mode="json")
        response["reason_codes"] = edit_distance.reason_codes
        response["commit_status"] = "COMMITTED"
        return self._finish_turn(response, state, profile, message, semantic_analysis, semantic_metrics,
                                 semantic_error, state_checkpoint, turn_started, frame, state_delta,
                                 client_message_id, violations=menu_validation.model_dump(mode="json").get("dish_results", []))

    def _resolve_taste_request(self, intent: ConversationIntent, message: str, state: ConversationState,
                               menu: list[Recipe]) -> ConversationIntent:
        if re.search(r"撤销|撤回|回退|回到|取消.{0,8}(?:限制|要求)", message):
            return intent
        awaiting = (state.pending_clarification or {}).get("kind") == "taste_direction"
        changes, vague = taste_request(message, awaiting)
        if not menu:
            if changes and not intent.needs_clarification:
                intent = intent.model_copy(deep=True)
                intent.include_tastes = list(dict.fromkeys(intent.include_tastes + [t for t, d in changes.items() if d > 0]))
            return intent
        if not changes and not vague:
            if awaiting:
                state.pending_clarification = None
            return intent
        # Factual questions about the existing dish do not request a change.
        if re.search(r"(?:辣不辣|甜不甜|为什么|是不是|会不会|哪(?:一?道|个)|哪个更)", message) or (
                re.search(r"吗[？?。]?$", message) and not re.search("可以|能否|能不能|能让|能做|能换", message)):
            named = [r.name for r in menu if r.name in message]
            return intent.model_copy(update={"action": IntentAction.ASK_ABOUT_DISH if named else IntentAction.ASK_ABOUT_MENU,
                                             "target_recipe_names": named, "needs_clarification": False})
        intent = intent.model_copy(deep=True)
        if vague:
            state.pending_clarification = {"kind": "taste_direction", "request": message}
            intent.action = IntentAction.CLARIFY
            intent.needs_clarification = True
            intent.clarification_question = TASTE_QUESTION
            return intent
        if only_taste_request(message):
            # A standalone taste adjustment cannot change diners, time limits, dish count or a past swap target.
            intent = ConversationIntent(action=IntentAction.UPDATE_CONSTRAINT, target_scope=TargetScope.MENU)
        pending = state.pending_clarification or {}
        if awaiting:
            prior = self.parser.parse(pending.get("request", ""), menu, True)
            for field in ("exclude_ingredients", "exclude_categories", "exclude_tastes", "health_goals"):
                setattr(intent, field, list(dict.fromkeys(getattr(prior, field) + getattr(intent, field))))
            for field in ("max_dish_time_minutes", "max_total_time_minutes", "sweetness_level"):
                if getattr(intent, field) is None:
                    setattr(intent, field, getattr(prior, field))
        state.pending_clarification = None
        intent.taste_adjustments = changes
        conflicts = [t for t, direction in changes.items() if direction > 0 and
                     (t in state.excluded_tastes or (awaiting and t in prior.exclude_tastes)
                      or re.search(rf"(?:不吃|不能吃|不要|不放){t}", message))]
        if conflicts:
            if awaiting:
                state.pending_clarification = pending
            intent.action = IntentAction.CLARIFY
            intent.needs_clarification = True
            intent.clarification_question = f"之前要求避开{'、'.join(conflicts)}味。这次是要取消这项要求，还是只调整其中一位家人的菜？"
            return intent
        if changes.get("咸") == 1 and (
                "高血压" in (state.profile_context.get("特殊人群") or [])
                or {"低盐", "降压", "降血压"} & (state.health_goals | set(state.profile_context.get("健康需求") or []))):
            intent.action = IntentAction.CLARIFY
            intent.needs_clarification = True
            intent.clarification_question = "你有控盐要求。要保留这个要求，改选蒜香或酸香的菜吗？"
            return intent
        intent.needs_clarification = False
        intent.clarification_question = None
        # A short menu-level refinement does not inherit the previous swap target
        # from a model's interpretation of dialogue history.
        if not re.search(r"换|替|第.+道|这道|那道|刚才|刚换", message) and not any(r.name in message for r in menu):
            intent.target_recipe_names = []
            intent.target_recipe_ids = []
            intent.target_scope = TargetScope.MENU
            intent.action = IntentAction.UPDATE_CONSTRAINT
        elif intent.action not in {IntentAction.REPLACE_ONE, IntentAction.REPLACE_SPECIFIC_DISH}:
            intent.action = IntentAction.UPDATE_CONSTRAINT
        intent.exclude_tastes = [t for t in intent.exclude_tastes if t not in changes]
        intent.include_tastes = list(dict.fromkeys(
            [t for t in intent.include_tastes if t not in changes] + [t for t, d in changes.items() if d > 0]))
        intent.patches = [p for p in intent.patches if p.type != "TASTE" or str(p.value) not in changes]
        return intent

    def _taste_slots(self, message: str, menu: list[Recipe], state: ConversationState) -> set[str] | None:
        selected, protected = set(), set()
        scoped = False
        for clause in re.split(r"[，,。；;]", message):
            keep = bool(re.search(r"不动|别动|不变|保留|别换|不要换", clause))
            refs = self.interpreter.references.resolve(clause, state, menu)
            ids = set(refs.recipe_ids)
            if not ids:
                role = next((role for word, role in (("主食", "STAPLE"), ("主菜", "MEAT_MAIN"),
                                                     ("素菜", "VEG_SIDE"), ("汤", "SOUP")) if word in clause), None)
                if role:
                    ids = {r.recipe_id for r in menu if self._swap_role(r) == role}
                    scoped |= not keep
            if keep:
                protected.update(ids)
            else:
                selected.update(ids)
        if selected or scoped:
            return selected - protected
        if protected:
            remaining = [r for r in menu if r.recipe_id not in protected]
            sides = {r.recipe_id for r in remaining if self._swap_role(r) in {"MEAT_MAIN", "VEG_SIDE"}}
            return sides or {r.recipe_id for r in remaining}
        return None

    def _adjust_taste(self, menu: list[Recipe], candidate_ids: list[str], changes: dict[str, int],
                      state: ConversationState, profile: dict[str, Any], target_ids: set[str] | None) -> list[str]:
        slots = [i for i, r in enumerate(menu) if target_ids is None or r.recipe_id in target_ids]
        roles = {i: self._swap_role(menu[i]) for i in slots}
        # Preserve the table's staple and soup when seasoning a regular main/side.
        if target_ids is None and any(roles[i] in {"MEAT_MAIN", "VEG_SIDE"} for i in slots):
            slots = [i for i in slots if roles[i] in {"MEAT_MAIN", "VEG_SIDE"}]
        names = {RecommendationEligibilityPolicy.normalized_name(r) for r in menu}
        rejected = set(state.rejected_recipe_ids)
        candidates = [r for r in self._recipes(candidate_ids) if r.recipe_id not in rejected
                      and RecommendationEligibilityPolicy.normalized_name(r) not in names]
        old_levels = {i: {t: taste_evidence(menu[i], t)[0] for t in changes} for i in slots}
        ranked = []
        for rank, recipe in enumerate(candidates):
            role = self._swap_role(recipe)
            levels = {t: taste_evidence(recipe, t)[0] for t in changes}
            for i in slots:
                if roles[i] != role:
                    continue
                gains = [(levels[t] - old_levels[i][t]) * direction for t, direction in changes.items()]
                if min(gains) <= 0:
                    continue
                # Ingredient/tag corroboration alone cannot prove one seasoned dish is stronger than another.
                if any({levels[t], old_levels[i][t]} == {1, 2} for t in changes):
                    continue
                # Prefer changing an already flavoured dish when intensifying it.
                # Prefer a characteristic flavour to a trace seasoning; explicit strong heat comes last.
                priority = (not any(old_levels[i].values()), any(levels[t] == 3 for t in changes),
                            -sum(gains), self.book.of(recipe).course != self.book.of(menu[i]).course,
                            rank, i)
                ranked.append((priority, i, recipe))
        old_styles = {s for s in state.style_preferences & STYLE_LABELS.keys()
                      if any(self.current_validator.supports_style(r, s) for r in menu)}
        for _, i, recipe in sorted(ranked, key=lambda row: row[0]):
            trial = menu[:i] + [recipe] + menu[i + 1:]
            check = self.final_validator.validate(trial, profile, state)
            if check["all_passed"] and all(check["style_checks"].get(s) for s in old_styles):
                return [r.recipe_id for r in trial]
        return []

    def _replace_one_in_place(self, menu: list[Recipe], target_id: str, candidate_ids: list[str],
                              intent: ConversationIntent, state: ConversationState, profile: dict[str, Any],
                              message: str) -> list[str]:
        slot = next(index for index, recipe in enumerate(menu) if recipe.recipe_id == target_id)
        kept = menu[:slot] + menu[slot + 1:]
        if not all(self.recommender._is_recommendable(recipe) for recipe in kept):
            return []
        if not self.current_validator.validate(kept, profile, state).passed:
            return []
        old_names = {RecommendationEligibilityPolicy.normalized_name(recipe) for recipe in menu}
        rejected = set(state.rejected_recipe_ids)
        role = self._swap_role(menu[slot])
        course = self.book.of(menu[slot]).course
        missing = {style for style in state.style_preferences & STYLE_LABELS.keys()
                   if not any(self.current_validator.supports_style(r, style) for r in kept)}
        preserve = {style for style in missing if self.current_validator.supports_style(menu[slot], style)}
        priorities = set(missing)
        if state.meal_type == "夜宵" and "HOT_SERVING" in state.style_preferences and not any(
            self.current_validator.supports_style(r, "WARM_STOMACH") for r in kept
        ):
            priorities.add("WARM_STOMACH")
        request = re.search(r"(?:换成|换为|改成|换一道|换个)([^，。；,;]*)", message)
        destination = request.group(1) if request else ""
        requested_categories = [c for c, _ in self.ontology.detect_mentions(destination)]
        explicit_destination = bool(set(requested_categories) - {"SPICY_DISH", "HOT_DISH"}
                                    or (destination and intent.include_ingredients))
        cuisine = preferred_cuisine(state.style_preferences)
        candidates = [r for r in self._recipes(candidate_ids)
                      if (self._swap_role(r) == role or explicit_destination)
                      and all(self.ontology.matches(r, c) for c in requested_categories)]
        candidates.sort(key=lambda recipe: (
            -sum(self.current_validator.supports_style(recipe, style) for style in priorities),
            self._swap_role(recipe) != role,
            -sum(matches_taste(recipe, t) and any(t in tag for tag in recipe.taste_tags)
                 for t in intent.include_tastes),
            bool(cuisine) and not self.current_validator.supports_style(recipe, cuisine),
            self.book.of(recipe).course != course,
        ))
        for recipe in candidates:
            if recipe.recipe_id in rejected or RecommendationEligibilityPolicy.normalized_name(recipe) in old_names:
                continue
            if self.book.of(recipe).course in {"DESSERT", "BEVERAGE", "PASTRY", "OTHER"} and self.book.of(recipe).course != course:
                continue
            if not all(self.current_validator.supports_style(recipe, style) for style in preserve):
                continue
            if not self._menu_satisfies([recipe], intent):
                continue
            trial = [*menu[:slot], recipe, *menu[slot + 1:]]
            if self.final_validator.validate(trial, profile, state)["all_passed"]:
                return [item.recipe_id for item in trial]
        return []

    def _plan_menu(self, old_menu: list[Recipe], candidate_ids: list[str], intent: ConversationIntent,
                   state: ConversationState, profile: dict[str, Any], invalid_ids: list[str],
                   *, prefer_more_reuse: bool = False) -> list[str]:
        old_ids = [recipe.recipe_id for recipe in old_menu]
        invalid = set(invalid_ids)
        if (old_menu and len(old_menu) == state.dish_count and {"MEMBER_SPICY", "MEMBER_NO_SPICY"} <= state.member_constraints
                and not intent.target_recipe_names and intent.action in {
                    IntentAction.ADD_CONSTRAINT, IntentAction.UPDATE_CONSTRAINT, IntentAction.INCLUDE_INGREDIENT,
                    IntentAction.INCLUDE_TASTE,
                }):
            adjusted = self._adjust_shared_table(old_menu, candidate_ids, intent, state, profile, invalid)
            if adjusted:
                if "SHARED_INGREDIENTS" in intent.style_preferences and prefer_more_reuse:
                    menu = self._recipes(adjusted)
                    if SharedIngredientOptimizer.reuse_coverage(menu)["coverage"] < .60:
                        improved = self._adjust_shared_table(menu, candidate_ids, intent, state, profile, set(),
                                                             minimum_coverage=.60)
                        return improved or adjusted
                return adjusted
        seen_old_names: set[str] = set()
        for recipe in old_menu:
            normalized_name = "".join(recipe.name.split()).casefold()
            if not self.recommender._is_recommendable(recipe) or normalized_name in seen_old_names:
                invalid.add(recipe.recipe_id)
            seen_old_names.add(normalized_name)
        if state.max_total_time_minutes is not None and old_menu:
            total_cap = state.max_total_time_minutes - max(0, self._effective_dish_count(state) - 1) * 3
            invalid.update(x.recipe_id for x in old_menu if x.estimated_cooking_time > total_cap)
        invalid.update(state.rejected_recipe_ids)
        invalid.update(self._intent_targets(intent, old_menu))
        invalid.update(self._dish_group_adjustment_ids(old_menu, state))
        invalid.update(self._cardinality_adjustment_ids(old_menu, state))
        if "SHARED_INGREDIENTS" in state.style_preferences and old_menu:
            reuse = SharedIngredientOptimizer.reuse_coverage(old_menu)
            if reuse["coverage"] < .60:
                # 只换掉最不共享的那几道。用户说"别分开做两套"时，把整桌推翻重来
                # 等于把他上一轮定下的搭配全丢了。
                shared_terms = set(reuse["reused_core_ingredients"])
                ranked_old = sorted(
                    old_menu,
                    key=lambda recipe: len(SharedIngredientOptimizer.core_ingredients(recipe) & shared_terms),
                )
                budget = max(1, len(old_menu) // 3)
                invalid.update(recipe.recipe_id for recipe in ranked_old[:budget])

        if intent.action == IntentAction.REPLAN_ALL:
            invalid.update(old_ids)
            state.rejected_recipe_ids.extend(x for x in old_ids if x not in state.rejected_recipe_ids)
        elif intent.action in {IntentAction.INCLUDE_INGREDIENT, IntentAction.INCLUDE_TASTE,
                              IntentAction.UPDATE_CONSTRAINT, IntentAction.ADD_CONSTRAINT}:
            # "再加一碗汤"是往桌上添东西，不是把现有的菜换掉。
            # 目标道数比现有菜单多时，直接补位；只有桌子已经满了才顶掉一道。
            target_grew = state.dish_count is not None and state.dish_count > len(old_menu)
            if old_ids and not target_grew and not self._menu_satisfies(old_menu, intent):
                invalid.add(self._replacement_slot(old_menu, intent, state))
        candidate_ids = self._filter_dish_group_candidates(candidate_ids, old_menu, invalid, state)
        candidate_ids = self._filter_cardinality_candidates(candidate_ids, old_menu, invalid, state)
        patched_ids, _ = self.planner.patch(old_ids, candidate_ids, invalid, state.dish_count)
        new_ids = self._refill_vacated_roles(old_ids, patched_ids, candidate_ids, invalid, state)
        # 用户明确要求"食材共用"时，记下达成度最高的那一版菜单：
        # 后面的营养补位、约束修补各自只看自己那一维，很容易把好不容易凑起来的
        # 共用关系换散（四道菜各买各的）。最后一步用这份快照兜回来。
        shared_snapshot: list[str] | None = None
        # 时间骤然收紧到十分钟级时，旧菜单里那几道菜不可能按时做完，
        # 局部替换只会把它们换成更快但更不像早餐的东西，所以直接重排。
        def too_slow(recipe_id: str) -> bool:
            recipe = self.repository.get(recipe_id)
            limit = state.max_total_time_minutes or 0
            return recipe is not None and (recipe.estimated_cooking_time or 0) > limit

        squeezed = (state.max_total_time_minutes is not None
                    and state.max_total_time_minutes <= 15
                    and bool(old_ids)
                    and not state.menu_blueprint
                    and any(too_slow(recipe_id) for recipe_id in old_ids))
        if not old_ids or squeezed:
            new_ids = self._select_initial(candidate_ids, state, profile)
        elif "SHARED_INGREDIENTS" in state.style_preferences:
            # 用户说了"食材尽量共用"就该真去优化，不能只在团餐模式下才做——
            # 单人对话里说"鱼和鸡翅二选一、食材共用"同样是一句明确要求。
            # 检索池常常只有几十道互不相干的菜，共享优化无从下手；
            # 再补一层过了档案校验的全库菜，让"共用"真的有东西可选。
            shared_pool = list(self._recipes(candidate_ids[:300]))
            known_ids = {recipe.recipe_id for recipe in shared_pool}
            shared_pool += [recipe for recipe in self._allowed_recipes(
                [item for item in self.repository.recipes
                 if RecommendationEligibilityPolicy.is_recommendable(item)],
                profile, state, cap=400) if recipe.recipe_id not in known_ids]
            improved = self._improve_shared_ingredient_coverage(
                self._recipes(new_ids), shared_pool,
                self._taste_protected_ids(self._recipes(new_ids), state),
            )
            improved_ids = [recipe.recipe_id for recipe in improved]
            if improved_ids != new_ids:
                reuse_replacements = set(new_ids) - set(improved_ids)
                new_ids, _ = self.planner.patch(new_ids, improved_ids, reuse_replacements, state.dish_count)
            # 一道一道地换有时候换不出结果：四道菜里只换一道，剩下三道照样各买各的。
            # 这时按"共用食材"重新组一次桌，只有确实更好才采用——不达标就维持原样。
            new_ids = self._replan_for_shared_ingredients(new_ids, candidate_ids, state, profile)
            shared_snapshot = list(new_ids)
        if self._table_nutrition_guard(state) is not None:
            # 用户自己定的"面 + 小菜"结构不参与"补蛋白补蔬菜"的重排：
            # 那样会把那碟小菜换成一道肉，结构就散了。
            nutrition_improved = self._improve_nutrition_structure(
                self._recipes(new_ids), self._recipes([
                    recipe_id for recipe_id in candidate_ids[:500] if recipe_id not in invalid
                ]), protected_ids=set(old_ids) - invalid
            )
            improved_ids = [recipe.recipe_id for recipe in nutrition_improved]
            new_ids = improved_ids
        repaired = self._repair_menu_constraints(
            self._recipes(new_ids), self._recipes([
                recipe_id for recipe_id in candidate_ids[:800] if recipe_id not in invalid
            ]), state, profile,
            protected_ids=set(old_ids) - invalid,
        )
        repaired_ids = [recipe.recipe_id for recipe in repaired]
        new_ids = repaired_ids
        # 多轮局部替换的护栏：换完之后还必须是一桌完整的饭（有主食、有主菜）。
        guarded, guard_notes = self.composer.repair_table(
            self._recipes(new_ids), state.meal_type,
            nutrition=self._table_nutrition_guard(state),
            exclude_ids=set(state.rejected_recipe_ids) | invalid,
            protected_ids=set(old_ids) - invalid,
            staple_pool=self._allowed_recipes(self.book.staples, profile, state),
            role_pools={role: self._allowed_recipes(pool, profile, state, cap=120)
                        for role, pool in self.book.role_pools(self.qualitative_nutrition).items()},
        )
        guarded_ids = [recipe.recipe_id for recipe in guarded]
        if state.dish_count and len(guarded) > state.dish_count:
            # 护栏补主食时不能把菜数撑破："三道菜"就该是三道，那碗饭也算在里面。
            limit = state.dish_count
            staple = next((recipe for recipe in guarded
                           if self.book.of(recipe).course in {"RICE", "NOODLE", "BUN",
                                                              "DUMPLING", "FLATBREAD", "PORRIDGE"}), None)
            others = [recipe for recipe in guarded if recipe is not staple]
            head = others[:limit - 1] if staple is not None else others[:limit]
            keep = {recipe.recipe_id for recipe in head}
            if staple is not None:
                keep.add(staple.recipe_id)
            guarded = [recipe for recipe in guarded if recipe.recipe_id in keep]
            guarded_ids = [recipe.recipe_id for recipe in guarded]
        new_ids = guarded_ids
        if shared_snapshot:
            new_ids = self._keep_best_shared_menu(
                new_ids, shared_snapshot, profile, state,
                self._recipes([recipe_id for recipe_id in candidate_ids[:800]
                               if recipe_id not in invalid]),
            )
        return new_ids

    def _adjust_shared_table(self, menu: list[Recipe], candidate_ids: list[str], intent: ConversationIntent,
                             state: ConversationState, profile: dict[str, Any], invalid: set[str],
                             minimum_coverage: float = 0.0) -> list[str]:
        """先检查原桌，再尝试只动一个位置；每个方案都用累积要求验整桌。"""
        initial = self.final_validator.validate(menu, profile, state)
        if (initial["all_passed"] and initial["style_checks_passed"] and self._menu_satisfies(menu, intent)
                and initial["ingredient_reuse"]["coverage"] >= minimum_coverage):
            return [dish.recipe_id for dish in menu]
        if len(invalid) > 1:
            return []
        checks = initial["member_constraints"]["checks"]
        missing_choices = [group for group in initial["choice_groups"] if not group["passed"]]
        names = {RecommendationEligibilityPolicy.normalized_name(recipe) for recipe in menu}
        excluded = set(state.rejected_recipe_ids)
        candidates = [r for r in self._recipes(candidate_ids) if r.recipe_id not in excluded
                      and RecommendationEligibilityPolicy.normalized_name(r) not in names
                      and (checks["spicy_option"] or self.current_validator.spicy.spicy_option(r))
                      and (checks["non_spicy_option"] or self.current_validator.spicy.evaluate(r)[0])
                      and all(any(self.current_validator.matches_choice_ingredient(r, value) for value in group["values"])
                              for group in missing_choices)]
        options = []
        shared = "SHARED_INGREDIENTS" in state.style_preferences
        old_roles = [self._slot_role(dish) for dish in menu]
        old_staples = [is_primary_staple(dish) for dish in menu]
        old_cores = [SharedIngredientOptimizer.core_ingredients(dish) for dish in menu] if shared else []
        kept_cores = [old_cores[:i] + old_cores[i + 1:] for i in range(len(old_cores))]
        for candidate in candidates:
            course = self.book.of(candidate).course
            if course in {"DESSERT", "BEVERAGE", "PASTRY", "OTHER"}:
                continue
            staple = is_primary_staple(candidate)
            role = self._slot_role(candidate)
            core = SharedIngredientOptimizer.core_ingredients(candidate) if shared else set()
            spice_evidence = self.current_validator.spicy.evaluate(candidate)[1] if not checks["spicy_option"] else {}
            for slot, old in enumerate(menu):
                if (invalid and old.recipe_id not in invalid) or old_staples[slot] != staple:
                    continue
                coverage = 0.0
                if shared:
                    _, covered = SharedIngredientOptimizer.shared_ingredients([*kept_cores[slot], core])
                    if covered < 2:
                        continue
                    coverage = covered / len(menu)
                    if coverage < minimum_coverage:
                        continue
                priority = (bool(missing_choices) and course != "MEAT_MAIN",
                            not checks["spicy_option"] and not spice_evidence.get("spicy_ingredients"),
                            not checks["spicy_option"] and not any(word in candidate.name for word in ("辣", "剁椒", "泡椒", "红油")),
                            shared and coverage < .60, old_roles[slot] != role, self.book.of(old).course != course,
                            -coverage)
                options.append((priority, slot, candidate))
        for _, slot, candidate in sorted(options, key=lambda option: option[0]):
            trial = [*menu[:slot], candidate, *menu[slot + 1:]]
            if not self._menu_satisfies(trial, intent):
                continue
            result = self.final_validator.validate(trial, profile, state)
            if result["all_passed"] and result["style_checks_passed"]:
                return [r.recipe_id for r in trial]
        return []

    def _semantic_context(self, state: ConversationState, profile: dict[str, Any],
                          current_menu: list[Recipe]) -> dict[str, Any]:
        return {
            "profile": {key: profile.get(key) for key in
                        ("过敏食材", "特殊人群", "健康需求", "体检指标", "口味偏好")},
            "current_menu": [{"name": recipe.name, "meal_tags": recipe.meal_tags,
                              "ingredients": [item.raw_name for item in recipe.ingredients[:12]]}
                             for recipe in current_menu],
            "effective_state": {
                "meal_type": state.meal_type,
                "dish_count": state.dish_count,
                "excluded_ingredients": sorted(state.excluded_ingredients),
                "desired_ingredients": sorted(state.desired_ingredients),
                "excluded_tastes": sorted(state.excluded_tastes),
                "desired_tastes": sorted(state.desired_tastes),
                "health_goals": sorted(state.health_goals),
                "style_preferences": sorted(state.style_preferences),
                "max_dish_time_minutes": state.max_dish_time_minutes,
                "max_total_time_minutes": state.max_total_time_minutes,
                "available_ingredients": list(state.available_ingredients),
                "ingredient_policy": state.ingredient_policy,
                "choice_groups": list(state.choice_groups),
                "menu_blueprint": dict(state.menu_blueprint),
                "dish_group_counts": dict(state.dish_group_counts),
                "desired_dish_types": sorted(state.desired_dish_types),
                "people_count": state.people_count,
                "member_constraints": sorted(state.member_constraints),
            },
            "recent_history": [{"role": item.get("role"), "content": str(item.get("content", ""))[:180]}
                               for item in state.conversation_history[-6:]],
            "planning_mode": profile.get("_planning_mode", "PROFILE_AWARE_SINGLE"),
            "participant_count": state.people_count,
            "participant_contexts": state.participant_contexts,
        }

    # ------------------------------------------------------------------ LangDiet-Qwen
    @property
    def langdiet(self) -> Any | None:
        """LangDiet-Qwen 单例。词典编译约 0.3s，必须复用。

        是否启用模型兜底由 ``LANGDIET_LLM_FALLBACK=1`` 控制：默认只跑规则链 + 实体词典，
        交互链路的延迟和云端额度都不受影响。
        """
        if os.getenv("LANGDIET_ENABLED", "1").strip().lower() in {"0", "false", "no"}:
            return None
        if self._langdiet is None:
            with self._langdiet_lock:
                if self._langdiet is None:
                    try:
                        from app.langdiet import LangDietQwen

                        enable_llm = os.getenv("LANGDIET_LLM_FALLBACK", "0").strip().lower() in {
                            "1", "true", "yes",
                        }
                        self._langdiet = LangDietQwen.from_repository(
                            self.repository, enable_llm=enable_llm,
                        )
                    except Exception:  # noqa: BLE001 - 词典编译失败不应影响主链路
                        logger.warning("langdiet_init_failed", exc_info=True)
                        return None
        return self._langdiet

    def _arbitrate_with_langdiet(self, intent: ConversationIntent, message: str,
                                 current_menu: list[Recipe], has_plan: bool) -> ConversationIntent:
        """本地规则判成「要澄清」时，交给 LangDiet-Qwen 再判一次。

        只做加法：仅当本地规则给出 CLARIFY 且 LangDiet 有明确结论时才改写。
        本地规则已有结论的轮次一律不动，避免把已经验证过的链路改坏。
        """
        if intent.action is not IntentAction.CLARIFY or intent.needs_clarification:
            return intent
        model = self.langdiet
        if model is None:
            return intent
        try:
            result = model.recognize(message)
        except Exception:  # noqa: BLE001
            return intent
        if result.intent is IntentAction.CLARIFY or result.confidence < 0.9:
            return intent
        # 已有菜单时，「发起配餐」语义上等于「在当前菜单上追加/调整」
        action = result.intent
        if has_plan and action is IntentAction.INITIAL_PLAN:
            action = IntentAction.ADD_CONSTRAINT
        logger.info("langdiet_arbitration", extra={"from": "CLARIFY", "to": action.value,
                                                   "confidence": result.confidence})
        return intent.model_copy(update={
            "action": action,
            "target_scope": TargetScope.MENU if current_menu else intent.target_scope,
            "confidence": max(intent.confidence, result.confidence),
        })

    def _merge_semantic_intent(self, local: ConversationIntent, parsed: LLMParseResult,
                               current_menu: list[Recipe], has_plan: bool, message: str = "") -> ConversationIntent:
        merged = local.model_copy(deep=True)
        semantic_action: IntentAction | None = None
        action_name = str(parsed.intent or "").strip().upper()
        action_aliases = {"NEW_PLAN": "INITIAL_PLAN", "REJECT_PLAN": "REPLAN_ALL",
                          "REPLACE_DISH": "REPLACE_ONE", "CHANGE_TASTE": "UPDATE_CONSTRAINT",
                          "CHANGE_TIME": "UPDATE_CONSTRAINT", "CLARIFICATION": "CLARIFY",
                          "ASK_DISH": "ASK_ABOUT_DISH", "ASK_MENU": "ASK_ABOUT_MENU",
                          "QUESTION_DISH": "ASK_ABOUT_DISH", "QUESTION_MENU": "ASK_ABOUT_MENU"}
        try:
            semantic_action = IntentAction(action_aliases.get(action_name, action_name))
        except ValueError:
            semantic_action = None

        deterministic_structure = bool(
            local.dish_group_counts or local.cardinality or local.exclude_categories or local.allow_categories
            or local.member_constraints
        )
        if semantic_action and not deterministic_structure and (local.confidence < .8 or local.action in {
            IntentAction.INITIAL_PLAN, IntentAction.ADD_CONSTRAINT, IntentAction.UPDATE_CONSTRAINT,
            IntentAction.QUERY_PLAN, IntentAction.CLARIFY,
        }):
            merged.action = semantic_action
            if has_plan and merged.action == IntentAction.INITIAL_PLAN:
                merged.action = IntentAction.ADD_CONSTRAINT

        if parsed.target_scope and not deterministic_structure:
            try:
                merged.target_scope = TargetScope(str(parsed.target_scope).strip().upper())
            except ValueError:
                pass
        current_names = {recipe.name for recipe in current_menu}
        semantic_targets = [name for name in parsed.target_recipe_names if name in current_names]
        merged.target_recipe_names = list(dict.fromkeys(merged.target_recipe_names + semantic_targets))

        def values(raw: Any) -> list[str]:
            items = raw if isinstance(raw, list) else [raw]
            return [str(item).strip() for item in items if item is not None and str(item).strip()]

        def extend_unique(target: list[str], additions: list[str]) -> None:
            target[:] = list(dict.fromkeys(target + additions))

        semantic_excluded_ingredients = False
        semantic_included_ingredients = False
        semantic_excluded_tastes = False
        semantic_included_tastes = False
        for item in parsed.constraints:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("type", "")).strip().upper()
            operator = str(item.get("operator", "SET")).strip().upper()
            raw_value = item.get("value")
            item_values = values(raw_value)
            if kind in {"INGREDIENT", "INCLUDE_INGREDIENT", "EXCLUDE_INGREDIENT"}:
                is_exclusion = operator in {"EXCLUDE", "REMOVE", "NOT"} or kind == "EXCLUDE_INGREDIENT"
                if is_exclusion:
                    semantic_excluded_ingredients = True
                    extend_unique(merged.exclude_ingredients, item_values)
                    merged.include_ingredients = [x for x in merged.include_ingredients if x not in item_values]
                else:
                    semantic_included_ingredients = True
                    extend_unique(merged.include_ingredients, [x for x in item_values if x not in merged.exclude_ingredients])
            elif kind in {"TASTE", "INCLUDE_TASTE", "EXCLUDE_TASTE"}:
                is_exclusion = operator in {"EXCLUDE", "REMOVE", "NOT"} or kind == "EXCLUDE_TASTE"
                if is_exclusion:
                    semantic_excluded_tastes = True
                    extend_unique(merged.exclude_tastes, item_values)
                    merged.include_tastes = [x for x in merged.include_tastes if x not in item_values]
                else:
                    semantic_included_tastes = True
                    extend_unique(merged.include_tastes, [x for x in item_values if x not in merged.exclude_tastes])
            elif kind in {"MAX_DISH_TIME", "MAX_TOTAL_TIME", "DISH_COUNT", "PEOPLE_COUNT"} and item_values:
                try:
                    number = int(float(item_values[0]))
                except ValueError:
                    continue
                if kind == "MAX_DISH_TIME" and 1 <= number <= 300 and local.max_total_time_minutes is None:
                    merged.max_dish_time_minutes = number
                elif kind == "MAX_TOTAL_TIME" and 1 <= number <= 600 and local.max_dish_time_minutes is None:
                    merged.max_total_time_minutes = number
                elif kind == "DISH_COUNT" and not deterministic_structure and 1 <= number <= 12 and re.search(
                        r"[一二两三四五六七八九十\d]+\s*(?:道|个|样)\s*菜|再加|多来|多加|只要|就[一二两三四五六七八九十\d]+个",
                        message):
                    # "第二道换成鱼"里的"第二"不是菜数。只有用户真说了"N道菜"才改总数，
                    # 否则一次局部替换能把两个人的两菜一汤变成四道菜。
                    merged.dish_count = number
                elif kind == "PEOPLE_COUNT" and 1 <= number <= 30:
                    merged.people_count = number
            elif kind == "MEAL_TYPE" and item_values:
                normalized_meal = normalize_meal_type(item_values[0])
                if normalized_meal:
                    merged.meal_type = local.meal_type or normalized_meal
            elif kind == "HEALTH_GOAL":
                mentioned = [value for value in item_values if value in message or value in local.health_goals]
                extend_unique(merged.health_goals, mentioned)
            elif kind == "SWEETNESS" and item_values:
                merged.sweetness_level = local.sweetness_level or normalize_sweetness(item_values[0])
            elif kind in {"AVAILABLE_INGREDIENT", "AVAILABLE_INGREDIENTS"}:
                extend_unique(merged.available_ingredients, [normalize_ingredient(value) for value in item_values])
                if operator in {"ONLY", "EXACT", "REQUIRE", "SET"}:
                    merged.ingredient_policy = local.ingredient_policy or "ONLY_AVAILABLE"
            elif kind in {"INGREDIENT_POLICY", "AVAILABLE_POLICY"} and item_values:
                policy = item_values[0].upper()
                if policy in {"ONLY", "ONLY_AVAILABLE", "EXACT"}:
                    merged.ingredient_policy = "ONLY_AVAILABLE"
                elif policy in {"PREFER", "PREFER_AVAILABLE"}:
                    merged.ingredient_policy = "PREFER_AVAILABLE"
            elif kind in {"CHOICE_GROUP", "INGREDIENT_CHOICE"}:
                choice_values = []
                if isinstance(raw_value, dict):
                    choice_values = values(raw_value.get("values"))
                    operator = str(raw_value.get("operator", operator)).upper()
                else:
                    choice_values = item_values
                if choice_values:
                    group = {"type": "INGREDIENT", "operator": "ANY_OF" if operator != "ALL_OF" else "ALL_OF",
                             "values": [normalize_ingredient(value) for value in choice_values]}
                    if group not in merged.choice_groups:
                        merged.choice_groups.append(group)
            elif kind in {"MENU_BLUEPRINT", "MENU_ROLE"}:
                if isinstance(raw_value, dict):
                    for role, count in raw_value.items():
                        normalized_role = normalize_dish_type(str(role)) or str(role).upper()
                        try:
                            merged.menu_blueprint[normalized_role] = int(count)
                        except (TypeError, ValueError):
                            continue
            elif kind in {"DISH_GROUP_COUNT", "DISH_CATEGORY_COUNT"}:
                group_name = ""
                group_count: int | None = None
                if isinstance(raw_value, dict):
                    group_name = str(raw_value.get("group") or raw_value.get("category") or "").strip()
                    raw_count = raw_value.get("count")
                    try:
                        group_count = int(raw_count) if raw_count is not None else None
                    except (TypeError, ValueError):
                        group_count = None
                elif len(item_values) >= 2:
                    group_name = item_values[0]
                    try:
                        group_count = int(item_values[1])
                    except ValueError:
                        group_count = None
                if group_name and group_count is not None and 0 <= group_count <= 12:
                    merged.dish_group_counts[group_name] = group_count
            elif kind in {"MEMBER_CONSTRAINT", "PARTICIPANT_CONSTRAINT"}:
                if isinstance(raw_value, dict):
                    context = dict(raw_value)
                    if context not in merged.participant_contexts:
                        merged.participant_contexts.append(context)
                else:
                    extend_unique(merged.member_constraints, item_values)
            if kind and raw_value is not None:
                patch_value: str | int | list[str] = item_values if isinstance(raw_value, list) else (
                    int(raw_value) if isinstance(raw_value, int) else str(raw_value)
                )
                patch = ConstraintPatchModel(type=kind, operator=operator, value=patch_value)
                if patch not in merged.patches:
                    merged.patches.append(patch)

        for item in parsed.preferences:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("type", "")).strip().upper()
            item_values = values(item.get("value"))
            if kind == "STYLE":
                extend_unique(merged.style_preferences, [value for item_value in item_values
                                                         if (value := normalize_style(item_value))])
            elif kind == "DISH_TYPE":
                extend_unique(merged.desired_dish_types, [value for item_value in item_values
                                                         if (value := normalize_dish_type(item_value))])
            elif kind == "AVAILABLE_INGREDIENT":
                extend_unique(merged.available_ingredients, [normalize_ingredient(value) for value in item_values])

        merged.meal_type = normalize_meal_type(merged.meal_type)
        merged.sweetness_level = normalize_sweetness(merged.sweetness_level)
        merged.style_preferences = list(dict.fromkeys(
            value for item in merged.style_preferences if (value := normalize_style(item))
        ))
        if {"PRESENTABLE", "CHINESE_STYLE", "WESTERN_STYLE", "NO_WESTERN", "NO_CHINESE", "HOSTING"} & set(local.style_preferences):
            merged.style_preferences = [v for v in merged.style_preferences
                                        if v not in {"HOSTING", "PRESENTABLE", "CHINESE_STYLE", "WESTERN_STYLE", "HOME_STYLE",
                                                     "NO_WESTERN", "NO_CHINESE"}
                                        or v in local.style_preferences]
        if ("HOT_SERVING" in local.style_preferences and "WARM_STOMACH" in merged.style_preferences
                and not re.search(r"胃|肚|消化|暖身|暖和身", message)):
            merged.style_preferences.remove("WARM_STOMACH")
        merged.desired_dish_types = list(dict.fromkeys(
            value for item in merged.desired_dish_types if (value := normalize_dish_type(item))
        ))
        merged.available_ingredients = list(dict.fromkeys(normalize_ingredient(value)
                                                          for value in merged.available_ingredients))
        choice_set = {str(value) for group in merged.choice_groups if group.get("operator") == "ANY_OF"
                      for value in group.get("values", [])}
        if choice_set:
            merged.include_ingredients = [value for value in merged.include_ingredients if value not in choice_set]

        for context in merged.participant_contexts:
            if "辣" in values(context.get("include_tastes")) + values(context.get("prefer_tastes")):
                extend_unique(merged.member_constraints, ["MEMBER_SPICY"])
            if "辣" in (context.get("exclude_tastes") or []):
                extend_unique(merged.member_constraints, ["MEMBER_NO_SPICY"])
        if {"MEMBER_SPICY", "MEMBER_NO_SPICY"} <= set(merged.member_constraints):
            merged.include_tastes = [value for value in merged.include_tastes if value != "辣"]
            merged.exclude_tastes = [value for value in merged.exclude_tastes if value != "辣"]
            merged.spiciness_level = None
            merged.patches = [patch for patch in merged.patches if not (patch.type == "TASTE" and "辣" in str(patch.value))]
            semantic_excluded_tastes = bool(merged.exclude_tastes)
            semantic_included_tastes = bool(merged.include_tastes)

        if merged.action in {IntentAction.INITIAL_PLAN, IntentAction.ADD_CONSTRAINT, IntentAction.UPDATE_CONSTRAINT}:
            if semantic_excluded_ingredients:
                merged.action = IntentAction.EXCLUDE_INGREDIENT
            elif semantic_excluded_tastes:
                merged.action = IntentAction.EXCLUDE_TASTE
            elif semantic_included_ingredients:
                merged.action = IntentAction.INCLUDE_INGREDIENT
            elif semantic_included_tastes:
                merged.action = IntentAction.INCLUDE_TASTE

        actionable_structure = bool(
            merged.member_constraints or merged.choice_groups or merged.menu_blueprint or merged.dish_group_counts
            or merged.cardinality or merged.exclude_categories or merged.allow_categories
        )
        if local.dish_group_counts:
            # A deterministic menu-grounded category count is more specific than a
            # model-proposed whole-menu count or replan action.
            merged.action = local.action
            merged.target_scope = local.target_scope
            merged.dish_count = local.dish_count
            merged.dish_group_counts.update(local.dish_group_counts)
        if local.cardinality or local.exclude_categories or local.allow_categories:
            merged.action = local.action
            merged.target_scope = local.target_scope
            merged.cardinality = list(local.cardinality)
            merged.exclude_categories = list(local.exclude_categories)
            merged.allow_categories = list(local.allow_categories)
        if parsed.clarification_needed and local.confidence < .8 and not actionable_structure:
            merged.action = IntentAction.CLARIFY
            merged.needs_clarification = True
            merged.clarification_question = parsed.clarification_question or "请再具体说明一下你希望如何调整当前菜单。"
        elif actionable_structure:
            merged.needs_clarification = False
            merged.clarification_question = None
        merged.confidence = max(merged.confidence, .9)
        return merged

    def _finish_turn(self, response: dict[str, Any], state: ConversationState, profile: dict[str, Any],
                     message: str, semantic_analysis: dict[str, Any] | None,
                     semantic_metrics: dict[str, float | None], semantic_error: str | None,
                     state_checkpoint: ConversationState, turn_started: float,
                     turn_frame: TurnFrame, state_delta: StateDelta,
                     client_message_id: str | None = None,
                     violations: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        local_provider = isinstance(self.semantic_provider, LocalRuleFallbackProvider)
        provider_name = type(self.semantic_provider).__name__.removesuffix("Provider").upper()
        parser_provider = provider_name if semantic_analysis is not None else ("RULE" if local_provider else "RULE_FALLBACK")
        reply_provider = "TEMPLATE" if self.generate_model_reply or local_provider else "GROUNDED"
        reply_metrics: dict[str, float | None] = {"llm_ttft_ms": None, "llm_total_ms": 0.0}
        reply_error: str | None = None

        grounded_taste = bool(response["intent"].get("taste_adjustments")
                              or (state.pending_clarification or {}).get("kind") == "taste_direction")
        if grounded_taste:
            reply_provider = "GROUNDED"
        if self.generate_model_reply and not local_provider and not grounded_taste:
            reply_context = {
                "user_message": message,
                "profile_constraints": {key: profile.get(key) for key in
                                        ("过敏食材", "特殊人群", "健康需求", "口味偏好")},
                "recent_history": state.conversation_history[-6:],
                "intent": response.get("intent"),
                "effective_constraints": response.get("effective_constraints"),
                "current_menu": [{"name": item.get("name"),
                                  "ingredients": list(item.get("ingredients", []))[:8],
                                  "estimated_minutes": item.get("estimated_minutes"),
                                  "matched_evidence": item.get("matched_requirements", [])}
                                 for item in response.get("current_menu", [])],
                "plan_diff": self._named_plan_diff(response.get("plan_diff", {})),
                "validation": response.get("validation"),
                "constraint_validation": {
                    "all_passed": response.get("constraint_validation", {}).get("all_passed"),
                    "style_checks": response.get("constraint_validation", {}).get("style_checks", {}),
                    "estimated_total_minutes": response.get("constraint_validation", {}).get("estimated_total_minutes"),
                    "total_time_passed": response.get("constraint_validation", {}).get("total_time_passed"),
                },
                "needs_clarification": response.get("needs_clarification", False),
                "safe_template_reply": response.get("assistant_message"),
            }
            _mode = getattr(REPLY_MODE, "mode", "model")
            _brief = bool(getattr(REPLY_MODE, "brief", False))
            if _mode == "defer":
                # 外层要自己流式生成：这里只把上下文交出去，省掉一次同步模型调用
                response["_reply_context"] = reply_context
                response["response_generator_provider"] = "DEFERRED"
                reply_provider = "DEFERRED"
                generated_reply = None
            try:
                generated_reply, reply_metrics = (None, {}) if _mode == "defer" else self.semantic_provider.generate_reply(reply_context, brief=_brief)
                if generated_reply and self._reply_respects_menu(generated_reply, response, message):
                    response["assistant_message"] = generated_reply
                    reply_provider = provider_name
                elif generated_reply:
                    reply_error = "UNVALIDATED_RECIPE_REFERENCE"
                    logger.warning("llm_reply_rejected reason=unvalidated_recipe_reference")
            except Exception as exc:
                reply_error = type(exc).__name__
                logger.warning("response generator failed; fallback=TEMPLATE", exc_info=True)

        if self.require_llm and self.generate_model_reply and not grounded_taste and reply_provider != provider_name:
            reason = reply_error or "EMPTY_MODEL_REPLY"
            strict = os.getenv("LLM_REPLY_STRICT", "0").strip().lower() in {"1", "true", "yes", "on"}
            if strict:
                self.store.replace(state.conversation_id, state_checkpoint)
                raise LLMRequiredError(
                    f"本轮模型回答生成失败，菜单与对话状态已回滚：{reason}"
                )
            # 非严格模式：保留本轮菜单，用安全模板回复，避免整轮作废
            logger.warning("llm_reply_rejected reason=%s; fallback=TEMPLATE, menu kept", reason)
            reply_provider = "TEMPLATE"

        state.conversation_history.append({"role": "user", "content": message})
        state.conversation_history.append({"role": "assistant", "content": str(response["assistant_message"])})
        state.conversation_history[:] = state.conversation_history[-20:]
        self.store.replace(state.conversation_id, state)
        response["state_after"] = state.dump()
        response["turn_id"] = state.turn_sequence
        response["client_message_id"] = client_message_id
        response["turn_frame"] = turn_frame.model_dump(mode="json")
        response["state_delta"] = state_delta.model_dump(mode="json")
        response["semantic_parser_provider"] = parser_provider
        response["response_generator_provider"] = reply_provider
        response["semantic_analysis"] = semantic_analysis
        response["llm_used"] = semantic_analysis is not None or reply_provider == provider_name
        response["model_call_count"] = int(semantic_analysis is not None) + int(reply_provider == provider_name)
        response["llm_fallback_reason"] = semantic_error or reply_error
        response["llm_metrics"] = {"semantic_parse": semantic_metrics, "response_generation": reply_metrics}
        end_to_end_ms = (time.perf_counter() - turn_started) * 1000
        model_total_ms = float(semantic_metrics.get("llm_total_ms") or 0) + float(reply_metrics.get("llm_total_ms") or 0)
        response["performance_ms"] = {
            "llm_first_response_ms": semantic_metrics.get("llm_ttft_ms"),
            "semantic_parse_ms": semantic_metrics.get("llm_total_ms"),
            "reply_generation_ms": reply_metrics.get("llm_total_ms"),
            "model_total_ms": round(model_total_ms, 3),
            "application_ms": round(max(0.0, end_to_end_ms - model_total_ms), 3),
            "end_to_end_ms": round(end_to_end_ms, 3),
        }
        self.trace_store.append(ConversationTraceRecord(
            conversation_id=state.conversation_id,
            turn_id=state.turn_sequence,
            client_message_id=client_message_id,
            message=message,
            turn_frame=turn_frame.model_dump(mode="json"),
            state_before=state_checkpoint.dump(),
            state_delta=state_delta.model_dump(mode="json"),
            state_after=state.dump(),
            menu_before=list(state_checkpoint.current_menu),
            violations=violations or [],
            planner_decision={
                "plan_diff": response.get("plan_diff", {}),
                "menu_edit_distance": response.get("menu_edit_distance", {}),
                "reason_codes": response.get("reason_codes", []),
                "commit_status": response.get("commit_status", "COMMITTED"),
            },
            menu_after=list(state.current_menu),
            validation=response.get("constraint_validation", {}),
            response_evidence={
                "assistant_message": response.get("assistant_message"),
                "semantic_parser_provider": parser_provider,
                "response_generator_provider": reply_provider,
            },
        ))
        if client_message_id:
            with self._idempotency_lock:
                self._idempotency[(state.conversation_id, client_message_id)] = copy.deepcopy(response)
                if len(self._idempotency) > 2000:
                    for key in list(self._idempotency)[:500]:
                        self._idempotency.pop(key, None)
        return response

    def _named_plan_diff(self, diff: dict[str, Any]) -> dict[str, Any]:
        result = dict(diff)
        for key in ("kept", "removed", "added"):
            result[key] = [recipe.name for recipe in self._recipes(list(diff.get(key, [])))]
        return result

    @staticmethod
    def _parse_replace_count(message: str, menu_size: int) -> int | None:
        """把"换三道 / 多换几道 / 换一半 / 全换"解析成具体数量"""
        text = message or ""
        if re.search(r"(?:全|都|整桌|全部).{0,6}换|全都?换", text):
            return max(2, menu_size)
        m = re.search(r"换\s*([一二两三四五六七八九十\d]+)\s*[道个样]", text)
        if m:
            raw = m.group(1)
            table = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
                     "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
            n = table.get(raw) or (int(raw) if raw.isdigit() else None)
            if n:
                return max(1, min(n, max(1, menu_size)))
        if re.search(r"换几道|多换几道|换几样|多换几样|再换几", text):
            return max(2, (menu_size + 1) // 2)      # "几道" 默认换一半
        if re.search(r"换一半|一半换", text):
            return max(2, menu_size // 2)
        return None

    @staticmethod
    def _pick_batch_targets(menu: list, count: int) -> list[str]:
        """批量替换时先动素菜，再动荤菜；主食和汤尽量保住"""
        order = {"VEG_SIDE": 0, "COLD": 1, "MEAT_MAIN": 2}
        ranked = sorted(menu, key=lambda r: order.get(getattr(getattr(r, "course", ""), "value", getattr(r, "course", "")), 3))
        picked = []
        for r in ranked:
            course = getattr(getattr(r, "course", ""), "value", getattr(r, "course", ""))
            if course in ("STAPLE", "SOUP", "RICE", "NOODLE"):
                continue
            picked.append(r.recipe_id)
            if len(picked) >= count:
                break
        return picked

    def _blocked_request(self, message: str, profile: dict[str, Any]) -> tuple[str, str] | None:
        """用户点名的食材命中档案里的硬性过敏/忌口时，返回 (食材, 过敏组)"""
        allergens = [str(x) for x in (profile.get("过敏食材") or []) if x]
        if not allergens:
            return None
        from app.core import AllergenOntology
        for match in re.finditer(r"(?:想吃|来点|加个|加点|要个|来个|来一份|加一份|换点)([\u4e00-\u9fa5]{1,6})", message or ""):
            noun = (match.group(1) or "").strip()
            if not noun or re.search(r"[的了呢吧吗啊]", noun):
                continue
            for allergen in allergens:
                blocked = set(AllergenOntology.descendants.get(allergen, {allergen}))
                blocked.add(allergen)                      # "海鲜"本身也要能命中
                if any(term and (term in noun or noun in term) for term in blocked):
                    return noun, allergen
        return None

    def _reply_respects_menu(self, reply: str, response: dict[str, Any], user_message: str = "") -> bool:
        diff = response.get("plan_diff", {})
        allowed_ids = set(diff.get("kept", [])) | set(diff.get("removed", [])) | set(diff.get("added", []))
        allowed_names = {recipe.name for recipe in self._recipes(list(allowed_ids))}
        allowed_names.update(str(item.get("name", "")) for item in response.get("current_menu", []))
        mentioned_known_names = {recipe.name for recipe in self.repository.recipes if recipe.name in reply}
        # 用户自己在问的菜不算编造（例如"菜单里没有醋溜娃娃菜"）
        if user_message:
            mentioned_known_names = {n for n in mentioned_known_names if n not in user_message}
        foreign_names = mentioned_known_names - allowed_names
        return all(any(name in allowed_name for allowed_name in allowed_names) for name in foreign_names)

    def _response(self, conversation_id: str, profile: dict[str, Any], message: str, state: ConversationState,
                  intent: ConversationIntent, old_ids: list[str], new_ids: list[str], base: dict[str, Any] | None,
                  state_before: dict[str, Any], previous_validation: dict[str, Any] | None = None,
                  final_validation: dict[str, Any] | None = None) -> dict[str, Any]:
        kept = [x for x in old_ids if x in new_ids]
        removed = [x for x in old_ids if x not in new_ids]
        added = [x for x in new_ids if x not in old_ids]
        recipes = self._recipes(new_ids)
        constraint_validation = final_validation if final_validation is not None else self.final_validator.validate(recipes, profile, state)
        menu = [self.recommender._menu_item(x, profile, message, [str(v) for v in profile.get("过敏食材", [])], [], [])
                for x in recipes]
        for item, recipe in zip(menu, recipes):
            dish_profile = self.book.of(recipe)
            item["course"] = dish_profile.course
            item["course_label"] = COURSE_LABELS.get(dish_profile.course, "其他")
            item["matched_requirements"] = self.current_validator.matched_requirements(recipe, state, constraint_validation)
        changed_count = max(len(removed), len(added))
        diff = {"kept": kept, "removed": removed, "added": added, "changed_count": changed_count,
                "change_count": changed_count,
                "kept_count": len(kept), "minimal_change_score": len(kept) / len(old_ids) if old_ids else 1.0}
        inventory_shortage = (
            state.ingredient_policy == "ONLY_AVAILABLE"
            and not constraint_validation.get("available_ingredients_coverage_passed", True)
        )
        assistant = self.response_formatter.render(
            intent=intent,
            message=message,
            menu=self._recipes(new_ids),
            kept=self._recipes(kept),
            removed=self._recipes(removed),
            added=self._recipes(added),
            constraint_validation=constraint_validation,
            inventory_shortage=inventory_shortage,
        )
        if (recipes and not intent.needs_clarification and constraint_validation["all_passed"]
                and (state.max_total_time_minutes or state.max_dish_time_minutes or "LOW_COMPLEXITY" in state.style_preferences)
                and (added or intent.max_total_time_minutes or intent.max_dish_time_minutes)):
            prepared = list(dict.fromkeys(item for recipe in recipes
                            for item in self.response_formatter.prepared_bases(recipe)))
            if prepared:
                assistant += "这套做法需要手边已有" + "、".join(prepared) + "，从生料开始还要另算时间。"
        validation = {"allergen_passed": all(not any(x["type"] == "ALLERGEN" for x in dish["violations"])
                                              for dish in constraint_validation["dish_results"]),
                      "taboo_ingredients_passed": all(not any(x["type"] == "EXCLUDE_INGREDIENT" for x in dish["violations"])
                                                      for dish in constraint_validation["dish_results"]),
                      "recipe_authenticity_passed": self.recommender.authenticity.validate(self._recipes(new_ids))}
        participant_count = state.people_count or int(profile.get("participant_count") or 1)
        intake = NutritionCalculator().calculate(recipes, diners(profile, participant_count, state.participant_contexts),
                                                 state.meal_type or meal_from_query(message))
        response = {"conversation_id": conversation_id, "assistant_message": assistant, "intake_plan": intake,
                "intent": intent.model_dump(mode="json"), "effective_constraints": self._effective_constraints(state),
                "current_menu": menu, "menu": menu, "plan_diff": diff, "menu_version": state.menu_version,
                "needs_clarification": intent.needs_clarification or inventory_shortage,
                "conflicts": (base or {}).get("conflicts", []) + ([{
                    "type": "RECIPE_COVERAGE_SHORTAGE",
                    "message": "现有真实菜谱不足以仅用当前食材组成完整正餐",
                }] if inventory_shortage else []),
                "validation": validation, "state_before": state_before, "state_after": state.dump(),
                "constraint_validation": constraint_validation, "previous_menu_validation": previous_validation,
                "qualitative_nutrition": self.qualitative_nutrition.evaluate(self._recipes(new_ids), state.health_goals),
                "active_requirements": [x["message"] for x in state.events if x.get("active", True)],
                "menu_structure": self._menu_structure(new_ids, state),
                "suggestions": self._next_suggestions(state, self._recipes(new_ids))}
        if profile.get("_planning_mode") == "HOUSEHOLD_SHARED_MEAL" or (state.people_count or 0) > 1:
            response.update({
                "participant_count": participant_count,
                "planning_mode": "HOUSEHOLD_SHARED_MEAL",
                "meal_analysis": self._meal_analysis(self._recipes(new_ids), participant_count, state,
                                                    constraint_validation["member_constraints"]["checks"], intake),
                "optimization": (base or {}).get("optimization", {}),
            })
        return response

    def _menu_structure(self, new_ids: list[str], state: ConversationState) -> dict[str, Any]:
        """一桌菜的构成：几荤几素一汤一主食，供前端直接展示。"""
        recipes = self._recipes(new_ids)
        counts: dict[str, int] = {}
        dishes = []
        for recipe in recipes:
            profile = self.book.of(recipe)
            counts[profile.course] = counts.get(profile.course, 0) + 1
            dishes.append({"recipe_id": recipe.recipe_id, "name": recipe.name,
                           "course": profile.course,
                           "course_label": COURSE_LABELS.get(profile.course, "其他")})
        meat = counts.get("MEAT_MAIN", 0) + counts.get("COLD", 0)
        vegetable = counts.get("VEG_SIDE", 0)
        soup = counts.get("SOUP", 0)
        staple = sum(counts.get(course, 0) for course in ("RICE", "NOODLE", "DUMPLING", "BUN", "PORRIDGE"))
        parts = [f"共{len(recipes)}道"]
        if meat:
            parts.append(f"{meat}道荤菜")
        if vegetable:
            parts.append(f"{vegetable}道素菜")
        if soup:
            parts.append(f"{soup}道汤")
        if staple:
            parts.append(f"{staple}道主食")
        return {"people": state.people_count or 1, "meal_type": state.meal_type,
                "total": len(recipes), "meat_count": meat, "vegetable_count": vegetable,
                "soup_count": soup, "staple_count": staple,
                "summary": "·".join(parts), "dishes": dishes}

    @staticmethod
    def _next_suggestions(state: ConversationState, menu: list[Recipe]) -> list[str]:
        """Offer contextual next turns without exposing parser or planner internals."""
        values: list[str] = []
        if menu:
            values.append("只换一道菜")
            values.append("看看还缺哪些食材")
        if state.time_limit is None and state.max_dish_time_minutes is None and state.max_total_time_minutes is None:
            values.append("半小时内做好")
        if not state.excluded_ingredients:
            values.append("我有一种食材不想吃")
        if not state.desired_tastes:
            values.append("口味清淡一点")
        elif any("辣" in str(value) for value in state.desired_tastes):
            values.append("少一点辣")
        if state.menu_history:
            values.append("回到上一版")
        return list(dict.fromkeys(values))[:4]

    def _meal_analysis(self, menu: list[Recipe], participant_count: int,
                        state: ConversationState, validated_members: dict[str, bool] | None = None,
                        intake: dict[str, Any] | None = None) -> dict[str, Any]:
        dish_classification: list[dict[str, Any]] = []
        temperature_classification: list[dict[str, Any]] = []
        method_classification: list[dict[str, Any]] = []
        meat: list[str] = []
        vegetarian: list[str] = []
        hot: list[str] = []
        cold: list[str] = []
        unknown_temperature: list[str] = []
        methods: set[str] = set()

        for recipe in menu:
            animal_evidence = self._animal_ingredient_evidence(recipe)
            dish_type = "MEAT" if animal_evidence else "VEGETARIAN"
            (meat if animal_evidence else vegetarian).append(recipe.name)
            dish_classification.append({
                "recipe_id": recipe.recipe_id,
                "name": recipe.name,
                "category": dish_type,
                "category_label": "荤菜" if animal_evidence else "素菜",
                "evidence": animal_evidence,
            })

            temperature, temperature_evidence = self._temperature_classification(recipe)
            if temperature == "COLD":
                cold.append(recipe.name)
            elif temperature == "HOT":
                hot.append(recipe.name)
            else:
                unknown_temperature.append(recipe.name)
            temperature_classification.append({
                "recipe_id": recipe.recipe_id,
                "name": recipe.name,
                "category": temperature,
                "category_label": {"HOT": "热菜", "COLD": "冷菜", "UNKNOWN": "未识别"}[temperature],
                "evidence": temperature_evidence,
            })

            dish_methods = self._dish_methods(recipe)
            methods.update(dish_methods)
            method_classification.append({
                "recipe_id": recipe.recipe_id,
                "name": recipe.name,
                "methods": dish_methods,
            })
        if validated_members is None:
            validated_members = self.current_validator.validate_members(menu, state)["checks"]
        member_checks = {
            "spicy_option_available": validated_members["spicy_option"],
            "non_spicy_option_available": validated_members["non_spicy_option"],
        }
        qualitative = self.qualitative_nutrition.evaluate(menu, state.health_goals)
        ingredient_reuse = SharedIngredientOptimizer.reuse_coverage(menu)
        if intake is None:
            intake = NutritionCalculator().calculate(menu, diners({}, participant_count, state.participant_contexts),
                                                     state.meal_type)
        return {
            "constraint_satisfaction": all(member_checks.values()),
            "member_checks": member_checks,
            "dish_balance": {
                # 荤菜和素菜采用互斥分类，同一道菜不再被重复计入两边。
                "meat_dish_count": len(meat), "vegetarian_dish_count": len(vegetarian),
                "protein_dish_count": len(meat), "vegetable_dish_count": len(vegetarian),
                "meat_vegetable_ratio": f"{len(meat)}:{len(vegetarian)}",
                "dish_classification": dish_classification,
                "hot_dish_count": len(hot), "cold_dish_count": len(cold),
                "temperature_unknown_count": len(unknown_temperature),
                "hot_cold_ratio": f"{len(hot)}:{len(cold)}",
                "temperature_classification": temperature_classification,
                "cooking_methods": sorted(methods),
                "cooking_method_diversity": len(methods),
                "method_classification": method_classification,
            },
            "ingredient_reuse": {
                **ingredient_reuse,
                "requested": "SHARED_INGREDIENTS" in state.style_preferences,
                "target": .60 if "SHARED_INGREDIENTS" in state.style_preferences else None,
                "minimum_covered_dishes": 2 if "SHARED_INGREDIENTS" in state.style_preferences else None,
                "metric": "菜单中至少共享一种非基础调味食材的菜品覆盖率",
            },
            "nutrition_by_participant": intake["participants"],
            "nutrition_confidence": intake["coverage"],
            "meal_structure": qualitative,
        }

    @staticmethod
    def _animal_ingredient_evidence(recipe: Recipe) -> list[str]:
        """Return concrete animal-ingredient evidence for an exclusive meat/vegetarian split."""
        animal_terms = (
            "猪", "牛", "羊", "鸡", "鸭", "鹅", "鸽", "兔",
            "鱼", "虾", "蟹", "螃蟹", "鱿鱼", "章鱼", "墨鱼", "贝", "蛤", "蚝", "花甲",
            "肉", "排骨", "火腿", "培根", "腊肠", "香肠", "肝", "肚", "蹄", "骨",
        )
        plant_exceptions = ("鸡腿菇", "鸡精", "鱼腥草", "牛蒡", "素鸡", "素肉", "猪油", "牛油", "黄油", "动物油")
        evidence: list[str] = []
        for ingredient in recipe.ingredients:
            name = ingredient.canonical_name or ingredient.raw_name
            if not name or any(exception in name for exception in plant_exceptions):
                continue
            if any(name == term or name.startswith(term) for term in SharedIngredientOptimizer.pantry_terms):
                continue
            if any(term in name for term in animal_terms):
                evidence.append(name)
        return list(dict.fromkeys(evidence))

    @staticmethod
    def _temperature_classification(recipe: Recipe) -> tuple[str, list[str]]:
        return temperature(recipe)

    @staticmethod
    def _dish_methods(recipe: Recipe) -> list[str]:
        # 以结构化步骤为主，仅从菜名补足明确方式；不把“烧热锅”“拌匀”等准备动作误计为烹饪方式。
        vocabulary = ("蒸", "煮", "炒", "炖", "焖", "烤", "煎", "炸", "烧", "焗", "汆", "烫", "煲", "拌")
        return list(dict.fromkeys([
            *[method for method in recipe.cooking_methods if method],
            *[method for method in vocabulary if method in recipe.name],
        ]))

    def _invalid_ids(self, menu: list[Recipe], profile: dict[str, Any], state: ConversationState) -> set[str]:
        allergens = [str(x) for x in profile.get("过敏食材", [])]
        return {recipe.recipe_id for recipe in menu if AllergenValidator.validate(recipe, allergens)
                or any(self.recommender._has_ingredient(recipe, x) for x in state.excluded_ingredients)
                or any(x in recipe.taste_tags or x in (recipe.labels_raw or "") for x in state.excluded_tastes)
                or (state.time_limit is not None and recipe.estimated_cooking_time > state.time_limit)}

    def _intent_targets(self, intent: ConversationIntent, menu: list[Recipe]) -> set[str]:
        names = set(intent.target_recipe_names)
        return {x.recipe_id for x in menu if x.recipe_id in intent.target_recipe_ids or x.name in names}

    @staticmethod
    def _dish_group_adjustment_ids(menu: list[Recipe], state: ConversationState) -> set[str]:
        """Legacy category caps are MAX constraints; never add a dish to reach the cap."""
        invalid: set[str] = set()
        for group, expected in state.dish_group_counts.items():
            matching = [recipe for recipe in menu if recipe_matches_dish_group(recipe, group)]
            if len(matching) > expected:
                invalid.update(recipe.recipe_id for recipe in matching[expected:])
        return invalid

    def _filter_dish_group_candidates(
        self,
        candidate_ids: list[str],
        old_menu: list[Recipe],
        invalid_ids: set[str],
        state: ConversationState,
    ) -> list[str]:
        if not state.dish_group_counts:
            return candidate_ids
        kept = [recipe for recipe in old_menu if recipe.recipe_id not in invalid_ids]
        counts = {
            group: sum(recipe_matches_dish_group(recipe, group) for recipe in kept)
            for group in state.dish_group_counts
        }
        kept_ids = {recipe.recipe_id for recipe in kept}
        filtered: list[str] = []
        for recipe_id in candidate_ids:
            if recipe_id in invalid_ids:
                continue
            if recipe_id in kept_ids:
                filtered.append(recipe_id)
                continue
            recipe = self.repository.get(recipe_id)
            if recipe is None:
                continue
            exceeds = any(
                recipe_matches_dish_group(recipe, group) and counts[group] >= expected
                for group, expected in state.dish_group_counts.items()
            )
            if exceeds:
                continue
            filtered.append(recipe_id)
            for group in state.dish_group_counts:
                if recipe_matches_dish_group(recipe, group):
                    counts[group] += 1
        return filtered

    def _cardinality_adjustment_ids(self, menu: list[Recipe], state: ConversationState) -> set[str]:
        invalid: set[str] = set()
        for raw in state.count_constraints:
            record = ConstraintRecord.model_validate(raw)
            if record.target_type.value == "DISH":
                continue
            matching = [recipe for recipe in menu if count_target_matches(
                recipe, record.target_type.value, record.target, self.ontology,
            )]
            expected = constraint_int_value(record.value)
            if record.type in {ConstraintKind.MAX_COUNT, ConstraintKind.EXACT_COUNT} and len(matching) > expected:
                invalid.update(recipe.recipe_id for recipe in matching[expected:])
            if record.type in {ConstraintKind.MIN_COUNT, ConstraintKind.EXACT_COUNT} and len(matching) < expected:
                if state.dish_count and len(menu) < state.dish_count:
                    # 桌上还有空位：缺的那道直接补进来，不用为了腾位子把别的菜踢掉。
                    continue
                shortage = expected - len(matching)
                replaceable = [recipe for recipe in reversed(menu)
                               if recipe.recipe_id not in invalid and recipe not in matching]
                invalid.update(recipe.recipe_id for recipe in replaceable[:shortage])
        return invalid

    def _filter_cardinality_candidates(
        self,
        candidate_ids: list[str],
        old_menu: list[Recipe],
        invalid_ids: set[str],
        state: ConversationState,
    ) -> list[str]:
        records = [ConstraintRecord.model_validate(item) for item in state.count_constraints]
        records = [item for item in records if item.target_type.value != "DISH"]
        if not records:
            return candidate_ids
        kept = [recipe for recipe in old_menu if recipe.recipe_id not in invalid_ids]
        counts = {
            item.constraint_id: sum(count_target_matches(
                recipe, item.target_type.value, item.target, self.ontology,
            ) for recipe in kept)
            for item in records
        }
        accepted: list[str] = []
        for recipe_id in candidate_ids:
            recipe = self.repository.get(recipe_id)
            if recipe is None or recipe_id in invalid_ids:
                continue
            blocked = False
            for record in records:
                matches = count_target_matches(recipe, record.target_type.value, record.target, self.ontology)
                if (matches and record.type in {ConstraintKind.MAX_COUNT, ConstraintKind.EXACT_COUNT}
                        and counts[record.constraint_id] >= constraint_int_value(record.value)):
                    blocked = True
                    break
            if blocked:
                continue
            accepted.append(recipe_id)
        shortages = [record for record in records if record.type in {ConstraintKind.MIN_COUNT, ConstraintKind.EXACT_COUNT}
                     and counts[record.constraint_id] < constraint_int_value(record.value)]
        if shortages:
            def satisfies_shortage(recipe_id: str) -> bool:
                recipe = self.repository.get(recipe_id)
                return bool(recipe and any(count_target_matches(
                    recipe, record.target_type.value, record.target, self.ontology,
                ) for record in shortages))

            accepted.sort(key=lambda recipe_id: not satisfies_shortage(recipe_id))
        return accepted

    def _repair_cardinality(self, menu: list[Recipe], candidates: list[Recipe],
                            state: ConversationState, protected_ids: set[str]) -> list[Recipe]:
        result = list(menu)
        for raw in state.count_constraints:
            record = ConstraintRecord.model_validate(raw)
            if record.target_type.value == "DISH":
                continue
            expected = constraint_int_value(record.value)

            def matches(recipe: Recipe, target_type: str = record.target_type.value,
                        target: str = record.target) -> bool:
                return count_target_matches(recipe, target_type, target, self.ontology)

            matching_indexes = [index for index, recipe in enumerate(result) if matches(recipe)]
            if record.type in {ConstraintKind.MAX_COUNT, ConstraintKind.EXACT_COUNT}:
                for index in matching_indexes[expected:]:
                    candidate = next((item for item in candidates if item not in result and not matches(item)), None)
                    if candidate is not None:
                        result[index] = candidate
            if record.type in {ConstraintKind.MIN_COUNT, ConstraintKind.EXACT_COUNT}:
                while sum(matches(recipe) for recipe in result) < expected:
                    candidate = next((item for item in candidates if item not in result and matches(item)), None)
                    replaceable = [index for index, recipe in enumerate(result)
                                   if not matches(recipe) and recipe.recipe_id not in protected_ids]
                    if candidate is None or not replaceable:
                        break
                    result[replaceable[-1]] = candidate
        return result

    def _minimal_required_edits(self, menu: list[Recipe], state: ConversationState) -> int:
        target_count = state.dish_count or len(menu)
        required = abs(target_count - len(menu))
        required = max(
            required,
            len(self.current_validator.validate(menu, state.profile_context, state).invalid_recipe_ids),
        )
        missing_ingredients = sum(
            not any(self.recommender._has_ingredient(recipe, target) for recipe in menu)
            for target in state.desired_ingredients
        )
        required = max(required, missing_ingredients)
        if any(
            not any(self.current_validator.supports_style(recipe, style) for recipe in menu)
            for style in state.style_preferences if style in STYLE_LABELS
        ):
            required = max(required, 1)
        for raw in state.count_constraints:
            record = ConstraintRecord.model_validate(raw)
            if record.target_type.value == "DISH":
                actual = len(menu)
            else:
                actual = sum(count_target_matches(
                    recipe, record.target_type.value, record.target, self.ontology,
                ) for recipe in menu)
            expected = constraint_int_value(record.value)
            if record.type == ConstraintKind.MAX_COUNT:
                required = max(required, max(0, actual - expected))
            elif record.type == ConstraintKind.MIN_COUNT:
                required = max(required, max(0, expected - actual))
            else:
                required = max(required, abs(actual - expected))
        return required

    @staticmethod
    def _reason_codes(intent: ConversationIntent, menu: list[Recipe], state: ConversationState) -> list[str]:
        codes: list[str] = []
        if state.excluded_categories:
            codes.append("REPLACE_CATEGORY_EXCLUDED")
        if state.count_constraints:
            codes.append("REPLACE_COUNT_OVERFLOW")
        if intent.action in {IntentAction.REPLACE_ONE, IntentAction.REPLACE_SPECIFIC_DISH}:
            codes.append("REPLACE_USER_REJECTION")
        if not codes and menu:
            codes.append("KEEP_ALREADY_VALID")
        return codes

    @staticmethod
    def _hard_commit_passed(validation: dict[str, Any]) -> bool:
        blocking_types = {"ALLERGEN", "EXCLUDE_TASTE", "EXCLUDE_INGREDIENT", "EXCLUDE_CATEGORY", "EXCLUDED_CUISINE", "MEAL_TYPE", "HOT_SERVING"}
        hard_dishes_pass = all(
            not any(item.get("type") in blocking_types for item in dish.get("violations", []))
            for dish in validation.get("dish_results", [])
        )
        member = validation.get("member_constraints", {}) or {}
        member_checks = member.get("checks", {}) or {}
        return bool(
            hard_dishes_pass
            and validation.get("recommendation_eligibility_passed", True)
            and validation.get("desired_tastes_passed", True)
            and validation.get("count_constraints_passed", True)
            and validation.get("dish_count_passed", True)
            and validation.get("menu_blueprint", {}).get("passed", True)
            and all(member_checks.get(key, True) for key in ("restricted_member_option", "spicy_option", "non_spicy_option"))
            and all(group["passed"] for group in validation.get("choice_groups", []))
            and validation.get("ingredient_reuse_passed", True)
            and validation.get("total_time_passed", True)
        )

    def _replacement_slot(
        self,
        menu: list[Recipe],
        intent: ConversationIntent,
        state: ConversationState,
    ) -> str:
        protected: set[str] = set()
        for target in (*state.desired_ingredients, *state.available_ingredients):
            supporters = [recipe for recipe in menu if self.recommender._has_ingredient(recipe, target)]
            if len(supporters) == 1:
                protected.add(supporters[0].recipe_id)
        for choice_group in state.choice_groups:
            supporters = [recipe for recipe in menu if any(
                self.current_validator.matches_choice_ingredient(recipe, str(value))
                for value in choice_group.get("values", [])
            )]
            if len(supporters) == 1:
                protected.add(supporters[0].recipe_id)
        for style in sorted(state.style_preferences & STYLE_LABELS.keys()):
            supporters = [
                recipe for recipe in menu if self.current_validator.supports_style(recipe, style)
            ]
            if len(supporters) == 1:
                protected.add(supporters[0].recipe_id)
        replaceable = [recipe for recipe in reversed(menu) if recipe.recipe_id not in protected]
        for recipe in replaceable:
            if intent.include_tastes and self._swap_role(recipe) in {"MEAT_MAIN", "VEG_SIDE"} and not any(matches_taste(recipe, x) for x in intent.include_tastes):
                return recipe.recipe_id
            if intent.include_ingredients and not any(self.recommender._has_ingredient(recipe, x) for x in intent.include_ingredients):
                return recipe.recipe_id
        # 没有指名换哪道时，先换主菜位：主食、汤、素菜是整桌的骨架，
        # 用户说"主菜想吃鱼"却把米饭换掉，等于没听懂。
        slot_order = {"MEAT_MAIN": 0, "COLD": 1, "VEG_SIDE": 2, "SOUP": 3}

        def slot_rank(recipe: Recipe) -> int:
            return slot_order.get(self.book.of(recipe).course, 9)

        candidates = sorted(replaceable, key=slot_rank)
        return (candidates[0] if candidates else menu[-1]).recipe_id

    def _fold_dish_form_requests(self, state: ConversationState) -> ConversationState:
        """把"白粥/包子/面条"这类点名菜品从"指定食材"挪到"指定形态"。

        用户说"配白粥喝"，语义解析很容易把它当成一个食材名；可菜谱里的食材写的是
        "大米"，没有任何一道菜的配料叫"白粥"，硬按食材校验就会永远无解，
        最后只能回一句"放宽一项偏好"。归到形态上，主食位就会真的上一碗粥。
        """
        if not state.desired_ingredients:
            return state
        keep: set[str] = set()
        moved: dict[str, str] = {}
        for item in state.desired_ingredients:
            text = "".join(str(item).split())
            course = next((course for course, words in FORM_REQUEST_COURSES.items()
                           if any(text == word or (len(text) <= 5 and text.endswith(word)) for word in words)), None)
            if course is None:
                keep.add(item)
            else:
                moved[course] = str(item)
        if moved:
            state.desired_ingredients = keep
            state.desired_dish_types = set(state.desired_dish_types) | set(moved)
        return state

    def _requested_forms(self, state: ConversationState) -> set[str]:
        """本轮句子或已确认的显式诉求里点名过的菜品形态。"""
        text = getattr(self, "_current_message", "") or ""
        text += "|" + "|".join(sorted(state.desired_ingredients))
        text += "|" + "|".join(sorted(state.desired_dish_types))
        forms: set[str] = set()
        for course, words in REQUESTED_FORM_WORDS.items():
            if any(word in text for word in words):
                forms.add(course)
        return forms

    def _meal_form_allowed(self, recipe: Recipe, state: ConversationState) -> bool:
        """午晚餐默认不上包子、馒头、粥、面包、甜点，除非用户点名。

        企业题库的 label 把很多早餐点心也标成了"晚餐"，不能直接信 label，
        要看菜品自身形态（data/recipe_profiles.json）。
        """
        meal = state.meal_type
        course = self.book.of(recipe).course
        if (state.menu_blueprint.get("NON_SOUP") and state.menu_blueprint.get("SOUP")
                and course == "SOUP" and any(s in recipe.ingredients_raw for s in ("冰糖", "红糖", "蜂蜜", "白糖", "砂糖"))
                and ("FRUIT" in self.qualitative_nutrition.categories(recipe)
                     or any(s in recipe.name for s in ("银耳", "雪耳", "桃胶", "莲子", "红枣", "绿豆", "甜羹", "糖水")))
                and not any(s in recipe.ingredients_raw for s in ("盐", "高汤", "排骨", "鸡肉", "瘦肉"))
                and "甜" not in state.desired_tastes
                and not any(self.recommender._has_ingredient(recipe, item) for item in state.desired_ingredients)):
            return False
        if "LOW_COMPLEXITY" in state.style_preferences and not simple_preparation(recipe):
            return False
        requested = self._requested_forms(state)
        if course == "OTHER":
            # 原料、酱料、设备程序不是一道菜，任何餐次都不上桌。
            return course in requested
        if not meal or meal == "早餐" or (meal == "夜宵" and self.current_validator.fits_meal(recipe, meal)):
            return True
        if course not in DINNER_FORBIDDEN_COURSES:
            return True
        return course in requested

    @staticmethod
    def _effective_dish_count(state: ConversationState) -> int:
        """这一轮实际会端几道菜。

        "十分钟弄好"时三道菜必然凑不出蛋白，只能在组菜阶段降到两道；
        但候选过滤发生在这之前，如果还按三道扣并行时间（10-2×3=4 分钟），
        连 5 分钟的蒸蛋都会被提前筛掉，最后只剩现成点心。
        """
        count = state.dish_count or 3
        limit = state.max_total_time_minutes
        if limit and limit <= 15 and count > 2 and not state.menu_blueprint:
            return 2
        return count

    @staticmethod
    def _recent_recipe_counts(profile: dict[str, Any], state: ConversationState) -> dict[str, int]:
        """提取账号近期推荐频次（自动排除当前会话菜品，保证同会话多轮最小修改与评测无历史零影响）。"""
        raw = profile.get("_recent_recipe_counts")
        if not isinstance(raw, dict) or not raw:
            return {}
        session_ids = set(state.current_menu)
        for snap in state.menu_history:
            session_ids.update(snap)
        counts: dict[str, int] = {}
        for recipe_id, count in raw.items():
            rid = str(recipe_id)
            try:
                times = int(count)
            except (TypeError, ValueError):
                continue
            if rid and times > 0 and rid not in session_ids:
                counts[rid] = times
        return counts

    def _rank_candidates(self, ids: list[str], intent: ConversationIntent, state: ConversationState,
                         profile: dict[str, Any]) -> list[str]:
        recipes = self._without_swapped_dishes(self._recipes(ids), state)
        total_cap = (state.max_total_time_minutes - max(0, self._effective_dish_count(state) - 1) * 3
                     if state.max_total_time_minutes is not None else None)
        condiment_suffixes = ("酱", "蘸料", "调味汁", "油醋汁", "辣椒油")
        specifically_requested = set(intent.include_ingredients) | set(state.desired_ingredients)
        allowed = [x for x in recipes if self.recommender._is_recommendable(x)
                   and self.current_validator.validate([x], profile, state).passed
                   and not x.name.endswith(condiment_suffixes)
                   and self._meal_form_allowed(x, state)
                   and (not RecommendationEligibilityPolicy.is_beverage(x)
                        or any(self.recommender._has_ingredient(x, item) for item in specifically_requested))
                   and (not RecommendationEligibilityPolicy.is_dessert(x)
                        or any(self.recommender._has_ingredient(x, item) for item in specifically_requested))
                   and (total_cap is None or x.estimated_cooking_time <= total_cap)]
        unique_allowed: list[Recipe] = []
        seen_names: set[str] = set()
        for recipe in allowed:
            normalized_name = "".join(recipe.name.split()).casefold()
            if normalized_name in seen_names:
                continue
            seen_names.add(normalized_name)
            unique_allowed.append(recipe)
        allowed = unique_allowed
        wanted_tastes = intent.include_tastes or sorted(state.desired_tastes)
        wanted_ingredients = intent.include_ingredients or sorted(state.desired_ingredients)
        # "第二道换成鱼"这种句子没有"想吃"这类触发词，句式解析抓不到食材，
        # 但"鱼"本身是明确的指向，排序时必须把它顶上来，否则换出来的是面。
        message_text = getattr(self, "_current_message", "") or ""
        ontology = getattr(self.current_validator, "ontology", None)
        wanted_categories = ([category for category, _ in ontology.detect_mentions(message_text)]
                             if ontology is not None and message_text else [])

        dish_styles = state.style_preferences & STYLE_LABELS.keys()
        cuisine = preferred_cuisine(state.style_preferences)

        def score(recipe: Recipe) -> int:
            value = 10 * sum(matches_taste(recipe, taste) for taste in wanted_tastes)
            value += 10 * sum(self.recommender._has_ingredient(recipe, x) for x in wanted_ingredients)
            if wanted_categories:
                value += 12 * sum(ontology.matches(recipe, category) for category in wanted_categories)
            for group in state.choice_groups:
                if group.get("operator") == "ANY_OF" and any(
                    self.current_validator.matches_choice_ingredient(recipe, str(target)) for target in group.get("values", [])
                ):
                    value += 20
            if "LOW_COMPLEXITY" in state.style_preferences: value += max(0, 30-recipe.estimated_cooking_time)//5
            value += 8 * sum(self.current_validator.supports_style(recipe, style) for style in dish_styles)
            if cuisine and self.current_validator.supports_style(recipe, cuisine):
                value += 48
            if "MILD_SIDE_DISH" in state.style_preferences and RecommendationEligibilityPolicy.is_side_dish(recipe):
                value += 8 if self.current_validator.spicy.evaluate(recipe)[0] else -12
                value += 4 * self.current_validator.supports_style(recipe, "LIGHT")
            if "SOUP" in state.desired_dish_types and RecommendationEligibilityPolicy.is_soup(recipe): value += 12
            if "NOODLE" in state.desired_dish_types and RecommendationEligibilityPolicy.is_noodle(recipe): value += 12
            if "SIDE_DISH" in state.desired_dish_types and RecommendationEligibilityPolicy.is_side_dish(recipe): value += 6
            if state.available_ingredients:
                matched = sum(self.recommender._has_ingredient(recipe, x) for x in state.available_ingredients)
                value += 18 * matched
                # 现有食材全用上的菜是"真的能立刻做"，额外加成；
                # 一样都用不上的菜要明确压下去，否则"优先用现有食材"只是嘴上说说。
                value += 15 if matched == len(state.available_ingredients) else 0
                if not matched:
                    value -= 10
            if state.meal_type:
                value += 30 if self.current_validator.fits_meal(recipe, state.meal_type) else (2 if not recipe.meal_tags else -30)
            value += 40 * sum(
                recipe_matches_dish_group(recipe, group)
                for group, expected in state.dish_group_counts.items() if expected > 0
            )
            return value
        recent_counts = self._recent_recipe_counts(profile, state)
        if not recent_counts:
            return [x.recipe_id for x in sorted(allowed, key=lambda x: (-score(x), ids.index(x.recipe_id)))]

        def ranked_key(recipe: Recipe) -> tuple[int, int, int]:
            recent = recent_counts.get(recipe.recipe_id, 0)
            # 温和软降权：出现 1 次扣 6 分、多次封顶扣 12 分，优先轮换同档次高分新菜且绝不压过硬偏好/餐次/冰箱匹配。
            soft_penalty = min(recent, 2) * 6
            return (-(score(recipe) - soft_penalty), recent, ids.index(recipe.recipe_id))

        return [x.recipe_id for x in sorted(allowed, key=ranked_key)]

    def _menu_satisfies(self, menu: list[Recipe], intent: ConversationIntent) -> bool:
        base = (not intent.include_ingredients or all(any(self.recommender._has_ingredient(x, target) for x in menu)
                                                      for target in intent.include_ingredients)) and (
            not intent.include_tastes or all(any(matches_taste(x, target) for x in menu)
                                             for target in intent.include_tastes))
        if not base:
            return False
        return all(any(self.current_validator.supports_style(recipe, style) for recipe in menu)
                   for style in intent.style_preferences if style in STYLE_LABELS)

    def _effective_query(self, state: ConversationState, message: str) -> str:
        style_terms = {
            "LOW_COMPLEXITY": "简单快手", "HOME_STYLE": "家常", "LIGHT_FRESH": "清爽",
            "BLOOD_QI_SUPPORT": "补气血", "SHARED_INGREDIENTS": "食材共用", "SOFT_TEXTURE": "软烂",
            "WARM_STOMACH": "暖胃", "LIGHT": "清淡", "BALANCED": "营养均衡",
            "MILD_SIDE_DISH": "清淡不抢味的小菜", "PRESENTABLE": "适合精致摆盘",
            "HOSTING": "宴客菜", "WESTERN_STYLE": "西式风味", "CHINESE_STYLE": "中式风味",
            "PACKABLE": "适合携带",
        }
        style_query = " ".join(style_terms.get(value, value) for value in state.style_preferences)
        chunks = [message, state.meal_type or "", " ".join(state.health_goals), style_query]
        chunks += [f"想吃{x}" for x in state.desired_ingredients]
        chunks += [f"不想吃{x}" for x in state.excluded_ingredients]
        if state.available_ingredients:
            prefix = "只能使用" if state.ingredient_policy == "ONLY_AVAILABLE" else "优先使用"
            chunks.append(prefix + "、".join(state.available_ingredients))
        for group in state.choice_groups:
            if group.get("operator") == "ANY_OF":
                chunks.append("或".join(str(value) for value in group.get("values", [])) + "任选一个")
        if state.desired_dish_types:
            chunks.append("菜品类型" + "、".join(sorted(state.desired_dish_types)))
        if state.menu_blueprint:
            chunks.append("菜单结构" + "、".join(f"{role}{count}" for role, count in state.menu_blueprint.items()))
        if state.dish_group_counts:
            chunks.append("同类菜数量" + "、".join(
                f"{group}最多{count}道" for group, count in sorted(state.dish_group_counts.items())
            ))
        if state.excluded_categories:
            chunks.append("不要" + "、".join(self.ontology.label(value)
                                               for value in sorted(state.excluded_categories)))
        if state.people_count:
            chunks.append(f"{state.people_count}人用餐")
        if state.member_constraints:
            chunks.append("成员口味" + "、".join(sorted(state.member_constraints)))
        if state.max_dish_time_minutes: chunks.append(f"每道{state.max_dish_time_minutes}分钟内")
        if state.max_total_time_minutes: chunks.append(f"整体{state.max_total_time_minutes}分钟内")
        if state.sweetness_level: chunks.append("别太甜")
        return " ".join(x for x in chunks if x)

    @staticmethod
    def _effective_constraints(state: ConversationState) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for item in state.active_constraints:
            kind = str(item.get("type", ""))
            entity = str(item.get("target_type", ""))
            display_type = kind
            if kind in {"INCLUDE", "EXCLUDE"} and entity in {"INGREDIENT", "TASTE", "FOOD_CATEGORY"}:
                display_type = f"{kind}_{entity}"
            elif kind == "SET":
                display_type = {
                    "STYLE": "STYLE", "HEALTH_ATTRIBUTE": "HEALTH_GOAL",
                    "MEAL_TYPE": "MEAL_TYPE", "TIME": str(item.get("target", "TIME")),
                    "SWEETNESS": "SWEETNESS", "PEOPLE_COUNT": "PEOPLE_COUNT",
                }.get(entity, kind)
            result.append({
                "constraint_id": item.get("constraint_id"),
                "type": display_type,
                "target_type": entity,
                "target": item.get("target"),
                "value": item.get("value") if item.get("value") is not None else item.get("target"),
                "label": item.get("label"),
                "active": True,
                "source": "conversation",
                "removable": True,
            })
        tracked = {(str(item.get("target_type")), str(item.get("target")))
                   for item in state.active_constraints}
        for kind, values in (("INCLUDE_INGREDIENT", state.desired_ingredients), ("EXCLUDE_INGREDIENT", state.excluded_ingredients),
                             ("INCLUDE_TASTE", state.desired_tastes), ("EXCLUDE_TASTE", state.excluded_tastes),
                             ("HEALTH_GOAL", state.health_goals), ("STYLE", state.style_preferences)):
            entity = {"INCLUDE_INGREDIENT": "INGREDIENT", "EXCLUDE_INGREDIENT": "INGREDIENT",
                      "INCLUDE_TASTE": "TASTE", "EXCLUDE_TASTE": "TASTE",
                      "HEALTH_GOAL": "HEALTH_ATTRIBUTE", "STYLE": "STYLE"}[kind]
            result.extend({"type": kind, "value": x, "active": True, "source": "conversation",
                           **({"label": STYLE_LABELS[x]} if kind == "STYLE" and x in STYLE_LABELS else {})}
                          for x in sorted(values) if (entity, str(x)) not in tracked)
        if state.meal_type and ("MEAL_TYPE", "MEAL_TYPE") not in tracked:
            result.append({"type": "MEAL_TYPE", "value": state.meal_type, "active": True, "source": "conversation"})
        if state.max_dish_time_minutes and ("TIME", "MAX_DISH_TIME") not in tracked:
            result.append({"type": "MAX_DISH_TIME", "value": state.max_dish_time_minutes, "tolerance": state.time_tolerance_minutes, "active": True, "source": "conversation"})
        if state.max_total_time_minutes and ("TIME", "MAX_TOTAL_TIME") not in tracked:
            result.append({"type": "MAX_TOTAL_TIME", "value": state.max_total_time_minutes, "active": True, "source": "conversation"})
        if state.sweetness_level and ("SWEETNESS", "SWEETNESS") not in tracked:
            result.append({"type": "SWEETNESS", "value": "不过甜", "active": True, "source": "conversation"})
        if state.people_count: result.append({"type": "PEOPLE_COUNT", "value": state.people_count, "active": True, "source": "conversation"})
        if state.available_ingredients:
            result.append({"type": "AVAILABLE_INGREDIENTS", "value": list(state.available_ingredients),
                           "operator": state.ingredient_policy or "PREFER_AVAILABLE", "active": True,
                           "source": "conversation"})
        result.extend({"type": "CHOICE_GROUP", "value": group, "active": True, "source": "conversation"}
                      for group in state.choice_groups)
        if state.menu_blueprint:
            result.append({"type": "MENU_BLUEPRINT", "value": dict(state.menu_blueprint),
                           "active": True, "source": "conversation"})
        result.extend({"type": "MEMBER_CONSTRAINT", "value": x, "active": True, "source": "conversation"}
                      for x in sorted(state.member_constraints))
        return result

    def _recipes(self, ids: list[str]) -> list[Recipe]:
        return [x for recipe_id in ids if (x := self.repository.get(recipe_id)) is not None]

    def _without_swapped_dishes(self, pool: list[Recipe], state: ConversationState) -> list[Recipe]:
        """按本餐已提交的换菜记录去重，同名菜的不同来源也一起排除。"""
        removed_ids: set[str] = set()
        next_menu = state.current_menu
        for version in reversed(state.menu_history):
            previous_menu = version["menu"]
            if (version.get("delta") or {}).get("taste_change") or version.get("reason") in {
                IntentAction.REPLACE_ONE, IntentAction.REPLACE_SPECIFIC_DISH, IntentAction.REPLACE_MATCHING_DISHES,
                IntentAction.REJECT_DISH, IntentAction.REJECT_PLAN, IntentAction.REPLAN_ALL, IntentAction.REMOVE_DISH,
            }:
                removed_ids.update(set(previous_menu).difference(next_menu))
            next_menu = previous_menu
        if not removed_ids:
            return pool
        name = RecommendationEligibilityPolicy.normalized_name
        removed_names = {name(recipe) for recipe in self._recipes(list(removed_ids))}
        return [recipe for recipe in pool if name(recipe) not in removed_names]

    def _structural_pool(self, candidate_ids: list[str], head: int = 400,
                         per_course: int = 40) -> list[Recipe]:
        """相关度前列 + 每个菜品角色各补若干代表，保证任何结构都凑得齐。"""
        recipes = self._recipes(candidate_ids[:head])
        seen = {recipe.recipe_id for recipe in recipes}
        filled: dict[str, int] = {}
        for recipe_id in candidate_ids[head:]:
            recipe = self.repository.get(recipe_id)
            if recipe is None or recipe.recipe_id in seen:
                continue
            course = self.book.of(recipe).course
            if filled.get(course, 0) >= per_course:
                continue
            filled[course] = filled.get(course, 0) + 1
            seen.add(recipe.recipe_id)
            recipes.append(recipe)
        return recipes

    def _allowed_recipes(self, pool: list[Recipe], profile: dict[str, Any],
                         state: ConversationState, cap: int = 0) -> list[Recipe]:
        """兜底池也要过一遍安全与场景校验，否则会把"冰箱里没有的菜"塞回菜单。"""
        pool = self._without_swapped_dishes(pool, state)
        result = [recipe for recipe in pool
                  if self._meal_form_allowed(recipe, state)
                  and self.current_validator.validate([recipe], profile, state).passed]
        recent_counts = self._recent_recipe_counts(profile, state)
        if recent_counts:
            result.sort(key=lambda recipe: recent_counts.get(recipe.recipe_id, 0))
        return result[:cap] if cap else result

    def _select_initial(self, candidate_ids: list[str], state: ConversationState,
                        profile: dict[str, Any] | None = None) -> list[str]:
        """按餐桌结构组菜：几个荤菜、几个素菜、一个汤，而不是按相关性凑够数量。"""
        count = state.dish_count or 3
        # "十分钟弄好"却要三道菜，能对上的只有现成点心：蒸饺、烧麦、葱油饼端上来，
        # 一顿早餐一个蛋白都没有。时间紧到这一步，宁可少上一道，也要保证有主食有蛋白。
        count = self._effective_dish_count(state)
        time_limit = state.max_total_time_minutes
        if time_limit and count != (state.dish_count or 3):
            state.dish_count = count
        candidates = self._structural_pool(candidate_ids)
        if "MEMBER_NO_SPICY" in state.member_constraints and "MEMBER_SPICY" not in state.member_constraints:
            # 只有人不能吃辣、没人要吃辣时，整桌就按不辣配。桌上有小孩时，
            # 端一道剁椒鱼过去等于让一家人没法一起吃。
            mild = [recipe for recipe in candidates if self.current_validator.spicy.evaluate(recipe)[0]]
            if len(mild) >= count:
                candidates = mild
        if not candidates:
            return []
        profile = profile or {}
        # 用户点名要吃的食材必须先落位，不能被结构挤掉。
        # 但"落位"不能越过安全线：只能说用现有食材时，含冰箱里没有的东西就得换一道。
        allowed = [recipe for recipe in candidates
                   if self.current_validator.validate([recipe], profile, state).passed]
        covered: set[str] = set()
        for recipe in allowed:
            covered |= self.qualitative_nutrition.categories(recipe)
        cannot_fill = len(allowed) < count + 2 or bool({"STAPLE", "PROTEIN", "VEGETABLE"} - covered)
        if cannot_fill:
            if state.ingredient_policy == "ONLY_AVAILABLE":
                # 用户说的是"只能用这些"，那就不能偷偷放宽成"优先使用"再端上一桌用不到的菜来凑数。
                # 正确做法是：菜单只从真正做得出来的菜里组，缺口交给校验层如实说明还缺哪一样，
                # 由 formatter 问一句"要不要允许补充一种常见食材"。
                candidates = list(allowed)
                if not candidates:
                    return []
                count = max(2, min(count, len(allowed)))
                state.dish_count = count
            else:
                # 只是"优先用现有食材"时不必收窄菜数，但要把做得出来的菜顶到最前面，
                # 否则"优先"在结构组菜里形同虚设（用户明说了冰箱里有什么，端上来的菜却一样没用）。
                order = {recipe.recipe_id: index for index, recipe in enumerate(allowed)}
                candidates = sorted(candidates, key=lambda recipe: order.get(recipe.recipe_id, len(order)))
                # 池子撑不起这么多道菜时按实际能做出来的数量收，别硬凑（夜宵这类窄场景尤其如此）。
                count = max(2, min(count, len(allowed) or count))
                state.dish_count = count
        pinned: list[Recipe] = []
        for ingredient in sorted(state.desired_ingredients):
            match = next((recipe for recipe in allowed
                          if recipe not in pinned and self.recommender._has_ingredient(recipe, ingredient)), None)
            if match is not None:
                pinned.append(match)
        for group in state.choice_groups:
            if group.get("operator") != "ANY_OF":
                continue
            match = next((recipe for recipe in allowed if recipe not in pinned and any(
                self.current_validator.matches_choice_ingredient(recipe, str(target)) for target in group.get("values", [])
            )), None)
            if match is not None:
                pinned.append(match)
        diet = getattr(self.current_validator, "diet", None)
        goals = diet.goals(profile, state) if diet is not None else set()
        people = state.people_count or 1
        blueprint = dict(state.menu_blueprint or {})
        structured = bool(blueprint.get("NOODLE") or blueprint.get("SIDE_DISH"))
        if structured:
            # "今晚想吃面，配个小菜"：结构是用户自己定的，先把他点名的面和小菜落位，
            # 再按他的结构收菜数，不能套默认的一荤一素一汤一饭把他要的东西挤掉。
            allowed = self._with_blueprint_pool(allowed, blueprint, profile, state)
            pinned = self._blueprint_pins(allowed, blueprint) + pinned
        # 用户明说"不要汤/不喝汤/别做汤"时压掉汤位（否则模板永远带一道汤）
        _last_msg = ""
        for _ev in reversed(list(getattr(state, "events", []) or [])):
            if isinstance(_ev, dict) and _ev.get("message"):
                _last_msg = str(_ev["message"])
                break
        _no_soup = bool(re.search(r"(?:不要|不用|不喝|别做|别上|去掉|不加|免了?)(?:个|碗|道)?(?:汤|汤羹)", _last_msg))
        if _no_soup and not blueprint.get("SOUP"):
            blueprint.pop("SOUP", None)
        slots = build_slots(people, state.meal_type,
                            wants_staple=bool(state.desired_dish_types & {"NOODLE", "STAPLE"}),
                            wants_soup=False if (state.no_soup or _no_soup) else None,
                            requested_forms=self._requested_forms(state),
                            blueprint=blueprint)
        if (not blueprint and preferred_cuisine(state.style_preferences) == "WESTERN_STYLE"
                and any(self.book.of(r).course == "COLD" and "沙拉" in r.name
                        and "VEGETABLE" in self.qualitative_nutrition.categories(r) for r in allowed)):
            slots = [replace(slot, course="COLD", allow=("COLD", "VEG_SIDE")) if slot.course == "VEG_SIDE"
                     else slot for slot in slots]
        if structured:
            slot_total = sum(slot.count for slot in slots)
            if slot_total:
                count = min(count, slot_total)
                state.dish_count = count
        else:
            slots = fit_slots(slots, count)
            # "四菜一汤"是 5 道：模板只给 4 个位子，必须按蓝图把汤位和菜位补出来，
            # 否则会出现"答应四菜一汤、端上来四个菜没有汤"。
            slots = grow_slots(slots, count, need_soup=bool(blueprint.get("SOUP")))
        styles = state.style_preferences & STYLE_LABELS.keys()
        if (state.meal_type == "早餐" and time_limit and time_limit <= 15 and count == 2
                and not pinned and not blueprint and not self._requested_forms(state)):
            # 一碗含蛋白质的粥饭已经占了主食位，剩下的一道可以留给快手蔬菜。
            staple = next((r for r in allowed if "早餐" in r.meal_tags and is_primary_staple(r)
                           and "PROTEIN" in self.qualitative_nutrition.categories(r)), None)
            sides = [r for r in allowed if self._is_mild_vegetable_side(r)]
            if staple and sides:
                pinned.extend((staple, max(sides, key=self._side_lightness)))
        if (state.meal_type == "夜宵" and styles & {"HOT_SERVING", "WARM_STOMACH"}
                and not pinned and not (state.desired_tastes or self._requested_forms(state))):
            warm = [r for r in allowed if self.current_validator.supports_style(r, "WARM_STOMACH")]
            if warm:
                staple = next((r for r in warm if self.book.of(r).course in {"PORRIDGE", "NOODLE", "DUMPLING"}), None)
                pinned.append(staple or warm[0])
        style_ids = ({recipe.recipe_id for recipe in candidates
                      if any(self.current_validator.supports_style(recipe, style) for style in styles)}
                     if styles else set())
        staple_source = list(self.book.staples)
        if state.meal_type == "夜宵":
            # 汤面、馄饨、粥按"能不能顶一顿饭"的口径不算主食，但夜宵就该吃这个。
            seen_staple = {recipe.recipe_id for recipe in staple_source}
            staple_source += [recipe for recipe in self.repository.recipes
                              if self.book.of(recipe).course in {"NOODLE", "WONTON", "PORRIDGE"}
                              and recipe.recipe_id not in seen_staple]
        composition = self.composer.compose(
            candidates, slots, state.meal_type, goals=goals, festive_people=people,
            exclude_ids=set(state.rejected_recipe_ids), limit=count,
            nutrition=self._table_nutrition_guard(state), required=pinned[:count],
            staple_pool=self._allowed_recipes(staple_source, profile, state),
            role_pools={role: self._allowed_recipes(pool, profile, state, cap=160)
                        for role, pool in self.book.role_pools(self.qualitative_nutrition).items()},
            style_ids=style_ids,
            shared_ingredients="SHARED_INGREDIENTS" in state.style_preferences,
        )
        return [recipe.recipe_id for recipe in composition.menu][:count]

    def _table_nutrition_guard(self, state: ConversationState) -> QualitativeNutritionEvaluator | None:
        """用户自己定的"面 + 小菜"结构，不再用默认餐盘结构去补蛋白/蔬菜。

        两道菜的时候就两碗东西，硬要凑齐"谷薯+蛋白+蔬菜"只会把用户点的小菜换成一道肉，
        或者再塞一碗汤圆进去——那就不是他要的那顿饭了。
        """
        blueprint = state.menu_blueprint or {}
        if blueprint.get("NOODLE") and blueprint.get("SIDE_DISH"):
            return None
        return self.qualitative_nutrition

    def _with_blueprint_pool(self, allowed: list[Recipe], blueprint: dict[str, int],
                             profile: dict[str, Any], state: ConversationState) -> list[Recipe]:
        """用户点名要面时，检索池里没召回到面，就从全库面食里补。

        "想吃面"是整桌饭的主诉求，不能因为向量检索没把面排进前几百条就告诉他配不出来。
        """
        if not blueprint.get("NOODLE") or any(
                RecommendationEligibilityPolicy.is_noodle(recipe) for recipe in allowed):
            return allowed
        extra = self._allowed_recipes(
            [recipe for recipe in self.repository.recipes
             if RecommendationEligibilityPolicy.is_noodle(recipe)], profile, state, cap=120)
        return extra + allowed

    def _blueprint_pins(self, allowed: list[Recipe], blueprint: dict[str, int]) -> list[Recipe]:
        """把用户点名的"一碗面 + 一个小菜"先定下来，剩下的位子才交给组菜器。"""
        pins: list[Recipe] = []
        if blueprint.get("NOODLE"):
            noodles = [recipe for recipe in allowed
                       if RecommendationEligibilityPolicy.is_noodle(recipe)]
            # 优先能顶一顿饭的那碗面（粉丝汤、凉菜不算），其次不辣、不重口。
            noodles.sort(key=lambda recipe: (
                not is_primary_staple(recipe),
                not recipe.name.rstrip().endswith("面"),
                not self.current_validator.spicy.evaluate(recipe)[0],
            ))
            if noodles:
                pins.append(noodles[0])
        if blueprint.get("SIDE_DISH"):
            sides = [recipe for recipe in allowed if self._is_mild_vegetable_side(recipe)]
            sides.sort(key=lambda recipe: -self._side_lightness(recipe))
            if sides:
                pins.append(sides[0])
        return pins

    def _is_mild_vegetable_side(self, recipe: Recipe) -> bool:
        """配面的小菜：纯素、不辣、不抢味，不能是汤、主食、甜品或饮品。"""
        categories = self.qualitative_nutrition.categories(recipe)
        return (RecommendationEligibilityPolicy.is_side_dish(recipe)
                and "VEGETABLE" in categories and "PROTEIN" not in categories
                # 南瓜泥、绿豆汤圆这类"能顶一口饭"的不算小菜，配面会变成两道主食。
                and "STAPLE" not in categories
                and self.current_validator.spicy.evaluate(recipe)[0])

    # 抢味小菜的信号：重口调料、气味冲的食材。用户说"别太抢味"时这些往后排。
    STRONG_FLAVOR_TERMS: tuple[str, ...] = (
        "蒜蓉", "蒜香", "辣椒", "剁椒", "泡椒", "酸辣", "麻辣", "香辣", "咖喱", "孜然",
        "香椿", "韭菜", "洋葱", "苦瓜", "臭", "霉", "咸菜", "酸豆角", "豆豉", "辣椒油",
        "芥末", "沙姜", "腐乳", "虾酱", "鱼露", "麻酱", "花椒",
    )
    MILD_SIDE_TERMS: tuple[str, ...] = ("清炒", "清蒸", "白灼", "凉拌", "上汤", "开洋", "蚝油", "蒸")

    def _side_lightness(self, recipe: Recipe) -> int:
        """清淡小菜的排序分：清炒/白灼/凉拌加分，重口调料和冲味食材扣分。"""
        name = recipe.name
        score = 0
        if any(term in name for term in self.MILD_SIDE_TERMS):
            score += 3
        score -= 4 * sum(1 for term in self.STRONG_FLAVOR_TERMS if term in name)
        score -= 2 * sum(1 for term in ("腊", "腌", "酱", "卤") if term in name)
        return score

    def _select_balanced_group_initial(self, candidate_ids: list[str], count: int,
                                       state: ConversationState) -> list[str]:
        """Preserve retrieval relevance while avoiding an all-meat initial family menu."""
        candidates = self._recipes(candidate_ids[:500])
        meat_target = max(1, round(count * .57))
        vegetarian_target = max(1, count - meat_target)
        selected: list[Recipe] = []
        methods: set[str] = set()
        shared_requested = "SHARED_INGREDIENTS" in state.style_preferences

        def take(pool: list[Recipe], amount: int) -> None:
            remaining = [recipe for recipe in pool if recipe not in selected]
            while remaining and amount > 0:
                original_order = {recipe.recipe_id: index for index, recipe in enumerate(candidates)}
                chosen = max(
                    remaining,
                    key=lambda recipe: (
                        len(set(self._dish_methods(recipe)) - methods) * 10
                        + (18 * len(SharedIngredientOptimizer.core_ingredients(recipe)
                                    & {ingredient for chosen_recipe in selected
                                       for ingredient in SharedIngredientOptimizer.core_ingredients(chosen_recipe)})
                           if shared_requested else 0)
                        - original_order[recipe.recipe_id] * .12,
                        -original_order[recipe.recipe_id],
                    ),
                )
                selected.append(chosen)
                methods.update(self._dish_methods(chosen))
                remaining.remove(chosen)
                amount -= 1

        meat = [recipe for recipe in candidates if self._animal_ingredient_evidence(recipe)]
        vegetarian = [recipe for recipe in candidates
                      if not self._animal_ingredient_evidence(recipe)
                      and "VEGETABLE" in self.qualitative_nutrition.categories(recipe)]
        vegetarian.extend(recipe for recipe in candidates
                          if not self._animal_ingredient_evidence(recipe) and recipe not in vegetarian)
        take(meat, meat_target)
        take(vegetarian, vegetarian_target)
        take(candidates, count - len(selected))
        selected = self._improve_nutrition_structure(selected, candidates)
        if shared_requested:
            selected = self._improve_shared_ingredient_coverage(selected, candidates)
            selected = self._improve_nutrition_structure(selected, candidates)
        selected_ids = {recipe.recipe_id for recipe in selected[:count]}
        return [recipe_id for recipe_id in candidate_ids if recipe_id in selected_ids][:count]

    # ------------------------------------------------------------------ 角色守恒
    # 一桌饭里每道菜都有"干什么用的"：主食管饱、荤菜管蛋白、素菜管纤维、汤管汤。
    # 局部替换（约束收紧、点名换菜）最容易出的事故是角色错位——
    # 用户把总时长压到 45 分钟后那碗 50 分钟的焖饭必须换掉，但换进来的还得是主食。
    # 这一桌的"饭"要靠这些形态：米饭、面条、粥、包子、饺子、饼、面包。
    # 南瓜、土豆只是配料里出现了薯类，不能算这一桌有饭——「蒸秋季时蔬」顶不了主食的位。
    GRAIN_COURSES: frozenset[str] = frozenset(
        {"RICE", "NOODLE", "PORRIDGE", "BUN", "DUMPLING", "FLATBREAD", "BREAD"}
    )

    def _slot_role(self, recipe: Recipe) -> str:
        course = self.book.of(recipe).course
        if course in self.GRAIN_COURSES:
            return "STAPLE"
        if course in {"SOUP", "COLD"}:
            return course
        if course == "VEG_SIDE":
            return "VEG_SIDE"
        return "MEAT_MAIN" if self._animal_ingredient_evidence(recipe) else "VEG_SIDE"

    def _swap_role(self, recipe: Recipe) -> str:
        role = self._slot_role(recipe)
        if recipe.name.endswith(("饺", "饺子", "馄饨", "云吞", "锅贴")):
            return "STAPLE"
        if role == "COLD":
            # 凉菜是上桌温度。沙拉可换烤蔬菜，但口水鸡仍应换一道主菜。
            if ("沙拉" in recipe.name and "VEGETABLE" in self.qualitative_nutrition.categories(recipe)
                    or not self._animal_ingredient_evidence(recipe)):
                return "VEG_SIDE"
            return "MEAT_MAIN"
        return role

    def _refill_vacated_roles(self, old_ids: list[str], new_ids: list[str],
                              candidate_ids: list[str], invalid_ids: set[str],
                              state: ConversationState) -> list[str]:
        """被约束顶掉的菜，按它原来的角色补位。

        按候选顺序随便补一道就会补进"蒜蓉炒虾球"——桌上一碗饭都没有，后面的护栏
        只能拿唯一的素菜去换主食，最后变成两道荤菜加一碗饭，用户要的"食材共用"、
        "有荤有素"全丢了。
        """
        vacated = [self.repository.get(recipe_id) for recipe_id in old_ids if recipe_id in invalid_ids]
        vacated = [recipe for recipe in vacated if recipe is not None]
        kept = [recipe_id for recipe_id in new_ids if recipe_id in old_ids]
        added = [recipe_id for recipe_id in new_ids if recipe_id not in old_ids]
        if not vacated or not added:
            return new_ids
        needed: dict[str, int] = {}
        for recipe in vacated:
            role = self._slot_role(recipe)
            needed[role] = needed.get(role, 0) + 1
        kept_recipes = [recipe for recipe in (self.repository.get(x) for x in kept) if recipe is not None]
        kept_core = {ingredient for recipe in kept_recipes
                     for ingredient in SharedIngredientOptimizer.core_ingredients(recipe)}
        # 把刚才那碗菜顶掉的理由，同样适用于它的替补：超过时长的候选不能再选回来。
        caps = [30] if "LOW_COMPLEXITY" in state.style_preferences else []
        if state.max_dish_time_minutes:
            caps.append(int(state.max_dish_time_minutes))
        if state.max_total_time_minutes:
            caps.append(max(1, int(state.max_total_time_minutes) - max(0, len(new_ids) - 1) * 3))
        time_cap = min(caps) if caps else None
        dishes = {"DESSERT", "BEVERAGE", "PASTRY", "OTHER"}
        skipped = set(invalid_ids) | set(state.rejected_recipe_ids) | set(new_ids)
        pool: list[Recipe] = []
        candidate_rank: dict[str, int] = {}
        for recipe_id in candidate_ids:
            if recipe_id in skipped:
                continue
            recipe = self.repository.get(recipe_id)
            if recipe is None or RecommendationEligibilityPolicy.is_recommendable(recipe) is False:
                continue
            if self.book.of(recipe).course in dishes:
                continue
            if time_cap is not None and (recipe.estimated_cooking_time or 0) > time_cap:
                continue
            candidate_rank[recipe_id] = len(candidate_rank)
            pool.append(recipe)

        def shared_with_kept(recipe: Recipe) -> int:
            return len(SharedIngredientOptimizer.core_ingredients(recipe) & kept_core)

        def best_for(role: str, exclude: set[str]) -> Recipe | None:
            options = [recipe for recipe in pool
                       if self._slot_role(recipe) == role and recipe.recipe_id not in exclude]
            if not options:
                return None
            # 同角色里优先挑能和留下的菜共用主料的那道——省一次采购，也更像一桌菜。
            return max(options, key=lambda recipe: (
                shared_with_kept(recipe), -candidate_rank[recipe.recipe_id],
            ))

        assigned: list[str] = []
        pending: list[str] = []
        for recipe_id in added:
            recipe = self.repository.get(recipe_id)
            role = self._slot_role(recipe) if recipe is not None else None
            if role and needed.get(role, 0) > 0:
                needed[role] -= 1
                # 角色对上了也未必是最好的那道：换进来的米饭如果不如另一碗焖饭
                # 能跟主菜共用土豆，就该换成焖饭——用户要的是"食材共用"，不是"有碗饭"。
                better = best_for(role, set(new_ids) | set(assigned) | {recipe_id})
                if better is not None and shared_with_kept(better) > shared_with_kept(recipe):
                    assigned.append(better.recipe_id)
                else:
                    assigned.append(recipe_id)
            else:
                pending.append(recipe_id)
        for recipe_id in pending:
            wanted = [role for role, count in needed.items() if count > 0]
            if not wanted:
                assigned.append(recipe_id)
                continue
            options = [recipe for recipe in pool if self._slot_role(recipe) in wanted
                       and recipe.recipe_id not in assigned and recipe.recipe_id not in new_ids]
            if not options:
                assigned.append(recipe_id)
                continue
            best = max(options, key=lambda recipe: (
                shared_with_kept(recipe), -candidate_rank[recipe.recipe_id],
            ))
            needed[self._slot_role(best)] -= 1
            assigned.append(best.recipe_id)
        return kept + assigned

    def _taste_protected_ids(self, menu: list[Recipe], state: ConversationState) -> set[str]:
        """桌上唯一的辣菜（或唯一的清淡菜）不能被"食材共用"换走。

        两个人一个吃辣一个不吃辣，优化共用食材时把那道辣菜换掉，
        结果就是这桌饭谁都没照顾到——用户提的第一条要求比省一趟采购更重要。
        """
        protected: set[str] = set()
        if "MEMBER_SPICY" in state.member_constraints:
            spicy = [recipe for recipe in menu if self.current_validator.spicy.spicy_option(recipe)]
            if len(spicy) == 1:
                protected.add(spicy[0].recipe_id)
        if "MEMBER_NO_SPICY" in state.member_constraints:
            mild = [recipe for recipe in menu if self.current_validator.spicy.evaluate(recipe)[0]]
            if len(mild) == 1:
                protected.add(mild[0].recipe_id)
        for taste in state.desired_tastes:
            matches = [r.recipe_id for r in menu if matches_taste(r, taste)]
            if len(matches) == 1:
                protected.add(matches[0])
        return protected

    def _keep_best_shared_menu(self, new_ids: list[str], snapshot: list[str],
                               profile: dict[str, Any], state: ConversationState,
                               candidates: list[Recipe]) -> list[str]:
        """别让后面的补位把"食材共用"换散。

        营养补位和约束修补各自只看自己那一维：一道菜换掉，共用关系就断一条。
        用户明确说了"不想分开做两套"，最后就用达成度更高的那一版，
        前提是它自己也得过关（硬约束、有主食、菜数不变）。
        """
        current = SharedIngredientOptimizer.reuse_coverage(self._recipes(new_ids))["coverage"]
        if current >= .60:
            return new_ids
        best = SharedIngredientOptimizer.reuse_coverage(self._recipes(snapshot))["coverage"]
        if best <= current:
            return new_ids
        if state.dish_count and len(snapshot) != len(new_ids):
            return new_ids
        recipes = self._recipes(snapshot)
        if not any(is_primary_staple(recipe) for recipe in recipes):
            return new_ids
        if state.meal_type not in {"早餐", "夜宵"}:
            courses = {self.book.of(recipe).course for recipe in recipes}
            if "MEAT_MAIN" not in courses or not courses & {"VEG_SIDE", "COLD", "SOUP"}:
                return new_ids
        if not self.current_validator.validate(recipes, profile, state).passed:
            return new_ids
        # 单菜校验过关还不够：成员口味、总时长、二选一这些是整桌口径的约束。
        # 差一口就现场补一道（只动最少的那一处），补完还不行才放弃。
        if not self.final_validator.validate(recipes, profile, state).get("all_passed"):
            repaired = self._repair_menu_constraints(recipes, candidates, state, profile)
            if (self.final_validator.validate(repaired, profile, state).get("all_passed")
                    and SharedIngredientOptimizer.reuse_coverage(repaired)["coverage"] > current):
                return [recipe.recipe_id for recipe in repaired]
            return new_ids
        return list(snapshot)

    def _replan_for_shared_ingredients(self, new_ids: list[str], candidate_ids: list[str],
                                       state: ConversationState,
                                       profile: dict[str, Any]) -> list[str]:
        """「食材尽量共用」单道替换换不动时，整桌按共用重新组一次。

        单道替换只在一个位子上做文章：四道菜里换掉一道，另外三道照样各买各的，
        覆盖率永远上不去。只有确实更省采购、又没破坏这桌饭的结构时才采用。
        """
        current = self._recipes(new_ids)
        if len(current) < 3 or state.menu_blueprint:
            return new_ids
        covered = SharedIngredientOptimizer.reuse_coverage(current)["coverage"]
        if covered >= .60:
            return new_ids
        replanned_ids = self._select_initial(candidate_ids, state, profile)
        if not replanned_ids or set(replanned_ids) == set(new_ids):
            return new_ids
        replanned = self._recipes(replanned_ids)
        if len(replanned) < len(current):
            return new_ids
        if SharedIngredientOptimizer.reuse_coverage(replanned)["coverage"] <= covered:
            return new_ids
        if not any(is_primary_staple(recipe) for recipe in replanned):
            return new_ids
        if state.meal_type not in {"早餐", "夜宵"}:
            courses = {self.book.of(recipe).course for recipe in replanned}
            if "MEAT_MAIN" not in courses or not courses & {"VEG_SIDE", "COLD", "SOUP"}:
                return new_ids
        if not self.current_validator.validate(replanned, profile, state).passed:
            return new_ids
        if not self.final_validator.validate(replanned, profile, state).get("all_passed"):
            return new_ids
        return replanned_ids

    def _improve_nutrition_structure(self, selected: list[Recipe], candidates: list[Recipe],
                                     protected_ids: set[str] | None = None) -> list[Recipe]:
        """Replace only redundant dishes needed to cover staple, protein and vegetables."""
        selected = list(selected)
        if not selected:
            return selected
        candidate_order = {recipe.recipe_id: index for index, recipe in enumerate(candidates)}
        # 营养结构优化只该"用药膳换药膳"，不能把一道汤换成甜品：用户点的是"四菜一汤"，
        # 汤被替换成芝麻汤圆，桌上就既没有汤、还多了一道甜品。
        non_dish = {"DESSERT", "BEVERAGE", "PASTRY", "OTHER"}
        soup_count = sum(1 for recipe in selected if self.book.of(recipe).course == "SOUP")
        for _ in range(len(self.qualitative_nutrition.required_categories)):
            current = self.qualitative_nutrition.evaluate(selected)
            if current["balanced"]:
                break
            best: tuple[float, int, Recipe] | None = None
            current_score = float(str(current["structure_score"]))
            for index, old in enumerate(selected):
                if protected_ids and old.recipe_id in protected_ids:
                    continue
                old_is_meat = bool(self._animal_ingredient_evidence(old))
                old_course = self.book.of(old).course
                for candidate in candidates[:300]:
                    if candidate in selected:
                        continue
                    candidate_course = self.book.of(candidate).course
                    if candidate_course in non_dish:
                        continue
                    # 主食和菜不能互占位：既不能让唯一的主食被换成菜，
                    # 也不能让一道饭/饺子顶掉本该是荤菜或素菜的那一位。
                    if is_primary_staple(old) != is_primary_staple(candidate):
                        continue
                    # 整桌唯一的一道汤要保持是汤，不能被换成炒菜或饭。
                    if old_course == "SOUP" and soup_count <= 1 and candidate_course != "SOUP":
                        continue
                    trial = [candidate if trial_index == index else recipe
                             for trial_index, recipe in enumerate(selected)]
                    assessment = self.qualitative_nutrition.evaluate(trial)
                    structure_score = float(str(assessment["structure_score"]))
                    if structure_score <= current_score:
                        continue
                    same_dish_class = old_is_meat == bool(self._animal_ingredient_evidence(candidate))
                    vegetable_side = ("VEGETABLE" in current["missing_categories"]
                                      and candidate_course in {"VEG_SIDE", "COLD"}
                                      and "VEGETABLE" in self.qualitative_nutrition.categories(candidate))
                    score = (structure_score * 1000 + int(bool(assessment["balanced"])) * 100
                             + int(vegetable_side) * 65 + int(candidate_course == old_course) * 40
                             + int(same_dish_class) * 20
                             - candidate_order.get(candidate.recipe_id, 9999) * .03)
                    if best is None or score > best[0]:
                        best = score, index, candidate
            if best is None:
                break
            selected[best[1]] = best[2]
        return selected

    def _repair_menu_constraints(self, selected: list[Recipe], candidates: list[Recipe],
                                 state: ConversationState, profile: dict[str, Any],
                                 protected_ids: set[str] | None = None) -> list[Recipe]:
        """Deterministically repair menu-level constraints after minimal-change patching."""
        count = state.dish_count or len(selected) or 3
        candidates = list(selected) + [recipe for recipe in candidates if recipe not in selected]
        allowed: list[Recipe] = []
        seen: set[str] = set()
        for recipe in candidates:
            key = RecommendationEligibilityPolicy.normalized_name(recipe)
            if key in seen or not self.current_validator.validate([recipe], profile, state).passed:
                continue
            seen.add(key)
            allowed.append(recipe)
        allowed_ids = {recipe.recipe_id for recipe in allowed}
        result: list[Recipe] = []
        selected_names: set[str] = set()
        for recipe in selected:
            key = RecommendationEligibilityPolicy.normalized_name(recipe)
            if recipe.recipe_id in allowed_ids and key not in selected_names and len(result) < count:
                result.append(recipe)
                selected_names.add(key)

        def group_caps_hold(menu: list[Recipe]) -> bool:
            return all(
                sum(recipe_matches_dish_group(recipe, group) for recipe in menu) <= expected
                for group, expected in state.dish_group_counts.items()
            )

        def add_or_replace(candidate: Recipe, replace_filter: Any | None = None) -> None:
            if candidate in result:
                return
            if len(result) < count:
                if group_caps_hold([*result, candidate]):
                    result.append(candidate)
                return
            replaceable = [index for index, recipe in enumerate(result)
                           if not protected_ids or recipe.recipe_id not in protected_ids]
            if replace_filter is not None:
                preferred = [index for index in replaceable if replace_filter(result[index])]
                if preferred:
                    replaceable = preferred
            for index in reversed(replaceable):
                trial = [candidate if item_index == index else recipe
                         for item_index, recipe in enumerate(result)]
                if group_caps_hold(trial):
                    result[index] = candidate
                    return

        for group_name, expected in state.dish_group_counts.items():
            matching_indexes = [
                index for index, recipe in enumerate(result)
                if recipe_matches_dish_group(recipe, group_name)
            ]
            for index in matching_indexes[expected:]:
                replacement = next((
                    recipe for recipe in allowed
                    if recipe not in result
                    and not recipe_matches_dish_group(recipe, group_name)
                    and group_caps_hold([
                        recipe if item_index == index else item
                        for item_index, item in enumerate(result)
                    ])
                ), None)
                if replacement is not None:
                    result[index] = replacement
        soup_target = state.menu_blueprint.get("SOUP")
        if soup_target is not None:
            soups = [recipe for recipe in result if RecommendationEligibilityPolicy.is_soup(recipe)]
            for extra in soups[soup_target:]:
                result.remove(extra)
            while sum(RecommendationEligibilityPolicy.is_soup(recipe) for recipe in result) < soup_target:
                soup = next((recipe for recipe in allowed if recipe not in result
                             and RecommendationEligibilityPolicy.is_soup(recipe)), None)
                if soup is None:
                    break
                add_or_replace(soup, lambda recipe: not RecommendationEligibilityPolicy.is_soup(recipe))

        noodle_target = state.menu_blueprint.get("NOODLE")
        if noodle_target is not None:
            noodles = [recipe for recipe in result if RecommendationEligibilityPolicy.is_noodle(recipe)]
            overflow = len(noodles) - noodle_target
            if overflow > 0:
                # "汤面、粉丝汤"既是面又是汤。桌上一碗面加一碗汤的时候它应该算汤，
                # 不能让用户点的那碗面被它顶掉。
                extras = sorted(noodles, key=lambda recipe: not RecommendationEligibilityPolicy.is_soup(recipe))
                for extra in extras[:overflow]:
                    result.remove(extra)
                if soup_target is not None:
                    while sum(RecommendationEligibilityPolicy.is_soup(recipe) for recipe in result) < soup_target:
                        soup = next((recipe for recipe in allowed if recipe not in result
                                     and RecommendationEligibilityPolicy.is_soup(recipe)
                                     and not RecommendationEligibilityPolicy.is_noodle(recipe)), None)
                        if soup is None:
                            break
                        add_or_replace(soup, lambda recipe: not RecommendationEligibilityPolicy.is_soup(recipe))
            while sum(RecommendationEligibilityPolicy.is_noodle(recipe) for recipe in result) < noodle_target:
                noodle = next((recipe for recipe in allowed if recipe not in result
                               and RecommendationEligibilityPolicy.is_noodle(recipe)), None)
                if noodle is None:
                    break
                add_or_replace(noodle, lambda recipe: not RecommendationEligibilityPolicy.is_noodle(recipe))

        side_target = state.menu_blueprint.get("SIDE_DISH")
        if side_target is not None:
            def is_mild_vegetable_side(recipe: Recipe) -> bool:
                categories = self.qualitative_nutrition.categories(recipe)
                return (RecommendationEligibilityPolicy.is_side_dish(recipe)
                        and "VEGETABLE" in categories and "PROTEIN" not in categories
                        and self.current_validator.spicy.evaluate(recipe)[0])

            sides = [recipe for recipe in result if is_mild_vegetable_side(recipe)]
            while len(sides) < side_target:
                side = next((recipe for recipe in allowed if recipe not in result
                             and is_mild_vegetable_side(recipe)), None)
                if side is None:
                    break
                add_or_replace(side, lambda recipe: not RecommendationEligibilityPolicy.is_side_dish(recipe))
                sides = [recipe for recipe in result if is_mild_vegetable_side(recipe)]

        for group in state.choice_groups:
            values = [str(value) for value in group.get("values", [])]
            if group.get("operator") != "ANY_OF" or any(
                self.current_validator.matches_choice_ingredient(recipe, value) for recipe in result for value in values
            ):
                continue
            candidate = next((recipe for recipe in allowed if recipe not in result and any(
                self.current_validator.matches_choice_ingredient(recipe, value) for value in values
            )), None)
            if candidate is not None:
                add_or_replace(candidate)

        # “家里只剩这些”既限制了候选范围，也要求菜单实际覆盖这些现有核心食材。
        if state.ingredient_policy == "ONLY_AVAILABLE":
            for target in state.available_ingredients:
                if any(self.recommender._has_ingredient(recipe, target) for recipe in result):
                    continue
                candidate = next((recipe for recipe in allowed if recipe not in result
                                  and self.recommender._has_ingredient(recipe, target)), None)
                if candidate is not None:
                    add_or_replace(candidate, lambda recipe, target=target: not any(
                        self.recommender._has_ingredient(recipe, other)
                        for other in state.available_ingredients if other != target
                    ))

        if "MEMBER_SPICY" in state.member_constraints and not any(
            self.current_validator.spicy.spicy_option(recipe) for recipe in result
        ):
            spicy = next((recipe for recipe in allowed if recipe not in result
                          and self.current_validator.spicy.spicy_option(recipe)), None)
            if spicy is not None:
                add_or_replace(spicy)
        if "MEMBER_NO_SPICY" in state.member_constraints and not any(
            self.current_validator.spicy.evaluate(recipe)[0] for recipe in result
        ):
            mild = next((recipe for recipe in allowed if recipe not in result
                         and self.current_validator.spicy.evaluate(recipe)[0]), None)
            if mild is not None:
                add_or_replace(mild)

        for style in sorted(state.style_preferences & STYLE_LABELS.keys()):
            if any(self.current_validator.supports_style(recipe, style) for recipe in result):
                continue
            supporter = next((recipe for recipe in allowed if recipe not in result
                              and self.current_validator.supports_style(recipe, style)), None)
            if supporter is not None:
                add_or_replace(supporter)

        # 补位先补"被丢掉的那个角色"：桌上本来有一碗面，补位却补了一道卤牛肉，
        # 夜宵就成了两盘肉。先按缺失角色补，补不到再放宽到最后这段。
        for course in {self.book.of(recipe).course for recipe in selected}:
            if len(result) >= count:
                break
            if any(self.book.of(recipe).course == course for recipe in result):
                continue
            extra = next((recipe for recipe in allowed if recipe not in result
                          and self.book.of(recipe).course == course), None)
            if extra is not None and group_caps_hold([*result, extra]):
                result.append(extra)
        for recipe in allowed:
            if len(result) >= count:
                break
            if recipe not in result and group_caps_hold([*result, recipe]):
                result.append(recipe)

        semantic_protected = set(protected_ids or set())
        for target in (*state.desired_ingredients, *state.available_ingredients):
            supporters = [recipe for recipe in result if self.recommender._has_ingredient(recipe, target)]
            if len(supporters) == 1:
                semantic_protected.add(supporters[0].recipe_id)
        for group in state.choice_groups:
            supporters = [recipe for recipe in result if any(
                self.current_validator.matches_choice_ingredient(recipe, str(value)) for value in group.get("values", [])
            )]
            if len(supporters) == 1:
                semantic_protected.add(supporters[0].recipe_id)
        for style in sorted(state.style_preferences & STYLE_LABELS.keys()):
            supporters = [recipe for recipe in result if self.current_validator.supports_style(recipe, style)]
            if len(supporters) == 1:
                semantic_protected.add(supporters[0].recipe_id)
        if soup_target is not None:
            semantic_protected.update(recipe.recipe_id for recipe in result
                                      if RecommendationEligibilityPolicy.is_soup(recipe))
        spicy_supporters = [recipe for recipe in result if self.current_validator.spicy.spicy_option(recipe)]
        mild_supporters = [recipe for recipe in result if self.current_validator.spicy.evaluate(recipe)[0]]
        if "MEMBER_SPICY" in state.member_constraints and len(spicy_supporters) == 1:
            semantic_protected.add(spicy_supporters[0].recipe_id)
        if "MEMBER_NO_SPICY" in state.member_constraints and len(mild_supporters) == 1:
            semantic_protected.add(mild_supporters[0].recipe_id)
        if count >= 3 and not ({"NOODLE", "SIDE_DISH"} <= set(state.menu_blueprint)):
            result = self._improve_nutrition_structure(result[:count], allowed, semantic_protected)

        if (state.people_count or 0) > 1 and len(result) >= 2:
            vegetable_target = max(1, round(len(result) * .4))
            # 调整荤素比时，保留已经选好的主食、汤和明确要求的菜。
            sole_staples = [r.recipe_id for r in result if is_primary_staple(r)]
            keep_slots = semantic_protected | (set(sole_staples) if len(sole_staples) == 1 else set())
            while sum(
                not self._animal_ingredient_evidence(recipe)
                and "VEGETABLE" in self.qualitative_nutrition.categories(recipe)
                for recipe in result
            ) < vegetable_target:
                vegetable = next((recipe for recipe in allowed if recipe not in result
                                   and self.book.of(recipe).course in {"VEG_SIDE", "COLD"}
                                   and not is_primary_staple(recipe)
                                   and not self._animal_ingredient_evidence(recipe)
                                   and "VEGETABLE" in self.qualitative_nutrition.categories(recipe)), None)
                replace_indexes = [index for index, recipe in enumerate(result)
                                   if self._animal_ingredient_evidence(recipe)
                                    and recipe.recipe_id not in keep_slots and self.book.of(recipe).course != "SOUP"]
                if vegetable is None or not replace_indexes:
                    break
                result[replace_indexes[-1]] = vegetable
            if not any(self._animal_ingredient_evidence(recipe) for recipe in result):
                meat = next((recipe for recipe in allowed if recipe not in result
                              and self.book.of(recipe).course == "MEAT_MAIN"
                             and self._animal_ingredient_evidence(recipe)), None)
                replace_indexes = [index for index, recipe in enumerate(result)
                                    if recipe.recipe_id not in keep_slots and self.book.of(recipe).course != "SOUP"]
                if meat is not None and replace_indexes:
                    result[replace_indexes[-1]] = meat
            meat_target = max(1, round(len(result) * .45))
            while sum(bool(self._animal_ingredient_evidence(recipe)) for recipe in result) < meat_target:
                meat = next((recipe for recipe in allowed if recipe not in result
                              and self.book.of(recipe).course == "MEAT_MAIN"
                             and self._animal_ingredient_evidence(recipe)), None)
                vegetable_count = sum(
                    not self._animal_ingredient_evidence(recipe)
                    and "VEGETABLE" in self.qualitative_nutrition.categories(recipe)
                    for recipe in result
                )
                replace_indexes = [
                    index for index, recipe in enumerate(result)
                    if not self._animal_ingredient_evidence(recipe)
                    and recipe.recipe_id not in keep_slots and self.book.of(recipe).course != "SOUP"
                    and not (
                        "VEGETABLE" in self.qualitative_nutrition.categories(recipe)
                        and vegetable_count <= vegetable_target
                    )
                ]
                if meat is None or not replace_indexes:
                    break
                result[replace_indexes[-1]] = meat

        if "SHARED_INGREDIENTS" in state.style_preferences:
            result = self._improve_shared_ingredient_coverage(result, allowed, semantic_protected)

        if soup_target is not None:
            soups = [recipe for recipe in result if RecommendationEligibilityPolicy.is_soup(recipe)]
            if len(soups) > soup_target:
                for extra in soups[soup_target:]:
                    replacement = next((recipe for recipe in allowed if recipe not in result
                                        and not RecommendationEligibilityPolicy.is_soup(recipe)), None)
                    if replacement is not None:
                        result[result.index(extra)] = replacement
            while sum(RecommendationEligibilityPolicy.is_soup(recipe) for recipe in result) < soup_target:
                soup = next((recipe for recipe in allowed if recipe not in result
                             and RecommendationEligibilityPolicy.is_soup(recipe)), None)
                replace_indexes = [index for index, recipe in enumerate(result)
                                   if not RecommendationEligibilityPolicy.is_soup(recipe)
                                   and recipe.recipe_id not in semantic_protected]
                if soup is None or not replace_indexes:
                    break
                result[replace_indexes[-1]] = soup
        result = self._repair_cardinality(result, allowed, state, semantic_protected)
        result = result[:count]
        if not self.final_validator.validate(result, profile, state)["all_passed"]:
            result = self._optimize_final_validity(
                result, allowed, state, profile, protected_ids=semantic_protected,
            )
        return result[:count]

    def _optimize_final_validity(self, selected: list[Recipe], candidates: list[Recipe],
                                 state: ConversationState, profile: dict[str, Any],
                                 protected_ids: set[str] | None = None) -> list[Recipe]:
        """Small deterministic local search across independent final validation signals.

        Sequential repairs can otherwise fix a new style while accidentally removing the
        only nutrition or member option.  This search only accepts strict score improvements,
        so already-correct and previously confirmed dishes remain untouched.
        """
        selected = list(selected)
        pool = candidates[:180]

        def quality(menu: list[Recipe]) -> tuple[float, ...]:
            validation = self.final_validator.validate(menu, profile, state)
            hard_passes = (
                sum(item["passed"] for item in validation["dish_results"])
                + int(validation["recommendation_eligibility_passed"])
                + sum(validation["desired_ingredients"].values())
                + sum(item["passed"] for item in validation["choice_groups"])
                + sum(validation["available_ingredients_used"].values())
                + int(validation["menu_blueprint"]["passed"])
                + int(validation["dish_group_counts_passed"])
                + int(validation["dish_count_passed"])
                + sum(validation["member_constraints"]["checks"].values())
                + int(validation["meal_components_passed"])
                + int(validation["total_time_passed"])
            )
            style_passes = sum(validation["style_checks"].values())
            nutrition_roles = int(validation["nutrition_structure"]["covered_required_count"])
            reuse = (SharedIngredientOptimizer.reuse_coverage(menu)["coverage"]
                     if "SHARED_INGREDIENTS" in state.style_preferences else 0.0)
            return (
                float(validation["all_passed"]), float(hard_passes), float(style_passes),
                float(nutrition_roles), float(reuse >= .60), reuse,
            )

        current_quality = quality(selected)
        for _ in range(max(1, len(selected) * 2)):
            best: tuple[tuple[float, ...], int, Recipe] | None = None
            for index in range(len(selected)):
                if protected_ids and selected[index].recipe_id in protected_ids:
                    continue
                for candidate in pool:
                    if candidate in selected:
                        continue
                    trial = [candidate if trial_index == index else recipe
                             for trial_index, recipe in enumerate(selected)]
                    trial_quality = quality(trial)
                    if trial_quality <= current_quality:
                        continue
                    if best is None or trial_quality > best[0]:
                        best = trial_quality, index, candidate
            if best is None:
                break
            current_quality, index, candidate = best
            selected[index] = candidate
            if current_quality[0] == 1.0:
                break
        final_validation = self.final_validator.validate(selected, profile, state)
        if protected_ids and not self._hard_commit_passed(final_validation):
            # Phase two: satisfy verified requirements with the smallest number of
            # additional changes only when a hard requirement still has no solution.
            # Soft nutrition/style improvements never justify changing a valid protected dish.
            return self._optimize_final_validity(
                selected, candidates, state, profile, protected_ids=None,
            )
        return selected

    def _improve_shared_ingredient_coverage(self, selected: list[Recipe], candidates: list[Recipe],
                                            protected_ids: set[str] | None = None) -> list[Recipe]:
        """Raise business-level reuse coverage without turning the table into near-duplicate dishes."""
        target_coverage = .60
        selected = list(selected)
        candidate_order = {recipe.recipe_id: index for index, recipe in enumerate(candidates)}
        for _ in range(len(selected) * 2):
            current = SharedIngredientOptimizer.reuse_coverage(selected)
            if current["coverage"] >= target_coverage:
                break
            current_structure = (float(self.qualitative_nutrition.evaluate(selected)["structure_score"])
                                 if len(selected) >= 3 else 0.0)
            reused = set(current["reused_core_ingredients"])
            uncovered_indexes = [
                index for index, recipe in enumerate(selected)
                if not (SharedIngredientOptimizer.core_ingredients(recipe) & reused)
                and (not protected_ids or recipe.recipe_id not in protected_ids)
            ]
            best: tuple[float, int, Recipe] | None = None
            for index in uncovered_indexes:
                old = selected[index]
                old_is_meat = bool(self._animal_ingredient_evidence(old))
                old_course = self.book.of(old).course
                other_core = {ingredient for other_index, other in enumerate(selected) if other_index != index
                              for ingredient in SharedIngredientOptimizer.core_ingredients(other)}
                for candidate in candidates[:400]:
                    if candidate in selected or bool(self._animal_ingredient_evidence(candidate)) != old_is_meat:
                        continue
                    # 主食位和菜位不能互换：一碗饭被换成一道菜，整桌就没主食了。
                    # 菜位之间（素换素、甚至素换荤）仍允许，否则"食材共用"根本优化不动。
                    if is_primary_staple(old) != is_primary_staple(candidate):
                        continue
                    # 共享主料本来就意味着同族，不能一律禁同族，否则覆盖率永远是 0。
                    # 但两道主料相同的荤菜（两份鱼）仍然不行。
                    if self._animal_ingredient_evidence(candidate):
                        family = _main_family(candidate)
                        if family and any(_main_family(other) == family
                                          for other_index, other in enumerate(selected)
                                          if other_index != index and self._animal_ingredient_evidence(other)):
                            continue
                    shared_count = len(SharedIngredientOptimizer.core_ingredients(candidate) & other_core)
                    if not shared_count:
                        continue
                    trial = [candidate if trial_index == index else recipe
                             for trial_index, recipe in enumerate(selected)]
                    # 不要求"换完必须完全均衡"（那会让共用永远优化不动），
                    # 只要结构分不下降即可；主食由后面的 ensure_staple / 护栏兜住。
                    if len(trial) >= 3 and float(
                            self.qualitative_nutrition.evaluate(trial)["structure_score"]
                    ) < current_structure:
                        continue
                    coverage = SharedIngredientOptimizer.reuse_coverage(trial)["coverage"]
                    method_loss = len(set(self._dish_methods(old)) - set(self._dish_methods(candidate)))
                    score = coverage * 100 + shared_count * 5 - method_loss * 2 - candidate_order[candidate.recipe_id] * .03
                    if best is None or score > best[0]:
                        best = score, index, candidate
            if best is None:
                break
            selected[best[1]] = best[2]
        current = SharedIngredientOptimizer.reuse_coverage(selected)
        if current["coverage"] < target_coverage:
            current_structure = (float(self.qualitative_nutrition.evaluate(selected)["structure_score"])
                                 if len(selected) >= 3 else 0.0)
            reused = set(current["reused_core_ingredients"])
            uncovered_indexes = [
                index for index, recipe in enumerate(selected)
                if not (SharedIngredientOptimizer.core_ingredients(recipe) & reused)
                and (not protected_ids or recipe.recipe_id not in protected_ids)
            ]
            best_pair: tuple[float, int, int, Recipe, Recipe] | None = None
            for first_index, second_index in combinations(uncovered_indexes, 2):
                first_is_meat = bool(self._animal_ingredient_evidence(selected[first_index]))
                second_is_meat = bool(self._animal_ingredient_evidence(selected[second_index]))
                first_course = self.book.of(selected[first_index]).course
                second_course = self.book.of(selected[second_index]).course
                first_staple = is_primary_staple(selected[first_index])
                second_staple = is_primary_staple(selected[second_index])
                first_pool = [recipe for recipe in candidates[:400] if recipe not in selected
                              and bool(self._animal_ingredient_evidence(recipe)) == first_is_meat
                              and is_primary_staple(recipe) == first_staple]
                second_pool = [recipe for recipe in candidates[:400] if recipe not in selected
                               and bool(self._animal_ingredient_evidence(recipe)) == second_is_meat
                               and is_primary_staple(recipe) == second_staple]
                for first in first_pool:
                    first_core = SharedIngredientOptimizer.core_ingredients(first)
                    if not first_core:
                        continue
                    for second in second_pool:
                        if first.recipe_id == second.recipe_id:
                            continue
                        shared_count = len(first_core & SharedIngredientOptimizer.core_ingredients(second))
                        if not shared_count:
                            continue
                        # 换进来的两道不能和留下来的荤菜撞主料，彼此也不能撞。
                        kept_meat_families = {_main_family(other) for index, other in enumerate(selected)
                                              if index not in (first_index, second_index)
                                              and self._animal_ingredient_evidence(other)}
                        first_family, second_family = _main_family(first), _main_family(second)
                        if self._animal_ingredient_evidence(first) and first_family in kept_meat_families:
                            continue
                        if self._animal_ingredient_evidence(second) and second_family in kept_meat_families:
                            continue
                        if (self._animal_ingredient_evidence(first) and self._animal_ingredient_evidence(second)
                                and first_family and first_family == second_family):
                            continue
                        trial = [first if index == first_index else second if index == second_index else recipe
                                 for index, recipe in enumerate(selected)]
                        if len(trial) >= 3 and float(
                                self.qualitative_nutrition.evaluate(trial)["structure_score"]
                        ) < current_structure:
                            continue
                        coverage = SharedIngredientOptimizer.reuse_coverage(trial)["coverage"]
                        if coverage <= current["coverage"]:
                            continue
                        score = (coverage * 100 + shared_count * 6
                                 - candidate_order[first.recipe_id] * .03
                                 - candidate_order[second.recipe_id] * .03)
                        if best_pair is None or score > best_pair[0]:
                            best_pair = score, first_index, second_index, first, second
            if best_pair is not None:
                selected[best_pair[1]], selected[best_pair[2]] = best_pair[3], best_pair[4]
        return selected
