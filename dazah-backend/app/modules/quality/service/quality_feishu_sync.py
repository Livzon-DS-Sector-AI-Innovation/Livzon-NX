"""Quality module Feishu Base sync service."""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from hashlib import sha256
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.exc import OperationalError, ProgrammingError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AppException, ForbiddenException, NotFoundException
from app.core.llm.encryption import decrypt_api_key
from app.core.llm.exceptions import LLMConfigError
from app.modules.quality import repository
from app.modules.quality.models import (
    CAPA,
    CapaPlanTrack,
    Deviation,
    DeviationInvestigationPushRecord,
    QualityFeishuAppSettings,
    QualityFeishuEntitySetting,
)
from app.modules.quality.page_access import (
    assert_quality_record_department,
    quality_record_page_scope,
)
from app.modules.quality.schemas.tracking_records import CapaPlanTrackPullResult
from app.modules.quality.service.feishu_record_writing import write_feishu_record
from app.modules.quality.service.quality_feishu_material_groups import (
    MATERIAL_ENTITY_CODES,
)
from app.modules.quality.service.quality_feishu_settings import (
    RETIRED_QUALITY_FEISHU_ENTITY_CODES,
    get_quality_feishu_runtime_entity,
)
from app.platform.integrations.feishu.bitable import (
    BitableClient,
    fields_need_union_user_id,
)
from app.platform.integrations.feishu.bitable import (
    _to_ms_timestamp as _to_ms_timestamp,
)

logger = logging.getLogger(__name__)
settings = get_settings()
SyncModel = Deviation | CAPA | DeviationInvestigationPushRecord | CapaPlanTrack
SKIP_REMOTE_FIELD = object()

QUALITY_PULL_ENTITY_LABELS: dict[str, str] = {
    "deviation_report_record": "报告记录",
    "deviation_investigation_push_record": "调查推送",
    "capa_plan_track": "CAPA计划跟踪",
    "oos_oot_report_record": "OOSOOT报告记录",
    "oos_oot_investigation_push": "OOSOOT调查推送记录",
    "oos_ledger": "OOS台账",
    "oot_ledger": "OOT台账",
    "oos_oot_product_department": "产品涉及部门",
    "complaint_ledger": "投诉台账",
    "return_application": "退货申请表",
    "return_ledger": "退回台账",
    "product_quality_mfn": "霉酚酸",
    "product_quality_dljs": "多拉菌素",
    "product_quality_lftt": "洛伐他汀",
    "product_quality_mftt": "美伐他汀",
    "product_quality_yslkms": "盐酸林可霉素",
    "product_quality_bbas": "L-苯丙氨酸",
    "product_quality_sas": "L-色氨酸",
    "supplier_qualification": "供应商资质",
    # 仪器管理（本地镜像回拉，两张 Base：设备台账 + QC 校验计划）
    "qc_instr_equipment": "设备数据管理",
    "qc_instr_maintenance": "设备维护保养记录",
    "qc_instr_repair": "设备维修记录",
    "qc_instr_contracts": "设备维保合同",
    "qc_instr_plans": "QC检测仪器维护保养周期表",
    "qc_instr_calibration": "内校汇总",
    "qc_instr_cal_plan": "内部校验计划",
    "qc_instr_cal_external": "外部校准、检定",
}

QUALITY_FEISHU_ENTITY_ENV_FALLBACKS: dict[str, str] = {
    "deviation_report_record": "QUALITY_FEISHU_DEVIATION_REPORT_TABLE_ID",
    (
        "deviation_investigation_push_record"
    ): "QUALITY_FEISHU_DEVIATION_INVESTIGATION_PUSH_TABLE_ID",
    "capa_plan_track": "QUALITY_FEISHU_CAPA_PLAN_TABLE_ID",
    "change_ledger": "QUALITY_CHANGE_LEDGER_FEISHU_TABLE_ID",
    "change_action_plan": "QUALITY_CHANGE_ACTION_PLAN_FEISHU_TABLE_ID",
    "validation_master_plan": "QUALITY_VALIDATION_FEISHU_TABLE_ID",
    "validation_equipment_qualification": "QUALITY_VALIDATION_FEISHU_TABLE_ID",
    "validation_process": "QUALITY_VALIDATION_FEISHU_TABLE_ID",
    "validation_cleaning": "QUALITY_VALIDATION_FEISHU_TABLE_ID",
    "validation_other": "QUALITY_VALIDATION_FEISHU_TABLE_ID",
    "oos_oot_report_record": "QUALITY_OOS_OOT_REPORT_RECORD_TABLE_ID",
    "oos_oot_investigation_push": "QUALITY_OOS_OOT_INVESTIGATION_PUSH_TABLE_ID",
    "oos_ledger": "QUALITY_OOS_LEDGER_TABLE_ID",
    "oot_ledger": "QUALITY_OOT_LEDGER_TABLE_ID",
    "oos_oot_product_department": "QUALITY_OOS_OOT_PRODUCT_DEPARTMENT_TABLE_ID",
    "complaint_ledger": "QUALITY_COMPLAINT_LEDGER_TABLE_ID",
    "return_application": "QUALITY_RETURN_APPLICATION_TABLE_ID",
    "return_ledger": "QUALITY_RETURN_LEDGER_TABLE_ID",
    "product_quality_mfn": "QUALITY_PRODUCT_QUALITY_MFN_TABLE_ID",
    "product_quality_dljs": "QUALITY_PRODUCT_QUALITY_DLJS_TABLE_ID",
    "product_quality_lftt": "QUALITY_PRODUCT_QUALITY_LFTT_TABLE_ID",
    "product_quality_mftt": "QUALITY_PRODUCT_QUALITY_MFTT_TABLE_ID",
    "product_quality_yslkms": "QUALITY_PRODUCT_QUALITY_YSLKMS_TABLE_ID",
    "product_quality_bbas": "QUALITY_PRODUCT_QUALITY_BBAS_TABLE_ID",
    "product_quality_sas": "QUALITY_PRODUCT_QUALITY_SAS_TABLE_ID",
    "supplier_qualification": "",  # PREFILLS 中已硬编码，无需环境变量回退
    # ── 质量检验子模块 (DB-only, no env fallbacks) ──
    # 物品管理
    "qc_items_inventory": "",
    "qc_items_inbound": "",
    "qc_items_outbound": "",
    # 仪器管理
    "qc_instr_equipment": "",
    "qc_instr_maintenance": "",
    "qc_instr_repair": "",
    "qc_instr_contracts": "",
    "qc_instr_plans": "",
    "qc_instr_calibration": "",
    "qc_instr_cal_plan": "",
    "qc_instr_cal_external": "",
    # 成品检验 - 仅保留 DEFAULT_ENTITIES 中存在的客户特定子表
    "qc_finished_bbas_hanguang_k1": "",
    "qc_finished_bbas_weiduo_k2": "",
    "qc_finished_bbas_changmao_k3": "",
    "qc_finished_bbas_jinghai_k4": "",
    "qc_finished_bbas_xiehe_k5": "",
    "qc_finished_bbas_jiuling_k7": "",
    "qc_finished_bbas_jirong_k8": "",
    "qc_finished_bbas_yuanda_k9": "",
    "qc_finished_bbas_hongshan_k10": "",
    "qc_finished_bbas_bafeng_k11": "",
    "qc_finished_bbas_haitian_k12": "",
    "qc_finished_bbas_feed_q": "",
    "qc_finished_mvt_bt_k1": "",
    "qc_finished_mvt_tw_k2": "",
    "qc_finished_mvt_zh_k3": "",
    "qc_finished_mvt_tapi_k5": "",
    "qc_finished_lft_lp_k3": "",
    "qc_finished_lft_tapi_k4": "",
    "qc_finished_lft_gn_k6": "",
    "qc_finished_lft_jingxin_k7": "",
    "qc_finished_lft_jb_k9": "",
    "qc_finished_lft_jinbao_k10": "",
    "qc_finished_lft_lp_crude_k11": "",
    "qc_finished_dls_norbrook_k2": "",
    "qc_finished_dls_zenex_k10": "",
    "qc_finished_dls_microsules_k6": "",
    "qc_finished_dls_elanco_kr_k11": "",
    "qc_finished_dls_adwia_k12": "",
    "qc_finished_dls_qilu_k13": "",
    "qc_finished_dls_eurofarwa_k14": "",
    "qc_finished_dls_msd_k15": "",
    "qc_finished_dls_haoze_k16": "",
    "qc_finished_dls_vetni_k17": "",
    "qc_finished_dls_eva_k18": "",
    "qc_finished_dls_cronus_k19": "",
    "qc_finished_mpa_tapi_k1": "",
    "qc_finished_mpa_emcure_k2": "",
    "qc_finished_mpa_rakshit_k3": "",
    "qc_finished_mpa_apotex_k4": "",
    "qc_finished_mpa_sloara_k6": "",
    "qc_finished_mpa_concord_k7": "",
    "qc_finished_mpa_concord_high_spec_k11": "",
    "qc_finished_mpa_taiwan_china_k12": "",
    "qc_finished_mpa_biocon_k13": "",
    "qc_finished_mpa_dasami_k14": "",
    "qc_finished_mpa_fis_k15": "",
    "qc_finished_mpa_intas_k16": "",
    "qc_finished_lkms_internal": "",
    "qc_finished_lkms_usp": "",
    "qc_finished_lkms_k1": "",
    "qc_finished_lkms_k2": "",
    "qc_finished_lkms_k3": "",
    "qc_finished_boiler_water": "",
    # 固体/液体物料
    **{entity_code: "" for entity_code in MATERIAL_ENTITY_CODES},
}


