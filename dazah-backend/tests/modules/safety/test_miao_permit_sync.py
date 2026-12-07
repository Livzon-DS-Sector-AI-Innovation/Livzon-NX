"""妙搭作业票镜像同步服务测试（mock httpx，不连真实妙搭）。

覆盖：配置缺失跳过 / 两轮拉取合并 / 分页翻页 / upsert 与软删保护 /
接口失败重试与错误记录 / 详情缓存 60 秒与失败回退。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.safety.models import MiaoWorkPermit, SafetyFeishuAppSettings
from app.modules.safety.service import miao_permit_sync as sync_mod

_MARK = "MIAOSYNC测试"


@pytest.fixture(autouse=True)
def _encryption_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """CI 环境不注入 LLM_ENCRYPTION_KEY，测试内提供稳定 Fernet 密钥。"""
    from cryptography.fernet import Fernet

    from app.core.config import get_settings

    monkeypatch.setattr(
        get_settings(), "LLM_ENCRYPTION_KEY", Fernet.generate_key().decode()
    )


def _permit_payload(
    *, permit_id: str, no: str, status: str = "pending", steps: int = 1
) -> dict[str, Any]:
    return {
        "id": permit_id,
        "permitNo": no,
        "permitType": "DH",
        "permitTypeLabel": "动火",
        "status": status,
        "statusLabel": "审批中" if status == "pending" else status,
        "applicantUnit": "一车间",
        "workUnit": "检修班",
        "content": "动火作业",
        "location": "管廊",
        "plannedStart": "",
        "plannedEnd": "",
        "createdAt": "2026-12-03T00:57:27.186Z",
        "createdBy": "1793018949118059",
        "applicantName": "田成",
        "currentStep": steps,
        "steps": [
            {
                "id": str(uuid4()),
                "stepOrder": 1,
                "stepName": "安全交底",
                "approverId": "1839867779968088",
                "approverName": "王广来",
                "signMode": "user",
                "status": "pending",
                "statusLabel": "待审批",
                "comment": "",
                "signedAt": None,
            }
        ],
    }


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict[str, Any] | bytes) -> None:
        self.status_code = status_code
        self._payload = payload
        if isinstance(payload, bytes):
            self.content = payload
            self.text = ""
        else:
            self.content = b""
            import json

            self.text = json.dumps(payload)
            self._json = payload

    def json(self) -> dict[str, Any]:
        return self._json  # type: ignore[attr-defined]

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request("GET", "https://miao.test")
            response = httpx.Response(self.status_code, request=request)
            raise httpx.HTTPStatusError(
                "error", request=request, response=response
            )


class _FakeClient:
    """按 URL 路径分发预设响应；记录调用以便断言。"""

    def __init__(self, routes: dict[str, list[_FakeResponse]]) -> None:
        self._routes = {k: list(v) for k, v in routes.items()}
        self.calls: list[tuple[str, dict[str, Any] | None]] = []

    def _pick(self, url: str) -> _FakeResponse:
        for key, responses in self._routes.items():
            if key in url:
                if len(responses) > 1:
                    return responses.pop(0)
                return responses[0]
        return _FakeResponse(404, {"error": "not found"})

    async def get(
        self, url: str, params: dict[str, Any] | None = None, headers: Any = None
    ) -> _FakeResponse:
        self.calls.append((url, params))
        query = ""
        if params:
            from urllib.parse import urlencode

            query = "?" + urlencode(params)
        return self._pick(url + query)

    async def __aenter__(self) -> _FakeClient:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None


async def _make_settings(
    db: AsyncSession, *, enabled: bool = True
) -> SafetyFeishuAppSettings:
    from app.core.llm.encryption import encrypt_api_key

    row = SafetyFeishuAppSettings(
        app_id=f"{_MARK}app{uuid4().hex[:6]}",
        app_secret="secret",
        is_enabled=True,
        miao_api_base_url="https://miao.test/app",
        miao_api_key=encrypt_api_key("test-key"),
        miao_sync_enabled=enabled,
    )
    db.add(row)
    await db.flush()
    return row


async def _cleanup(db: AsyncSession) -> None:
    from sqlalchemy import delete

    await db.execute(delete(MiaoWorkPermit))
    await db.execute(
        delete(SafetyFeishuAppSettings).where(
            SafetyFeishuAppSettings.app_id.like(f"{_MARK}%")
        )
    )
    await db.commit()


async def test_sync_skips_without_config(db_session: AsyncSession) -> None:
    await _cleanup(db_session)
    result = await sync_mod.sync_miao_permits(db_session)
    assert result["status"] == "skipped"
    assert result["synced"] == 0


async def test_load_config_uses_default_base_url_when_blank(
    db_session: AsyncSession,
) -> None:
    """设置页 Base URL 留空时回退到标准妙搭地址（避免保存成功却判定未配置）。"""
    from app.core.llm.encryption import encrypt_api_key

    await _cleanup(db_session)
    db_session.add(
        SafetyFeishuAppSettings(
            app_id=f"{_MARK}default{uuid4().hex[:6]}",
            app_secret="secret",
            is_enabled=True,
            miao_api_base_url="",
            miao_api_key=encrypt_api_key("test-key"),
            miao_sync_enabled=True,
        )
    )
    await db_session.flush()
    config = await sync_mod.load_miao_config(db_session)
    assert config is not None
    assert config.base_url == sync_mod.DEFAULT_MIAO_API_BASE_URL


async def test_sync_merges_two_rounds_and_paginates(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """两轮（全部 + cancelled）合并 + 分页翻页 + upsert 字段映射。"""
    await _cleanup(db_session)
    await _make_settings(db_session)
    active_id = str(uuid4())
    cancelled_id = str(uuid4())
    page1 = {
        "items": [
            _permit_payload(permit_id=active_id, no="DH20261203-001"),
            _permit_payload(permit_id=str(uuid4()), no="DH20261203-002"),
        ],
        "total": 2,
        "page": 1,
        "pageSize": 100,
    }
    cancelled = {
        "items": [
            _permit_payload(
                permit_id=cancelled_id, no="DH20261203-003", status="cancelled"
            )
        ],
        "total": 1,
        "page": 1,
        "pageSize": 100,
    }
    client = _FakeClient(
        {
            "status=cancelled": [_FakeResponse(200, cancelled)],
            "/openapi/permits": [_FakeResponse(200, page1)],
        }
    )
    monkeypatch.setattr(
        sync_mod.httpx, "AsyncClient", lambda **_: client
    )
    result = await sync_mod.sync_miao_permits(db_session)
    assert result["status"] == "ok", result
    assert result["synced"] == 3
    rows = (await db_session.execute(select(MiaoWorkPermit))).scalars().all()
    assert {row.permit_no for row in rows} == {
        "DH20261203-001",
        "DH20261203-002",
        "DH20261203-003",
    }
    row = next(r for r in rows if r.permit_no == "DH20261203-001")
    assert row.applicant_name == "田成"
    assert row.steps and row.steps[0]["stepName"] == "安全交底"
    # 配置行写回同步状态
    settings = (
        await db_session.execute(
            select(SafetyFeishuAppSettings).where(
                SafetyFeishuAppSettings.app_id.like(f"{_MARK}%")
            )
        )
    ).scalar_one()
    assert settings.miao_last_sync_status == "ok"
    assert settings.miao_last_sync_at is not None
    await _cleanup(db_session)


async def test_sync_soft_deletes_only_on_success(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """接口失败时不软删本地行（防抖动误删）；成功后软删消失行。"""
    await _cleanup(db_session)
    await _make_settings(db_session)
    keep = MiaoWorkPermit(
        id=uuid4(),
        permit_no="DH20261101-001",
        permit_type="DH",
        status="pending",
        is_deleted=False,
    )
    db_session.add(keep)
    # 镜像行与设置需先落库：同步失败会 rollback 同 session 的未提交改动
    keep_id = keep.id
    await db_session.commit()

    failing = _FakeClient(
        {"/openapi/permits": [_FakeResponse(500, {"error": "boom"})]}
    )
    monkeypatch.setattr(sync_mod.httpx, "AsyncClient", lambda **_: failing)
    result = await sync_mod.sync_miao_permits(db_session)
    assert result["status"] == "error"
    row = (
        await db_session.execute(
            select(MiaoWorkPermit).where(MiaoWorkPermit.id == keep_id)
        )
    ).scalar_one()
    assert row.is_deleted is False, "失败轮不得软删"

    # 成功轮：列表不含旧票 → 软删
    empty = _FakeClient(
        {
            "/openapi/permits": [
                _FakeResponse(
                    200,
                    {"items": [], "total": 0, "page": 1, "pageSize": 100},
                )
            ]
        }
    )
    monkeypatch.setattr(sync_mod.httpx, "AsyncClient", lambda **_: empty)
    result2 = await sync_mod.sync_miao_permits(db_session)
    assert result2["status"] == "ok"
    assert result2["removed"] == 1
    await db_session.refresh(row)
    assert row.is_deleted is True
    await _cleanup(db_session)


async def test_fetch_detail_cache_and_fallback(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """详情 60 秒缓存命中不再请求；接口失败回退旧缓存。"""
    await _cleanup(db_session)
    await _make_settings(db_session)
    permit_id = uuid4()
    row = MiaoWorkPermit(
        id=permit_id,
        permit_no="DH20261203-009",
        permit_type="DH",
        status="pending",
        detail={"permitNo": "DH20261203-009", "formData": {"content": "旧缓存"}},
        detail_fetched_at=datetime.now(UTC) - timedelta(seconds=5),
        is_deleted=False,
    )
    db_session.add(row)
    await db_session.flush()

    client = _FakeClient(
        {
            f"/openapi/permits/{permit_id}": [
                _FakeResponse(
                    200, {"permitNo": "DH20261203-009", "formData": {"content": "新"}}
                )
            ]
        }
    )
    monkeypatch.setattr(sync_mod.httpx, "AsyncClient", lambda **_: client)
    payload = await sync_mod.fetch_miao_detail(db_session, permit_id)
    assert payload is not None and payload["formData"]["content"] == "旧缓存"
    assert client.calls == [], "60 秒内应命中缓存不发请求"

    # 缓存过期 → 实时拉取
    row.detail_fetched_at = datetime.now(UTC) - timedelta(seconds=120)
    await db_session.flush()
    payload2 = await sync_mod.fetch_miao_detail(db_session, permit_id)
    assert payload2 is not None and payload2["formData"]["content"] == "新"
    assert client.calls, "缓存过期应发请求"

    # 接口失败 → 回退缓存
    failing = _FakeClient(
        {f"/openapi/permits/{permit_id}": [_FakeResponse(500, {"error": "x"})]}
    )
    monkeypatch.setattr(sync_mod.httpx, "AsyncClient", lambda **_: failing)
    payload3 = await sync_mod.fetch_miao_detail(db_session, permit_id)
    assert payload3 is not None and payload3["formData"]["content"] == "新"
    await _cleanup(db_session)


async def test_get_json_retries_then_fails(
    monkeypatch: pytest.MonkeyPatch
) -> None:
    """连续 5xx 达重试上限后抛 MiaoSyncError（消息不含凭证）。"""
    client = _FakeClient(
        {"/openapi/permits": [_FakeResponse(500, {"error": "boom"})]}
    )
    with pytest.raises(sync_mod.MiaoSyncError):
        await sync_mod._get_json(
            client, "https://miao.test/app/openapi/permits", api_key="secret-key"
        )
    assert len(client.calls) == sync_mod.MIAO_HTTP_ATTEMPTS
    assert "secret-key" not in str(client.calls)
