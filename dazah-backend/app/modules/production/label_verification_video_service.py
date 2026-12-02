"""Analyze production label videos through the shared LLM client."""

import asyncio
import base64
import logging
from datetime import date
from math import isfinite
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, Field, ValidationError, field_validator

from app.core.exceptions import AppException
from app.core.llm import llm_client
from app.core.llm.exceptions import (
    LLMConfigError,
    LLMOutputError,
    LLMProviderError,
    LLMRateLimitError,
)

logger = logging.getLogger(__name__)

_COMPARE_FRAME_RATES = (1.0, 0.5, 0.3)
_MAX_FRAME_BYTES = 2 * 1024 * 1024

_Weight = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]
_Confidence = Annotated[float, Field(strict=True, ge=0, le=100)]
_Notes = Annotated[str, Field(strict=True, max_length=2000)]
_BarrelNumber = Annotated[str, Field(strict=True, min_length=1, max_length=32)]
_LabelDate = Annotated[str, Field(strict=True, pattern=r"^\d{4}-\d{2}-\d{2}$")]


class _LabelFields(BaseModel):
    batch_number: str | None = Field(None, strict=True, min_length=1, max_length=32)
    product_name: str | None = Field(None, strict=True, min_length=1, max_length=128)
    production_date: _LabelDate | None = None
    expiry_date: _LabelDate | None = None
    total_barrels: int | None = Field(None, strict=True, ge=1)
    standard_barrels: int | None = Field(None, strict=True, ge=0)
    remainder_barrel: int | None = Field(None, strict=True, ge=0, le=1)
    standard_weight: _Weight | None = None
    remainder_weight: _Weight | None = None
    total_weight: _Weight | None = None
    barrels_seen: list[_BarrelNumber] = Field(default_factory=list, max_length=1000)

    @field_validator("production_date", "expiry_date")
    @classmethod
    def validate_label_date(cls, value: str | None) -> str | None:
        if value is not None:
            date.fromisoformat(value)
        return value


class _Recognition(_LabelFields):
    confidence: _Confidence
    notes: _Notes | None = None


class _Checks(BaseModel):
    check_batch_number: bool | None = Field(None, strict=True)
    check_production_date: bool | None = Field(None, strict=True)
    check_expiry_date: bool | None = Field(None, strict=True)
    check_standard_barrels: bool | None = Field(None, strict=True)
    check_remainder_barrel: bool | None = Field(None, strict=True)
    check_total_weight: bool | None = Field(None, strict=True)
    check_all_barrels_identified: bool | None = Field(None, strict=True)


class _Comparison(_Checks):
    ai_data: _LabelFields
    confidence: _Confidence
    detail_reasons: dict[str, _Notes] = Field(default_factory=dict, max_length=7)
    notes: _Notes | None = None


