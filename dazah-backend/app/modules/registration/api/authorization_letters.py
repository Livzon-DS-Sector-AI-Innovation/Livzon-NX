"""Authorization letter API routes."""

import json
import logging
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Form, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.deps import CurrentUser
from app.core.exceptions import AppException
from app.core.response import paginated_response, success_response
from app.core.upload_security import read_upload_secure
from app.modules.registration.api._common import (
    DOC_MEDIA_TYPE,
    DOCX_MEDIA_TYPE,
    TemporaryExportResponse,
    generated_document_responses,
)
from app.modules.registration.api._common import require_user as _require_user
from app.modules.registration.schemas import (
    AuthorizationFdaEntryCreate,
    AuthorizationFdaEntryUpdate,
    AuthorizationFdaRecord,
    AuthorizationLedgerListMeta,
    AuthorizationLedgerListResponse,
    AuthorizationLedgerMainCreate,
    AuthorizationLedgerMainRead,
    AuthorizationLedgerMainUpdate,
    AuthorizationLedgerUpdateCreate,
    AuthorizationLedgerUpdateRead,
    AuthorizationLedgerUpdateUpdate,
    AuthorizationLetterCreate,
    AuthorizationLetterListItem,
    AuthorizationLetterResponse,
    AuthorizationMaterialListItem,
    AuthorizationOverview,
    AuthorizationProductDetail,
    AuthorizationSourceUnavailable,
    ProductInfo,
)
from app.modules.registration.service import AuthorizationLetterService
from app.modules.registration.service.authorization_word import AuthorizationWordFormat
from app.shared.schemas import ApiResponseEnvelope, PageParams

logger = logging.getLogger(__name__)

router = APIRouter()

_FDA_SOURCE_UNAVAILABLE = {
    "model": AuthorizationSourceUnavailable,
    "description": "FDA 授权台账尚未初始化且来源暂不可用",
}
_MATERIAL_DOWNLOAD_CONTENT = {
    media_type: {"schema": {"type": "string", "format": "binary"}}
    for media_type in (DOCX_MEDIA_TYPE, DOC_MEDIA_TYPE)
}


def get_service(session: AsyncSession = Depends(get_db)) -> AuthorizationLetterService:
    return AuthorizationLetterService(session)


@router.get(
    "/products",
    summary="获取授权书产品列表",
    response_model=ApiResponseEnvelope[list[ProductInfo]],
)
async def list_products(
    current_user: CurrentUser,
    service: AuthorizationLetterService = Depends(get_service),
) -> Any:
    _require_user(current_user)
    products = await service.get_product_list()
    return success_response(data=products)


@router.get(
    "/overview",
    summary="获取授权书内容总览",
    response_model=ApiResponseEnvelope[AuthorizationOverview],
)
async def get_authorization_overview(
    current_user: CurrentUser,
    service: AuthorizationLetterService = Depends(get_service),
) -> Any:
    _require_user(current_user)
    overview = await service.get_overview()
    return success_response(data=overview)


@router.get(
    "/products/{product_name}",
    summary="获取单个产品的授权书详情",
    response_model=ApiResponseEnvelope[AuthorizationProductDetail],
)
async def get_product_detail(
    product_name: str,
    current_user: CurrentUser,
    service: AuthorizationLetterService = Depends(get_service),
) -> Any:
    _require_user(current_user)
    detail = await service.get_product_detail(product_name)
    return success_response(data=detail)


@router.get(
    "/fda",
    summary="获取 FDA 授权记录",
    response_model=ApiResponseEnvelope[list[AuthorizationFdaRecord]],
    responses={503: _FDA_SOURCE_UNAVAILABLE},
)
async def list_authorization_fda(
    current_user: CurrentUser,
    product_name: str | None = Query(None, description="产品名称"),
    keyword: str | None = Query(None, description="关键词"),
    service: AuthorizationLetterService = Depends(get_service),
) -> Any:
    _require_user(current_user)
    records = await service.list_fda_entries(product_name=product_name, keyword=keyword)
    return success_response(data=records)


