"""Exercise both public video entry points without a database or LLM provider."""

import base64
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response

from app.core.llm.exceptions import (
    LLMConfigError,
    LLMOutputError,
    LLMProviderError,
    LLMRateLimitError,
)
from app.modules.production import label_verification_api as api
from app.modules.production import label_verification_video_service as video

pytestmark = pytest.mark.anyio

_API_PREFIX = "/api/v1/production/label-verifications"
_FILE_KEY = "label-verification/sample.mp4"
_CHECKS = {
    "check_batch_number": True,
    "check_production_date": True,
    "check_expiry_date": True,
    "check_standard_barrels": True,
    "check_remainder_barrel": True,
    "check_total_weight": True,
    "check_all_barrels_identified": True,
}


@pytest.fixture
async def client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncClient]:
    monkeypatch.setattr(
        api, "get_settings", lambda: SimpleNamespace(UPLOAD_DIR=str(tmp_path))
    )
    file = tmp_path / _FILE_KEY
    file.parent.mkdir()
    file.write_bytes(b"test video")
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1/production")
    app.dependency_overrides[api.get_label_verification_service] = object
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c


@pytest.fixture
def frames(monkeypatch: pytest.MonkeyPatch) -> tuple[Mock, list[str]]:
    frames = [f"data:image/jpeg;base64,frame{index}" for index in range(20)]
    extract = Mock(return_value=frames)
    monkeypatch.setattr(video.LabelVerificationVideoService, "extract_frames", extract)
    return extract, frames


