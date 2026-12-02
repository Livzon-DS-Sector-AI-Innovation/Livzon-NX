"""Registration API 公共辅助：认证校验等跨路由复用逻辑。"""

import uuid
from os import stat_result
from pathlib import Path
from typing import Any, Self

from fastapi.responses import FileResponse
from starlette.types import Receive, Scope, Send

from app.core.deps import CurrentUser
from app.core.exceptions import AppException
from app.modules.registration.schemas.authorization import GeneratedDocumentUnavailable
from app.modules.registration.service.document_files import DocumentDownload
from app.modules.registration.service.export_files import cleanup_export_directory


def require_user(current_user: CurrentUser) -> uuid.UUID:
    """要求当前请求已登录，返回用户 ID（后端规范：所有业务 API 默认需要登录）。"""
    if not current_user:
        raise AppException(message="需要登录才能执行此操作", status_code=401)
    return current_user.id


XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOC_MEDIA_TYPE = "application/msword"
DOCX_MEDIA_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)


def generated_document_responses(*media_types: str) -> dict[int | str, dict[str, Any]]:
    binary = {"schema": {"type": "string", "format": "binary"}}
    content = dict.fromkeys(media_types, binary)
    return {
        200: {"description": "生成文档", "content": content},
        206: {
            "description": "生成文档的字节范围，If-Range 必须与内容 ETag 匹配",
            "content": {**content, "multipart/byteranges": binary},
        },
        404: {"description": "文档记录或生成文件不存在"},
        416: {"description": "请求的字节范围超出文件大小"},
        503: {
            "model": GeneratedDocumentUnavailable,
            "description": "生成文件暂不可读或在下载前发生变化",
        },
    }


class TemporaryExportResponse(FileResponse):
    @classmethod
    def from_document(cls, artifact: DocumentDownload, *, media_type: str) -> Self:
        return cls(
            path=artifact.file_path,
            filename=artifact.filename,
            media_type=media_type,
            source_metadata=artifact.source_copy.metadata,
            content_sha256=artifact.source_copy.content_sha256,
        )

    def __init__(
        self,
        path: Path,
        filename: str,
        *,
        media_type: str,
        source_metadata: stat_result | None = None,
        content_sha256: str | None = None,
    ) -> None:
        self.export_directory = path.parent
        self._content_etag = f'"{content_sha256}"' if content_sha256 else None
        headers = {"etag": self._content_etag} if self._content_etag else None
        super().__init__(
            path=path,
            filename=filename,
            media_type=media_type,
            stat_result=source_metadata,
            headers=headers,
        )

    def _should_use_range(self, http_if_range: str) -> bool:
        if self._content_etag is not None:
            # Files can change without a distinct HTTP Last-Modified timestamp.
            return http_if_range == self._content_etag
        return super()._should_use_range(http_if_range)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        extensions = scope.get("extensions", {})
        if "http.response.pathsend" in extensions:
            # Complete the file read before removing the temporary directory.
            scope = {**scope, "extensions": {
                key: value for key, value in extensions.items()
                if key != "http.response.pathsend"
            }}
        try:
            await super().__call__(scope, receive, send)
        finally:
            cleanup_export_directory(self.export_directory)
