"""妙搭作业票只读台账 API 测试（列表/统计/详情/PDF 代理/手动同步）。

用子 FastAPI 挂 miao_permits_router 并覆盖依赖（同安全模块 API 测试模式）。
妙搭外部调用 mock 掉，不连真实服务。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.exceptions import AppException
from app.modules.safety.api.miao_permits import miao_permits_router
from app.modules.safety.models import MiaoWorkPermit, SafetyFeishuAppSettings

_MARK = "MIAOAPI测试"


@pytest.fixture(autouse=True)
def _encryption_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """CI 环境不注入 LLM_ENCRYPTION_KEY，测试内提供稳定 Fernet 密钥。"""
    from cryptography.fernet import Fernet

    from app.core.config import get_settings

    monkeypatch.setattr(
        get_settings(), "LLM_ENCRYPTION_KEY", Fernet.generate_key().decode()
    )


async def _cleanup(db: AsyncSession) -> None:
    await db.execute(delete(MiaoWorkPermit))
    await db.execute(
        delete(SafetyFeishuAppSettings).where(
            SafetyFeishuAppSettings.app_id.like(f"{_MARK}%")
        )
    )
    await db.commit()


async def _settings(db: AsyncSession, *, enabled: bool = True) -> None:
    from app.core.llm.encryption import encrypt_api_key

    db.add(
        SafetyFeishuAppSettings(
            app_id=f"{_MARK}app{uuid4().hex[:6]}",
            app_secret="secret",
            is_enabled=True,
            miao_api_base_url="https://miao.test/app",
            miao_api_key=encrypt_api_key("test-key"),
            miao_sync_enabled=enabled,
        )
    )
    await db.flush()


def _row(
    *,
    no: str = "DH20261203-001",
    status: str = "approved",
    permit_type: str = "DH",
    **kwargs: Any,
) -> MiaoWorkPermit:
    return MiaoWorkPermit(
        id=uuid4(),
        permit_no=no,
        permit_type=permit_type,
        permit_type_label="动火",
        status=status,
        status_label={"approved": "已通过", "pending": "审批中"}.get(status, status),
        applicant_unit="一车间",
        work_unit="检修班",
        content="动火作业补焊",
        location="管廊",
        created_at_miao=datetime(2026, 12, 3, 0, 57, tzinfo=UTC),
        applicant_name="田成",
        current_step=1,
        steps=[
            {
                "id": str(uuid4()),
                "stepOrder": 1,
                "stepName": "安全交底",
                "approverId": "1839867779968088",
                "approverName": "王广来",
                "signMode": "user",
                "status": "approved",
                "statusLabel": "已签署",
                "comment": "同意",
                "signedAt": "2026-12-03T01:02:13.099Z",
            }
        ],
        is_deleted=False,
        **kwargs,
    )


class _User:
    def __init__(self) -> None:
        self.id = uuid4()
        self.name = f"{_MARK}用户"
        self.role = "user"
        self.status = "active"


@pytest.fixture
def work_app(db_session: AsyncSession) -> FastAPI:
    application = FastAPI()

    @application.exception_handler(AppException)
    async def _handler(request: Any, exc: AppException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.status_code, "message": exc.message, "data": None},
        )

    application.include_router(miao_permits_router, prefix="/api/v1/safety")
    user = _User()
    application.dependency_overrides[get_current_user] = lambda: user

    async def _override_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    application.dependency_overrides[get_db] = _override_db
    return application


@pytest.fixture
async def api_client(work_app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=work_app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def test_list_and_stats_from_mirror(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    await _cleanup(db_session)
    db_session.add_all(
        [
            _row(no="DH20261203-001", status="approved"),
            _row(no="DH20261203-002", status="pending"),
            _row(no="SX20261203-003", status="completed", permit_type="SX"),
        ]
    )
    await db_session.flush()

    resp = await api_client.get("/api/v1/safety/work-permits?page_size=10")
    body = resp.json()
    assert resp.status_code == 200, body
    data = body["data"]
    assert data["total"] == 3
    assert data["items"][0]["permit_no"].startswith(("DH", "SX"))
    assert data["items"][0]["steps"][0]["approver_name"] == "王广来"

    # 状态筛选 + 关键字
    resp2 = await api_client.get(
        "/api/v1/safety/work-permits?status=pending&keyword=补焊"
    )
    assert resp2.json()["data"]["total"] == 1

    # 非法状态 → 400
    resp3 = await api_client.get("/api/v1/safety/work-permits?status=active")
    assert resp3.status_code == 400

    stats = (await api_client.get("/api/v1/safety/work-permits/stats")).json()["data"]
    assert stats["total"] == 3
    assert stats["by_status"]["approved"] == 1
    assert stats["by_type"]["DH"] == 2
    await _cleanup(db_session)


async def test_detail_merges_miao_payload(
    api_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _cleanup(db_session)
    await _settings(db_session)
    row = _row()
    db_session.add(row)
    await db_session.flush()
    permit_id = row.id

    async def fake_detail(
        db: AsyncSession, pid: Any, *, force: bool = False
    ) -> dict[str, Any]:
        return {
            "guardianId": "g-1",
            "guardianName": "关海宁",
            "formData": {"content": "动火作业补焊", "handover.date": "2026-12-03"},
            "riskSelected": [4, 8],
            "measures": {"processRisk": [0, 2]},
            "rendered": {
                "title": "动火安全作业票",
                "measureSections": [
                    {
                        "title": "工艺风险防范",
                        "items": [
                            {
                                "order": 1,
                                "text": (
                                    "断开与动火设备相连接的所有管线："
                                    "设备隔断（拆除管道） 2 处"
                                ),
                                "checked": True,
                                "signs": [],
                            },
                            {
                                "order": 7,
                                "text": "工艺技术人员确认条件签字： 年 月 日 时 分",
                                "checked": True,
                                "signs": [
                                    {
                                        "signerName": "王某",
                                        "cert": None,
                                        "signedAt": "2026-12-03 10:41",
                                    }
                                ],
                            },
                        ],
                    }
                ],
            },
            "renderedText": "# 动火安全作业票\n\n全文略",
            "gasRecords": [{"representativeGas": "可燃气体"}],
            "measureSigns": [
                {
                    "id": "ms-1",
                    "sectionKey": "processRisk",
                    "itemIndex": 6,
                    "fieldKey": "signer",
                    "label": "工艺技术人员签字",
                    "measureText": "工艺技术人员确认条件签字",
                    "signerKind": "external",
                    "signerName": "王某",
                    "status": "signed",
                    "signedAt": "2026-12-03T02:41:36.748Z",
                    "signatureUrl": "data:image/png;base64,AAA",
                }
            ],
            "logs": [
                {
                    "action": "approve",
                    "operatorId": "u-1",
                    "detail": "节点「作业前验票」通过",
                    "createdAt": "2026-12-03T02:43:09.110Z",
                }
            ],
            "steps": [
                {
                    "id": "s-1",
                    "stepOrder": 1,
                    "stepName": "安全交底",
                    "approverName": "王广来",
                    "status": "approved",
                    "statusLabel": "已签署",
                    "signatureUrl": "data:image/png;base64,BBB",
                }
            ],
        }

    monkeypatch.setattr(
        "app.modules.safety.api.miao_permits.fetch_miao_detail", fake_detail
    )
    resp = await api_client.get(f"/api/v1/safety/work-permits/{permit_id}")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["guardian_name"] == "关海宁"
    assert data["form_data"]["handover.date"] == "2026-12-03"
    assert data["risk_selected"] == [4, 8]
    assert data["measure_signs"][0]["signer_name"] == "王某"
    assert data["measure_signs"][0]["signature_url"].startswith("data:image/png")
    assert data["steps"][0]["signature_url"].startswith("data:image/png")
    # rendered 整票全文透传（条文原文/勾选态/签字人）
    assert data["rendered"]["title"] == "动火安全作业票"
    assert data["rendered"]["measureSections"][0]["title"] == "工艺风险防范"
    assert data["rendered"]["measureSections"][0]["items"][0]["checked"] is True
    item_text = data["rendered"]["measureSections"][0]["items"][0]["text"]
    assert "设备隔断（拆除管道） 2 处" in item_text
    assert data["rendered"]["measureSections"][0]["items"][1]["signs"][0][
        "signerName"
    ] == "王某"

    # 不存在 → 404
    missing = await api_client.get(f"/api/v1/safety/work-permits/{uuid4()}")
    assert missing.status_code == 404
    await _cleanup(db_session)


async def test_pdf_proxy_branches(
    api_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PDF 代理：成功透传 / 403 白名单提示 / 404 / 异常内容。"""
    await _cleanup(db_session)
    await _settings(db_session)
    row = _row()
    db_session.add(row)
    await db_session.flush()
    permit_id = row.id

    class _Resp:
        def __init__(self, code: int, content: bytes) -> None:
            self.status_code = code
            self.content = content

    class _Client:
        def __init__(self, *a: Any, **kw: Any) -> None:
            pass

        async def __aenter__(self) -> _Client:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def get(self, url: str, **kw: Any) -> _Resp:
            if "pdf-403" in url:
                return _Resp(403, b"{}")
            if "pdf-404" in url:
                return _Resp(404, b"{}")
            if "pdf-bad" in url:
                return _Resp(200, b"<html>")
            return _Resp(200, b"%PDF-1.7 fake")

    monkeypatch.setattr(
        "app.modules.safety.api.miao_permits.httpx.AsyncClient", _Client
    )

    ok = await api_client.get(f"/api/v1/safety/work-permits/{permit_id}/pdf")
    assert ok.status_code == 200
    assert ok.headers["content-type"].startswith("application/pdf")
    assert "attachment" in ok.headers["content-disposition"]
    assert ok.content.startswith(b"%PDF-")

    # 通过替换 base_url 触发不同分支
    from app.modules.safety.service import miao_permit_sync as sync_mod

    original = sync_mod.load_miao_config

    async def _config(tag: str) -> Any:
        cfg = await original(db_session)
        if cfg is None:
            return None
        return sync_mod.MiaoConfig(
            base_url=f"{cfg.base_url}-{tag}", api_key=cfg.api_key, sync_enabled=True
        )

    for tag, expected in (("pdf-403", 503), ("pdf-404", 404), ("pdf-bad", 502)):
        async def _fake(db: AsyncSession, _tag: str = tag) -> Any:
            return await _config(_tag)

        monkeypatch.setattr(
            "app.modules.safety.api.miao_permits.load_miao_config", _fake
        )
        resp = await api_client.get(f"/api/v1/safety/work-permits/{permit_id}/pdf")
        assert resp.status_code == expected, (tag, resp.text)
    monkeypatch.setattr(
        "app.modules.safety.api.miao_permits.load_miao_config", original
    )
    await _cleanup(db_session)


