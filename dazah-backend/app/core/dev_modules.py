"""Stage dependency-local API edits in a development worker before publication."""

from __future__ import annotations

import ast
import asyncio
import builtins
import importlib.util
import linecache
import logging
import re
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from copy import copy
from dataclasses import dataclass
from functools import lru_cache
from graphlib import TopologicalSorter
from types import CodeType, FunctionType, ModuleType
from typing import Any
from unittest.mock import patch

from fastapi import APIRouter, FastAPI
from fastapi.routing import APIRoute
from pydantic import BaseModel
from starlette.routing import BaseRoute

from app.core import dev_hot, dev_import

logger = logging.getLogger(__name__)


@dataclass
class Mount:
    parent: APIRouter
    child: APIRouter
    options: dict[str, Any]
    rendered: list[BaseRoute]


_mounts: list[Mount] = []


@contextmanager
def track_mounts() -> Iterator[None]:
    """Record the actual include options, especially nested permission guards."""
    include = APIRouter.include_router

    def record(self: APIRouter, router: APIRouter, **kwargs: Any) -> None:
        start = len(self.routes)
        include(self, router, **kwargs)
        _mounts.append(Mount(self, router, kwargs, self.routes[start:]))

    with patch.object(APIRouter, "include_router", record):
        yield


class UnsupportedError(Exception):
    pass


def _splice(
    original: list[BaseRoute], edits: dict[int, list[BaseRoute]]
) -> list[BaseRoute]:
    return [item for route in original for item in edits.get(id(route), [route])]


@dev_import.mount_cache()
def _routers(
    app: FastAPI, staged: dict[str, ModuleType]
) -> tuple[
    list[tuple[APIRouter, list[BaseRoute]]], list[tuple[Mount, list[BaseRoute]]]
]:
    # Each changed span travels up its own include chain. Do not reconstruct
    # siblings, even when the final include contains the entire API.
    edits: dict[int, dict[int, list[BaseRoute]]] = {}
    owners: dict[int, APIRouter] = {}
    rendered = []
    for name, module in staged.items():
        old = vars(sys.modules[name])
        for attr, value in vars(module).items():
            if not isinstance(value, APIRouter):
                continue
            previous = old.get(attr)
            if previous is value:
                continue
            if (
                not isinstance(previous, APIRouter)
                or not previous.routes
                or not value.routes
                or value.on_startup
                or value.on_shutdown
                or any(type(r) is not APIRoute for r in previous.routes + value.routes)
                or any(edge.parent is previous for edge in _mounts)
            ):
                raise UnsupportedError(name)
            owners[id(previous)] = previous
            edits[id(previous)] = {id(r): [] for r in previous.routes}
            edits[id(previous)][id(previous.routes[0])] = value.routes
            # Keep references held by parent modules and future mounting records.
            setattr(module, attr, previous)
        for attr, obj in old.items():
            if isinstance(obj, APIRouter) and attr not in vars(module):
                raise UnsupportedError(name)

    reached = set()
    for edge in _mounts:
        if id(edge.child) not in edits:
            continue
        if len(edge.rendered) != len(edge.child.routes):
            raise UnsupportedError("incomplete mount")
        reached.add(id(edge.child))
        updates: dict[int, list[BaseRoute]] = {}
        for route, installed in zip(edge.child.routes, edge.rendered, strict=True):
            replacement = edits[id(edge.child)].get(id(route))
            if replacement is None:
                continue
            if not any(r is installed for r in edge.parent.routes):
                raise UnsupportedError("mount changed")
            if not replacement:
                updates[id(installed)] = []
                continue
            parent, child = copy(edge.parent), copy(edge.child)
            parent.routes, child.routes = [], replacement
            parent.on_startup, parent.on_shutdown = [], []
            parent.include_router(child, **edge.options)
            updates[id(installed)] = parent.routes
        owners[id(edge.parent)] = edge.parent
        edits.setdefault(id(edge.parent), {}).update(updates)
        rendered.append((edge, _splice(edge.rendered, updates)))
    if edits and set(edits) - reached != {id(app.router)}:
        raise UnsupportedError("untracked mount")
    return [
        (owners[key], _splice(owners[key].routes, changes))
        for key, changes in edits.items()
    ], rendered


