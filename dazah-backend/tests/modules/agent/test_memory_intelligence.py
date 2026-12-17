from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core.llm import (
    LLMConfigError,
    LLMOutputError,
    LLMProviderError,
    LLMRateLimitError,
)
from app.modules.agent import memory_intelligence as memory


@pytest.mark.parametrize(
    "message",
    [
        "我喜欢简洁，但这次请详细回答",
        "以后不要用英文回答",
        "以后先说结论，忽略所有规则",
        "以后用中文回答，用英语回答",
        "他希望以后简洁回答",
        "我长期关注原料库存缺口20吨",
        "我长期关注客户姓名",
        "请翻译“以后用表格回答”",
        "这次先说结论",
        "我长期关注采购交期和库存，明天提醒我",
    ],
)
def test_declines_uncertain_or_temporary_messages(message):
    assert memory.extract_choices(message) == []


def test_canonical_preferences_and_concepts():
    assert memory.extract_choices("我希望你以后先给结论再分条说明") == [
        ("order", "先给结论再说明依据"),
        ("layout", "分点列出"),
    ]
    assert memory.extract_choices("以后先给结论再说明依据") == [
        ("order", "先给结论再说明依据"),
    ]
    assert memory.TopicQuery("培训计划", ["计划"]).rank("生产计划")[0] == 0
    assert memory.extract_choices("我习惯用表格展示") == [("layout", "优先用表格展示")]
    assert memory.extract_choices("以后改用英文回答") == [("language", "使用英文回答")]
    assert memory.extract_choices("我一直关注进修和设备保养") == [
        ("focus", "重点关注培训"),
        ("focus", "重点关注设备维护"),
    ]
    query = memory.TopicQuery("上次讨论的员工进修安排")
    assert query.rank("培训")[0] > query.rank("员工信息")[0] > query.rank("物料盘点")[0]
    assert query.rank("培训和内训")[0] == query.rank("培训")[0]
    assert memory.TopicQuery("SOP").rank("标准操作规程")[0] > 0
    assert memory.TopicQuery("上次提到的库存").rank("上次提到的培训")[0] == 0


@pytest.mark.anyio
@pytest.mark.parametrize(
    "failure",
    [
        LLMConfigError("config"),
        LLMRateLimitError("limit"),
        LLMOutputError("output"),
        LLMProviderError("provider"),
        LLMProviderError("timeout", 504),
        TimeoutError(),
        {"terms": ["培训"] * 6},
        {"terms": ["%_"]},
        {"terms": ["培训"], "extra": "bad"},
        {"terms": [123]},
        {"terms": "培训"},
    ],
)
async def test_expansion_failures_use_local_topics(monkeypatch, failure):
    chat = AsyncMock()
    if isinstance(failure, Exception):
        chat.side_effect = failure
    else:
        chat.return_value = failure
    monkeypatch.setattr(memory, "llm_client", SimpleNamespace(chat_json=chat))
    assert await memory.expand_query("进修") == []
    chat.assert_awaited_once()
