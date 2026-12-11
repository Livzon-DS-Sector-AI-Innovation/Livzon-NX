"""
安全管理模块 — 公共 API。

供其他模块调用的稳定接口。不要直接 import safety 模块内部的
``service/``、``repository/``、``models.py`` 等实现细节。
"""

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.safety.template_export import (
    # 配置
    HAZARD_COLUMN_MAPPING,
    HAZARD_TEMPLATE_CONFIG,
    NUMERIC_COLUMNS,
    RISK_LABEL_COLORS,
    # 引擎
    ExcelTemplateFiller,
    ExcelToPdfConverter,
    InspectionResult,
    PageSetup,
    TemplateConfig,
    TemplateInspector,
    # 便捷函数
    convert_xlsx_to_pdf,
    fill_and_export,
    fill_template,
    inspect_template,
    quick_export,
)


async def shared_feishu_credentials(db: AsyncSession) -> tuple[str, str] | None:
    """环保等模块与安全共用的飞书应用凭证。调用方只接收明文，不读安全模块的表。"""
    from app.modules.safety.service.feishu_settings import (
        _decrypt_for_settings_page,
        _get_settings_model,
    )

    model = await _get_settings_model(db)
    if model is None or not (model.app_id or "").strip():
        return None
    secret = _decrypt_for_settings_page(model.app_secret)
    if not secret:
        return None
    return model.app_id.strip(), secret


__all__ = [
    "shared_feishu_credentials",
    # 配置
    "TemplateConfig",
    "PageSetup",
    "HAZARD_TEMPLATE_CONFIG",
    "HAZARD_COLUMN_MAPPING",
    "NUMERIC_COLUMNS",
    "RISK_LABEL_COLORS",
    # 自动检测
    "TemplateInspector",
    "InspectionResult",
    # 引擎
    "ExcelTemplateFiller",
    "ExcelToPdfConverter",
    # 便捷函数
    "fill_and_export",
    "fill_template",
    "convert_xlsx_to_pdf",
    "quick_export",
    "inspect_template",
]
