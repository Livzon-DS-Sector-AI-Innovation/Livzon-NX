"""设备模块兼容历史链接和已归档的停机记录。生产和仓储有各自的编码。"""

from typing import Annotated

from pydantic import AfterValidator

LEGACY_MC = "201-2"
MC = "201-2-mc"


def canonical_workshop(code: str) -> str:
    return MC if code == LEGACY_MC else code


WorkshopCode = Annotated[str, AfterValidator(canonical_workshop)]
