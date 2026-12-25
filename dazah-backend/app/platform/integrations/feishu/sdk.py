"""Load the Feishu SDK without blocking the server event loop on first use."""

import asyncio
from importlib import import_module
from types import ModuleType

_sdk: ModuleType | None = None


async def load_feishu_sdk() -> ModuleType:
    """Share only the imported module. Credentials and clients remain caller-owned."""
    global _sdk
    if _sdk is None:
        # Python serializes concurrent imports. A failed import can be retried.
        _sdk = await asyncio.to_thread(import_module, "lark_oapi")
    return _sdk
