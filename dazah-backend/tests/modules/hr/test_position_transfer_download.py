from unittest.mock import AsyncMock, Mock
from urllib.parse import unquote
from uuid import uuid4

import pytest

from app.modules.hr.api import export_position_transfer_pdf


@pytest.mark.asyncio
async def test_position_transfer_response_matches_word_template():
    service = AsyncMock()
    filename = "内调申请表_测试.docx"
    service.export_approval_pdf.return_value = (b"PK-docx", filename)
    response = await export_position_transfer_pdf(uuid4(), service, Mock())
    assert response.media_type == (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    assert unquote(response.headers["content-disposition"]).endswith(filename)
    assert b"".join([chunk async for chunk in response.body_iterator]) == b"PK-docx"
