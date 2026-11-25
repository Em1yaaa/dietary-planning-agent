"""LangDiet-Qwen：融合 LangChain 多链、实体词典与知识图谱 CQL 模板的意图识别模型。

对外两个入口：
- ``LangDietQwen.recognize``：单句识别，返回意图、词槽与图谱查询
- ``LangDietQwen.from_repository``：从 2000 道菜谱编译实体词典后构建
"""

from __future__ import annotations

from app.langdiet.chain import (
    INTENT_LABELS,
    RULE_THRESHOLD,
    LangChainLLM,
    LangDietQwen,
    RecognitionResult,
)
from app.langdiet.cql import CQLQuery, CQLTemplates
from app.langdiet.dictionary import Entity, EntityDictionary
from app.langdiet.templates import Candidate, TemplateChain

__all__ = [
    "CQLQuery",
    "CQLTemplates",
    "Candidate",
    "Entity",
    "EntityDictionary",
    "INTENT_LABELS",
    "LangChainLLM",
    "LangDietQwen",
    "RULE_THRESHOLD",
    "RecognitionResult",
    "TemplateChain",
]
