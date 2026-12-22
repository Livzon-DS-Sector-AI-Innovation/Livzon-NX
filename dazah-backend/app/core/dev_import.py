"""Short-lived import optimizations for the development API subprocess only."""

from __future__ import annotations

import gc
import hashlib
import importlib.util
import marshal
import sys
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import copy
from inspect import Signature
from pathlib import Path
from threading import get_ident
from types import CodeType, FunctionType, ModuleType
from typing import Any
from unittest.mock import patch

from fastapi import routing
from fastapi._compat import ModelField
from fastapi.dependencies import utils
from fastapi.dependencies.models import Dependant
from fastapi.utils import create_model_field, get_path_param_names

from app.core import dev_hot


class CachedLoader(dev_hot.SourceLoader):
    def __init__(self, name: str, path: str, source: bytes, directory: Path):
        super().__init__(name, path)
        self.source = source
        self.directory = directory

    def get_code(self, fullname: str) -> CodeType:
        # Only read our supervisor's private temporary directory. One entry
        # per path, never a host __pycache__ or a timestamp-only cache hit.
        path = self.directory / hashlib.sha256(self.path.encode()).hexdigest()
        digest = importlib.util.MAGIC_NUMBER + hashlib.sha256(self.source).digest()
        code = None
        try:
            data = path.read_bytes()
            if data.startswith(digest):
                code = marshal.loads(data[len(digest) :])
        except (OSError, EOFError, ValueError, TypeError):
            pass
        if not isinstance(code, CodeType):
            code = self.source_to_code(self.source, self.path)
            try:
                pending = path.with_suffix(".tmp")
                pending.write_bytes(digest + marshal.dumps(code))
                pending.replace(path)
            except OSError:
                pass
        if fullname.startswith("app.modules."):
            dev_hot._sources[self.path] = (fullname, self.source)
        return code


class _PrefetchedSources:
    def __init__(self, root: Path, directory: Path):
        self.directory = directory
        self.files: dict[str, bytes] = {}
        with ThreadPoolExecutor(max_workers=16) as pool:
            paths = list(root.rglob("*.py"))
            for path, source in zip(paths, pool.map(_read, paths), strict=True):
                if source is not None:
                    self.files[str(path)] = source

    def find_spec(
        self,
        fullname: str,
        path: Sequence[str] | None = None,
        target: ModuleType | None = None,
    ) -> Any:
        if not path or not fullname.startswith("app.") or target is not None:
            return None
        base = str(Path(path[0]) / fullname.rsplit(".", 1)[-1])
        for filename in (str(Path(base) / "__init__.py"), base + ".py"):
            if filename in self.files:
                loader = CachedLoader(
                    fullname, filename, self.files[filename], self.directory
                )
                return importlib.util.spec_from_file_location(
                    fullname, filename, loader=loader
                )
        return None


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        # A rename during prefetch falls through to the normal mounted loader.
        return None


def _copy_field(field: ModelField) -> ModelField:
    result = copy(field)
    result.field_info = copy(field.field_info)
    return result


def _mounted(template: Dependant, path: str) -> Dependant:
    """Keep per-route fields and dependency lists private to the new mount."""
    node = copy(template)
    node.path = path
    node.dependencies = [_mounted(child, path) for child in template.dependencies]
    for name, value in vars(template).items():
        if isinstance(value, list) and name != "dependencies":
            setattr(
                node,
                name,
                [_copy_field(f) for f in value]
                if name.endswith("_params")
                else value.copy(),
            )
    return node


@contextmanager
def mount_cache() -> Iterator[None]:
    """Only replay already finalized routes. Never cache across module execution."""
    owner = get_ident()
    build = utils.get_dependant
    templates: dict[tuple[object, ...], Dependant] = {}
    paths: dict[str, frozenset[str]] = {}

    def dependency(*, path: str, call: Callable[..., Any], **kwargs: Any) -> Dependant:
        if get_ident() != owner:
            return build(path=path, call=call, **kwargs)
        # FastAPI classifies arguments by path parameter names. Preserve every
        # other input including scope ordering, use_cache and generator scope.
        if path not in paths:
            paths[path] = frozenset(get_path_param_names(path))
        key = (
            id(call),
            paths[path],
            *((k, tuple(v) if isinstance(v, list) else v) for k, v in kwargs.items()),
        )
        if key not in templates:
            template = build(path=path, call=call, **kwargs)
            # Sub-dependencies are complete here. The route root still needs
            # include-level guards, so its cache key must be computed later.
            if "name" in kwargs or "own_oauth_scopes" in kwargs:
                _ = template.cache_key
            templates[key] = template
        return _mounted(templates[key], path)

    with (
        patch.object(utils, "get_dependant", dependency),
        patch.object(routing, "get_dependant", dependency),
    ):
        yield


