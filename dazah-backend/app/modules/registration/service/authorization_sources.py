"""Discover and read authorization documents within the configured source directory."""

import logging
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from stat import S_ISREG

from app.core.config import get_settings
from app.modules.registration.service.document_files import DocumentFileSnapshot

logger = logging.getLogger(__name__)

FDA_SUFFIX = "-list-of-authorized-parties-to-incorporate-by-reference"
_LEDGER_PREFIX = "授权书台帐-"
_CUSTOMER_MARKER = "授权客户明细"


class AuthorizationSourceCategory(StrEnum):
    FDA = "FDA 引用授权名单"
    LEDGER = "授权书台账"
    CUSTOMER_DETAIL = "授权客户明细"
    PRODUCT_MATERIAL = "产品授权资料"


@dataclass(frozen=True, slots=True)
class AuthorizationSource:
    product_name: str
    market_name: str | None
    category: AuthorizationSourceCategory


@dataclass(frozen=True, slots=True)
class AuthorizationSourceFile:
    source_path: Path
    snapshot: DocumentFileSnapshot

    @property
    def resolved_path(self) -> Path:
        return self.snapshot.path


@dataclass(frozen=True, slots=True)
class AuthorizationSourceScan:
    files: tuple[AuthorizationSourceFile, ...] = ()
    failed_categories: frozenset[AuthorizationSourceCategory] = frozenset()
    root_missing: bool = False
    unreadable_files: tuple[Path, ...] = ()
    unreadable_directories: tuple[Path, ...] = ()


def get_authorization_source_dir() -> Path:
    return Path(get_settings().REGISTRATION_AUTHORIZATION_SOURCE_DIR).expanduser()


def _read_source_file(
    source_path: Path, resolved_root: Path
) -> AuthorizationSourceFile | None:
    if source_path.name.startswith("~$"):
        return None
    resolved_path = source_path.resolve(strict=True)
    if not resolved_path.is_relative_to(resolved_root):
        return None
    if resolved_path.name.startswith("~$"):
        return None
    metadata = resolved_path.stat()
    if not S_ISREG(metadata.st_mode):
        return None
    return AuthorizationSourceFile(
        source_path=source_path,
        snapshot=DocumentFileSnapshot.from_metadata(resolved_path, metadata),
    )


def inspect_authorization_source_file(
    source_path: Path, resolved_root: Path
) -> AuthorizationSourceFile | None:
    try:
        return _read_source_file(source_path, resolved_root)
    except (OSError, RuntimeError, ValueError):
        return None


def scan_authorization_source_files(source_root: Path) -> AuthorizationSourceScan:
    files: list[AuthorizationSourceFile] = []
    failed_categories: set[AuthorizationSourceCategory] = set()
    unreadable_files: set[Path] = set()
    unreadable_directories: set[Path] = set()

    def directory_failed(error: Exception) -> None:
        # An unreadable directory can contain any kind of authorization file.
        failed_categories.update(AuthorizationSourceCategory)
        filename = error.filename if isinstance(error, OSError) else None
        directory = Path(filename) if isinstance(filename, str) else source_root
        unreadable_directories.add(
            directory if directory.is_relative_to(source_root) else source_root
        )
        logger.warning("授权书来源目录扫描失败 error_type=%s", type(error).__name__)

    try:
        resolved_root = source_root.resolve(strict=True)
    except FileNotFoundError:
        return AuthorizationSourceScan(root_missing=True)
    except (OSError, RuntimeError, ValueError) as exc:
        directory_failed(exc)
        return AuthorizationSourceScan(
            failed_categories=frozenset(failed_categories),
            unreadable_directories=(source_root,),
        )

    try:
        for directory, _, filenames in source_root.walk(on_error=directory_failed):
            for name in filenames:
                path = directory / name
                try:
                    source_file = _read_source_file(path, resolved_root)
                except (OSError, RuntimeError, ValueError) as exc:
                    category = classify_authorization_source(path, source_root).category
                    failed_categories.add(category)
                    unreadable_files.add(path)
                    logger.warning(
                        "授权书来源文件状态读取失败 category=%s error_type=%s",
                        category.name,
                        type(exc).__name__,
                    )
                    continue
                if source_file is not None:
                    files.append(source_file)
    except OSError as exc:
        directory_failed(exc)

    files.sort(key=lambda source_file: source_file.source_path)
    return AuthorizationSourceScan(
        files=tuple(files),
        failed_categories=frozenset(failed_categories),
        unreadable_files=tuple(sorted(unreadable_files)),
        unreadable_directories=tuple(sorted(unreadable_directories)),
    )


def classify_authorization_source(
    file_path: Path, source_root: Path
) -> AuthorizationSource:
    relative = file_path.relative_to(source_root)
    stem = file_path.stem
    if stem.endswith(FDA_SUFFIX):
        return AuthorizationSource(
            stem.removesuffix(FDA_SUFFIX), "FDA", AuthorizationSourceCategory.FDA
        )
    if stem.startswith(_LEDGER_PREFIX):
        parts = stem.removeprefix(_LEDGER_PREFIX).split("-")
        return AuthorizationSource(
            parts[0],
            parts[-1] if len(parts) > 1 else None,
            AuthorizationSourceCategory.LEDGER,
        )

    directories = (source_root.name, *relative.parts[:-1])
    for directory in reversed(directories):
        if _CUSTOMER_MARKER in directory:
            parts = stem.split("-")
            return AuthorizationSource(
                directory.replace(_CUSTOMER_MARKER, "").strip("- "),
                parts[-1] if len(parts) > 2 else None,
                AuthorizationSourceCategory.CUSTOMER_DETAIL,
            )

    product_name = file_path.parent.name if len(relative.parts) > 1 else stem
    return AuthorizationSource(
        product_name, None, AuthorizationSourceCategory.PRODUCT_MATERIAL
    )