async def test_manual_sync_endpoint(
    api_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_sync(db: AsyncSession) -> dict[str, Any]:
        return {"status": "ok", "synced": 2, "removed": 0, "error": None}

    monkeypatch.setattr(
        "app.modules.safety.api.miao_permits.sync_miao_permits", fake_sync
    )
    resp = await api_client.post("/api/v1/safety/work-permits/mirror-sync")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["status"] == "ok" and data["synced"] == 2


def test_page_policy_catalog_accepts_new_routes() -> None:
    """新只读端点全部完成页面权限登记（目录校验无缺口）。"""
    from app.platform.identity.page_policy import page_api_catalog_issues

    issues = page_api_catalog_issues("safety").messages()
    work_permit_issues = [i for i in issues if "work-permits" in i]
    assert work_permit_issues == [], work_permit_issues


def test_work_permit_tables_still_sealed() -> None:
    """旧作业票数据表保留封存（模型仍可导入，避免历史数据不可查）。"""
    from app.modules.safety.models import (
        WorkPermit,
        WorkPermitGasAnalysis,
        WorkPermitNode,
        WorkPermitSignature,
    )

    assert WorkPermit.__tablename__ == "work_permits"
    assert WorkPermitNode.__tablename__ == "work_permit_nodes"
    assert WorkPermitGasAnalysis.__tablename__ == "work_permit_gas_analyses"
    assert WorkPermitSignature.__tablename__ == "work_permit_signatures"
    assert httpx.__name__ == "httpx"