@contextmanager
def route_cache(*, live: bool = False) -> Iterator[None]:
    """Reuse parameter analysis across router prefixes, never a Dependant graph."""
    owner = get_ident()
    signature = utils.get_typed_signature
    signatures: dict[FunctionType, tuple[tuple[Any, ...], Signature]] = {}
    analyze = utils.analyze_param
    params: dict[tuple[str, int, int, bool], tuple[Any, Any, utils.ParamDetails]] = {}
    responses: dict[int, tuple[Any, ModelField]] = {}

    def response(*args: Any, **kwargs: Any) -> ModelField:
        # Only the plain serialization fields generated by APIRoute. Keep the
        # adapter local to this batch and retain each mount's own name/alias.
        if (
            not live
            or get_ident() != owner
            or args
            or kwargs.keys() != {"name", "type_", "mode"}
            or kwargs["mode"] != "serialization"
        ):
            return create_model_field(*args, **kwargs)
        model = kwargs["type_"]
        if id(model) not in responses:
            responses[id(model)] = model, create_model_field(**kwargs)
        field = _copy_field(responses[id(model)][1])
        field.name = kwargs["name"]
        return field

    def typed(call: Callable[..., Any]) -> Signature:
        if get_ident() != owner:
            return signature(call)
        if not isinstance(call, FunctionType) or hasattr(call, "__wrapped__"):
            return signature(call)
        # Router factories may set the concrete request model after decoration.
        state = (
            call.__code__,
            getattr(call, "__signature__", None),
            call.__annotations__.copy(),
            call.__defaults__,
            (call.__kwdefaults__ or {}).copy(),
        )
        if call not in signatures or signatures[call][0] != state:
            signatures[call] = state, signature(call)
        return signatures[call][1]

    def parameter(
        *, param_name: str, annotation: Any, value: Any, is_path_param: bool
    ) -> utils.ParamDetails:
        if get_ident() != owner:
            return analyze(
                param_name=param_name,
                annotation=annotation,
                value=value,
                is_path_param=is_path_param,
            )
        key = param_name, id(annotation), id(value), is_path_param
        if key not in params:
            details = analyze(
                param_name=param_name,
                annotation=annotation,
                value=value,
                is_path_param=is_path_param,
            )
            # Retain both inputs so their identities cannot be recycled.
            params[key] = annotation, value, details
        result = copy(params[key][2])
        if result.field is not None:
            result.field = _copy_field(result.field)
        return result

    enabled = not live and gc.isenabled()
    if enabled:
        gc.disable()
    try:
        with (
            patch.object(utils, "get_typed_signature", typed),
            patch.object(utils, "analyze_param", parameter),
            patch.object(routing, "create_model_field", response),
        ):
            yield
    finally:
        if enabled:
            gc.enable()


def freeze_startup_objects() -> None:
    """Exclude the initial import graph from repeated cyclic collections.

    Only call once in a fresh dev worker, before lifespan creates resources.
    Initial cycles can live until process exit. All later request and reload
    objects remain subject to normal collection.
    """
    gc.collect()
    gc.freeze()


@contextmanager
def accelerated_import(directory: Path) -> Iterator[None]:
    from app.core.dev_modules import track_mounts
    from app.core.schema_guard import prefetch_development_heads

    with ThreadPoolExecutor(max_workers=1) as pool:
        revisions = pool.submit(prefetch_development_heads)
        finder = _PrefetchedSources(Path(__file__).resolve().parents[1], directory)
        sys.meta_path.insert(0, finder)
        try:
            with route_cache(), track_mounts():
                yield
        finally:
            sys.meta_path.remove(finder)
        revisions.result()
