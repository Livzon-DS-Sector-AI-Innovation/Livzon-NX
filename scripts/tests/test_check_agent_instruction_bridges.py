from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest


def load_checker() -> ModuleType:
    script = Path(__file__).parents[1] / "check-agent-instruction-bridges.py"
    spec = importlib.util.spec_from_file_location(
        "check_agent_instruction_bridges",
        script,
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


checker = load_checker()


@pytest.fixture
def instruction_tree(tmp_path: Path) -> Path:
    # A repository scan may encounter pytest's configured temporary root.
    tree = tmp_path / "tmp"
    tree.mkdir()
    return tree


def test_matching_bridge_passes(instruction_tree: Path) -> None:
    (instruction_tree / "AGENTS.md").write_text("# Rules\n", encoding="utf-8")
    (instruction_tree / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")

    assert checker.validate_bridges(instruction_tree) == []


@pytest.mark.parametrize("extra", ["# rules", "@AGENTS.md", "@other.md", ""])
def test_bridge_must_contain_only_one_import(instruction_tree: Path, extra: str) -> None:
    (instruction_tree / "AGENTS.md").write_text("# Rules\n", encoding="utf-8")
    (instruction_tree / "CLAUDE.md").write_text(f"@AGENTS.md\n{extra}\n", encoding="utf-8")
    assert checker.validate_bridges(instruction_tree)


def test_orphan_cannot_hide_by_omitting_import(instruction_tree: Path) -> None:
    (instruction_tree / "CLAUDE.md").write_text("# Rules", encoding="utf-8")
    assert checker.validate_bridges(instruction_tree)


@pytest.mark.parametrize(
    ("files", "error"),
    [
        (
            {"AGENTS.md": "# Rules\n"},
            "AGENTS.md: missing same-directory CLAUDE.md",
        ),
        (
            {"AGENTS.md": "# Rules\n", "CLAUDE.md": "# Duplicated rules\n"},
            "CLAUDE.md: missing exact import line @AGENTS.md",
        ),
        (
            {"CLAUDE.md": "@AGENTS.md\n"},
            "CLAUDE.md: imports missing same-directory AGENTS.md",
        ),
    ],
    ids=["missing-bridge", "invalid-import", "orphaned-bridge"],
)
def test_invalid_bridge_is_reported_only_inside_fixture(
    instruction_tree: Path, tmp_path: Path, files: dict[str, str], error: str
) -> None:
    for name, content in files.items():
        (instruction_tree / name).write_text(content, encoding="utf-8")

    assert checker.validate_bridges(instruction_tree) == [error]
    assert checker.validate_bridges(tmp_path) == []


def test_ignored_runtime_directories_are_skipped(instruction_tree: Path) -> None:
    for directory in ("node_modules", ".pnpm-store", "temp", "build"):
        dependency = instruction_tree / directory / "package"
        dependency.mkdir(parents=True)
        (dependency / "AGENTS.md").write_text(
            "# External rules\n",
            encoding="utf-8",
        )

    assert checker.validate_bridges(instruction_tree) == []
