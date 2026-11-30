"""培训签到表参训名单导入（规则 + AI 兜底）回归测试.

覆盖：表头姓名列/无表头扫描、AI 兜底列定位（含非法列号过滤与四类 LLM 异常
降级）、姓名清洗去重、损坏文件业务错误、端点部门匹配与数据范围约束，以及
import-roster 端点的页面绑定契约。
"""

import io
import zipfile
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI, Request, UploadFile
from fastapi.responses import JSONResponse
from httpx import ASGITransport, AsyncClient
from openpyxl import Workbook

from app.core.config import get_settings
from app.core.database import get_db
from app.core.exceptions import AppException
from app.core.llm import (
    LLMConfigError,
    LLMOutputError,
    LLMProviderError,
    LLMRateLimitError,
)
from app.core.response import error_response
from app.modules.hr import api
from app.modules.hr.models import Employee
from app.modules.hr.signin_roster_import import (
    RosterName,
    RosterParseResult,
    _clean_name_cell,
    _dedup_names,
    _load_workbook,
    _valid_column,
    parse_roster,
)
from app.platform.identity.deps import get_current_user, require_module_view
from app.platform.identity.models import Department, User
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.page_policy import api_binding_for_route
from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput

SIGN_IN = "hr:training:sign-in-sheet"
IMPORT = "/api/v1/hr/training-sign-in/import-roster"


# ── 构造工具 ──────────────────────────────────────────────


def _xlsx(rows: list[list], sheet_title: str = "名单") -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = sheet_title
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _upload(content: bytes, name: str = "参训名单.xlsx") -> UploadFile:
    return UploadFile(file=io.BytesIO(content), filename=name)


def _fake_llm(
    return_value: dict | None = None, side_effect: Exception | None = None
) -> MagicMock:
    client = MagicMock()
    client.chat_json = AsyncMock(return_value=return_value, side_effect=side_effect)
    return client


# ── 规则识别 ──────────────────────────────────────────────


@pytest.mark.asyncio
async def test_parse_roster_by_header_column_with_dept():
    """表头含姓名列时按列收集；小计/空行/表头文本被过滤；部门列原文带出."""
    content = _xlsx(
        [
            ["序号", "姓名", "部门"],
            [1, "张三丰", "201二车间"],
            [2, None, None],
            [3, "合计", ""],
            [4, "王五", "仓储部"],
        ]
    )
    result = await parse_roster(_upload(content))
    assert [i.name for i in result.items] == ["张三丰", "王五"]
    assert [i.row for i in result.items] == [2, 5]
    assert result.items[0].suggested_department == "201二车间"
    assert result.items[0].source == "rule"
    assert result.items[0].match_status == "none"
    assert result.ai_used is False


@pytest.mark.asyncio
async def test_parse_roster_by_headerless_strict_scan():
    """无姓名表头时取严格中文姓名最多的一列."""
    content = _xlsx(
        [
            ["2026年3月车间培训名单", None, None],
            ["张三丰", "男", "操作工"],
            ["李四", "女", "化验员"],
            ["王五", "男", "维修工"],
        ]
    )
    result = await parse_roster(_upload(content))
    assert [i.name for i in result.items] == ["张三丰", "李四", "王五"]
    assert result.ai_used is False


@pytest.mark.asyncio
async def test_parse_roster_dedups_and_warns():
    """表内同名自动去重并记录警告."""
    content = _xlsx(
        [
            ["姓名", "部门"],
            ["张三丰", "201二车间"],
            ["张三丰", "201二车间"],
            ["李四", "质量部"],
        ]
    )
    result = await parse_roster(_upload(content))
    assert [i.name for i in result.items] == ["张三丰", "李四"]
    assert any("重复姓名" in w for w in result.warnings)


# ── AI 兜底 ───────────────────────────────────────────────


def _ai_sheet_bytes() -> bytes:
    """表头无姓名关键词且姓名含 '·'（严格扫描不命中），逼迫走 AI 兜底."""
    return _xlsx(
        [
            ["序号", "参训名单", "所属车间"],
            [1, "玉苏甫·艾力", "202车间"],
            [2, "阿依古丽·买买提", "202车间"],
        ]
    )


