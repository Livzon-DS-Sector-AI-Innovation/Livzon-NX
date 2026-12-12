"""承诺批次第四组缺口：签名图读取/车间填报保存/下载端点/通知内部路径。"""

from __future__ import annotations

import io
from datetime import UTC, date
from datetime import datetime as dt
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.modules.safety.api.safety_commitments import (
    _commitment_pdf_html,
    safety_commitments_router,
)


def _pdf_report() -> Any:
    return SimpleNamespace(
        id=uuid4(),
        report_date=date(2026, 12, 9),
        is_deleted=False,
        enterprise_status={
            "workshop_total": 6,
            "workshop_running": 6,
            "workshop_stopped": 0,
            "workshop_maintenance": 0,
            "trial_production_count": 0,
            "startup_count": 0,
            "shutdown_count": 0,
            "special_work_total": 18,
            "special_work": {
                "hot_work_special": 1,
                "hot_work_level1": 4,
                "hot_work_level2": 5,
                "confined_space": 2,
                "blind_plate": 1,
                "height_work": 3,
                "lifting": 0,
                "temporary_electricity": 1,
                "excavation": 0,
                "road_breaking": 0,
                "maintenance": 1,
                "other": 0,
            },
            "dike_hot_work": True,
            "hazard_count": 0,
            "hazard_rectified": True,
            "contractor_work": True,
            "contractor_trained": True,
            "major_hazard_safe": True,
            "responsibility_implemented": True,
        },
        commitment_text=(
            "今日本公司郑重向全体员工作出安全承诺：\n"
            "承诺人（主要负责人）：____\n"
            "承诺日期：2026-11-09"
        ),
        publisher_name="张起智",
        published_at=dt(2026, 12, 9, 0, 0, tzinfo=UTC),
        risk_assessment={"risk_level": "低", "summary": "研判摘要"},
    )


# 参考图（风险预警平台公告）「生产企业状态」的全部条目，按图中顺序
_PDF_STATUS_LABELS = (
    "生产装置总套数",
    "正在运行装置套数",
    "已停产装置套数",
    "正在开车装置套数",
    "正在停车装置套数",
    "企业是否处于试生产期",
    "注:生产装置总套数(包括试生产装置数)=正在运行装置套数+已停产装置套数"
    "+正在停车装置套数+正在开车装置套数",
    "特级动火作业",
    "一级动火作业",
    "二级动火作业",
    "是否存在易燃易爆介质的重大危险源罐区防火堤内动火",
    "进入受限空间作业",
    "盲板抽堵作业",
    "高处作业",
    "吊装作业",
    "临时用电作业",
    "动土作业",
    "断路作业",
    "检维修作业",
    "是否有承包商作业",
)


def test_commitment_pdf_html_layout() -> None:
    """PDF 横板：状态区条目照抄参考图（同序、不多不少）+ 风险框 + 落款。"""
    html = _commitment_pdf_html(
        _pdf_report(), b"png", "主要负责人 张起智 / 技术负责人 张起智"
    )
    assert "A4 landscape" in html
    assert "生产企业状态" in html and "企业承诺" in html
    # 条目齐全且顺序与参考图一致
    positions = [html.find(label) for label in _PDF_STATUS_LABELS]
    assert all(pos >= 0 for pos in positions), positions
    assert positions == sorted(positions)
    # 参考图脚注序号
    for mark in ("<sup>①</sup>", "<sup>②</sup>", "<sup>③</sup>"):
        assert mark in html
    # 取值
    assert ">6套<" in html
    assert ">1处<" in html  # 特级动火
    assert ">5处<" in html  # 二级动火
    assert ">低风险<" in html  # 风险等级框
    # 不多：参考图没有的标题/日期行/发布时间行/风险等级小字
    for extra in ("<h1", "发布时间", "承诺日期：", "风险等级", "状态："):
        assert extra not in html
    # 正文占位替换；原占位行剥离
    assert "今日本公司郑重向全体员工作出安全承诺" in html
    assert "____" not in html
    assert "2026-11-09" not in html
    assert "包保责任人" not in html  # 参考图样式无公示行
    # 落款顺序：主要负责人 → 签名图 → 时间戳
    i_person = html.rfind("主要负责人：张起智")
    i_img = html.find('class="sig-inline">')
    i_stamp = html.rfind("2026-12-09 08:00:00")
    assert i_person < i_img < i_stamp