class LabelVerificationVideoService:
    """从标签复核视频抽帧并生成辅助识别或对比结果。"""

    @staticmethod
    def _get_cv2() -> Any:
        """Load the video decoder only when video analysis is used."""
        try:
            import cv2
        except ImportError as exc:
            raise AppException(503, "视频分析组件不可用") from exc
        return cv2

    def extract_frames(self, video_path: str, fps: float, max_frames: int) -> list[str]:
        """Return sampled JPEG data URLs with a limit on each encoded frame."""
        if not Path(video_path).is_file():
            raise AppException(404, "视频文件不存在")

        cv2 = self._get_cv2()
        capture = None
        frames: list[str] = []
        try:
            capture = cv2.VideoCapture(video_path)
            if not capture.isOpened():
                raise AppException(400, "无法打开视频文件")
            video_fps = capture.get(cv2.CAP_PROP_FPS)
            interval = max(1, int(video_fps / fps)) if isfinite(video_fps) else 1
            frame_index = 0
            while len(frames) < max_frames:
                ok, frame = capture.read()
                if not ok:
                    break
                if frame_index % interval == 0:
                    encoded, buffer = cv2.imencode(
                        ".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 75]
                    )
                    if encoded and 0 < len(buffer) <= _MAX_FRAME_BYTES:
                        data = base64.b64encode(buffer).decode("ascii")
                        frames.append(f"data:image/jpeg;base64,{data}")
                frame_index += 1
        except cv2.error:
            raise AppException(400, "无法从视频中提取帧") from None
        finally:
            if capture is not None:
                capture.release()

        if not frames:
            raise AppException(400, "无法从视频中提取帧")
        return frames

    async def _vision_result(self, prompt: str, frames: list[str]) -> dict[str, Any]:
        try:
            return await llm_client.chat_vision_json(
                prompt, frames, expected_keys=["confidence"]
            )
        except LLMConfigError:
            raise AppException(503, "标签复核 AI 未配置或不可用") from None
        except LLMRateLimitError:
            raise AppException(429, "标签复核 AI 请求过多，请稍后重试") from None
        except LLMOutputError:
            raise AppException(502, "标签复核 AI 返回格式无效") from None
        except LLMProviderError as exc:
            if exc.status_code == 504:
                raise AppException(504, "标签复核 AI 请求超时") from None
            raise AppException(502, "标签复核 AI 请求失败") from None

    async def analyze_video(self, video_path: str, fps: float) -> dict[str, Any]:
        frames = await asyncio.to_thread(self.extract_frames, video_path, fps, 20)
        images = [frames[0], frames[-1]] if len(frames) > 1 else frames
        result = await self._vision_result(self._build_recognition_prompt(), images)
        try:
            recognition = _Recognition.model_validate(result)
        except ValidationError:
            raise AppException(502, "标签复核 AI 返回格式无效") from None
        return {
            "frames_extracted": len(frames),
            "fps_used": fps,
            "ai_result": recognition.model_dump(),
        }

    def _build_recognition_prompt(self) -> str:
        """构建 AI 视觉识别的提示词"""
        return """
你是一个药品生产标签核验专家。请仔细分析这些视频帧截图，识别标签上的所有信息。

这些帧来自同一段视频，展示的是同一批产品的标签和桶。请综合所有帧的信息，尽量完整地识别以下内容。

请以 JSON 格式返回识别结果：
{
  "batch_number": "批号",
  "product_name": "产品名称",
  "production_date": "生产日期，格式 YYYY-MM-DD",
  "expiry_date": "有效期至，格式 YYYY-MM-DD",
  "total_barrels": "总桶数（数字，如果无法确定填 null）",
  "standard_barrels": "整桶数（数字，如果无法确定填 null）",
  "remainder_barrel": "是否有零头桶（0 或 1，无法确定填 null）",
  "standard_weight": "整桶重量合计（数字 kg，无法确定填 null）",
  "remainder_weight": "零头重量（数字 kg，无法确定填 null）",
  "total_weight": "总重量（数字 kg，无法确定填 null）",
  "barrels_seen": "识别到的桶号列表（如 ['1', '2', '3']，无法识别填 []）",
  "confidence": "整体识别置信度（0-100）",
  "notes": "识别过程中的备注，如哪些信息不清晰、哪些帧有遮挡等"
}

注意事项：
1. 按标签所示填写批号
2. 日期格式可能是 YYYY-MM-DD、YYYY年MM月DD日 等，请统一转为 YYYY-MM-DD
3. 重量单位可能是 kg，请注意换算
4. 如果某个信息在多帧中都能看到，以清晰度最高的那帧为准
5. 如果某些信息完全无法识别，请设为 null，不要猜测
6. barrels_seen 列出你在视频中实际看到的所有桶的编号"""

    def _build_detailed_prompt(self, form_data: dict[str, Any]) -> str:
        """构建带表单数据的详细对比提示词"""
        return f"""
你是一个药品生产标签核验专家。请仔细分析这些视频帧截图，将标签上的信息与以下表单数据进行逐项对比。

表单数据：
- 批号：{form_data.get("batch_number", "未填写")}
- 产品名称：{form_data.get("product_name", "未填写")}
- 生产日期：{form_data.get("production_date", "未填写")}
- 有效期至：{form_data.get("expiry_date", "未填写")}
- 总桶数：{form_data.get("total_barrels", "未填写")}
- 整桶数：{form_data.get("standard_barrels", "未填写")}
- 零头桶数：{form_data.get("remainder_barrel", "未填写")}
- 整桶重量：{form_data.get("standard_weight", "未填写")} kg
- 零头重量：{form_data.get("remainder_weight", "未填写")} kg
- 总重量：{form_data.get("total_weight", "未填写")} kg

请对以下 7 项逐一判断（true=一致，false=已确认不一致，null=无法确认）：

1. check_batch_number: 视频中标签上的批号是否与表单批号一致
2. check_production_date: 视频中每桶的生产日期是否与表单一致
3. check_expiry_date: 视频中每桶的有效期至是否与表单一致
4. check_standard_barrels: 视频中整桶的数量、桶号、重量是否与表单一致
5. check_remainder_barrel: 视频中零头的数量、桶号、重量是否与表单一致
6. check_total_weight: 视频中的总重量是否与表单一致（允许 ±0.5kg 误差）
7. check_all_barrels_identified: 视频中是否能看到表单中列出的每一桶

同时请返回识别到的实际数据，无法识别的字段填 null，桶号列表填 []。日期用 YYYY-MM-DD。

请以 JSON 格式返回：
{{
  "check_batch_number": true/false/null,
  "check_production_date": true/false/null,
  "check_expiry_date": true/false/null,
  "check_standard_barrels": true/false/null,
  "check_remainder_barrel": true/false/null,
  "check_total_weight": true/false/null,
  "check_all_barrels_identified": true/false/null,
  "ai_batch_number": "AI识别到的批号",
  "ai_product_name": "AI识别到的产品名称",
  "ai_production_date": "AI识别到的生产日期",
  "ai_expiry_date": "AI识别到的有效期至",
  "ai_total_barrels": "AI识别到的总桶数（数字或null）",
  "ai_standard_barrels": "AI识别到的整桶数（数字或null）",
  "ai_remainder_barrel": "AI识别到的零头桶数（数字或null）",
  "ai_standard_weight": "AI识别到的整桶重量（数字或null）",
  "ai_remainder_weight": "AI识别到的零头重量（数字或null）",
  "ai_total_weight": "AI识别到的总重量（数字或null）",
  "ai_barrels_seen": ["识别到的桶号列表"],
  "confidence": 整体置信度(0-100),
  "detail_reasons": {{
    "check_batch_number": "判断理由",
    "check_production_date": "判断理由",
    "check_expiry_date": "判断理由",
    "check_standard_barrels": "判断理由",
    "check_remainder_barrel": "判断理由",
    "check_total_weight": "判断理由",
    "check_all_barrels_identified": "判断理由"
  }},
  "notes": "其他备注"
}}"""

    async def analyze_and_compare(
        self, video_path: str, form_data: dict[str, Any]
    ) -> dict[str, Any]:
        prompt = self._build_detailed_prompt(form_data)
        for retry_count, fps in enumerate(_COMPARE_FRAME_RATES):
            frames = await asyncio.to_thread(self.extract_frames, video_path, fps, 25)
            selected_frames = self._select_key_frames(frames)
            raw = await self._vision_result(prompt, selected_frames)
            observations = {
                name: raw[f"ai_{name}"]
                for name in _LabelFields.model_fields
                if f"ai_{name}" in raw
            }
            try:
                result = _Comparison.model_validate({**raw, "ai_data": observations})
            except ValidationError:
                raise AppException(502, "标签复核 AI 返回格式无效") from None

            checks = result.model_dump(include=set(_Checks.model_fields))
            complete = result.confidence >= 50 and None not in checks.values()
            logger.info(
                "标签视频对比，完成=%s，发送帧数=%s，FPS=%s，重试次数=%s",
                complete,
                len(selected_frames),
                fps,
                retry_count,
            )
            if complete:
                break

        return self._format_comparison_result(
            result, checks, complete, len(selected_frames), fps, retry_count
        )

    @staticmethod
    def _select_key_frames(frames: list[str]) -> list[str]:
        """Keep at most twelve evenly spaced frames, including both endpoints."""
        max_count = 12
        if len(frames) <= max_count:
            return frames
        last = len(frames) - 1
        return [frames[index * last // (max_count - 1)] for index in range(max_count)]

    @staticmethod
    def _format_comparison_result(
        result: _Comparison,
        judgments: dict[str, bool | None],
        complete: bool,
        frames_count: int,
        fps_used: float,
        retry_count: int,
    ) -> dict[str, Any]:
        checks = {name: value is True for name, value in judgments.items()}
        all_pass = complete and all(checks.values())
        checks["check_exception_handled"] = all_pass
        if not complete:
            summary = "识别不完整，请人工复核"
        elif all_pass:
            summary = "✅✅✅ 全部一致"
        else:
            failed = sum(not value for value in checks.values())
            summary = f"❌ {failed} 项不一致"
        return {
            "checks": checks,
            "ai_data": result.ai_data.model_dump(),
            "confidence": result.confidence,
            "frames_count": frames_count,
            "fps_used": fps_used,
            "retry_count": retry_count,
            "reasons": {
                name: reason
                for name, reason in result.detail_reasons.items()
                if name in judgments
            },
            "notes": result.notes or "",
            "result_status": "全部一致" if all_pass else "存在差异",
            "result_summary": summary,
        }