@dataclass(slots=True)
class QualityFeishuEntityRuntimeConfig:
    app_token: str | None
    table_id: str | None
    is_enabled: bool
    enable_push_to_feishu: bool
    enable_pull_from_feishu: bool
    field_mappings: dict[str, str]


def _require_table_id(
    entity: QualityFeishuEntityRuntimeConfig | None,
) -> str:
    if entity is None or not entity.table_id:
        raise RuntimeError("飞书实体未配置 table_id")
    return entity.table_id


@dataclass(slots=True)
class QualityFeishuRuntimeConfig:
    app_id: str | None
    app_secret: str | None
    is_app_enabled: bool
    legacy_app_token: str | None
    entities: dict[str, QualityFeishuEntityRuntimeConfig]

    def is_enabled(self) -> bool:
        return self.is_app_enabled and bool(self.app_id) and bool(self.app_secret)

    def get_entity_config(
        self,
        entity_code: str,
        *,
        direction: str,
    ) -> QualityFeishuEntityRuntimeConfig | None:
        entity = self.entities.get(entity_code)
        if entity is None or not entity.is_enabled:
            return None
        if direction == "push" and not entity.enable_push_to_feishu:
            return None
        if direction == "pull" and not entity.enable_pull_from_feishu:
            return None
        resolved_app_token = entity.app_token or self.legacy_app_token
        if not resolved_app_token or not entity.table_id:
            return None
        return QualityFeishuEntityRuntimeConfig(
            app_token=resolved_app_token,
            table_id=_require_table_id(entity),
            is_enabled=entity.is_enabled,
            enable_push_to_feishu=entity.enable_push_to_feishu,
            enable_pull_from_feishu=entity.enable_pull_from_feishu,
            field_mappings=entity.field_mappings,
        )


def _extract_feishu_link(value: Any) -> str | None:
    """Normalize Feishu URL/link field shapes without persisting raw objects."""
    if value in (None, "", []):
        return None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, list):
        for item in value:
            link = _extract_feishu_link(item)
            if link:
                return link
        return None
    if isinstance(value, dict):
        for key in ("link", "url", "href", "value", "text", "name"):
            link = _extract_feishu_link(value.get(key))
            if link:
                return link
        return None
    normalized = str(value).strip()
    return normalized or None


def _parse_feishu_datetime(value: Any) -> datetime | None:
    if value in (None, "", []):
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value) / 1000, tz=UTC)
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        if raw.isdigit():
            return datetime.fromtimestamp(int(raw) / 1000, tz=UTC)
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def _normalize_text(value: Any) -> str | None:
    if value in (None, "", []):
        return None
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, list):
        parts = [_normalize_text(item) for item in value]
        normalized = [part for part in parts if part]
        return " / ".join(normalized) if normalized else None
    if isinstance(value, dict):
        for key in ("text", "name", "display_name", "en_name", "link", "value"):
            if key in value:
                normalized_value = _normalize_text(value[key])
                if normalized_value:
                    return normalized_value
        return None
    return str(value).strip() or None


def _normalize_option_list(value: Any) -> list[str] | None:
    """解析飞书单选/多选字段值为选项列表（兼容 str / list[str] / list[dict]）。"""
    if value in (None, "", []):
        return None
    if isinstance(value, str):
        normalized = value.strip()
        return [normalized] if normalized else None
    if isinstance(value, list):
        options: list[str] = []
        for item in value:
            if isinstance(item, dict):
                text = _normalize_text(item)
            else:
                text = str(item).strip() if item is not None else ""
            if text:
                options.append(text)
        return options or None
    normalized_text = _normalize_text(value)
    return [normalized_text] if normalized_text else None


def _join_product_batch(
    products: list[str] | None,
    batch_numbers: str | None,
) -> str | None:
    """把“涉及产品”多选与“涉及批次”文本拼成单列展示值。"""
    product_text = "、".join(products) if products else None
    return " / ".join(part for part in (product_text, batch_numbers) if part) or None


def _parse_person_field(value: Any) -> list[dict[str, str]] | None:
    "解析飞书人员字段（[{id,name,en_name,ava"
    "tar_url,...}]）为 [{name, avatar"
    "_url, id}]。"
    if not isinstance(value, list):
        return None
    persons = []
    for item in value:
        if not isinstance(item, dict):
            continue
        person = {
            "name": str(
                item.get("name") or item.get("en_name") or item.get("text") or ""
            ),
            "avatar_url": str(item.get("avatar_url") or item.get("url") or ""),
            "id": str(item.get("id") or ""),
        }
        if person["name"] or person["avatar_url"] or person["id"]:
            persons.append(person)
    return persons or None


def _parse_attachment_field(value: Any) -> list[dict[str, Any]] | None:
    "解析飞书附件字段（[{name,url,type,size,"
    "tmp_url,...}]）为 [{name, url, t"
    "ype, size}]。"
    if not isinstance(value, list):
        return None
    attachments = []
    for item in value:
        if not isinstance(item, dict):
            continue
        attachment = {
            "name": str(item.get("name") or ""),
            "url": str(item.get("url") or item.get("tmp_url") or ""),
            "type": str(item.get("type") or ""),
            "size": item.get("size") or 0,
        }
        file_token = str(item.get("file_token") or "").strip()
        if file_token:
            attachment["file_token"] = file_token
        if attachment["url"] or file_token:
            attachments.append(attachment)
    return attachments or None


def _normalize_bool_from_yes_no(value: Any) -> bool | None:
    normalized = _normalize_text(value)
    if normalized is None:
        return None
    if normalized in {"是", "已确认", "true", "True"}:
        return True
    if normalized in {"否", "未确认", "false", "False"}:
        return False
    return None


def _normalize_review_result(value: Any) -> str | None:
    if isinstance(value, bool):
        return "approved" if value else "rejected"
    normalized = _normalize_text(value)
    if normalized is None:
        return None
    if normalized in {"是", "已确认", "approved", "true", "True", "TRUE", "1", "通过"}:
        return "approved"
    if normalized in {
        "否",
        "已拒绝",
        "rejected",
        "false",
        "False",
        "FALSE",
        "0",
        "不通过",
    }:
        return "rejected"
    if normalized in {"已退回", "resubmitted"}:
        return "resubmitted"
    return normalized


def _to_feishu_review_option(value: str | None) -> str:
    normalized = _normalize_review_result(value)
    if normalized == "approved":
        return "通过"
    if normalized == "rejected":
        return "不通过"
    if normalized in {"通过", "不通过"}:
        return normalized
    return ""


def _to_feishu_url_field_value(value: str | None) -> dict[str, str] | str:
    normalized = (value or "").strip()
    if not normalized:
        return ""
    parsed = urlparse(normalized)
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return {
            "link": normalized,
            "text": normalized,
            "type": "url",
        }
    raise ValueError("偏差调查报告必须填写有效链接")


def _join_non_empty(parts: list[str | None], sep: str = "/") -> str | None:
    values = [part.strip() for part in parts if isinstance(part, str) and part.strip()]
    return sep.join(values) if values else None


def _looks_like_test_app_settings(
    app_id: str | None,
    app_secret: str | None,
) -> bool:
    normalized_app_id = (app_id or "").strip().lower()
    normalized_secret = (app_secret or "").strip().lower()
    return normalized_app_id in {
        "cli_app_seeded",
        "test_app_seeded",
    } or normalized_secret in {
        "cli_secret_seeded",
        "test_secret_seeded",
    }


def _fallback_runtime_entity(table_id: str | None) -> QualityFeishuEntityRuntimeConfig:
    return QualityFeishuEntityRuntimeConfig(
        app_token=None,
        table_id=table_id,
        is_enabled=bool(table_id),
        enable_push_to_feishu=bool(table_id),
        enable_pull_from_feishu=bool(table_id),
        field_mappings={},
    )


# Fallback field name mapping for product quality entities (when field_mappings is
# empty)
# Maps system field name → Chinese feishu field label
_PRODUCT_QUALITY_FIELD_FALLBACK: dict[str, str] = {
    "customer_name": "客户名称",
    "quality_standard": "质量标准",
    "shipping_trend_url": "历史发货趋势",
    "special_requirements": "特殊要求",
    "packaging_requirements": "包装要求",
    "label_requirements": "标签要求",
    "pallet_requirements": "发货打托要求",
    "target_market": "目标市场",
    "registration_status": "注册情况",
    "other_notes": "其他注意事项",
    "serial_number": "序号",
}


def _resolve_remote_field_name(
    entity: QualityFeishuEntityRuntimeConfig | None,
    system_field: str,
) -> str:
    if entity is None:
        return system_field
    # Try entity field_mappings first
    mapped = entity.field_mappings.get(system_field)
    if mapped:
        return mapped
    # Fallback: use built-in mapping for product quality fields
    if system_field in _PRODUCT_QUALITY_FIELD_FALLBACK:
        return _PRODUCT_QUALITY_FIELD_FALLBACK[system_field]
    return system_field