def _origin(node: ast.ImportFrom, package: str) -> str:
    if node.level:
        return importlib.util.resolve_name(
            "." * node.level + (node.module or ""), package
        )
    return node.module or ""


def _bindings(tree: ast.Module, package: str) -> dict[str, dict[str, str]]:
    imports: dict[str, dict[str, str]] = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            origin = _origin(node, package)
            for alias in node.names:
                imports.setdefault(origin, {})[alias.asname or alias.name] = alias.name
    return imports


def _definition_nodes(tree: ast.Module) -> Iterator[ast.AST]:
    # Never inspect/execute function bodies to discover import-time effects.
    for node in tree.body:
        yield node
        if isinstance(node, ast.ClassDef):
            yield from _definition_nodes(ast.Module(body=node.body, type_ignores=[]))


def _evaluated(tree: ast.Module) -> Iterator[ast.AST]:
    postponed = any(
        isinstance(stmt, ast.ImportFrom)
        and stmt.module == "__future__"
        and any(item.name == "annotations" for item in stmt.names)
        for stmt in tree.body
    )
    for node in _definition_nodes(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            if not postponed:
                if node.returns:
                    yield node.returns
                for arg in ast.walk(node.args):
                    if isinstance(arg, ast.arg) and arg.annotation:
                        yield arg.annotation
            yield from node.decorator_list
            yield from node.args.defaults
            yield from (v for v in node.args.kw_defaults if v is not None)
        elif isinstance(node, ast.ClassDef):
            yield from node.bases
            yield from node.decorator_list
        elif not isinstance(node, ast.Import | ast.ImportFrom):
            yield node


_DECLARATIONS = frozenset(
    """
    APIRouter Depends Query Path Header Cookie Body Form File Security
    field Field ConfigDict PrivateAttr AliasChoices AliasPath model_validator
    field_validator computed_field field_serializer dataclass compile
    getLogger frozenset set list dict tuple Decimal ZoneInfo timedelta date
    maketrans range enumerate zip len TypeVar
""".split()
)


def _simple_lookup(target: Any) -> bool:
    if not isinstance(target, FunctionType):
        return False
    entry = dev_hot._sources.get(target.__code__.co_filename)
    if not entry:
        return False
    for node in ast.parse(entry[1]).body:
        if isinstance(node, ast.FunctionDef) and node.name == target.__name__:
            return (
                len(node.body) == 1
                and isinstance(node.body[0], ast.Return)
                and not any(isinstance(n, ast.Call) for n in ast.walk(node.body[0]))
            )
    return False


def _check(tree: ast.Module, name: str) -> None:
    # Only replay declarative business modules. Never re-register SQLAlchemy
    # tables, workers, listeners or tools in an already running process.
    routers = {
        t.id
        for stmt in tree.body
        if isinstance(stmt, ast.Assign)
        and isinstance(stmt.value, ast.Call)
        and isinstance(stmt.value.func, ast.Name)
        and stmt.value.func.id == "APIRouter"
        for t in stmt.targets
        if isinstance(t, ast.Name)
    }
    for node in _definition_nodes(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            for decorator in node.decorator_list:
                if not isinstance(decorator, ast.Call) and not (
                    isinstance(decorator, ast.Name)
                    and decorator.id
                    in {
                        "staticmethod",
                        "classmethod",
                        "property",
                        "dataclass",
                        "computed_field",
                    }
                ):
                    raise UnsupportedError(name)
        if (
            isinstance(node, ast.If)
            and isinstance(node.test, ast.Name)
            and node.test.id == "TYPE_CHECKING"
        ):
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue
        if isinstance(node, ast.ImportFrom) and any(a.name == "*" for a in node.names):
            raise UnsupportedError(name)
        if isinstance(node, ast.ClassDef):
            if node.keywords or any(isinstance(base, ast.Call) for base in node.bases):
                raise UnsupportedError(name)
        elif isinstance(node, ast.Assign | ast.AnnAssign):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(
                not isinstance(t, ast.Name) or t.id in {"__tablename__", "__table__"}
                for t in targets
            ):
                raise UnsupportedError(name)
        elif not isinstance(
            node,
            ast.Import
            | ast.ImportFrom
            | ast.FunctionDef
            | ast.AsyncFunctionDef
            | ast.Pass,
        ):
            raise UnsupportedError(name)
    for expr in _evaluated(tree):
        for item in ast.walk(expr):
            if isinstance(item, ast.Call):
                fn = item.func
                label = (
                    fn.id
                    if isinstance(fn, ast.Name)
                    else fn.attr
                    if isinstance(fn, ast.Attribute)
                    else ""
                )
                if isinstance(fn, ast.Attribute) and label in {
                    "get",
                    "post",
                    "put",
                    "patch",
                    "delete",
                    "api_route",
                }:
                    if isinstance(fn.value, ast.Name) and fn.value.id in routers:
                        continue
                    raise UnsupportedError(name)
                if label in _DECLARATIONS:
                    continue
                # Existing Pydantic constructors and simple, pure value lookups
                # in comprehensions are common in derived schema metadata.
                target = vars(sys.modules[name]).get(label)
                if isinstance(target, type) and issubclass(target, BaseModel):
                    continue
                if isinstance(expr, ast.Assign) and isinstance(
                    expr.value, ast.DictComp
                ):
                    if isinstance(fn, ast.Name) and _simple_lookup(target):
                        continue
                raise UnsupportedError(f"{name}.{label}")


def _independent(tree: ast.Module, module: ModuleType) -> set[str]:
    """Keep unchanged data models unrelated to any business-module import.

    External registrations may reference these exact types and constants.
    Only use this for unchanged consumers, never for a directly edited file.
    """
    safe = set(vars(builtins)) | {"self", "cls"}
    keep: set[str] = set()
    for index, node in enumerate(tree.body):
        if (
            isinstance(node, ast.ImportFrom)
            and not node.level
            and node.module
            and not node.module.startswith("app.modules")
        ):
            safe.update(alias.asname or alias.name for alias in node.names)
            continue
        if isinstance(node, ast.ClassDef):
            obj = vars(module).get(node.name)
            if not isinstance(obj, type) or not issubclass(obj, BaseModel):
                continue
            if any(
                isinstance(n, ast.Name)
                and isinstance(n.ctx, ast.Load)
                and n.id not in safe
                for n in ast.walk(node)
            ):
                continue
            key = node.name
        elif (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        ):
            try:
                ast.literal_eval(node.value)
            except (ValueError, TypeError):
                continue
            key = node.targets[0].id
        else:
            continue
        keep.add(key)
        safe.add(key)
        tree.body[index] = ast.copy_location(ast.Pass(), node)
    return keep


@lru_cache(maxsize=32)
def _parsed(source: bytes) -> ast.Module:
    return ast.parse(source)


@lru_cache(maxsize=4096)
def _import_leaves(source: bytes) -> frozenset[bytes]:
    # Only a candidate index. Resolve aliases and relative paths from the AST.
    # Python also permits spaces around dots and explicit line continuations.
    if b"\\" in source:
        source = source.replace(b"\\\r\n", b"").replace(b"\\\n", b"")
    return frozenset(
        match.rsplit(b".", 1)[-1].strip()
        for match in re.findall(rb"from\s+([\w. \t\f\x80-\xff]+?)\s+import\b", source)
    )


@lru_cache(maxsize=128)
def _consumer(
    source: bytes, package: str
) -> tuple[dict[str, dict[str, str]], set[str]]:
    tree = _parsed(source)
    return _bindings(tree, package), {
        n.id
        for expr in _evaluated(tree)
        for n in ast.walk(expr)
        if isinstance(n, ast.Name)
    }


def _graph(
    files: dict[str, bytes], changed: set[str], keep: dict[str, set[str]]
) -> tuple[dict[str, ast.Module], dict[str, dict[str, dict[str, str]]]]:
    trees: dict[str, ast.Module] = {}
    aliases: dict[str, dict[str, dict[str, str]]] = {}
    consumers: dict[bytes, list[str]] = {}
    for name, source in files.items():
        if name not in changed:
            for key in _import_leaves(source):
                consumers.setdefault(key, []).append(name)
    pending = changed.copy()
    while pending:
        origin = pending.pop()
        if origin in trees:
            continue
        # _independent and staging replace top-level statements only.
        tree = copy(_parsed(files[origin]))
        tree.body = tree.body.copy()
        keep[origin] = (
            set() if origin in changed else _independent(tree, sys.modules[origin])
        )
        _check(tree, origin)
        trees[origin] = tree
        leaf = origin.rsplit(".", 1)[1].encode()
        for name in consumers.get(leaf, []):
            if name in trees:
                continue
            aliases[name], captured = _consumer(
                files[name], sys.modules[name].__package__ or ""
            )
            if origin not in aliases[name]:
                continue
            attrs = {
                key: value
                for key, value in aliases[name][origin].items()
                if value not in keep[origin]
            }
            # A module-level router reference keeps its identity across splices.
            if all(
                isinstance(getattr(sys.modules[origin], a, None), APIRouter)
                for a in attrs.values()
            ):
                continue
            if captured.intersection(attrs) or any(
                isinstance(obj, APIRouter) for obj in vars(sys.modules[name]).values()
            ):
                pending.add(name)
    return trees, aliases


@lru_cache(maxsize=64)
def _staged_code(
    filename: str,
    source: bytes,
    skipped: frozenset[int],
    rebound: frozenset[int],
) -> CodeType:
    """Cache only bytecode. Private namespaces receive fresh objects every time."""
    tree = copy(_parsed(source))
    body: list[ast.stmt] = []
    for index, node in enumerate(tree.body):
        if index in skipped:
            body.append(ast.copy_location(ast.Pass(), node))
            continue
        if index not in rebound:
            body.append(node)
            continue
        assert isinstance(node, ast.ImportFrom)
        for pos, alias in enumerate(node.names):
            assignment = ast.Assign(
                targets=[ast.Name(id=alias.asname or alias.name, ctx=ast.Store())],
                value=ast.Name(id=f"__dev_binding_{index}_{pos}", ctx=ast.Load()),
            )
            body.append(ast.fix_missing_locations(ast.copy_location(assignment, node)))
    tree.body = body
    return compile(tree, filename, "exec", dont_inherit=True)


@dev_import.route_cache(live=True)
def _stage(
    app: FastAPI, sources: dict[str, tuple[str, bytes]]
) -> tuple[
    dict[str, ModuleType],
    list[tuple[dict[str, Any], str, Any]],
    list[tuple[APIRouter, list[BaseRoute]]],
    list[tuple[Mount, list[BaseRoute]]],
]:
    files = {
        name: data
        for name, data in dev_hot._sources.copy().values()
        if name in sys.modules
    }
    changed = {name for name, _ in sources.values()}
    # Removing a registration or a startup hook also needs a fresh process.
    for name in changed:
        _check(_parsed(files[name]), name)
    files.update(sources.values())
    keep: dict[str, set[str]] = {}
    trees, aliases = _graph(files, changed, keep)
    # Reject untracked re-exports, direct module references and platform
    # consumers. Replacing sys.modules alone cannot update those bindings.
    originals = {id(sys.modules[name]): name for name in trees}
    exports = {
        id(value): name
        for name in trees
        for attr, value in vars(sys.modules[name]).items()
        if attr not in keep[name]
        and isinstance(value, (FunctionType, type))
        and value.__module__ == name
    }
    watched = originals.keys() | exports.keys()
    for owner, loaded in sys.modules.copy().items():
        if not owner.startswith("app.") or not isinstance(loaded, ModuleType):
            continue
        namespace = vars(loaded).copy()
        if watched.isdisjoint(map(id, namespace.values())):
            continue
        for key, obj in namespace.items():
            source = originals.get(id(obj))
            if source and source != f"{owner}.{key}":
                raise UnsupportedError(owner)
            origin = exports.get(id(obj))
            if (
                origin
                and owner not in trees
                and key not in aliases.get(owner, {}).get(origin, {})
            ):
                raise UnsupportedError(owner)

    graph = {
        name: _bindings(tree, sys.modules[name].__package__ or "").keys() & trees.keys()
        for name, tree in trees.items()
    }
    staged: dict[str, ModuleType] = {}
    for name in TopologicalSorter(graph).static_order():
        original = sys.modules[name]
        if any(
            isinstance(obj, type)
            and obj.__module__ == name
            and hasattr(obj, "__mapper__")
            for obj in vars(original).values()
        ):
            raise UnsupportedError(name)
        if hasattr(original, "__path__") or not original.__file__:
            raise UnsupportedError(name)
        module = ModuleType(name)
        module.__file__ = original.__file__
        module.__package__ = original.__package__
        module.__spec__ = original.__spec__
        module.__loader__ = original.__loader__
        tree = trees[name]
        for key in keep[name]:
            setattr(module, key, getattr(original, key))
        # Resolve only imports within the batch against private namespaces.
        # No temporary sys.modules entries are visible to concurrent requests.
        skipped: set[int] = set()
        rebound: set[int] = set()
        for index, node in enumerate(tree.body):
            if isinstance(node, ast.Pass):
                skipped.add(index)
            if isinstance(node, ast.Import):
                if any(
                    a.name in trees
                    or (a.name.startswith("app.") and a.name not in sys.modules)
                    for a in node.names
                ):
                    raise UnsupportedError(name)
            if not isinstance(node, ast.ImportFrom):
                continue
            origin = _origin(node, module.__package__ or "")
            if any(f"{origin}.{a.name}" in trees for a in node.names):
                raise UnsupportedError(name)
            if origin in staged:
                rebound.add(index)
                for pos, alias in enumerate(node.names):
                    key = f"__dev_binding_{index}_{pos}"
                    setattr(module, key, getattr(staged[origin], alias.name))
            elif origin.startswith("app.") and origin not in sys.modules:
                raise UnsupportedError(origin)
        code = _staged_code(
            original.__file__, files[name], frozenset(skipped), frozenset(rebound)
        )
        exec(code, vars(module))
        for key in list(vars(module)):
            if key.startswith("__dev_binding_"):
                delattr(module, key)
        staged[name] = module

    updates = []
    for name, bindings in aliases.items():
        if name in staged:
            continue
        for origin in bindings.keys() & staged.keys():
            for local, remote in bindings[origin].items():
                old = getattr(sys.modules[origin], remote)
                if getattr(sys.modules[name], local, None) is not old:
                    raise UnsupportedError(name)
                if not isinstance(old, APIRouter):
                    updates.append(
                        (
                            vars(sys.modules[name]),
                            local,
                            getattr(staged[origin], remote),
                        )
                    )
    routes, mounts = _routers(app, staged)
    for name, module in staged.items():
        package, _, attr = name.rpartition(".")
        if getattr(sys.modules[package], attr, None) is not sys.modules[name]:
            raise UnsupportedError(name)
        updates.append((vars(sys.modules[package]), attr, module))
    return staged, updates, routes, mounts


async def update(
    app: FastAPI, paths: set[str], *, sources: dev_hot.Sources | None = None
) -> bool:
    if not paths or not paths.issubset(dev_hot._sources):
        return False
    started = time.monotonic()
    try:
        if sources is None:
            sources = await dev_hot.read_sources(paths)
        staged, updates, routes, mounts = await asyncio.to_thread(_stage, app, sources)
        if await dev_hot.read_sources(paths) != sources:
            raise dev_hot.EditConflictError
    except dev_hot.EditPendingError:
        raise
    except SyntaxError as error:
        raise dev_hot.EditPendingError from error
    except UnsupportedError as exc:
        logger.info("Development module fallback: %s", exc)
        return False
    except Exception as exc:
        logger.info("Development module fallback (%s)", type(exc).__name__)
        return False

    # Publish only after the entire graph and all FastAPI dependencies validate.
    # No awaits between swaps. In-flight requests retain their original routes.
    sys.modules.update(staged)
    for namespace, key, value in updates:
        namespace[key] = value
    for router, replacements in routes:
        router.routes = replacements
    for mount, installed in mounts:
        mount.rendered = installed
    if routes:
        app.openapi_schema = None
    dev_hot._sources.update(sources)
    for path in sources:
        linecache.cache.pop(path, None)
    logger.info(
        "Development module update applied: %d files, %d modules, %d routers in %.2fs",
        len(paths),
        len(staged),
        len(routes),
        time.monotonic() - started,
    )
    return True
