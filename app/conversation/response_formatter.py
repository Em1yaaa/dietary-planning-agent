from __future__ import annotations

from typing import Any

from app.conversation.intent import ConversationIntent, IntentAction
from app.conversation.ontology import FoodCategoryOntology
from app.core import Recipe


class ConversationResponseFormatter:
    """Translate verified state changes into calm, user-facing Chinese copy."""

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
            return "现在这套餐包含" + "、".join(recipe.name for recipe in menu) + "。你想了解哪一道，或希望调整什么？"
        if intent.action == IntentAction.CONFIRM:
            return "好，就按这套安排。之后想换菜或追加要求，随时告诉我。"
        if intent.action == IntentAction.GENERAL_CHAT:
            return "我在。你可以告诉我想吃什么、手头有哪些食材，或希望这一餐更清淡、快捷一些。"
        if intent.needs_clarification:
            return intent.clarification_question or "我还不确定你想调整哪一道，可以说一下菜名吗？"
        if inventory_shortage:
            missing = [
                name for name, used in constraint_validation.get("available_ingredients_used", {}).items() if not used
            ]
            return (
                "根据真实菜谱库，只用现有食材还凑不出一套完整又均衡的正餐。"
                f"目前还缺少能覆盖“{'、'.join(missing)}”的合适搭配，要不要允许补充一种常见食材？"
            )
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
        if removed:
            old_names = "、".join(recipe.name for recipe in removed)
            new_names = "、".join(recipe.name for recipe in added)
            if len(removed) == 1 and len(added) == 1:
                return f"好的，已把“{old_names}”替换为“{new_names}”，其余搭配保持不变。"
            return f"已经按你刚刚的要求调整了部分菜品：换下“{old_names}”，改为“{new_names}”。原来合适的搭配都保留着。"
        if added:
            return "这一餐已经安排好：" + "、".join(recipe.name for recipe in menu) + "。想换口味或减少步骤，可以接着说。"
        if constraint_validation.get("all_passed"):
            if intent.exclude_ingredients:
                return f"可以，这套餐里没有你不想吃的{'、'.join(intent.exclude_ingredients)}，后续调整也会继续避开。"
            if intent.exclude_tastes:
                return f"没问题，目前搭配没有明显的{'、'.join(intent.exclude_tastes)}味，先按这套保留。"
            if intent.include_tastes:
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
        spicy_terms = ("辣椒", "小米椒", "泡椒", "剁椒", "辣椒油", "辣椒酱", "辣椒粉")
        spicy = "辣" in recipe.taste_tags or any(term in recipe.ingredients_raw for term in spicy_terms)
        if "辣" in message:
            evidence = [term for term in spicy_terms if term in recipe.ingredients_raw]
            if spicy:
                return f"“{recipe.name}”属于辣味菜，菜谱中可见{'、'.join(evidence[:3]) or '辣味标签'}。我没有改动菜单。"
            return f"“{recipe.name}”没有识别到明确辣味标签或辣椒类食材，我没有改动菜单。"
        return (
            f"“{recipe.name}”预计约 {recipe.estimated_cooking_time} 分钟，主要食材有"
            f"{'、'.join(ingredient.canonical_name for ingredient in recipe.ingredients[:6])}。这只是查看信息，菜单没有变化。"
        )
