from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType


def load_checker() -> ModuleType:
    script = Path(__file__).parents[1] / "check-test-impact.py"
    spec = importlib.util.spec_from_file_location("check_test_impact", script)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


checker = load_checker()


def test_business_llm_changes_require_backend_tests_without_hermes_coupling() -> None:
    actual = checker.load_policy(Path(__file__).parents[2] / ".ci/test-impact-policy.toml")
    sources = {"dazah-backend/app/core/llm/client.py"}
    violations, unmatched = checker.evaluate(actual, sources, set())
    assert not unmatched
    assert {r.rule_id for r, _ in violations} == {"backend-core", "agent-backend-contract"}
    violations, unmatched = checker.evaluate(
        actual, sources, {"dazah-backend/tests/unit/test_llm_client.py"}
    )
    assert not violations and not unmatched


def test_agent_runtime_change_requires_backend_and_runtime_tests() -> None:
    actual = checker.load_policy(Path(__file__).parents[2] / ".ci/test-impact-policy.toml")
    sources = {"dazah-backend/app/modules/agent/runtime_api.py"}
    violations, unmatched = checker.evaluate(actual, sources, set())
    assert not unmatched
    assert {r.rule_id for r, _ in violations} == {
        "agent-backend-contract",
        "agent-runtime",
        "backend-module",
    }

    violations, unmatched = checker.evaluate(
        actual, sources, {"dazah-backend/tests/modules/agent/test_runtime_web.py"}
    )
    assert not violations and not unmatched


def policy() -> dict:
    return {
        "version": 1,
        "production_roots": ["product/"],
        "production_include": [r"^product/.*\.py$"],
        "ignore": [r"\.test\.py$"],
        "rules": [
            {
                "id": "module",
                "description": "module test",
                "source": r"^product/(?P<module>[^/]+)/.*\.py$",
                "tests": [r"^tests/{module}/test_.*\.py$"],
            }
        ],
    }


def test_matching_module_test_satisfies_policy() -> None:
    violations, unmatched = checker.evaluate(
        policy(),
        {"product/quality/service.py"},
        {"tests/quality/test_service.py"},
    )

    assert violations == []
    assert unmatched == []


def test_unrelated_test_does_not_satisfy_policy() -> None:
    violations, unmatched = checker.evaluate(
        policy(),
        {"product/quality/service.py"},
        {"tests/safety/test_service.py"},
    )

    assert len(violations) == 1
    assert unmatched == []


def test_unclassified_production_change_fails_closed() -> None:
    violations, unmatched = checker.evaluate(
        policy(),
        {"product/unknown.py"},
        set(),
    )

    assert violations == []
    assert unmatched == ["product/unknown.py"]


def test_non_code_file_under_production_root_needs_no_test() -> None:
    violations, unmatched = checker.evaluate(
        policy(),
        {"product/README.md"},
        set(),
    )

    assert violations == []
    assert unmatched == []


def test_all_matching_rules_must_have_their_own_test() -> None:
    stacked_policy = policy()
    stacked_policy["rules"].append(
        {
            "id": "contract",
            "description": "contract test",
            "source": r"^product/quality/service\.py$",
            "tests": [r"^contract-tests/test_quality\.py$"],
        }
    )

    violations, unmatched = checker.evaluate(
        stacked_policy,
        {"product/quality/service.py"},
        {"tests/quality/test_service.py"},
    )

    assert [requirement.rule_id for requirement, _ in violations] == ["contract"]
    assert unmatched == []


def test_non_production_change_needs_no_test() -> None:
    violations, unmatched = checker.evaluate(
        policy(),
        {"docs/ci.md"},
        set(),
    )

    assert violations == []
    assert unmatched == []


def test_deleted_production_file_is_not_expected_to_gain_a_test() -> None:
    surface = checker.change_surface(
        {"product/quality/retired.py", "product/quality/service.py"},
        {"product/quality/retired.py"},
    )

    assert surface == {"product/quality/service.py"}
    violations, unmatched = checker.evaluate(policy(), surface, set())
    # The surviving file still needs its test; the retired one must not be
    # reported as an unclassified production change.
    assert unmatched == []
    assert [requirement.rule_id for requirement, _ in violations] == ["module"]

