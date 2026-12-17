from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

REDACTED_VALUE = "***"
DEFAULT_SENSITIVE_TOKENS = frozenset(
    {
        "access_token",
        "api_key",
        "app_secret",
        "authorization",
        "cookie",
        "credential",
        "encrypt_key",
        "key",
        "password",
        "private_key",
        "refresh_token",
        "secret",
        "session_token",
        "token",
    }
)

_MODEL_PRIVATE_FIELDS = frozenset({
    "mobile", "phone", "telephone", "email", "enterprise_email", "id_card",
    "identity_number", "employee_no", "bank_account", "salary", "employee_name",
    "applicant_name", "approver_name", "real_name", "姓名", "手机号", "手机号码",
    "身份证", "身份证号", "员工编号", "工号", "银行卡", "银行卡号",
    "薪资", "工资", "邮箱",
})
_PRIVATE_TEXT = re.compile(
    r"(?i)(?:\bBearer\s+[\w./+=-]+|\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b"
    r"|(?<!\d)(?:1[3-9]\d{9}|\d{17}[\dXx])(?!\d))"
)
_PRIVATE_LABEL = re.compile(
    r"(?i)(?:(?<![\w-])(?:api[_ -]?key|access[_ -]?token|password|secret|authorization"
    r"|cookie|employee[_ -]?(?:no|name)|bank[_ -]?account)"
    r"|姓名|申请人|审批人|联系人|手机号码?|身份证号?|工号|员工编号"
    r"|银行卡号?|薪资|工资|邮箱|密码|密钥|令牌)"
    r"""[\s"']*[:：=]\s*(?:Bearer\s+)?(?:"[^"]*"|'[^']*'|[^\s,，。;；}\]]+)"""
)


def redact_model_text(text: str) -> str:
    """Mask structured personal fields and common personal/credential text."""
    try:
        structured = json.loads(text) if text.lstrip().startswith(("{", "[")) else None
    except ValueError:
        structured = None
    if isinstance(structured, (dict, list)):
        return json.dumps(_model_value(structured), ensure_ascii=False)
    return _PRIVATE_TEXT.sub(REDACTED_VALUE, _PRIVATE_LABEL.sub(REDACTED_VALUE, text))


def _model_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: REDACTED_VALUE if (
                (key not in {"page_key", "step_key"} and is_sensitive_key(key))
                or key.strip().lower() in _MODEL_PRIVATE_FIELDS
            ) else _model_value(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_model_value(item) for item in value]
    if isinstance(value, str):
        return _PRIVATE_TEXT.sub(
            REDACTED_VALUE, _PRIVATE_LABEL.sub(REDACTED_VALUE, value),
        )
    return value


def is_sensitive_key(key: object) -> bool:
    normalized = str(key).strip().lower().replace("-", "_")
    return any(
        normalized == token
        or normalized.endswith(f"_{token}")
        or normalized.startswith(f"{token}_")
        for token in DEFAULT_SENSITIVE_TOKENS
    )


def redact_sensitive(
    value: Any,
    *,
    max_depth: int = 12,
    max_string_length: int | None = None,
) -> Any:
    """Return a JSON-compatible copy with secrets masked recursively."""
    return _redact_value(
        value,
        depth=0,
        max_depth=max_depth,
        max_string_length=max_string_length,
    )


def _redact_value(
    value: Any,
    *,
    depth: int,
    max_depth: int,
    max_string_length: int | None,
) -> Any:
    if depth >= max_depth:
        return "[maximum depth reached]"
    if isinstance(value, Mapping):
        return {
            str(key): (
                REDACTED_VALUE
                if is_sensitive_key(key)
                else _redact_value(
                    item,
                    depth=depth + 1,
                    max_depth=max_depth,
                    max_string_length=max_string_length,
                )
            )
            for key, item in value.items()
        }
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [
            _redact_value(
                item,
                depth=depth + 1,
                max_depth=max_depth,
                max_string_length=max_string_length,
            )
            for item in value
        ]
    if isinstance(value, bytes):
        return f"[bytes:{len(value)}]"
    if isinstance(value, str) and max_string_length is not None:
        if len(value) > max_string_length:
            return f"{value[:max_string_length]}[truncated]"
    return value
