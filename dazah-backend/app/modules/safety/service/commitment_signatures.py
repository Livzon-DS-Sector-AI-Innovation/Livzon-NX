"""企业安全承诺公告手写签名服务（自包含实现）。

机制与作业票签名同构（HMAC 免登 token + 对象存储 PNG + 自包含手写板
页），但不 import 作业票签名模块（其表结构绑定 permit 语义）：

- token：``base64url(json_payload).hex(hmac_sha256)``，act=``commitment_sign``，
  payload 含 report_id / open_id / signer_name / exp（30 分钟）。
- 签名 PNG 存 bucket ``safety``，key 前缀 ``commitment-signatures/``
  （复用 :mod:`app.modules.safety.service.work_permit_files` 的对象存储
  双通道：MinIO 优先、本地回退）。
- 落库 ``safety.safety_commitment_signatures``（每日一条，重签覆盖）；
  「用上次签名」= 按签署人查最近一张 image_key 直接复用。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import time
import uuid as uuid_module
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.modules.safety.models import (
    SafetyCommitmentSignature,
    SafetyFeishuAppSettings,
)
from app.modules.safety.service.work_permit_files import (
    read_object,
    store_object,
)

logger = logging.getLogger(__name__)

SIGN_TOKEN_TTL_SECONDS = 30 * 60
_MAX_IMAGE_BYTES = 2 * 1024 * 1024


def _secret() -> bytes:
    return get_settings().SECRET_KEY.encode()


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _sign_payload(payload: dict[str, Any]) -> str:
    body = _b64url(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    digest = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{digest}"


def create_sign_token(
    *, report_id: str, report_date: str, open_id: str, signer_name: str
) -> str:
    payload = {
        "act": "commitment_sign",
        "rid": report_id,
        "rdate": report_date,
        "oid": open_id,
        "nm": signer_name,
        "exp": int(time.time()) + SIGN_TOKEN_TTL_SECONDS,
    }
    return _sign_payload(payload)


def verify_token(token: str) -> dict[str, Any] | None:
    """校验并还原 payload；过期/篡改/act 不符返回 None。"""
    try:
        body, digest = token.split(".", 1)
        expected = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(digest, expected):
            return None
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except Exception:
        return None
    if payload.get("act") != "commitment_sign":
        return None
    if int(payload.get("exp") or 0) < int(time.time()):
        return None
    result: dict[str, Any] = dict(payload)
    return result


def build_sign_url(token: str) -> str:
    """免登手写板链接（与作业票同构：token 为路径参数）。"""
    settings = get_settings()
    relay = getattr(settings, "SIGN_RELAY_GATEWAY_BASE", "") or ""
    if relay:
        return f"{relay.rstrip('/')}/api/v1/safety/sign-relay/{token}"
    base = (settings.FRONTEND_URL or settings.BACKEND_PUBLIC_URL).rstrip("/")
    return f"{base}/api/v1/safety/commitment-sign/{token}"


def store_signature_image(png_bytes: bytes) -> str | None:
    if not png_bytes or len(png_bytes) > _MAX_IMAGE_BYTES:
        return None
    image_key = f"commitment-signatures/{uuid_module.uuid4().hex}.png"
    store_object("safety", image_key, png_bytes, "image/png")
    return image_key


def _flatten_white_background(png: bytes) -> bytes:
    """透明底签名合成白底。

    签名板 canvas 导出为透明底黑线 PNG：暗色主题/浏览器强制变暗的渲染
    环境下黑线不可见。合成白底后任何主题下都是白底黑线（网页与 PDF
    共用本函数，落库的原始文件保持不变）。
    """
    import io

    try:
        from PIL import Image

        with Image.open(io.BytesIO(png)) as img:
            needs_flatten = img.mode in ("RGBA", "LA") or (
                img.mode == "P" and "transparency" in img.info
            )
            if not needs_flatten:
                return png
            rgba = img.convert("RGBA")
            white = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            white.alpha_composite(rgba)
            buf = io.BytesIO()
            white.convert("RGB").save(buf, format="PNG")
            return buf.getvalue()
    except Exception:
        logger.exception("签名图白底合成失败，返回原图")
        return png


def read_signature_image(image_key: str) -> bytes | None:
    try:
        pair = read_object("safety", image_key)
        if not pair:
            return None
        return _flatten_white_background(pair[0])
    except Exception:
        logger.exception("读取承诺签名图失败: %s", image_key)
        return None


async def latest_signature(
    db: AsyncSession, *, signer_open_id: str
) -> SafetyCommitmentSignature | None:
    """该签署人最近一次承诺签名（「用上次签名」数据源）。"""
    result = await db.execute(
        select(SafetyCommitmentSignature)
        .where(
            SafetyCommitmentSignature.is_deleted.is_(False),
            SafetyCommitmentSignature.signer_open_id == signer_open_id,
        )
        .order_by(SafetyCommitmentSignature.signed_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def reuse_or_none(db: AsyncSession, *, signer_open_id: str) -> str | None:
    row = await latest_signature(db, signer_open_id=signer_open_id)
    return row.image_key if row else None


async def get_by_date_and_signer(
    db: AsyncSession, report_date: date | str, signer_open_id: str
) -> SafetyCommitmentSignature | None:
    from app.modules.safety.service.safety_commitment import _as_date

    result = await db.execute(
        select(SafetyCommitmentSignature)
        .where(
            SafetyCommitmentSignature.is_deleted.is_(False),
            SafetyCommitmentSignature.report_date == _as_date(report_date),
            SafetyCommitmentSignature.signer_open_id == signer_open_id,
        )
        .limit(1)
    )
    return result.scalar_one_or_none()


async def list_by_date(
    db: AsyncSession, report_date: date | str
) -> list[SafetyCommitmentSignature]:
    """当日全部签署人签名（按签署时间排序）。"""
    from app.modules.safety.service.safety_commitment import _as_date

    result = await db.execute(
        select(SafetyCommitmentSignature)
        .where(
            SafetyCommitmentSignature.is_deleted.is_(False),
            SafetyCommitmentSignature.report_date == _as_date(report_date),
        )
        .order_by(SafetyCommitmentSignature.signed_at.asc())
    )
    return list(result.scalars().all())


async def save_signature(
    db: AsyncSession,
    *,
    report_date: date | str,
    signer_open_id: str,
    signer_name: str,
    image_key: str,
    reused: bool = False,
) -> SafetyCommitmentSignature:
    """签名落库（每日 × 每位签署人一条，重签覆盖 image_key/时间/reused）。"""
    from app.modules.safety.service.safety_commitment import _as_date

    row = await get_by_date_and_signer(db, report_date, signer_open_id)
    if row is None:
        row = SafetyCommitmentSignature(
            id=uuid_module.uuid4(),
            report_date=_as_date(report_date),
            signer_open_id=signer_open_id,
        )
        db.add(row)
    row.signer_name = signer_name or row.signer_name
    row.image_key = image_key
    row.reused = reused
    row.signed_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(row)
    return row


def resolve_signers(settings: SafetyFeishuAppSettings | None) -> list[dict[str, str]]:
    """从设置解析签署人列表（新 commitment_signers 优先，兼容旧单值列）。

    返回 [{role, name, open_id}]，按配置顺序；过滤无 open_id 的行。
    """
    if settings is None:
        return []
    signers = settings.commitment_signers
    if isinstance(signers, list) and signers:
        resolved: list[dict[str, str]] = []
        for idx, item in enumerate(signers):
            if not isinstance(item, dict):
                continue
            open_id = str(item.get("open_id") or "").strip()
            if not open_id:
                continue
            resolved.append(
                {
                    "role": str(item.get("role") or f"签署人{idx + 1}"),
                    "name": str(item.get("name") or "").strip(),
                    "open_id": open_id,
                }
            )
        if resolved:
            return resolved
    # 旧单值列兼容（未配新列表时）
    legacy = str(settings.commitment_signer_open_id or "").strip()
    if legacy:
        return [{"role": "主要负责人", "name": "", "open_id": legacy}]
    return []


def resolve_signing_signers(
    settings: SafetyFeishuAppSettings | None,
) -> list[dict[str, str]]:
    """需要手写签名的签署人：只有主要负责人（配置谁推谁）。

    包保三责任人仍全部在设置里配置、公示在公告里；签署卡只推给主要
    负责人，技术/操作负责人不推送、不签名。
    """
    signers = resolve_signers(settings)
    if not signers:
        return []
    return [
        next(
            (
                signer
                for signer in signers
                if _PERSON_ROLE_KEYWORDS["main"] in signer["role"]
            ),
            signers[0],
        )
    ]


# 包保三责任人：承诺公告公示槽位与角色关键字
_PERSON_KEYS = ("main", "tech", "ops")
_PERSON_ROLE_KEYWORDS = {
    "main": "主要负责人",
    "tech": "技术负责人",
    "ops": "操作负责人",
}


def _normalize_phone(phone: str) -> str:
    """公示电话：平台用户资料里的手机号带国家码（+8613xxxxxxxxx），
    公告按国内 11 位展示。"""
    text = phone.strip()
    if text.startswith("+86") and len(text) == 14 and text[3:].isdigit():
        return text[3:]
    return text


async def resolve_commitment_persons(
    db: AsyncSession,
) -> dict[str, dict[str, str]]:
    """包保三责任人公示信息 ``{main|tech|ops: {name, phone}}``。

    取自承诺签署人配置：先按角色关键字匹配，未按关键字命名的签署人按
    配置顺序补位；电话取配置里填写的 ``phone``，姓名/电话缺省回退平台
    用户资料（姓名 / 手机号）。
    """
    from app.modules.safety.service.commitment_notify import (
        get_commitment_settings,
    )
    from app.platform.identity.models import User

    settings = await get_commitment_settings(db)
    raw = settings.commitment_signers if settings is not None else None
    entries: list[dict[str, str]] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            open_id = str(item.get("open_id") or "").strip()
            if open_id:
                entries.append(
                    {
                        "role": str(item.get("role") or "").strip(),
                        "name": str(item.get("name") or "").strip(),
                        "phone": str(item.get("phone") or "").strip(),
                        "open_id": open_id,
                    }
                )
    if not entries:
        entries = [{**signer, "phone": ""} for signer in resolve_signers(settings)]

    slots: dict[str, dict[str, str]] = {key: {} for key in _PERSON_KEYS}
    for key in _PERSON_KEYS:
        matched = next(
            (
                entry
                for entry in entries
                if _PERSON_ROLE_KEYWORDS[key] in entry["role"]
            ),
            None,
        )
        if matched is not None:
            slots[key] = matched
            entries.remove(matched)
    for key in _PERSON_KEYS:
        if not slots[key] and entries:
            slots[key] = entries.pop(0)

    persons: dict[str, dict[str, str]] = {}
    for key in _PERSON_KEYS:
        entry = slots[key]
        name = entry.get("name", "")
        phone = entry.get("phone", "")
        open_id = entry.get("open_id", "")
        if open_id and not (name and phone):
            user = (
                await db.execute(
                    select(User).where(User.feishu_open_id == open_id)
                )
            ).scalar_one_or_none()
            if user is not None:
                name = name or str(getattr(user, "name", "") or "").strip()
                phone = phone or str(getattr(user, "mobile", "") or "").strip()
        persons[key] = {"name": name, "phone": _normalize_phone(phone)}
    return persons


async def signature_status(
    db: AsyncSession, report_date: date | str
) -> dict[str, Any]:
    """当日签署进度聚合：签署人（主要负责人）+ 签署状态 + 是否签完。"""
    from app.modules.safety.service.commitment_notify import (
        get_commitment_settings,
    )
    from app.modules.safety.service.safety_commitment import _as_date

    report_date = _as_date(report_date)
    settings = await get_commitment_settings(db)
    signers = resolve_signing_signers(settings)
    # 只公示、不签名的签署人（技术/操作负责人）按配置角色标注
    display_roles = {
        s["open_id"]: s["role"] for s in resolve_signers(settings)
    }
    signed_rows = {
        row.signer_open_id: row for row in await list_by_date(db, report_date)
    }
    items = []
    for s in signers:
        row = signed_rows.get(s["open_id"])
        items.append(
            {
                "role": s["role"],
                "name": s["name"] or (row.signer_name if row else ""),
                "open_id": s["open_id"],
                "signed": row is not None,
                "reused": row.reused if row else None,
                "signed_at": (
                    row.signed_at.isoformat() if row and row.signed_at else None
                ),
            }
        )
    # 已签但不是签署人的（只公示的负责人、名单调整前的历史签名）
    extra = [
        {
            "role": display_roles.get(oid, "（已调整出名单）"),
            "name": row.signer_name,
            "open_id": row.signer_open_id,
            "signed": True,
            "reused": row.reused,
            "signed_at": row.signed_at.isoformat() if row.signed_at else None,
        }
        for oid, row in signed_rows.items()
        if oid not in {s["open_id"] for s in signers}
    ]
    all_signed = bool(signers) and all(item["signed"] for item in items)
    return {
        "report_date": report_date.isoformat(),
        "signers": items,
        "extra_signatures": extra,
        "signed_count": sum(1 for item in items if item["signed"]),
        "total": len(items),
        "all_signed": all_signed,
    }


def render_sign_page(
    *, report_date: str, signer_name: str, token: str, post_url: str
) -> str:
    """免登手写板自包含页（承诺签署专用标题；交互同作业票签名板）。"""
    title = "企业安全承诺签署"
    sub = f"{report_date} · 签署人：{signer_name}（请用手指在白板上写名字）"
    return _SIGN_PAGE_TEMPLATE.format(
        title=title,
        sub=sub,
        token_json=json.dumps(token, ensure_ascii=False),
        post_url_json=json.dumps(post_url, ensure_ascii=False),
    )


_SIGN_PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1,
 maximum-scale=1, user-scalable=no">
<title>企业安全承诺签署</title>
<style>
  body {{ font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
        margin: 0; background: #f5f6f8; color: #222; }}
  .wrap {{ max-width: 720px; margin: 0 auto; padding: 16px; }}
  h2 {{ font-size: 18px; margin: 8px 0 4px; }}
  .sub {{ color: #888; font-size: 13px; margin-bottom: 12px; }}
  .pad {{ background: #fff; border: 1px solid #ddd; border-radius: 12px;
        touch-action: none; width: 100%; height: 260px; display: block; }}
  .row {{ display: flex; gap: 10px; margin-top: 12px; }}
  button {{ flex: 1; padding: 12px; font-size: 16px; border: 0;
          border-radius: 10px; }}
  .clear {{ background: #eee; color: #444; }}
  .ok {{ background: #2f7ef7; color: #fff; }}
  .tip {{ margin-top: 12px; font-size: 14px; min-height: 20px; }}
  .tip.ok {{ color: #2aa05a; }}
  .tip.err {{ color: #e5544b; }}
</style>
</head>
<body>
<div class="wrap">
  <h2>{title}</h2>
  <div class="sub">{sub}</div>
  <canvas id="pad" class="pad"></canvas>
  <div class="row">
    <button class="clear" id="clear">清除重写</button>
    <button class="ok" id="ok">确认签名</button>
  </div>
  <div class="tip" id="tip">请用手指在白板上写名字</div>
</div>
<script>
const POST_URL = {post_url_json};
const TOKEN = {token_json};
const canvas = document.getElementById("pad");
const tip = document.getElementById("tip");
const ctx = canvas.getContext("2d");
let dirty = false;

function resize() {{
  const data = dirty ? canvas.toDataURL("image/png") : null;
  canvas.width = canvas.clientWidth * window.devicePixelRatio;
  canvas.height = 260 * window.devicePixelRatio;
  ctx.scale(window.devicePixelRatio, window.devicePixelRatio);
  ctx.lineWidth = 3; ctx.lineCap = "round"; ctx.lineJoin = "round";
  ctx.strokeStyle = "#1a1a1a";
  if (data) {{
    const img = new Image();
    img.onload = () => ctx.drawImage(img, 0, 0, canvas.clientWidth, 260);
    img.src = data;
  }}
}}
window.addEventListener("resize", resize);
resize();

function pos(e) {{
  const rect = canvas.getBoundingClientRect();
  return [e.clientX - rect.left, e.clientY - rect.top];
}}
canvas.addEventListener("pointerdown", (e) => {{
  canvas.setPointerCapture(e.pointerId);
  const [x, y] = pos(e);
  ctx.beginPath(); ctx.moveTo(x, y);
  dirty = true;
}});
canvas.addEventListener("pointermove", (e) => {{
  if (!dirty || e.buttons === 0) return;
  const [x, y] = pos(e);
  ctx.lineTo(x, y); ctx.stroke();
}});
window.addEventListener("pointerup", () => {{ if (dirty) ctx.stroke(); }});

document.getElementById("clear").addEventListener("click", () => {{
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  dirty = false;
  tip.className = "tip"; tip.textContent = "已清空，请重新书写";
}});

document.getElementById("ok").addEventListener("click", async () => {{
  if (!dirty) {{ tip.className = "tip err"; tip.textContent = "请先手写签名"; return; }}
  tip.className = "tip"; tip.textContent = "正在提交签名…";
  try {{
    const resp = await fetch(POST_URL, {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{ token: TOKEN, image: canvas.toDataURL("image/png") }}),
    }});
    const json = await resp.json().catch(() => null);
    if (resp.ok && json && json.code === 200) {{
      tip.className = "tip ok";
      tip.textContent = "签名成功 ✔ 承诺公告已生效，请关闭本页";
      document.getElementById("ok").disabled = true;
    }} else {{
      tip.className = "tip err";
      tip.textContent = (json && json.message) || "签名提交失败，请重试";
    }}
  }} catch (err) {{
    tip.className = "tip err"; tip.textContent = "网络异常，请重试";
  }}
}});
</script>
</body>
</html>
"""
