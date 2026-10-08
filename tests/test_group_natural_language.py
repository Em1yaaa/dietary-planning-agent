import pytest

from app.conversation.intent import ConversationIntentParser

GROUP_MESSAGES = [
    f"{prefix}一家四口，小孩不吃辣，老人牙口不好"
    for prefix in ("", "周末", "今晚", "请帮我", "准备一顿", "家里要吃", "想安排", "我们是", "这次", "聚餐时")
] + [
    f"{prefix}一个人想吃辣，一个人一点辣都不想碰"
    for prefix in ("", "两个人吃饭，", "晚餐时", "我们这边", "口味有冲突，", "请兼顾，", "同桌两位，", "安排菜时，", "这顿饭", "聚餐中")
] + [
    f"{prefix}有孕妇，也有孩子不吃辣"
    for prefix in ("", "四个人里", "家里", "聚餐有", "今晚有", "请注意", "参与者中", "这桌有", "一起吃的有", "客人里")
]


@pytest.mark.parametrize("message", GROUP_MESSAGES)
def test_dialogue_derived_participant_contexts(message: str) -> None:
    intent = ConversationIntentParser().parse(message, [], False)
    assert intent.participant_contexts
    if "老人" in message: assert any(x.get("group") == "elderly" for x in intent.participant_contexts)
    if "一个人想吃辣" in message: assert len(intent.participant_contexts) == 2
    if "孕妇" in message: assert any(x.get("group") == "pregnancy" for x in intent.participant_contexts)
