"""Development-only source loading and conservative business function updates."""

from __future__ import annotations

import ast
import asyncio
import importlib.abc
import importlib.machinery
import inspect
import linecache
import logging
import runpy
import sys
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from types import CodeType, FunctionType, ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import FastAPI

type Sources = dict[str, tuple[str, bytes]]
_sources: Sources = {}


class SourceLoader(importlib.machinery.SourceFileLoader):
    """Ignore timestamp-based host pyc files only for mounted Python sources."""

    def get_code(self, fullname: str) -> CodeType:
        source = self.get_data(self.path)
        code = self.source_to_code(source, self.path)
        if fullname.startswith("app.modules."):
            _sources[self.path] = (fullname, source)
        return code


class _MountedSources(importlib.abc.MetaPathFinder):
    def find_spec(
        self,
        fullname: str,
        path: Sequence[str] | None = None,
        target: ModuleType | None = None,
    ) -> importlib.machinery.ModuleSpec | None:
        if not fullname.startswith(("app.", "dazah_agent_runtime.")):
            return None
        spec = importlib.machinery.PathFinder.find_spec(fullname, path, target)
        if spec and isinstance(spec.loader, importlib.machinery.SourceFileLoader):
            spec.loader = SourceLoader(fullname, spec.loader.path)
            return spec
        return None


@lru_cache(maxsize=32)
def _shape(source: bytes) -> tuple[str, dict[str, str]]:
    """Keep imports, signatures, decorators, class attributes and docs intact."""
    tree = ast.parse(source)
    bodies: dict[str, str] = {}

    def visit(nodes: list[ast.stmt], prefix: str) -> None:
        for node in nodes:
            if isinstance(node, ast.ClassDef) and not prefix:
                visit(node.body, node.name + ".")
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            name = prefix + node.name
            if node.name.startswith("__") or node.type_params:
                continue
            if node.decorator_list:
                # Wrappers, caches, descriptors and validators require re-import.
                decorator = node.decorator_list[0]
                if (
                    prefix
                    or len(node.decorator_list) != 1
                    or not isinstance(decorator, ast.Call)
                    or not isinstance(decorator.func, ast.Attribute)
                    or decorator.func.attr
                    not in {"get", "put", "post", "delete", "patch"}
                ):
                    continue
            if name in bodies:
                raise ValueError("Ambiguous definition")
            bodies[name] = ast.dump(node)
            node.body = node.body[:1] if ast.get_docstring(node) is not None else []

    visit(tree.body, "")
    return ast.dump(tree), bodies


def _code_for(code: CodeType, name: str) -> CodeType | None:
    for part in name.split("."):
        matches = [
            obj
            for obj in code.co_consts
            if isinstance(obj, CodeType) and obj.co_name == part
        ]
        if len(matches) != 1:
            return None
        code = matches[0]
    return code


type Replacement = tuple[FunctionType, CodeType, CodeType]


def _prepare(filename: str, source: bytes) -> list[Replacement] | None:
    name, original = _sources[filename]
    module = sys.modules.get(name)
    if module is None or module.__file__ != filename:
        return None
    if original == source:
        return []
    old_shape, old = _shape(original)
    new_shape, new = _shape(source)
    if old_shape != new_shape:
        return None
    compiled = compile(source, filename, "exec", dont_inherit=True)
    replacements: list[Replacement] = []
    for key, body in new.items():
        if body == old.get(key):
            continue
        owner, _, attr = key.rpartition(".")
        scope = vars(module).get(owner) if owner else module
        if not isinstance(scope, (type, ModuleType)):
            return None
        fn = vars(scope).get(attr)
        if (
            not isinstance(fn, FunctionType)
            or fn.__globals__ is not vars(module)
            or fn.__qualname__ != key
            or fn.__code__.co_filename != filename
            or fn.__closure__
            or inspect.isgeneratorfunction(fn)
            or inspect.isasyncgenfunction(fn)
        ):
            return None
        code = _code_for(compiled, key)
        if not code or code.co_freevars or code.co_flags != fn.__code__.co_flags:
            return None
        replacements.append((fn, fn.__code__, code))
    return replacements


class EditPendingError(Exception):
    """Keep the entire batch pending until the editor finishes saving."""


class EditConflictError(EditPendingError):
    """The disk already has a newer version. Retry even without a new event."""


async def read_sources(filenames: set[str]) -> Sources:
    paths = tuple(filenames)
    data = await asyncio.gather(
        *(asyncio.to_thread(Path(path).read_bytes) for path in paths)
    )
    return {
        path: (_sources[path][0], content)
        for path, content in zip(paths, data, strict=True)
    }


def _prepare_batch(sources: Sources) -> list[Replacement] | None:
    changes: list[Replacement] = []
    for path, (_, source) in sources.items():
        replacements = _prepare(path, source)
        if replacements is None:
            return None
        changes.extend(replacements)
    return changes


async def update_batch(
    filenames: set[str], *, application: FastAPI | None = None
) -> bool:
    """Validate the whole batch off-loop, then install without yielding."""
    if not filenames or not filenames.issubset(_sources):
        return False
    try:
        sources = await read_sources(filenames)
        changes = await asyncio.to_thread(_prepare_batch, sources)
        if changes is None:
            if application is None:
                return False
            from app.core import dev_modules

            return await dev_modules.update(application, filenames, sources=sources)
        if await read_sources(filenames) != sources:
            raise EditConflictError
    except SyntaxError as error:
        logging.warning(
            "Development edit pending: syntax error at line %s", error.lineno
        )
        raise EditPendingError from error
    except (OSError, ValueError, TypeError, RecursionError):
        return False
    if any(fn.__code__ is not old for fn, old, _ in changes):
        return False
    applied = 0
    try:
        for fn, _, code in changes:
            fn.__code__ = code
            applied += 1
    except (TypeError, ValueError):
        for fn, old, _ in reversed(changes[:applied]):
            fn.__code__ = old
        return False
    _sources.update(sources)
    for path in sources:
        linecache.cache.pop(path, None)
    logging.info(
        "Development update applied: %d files, %d bodies", len(sources), applied
    )
    return True


if __name__ == "__main__":
    # Install the canonical module's loader so the server shares its registry.
    from app.core import dev_hot

    sys.meta_path.insert(0, dev_hot._MountedSources())
    sys.argv.pop(0)
    runpy.run_module(sys.argv[0], run_name="__main__", alter_sys=True)