@router.get(
    "/fda/export",
    summary="导出 FDA 授权 Word",
    responses={
        503: {
            "model": AuthorizationSourceUnavailable,
            "description": "FDA 授权来源或导出模板暂不可用",
        }
    },
)
async def export_authorization_fda(
    current_user: CurrentUser,
    product_name: str | None = Query(None, description="产品名称"),
    keyword: str | None = Query(None, description="关键词"),
    service: AuthorizationLetterService = Depends(get_service),
) -> Any:
    _require_user(current_user)
    artifact = await service.export_fda_entries(
        product_name=product_name, keyword=keyword
    )
    return TemporaryExportResponse(
        path=artifact.file_path,
        filename=artifact.download_name,
        media_type="application/octet-stream",
    )


@router.post(
    "/fda",
    summary="创建 FDA 授权记录",
    response_model=ApiResponseEnvelope[AuthorizationFdaRecord],
)
async def create_authorization_fda_entry(
    payload: AuthorizationFdaEntryCreate,
    current_user: CurrentUser,
    service: AuthorizationLetterService = Depends(get_service),
) -> Any:
    _require_user(current_user)
    record = await service.create_fda_entry(payload)
    return success_response(data=record, message="创建成功", status_code=201)


@router.put(
    "/fda/{entry_id}",
    summary="更新 FDA 授权记录",
    response_model=ApiResponseEnvelope[AuthorizationFdaRecord],
)
async def update_authorization_fda_entry(
    entry_id: UUID,
    payload: AuthorizationFdaEntryUpdate,
    current_user: CurrentUser,
    service: AuthorizationLetterService = Depends(get_service),
) -> Any:
    _require_user(current_user)
    record = await service.update_fda_entry(entry_id, payload)
    return success_response(data=record, message="更新成功")


@router.delete("/fda/{entry_id}", summary="删除 FDA 授权记录")
async def delete_authorization_fda_entry(
    entry_id: UUID,
    current_user: CurrentUser,
    service: AuthorizationLetterService = Depends(get_service),
) -> Any:
    _require_user(current_user)
    await service.delete_fda_entry(entry_id)
    return success_response(message="删除成功")


@router.get(
    "/ledger",
    summary="获取授权书台账",
    response_model=AuthorizationLedgerListResponse,
)
async def list_authorization_ledger(
    current_user: CurrentUser,
    product_name: str | None = Query(None, description="产品名称"),
    market_name: str | None = Query(None, description="市场/地区"),
    status: str | None = Query(None, description="授权状态"),
    keyword: str | None = Query(None, description="关键词"),
    service: AuthorizationLetterService = Depends(get_service),
) -> AuthorizationLedgerListResponse:
    _require_user(current_user)
    records, overview = await service.list_grouped_ledger_mains(
        product_name=product_name,
        market_name=market_name,
        status=status,
        keyword=keyword,
    )
    return AuthorizationLedgerListResponse(
        data=records,
        meta=AuthorizationLedgerListMeta(summary=overview),
    )


@router.get(
    "/ledger/export",
    summary="导出市场授权 Word",
    responses={
        503: {
            "model": AuthorizationSourceUnavailable,
            "description": "市场授权导出模板暂不可用",
        }
    },
)
async def export_authorization_ledger(
    current_user: CurrentUser,
    product_name: str | None = Query(None, description="产品名称"),
    market_name: str | None = Query(None, description="市场/地区"),
    status: str | None = Query(None, description="授权状态"),
    keyword: str | None = Query(None, description="关键词"),
    service: AuthorizationLetterService = Depends(get_service),
) -> Any:
    _require_user(current_user)
    artifact = await service.export_ledger_entries(
        product_name=product_name,
        market_name=market_name,
        status=status,
        keyword=keyword,
    )
    return TemporaryExportResponse(
        path=artifact.file_path,
        filename=artifact.download_name,
        media_type="application/octet-stream",
    )


@router.post(
    "/ledger/mains",
    summary="创建市场授权主记录",
    response_model=ApiResponseEnvelope[AuthorizationLedgerMainRead],
)
async def create_authorization_ledger_main(
    payload: AuthorizationLedgerMainCreate,
    current_user: CurrentUser,
    service: AuthorizationLetterService = Depends(get_service),
) -> Any:
    _require_user(current_user)
    record = await service.create_ledger_main(payload)
    return success_response(data=record, message="创建成功", status_code=201)


@router.post(
    "/ledger/mains/{main_id}/updates",
    summary="创建市场授权更新子行",
    response_model=ApiResponseEnvelope[AuthorizationLedgerUpdateRead],
)
async def create_authorization_ledger_update(
    main_id: UUID,
    payload: AuthorizationLedgerUpdateCreate,
    current_user: CurrentUser,
    service: AuthorizationLetterService = Depends(get_service),
) -> Any:
    _require_user(current_user)
    record = await service.create_ledger_update(main_id, payload)
    return success_response(data=record, message="创建成功", status_code=201)


