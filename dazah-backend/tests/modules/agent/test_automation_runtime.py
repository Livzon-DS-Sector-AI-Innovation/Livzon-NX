from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.modules.agent.automation_runner import AgentAutomationRunner
from app.modules.agent.automation_runtime import apply_transforms, evaluate_condition
from app.modules.agent.automation_schema import (
    AnalysisStep,
    ConditionGroup,
    ConditionPredicate,
    TransformOperation,
)
from app.modules.agent.models import AgentAutomationRun


async def test_analysis_uses_active_provider_with_redaction(monkeypatch) -> None:
    analyze = AsyncMock(return_value={"output": {"count": 2}})
    monkeypatch.setattr(
        "app.modules.agent.automation_runner.llm_client",
        SimpleNamespace(chat_json=analyze),
    )
    output = await AgentAutomationRunner()._execute_analysis_step(
        run=AgentAutomationRun(),
        step=AnalysisStep(key="count", type="analysis", instruction="统计记录数"),
        outputs={},
    )
    assert output == {"count": 2}
    selection = analyze.await_args.kwargs["model_selection"]
    assert selection.should_redact and not selection.internal_only


def test_condition_groups_and_references_are_deterministic() -> None:
    expression = ConditionGroup(
        all=[
            ConditionPredicate(field="steps.query.count", op="gt", value=0),
            ConditionPredicate(field="trigger.factory", op="eq", value="F-1"),
        ]
    )

    assert evaluate_condition(
        expression,
        {"trigger": {"factory": "F-1"}, "steps": {"query": {"count": 2}}},
    )


def test_transform_pipeline_filters_sorts_limits_and_templates() -> None:
    context = {
        "steps": {
            "query": {
                "items": [
                    {"name": "A", "count": 1},
                    {"name": "B", "count": 3},
                    {"name": "C", "count": 2},
                ]
            }
        }
    }
    result = apply_transforms(
        [
            TransformOperation(
                op="filter",
                source="steps.query.items",
                field="count",
                operator="gt",
                value=1,
            ),
            TransformOperation(op="sort", field="count", descending=True),
            TransformOperation(op="limit", limit=1),
        ],
        context,
    )
    rendered = apply_transforms(
        [TransformOperation(op="template", template="共 {{steps.query.items}}")],
        context,
    )

    assert result == [{"name": "B", "count": 3}]
    assert rendered.startswith("共 [")