@pytest.mark.asyncio
async def test_parse_roster_ai_fallback_by_column():
    """规则全空时由 AI 定位列号，姓名仍取单元格原文."""
    fake = _fake_llm(
        return_value={"name_column": 1, "dept_column": 2, "judgment": "参训名单表"}
    )
    with patch("app.modules.hr.signin_roster_import.llm_client", fake):
        result = await parse_roster(_upload(_ai_sheet_bytes()))
    assert result.ai_used is True
    assert [i.name for i in result.items] == ["玉苏甫·艾力", "阿依古丽·买买提"]
    assert [i.source for i in result.items] == ["ai", "ai"]
    assert result.items[0].suggested_department == "202车间"
    fake.chat_json.assert_awaited_once()


@pytest.mark.asyncio
async def test_parse_roster_ai_invalid_column_discarded():
    """AI 返回越界列号时视为未识别，返回空名单与警告，不抛异常."""
    fake = _fake_llm(return_value={"name_column": 99, "dept_column": 2, "judgment": ""})
    with patch("app.modules.hr.signin_roster_import.llm_client", fake):
        result = await parse_roster(_upload(_ai_sheet_bytes()))
    assert result.items == []
    assert result.ai_used is False
    assert any("未能识别姓名列" in w for w in result.warnings)


@pytest.mark.parametrize(
    "error",
    [
        LLMConfigError("未配置"),
        LLMOutputError("输出不完整"),
        LLMRateLimitError("限流", status_code=429),
        LLMProviderError("供应商失败", status_code=502),
    ],
)
@pytest.mark.asyncio
async def test_parse_roster_ai_errors_degrade_to_empty(error):
    """四类 LLM 异常均降级为空名单 + 警告，不阻断请求."""
    fake = _fake_llm(side_effect=error)
    with patch("app.modules.hr.signin_roster_import.llm_client", fake):
        result = await parse_roster(_upload(_ai_sheet_bytes()))
    assert result.items == []
    assert result.ai_used is False
    assert any("未能识别姓名列" in w for w in result.warnings)


# ── 工具函数 ──────────────────────────────────────────────


def test_clean_name_cell_filters_noise():
    header_texts = {"姓名"}
    assert _clean_name_cell(" 张三丰 ", header_texts) == "张三丰"
    assert _clean_name_cell("姓名", header_texts) is None  # 表头文本
    assert _clean_name_cell("合计32人", header_texts) is None  # 含数字/小计
    assert _clean_name_cell("2026年3月", header_texts) is None
    assert _clean_name_cell("ABC", header_texts) is None  # 无中文
    assert _clean_name_cell("玉苏甫·艾力", header_texts) == "玉苏甫·艾力"


def test_valid_column_rejects_out_of_range_and_types():
    assert _valid_column(1, 5) == 1
    assert _valid_column("2", 5) == 2
    assert _valid_column(5, 5) is None
    assert _valid_column(-1, 5) is None
    assert _valid_column(True, 5) is None
    assert _valid_column(None, 5) is None
    assert _valid_column("abc", 5) is None


def test_dedup_names_reports_duplicates():
    result = RosterParseResult(
        items=[
            RosterName(name="张三丰", row=2),
            RosterName(name="张三丰", row=3),
            RosterName(name="李四", row=4),
        ]
    )
    _dedup_names(result)
    assert [i.name for i in result.items] == ["张三丰", "李四"]
    assert any("重复姓名" in w for w in result.warnings)


@pytest.mark.asyncio
async def test_parse_roster_rejects_fake_extension():
    """声明 .xlsx 的非表格内容应在上传安全层被拒."""
    fake_zip = io.BytesIO()
    with zipfile.ZipFile(fake_zip, "w") as zf:
        zf.writestr("plain.txt", "not a workbook")
    with pytest.raises(AppException):
        await parse_roster(_upload(fake_zip.getvalue()))


def test_load_workbook_converts_corrupt_bytes_to_value_error():
    """绕过上传安全层的损坏字节（如解密失败）统一转 ValueError."""
    with pytest.raises(ValueError):
        _load_workbook(b"corrupt-not-a-zip")


