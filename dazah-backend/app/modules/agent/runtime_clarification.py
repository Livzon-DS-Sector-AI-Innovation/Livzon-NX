"""Validate the optional recommendation block in a streamed Agent reply."""

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

CLARIFICATION_MARKER = "```agent-clarification"
CLARIFICATION_PROMPT = (
    " 如果需求存在会明显改变结果的目标、范围或策略歧义，先用简短正文说明歧义，"
    "然后给出三个切实可行且有明显区别的推荐方案。"
    "每项写出简短标题和区别或适用条件。只基于已知事实，不编造数据或承诺已执行。"
    "正文不要重复列出方案，在末尾追加一个独立代码块，格式如下：\n"
    '```agent-clarification\n{"options":[{"title":"方案标题","description":"适用条件"}]}\n```\n'
    "options 必须包含三个对象。若需求已明确、只缺一个具体事实，"
    "或没有三个合理方案，正常回答或直接询问所缺信息，不要输出该代码块。"
)


class ClarificationOption(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=60, pattern=r"^[^\r\n]+$")
    description: str = Field(min_length=1, max_length=240, pattern=r"^[^\r\n]+$")


class ClarificationOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    options: list[ClarificationOption] = Field(min_length=3, max_length=3)

    @model_validator(mode="after")
    def validate_distinct_options(self) -> "ClarificationOptions":
        titles = {item.title.casefold() for item in self.options}
        descriptions = {item.description.casefold() for item in self.options}
        if len(titles) != 3 or len(descriptions) != 3:
            raise ValueError("Clarification options must be distinct")
        return self


def clarification_reply(
    content: str,
) -> tuple[str, ClarificationOptions | None]:
    summary, marker, block = content.partition(CLARIFICATION_MARKER)
    if not marker:
        return content, None
    summary = summary.rstrip() or "请补充需求或说明你希望优先考虑的条件。"
    block = block.strip()
    if not block.endswith("```"):
        return summary, None
    try:
        return summary, ClarificationOptions.model_validate_json(block[:-3])
    except ValidationError:
        return summary, None


def visible_reply_prefix(content: str) -> str:
    """Hold a partial marker across chunks and keep the encoded options off SSE."""
    visible, marker, _ = content.partition(CLARIFICATION_MARKER)
    if marker:
        return visible
    for length in range(len(CLARIFICATION_MARKER) - 1, 0, -1):
        if visible.endswith(CLARIFICATION_MARKER[:length]):
            return visible[:-length]
    return visible
