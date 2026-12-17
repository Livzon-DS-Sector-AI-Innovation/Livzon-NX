from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.core.exceptions import AppException
from app.core.llm.encryption import mask_api_key
from app.modules.environment.monitoring_analysis import (
    ChartSample,
    RuleHit,
    SeriesPoint,
    evaluate_series,
    explain_chart_findings,
    explain_hit,
    notify_hits,
    scan_chart_findings,
)
from app.modules.environment.settings_service import (
    public_test_failure_message,
    require_sendable_recipient,
    select_feishu_app,
    should_replace_secret,
)


def test_masked_secret_is_not_written_again() -> None:
    current = "cli_abc1234567secret"
    assert should_replace_secret(mask_api_key(current), current) is False
    assert should_replace_secret("a-different-secret", current) is True


def test_connection_failure_does_not_echo_the_secret() -> None:
    secret = "environment-app-secret"
    message = public_test_failure_message(RuntimeError(f"token rejected for {secret}"))
    assert secret not in message
    assert message == "飞书应用连接失败"


def test_environment_feishu_app_is_preferred() -> None:
    own = ("cli_environment", "environment-secret")
    shared = ("cli_safety", "safety-secret")
    assert select_feishu_app(own, shared) == own
    assert select_feishu_app(("", ""), shared) == shared
    assert select_feishu_app(None, shared) == shared
    assert select_feishu_app(None, None) is None


def test_name_only_recipient_is_rejected() -> None:
    with pytest.raises(AppException) as caught:
        require_sendable_recipient(user_id=None, open_id="", name="张三")
    assert caught.value.status_code == 422


def _point(hour: int, value: float, flag: str = "N") -> SeriesPoint:
    return SeriesPoint(datetime(2026, 12, 11, hour, tzinfo=UTC), value, flag)


def test_spike_and_rising_hit_while_a_flat_series_does_not() -> None:
    common = dict(
        station_mn="40164001201528",
        station_name="热动站",
        factor_code="a21002",
        factor_name="氮氧化物",
    )
    flat = [_point(hour, 10) for hour in range(6)]
    assert evaluate_series(flat, ratio=1.5, trend_points=3, **common) is None
    spike = flat + [_point(6, 30)]
    assert (
        evaluate_series(spike, ratio=1.5, trend_points=3, **common).condition
        == "anomaly"
    )
    noise = [_point(hour, 10 + hour * 0.2) for hour in range(6)]
    assert evaluate_series(noise, ratio=1.5, trend_points=3, **common) is None
    rising = [
        _point(hour, value) for hour, value in enumerate([10, 10, 10, 12, 16, 22])
    ]
    assert (
        evaluate_series(rising, ratio=1.5, trend_points=3, **common).condition
        == "rising"
    )
    over = [_point(hour, 250) for hour in range(4)]
    raw = evaluate_series(over, ratio=1.5, trend_points=3, **common)
    assert raw is None
    converted = dict(common)
    converted["factor_code"] = "ZSa21002"
    converted["factor_name"] = "氮氧化物折算"
    hit = evaluate_series(over, ratio=1.5, trend_points=3, **converted)
    assert (
        hit is not None
        and hit.condition == "anomaly"
        and "超过标准≤200" in hit.rule_text
    )
    low_ph = evaluate_series(
        [_point(hour, 5.5) for hour in range(4)],
        ratio=1.5,
        trend_points=3,
        station_mn="40164001201532",
        station_name="污水总排口",
        factor_code="w01001",
        factor_name="pH",
    )
    assert low_ph is not None and "低于标准6～9" in low_ph.rule_text


@pytest.mark.asyncio
async def test_mismatched_model_text_falls_back_to_the_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hit = RuleHit(
        "40164001201528",
        "热动站",
        "a21002",
        "氮氧化物",
        "anomaly",
        _point(1, 1).at,
        "规则结论",
    )

    async def wrong(*args, **kwargs):
        return {
            "station_mn": "other",
            "factor_code": "a21002",
            "summary": "模型改了站点",
        }

    monkeypatch.setattr(
        "app.core.llm.llm_client", SimpleNamespace(chat_json=wrong)
    )
    assert await explain_hit(hit) == "规则结论"