@router.patch(
    "/ledger/mains/{main_id}",
    summary="编辑市场授权主记录",
    response_model=ApiResponseEnvelope[AuthorizationLedgerMainRead],
)
async def update_authorization_ledger_main(
    main_id: UUID,
    payload: AuthorizationLedgerMainUpdate,
    current_user: CurrentUser,
    service: AuthorizationLetterService = Depends(get_service),
) -> Any:
    _require_user(current_user)
    record = await service.update_ledger_main(main_id, payload)
    return success_response(data=record, message="更新成功")


@router.patch(
    "/ledger/updates/{update_id}",
    summary="编辑市场授权更新子行",
    response_model=ApiResponseEnvelope[AuthorizationLedgerUpdateRead],
)
async def update_authorization_ledger_update(
    update_id: UUID,
    payload: AuthorizationLedgerUpdateUpdate,
    current_user: CurrentUser,
    service: AuthorizationLetterService = Depends(get_service),
) -> Any:
    _require_user(current_user)
    record = await service.update_ledger_update(update_id, payload)
    return success_response(data=record, message="更新成功")


@router.delete("/ledger/mains/{main_id}", summary="删除市场授权主记录")
async def delete_authorization_ledger_main(
    main_id: UUID,
    current_user: CurrentUser,
    service: AuthorizationLetterService = Depends(get_service),
) -> Any:
    _require_user(current_user)
    await service.delete_ledger_main(main_id)
    return success_response(message="删除成功")


@router.delete("/ledger/updates/{update_id}", summary="删除市场授权更新子行")
async def delete_authorization_ledger_update(
    update_id: UUID,
    current_user: CurrentUser,
    service: AuthorizationLetterService = Depends(get_service),
) -> Any:
    _require_user(current_user)
    await service.delete_ledger_update(update_id)
    return success_response(message="删除成功")


@router.get(
    "/materials",
    summary="按本地目录获取授权书资料列表",
    response_model=ApiResponseEnvelope[list[AuthorizationMaterialListItem]],
)
async def list_authorization_materials(
    current_user: CurrentUser,
    product_name: str | None = Query(None, description="产品名称搜索"),
    category: str | None = Query(None, description="资料类别筛选"),
    scope: Literal["all", "fda", "non_fda"] = Query("all", description="资料范围"),
    page_params: PageParams = Depends(),
    service: AuthorizationLetterService = Depends(get_service),
) -> Any:
    _require_user(current_user)
    is_fda: bool | None = None
    if scope == "fda":
        is_fda = True
    elif scope == "non_fda":
        is_fda = False

    materials, total, summary = await service.list_materials(
        product_name=product_name,
        category=category,
        is_fda=is_fda,
        page=page_params.page,
        page_size=page_params.page_size,
    )
    return success_response(
        data=materials,
        meta={
            "page": page_params.page,
            "page_size": page_params.page_size,
            "total": total,
            "summary": summary,
        },
    )


@router.get(
    "/materials/download",
    summary="下载本地授权书资料",
    response_class=FileResponse,
    responses={
        200: {"description": "授权书资料", "content": _MATERIAL_DOWNLOAD_CONTENT},
        206: {
            "description": "授权书资料的字节范围，If-Range 必须与内容 ETag 匹配",
            "content": {
                **_MATERIAL_DOWNLOAD_CONTENT,
                "multipart/byteranges": {
                    "schema": {"type": "string", "format": "binary"},
                },
            },
        },
        404: {"description": "授权书文件不存在"},
        416: {"description": "请求的字节范围超出资料大小"},
        503: {
            "model": AuthorizationSourceUnavailable,
            "description": "授权书资料暂不可读或在下载前发生变化",
        },
    },
)
async def download_authorization_material(
    current_user: CurrentUser,
    file_key: str = Query(..., description="授权书资料相对路径"),
    service: AuthorizationLetterService = Depends(get_service),
) -> FileResponse:
    _require_user(current_user)
    artifact = await service.download_material(file_key)
    media_type = (
        DOCX_MEDIA_TYPE
        if Path(artifact.filename).suffix.lower() == ".docx"
        else DOC_MEDIA_TYPE
    )
    return TemporaryExportResponse.from_document(artifact, media_type=media_type)