def _map_push_fields(
    entity: QualityFeishuEntityRuntimeConfig | None,
    fields: dict[str, Any],
) -> dict[str, Any]:
    return {
        _resolve_remote_field_name(entity, system_field): value
        for system_field, value in fields.items()
    }


def _coerce_remote_field_value(field_meta: dict[str, Any], value: Any) -> Any:
    ui_type = str(field_meta.get("ui_type") or "").strip()
    if ui_type == "User":
        if value in (None, "", []):
            return SKIP_REMOTE_FIELD
        if isinstance(value, str):
            normalized = value.strip()
            return [{"id": normalized}] if normalized else SKIP_REMOTE_FIELD
        if isinstance(value, dict):
            return [value]
        if isinstance(value, list):
            return value or SKIP_REMOTE_FIELD
        return SKIP_REMOTE_FIELD
    if ui_type in {"Lookup", "DuplexLink"}:
        return SKIP_REMOTE_FIELD
    if ui_type == "DateTime":
        if value in (None, ""):
            return SKIP_REMOTE_FIELD
        property_config = field_meta.get("property") or {}
        if property_config.get("date_formatter") == "yyyy-MM-dd":
            if isinstance(value, (int, float)):
                dt = datetime.fromtimestamp(float(value) / 1000, tz=UTC)
                return int(
                    datetime(dt.year, dt.month, dt.day, tzinfo=UTC).timestamp() * 1000
                )
            if isinstance(value, datetime):
                return int(
                    datetime(value.year, value.month, value.day, tzinfo=UTC).timestamp()
                    * 1000
                )
            if isinstance(value, date):
                return int(
                    datetime(value.year, value.month, value.day, tzinfo=UTC).timestamp()
                    * 1000
                )
    if ui_type == "Checkbox":
        normalized_bool = _normalize_bool_from_yes_no(value)
        if normalized_bool is not None:
            return normalized_bool
    return value


def _get_mapped_field_value(
    entity: QualityFeishuEntityRuntimeConfig | None,
    fields: dict[str, Any],
    system_field: str,
) -> Any:
    return fields.get(_resolve_remote_field_name(entity, system_field))


