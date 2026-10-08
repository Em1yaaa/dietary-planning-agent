from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import ClassVar

from app.conversation import ConversationState
from app.conversation.ontology import FoodCategoryOntology
from app.core import Recipe


@dataclass
class ReferenceResolution:
    recipe_ids: list[str] = field(default_factory=list)
    references: list[str] = field(default_factory=list)
    ambiguities: list[str] = field(default_factory=list)


class ReferenceResolver:
    """Resolve menu-grounded references without allowing the LLM to invent a dish."""

    _ordinals: ClassVar[dict[str, int]] = {
        "第一道": 0, "第一个": 0, "第二道": 1,
        "第二个": 1, "最后一道": -1, "最后一个": -1,
    }

    def __init__(self, ontology: FoodCategoryOntology) -> None:
        self.ontology = ontology

    def resolve(self, message: str, state: ConversationState, menu: list[Recipe]) -> ReferenceResolution:
        result = ReferenceResolution()
        for recipe in menu:
            if recipe.name in message:
                result.recipe_ids.append(recipe.recipe_id)
                result.references.append(recipe.name)
        if result.recipe_ids:
            return result

        for token, index in self._ordinals.items():
            if token in message and menu:
                recipe = menu[index]
                result.recipe_ids.append(recipe.recipe_id)
                result.references.append(token)
                return result

        if "刚换的" in message and state.last_replaced_recipe:
            result.recipe_ids.append(state.last_replaced_recipe)
            result.references.append("刚换的")
            return result

        category_mentions = self.ontology.detect_mentions(message)
        deictic = bool(re.search(r"这个|那个|这道|那道|刚才那个", message))
        if deictic and category_mentions:
            category = category_mentions[0][0]
            matches = [recipe for recipe in menu if self.ontology.matches(recipe, category)]
            if len(matches) == 1:
                result.recipe_ids.append(matches[0].recipe_id)
                result.references.append(category_mentions[0][1])
                return result
            if len(matches) > 1:
                result.ambiguities.append(f"当前菜单有多道{self.ontology.label(category)}")
                return result

        if deictic:
            focused_id = state.last_focus or state.last_mentioned_recipe
            if focused_id and any(recipe.recipe_id == focused_id for recipe in menu):
                result.recipe_ids.append(focused_id)
                result.references.append("当前指代")
            else:
                result.ambiguities.append("无法确定你指的是哪一道菜")
        return result
