from __future__ import annotations

import re
from typing import Any

from app.conversation.intent import ConversationIntent, IntentAction
from app.conversation.nutrition import is_primary_staple
from app.conversation.ontology import FoodCategoryOntology
from app.conversation.style_evidence import STYLE_LABELS, dish_style_evidence, preferred_cuisine
from app.conversation.taste import FLAVOURS, evidence as taste_evidence
from app.core import Recipe
from app.recommendation import RecommendationEligibilityPolicy


class ConversationResponseFormatter:
    """Translate verified state changes into calm, user-facing Chinese copy."""

    @staticmethod
    def prepared_bases(recipe: Recipe) -> list[str]:
        bases = re.findall(r"熟(?:米饭|糯米饭|牛蹄筋|鸡肉|牛肉|面条)|剩米饭", recipe.ingredients_raw)
        if re.search(r"(?:熬好|煮好|现成)的?白粥", recipe.steps_raw or ""):
            bases.append("煮好的白粥")
        return bases

    def render(
        self,
        *,
        intent: ConversationIntent,
        message: str,
        menu: list[Recipe],
        kept: list[Recipe],
        removed: list[Recipe],
        added: list[Recipe],
        constraint_validation: dict[str, Any],
        inventory_shortage: bool,
    ) -> str:
        if intent.action == IntentAction.ASK_ABOUT_DISH:
            return self._dish_answer(intent, message, menu)
        if intent.action in {IntentAction.ASK_ABOUT_MENU, IntentAction.QUERY_PLAN}:
            if not menu:
                return "还没有生成菜单。你可以先告诉我餐次、口味和可用时间，我来帮你安排。"
            if re.search("哪(?:一?道|个)", message):
                taste = next((t for t in FLAVOURS if t in message), None)
                if taste:
                    facts = [f"「{r.name}」{proof}" for r in menu if (proof := taste_evidence(r, taste)[1])]
                    if facts:
                        return "。".join(facts) + "。" + (f"这些原方没有统一的{taste}度刻度。" if len(facts) > 1 else "")
                    return f"按菜名、用料和做法，这桌暂时没找到有明确{taste}味的菜。"
            return "现在这套餐包含" + "、".join(recipe.name for recipe in menu) + "。你想了解哪一道，或希望调整什么？"
        if intent.action == IntentAction.CONFIRM:
            return "好，就按这套安排。之后想换菜或追加要求，随时告诉我。"
        if intent.action == IntentAction.GENERAL_CHAT:
            return "我在。你可以告诉我想吃什么、手头有哪些食材，或希望这一餐更清淡、快捷一些。"
        if intent.needs_clarification:
            return intent.clarification_question or "我还不确定你想调整哪一道，可以说一下菜名吗？"
        if intent.taste_adjustments and len(added) == len(removed) == 1:
            reasons = []
            for taste, direction in intent.taste_adjustments.items():
                before = taste_evidence(removed[0], taste)[1]
                after = taste_evidence(added[0], taste)[1]
                if direction > 0:
                    reasons.append(f"新菜{after}，这桌就多了{taste}味" if not before else f"新菜{after}，{taste}味更突出")
                elif after:
                    reasons.append(f"原菜{before}，换入的菜{after}，{taste}味更轻")
                else:
                    reasons.append(f"原菜{before}，新菜原方里没有明显的{taste}味调料")
            return f"把「{removed[0].name}」换成了「{added[0].name}」。" + "。".join(reasons) + "。" + (
                "其余菜保持原样。" if kept else "")
        if inventory_shortage:
            missing = [
                name for name, used in constraint_validation.get("available_ingredients_used", {}).items() if not used
            ]
            return (
                "根据真实菜谱库，只用现有食材还凑不出一套完整又均衡的正餐。"
                f"目前还缺少能覆盖“{'、'.join(missing)}”的合适搭配，要不要允许补充一种常见食材？"
            )
        if menu and constraint_validation.get("nutrition_structure_passed") is False:
            assessment = constraint_validation["nutrition_structure"]
            return "当前搭配是" + "、".join(r.name for r in menu) + "。" + assessment["summary"]
        missing_styles = [STYLE_LABELS[key] for key, covered in constraint_validation.get("style_checks", {}).items()
                          if not covered and key in STYLE_LABELS]
        if missing_styles:
            if removed and added:
                change = "已把“" + "、".join(r.name for r in removed) + "”换成“" + "、".join(r.name for r in added) + "”。"
            elif added:
                change = "这一餐安排了" + "、".join(r.name for r in menu) + "。"
            else:
                change = "当前菜单已保留。"
            return change + "按菜谱的食材和做法，暂时无法确认这桌菜符合“" + "、".join(missing_styles) + "”。"
        if intent.cardinality:
            item = intent.cardinality[0]
            labels = {
                "BUN": "包子", "DUMPLING": "饺子", "SOUP": "汤", "NOODLE": "面条",
                "SPICY_DISH": "辣菜", "VEGETABLE_DISH": "素菜", "MEAT_DISH": "荤菜",
                "DESSERT": "甜品", "DISH": "菜",
            }
            target = labels.get(str(item.get("target")), str(item.get("target", "同类菜")))
            value = int(item.get("value", 0))
            operator = str(item.get("type", "MAX"))
            if removed and added:
                return (
                    f"可以，已按“{target}{'最多' if operator == 'MAX' else '数量'} {value} 道”调整。"
                    f"我只把“{'、'.join(recipe.name for recipe in removed)}”换成了"
                    f"“{'、'.join(recipe.name for recipe in added)}”，其他菜不动。"
                )
            if operator == "MAX":
                return f"可以，目前{target}没有超过 {value} 道，不需要额外加入或调整。"
            return f"可以，目前菜单已经符合{target}的数量要求，不需要改动其他菜。"
        if intent.exclude_categories:
            labels = {
                "BUN": "包子", "DUMPLING": "饺子", "SOUP": "汤", "NOODLE": "面条",
                "SEAFOOD_DISH": "海鲜", "CHICKEN_DISH": "鸡肉菜", "BEEF_DISH": "牛肉菜",
                "PORK_DISH": "猪肉菜", "DESSERT": "甜品",
                **FoodCategoryOntology.labels,
            }
            names = "、".join(labels.get(value, value) for value in intent.exclude_categories)
            if removed and added:
                return (
                    f"没问题，{names}先去掉。我把“{'、'.join(recipe.name for recipe in removed)}”"
                    f"换成了“{'、'.join(recipe.name for recipe in added)}”，其他菜保持不变。"
                )
            return f"没问题，目前菜单里没有{names}，后续调整也会继续避开。"
        if intent.dish_group_counts:
            group, expected = next(iter(intent.dish_group_counts.items()))
            if removed and added:
                old_names = "、".join(recipe.name for recipe in removed)
                new_names = "、".join(recipe.name for recipe in added)
                removed_group_count = sum(group in recipe.name for recipe in removed)
                added_group_count = sum(group in recipe.name for recipe in added)
                if added_group_count > removed_group_count:
                    return (
                        f"明白，菜单里的{group}调整为 {expected} 道。"
                        f"已把“{old_names}”替换为“{new_names}”，其余菜品保持不变。"
                    )
                return (
                    f"明白，菜单里的{group}保留 {expected} 道。"
                    f"已把多出的“{old_names}”替换为“{new_names}”，其余菜品保持不变。"
                )
            return f"明白，菜单里的{group}已经是 {expected} 道，其他菜品不需要调整。"
        members = constraint_validation.get("member_constraints", {})
        if (members.get("split_tastes") and members["passed"] and not intent.target_recipe_names
                and intent.action in {IntentAction.INITIAL_PLAN, IntentAction.ADD_CONSTRAINT,
                                      IntentAction.UPDATE_CONSTRAINT, IntentAction.INCLUDE_INGREDIENT,
                                      IntentAction.INCLUDE_TASTE}):
            spicy = members["spicy_dishes"][0]
            mild = members["non_spicy_dishes"][0]
            parts = [f"想吃辣的可以吃「{spicy}」，不吃辣的可以吃「{mild}」。"]
            for group in constraint_validation.get("choice_groups", []):
                if group["passed"] and group["matching_dishes"] and group["matching_dishes"][0] not in {spicy, mild}:
                    parts.append(f"这桌选了「{group['matching_dishes'][0]}」来搭配。")
            if constraint_validation.get("ingredient_reuse_required"):
                shared = constraint_validation["ingredient_reuse"]["shared_dishes"]
                if shared:
                    ingredient = max(shared, key=lambda key: len(shared[key]))
                    first, second = shared[ingredient][:2]
                    parts.append(f"「{first}」和「{second}」都用到{ingredient}，可以一起备料。")
            if constraint_validation.get("max_total_time_minutes") and constraint_validation["total_time_passed"]:
                parts.append(f"几道菜并行做，整桌预计约 {constraint_validation['estimated_total_minutes']} 分钟。")
            return "".join(parts)
        if removed:
            old_names = "、".join(recipe.name for recipe in removed)
            new_names = "、".join(recipe.name for recipe in added)
            if not added:
                return f"这次去掉了“{old_names}”。" + ("保留了" + "、".join(r.name for r in kept) + "。" if kept else "")
            if len(removed) == 1 and len(added) == 1 and kept:
                return f"好的，已把“{old_names}”替换为“{new_names}”，其余搭配保持不变。"
            if kept:
                return f"换下“{old_names}”，改为“{new_names}”。保留了" + "、".join(r.name for r in kept) + "。"
            return f"按新要求重新安排了这一餐：{new_names}。"
        if added:
            blueprint = constraint_validation.get("menu_blueprint", {})
            if blueprint.get("passed") and blueprint.get("expected", {}).get("NON_SOUP"):
                staples = [r.name for r in menu if is_primary_staple(r) and not RecommendationEligibilityPolicy.is_soup(r)]
                if staples:
                    return ("这一餐安排了" + "、".join(r.name for r in menu) + "。共"
                            + str(len(menu)) + "道，主食「" + staples[0] + "」已计入其中。")
            cuisine = preferred_cuisine(set(intent.style_preferences))
            if ("PRESENTABLE" in intent.style_preferences and cuisine
                    and all(dish_style_evidence(recipe, cuisine) for recipe in menu)):
                style = "西式" if cuisine == "WESTERN_STYLE" else "中式"
                reply = f"这次按{style}搭配，安排了" + "、".join(r.name for r in menu) + "。"
                starter = next((r.name for r in menu if "沙拉" in r.name or r.name.endswith("浓汤")), None)
                main = next((r.name for r in menu if r.name != starter
                             and ("牛排" in r.name or r.name.endswith(("意面", "意大利面")))), None)
                if starter and main:
                    reply += f"可以先上「{starter}」，再趁热上「{main}」。"
                return reply
            return "这一餐已经安排好：" + "、".join(recipe.name for recipe in menu) + "。想换口味或减少步骤，可以接着说。"
        if constraint_validation.get("all_passed"):
            if "FAT_LOSS" in intent.style_preferences:
                count = f"{intent.people_count} 人" if intent.people_count else "这顿"
                return f"保留这套餐，按{count}的食量准备。蔬菜可以多留一些，拌饭或配菜的油和酱汁分开放，按需添加。"
            if intent.exclude_ingredients:
                return f"可以，这套餐里没有你不想吃的{'、'.join(intent.exclude_ingredients)}，后续调整也会继续避开。"
            if intent.exclude_tastes:
                return f"没问题，目前搭配没有明显的{'、'.join(intent.exclude_tastes)}味，先按这套保留。"
            if intent.include_tastes:
                evidence = constraint_validation.get("taste_matches", {})
                named = [r.name for r in menu if any(r.recipe_id in evidence.get(t, {}) for t in intent.include_tastes)]
                if named:
                    return "可以保留当前菜单，" + "、".join(f"「{n}」" for n in named) + "已经有你想要的口味。"
                return f"好，目前菜单里已经有符合“{'、'.join(intent.include_tastes)}”口味的菜，其他搭配先不动。"
            if intent.style_preferences:
                return "没问题，这套餐本身已经贴合你刚说的感觉，我先不打乱原来的搭配。"
            return "好的，这套搭配已经符合你刚刚补充的要求，先保持不变。"
        failed = [
            item["recipe_name"] for item in constraint_validation.get("dish_results", []) if not item.get("passed")
        ]
        reasons = list(constraint_validation.get("failure_reasons", []))
        detail = "、".join(failed or reasons or ["部分要求"])
        return f"我重新核对了真实菜谱，当前候选还不能稳妥满足所有要求，主要需要留意：{detail}。可以放宽一道软性偏好吗？"

    @staticmethod
    def _dish_answer(intent: ConversationIntent, message: str, menu: list[Recipe]) -> str:
        targets = [recipe for recipe in menu if recipe.name in intent.target_recipe_names]
        if not targets and len(menu) == 1:
            targets = menu
        if not targets:
            names = "、".join(recipe.name for recipe in menu)
            return f"你指的是哪一道？现在菜单里有：{names}。" if names else "还没有当前菜单，可以先让我安排一餐。"
        recipe = targets[0]
        if "辣" in message:
            proof = taste_evidence(recipe, "辣")[1]
            if proof:
                return f"「{recipe.name}」有辣味，{proof}。菜单保持原样。"
            return f"「{recipe.name}」的原方里没找到足以确认成菜辣味的依据。菜单保持原样。"
        return (
            f"“{recipe.name}”预计约 {recipe.estimated_cooking_time} 分钟，主要食材有"
            f"{'、'.join(ingredient.canonical_name for ingredient in recipe.ingredients[:6])}。这只是查看信息，菜单没有变化。"
        )