async def _prepare_feishu_write_fields(
    client: BitableClient,
    table_id: str,
    entity: QualityFeishuEntityRuntimeConfig,
    fields: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    try:
        remote_fields = await client.list_fields(table_id)
    except Exception as exc:
        logger.warning("Feishu write field lookup failed: %s", type(exc).__name__)
        raise AppException(
            message="暂时无法核对飞书表字段，请稍后重试", status_code=502
        ) from None
    remote_field_map = {
        str(item.get("field_name")).strip(): item
        for item in remote_fields
        if item.get("field_name")
    }
    mapped_fields = {
        field_name: coerced_value
        for field_name, value in _map_push_fields(entity, fields).items()
        if field_name in remote_field_map
        for coerced_value in [
            _coerce_remote_field_value(remote_field_map[field_name], value)
        ]
        if coerced_value is not SKIP_REMOTE_FIELD
    }
    if not mapped_fields:
        raise AppException(message="飞书表没有可写入的提交字段", status_code=409)
    return mapped_fields, remote_field_map


def _escape_feishu_filter_value(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _build_search_filter(
    entity: QualityFeishuEntityRuntimeConfig | None,
    conditions: list[tuple[str, str]],
) -> str | None:
    expressions: list[str] = []
    for system_field, value in conditions:
        remote_field = _resolve_remote_field_name(entity, system_field)
        expressions.append(
            f'CurrentValue.[{remote_field}] = "{_escape_feishu_filter_value(value)}"'
        )
    return " && ".join(expressions) or None


def _write_key_value(value: Any) -> str | None:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return _normalize_text(value)


async def _find_unique_write_target(
    client: BitableClient,
    table_id: str,
    entity: QualityFeishuEntityRuntimeConfig,
    conditions: list[tuple[str, str]],
    remote_fields: dict[str, dict[str, Any]],
    user_id_type: str,
) -> str | None:
    match_fields = {
        _resolve_remote_field_name(entity, field): str(value)
        for field, value in conditions
    }
    if len(match_fields) != len(conditions) or any(
        field not in remote_fields or not value.strip()
        for field, value in match_fields.items()
    ):
        raise AppException(
            message="飞书表缺少完整的记录定位条件，请核对映射", status_code=409
        )
    try:
        page = await client.search_records_page(
            table_id,
            filter_str=_build_search_filter(entity, conditions),
            page_size=2,
            user_id_type=user_id_type,
        )
    except Exception as exc:
        logger.warning("Feishu write target lookup failed: %s", type(exc).__name__)
        raise AppException(
            message="暂时无法核对飞书记录，请稍后重试", status_code=502
        ) from None
    records = page["items"]
    if page["has_more"] or len(records) > 1:
        raise AppException(message="匹配到多条飞书记录，请核对数据", status_code=409)
    if page["total"] != len(records):
        raise AppException(
            message="飞书记录查找结果不完整，请稍后重试", status_code=502
        )
    if not records:
        return None
    record = records[0]
    record_id, fields = record.get("record_id"), record.get("fields")
    if (
        not isinstance(record_id, str)
        or not record_id.strip()
        or not isinstance(fields, dict)
    ):
        raise AppException(
            message="飞书记录标识或定位字段缺失，请核对数据", status_code=502
        )
    for field, expected in match_fields.items():
        if _write_key_value(fields.get(field)) != expected.strip():
            raise AppException(message="飞书返回的记录与查找条件不符", status_code=409)
    return record_id


def _get_record_modified_at(record: dict[str, Any]) -> datetime | None:
    return _parse_feishu_datetime(
        record.get("last_modified_time") or record.get("created_time")
    )


def _capa_plan_record_version(record: dict[str, Any]) -> datetime | None:
    value = record.get("last_modified_time")
    if isinstance(value, bool):
        return None
    try:
        return _parse_feishu_datetime(value)
    except (OSError, OverflowError, ValueError):
        return None


def _capa_plan_applied_version(track: CapaPlanTrack) -> datetime | None:
    version = _to_utc_datetime(track.feishu_source_updated_at)
    # Older writes copied the local acknowledgement time into the source column.
    return version if version != _to_utc_datetime(track.feishu_synced_at) else None


def _capa_plan_create_source(entity: QualityFeishuEntityRuntimeConfig) -> str:
    identity = [entity.app_token, _require_table_id(entity)]
    return sha256(json.dumps(identity).encode()).hexdigest()


def _capa_plan_local_fields(track: CapaPlanTrack) -> dict[str, Any]:
    return {
        "capa_id": str(track.capa_id),
        "capa_code": track.capa_code,
        "plan_content": track.plan_content,
        "due_date": _to_ms_timestamp(track.due_date),
        "owner_name": track.owner_name,
        "department": track.department,
        "progress": track.progress,
        "reminder_status": track.reminder_status,
    }


class _CapaPlanSourceConflict(AppException):
    def __init__(
        self,
        message: str,
        table_id: str,
        record_id: str,
        source_updated_at: datetime | None = None,
    ) -> None:
        super().__init__(message=message, status_code=409)
        self.table_id = table_id
        self.record_id = record_id
        self.source_updated_at = source_updated_at


async def _verify_capa_plan_update_source(
    track: CapaPlanTrack, client: BitableClient, table_id: str, record_id: str
) -> None:
    if not track.feishu_base_record_id:
        raise _CapaPlanSourceConflict(
            "找到同名飞书计划，请核对字段后确认回写", table_id, record_id
        )
    applied = _capa_plan_applied_version(track)
    if applied is None:
        raise AppException(
            message="缺少已确认的飞书版本，请核对后回写", status_code=409
        )
    try:
        remote = await client.get_record(
            table_id, record_id, automatic_fields=True, retry=False
        )
    except Exception as exc:
        logger.warning("CAPA plan Feishu version read failed: %s", type(exc).__name__)
        raise AppException(
            message="飞书版本读取失败，计划等待回写", status_code=502
        ) from None
    if remote.get("record_id") != record_id:
        raise AppException(message="飞书返回的记录标识与回写目标不符", status_code=502)
    observed = _capa_plan_record_version(remote)
    if observed is None or observed < applied:
        raise AppException(
            message="飞书未返回可确认的当前版本，请稍后重试", status_code=409
        )
    if observed > applied:
        raise _CapaPlanSourceConflict(
            "飞书计划在上次同步后已修改，请核对后确认回写",
            table_id,
            record_id,
            observed,
        )


def _to_utc_datetime(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _has_local_changes_since_last_sync(model: SyncModel) -> bool:
    if not model.feishu_synced_at or not model.updated_at:
        return False
    updated_at = _to_utc_datetime(model.updated_at)
    synced_at = _to_utc_datetime(model.feishu_synced_at)
    if not updated_at or not synced_at:
        return False
    return updated_at > synced_at


def _has_remote_changes_since_last_sync(
    model: SyncModel, source_updated_at: datetime | None
) -> bool:
    if not model.feishu_synced_at or not source_updated_at:
        return False
    previous_source_updated_at = _to_utc_datetime(model.feishu_source_updated_at)
    if previous_source_updated_at is None:
        return True
    return source_updated_at > previous_source_updated_at


def _should_mark_conflict(model: SyncModel, source_updated_at: datetime | None) -> bool:
    return _has_local_changes_since_last_sync(
        model
    ) and _has_remote_changes_since_last_sync(model, source_updated_at)


def _build_conflict_message(source_updated_at: datetime | None) -> str:
    if source_updated_at is None:
        return "检测到系统与飞书 Base 均已更新，请人工确认后再处理同步冲突"
    return (
        "检测到系统与飞书 Base 均已更新，飞书最新修改时间为 "
        f"{source_updated_at.isoformat()}，请人工确认后再处理同步冲突"
    )


class QualityFeishuSync:
    async def _resolve_runtime(
        self,
        db: AsyncSession,
        *,
        entity_code: str | None = None,
        ensure_defaults: bool = False,
    ) -> QualityFeishuRuntimeConfig:
        app_model = None
        rows: list[QualityFeishuEntitySetting] = []
        try:
            app_model = (
                (
                    await db.execute(
                        select(QualityFeishuAppSettings)
                        .where(QualityFeishuAppSettings.is_deleted.is_(False))
                        .order_by(QualityFeishuAppSettings.updated_at.desc())
                        .limit(1)
                    )
                )
                .scalars()
                .first()
            )
            if entity_code is not None:
                model = await get_quality_feishu_runtime_entity(
                    db, entity_code, ensure_defaults=ensure_defaults
                )
                rows = [model] if model is not None else []
            else:
                stmt = select(QualityFeishuEntitySetting).where(
                    QualityFeishuEntitySetting.is_deleted.is_(False)
                )
                rows = list((await db.execute(stmt)).scalars().all())

        except (OperationalError, ProgrammingError):
            # 无模块配置时禁用同步；不得回退登录应用。
            app_model = None
            rows = []

        app_id = ""
        app_secret = ""
        legacy_app_token = settings.QUALITY_FEISHU_APP_TOKEN
        is_app_enabled = bool(app_id and app_secret)
        if (
            app_model
            and app_model.is_enabled
            and app_model.app_id
            and app_model.app_secret
            and not _looks_like_test_app_settings(
                app_model.app_id, app_model.app_secret
            )
        ):
            app_id = app_model.app_id
            # 解密失败（加密密钥轮换）时不得让 LLMConfigError 冒泡成
            # "AI 服务尚未配置"503——转为明确的飞书配置业务错误
            try:
                app_secret = decrypt_api_key(app_model.app_secret)
            except LLMConfigError:
                raise AppException(
                    status_code=400,
                    message=(
                        "质量飞书 App Secret 解密失败（加密密钥可能已轮换），"
                        "请到质量设置-飞书设置重新输入 App Secret 并保存"
                    ),
                )
            legacy_app_token = app_model.app_token or legacy_app_token
            is_app_enabled = app_model.is_enabled

        entity_models = {row.entity_code: row for row in rows}
        codes = (
            [entity_code]
            if entity_code is not None
            else dict.fromkeys([*QUALITY_FEISHU_ENTITY_ENV_FALLBACKS, *entity_models])
        )
        entity_configs: dict[str, QualityFeishuEntityRuntimeConfig] = {}
        for code in codes:
            if code == "capa_ledger" or (
                ensure_defaults and code in RETIRED_QUALITY_FEISHU_ENTITY_CODES
            ):
                continue
            model = entity_models.get(code)
            if model is not None:
                if model.is_deleted:
                    continue
                table_id = (model.base_table_id or "").strip() or None
                app_token = (model.app_token or "").strip() or legacy_app_token
                field_mappings = {
                    str(item.get("system_field")): str(item.get("feishu_field"))
                    for item in (model.field_mappings or [])
                    if isinstance(item, dict)
                    and item.get("system_field")
                    and item.get("feishu_field")
                }
                entity_configs[code] = QualityFeishuEntityRuntimeConfig(
                    app_token=app_token,
                    table_id=table_id,
                    is_enabled=model.is_enabled and bool(table_id) and bool(app_token),
                    enable_push_to_feishu=model.enable_push_to_feishu,
                    enable_pull_from_feishu=model.enable_pull_from_feishu,
                    field_mappings=field_mappings,
                )
                continue

            env_name = QUALITY_FEISHU_ENTITY_ENV_FALLBACKS.get(code)
            if env_name is None:
                continue
            fallback_table_id = getattr(settings, env_name, None)
            entity_configs[code] = QualityFeishuEntityRuntimeConfig(
                app_token=legacy_app_token,
                table_id=fallback_table_id,
                is_enabled=bool(fallback_table_id and legacy_app_token),
                enable_push_to_feishu=bool(fallback_table_id),
                enable_pull_from_feishu=bool(fallback_table_id),
                field_mappings={},
            )

        return QualityFeishuRuntimeConfig(
            app_id=app_id,
            app_secret=app_secret,
            is_app_enabled=is_app_enabled,
            legacy_app_token=legacy_app_token,
            entities=entity_configs,
        )

    async def _upsert_record(
        self,
        db: AsyncSession,
        entity_code: str,
        table_id: str | None,
        record_id: str | None,
        fields: dict[str, Any],
        *,
        search_conditions: list[tuple[str, str]] | None = None,
        previous_search_conditions: list[tuple[str, str]] | None = None,
        user_id_type: str | None = None,
    ) -> tuple[str, str]:
        receipt = await self._upsert_record_with_receipt(
            db,
            entity_code,
            table_id,
            record_id,
            fields,
            search_conditions=search_conditions,
            previous_search_conditions=previous_search_conditions,
            user_id_type=user_id_type,
        )
        if receipt is None:
            raise AppException(message="飞书同步已由其他请求处理", status_code=409)
        return receipt.record_id, receipt.table_id

    async def _upsert_record_with_receipt(
        self,
        db: AsyncSession,
        entity_code: str,
        table_id: str | None,
        record_id: str | None,
        fields: dict[str, Any],
        *,
        search_conditions: list[tuple[str, str]] | None = None,
        previous_search_conditions: list[tuple[str, str]] | None = None,
        user_id_type: str | None = None,
        capa_plan: CapaPlanTrack | None = None,
        automatic: bool = False,
    ) -> FeishuRecordWriteReceipt | None:
        runtime = await self._resolve_runtime(db, entity_code=entity_code)
        entity = runtime.get_entity_config(entity_code, direction="push")
        if not runtime.is_enabled() or not entity or not entity.app_token:
            raise AppException(
                message="质量模块飞书 Base 同步未启用，请先在「飞书设置」完成配置",
                status_code=400,
            )
        resolved_table_id = _require_table_id(entity)
        if table_id and table_id != resolved_table_id:
            raise AppException(
                message="关联记录属于其他飞书表，请先核对配置", status_code=409
            )
        client = BitableClient(
            app_token=entity.app_token,
            app_id=runtime.app_id,
            app_secret=runtime.app_secret,
        )
        is_capa_plan = entity_code == "capa_plan_track"
        source_key = _capa_plan_create_source(entity) if is_capa_plan else ""
        app_key = (
            sha256((runtime.app_id or "").encode()).hexdigest() if is_capa_plan else ""
        )
        if capa_plan is not None and capa_plan.feishu_create_request:
            return await self._replay_capa_plan_create(
                db,
                capa_plan,
                client,
                resolved_table_id,
                source_key,
                app_key,
            )
        if (
            capa_plan is not None
            and not record_id
            and (
                await repository.has_unconfirmed_capa_plan_creation(
                    db,
                    source_key,
                    capa_plan.capa_code,
                    capa_plan.plan_content,
                )
            )
        ):
            raise AppException(
                message="同名CAPA计划已提交新建，请先核对原始请求", status_code=409
            )
        effective_user_id_type = user_id_type or (
            "union_id" if fields_need_union_user_id(fields) else "open_id"
        )
        mapped_fields, remote_field_map = await _prepare_feishu_write_fields(
            client, resolved_table_id, entity, fields
        )

        if not record_id and search_conditions:
            record_id = await _find_unique_write_target(
                client,
                resolved_table_id,
                entity,
                search_conditions,
                remote_field_map,
                effective_user_id_type,
            )
            if previous_search_conditions:
                previous_id = await _find_unique_write_target(
                    client,
                    resolved_table_id,
                    entity,
                    previous_search_conditions,
                    remote_field_map,
                    effective_user_id_type,
                )
                if record_id and previous_id and record_id != previous_id:
                    raise AppException(
                        message="改号前后的编号分别匹配不同飞书记录，请核对数据",
                        status_code=409,
                    )
                record_id = record_id or previous_id
            if (
                is_capa_plan
                and record_id
                and await repository.lock_capa_plan_track_by_feishu_id(db, record_id)
                is not None
            ):
                raise AppException(
                    message="飞书计划已有本地关联，请核对记录", status_code=409
                )

        for field, value in search_conditions or ():
            remote_field = _resolve_remote_field_name(entity, field)
            if (
                not record_id
                or previous_search_conditions
                or remote_field in mapped_fields
            ) and _write_key_value(mapped_fields.get(remote_field)) != str(
                value
            ).strip():
                raise AppException(
                    message="飞书写入的定位字段缺失或不匹配", status_code=409
                )

        if record_id:
            if capa_plan is not None and automatic:
                await _verify_capa_plan_update_source(
                    capa_plan, client, resolved_table_id, record_id
                )
            record = await write_feishu_record(
                client,
                resolved_table_id,
                mapped_fields,
                effective_user_id_type,
                record_id=record_id,
            )
            return FeishuRecordWriteReceipt(record_id, resolved_table_id, record)

        if not is_capa_plan:
            client_token = None
            if search_conditions:
                identity = [
                    runtime.app_id,
                    entity.app_token,
                    resolved_table_id,
                    entity_code,
                    sorted(
                        (field, str(value))
                        for field, value in (
                            previous_search_conditions or search_conditions
                        )
                    ),
                ]
                digest = sha256(json.dumps(identity).encode()).digest()
                client_token = str(uuid.UUID(bytes=digest[:16], version=4))
            record = await write_feishu_record(
                client,
                resolved_table_id,
                mapped_fields,
                effective_user_id_type,
                client_token=client_token,
            )
            return FeishuRecordWriteReceipt(
                record["record_id"], resolved_table_id, record
            )

        if capa_plan is None or capa_plan.feishu_create_request is None:
            raise AppException(
                message="缺少历史CAPA新建请求，请先核对飞书记录", status_code=409
            )
        local_fields = _capa_plan_local_fields(capa_plan)
        capa_plan.feishu_create_request = {
            "source_key": source_key,
            "app_key": app_key,
            "fields": mapped_fields,
            "user_id_type": effective_user_id_type,
            "local_fields": local_fields,
        }
        capa_plan.feishu_sync_status = "pending"
        capa_plan.feishu_last_sync_error = None
        plan_id = capa_plan.id
        await db.commit()
        capa_plan, _ = await _lock_capa_plan_for_sync(db, plan_id)
        if (
            capa_plan.feishu_base_record_id
            or not capa_plan.feishu_create_request
            or (automatic and capa_plan.feishu_sync_status != "pending")
        ):
            return None
        return await self._replay_capa_plan_create(
            db, capa_plan, client, resolved_table_id, source_key, app_key
        )

    async def _replay_capa_plan_create(
        self,
        db: AsyncSession,
        plan: CapaPlanTrack,
        client: BitableClient,
        table_id: str,
        source_key: str,
        app_key: str,
    ) -> FeishuRecordWriteReceipt:
        request = plan.feishu_create_request
        if (
            request is None
            or request.get("source_key") != source_key
            or request.get("app_key") != app_key
        ):
            raise AppException(
                message="飞书CAPA新建请求来源已变化，请核对同步配置", status_code=409
            )
        record = await write_feishu_record(
            client,
            table_id,
            request["fields"],
            request["user_id_type"],
            client_token=str(plan.id),
        )
        record_id = record["record_id"]
        if (
            await repository.lock_capa_plan_track_by_feishu_id(db, record_id)
            is not None
        ):
            raise AppException(
                message="飞书返回的记录已关联其他CAPA计划", status_code=409
            )
        return FeishuRecordWriteReceipt(record_id, table_id, record)

    async def search_records(
        self,
        db: AsyncSession,
        entity_code: str,
        table_id: str | None = None,
        *,
        filter_str: str | None = None,
        filter_conditions: list[tuple[str, str]] | None = None,
        field_names: list[str] | None = None,
        user_id_type: str = "open_id",
        runtime: QualityFeishuRuntimeConfig | None = None,
    ) -> list[dict[str, Any]]:
        if runtime is None:
            runtime = await self._resolve_runtime(db, entity_code=entity_code)
        entity = runtime.get_entity_config(entity_code, direction="pull")
        if not runtime.is_enabled() or not entity or not entity.app_token:
            return []
        if filter_conditions:
            filter_str = _build_search_filter(entity, filter_conditions)
        resolved_table_id = _require_table_id(entity)
        client = BitableClient(
            app_token=entity.app_token,
            app_id=runtime.app_id,
            app_secret=runtime.app_secret,
        )
        return await client.search_records(
            resolved_table_id,
            filter_str=filter_str,
            page_size=500,
            automatic_fields=True,
            field_names=field_names,
            user_id_type=user_id_type,
        )


@dataclass(frozen=True)
class FeishuRecordWriteReceipt:
    record_id: str
    table_id: str
    record: dict[str, Any]


feishu_sync = QualityFeishuSync()


async def _mark_sync_success(
    db: AsyncSession,
    model: SyncModel,
    *,
    table_id: str,
    record_id: str,
    direction: str,
    source_updated_at: datetime | None = None,
) -> None:
    synced_at = datetime.now(UTC)
    model.feishu_base_table_id = table_id
    model.feishu_base_record_id = record_id or model.feishu_base_record_id
    model.feishu_sync_status = "synced"
    model.feishu_last_sync_error = None
    model.feishu_last_sync_direction = direction
    model.feishu_synced_at = synced_at
    model.feishu_source_updated_at = (
        source_updated_at
        if isinstance(model, CapaPlanTrack)
        else source_updated_at or synced_at
    )
    await db.commit()


async def _mark_sync_failed(
    db: AsyncSession,
    model: SyncModel,
    exc: Exception,
) -> None:
    if not isinstance(model, CapaPlanTrack) or model.feishu_sync_status != "conflict":
        model.feishu_sync_status = "failed"
    model.feishu_last_sync_error = str(exc)
    await db.commit()


async def _mark_sync_conflict(
    db: AsyncSession,
    model: SyncModel,
    *,
    table_id: str,
    record_id: str | None,
    source_updated_at: datetime | None,
    direction: str,
    message: str | None = None,
) -> None:
    model.feishu_base_table_id = table_id or model.feishu_base_table_id
    model.feishu_base_record_id = record_id or model.feishu_base_record_id
    model.feishu_sync_status = "conflict"
    model.feishu_last_sync_direction = direction
    model.feishu_last_sync_error = message or _build_conflict_message(source_updated_at)
    if not isinstance(model, CapaPlanTrack):
        model.feishu_source_updated_at = (
            source_updated_at or model.feishu_source_updated_at
        )
    await db.commit()


async def _run_best_effort_sync(
    db: AsyncSession,
    *,
    entity_code: str,
    entity_label: str,
    entity_id: uuid.UUID,
    sync_call: Callable[[], Awaitable[Any]],
) -> None:
    runtime = await feishu_sync._resolve_runtime(db)
    if not runtime.is_enabled() or not runtime.get_entity_config(
        entity_code, direction="push"
    ):
        return
    try:
        await sync_call()
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Failed to auto sync %s %s to Feishu Base: %s",
            entity_label,
            entity_id,
            exc,
        )


async def _resolve_contact_bitable_user_value(
    db: AsyncSession,
    name: str | None,
    *,
    department: str | None = None,
) -> list[dict[str, str]] | None:
    normalized_name = (name or "").strip()
    if not normalized_name:
        return None

    from app.modules.quality.service.person_directory import resolve_person_write_id

    person_id = await resolve_person_write_id(
        db, normalized_name, department=department
    )
    if not person_id:
        return None
    return [{"id": person_id}]


async def sync_deviation_investigation_push_record_to_feishu(
    db: AsyncSession,
    record_id: uuid.UUID,
) -> dict[str, Any]:
    record = await repository.get_deviation_investigation_push_record_by_id(
        db, record_id
    )
    if not record:
        raise NotFoundException(resource="偏差调查推送记录")
    deviation = await repository.get_deviation_by_id(db, record.deviation_id)
    department = deviation.department if deviation else None

    fields = {
        "偏差编号": record.deviation_code,
        "第N次推送": record.push_round,
        "偏差调查报告": _to_feishu_url_field_value(record.investigation_report_url),
        "提交日期": _to_ms_timestamp(record.submitted_at),
        "提交人": await _resolve_contact_bitable_user_value(
            db,
            record.submitter,
            department=department,
        ),
        "部门负责人审核结果": _to_feishu_review_option(record.department_head_result),
        "部门负责人审核时间": _to_ms_timestamp(record.department_head_reviewed_at),
        "QA": await _resolve_contact_bitable_user_value(db, record.qa_name),
        "QA审核结果": _to_feishu_review_option(record.qa_result),
        "QA审核时间": _to_ms_timestamp(record.qa_reviewed_at),
        "QA负责人": await _resolve_contact_bitable_user_value(db, record.qa_head_name),
        "QA负责人审核结果": _to_feishu_review_option(record.qa_head_result),
        "QA负责人审核时间": _to_ms_timestamp(record.qa_head_reviewed_at),
    }
    try:
        next_record_id, table_id = await feishu_sync._upsert_record(
            db,
            "deviation_investigation_push_record",
            record.feishu_base_table_id if record.feishu_base_record_id else None,
            record.feishu_base_record_id,
            fields,
            search_conditions=[
                ("偏差编号", record.deviation_code),
                ("第N次推送", record.push_round),
            ],
        )
        await _mark_sync_success(
            db,
            record,
            table_id=table_id,
            record_id=next_record_id,
            direction="system_to_base",
        )
        return {"record_id": next_record_id, "table_id": table_id}
    except Exception as exc:
        await _mark_sync_failed(db, record, exc)
        raise


async def auto_sync_deviation_investigation_push_record_after_write(
    db: AsyncSession, record_id: uuid.UUID
) -> None:
    await _run_best_effort_sync(
        db,
        entity_code="deviation_investigation_push_record",
        entity_label="deviation_investigation_push_record",
        entity_id=record_id,
        sync_call=lambda: sync_deviation_investigation_push_record_to_feishu(
            db, record_id
        ),
    )


async def _lock_capa_plan_for_sync(
    db: AsyncSession, track_id: uuid.UUID
) -> tuple[CapaPlanTrack, CAPA]:
    track = await repository.get_capa_plan_track_by_id(db, track_id, for_update=True)
    if not track:
        raise NotFoundException(resource="CAPA计划跟踪")
    capa = await repository.get_capa_by_id(db, track.capa_id)
    if capa is None:
        raise NotFoundException(resource="CAPA")
    await assert_quality_record_department(db, capa.department)
    return track, capa


async def _build_capa_plan_push_fields(
    db: AsyncSession, track: CapaPlanTrack, capa: CAPA
) -> dict[str, Any]:
    department = track.department or capa.department
    owner = await _resolve_contact_bitable_user_value(
        db, track.owner_name, department=department
    )
    if track.owner_name and not owner:
        raise AppException(
            message="责任人无法唯一匹配，请重新选择责任人", status_code=400
        )
    return {
        "CAPA编号": track.capa_code,
        "计划内容": track.plan_content,
        "预计完成时间": _to_ms_timestamp(track.due_date),
        "责任人": owner,
        "部门": track.department,
        "进度": {
            "pending": "未开始",
            "待开始": "未开始",
            "in_progress": "正在进行",
            "进行中": "正在进行",
            "completed": "已完成",
            "完成": "已完成",
        }.get(track.progress or "", track.progress or ""),
        "提醒状态": {
            "pending": "未提醒",
            "待提醒": "未提醒",
            "reminded": "已提醒",
            "confirmed": "已确认",
        }.get(track.reminder_status, track.reminder_status),
        "关联CAPA编号": track.capa_code,
    }


async def sync_capa_plan_track_to_feishu(
    db: AsyncSession,
    track_id: uuid.UUID,
    *,
    automatic: bool = False,
) -> dict[str, Any] | None:
    track, capa = await _lock_capa_plan_for_sync(db, track_id)
    if automatic and (
        track.feishu_create_request
        or track.feishu_sync_status in {"conflict", "synced"}
    ):
        await db.commit()
        return None
    try:
        if not track.feishu_base_record_id and not track.feishu_create_request:
            # This writer already holds the selected plan lock. Locking its
            # siblings here would reverse the lock order for concurrent writers.
            candidates = await repository.find_unlinked_capa_plan_tracks(
                db, track.capa_id, track.plan_content
            )
            if len(candidates) > 1:
                raise AppException(
                    message="存在多个未关联的同名CAPA计划，请先核对记录",
                    status_code=409,
                )
        fields = (
            {}
            if track.feishu_create_request
            else await _build_capa_plan_push_fields(db, track, capa)
        )
        receipt = await feishu_sync._upsert_record_with_receipt(
            db,
            "capa_plan_track",
            track.feishu_base_table_id if track.feishu_base_record_id else None,
            track.feishu_base_record_id,
            fields,
            search_conditions=[
                ("CAPA编号", track.capa_code),
                ("计划内容", track.plan_content),
            ],
            capa_plan=track,
            automatic=automatic,
        )
        if receipt is None:
            await db.commit()
            return None
        if not receipt.record_id or (
            track.feishu_base_record_id
            and receipt.record_id != track.feishu_base_record_id
        ):
            raise AppException(
                message="飞书未确认记录标识，请核对回写结果", status_code=502
            )
    except _CapaPlanSourceConflict as exc:
        await _mark_sync_conflict(
            db,
            track,
            table_id=exc.table_id,
            record_id=exc.record_id,
            source_updated_at=exc.source_updated_at,
            direction="system_to_base",
            message=exc.message,
        )
        return None
    except (NotFoundException, ForbiddenException):
        await db.rollback()
        raise
    except AppException as exc:
        await _mark_sync_failed(db, track, exc)
        raise
    except SQLAlchemyError:
        await db.rollback()
        raise
    except Exception as exc:
        logger.warning("CAPA plan Feishu write failed: %s", type(exc).__name__)
        error = AppException(
            message="飞书回写结果待核对，请先核对记录", status_code=502
        )
        await _mark_sync_failed(db, track, error)
        raise error from None

    source_version = _capa_plan_record_version(receipt.record)
    if source_version is not None:
        previous_version = _capa_plan_applied_version(track)
        if previous_version is not None and source_version < previous_version:
            source_version = None
    if track.feishu_create_request:
        original_fields = track.feishu_create_request["local_fields"]
        track.feishu_create_request = None
        if original_fields != _capa_plan_local_fields(track):
            track.feishu_source_updated_at = source_version
            await _mark_sync_conflict(
                db,
                track,
                table_id=receipt.table_id,
                record_id=receipt.record_id,
                source_updated_at=source_version,
                direction="system_to_base",
                message="已确认飞书原始计划，本地另有编辑，请核对后确认回写",
            )
            return None
    try:
        await _refresh_capa_plan_derived_fields(
            db,
            track,
            receipt.record_id,
            receipt.table_id,
            minimum_version=source_version,
        )
    except Exception as exc:
        logger.warning(
            "CAPA plan Feishu derived fields unavailable: %s", type(exc).__name__
        )
    await _mark_sync_success(
        db,
        track,
        table_id=receipt.table_id,
        record_id=receipt.record_id,
        direction="system_to_base",
        source_updated_at=source_version,
    )
    return {"record_id": receipt.record_id, "table_id": receipt.table_id}


async def _refresh_capa_plan_derived_fields(
    db: AsyncSession,
    track: CapaPlanTrack,
    record_id: str,
    table_id: str,
    *,
    minimum_version: datetime | None = None,
) -> None:
    """Read lookup/automation values after a save; never write them from the form."""
    runtime = await feishu_sync._resolve_runtime(db)
    entity = runtime.get_entity_config("capa_plan_track", direction="pull")
    if not entity or not entity.app_token or entity.table_id != table_id:
        return
    client = BitableClient(
        app_token=entity.app_token, app_id=runtime.app_id, app_secret=runtime.app_secret
    )
    # The single-record endpoint omits lookup values. Search returns their typed
    # values, so use it and match the saved ID rather than another plan's row.
    record = None
    page_token = None
    while True:
        page = await client.search_records_page(
            _require_table_id(entity),
            filter_info={
                "conjunction": "and",
                "conditions": [
                    {
                        "field_name": _resolve_remote_field_name(entity, "CAPA编号"),
                        "operator": "is",
                        "value": [track.capa_code],
                    }
                ],
            },
            automatic_fields=True,
            page_token=page_token,
            user_id_type="union_id",
        )
        record = next(
            (item for item in page["items"] if item.get("record_id") == record_id),
            None,
        )
        if record or not page.get("has_more") or not page.get("page_token"):
            break
        page_token = page["page_token"]
    if not record:
        return
    version = _capa_plan_record_version(record)
    if minimum_version is not None and (version is None or version < minimum_version):
        return
    fields = record.get("fields") or {}
    head_field = _resolve_remote_field_name(entity, "部门负责人")
    if head_field in fields:
        track.department_head = _normalize_text(fields[head_field])
    for name, field in (
        ("owner_confirmed", "责任人确认"),
        ("department_head_confirmed", "部门负责人确认"),
    ):
        value = _normalize_bool_from_yes_no(
            _get_mapped_field_value(entity, fields, field)
        )
        if value is not None:
            setattr(track, name, value)


async def auto_sync_capa_plan_track_after_write(
    db: AsyncSession, track_id: uuid.UUID
) -> None:
    await _run_best_effort_sync(
        db,
        entity_code="capa_plan_track",
        entity_label="capa_plan_track",
        entity_id=track_id,
        sync_call=lambda: sync_capa_plan_track_to_feishu(db, track_id, automatic=True),
    )


async def _sync_deviation_investigation_push_records_from_feishu(
    db: AsyncSession,
    entity: QualityFeishuEntityRuntimeConfig | None,
    records: list[dict[str, Any]],
) -> tuple[int, int, int]:
    """Refresh existing local push-record snapshots without creating locals."""
    if entity is None:
        return 0, 0, 0
    synced = 0
    failed = 0
    conflicts = 0
    for remote in records:
        fields = remote.get("fields") or {}
        record_id = str(remote.get("record_id") or "")
        deviation_code = _normalize_text(
            _get_mapped_field_value(entity, fields, "偏差编号")
        )
        push_round = (
            _normalize_text(_get_mapped_field_value(entity, fields, "第N次推送"))
            or "第1次"
        )
        if not deviation_code:
            failed += 1
            continue
        deviation = await repository.get_deviation_by_code(db, deviation_code)
        if deviation is None:
            # Feishu remains the source for this record, but without a local
            # deviation there is no safe FK target for a local snapshot.
            synced += 1
            continue
        local_record = None
        if record_id:
            push_result = await db.execute(
                select(DeviationInvestigationPushRecord).where(
                    DeviationInvestigationPushRecord.feishu_base_record_id == record_id,
                    DeviationInvestigationPushRecord.is_deleted.is_(False),
                )
            )
            local_record = push_result.scalar_one_or_none()
        if local_record is None:
            get_push_record = getattr(
                repository,
                "get_deviation_investigation_push_record_by_deviation_and_round",
            )
            local_record = await get_push_record(db, deviation.id, push_round)
        if local_record is None:
            synced += 1
            continue
        source_updated_at = _get_record_modified_at(remote)
        if _should_mark_conflict(local_record, source_updated_at):
            await _mark_sync_conflict(
                db,
                local_record,
                table_id=_require_table_id(entity),
                record_id=record_id,
                source_updated_at=source_updated_at,
                direction="base_to_system",
            )
            conflicts += 1
            continue
        await repository.update_deviation_investigation_push_record(
            db,
            local_record,
            {
                "deviation_code": deviation_code,
                "push_round": push_round,
                "investigation_report_url": _extract_feishu_link(
                    _get_mapped_field_value(entity, fields, "偏差调查报告")
                ),
                "submitted_at": _parse_feishu_datetime(
                    _get_mapped_field_value(entity, fields, "提交日期")
                ),
                "submitter": _normalize_text(
                    _get_mapped_field_value(entity, fields, "提交人")
                ),
                "department_head": _normalize_text(
                    _get_mapped_field_value(entity, fields, "部门负责人")
                ),
                "department_head_result": _normalize_review_result(
                    _get_mapped_field_value(entity, fields, "部门负责人审核结果")
                ),
                "department_head_reviewed_at": _parse_feishu_datetime(
                    _get_mapped_field_value(entity, fields, "部门负责人审核时间")
                ),
                "qa_name": _normalize_text(
                    _get_mapped_field_value(entity, fields, "QA")
                ),
                "qa_result": _normalize_review_result(
                    _get_mapped_field_value(entity, fields, "QA审核结果")
                ),
                "qa_reviewed_at": _parse_feishu_datetime(
                    _get_mapped_field_value(entity, fields, "QA审核时间")
                ),
                "qa_head_name": _normalize_text(
                    _get_mapped_field_value(entity, fields, "QA负责人")
                ),
                "qa_head_result": _normalize_review_result(
                    _get_mapped_field_value(entity, fields, "QA负责人审核结果")
                ),
                "qa_head_reviewed_at": _parse_feishu_datetime(
                    _get_mapped_field_value(entity, fields, "QA负责人审核时间")
                ),
            },
        )
        await _mark_sync_success(
            db,
            local_record,
            table_id=_require_table_id(entity),
            record_id=record_id,
            direction="base_to_system",
            source_updated_at=source_updated_at,
        )
        synced += 1
    return synced, failed, conflicts


def _capa_plan_pull_fields(
    entity: QualityFeishuEntityRuntimeConfig, fields: dict[str, Any]
) -> dict[str, Any]:
    updates: dict[str, Any] = {}
    for attribute, label in (
        ("owner_name", "责任人"),
        ("department", "部门"),
        ("department_head", "部门负责人"),
        ("progress", "进度"),
        ("reminder_status", "提醒状态"),
    ):
        value = _normalize_text(_get_mapped_field_value(entity, fields, label))
        if value is not None:
            updates[attribute] = value
    for attribute, label in (
        ("owner_confirmed", "责任人确认"),
        ("department_head_confirmed", "部门负责人确认"),
    ):
        checked = _normalize_bool_from_yes_no(
            _get_mapped_field_value(entity, fields, label)
        )
        if checked is not None:
            updates[attribute] = checked
    due_date = _parse_feishu_datetime(
        _get_mapped_field_value(entity, fields, "预计完成时间")
        or _get_mapped_field_value(entity, fields, "完成时间")
    )
    if due_date is not None:
        updates["due_date"] = due_date.date()
    return updates


async def _pull_capa_plan_tracks(
    db: AsyncSession,
    runtime: QualityFeishuRuntimeConfig,
    entity: QualityFeishuEntityRuntimeConfig,
    *,
    create_missing_parent: bool,
) -> CapaPlanTrackPullResult:
    scope = await quality_record_page_scope(db)
    if scope is not None and not scope.is_all:
        raise ForbiddenException(message="批量同步CAPA计划跟踪需要全部数据范围")

    table_id = _require_table_id(entity)
    source_key = _capa_plan_create_source(entity)
    try:
        records = await feishu_sync.search_records(
            db, "capa_plan_track", runtime=runtime
        )
    except Exception as error:
        logger.warning("CAPA plan Feishu read failed: %s", type(error).__name__)
        raise AppException(
            message="飞书CAPA计划跟踪暂不可读取", status_code=502
        ) from None

    result = CapaPlanTrackPullResult()
    for record in records:
        record_id = record.get("record_id")
        if not isinstance(record_id, str) or not record_id:
            result.failed += 1
            continue
        try:
            track = await repository.lock_capa_plan_track_by_feishu_id(db, record_id)
            if track is not None and track.feishu_base_table_id not in (
                None,
                "",
                table_id,
            ):
                result.conflicts += 1
                await db.rollback()
                continue
            if track is not None and track.is_deleted:
                result.skipped_deleted += 1
                await db.rollback()
                continue

            source_version = _capa_plan_record_version(record)
            previous_version = None
            local_pending = False
            if track is not None:
                if track.feishu_sync_status == "conflict":
                    result.conflicts += 1
                    await db.rollback()
                    continue
                previous_version = _capa_plan_applied_version(track)
                if (
                    source_version is not None
                    and previous_version is not None
                    and source_version <= previous_version
                ):
                    result.skipped_unchanged += 1
                    await db.rollback()
                    continue
                local_pending = track.feishu_sync_status in {"pending", "failed"} or (
                    _has_local_changes_since_last_sync(track)
                )
                if (
                    source_version is None
                    and track.feishu_synced_at
                    and not local_pending
                ):
                    result.skipped_unversioned += 1
                    await db.rollback()
                    continue

            fields = record.get("fields") or {}
            capa_code = _normalize_text(
                _get_mapped_field_value(entity, fields, "CAPA编号")
            )
            plan_content = _normalize_text(
                _get_mapped_field_value(entity, fields, "计划内容")
            )
            if not capa_code or not plan_content:
                result.failed += 1
                await db.rollback()
                continue

            adopting_local = False
            if track is not None:
                capa = await repository.get_capa_by_id(db, track.capa_id)
                if capa is None or capa.capa_code != capa_code:
                    result.conflicts += 1
                    await db.rollback()
                    continue
            else:
                if await repository.has_unconfirmed_capa_plan_creation(
                    db, source_key, capa_code, plan_content
                ):
                    result.conflicts += 1
                    await db.rollback()
                    continue
                capa = await repository.get_capa_by_code(
                    db, capa_code, include_deleted=True
                )
                if capa is None and create_missing_parent:
                    capa = await repository.create_capa(
                        db,
                        {"capa_code": capa_code, "title": capa_code, "status": "draft"},
                    )
                if capa is None or capa.is_deleted:
                    result.failed += 1
                    await db.rollback()
                    continue
                candidates = await repository.find_unlinked_capa_plan_tracks(
                    db, capa.id, plan_content, for_update=True
                )
                if len(candidates) > 1 or (
                    candidates and candidates[0].feishu_create_request
                ):
                    result.conflicts += 1
                    await db.rollback()
                    continue
                adopting_local = bool(candidates)
                track = (
                    candidates[0]
                    if candidates
                    else await repository.create_capa_plan_track(
                        db,
                        {
                            "capa_id": capa.id,
                            "capa_code": capa.capa_code,
                            "plan_content": plan_content,
                        },
                    )
                )

            updates = _capa_plan_pull_fields(entity, fields)
            message = None
            if local_pending and source_version is None:
                message = "本地计划待回写，飞书未提供修改时间，请核对同步版本"
            elif local_pending and previous_version is None:
                message = "本地计划待回写，缺少已确认的飞书版本，请核对同步记录"
            elif adopting_local:
                message = "本地计划尚未确认回写，请核对关联的飞书记录"
            elif track.feishu_synced_at is not None and previous_version is None:
                shared_fields_changed = any(
                    getattr(track, name) != updates[name]
                    for name in (
                        "owner_name",
                        "department",
                        "progress",
                        "reminder_status",
                        "due_date",
                    )
                    if name in updates
                )
                if shared_fields_changed:
                    message = "历史同步缺少已确认的飞书版本，请核对字段差异"
                else:
                    result.skipped_unversioned += 1
                    await db.rollback()
                    continue

            if local_pending or message is not None:
                await _mark_sync_conflict(
                    db,
                    track,
                    table_id=table_id,
                    record_id=record_id,
                    source_updated_at=source_version,
                    direction="base_to_system",
                    message=message,
                )
                result.conflicts += 1
                continue

            for attribute, value in updates.items():
                setattr(track, attribute, value)
            await _mark_sync_success(
                db,
                track,
                table_id=table_id,
                record_id=record_id,
                direction="base_to_system",
                source_updated_at=source_version,
            )
            result.synced += 1
        except Exception as error:
            await db.rollback()
            logger.warning("CAPA plan Feishu pull row failed: %s", type(error).__name__)
            result.failed += 1

    return result


async def sync_capa_plan_tracks_from_feishu(
    db: AsyncSession,
) -> CapaPlanTrackPullResult:
    runtime = await feishu_sync._resolve_runtime(
        db, entity_code="capa_plan_track", ensure_defaults=True
    )
    entity = runtime.get_entity_config("capa_plan_track", direction="pull")
    if not runtime.is_enabled() or entity is None:
        raise AppException(message="CAPA计划跟踪飞书 Base 回拉未启用", status_code=503)
    return await _pull_capa_plan_tracks(
        db, runtime, entity, create_missing_parent=False
    )


async def pull_quality_records_from_feishu(
    db: AsyncSession,
    entity_code: str | None = None,
) -> dict[str, int | str | None]:
    runtime = await feishu_sync._resolve_runtime(db)
    if not runtime.is_enabled():
        raise AppException(message="质量模块飞书 Base 同步未启用")

    if entity_code and entity_code not in QUALITY_PULL_ENTITY_LABELS:
        raise ValueError("不支持的飞书回拉实体")

    if entity_code == "supplier_qualification":
        # 供应商资质为镜像回拉（本地表），实现见质量模块镜像服务；
        # 函数内导入避免模块级循环依赖。
        from app.modules.quality.service.quality_feishu_supplier_mirror import (
            pull_supplier_qualification_mirror,
        )

        mirror_result = await pull_supplier_qualification_mirror(db, full=True)
        return {
            "entity_code": entity_code,
            "entity_label": QUALITY_PULL_ENTITY_LABELS.get(entity_code),
            "synced": mirror_result["synced"],
            "failed": mirror_result["failed"],
            "conflicts": 0,
        }

    if entity_code in _instrument_entity_set():
        result = await _pull_instrument_mirror(db, entity_code)
        return {
            "entity_code": entity_code,
            "entity_label": QUALITY_PULL_ENTITY_LABELS.get(entity_code),
            "synced": result["synced"],
            "failed": 0,
            "conflicts": 0,
        }

    synced = 0
    failed = 0
    conflicts = 0
    plan_entity = runtime.get_entity_config("capa_plan_track", direction="pull")
    report_entity = runtime.get_entity_config(
        "deviation_investigation_push_record", direction="pull"
    )
    report_record_entity = runtime.get_entity_config(
        "deviation_report_record", direction="pull"
    )

    if entity_code == "capa_plan_track" and not plan_entity:
        raise AppException(message="CAPA计划跟踪飞书 Base 回拉未启用")
    if entity_code == "deviation_investigation_push_record" and not report_entity:
        raise AppException(message="调查推送飞书 Base 回拉未启用")
    if entity_code == "deviation_report_record" and not report_record_entity:
        raise AppException(message="报告记录飞书 Base 回拉未启用")

    if plan_entity and entity_code in (None, "capa_plan_track"):
        plan_result = await _pull_capa_plan_tracks(
            db, runtime, plan_entity, create_missing_parent=True
        )
        synced += plan_result.synced
        failed += plan_result.failed
        conflicts += plan_result.conflicts

    deviation_report_records = (
        await feishu_sync.search_records(
            db,
            "deviation_investigation_push_record",
            None,
        )
        if report_entity
        and entity_code in (None, "deviation_investigation_push_record")
        else []
    )
    if entity_code in (None, "deviation_investigation_push_record"):
        (
            push_synced,
            push_failed,
            push_conflicts,
        ) = await _sync_deviation_investigation_push_records_from_feishu(
            db, report_entity, deviation_report_records
        )
        synced += push_synced
        failed += push_failed
        conflicts += push_conflicts

    deviation_report_record_records = (
        await feishu_sync.search_records(
            db,
            "deviation_report_record",
            None,
        )
        if report_record_entity and entity_code == "deviation_report_record"
        else []
    )
    if entity_code == "deviation_report_record":
        synced += len(deviation_report_record_records)

    if entity_code is None:
        # 全部实体回拉（设置页「手动回拉已启用数据」）时顺带同步仪器镜像
        synced += await _pull_instrument_mirrors(db, runtime)

    return {
        "entity_code": entity_code,
        "entity_label": QUALITY_PULL_ENTITY_LABELS.get(entity_code)
        if entity_code
        else None,
        "synced": synced,
        "failed": failed,
        "conflicts": conflicts,
    }


def _build_conflict_item(
    *,
    entity_type: str,
    entity_label: str,
    entity_id: uuid.UUID,
    record_code: str,
    record_title: str | None,
    route_path: str,
    model: SyncModel,
) -> dict[str, Any]:
    return {
        "entity_type": entity_type,
        "entity_label": entity_label,
        "entity_id": entity_id,
        "record_code": record_code,
        "record_title": record_title,
        "route_path": route_path,
        "feishu_base_table_id": model.feishu_base_table_id,
        "feishu_base_record_id": model.feishu_base_record_id,
        "feishu_sync_status": model.feishu_sync_status,
        "feishu_last_sync_error": model.feishu_last_sync_error,
        "feishu_last_sync_direction": model.feishu_last_sync_direction,
        "feishu_synced_at": model.feishu_synced_at,
        "feishu_source_updated_at": model.feishu_source_updated_at,
        "updated_at": model.updated_at,
        "created_at": model.created_at,
    }


async def get_quality_sync_conflicts(
    db: AsyncSession, *, limit: int = 50
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []

    deviations = (
        (
            await db.execute(
                select(Deviation)
                .where(
                    Deviation.is_deleted.is_(False),
                    Deviation.feishu_sync_status == "conflict",
                )
                .order_by(Deviation.updated_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    results.extend(
        _build_conflict_item(
            entity_type="deviation",
            entity_label="偏差台账",
            entity_id=item.id,
            record_code=item.deviation_code,
            record_title=item.title,
            route_path="/quality/deviations",
            model=item,
        )
        for item in deviations
    )

    capas = (
        (
            await db.execute(
                select(CAPA)
                .where(
                    CAPA.is_deleted.is_(False), CAPA.feishu_sync_status == "conflict"
                )
                .order_by(CAPA.updated_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    results.extend(
        _build_conflict_item(
            entity_type="capa",
            entity_label="CAPA台账",
            entity_id=item.id,
            record_code=item.capa_code,
            record_title=item.title or item.capa_content,
            route_path="/quality/capas",
            model=item,
        )
        for item in capas
    )

    push_records = (
        (
            await db.execute(
                select(DeviationInvestigationPushRecord)
                .where(
                    DeviationInvestigationPushRecord.is_deleted.is_(False),
                    DeviationInvestigationPushRecord.feishu_sync_status == "conflict",
                )
                .order_by(DeviationInvestigationPushRecord.updated_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    results.extend(
        _build_conflict_item(
            entity_type="deviation_investigation_push_record",
            entity_label="偏差调查推送",
            entity_id=item.id,
            record_code=item.deviation_code,
            record_title=item.push_round,
            route_path="/quality/deviations/investigations",
            model=item,
        )
        for item in push_records
    )

    plan_tracks = (
        (
            await db.execute(
                select(CapaPlanTrack)
                .where(
                    CapaPlanTrack.is_deleted.is_(False),
                    CapaPlanTrack.feishu_sync_status == "conflict",
                )
                .order_by(CapaPlanTrack.updated_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    results.extend(
        _build_conflict_item(
            entity_type="capa_plan_track",
            entity_label="CAPA计划跟踪",
            entity_id=item.id,
            record_code=item.capa_code,
            record_title=item.plan_content,
            route_path="/quality/capas/plans",
            model=item,
        )
        for item in plan_tracks
    )

    results.sort(key=lambda item: item["updated_at"], reverse=True)
    return results[:limit]


# ── 仪器管理镜像回拉（页面/设置页共用）─────────────────────────────────


def _instrument_mirror_module() -> Any:
    """仪器镜像服务（函数内导入，避免模块级循环依赖）。"""
    from app.modules.quality.service import inspection_instrument_mirror as mirror

    return mirror


def _instrument_entity_set() -> frozenset[str]:
    """仪器镜像实体集合；延迟到调用期解析，避免模块导入期互相依赖。"""
    return frozenset(_instrument_mirror_module().INSTRUMENT_MIRROR_ENTITIES)


async def _pull_instrument_mirror(
    db: AsyncSession, entity_code: str
) -> dict[str, int]:
    """单个仪器子表镜像全量回拉（落本地镜像，供页面与附件预览使用）。"""
    result = await _instrument_mirror_module().sync_instrument_page(
        db, entity_code, incremental=False
    )
    return {"synced": int(result.get("synced") or 0)}


async def _pull_instrument_mirrors(db: AsyncSession, runtime: Any) -> int:
    """全部启用的仪器子表镜像全量回拉；逐个容错，返回同步行数合计。"""
    mirror = _instrument_mirror_module()
    total = 0
    for code in mirror.INSTRUMENT_MIRROR_ENTITIES:
        if runtime.get_entity_config(code, direction="pull") is None:
            continue
        try:
            result = await mirror.sync_instrument_page(db, code, incremental=False)
        except Exception as exc:  # noqa: BLE001 - 逐表容错并记录
            logger.warning("instrument mirror pull failed (%s): %s", code, exc)
            continue
        total += int(result.get("synced") or 0)
    return total