@router.get(
    "",
    summary="授权书生成记录列表",
    response_model=ApiResponseEnvelope[list[AuthorizationLetterListItem]],
)
async def list_authorization_letters(
    current_user: CurrentUser,
    product_name: str | None = Query(None, description="产品名称搜索"),
    preparation_unit: str | None = Query(None, description="制剂单位搜索"),
    page_params: PageParams = Depends(),
    service: AuthorizationLetterService = Depends(get_service),
) -> Any:
    _require_user(current_user)
    letters, total = await service.list_letters(
        product_name=product_name,
        preparation_unit=preparation_unit,
        page=page_params.page,
        page_size=page_params.page_size,
    )
    return paginated_response(
        data=letters,
        page=page_params.page,
        page_size=page_params.page_size,
        total=total,
    )


@router.post(
    "/generate",
    summary="生成授权书",
    response_model=ApiResponseEnvelope[AuthorizationLetterResponse],
)
async def generate_authorization_letter(
    template: UploadFile,
    current_user: CurrentUser,
    product_name: str = Form(..., description="产品名称"),
    registration_number: str = Form(..., description="登记号"),
    preparation_unit: str = Form(..., description="制剂单位名称"),
    preparation_name: str = Form(..., description="制剂名称"),
    administration_route: str = Form(..., description="给药途径"),
    remarks: str | None = Form(None, description="备注"),
    replacements: str | None = Form(
        None,
        description='替换规则 JSON，格式: [{"old": "原文本", "new": "新文本"}]',
    ),
    service: AuthorizationLetterService = Depends(get_service),
) -> Any:
    _require_user(current_user)
    template_file_name, template_data = await read_upload_secure(
        template,
        max_bytes=get_settings().MAX_UPLOAD_SIZE_MB * 1024 * 1024,
        allowed_extensions={".doc", ".docx"},
        what="授权书模板",
    )

    template_placeholders = None
    if replacements:
        try:
            rules = json.loads(replacements)
            template_placeholders = {r["old"]: r["new"] for r in rules}
        except (json.JSONDecodeError, KeyError, TypeError) as e:
            # 参数非法必须显式失败，静默忽略会让用户拿到与预期不符的生成结果
            raise AppException(
                status_code=422,
                message=(
                    'replacements 格式错误，应为 '
                    '[{"old": "原文本", "new": "新文本"}]'
                ),
            ) from e

    data = AuthorizationLetterCreate(
        product_name=product_name,
        registration_number=registration_number,
        preparation_unit=preparation_unit,
        preparation_name=preparation_name,
        administration_route=administration_route,
        remarks=remarks,
    )

    letter = await service.generate_letter(
        data=data,
        template_data=template_data,
        template_file_name=template_file_name,
        template_placeholders=template_placeholders,
    )
    return success_response(data=letter, message="授权书生成成功", status_code=201)


@router.get(
    "/{letter_id}",
    summary="授权书记录详情",
    response_model=ApiResponseEnvelope[AuthorizationLetterResponse],
)
async def get_authorization_letter(
    letter_id: UUID,
    current_user: CurrentUser,
    service: AuthorizationLetterService = Depends(get_service),
) -> Any:
    _require_user(current_user)
    letter = await service.get_letter(letter_id)
    return success_response(data=letter)


@router.get(
    "/{letter_id}/download",
    summary="下载生成的授权书文件",
    response_class=FileResponse,
    responses=generated_document_responses(DOC_MEDIA_TYPE, DOCX_MEDIA_TYPE),
)
async def download_authorization_letter(
    letter_id: UUID,
    current_user: CurrentUser,
    service: AuthorizationLetterService = Depends(get_service),
) -> FileResponse:
    _require_user(current_user)
    artifact = await service.download_letter(letter_id)
    media_type = (
        DOCX_MEDIA_TYPE
        if Path(artifact.filename).suffix == AuthorizationWordFormat.DOCX
        else DOC_MEDIA_TYPE
    )
    return TemporaryExportResponse.from_document(artifact, media_type=media_type)


@router.delete("/{letter_id}", summary="删除授权书记录")
async def delete_authorization_letter(
    letter_id: UUID,
    current_user: CurrentUser,
    service: AuthorizationLetterService = Depends(get_service),
) -> Any:
    _require_user(current_user)
    await service.delete_letter(letter_id)
    return success_response(message="授权书记录删除成功")
