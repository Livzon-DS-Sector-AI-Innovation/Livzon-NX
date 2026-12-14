import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production import ipc_photo_feishu as feishu
from app.modules.production import ipc_photo_service
from app.modules.production.fa_stage_access import FA_FERMENTATION_PAGE
from app.platform.identity.models import User
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.integrations.feishu.im import FeishuBotInfoResult
from tests.modules.production.test_ipc_photo_api import _photo


def _event(command: str, sequence: int) -> dict[str, Any]:
    return {
        "sender": {
            "sender_type": "user",
            "sender_id": {"union_id": "feishu-fixture-union"},
        },
        "message": {
            "message_id": f"om_command_{sequence}",
            "parent_id": "om_test_attachment",
            "chat_type": "group",
            "chat_id": "oc_test",
            "message_type": "text",
            "mentions": [{"id": {"open_id": "ou_bot"}, "key": "@_user_1"}],
            "content": json.dumps({"text": f"@_user_1 {command}"}),
        },
    }


async def test_feishu_upload_reply_version_and_group_boundaries(
    db_session: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    actor = User(
        id=uuid4(),
        name="台账飞书验收",
        role="user",
        auth_source="local",
        feishu_union_id="feishu-fixture-union",
        status="active",
    )
    db_session.add(actor)
    await db_session.flush()

    @asynccontextmanager
    async def session() -> AsyncIterator[AsyncSession]:
        yield db_session

    grants = AsyncMock(return_value=[])
    monkeypatch.setattr(PagePermissionService, "effective_grants", grants)
    monkeypatch.setattr(feishu, "async_session_factory", session)
    monkeypatch.setattr(
        ipc_photo_service, "photo_path", lambda photo_id: tmp_path / photo_id.hex
    )
    monkeypatch.setattr(
        feishu.FeishuAuth, "get_token", AsyncMock(return_value="fixture")
    )
    monkeypatch.setattr(
        feishu,
        "get_feishu_bot_info",
        AsyncMock(return_value=FeishuBotInfoResult(ok=True, open_id="ou_bot")),
    )
    fetch = AsyncMock(
        return_value={
            "items": [
                {
                    "message_id": "om_test_attachment",
                    "chat_id": "oc_test",
                    "msg_type": "image",
                    "body": {"content": '{"image_key":"img_fixture"}'},
                }
            ]
        },
    )
    monkeypatch.setattr(feishu.FeishuClient, "request", fetch)
    first = _photo("white")["file"][1]
    second = _photo("gray")["file"][1]
    third = _photo("black")["file"][1]
    download = AsyncMock(side_effect=[first, first, second, third])
    monkeypatch.setattr(feishu, "get_feishu_message_resource", download)
    reply = AsyncMock()
    monkeypatch.setattr(feishu, "reply_feishu_message", reply)
    commit = AsyncMock(side_effect=db_session.flush)
    monkeypatch.setattr(db_session, "commit", commit)
    intake = feishu.IpcPhotoFeishuIntake("fixture", "fixture", "oc_test")
    batch_no = f"TEST-{uuid4().hex}"

    async def submit(event: dict[str, Any]) -> None:
        intake.enqueue(event)
        await asyncio.gather(*intake._tasks.values())

    command = f"FA {batch_no} 新建"
    wrong_group = _event(command, 1)
    wrong_group["message"]["chat_id"] = "oc_other"
    await submit(wrong_group)
    colleague = _event(command, 2)
    colleague["message"]["mentions"][0]["id"]["open_id"] = "ou_colleague"
    await submit(colleague)
    reply.assert_not_called()

    await submit(_event(command, 3))
    assert "台账操作权限" in reply.call_args.kwargs["content"]
    download.assert_not_called()
    grants.return_value = [
        type(
            "Grant",
            (),
            {
                "page_key": feishu._PAGE,
                "permissions": ("operate",),
                "visible_sections": ["FA", "FL"],
            },
        )()
    ]
    await submit(_event(f"MC {batch_no} 新建", 11))
    assert "台账操作权限" in reply.call_args.kwargs["content"]
    download.assert_not_called()
    await submit(_event(f"FA {batch_no} 无效操作", 4))
    assert "更新第1页" in reply.call_args.kwargs["content"]
    missing = _event(command, 5)
    missing["message"].pop("parent_id")
    await submit(missing)
    assert "请先发照片" in reply.call_args.kwargs["content"]
    assert fetch.await_count == 0

    await submit(_event(command, 15))
    assert "发酵操作权限" in reply.call_args.kwargs["content"]
    download.assert_not_called()
    grants.return_value.append(
        SimpleNamespace(page_key=FA_FERMENTATION_PAGE, permissions=("operate",))
    )
    await submit(_event(command, 6))
    receipt = reply.call_args.kwargs
    assert "第1页 · 第1版" in receipt["content"]
    await submit(_event(command, 6))
    assert receipt == reply.call_args.kwargs
    update = _event(f"FA {batch_no} 更新第1页", 7)
    update["message"]["content"] = json.dumps(
        {"text": f"FA {batch_no} 更新第1页@_user_1"}
    )
    await submit(update)
    assert "第1页 · 第2版" in reply.call_args.kwargs["content"]
    response = fetch.return_value["items"][0]
    response["msg_type"] = "file"
    response["body"] = {"content": '{"file_key":"file_fixture","file_name":"原图.jpg"}'}
    await submit(_event(f"FA {batch_no} 新增一页 发酵", 8))
    assert "第2页 · 第1版" in reply.call_args.kwargs["content"]
    assert download.call_args.kwargs["resource_type"] == "file"
    assert commit.await_count == 4
    service = ipc_photo_service.IpcPhotoService(
        db_session, allowed_products=frozenset({"FA", "FL"})
    )
    batch = await service.batch_id_by_number("FA", batch_no)
    detail = await service.detail(batch)
    assert [(p.sheet_number, p.version, p.stage) for p in detail.latest_photos] == [
        (1, 2, "both"),
        (2, 1, "fermentation"),
    ]
    history, total = await service.history(batch, 1, 1, 20)
    assert total == 2
    assert ipc_photo_service.photo_path(history[1].id).read_bytes() == first

    await service.finalize(batch, actor.id)
    download.side_effect = None
    download.return_value = _photo("red")["file"][1]
    await submit(_event(f"FA {batch_no} 更新第1页", 9))
    assert "已归档" in reply.call_args.kwargs["content"]
    assert commit.await_count == 4

    inline_no = f"TEST-POST-{uuid4().hex}"
    inline = _event("", 10)
    inline["message"].update(
        message_type="post",
        mentions=[],
        content=json.dumps(
            {
                "content": [
                    [{"tag": "img", "image_key": "img_inline"}],
                    [
                        {"tag": "text", "text": f"FL {inline_no} 新建"},
                        {"tag": "at", "user_id": "ou_bot"},
                    ],
                ]
            }
        ),
    )
    inline["message"].pop("parent_id")
    await submit(inline)
    assert "第1页 · 第1版" in reply.call_args.kwargs["content"]
    assert download.call_args.kwargs["message_id"] == "om_command_10"
    assert download.call_args.kwargs["resource_key"] == "img_inline"
    assert await service.batch_id_by_number("FL", inline_no)
    await intake.close()