def test_commitment_pdf_html_fallbacks() -> None:
    """无签名/无研判/空正文/未填报状态的兜底渲染。"""
    report = _pdf_report()
    report.commitment_text = ""
    report.risk_assessment = {}
    html = _commitment_pdf_html(report, None, "")
    assert ">未研判<" in html
    assert "sig-inline'>" not in html
    assert "2026-12-09 08:00:00" in html
    assert "主要负责人：张起智" in html

    # 状态未填报：计数为 0，是/否项为「否」
    report.enterprise_status = {}
    html_empty = _commitment_pdf_html(report, None, "")
    assert ">0套<" in html_empty and ">0处<" in html_empty
    assert ">是<" not in html_empty and ">否<" in html_empty
    assert "<body>" in html_empty  # 渲染不抛错

    # 承诺人为空 → 落款兜底显示 —
    report.publisher_name = ""
    html_no_name = _commitment_pdf_html(report, None, "")
    assert "主要负责人：—" in html_no_name


def _png_bytes() -> bytes:

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (10, 10), "black").save(buf, "PNG")
    return buf.getvalue()


class TestReadSignatureImage:
    def test_read_ok_and_missing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from app.modules.safety.service import commitment_signatures as sig

        monkeypatch.setattr(
            sig, "read_object", lambda bucket, key: (_png_bytes(), "image/png")
        )
        assert sig.read_signature_image("k") is not None

        monkeypatch.setattr(sig, "read_object", lambda bucket, key: None)
        assert sig.read_signature_image("k") is None

        def _boom(bucket: str, key: str) -> Any:
            raise RuntimeError("storage down")

        monkeypatch.setattr(sig, "read_object", _boom)
        assert sig.read_signature_image("k") is None


