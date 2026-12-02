"""Read formatted Feishu sheet rows for production imports."""

import httpx

from app.platform.integrations.feishu.auth import FeishuAuth
from app.platform.integrations.feishu.utils import OPEN_API_BASE_URL


async def read_text_sheet(
    *,
    app_id: str,
    app_secret: str,
    spreadsheet_token: str,
    sheet_id: str,
    cell_range: str | None = None,
    timeout: float = 60.0,
) -> list[list[str]]:
    """Read a range while keeping provider response bodies out of sync errors."""
    range_ref = f"{sheet_id}!{cell_range}" if cell_range is not None else sheet_id
    path = f"/sheets/v2/spreadsheets/{spreadsheet_token}/values/{range_ref}"
    try:
        token = await FeishuAuth.get_tenant_access_token(app_id, app_secret)
        async with httpx.AsyncClient(
            base_url=OPEN_API_BASE_URL, timeout=timeout
        ) as client:
            response = await client.get(
                path,
                params={
                    "valueRenderOption": "ToString",
                    "dateTimeRenderOption": "FormattedString",
                },
                headers={"Authorization": f"Bearer {token}"},
            )
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(f"飞书认证 HTTP {exc.response.status_code}") from None
    except httpx.RequestError as exc:
        raise RuntimeError(f"飞书连接失败 ({type(exc).__name__})") from None
    if response.status_code != 200:
        raise RuntimeError(f"飞书表格 HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError:
        raise RuntimeError("飞书表格响应不是有效 JSON") from None
    if not isinstance(payload, dict):
        raise RuntimeError("飞书表格响应格式无效")
    code = payload.get("code")
    if code != 0:
        suffix = f" code={code}" if type(code) is int else ""
        raise RuntimeError(f"飞书表格读取失败{suffix}")
    data = payload.get("data", {})
    value_range = data.get("valueRange", {}) if isinstance(data, dict) else None
    values = value_range.get("values", []) if isinstance(value_range, dict) else None
    if not isinstance(values, list) or any(not isinstance(row, list) for row in values):
        raise RuntimeError("飞书表格行格式无效")
    return [[str(cell) if cell is not None else "" for cell in row] for row in values]


def sheet_cell(row: list[str], index: int) -> str:
    return str(row[index]).strip() if index < len(row) and row[index] else ""


def sheet_number(row: list[str], index: int) -> float | None:
    text = sheet_cell(row, index)
    if not text or text == "-" or text.startswith("#"):
        return None
    try:
        return float(text)
    except (ValueError, TypeError):
        return None


def is_empty_sheet_row(row: list[str]) -> bool:
    return all(not cell or cell.strip() == "" for cell in row)