# ── 端点集成（部门匹配 + 数据范围）────────────────────────


def _app(db, user):
    app = FastAPI()
    app.include_router(
        api.router,
        prefix="/api/v1/hr",
        dependencies=[Depends(require_module_view("hr"))],
    )
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_settings] = lambda: SimpleNamespace(
        effective_module_access_mode="all"
    )

    @app.exception_handler(AppException)
    async def app_error(request: Request, exc: AppException) -> JSONResponse:
        return error_response(exc.message, exc.detail_msg, exc.status_code)

    return app


@pytest.fixture
async def roster_scope(db_session, monkeypatch):
    suffix = uuid4().hex[:10]
    own, other = f"本部-{suffix}", f"其他部-{suffix}"
    own_id, other_id = f"own-{suffix}", f"other-{suffix}"
    user = User(
        name="名单导入经办人",
        username=f"roster-{suffix}",
        role="user",
        status="active",
        auth_source="local",
    )
    db_session.add_all(
        [
            user,
            Department(feishu_department_id=own_id, name=own),
            Department(feishu_department_id=other_id, name=other),
        ]
    )
    await db_session.flush()
    grants = [
        EffectivePageGrantOut(
            page_key=SIGN_IN,
            module_code="hr",
            permissions=["access", "query", "operate"],
            sensitive_actions=[],
            data_scope=PageDataScopeInput(
                scope_type="departments", department_ids=[own_id]
            ),
            source="user",
        )
    ]
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=grants)
    )
    return _app(db_session, user), own, other, suffix


async def _add_employee(db, name: str, number: str, department: str) -> None:
    db.add(
        Employee(
            name=name,
            employee_number=number,
            department=department,
            position="操作员",
            hire_date=date(2026, 1, 1),
        )
    )
    await db.flush()


@pytest.mark.asyncio
async def test_import_roster_endpoint_matches_dept_in_scope(db_session, roster_scope):
    """表格部门列优先；无部门列时按档案唯一匹配；范围外档案不参与匹配."""
    app, own, other, suffix = roster_scope
    await _add_employee(db_session, "张三丰", f"a-{suffix}", own)
    await _add_employee(db_session, "李四", f"b-{suffix}", other)  # 范围外
    content = _xlsx(
        [
            ["序号", "姓名", "部门"],
            [1, "张三丰", ""],
            [2, "王五", "202车间"],
            [3, "李四", ""],
            [4, "陈七", ""],
        ]
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            IMPORT,
            files={"file": ("参训名单.xlsx", content)},
            headers={"X-Dazah-Page-Key": SIGN_IN},
        )
    assert response.status_code == 200, response.text
    payload = response.json()["data"]
    items = {(i["name"]): i for i in payload["items"]}
    assert set(items) == {"张三丰", "王五", "李四", "陈七"}
    assert items["张三丰"]["match_status"] == "unique"
    assert items["张三丰"]["suggested_department"] == own
    assert items["王五"]["match_status"] == "file"
    assert items["王五"]["suggested_department"] == "202车间"
    # 范围外员工档案不参与匹配，也不外泄其部门
    assert items["李四"]["match_status"] == "none"
    assert items["李四"]["suggested_department"] is None
    assert items["陈七"]["match_status"] == "none"
    assert payload["ai_used"] is False


@pytest.mark.asyncio
async def test_import_roster_endpoint_rejects_invalid_file(db_session, roster_scope):
    app, *_ = roster_scope
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            IMPORT,
            files={"file": ("名单.xlsx", b"not-a-zip")},
            headers={"X-Dazah-Page-Key": SIGN_IN},
        )
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_import_roster_binding_requires_sign_in_page():
    """import-roster 端点必须绑定培训资料页且为普通操作权限."""
    binding = api_binding_for_route("POST", IMPORT)
    assert binding is not None, "import-roster 绑定缺失或契约校验未通过"
    assert binding.page_keys == (SIGN_IN,)
    assert binding.permission == "operate"
    assert binding.sensitive_action is None
    assert binding.scope_adapter == "hr.training_department"