@pytest.mark.asyncio
async def test_same_hit_is_not_sent_twice_and_only_to_that_station() -> None:
    hit = RuleHit(
        "40164001201528",
        "热动站",
        "a21002",
        "氮氧化物",
        "rising",
        _point(1, 1).at,
        "规则结论",
    )
    sent: list[str] = []

    async def sender(open_id: str, text: str) -> None:
        sent.append(open_id)
        assert "规则结论" in text

    async def explain(item: RuleHit) -> str:
        return item.rule_text

    day = hit.at.date()
    first = await notify_hits(
        [hit],
        {"40164001201528": ["ou_heat"], "40164001201532": ["ou_water"]},
        set(),
        day,
        sender,
        explain,
    )
    second = await notify_hits(
        [hit],
        {"40164001201528": ["ou_heat"]},
        {(hit.station_mn, hit.factor_code, hit.condition, day)},
        day,
        sender,
        explain,
    )
    assert [item["success"] for item in first] == [True]
    assert sent == ["ou_heat"]
    assert second == []


def test_chart_scan_marks_flags_rises_and_spikes() -> None:
    names = {"a21002": "氮氧化物"}
    flagged = scan_chart_findings(
        {"a21002": [ChartSample("2026-12-11 01:00:00", 10, "D")]},
        names=names,
        ratio=1.5,
        trend_points=3,
        station_name="热动站",
    )
    assert flagged[0]["label"] == "故障"
    assert "标记为故障" in flagged[0]["text"]
    wiggle = scan_chart_findings(
        {
            "a21002": [
                ChartSample(f"2026-12-11 0{hour}:00:00", 10 + hour * 0.3, "N")
                for hour in range(1, 8)
            ]
        },
        names=names,
        ratio=1.5,
        trend_points=3,
        station_name="热动站",
    )
    assert wiggle == []
    rising = scan_chart_findings(
        {
            "a21002": [
                ChartSample(f"2026-12-11 0{hour}:00:00", value, "N")
                for hour, value in enumerate([10, 10, 10, 10, 16, 20, 28], start=1)
            ]
        },
        names=names,
        ratio=1.5,
        trend_points=3,
        station_name="热动站",
    )
    assert [item["condition"] for item in rising] == ["rising"]
    assert rising[0]["time"] == "2026-12-11 07:00:00"
    assert "整体上升" in rising[0]["text"]
    flat = scan_chart_findings(
        {
            "a21002": [
                ChartSample(f"2026-12-11 0{hour}:00:00", 10, "N")
                for hour in range(1, 6)
            ]
        },
        names=names,
        ratio=1.5,
        trend_points=3,
        station_name="热动站",
    )
    assert flat == []
    spike = scan_chart_findings(
        {
            "a21002": [
                ChartSample(f"2026-12-11 0{hour}:00:00", 10, "N")
                for hour in range(1, 5)
            ]
            + [ChartSample("2026-12-11 05:00:00", 40, "N")]
        },
        names=names,
        ratio=1.5,
        trend_points=3,
        station_name="热动站",
    )
    assert "明显高于这段历史" in spike[-1]["text"]


@pytest.mark.asyncio
async def test_chart_explanation_keeps_the_rule_when_the_model_changes_the_point(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    findings = [
        {
            "time": "2026-12-11 05:00:00",
            "code": "a21002",
            "factor": "氮氧化物",
            "condition": "anomaly",
            "label": "异常",
            "text": "规则结论",
        }
    ]

    async def wrong(*args, **kwargs):
        return {
            "items": [
                {
                    "time": "2026-12-11 01:00:00",
                    "code": "other",
                    "summary": "模型改了点",
                }
            ]
        }

    monkeypatch.setattr(
        "app.core.llm.llm_client", SimpleNamespace(chat_json=wrong)
    )
    assert (await explain_chart_findings(findings, "40164001201528"))[0][
        "text"
    ] == "规则结论"