@pytest.fixture
def vision(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    vision = AsyncMock()
    monkeypatch.setattr(video, "llm_client", SimpleNamespace(chat_vision_json=vision))
    return vision


async def _request(client: AsyncClient, action: str, key: str = _FILE_KEY) -> Response:
    if action == "analyze-video":
        return await client.post(f"{_API_PREFIX}/{action}", params={"file_key": key})
    return await client.post(
        f"{_API_PREFIX}/{action}", json={"video_file_key": key, "batch_number": "DEMO"}
    )


@pytest.mark.parametrize("action", ["analyze-video", "auto-compare"])
async def test_both_routes_share_label_video_namespace(
    client: AsyncClient,
    tmp_path: Path,
    action: str,
    frames: tuple[Mock, list[str]],
    vision: AsyncMock,
) -> None:
    unrelated = tmp_path / "other-module" / "sample.mp4"
    unrelated.parent.mkdir()
    unrelated.write_bytes(b"other test video")
    for key, status in (("other-module/sample.mp4", 400), ("missing.mp4", 404)):
        response = await _request(client, action, key)
        assert response.status_code == status
    frames[0].assert_not_called()
    vision.assert_not_called()


async def test_analyze_returns_validated_label_fields(
    client: AsyncClient, frames: tuple[Mock, list[str]], vision: AsyncMock
) -> None:
    vision.return_value = {
        "confidence": 91,
        "batch_number": "DEMO",
        "production_date": "2026-01-31",
        "unrecognized_key": "omitted from response",
    }
    response = await _request(client, "analyze-video", "sample.mp4")
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["frames_extracted"] == len(frames[1])
    assert data["fps_used"] == 1.0
    assert data["ai_result"]["batch_number"] == "DEMO"
    assert data["ai_result"]["production_date"] == "2026-01-31"
    assert "unrecognized_key" not in data["ai_result"]
    assert vision.await_args.args[1] == [frames[1][0], frames[1][-1]]
    assert vision.await_args.kwargs == {"expected_keys": ["confidence"]}


async def test_analyze_decodes_uploaded_mp4(
    client: AsyncClient, tmp_path: Path, vision: AsyncMock
) -> None:
    import cv2
    import numpy as np

    writer = cv2.VideoWriter(
        str(tmp_path / _FILE_KEY), cv2.VideoWriter_fourcc(*"mp4v"), 4.0, (32, 32)
    )
    try:
        assert writer.isOpened()
        for brightness in range(0, 256, 32):
            writer.write(np.full((32, 32, 3), brightness, dtype=np.uint8))
    finally:
        writer.release()

    vision.return_value = {"confidence": 90}
    response = await _request(client, "analyze-video")
    assert response.status_code == 200
    assert response.json()["data"]["frames_extracted"] == 2
    images = vision.await_args.args[1]
    assert len(images) == 2
    for image in images:
        media_type, data = image.split(",", 1)
        assert media_type == "data:image/jpeg;base64"
        jpeg = base64.b64decode(data, validate=True)
        assert cv2.imdecode(
            np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR
        ).shape == (32, 32, 3)


@pytest.mark.parametrize("check_passed", [True, False])
async def test_auto_compare_retries_only_until_judgments_are_complete(
    client: AsyncClient,
    frames: tuple[Mock, list[str]],
    vision: AsyncMock,
    check_passed: bool,
) -> None:
    vision.side_effect = [
        {"confidence": 25},
        {
            **_CHECKS,
            "confidence": 85,
            "ai_batch_number": "DEMO",
            "ai_barrels_seen": ["1"],
            "check_batch_number": check_passed,
            "detail_reasons": {"check_batch_number": "示例"},
        },
    ]
    response = await _request(client, "auto-compare")
    assert response.status_code == 200
    data = response.json()["data"]
    assert [call.args[1] for call in frames[0].call_args_list] == [1.0, 0.5]
    assert vision.await_count == 2
    images = vision.await_args.args[1]
    assert len(images) == data["frames_count"] == 12
    assert (images[0], images[-1]) == (frames[1][0], frames[1][-1])
    assert data["fps_used"] == 0.5
    assert data["retry_count"] == 1
    assert data["ai_data"]["batch_number"] == "DEMO"
    assert data["ai_data"]["barrels_seen"] == ["1"]
    assert data["checks"] == {
        **_CHECKS,
        "check_batch_number": check_passed,
        "check_exception_handled": check_passed,
    }
    assert data["reasons"] == {"check_batch_number": "示例"}
    assert data["result_status"] == ("全部一致" if check_passed else "存在差异")


@pytest.mark.parametrize("missing_check", [True, False])
async def test_incomplete_comparison_has_finite_budget_and_flags_manual_review(
    client: AsyncClient,
    frames: tuple[Mock, list[str]],
    vision: AsyncMock,
    missing_check: bool,
) -> None:
    results = {**_CHECKS, "confidence": 25}
    if missing_check:
        results = {**results, "confidence": 90, "check_batch_number": None}
    vision.side_effect = [results] * 3
    response = await _request(client, "auto-compare")
    assert response.status_code == 200
    data = response.json()["data"]
    assert [call.args[1] for call in frames[0].call_args_list] == [1.0, 0.5, 0.3]
    assert vision.await_count == 3
    assert data["retry_count"] == 2
    assert data["fps_used"] == 0.3
    assert data["checks"]["check_batch_number"] == (not missing_check)
    assert data["checks"]["check_exception_handled"] is False
    assert data["result_status"] == "存在差异"
    assert data["result_summary"] == "识别不完整，请人工复核"


@pytest.mark.parametrize(
    ("action", "result"),
    [
        ("analyze-video", {"confidence": 101}),
        ("analyze-video", {"confidence": 90, "production_date": "2026-02-30"}),
        ("auto-compare", {"confidence": 90, "check_batch_number": "unchecked"}),
        ("auto-compare", {"confidence": 90, "ai_total_weight": "32"}),
    ],
)
async def test_invalid_structured_result_is_rejected(
    client: AsyncClient,
    frames: tuple[Mock, list[str]],
    vision: AsyncMock,
    action: str,
    result: dict[str, Any],
) -> None:
    vision.return_value = result
    response = await _request(client, action)
    assert response.status_code == 502
    assert response.json() == {"detail": "标签复核 AI 返回格式无效"}
    assert vision.await_count == 1


@pytest.mark.parametrize("action", ["analyze-video", "auto-compare"])
@pytest.mark.parametrize(
    ("exception", "status"),
    [
        (LLMConfigError("internal detail"), 503),
        (LLMRateLimitError("internal detail", 429, "model body"), 429),
        (LLMOutputError("internal detail", "model body"), 502),
        (LLMProviderError("internal detail", 504, "model body"), 504),
        (LLMProviderError("internal detail", 500, "model body"), 502),
    ],
)
async def test_llm_errors_end_processing_and_keep_internal_details_private(
    client: AsyncClient,
    frames: tuple[Mock, list[str]],
    vision: AsyncMock,
    action: str,
    exception: Exception,
    status: int,
) -> None:
    vision.side_effect = exception
    response = await _request(client, action)
    assert response.status_code == status
    assert "internal detail" not in response.text
    assert "model body" not in response.text
    assert vision.await_count == 1


async def test_frame_limits_reject_failed_or_oversized_images_and_release_decoder(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, vision: AsyncMock
) -> None:
    capture = MagicMock()
    capture.isOpened.return_value = True
    capture.get.return_value = 1.0
    capture.read.side_effect = [(True, "frame"), (True, "frame"), (False, None)]
    cv2 = SimpleNamespace(
        VideoCapture=Mock(return_value=capture),
        CAP_PROP_FPS=1,
        IMWRITE_JPEG_QUALITY=2,
        imencode=Mock(side_effect=[(False, None), (True, b"123")]),
    )
    monkeypatch.setattr(video.LabelVerificationVideoService, "_get_cv2", lambda _: cv2)
    monkeypatch.setattr(video, "_MAX_FRAME_BYTES", 2)
    response = await _request(client, "analyze-video")
    assert response.status_code == 400
    assert response.json() == {"detail": "无法从视频中提取帧"}
    assert cv2.imencode.call_count == 2
    capture.release.assert_called_once_with()
    vision.assert_not_called()