class TestSaveWorkshopFill:
    async def test_save_creates_and_updates(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from types import SimpleNamespace

        from app.modules.safety.service import commitment_workshops as ws_mod

        existing = SimpleNamespace(
            id="f-1",
            report_date="2026-11-14",
            workshop_name="一车间",
            fields={},
            filled_by_name=None,
            filled_by_open_id=None,
            filled_at=None,
            source="",
            remark=None,
        )
        added: list[Any] = []

        async def _get_fill(db: Any, date: str, ws: str) -> Any:
            return existing if ws == "一车间" else None

        monkeypatch.setattr(ws_mod, "get_fill", _get_fill)

        async def _audit(*a: Any, **kw: Any) -> None:
            return None

        monkeypatch.setattr(ws_mod, "record_audit_log", _audit)

        class _DB:
            def add(self, obj: Any) -> None:
                added.append(obj)

            async def commit(self) -> None:
                return None

            async def refresh(self, obj: Any) -> None:
                return None

        # 更新既有
        await ws_mod.save_workshop_fill(
            _DB(),
            "2026-11-14",
            "一车间",
            {"workshop_total": 3},
            filled_by_name="张三",
            filled_by_open_id="ou",
            source="feishu",
        )
        assert existing.fields == {"workshop_total": 3}
        assert existing.filled_by_name == "张三"
        assert existing.source == "feishu"

        # 新建（另一车间）
        created = await ws_mod.save_workshop_fill(
            _DB(),
            "2026-11-14",
            "二车间",
            {"workshop_total": 1},
            filled_by_name=None,
            filled_by_open_id=None,
            source="web",
        )
        assert created.workshop_name == "二车间"
        assert added and added[0] is created


class TestCommitmentEndpoints:
    """签名图/下载端点：mock service 层走 HTTP。"""

    @pytest.fixture
    async def client(self, monkeypatch: pytest.MonkeyPatch) -> AsyncClient:
        application = FastAPI()
        application.include_router(safety_commitments_router, prefix="/api/v1/safety")

        async def _user() -> Any:
            from types import SimpleNamespace

            return SimpleNamespace(id="u-1", name="t")

        from app.core.database import get_db
        from app.core.deps import get_current_user

        class _EmptyDB:
            async def get(self, model: Any, rid: Any) -> Any:
                return None

        application.dependency_overrides[get_db] = _db_factory(_EmptyDB())
        application.dependency_overrides[get_current_user] = _user
        return AsyncClient(
            transport=ASGITransport(app=application), base_url="http://t"
        )

    async def test_signature_image_endpoints(
        self, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from types import SimpleNamespace

        from app.modules.safety.service import commitment_signatures as sig

        sig_row = SimpleNamespace(
            image_key="commitment-signatures/k.png",
            signer_open_id="ou-signer-1",
            signer_name="王总",
        )

        async def _by_date(db: Any, date: Any) -> list[Any]:
            return [sig_row]

        monkeypatch.setattr(sig, "list_by_date", _by_date)
        png = _png_bytes()
        monkeypatch.setattr(sig, "read_signature_image", lambda key: png)

        async with client as ac:
            ok = await ac.get("/api/v1/safety/safety-commitments/signature-image")
            assert ok.status_code == 200
            assert ok.content == png
            assert ok.headers["content-type"] == "image/png"

    async def test_download_commitment_pdf(
        self, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from datetime import date
        from types import SimpleNamespace
        from uuid import uuid4

        import app.modules.safety.api.safety_commitments as api_mod
        from app.modules.safety.service import commitment_signatures as sig

        rid = uuid4()
        report = SimpleNamespace(
            id=rid,
            report_date=date(2026, 11, 14),
            is_deleted=False,
            commitment_text="主要负责人{main_person}，在岗职工{on_duty_count}人",
            publisher_name="安全员",
            enterprise_status={"on_duty_staff_count": 248},
        )

        class _DB:
            async def get(self, model: Any, rid: Any) -> Any:
                return report if str(rid) == str(report.id) else None

        async def _by_date(db: Any, date: Any) -> list[Any]:
            return [
                SimpleNamespace(
                    image_key="k", signer_open_id="ou-s1", signer_name="王总"
                )
            ]

        monkeypatch.setattr(sig, "list_by_date", _by_date)
        monkeypatch.setattr(sig, "read_signature_image", lambda key: _png_bytes())

        async def _settings_ok(_db: Any) -> Any:
            return SimpleNamespace(
                commitment_signers=[
                    {
                        "role": "主要负责人",
                        "name": "王总",
                        "open_id": "ou-s1",
                        "phone": "13900000000",
                    },
                ],
            )

        monkeypatch.setattr(
            "app.modules.safety.service.commitment_notify.get_commitment_settings",
            _settings_ok,
        )

        async def _persons(_db: Any) -> dict[str, dict[str, str]]:
            return {
                "main": {"name": "王总", "phone": "13900000000"},
                "tech": {"name": "李总", "phone": ""},
                "ops": {"name": "赵总", "phone": ""},
            }

        monkeypatch.setattr(sig, "resolve_commitment_persons", _persons)

        async def _render(
            report: Any,
            png: bytes | None,
            signers_label: str = "",
            *,
            paragraph: str = "",
            main_person_name: str = "",
        ) -> bytes:
            # 主要负责人（王总）签名图进入 PDF 落款；正文 = 公告模板占位替换
            # 后的真值（包保责任人「姓名(电话)」+ 安全部填报人数）
            assert png == _png_bytes()
            assert "王总" in signers_label
            assert paragraph == "主要负责人王总(13900000000)，在岗职工248人"
            assert main_person_name == "王总"
            return b"%PDF-1.7 commitment"

        monkeypatch.setattr(api_mod, "_render_commitment_pdf", _render)
        from app.core.database import get_db

        client._transport  # noqa: B018 - 保持引用
        # 通过 dependency override 提供带报告的 DB
        app_ref = client._transport.app  # type: ignore[attr-defined]
        app_ref.dependency_overrides[get_db] = _db_factory(_DB())

        async with client as ac:
            resp = await ac.get(f"/api/v1/safety/safety-commitments/{rid}/download")
            assert resp.status_code == 200
            assert resp.content.startswith(b"%PDF")
            assert "attachment" in resp.headers.get("content-disposition", "")


async def _not_async(*a: Any, **kw: Any) -> Any:  # pragma: no cover
    raise AssertionError("should not be called")


def _db_factory(db: Any) -> Any:
    async def _dep() -> Any:
        yield db

    return _dep
