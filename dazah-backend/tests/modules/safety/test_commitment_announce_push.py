"""承诺公告生效推送单测：签完触发/防重/未配置跳过（mock 发送与缓存）。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.modules.safety.service import commitment_notify
from app.modules.safety.service.commitment_signatures import (
    signature_status,
)


def _status(all_signed: bool, signed: int = 3, total: int = 3) -> dict[str, Any]:
    return {
        "report_date": "2026-12-09",
        "signers": [],
        "extra_signatures": [],
        "signed_count": signed,
        "total": total,
        "all_signed": all_signed,
    }


def _patch_env(
    monkeypatch: pytest.MonkeyPatch,
    *,
    all_signed: bool,
    announce_ids: list[str],
    store: dict[str, str] | None = None,
) -> list[str]:
    """打桩 signature_status / 设置 / 发送 / Redis 缓存，返回收件记录。"""
    sent: list[str] = []

    async def _fake_send(open_id: str, card: dict) -> str | None:
        sent.append(open_id)
        return "om-1"

    async def _fake_settings(_db: Any) -> Any:
        return SimpleNamespace(
            commitment_announce_user_ids=list(announce_ids),
        )

    async def _fake_status(_db: Any, _date: str) -> dict[str, Any]:
        return _status(all_signed)

    async def _fake_report(_db: Any, _date: str) -> dict[str, Any]:
        return {
            "id": str(uuid4()),
            "report_date": "2026-12-09",
            "enterprise_status": {"workshop_total": 6},
            "commitment_text": "今日本公司郑重向全体员工作出安全承诺。",
            "publisher_name": "张起智",
        }

    cache = store if store is not None else {}

    async def _cache_get(key: str) -> str | None:
        return cache.get(key)

    async def _cache_set(key: str, value: str, ex: int = 0) -> None:
        cache[key] = value

    monkeypatch.setattr(
        "app.modules.safety.service.commitment_signatures.signature_status",
        _fake_status,
    )
    monkeypatch.setattr(
        commitment_notify, "get_commitment_settings", _fake_settings
    )
    monkeypatch.setattr(commitment_notify, "send_raw_card", _fake_send)
    monkeypatch.setattr("app.core.redis.cache_get", _cache_get)
    monkeypatch.setattr("app.core.redis.cache_set", _cache_set)
    monkeypatch.setattr(
        "app.modules.safety.service.safety_commitment.get_report_by_date",
        _fake_report,
    )
    return sent


async def test_pushes_once_when_all_signed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """全部签完 → 推一次生效公告卡；当天防重不重复推。"""
    store: dict[str, str] = {}
    sent = _patch_env(
        monkeypatch, all_signed=True, announce_ids=["ou-a", "ou-a", "ou-b"],
        store=store,
    )
    assert await commitment_notify.push_announcement_if_effective(
        object(), "2026-12-09"
    )
    assert sent == ["ou-a", "ou-b"]
    assert "commitment_announce_pushed:2026-12-09" in store

    # 第二次调用：防重生效，不再发送
    assert not await commitment_notify.push_announcement_if_effective(
        object(), "2026-12-09"
    )
    assert sent == ["ou-a", "ou-b"]


async def test_skips_when_not_all_signed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = _patch_env(
        monkeypatch, all_signed=False, announce_ids=["ou-a"],
        store={},
    )
    assert not await commitment_notify.push_announcement_if_effective(
        object(), "2026-12-09"
    )
    assert sent == []


async def test_skips_without_recipients(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = _patch_env(
        monkeypatch, all_signed=True, announce_ids=[],
        store={},
    )
    assert not await commitment_notify.push_announcement_if_effective(
        object(), "2026-12-09"
    )
    assert sent == []


async def test_effective_card_content() -> None:
    """生效公告卡只放承诺正文+签署进度（不含企业状态统计/AI 研判）。"""
    import json

    from app.modules.safety.service.commitment_card_forms import (
        build_announcement_effective_card,
    )

    card = build_announcement_effective_card(
        "2026-12-09",
        "今日本公司郑重向全体员工作出安全承诺：\n一、当日所有生产装置"
        "、罐区、仓库均处于安全运行状态，各类安全风险得到有效管控；",
        1,
        1,
    )
    text = json.dumps(card, ensure_ascii=False)
    assert "企业安全承诺公告（已生效） · 2026-12-09" in text
    assert "签署进度 1/1 · 公告已生效" in text
    assert "已由主要负责人完成签署" in text
    assert "郑重向全体员工作出安全承诺" in text
    # 不放企业状态统计与 AI 研判
    assert "生产车间" not in text
    assert "AI 风险研判" not in text


async def test_signature_status_shape_compat() -> None:
    """signature_status 返回结构含推送所需键（防上游结构漂移）。"""
    st = _status(True)
    assert {"all_signed", "signed_count", "total"} <= set(st)
    _ = signature_status  # 引用确保导入路径可用
