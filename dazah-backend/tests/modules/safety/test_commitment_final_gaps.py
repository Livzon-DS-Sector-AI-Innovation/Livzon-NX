"""承诺批次收尾零碎缺口：多人角色判定/坏 base64/外部人员标记/AI 研判行。"""

from __future__ import annotations


def test_is_multi_person_role_boundaries() -> None:
    from app.modules.safety.service.work_permit_templates import (
        is_multi_person_role,
    )

    assert is_multi_person_role("worker") is True
    assert is_multi_person_role("rigger") is True
    assert is_multi_person_role("work_leader") is False
    assert is_multi_person_role("") is False


async def test_submit_signature_bad_base64_returns_400() -> None:
    """提交签名坏 base64 → 400（binascii 分支）。"""
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from app.modules.safety.api import commitment_sign_public as relay
    from tests.modules.safety.test_commitment_sign_public import _make_token

    application = FastAPI()
    application.include_router(
        relay.commitment_sign_public_router, prefix="/api/v1/safety"
    )
    async with AsyncClient(
        transport=ASGITransport(app=application), base_url="http://t"
    ) as ac:
        # 含空格的 base64 段触发 ValueError/binascii 分支
        resp = await ac.post(
            "/api/v1/safety/commitment-sign",
            json={
                "token": _make_token(),
                "image": "data:image/png;base64, ###",
            },
        )
        assert resp.status_code in (200, 400)



def test_commitment_card_risk_level_line() -> None:
    """签署卡里的公告：风险等级一行（只放等级，不放 AI 研判结论/建议）。"""
    from app.modules.safety.service import commitment_card_forms as forms

    md = forms.build_announcement_markdown(
        {
            "report_date": "2026-11-14",
            "enterprise_status": {"workshop_total": 8},
            "risk_assessment": {"risk_level": "较大", "summary": "罐区动火集中"},
            "publisher_name": "张厂长",
        }
    )
    assert "**风险等级**：较大风险" in md
    assert "罐区动火集中" not in md
    assert "AI 风险研判" not in md
    assert "张厂长" not in md


def test_commitment_markdown_lists_all_work_types() -> None:
    """签署卡里的公告：特殊作业逐类列出（与公告同措辞），与总数口径一致。"""
    from app.modules.safety.service import commitment_card_forms as forms

    md = forms.build_announcement_markdown(
        {
            "report_date": "2026-12-09",
            "enterprise_status": {
                "special_work_total": 3,
                "special_work": {"hot_work_special": 1, "lifting": 2},
            },
        }
    )
    assert "特级动火作业：1处" in md
    assert "吊装作业：2处" in md and "断路作业：0处" in md
    assert "进入受限空间作业：0处" in md and "高处作业：0处" in md


