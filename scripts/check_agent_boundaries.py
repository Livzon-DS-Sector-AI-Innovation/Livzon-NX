"""Enforce repository boundaries on Python syntax, without importing the app."""

from __future__ import annotations

import argparse
import ast
import os
import re
import subprocess
from collections import Counter
from importlib.util import resolve_name
from pathlib import Path

APP = "dazah-backend/app/"
RUNTIME = "dazah-agent-runtime/src/"
PROJECTS = ("dazah-backend/", "dazah-frontend/", "dazah-agent-runtime/")
PROVIDERS = ("openai", "anthropic", "litellm")
ENV_PREFIXES = ("LLM_", "AGENT_LLM_PROXY_TOKEN", "HERMES_", "DAZAH_LLM_")


def imports(node: ast.Import | ast.ImportFrom, package: str) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    target = resolve_name("." * node.level + (node.module or ""), package)
    return [f"{target}.{alias.name}" for alias in node.names]


def violations(path: str, source: str) -> Counter[tuple[str, str]]:
    """Compare individual violations per file so existing debt cannot grow."""
    found: Counter[tuple[str, str]] = Counter()
    package = path.split("/", 1)[1].rsplit("/", 1)[0].replace("/", ".")
    runtime = path.startswith(RUNTIME)
    platform = path.startswith(APP + "platform/")
    business = path.startswith(APP + "modules/")
    owner = path.split("/")[3] if business else None
    ordinary = business and owner != "agent"
    if path.startswith(
        tuple(APP + p for p in ("models/", "schemas/", "integrations/"))
    ):
        found["legacy horizontal directory", ""] += 1
    if not (runtime or platform or business):
        return found

    tree = ast.parse(source, filename=path)
    aliases = {
        alias.asname: alias.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
        if alias.asname
        and alias.name
        in (
            "os",
            "environ",
            "getenv",
            "llm_client",
            "agent_tool",
            "AgentToolSpec",
        )
    }

    def symbol(expr: ast.expr) -> str:
        if isinstance(expr, ast.Name):
            return aliases.get(expr.id, expr.id)
        if isinstance(expr, ast.Attribute):
            return f"{symbol(expr.value)}.{expr.attr}"
        return ""

    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for name in imports(node, package):
                parts = name.split(".")
                if runtime and parts[0] in (
                    "app",
                    "httpx",
                    "requests",
                    "sqlalchemy",
                    "redis",
                ):
                    found["runtime must use injected ports", name] += 1
                if parts[:2] == ["app", "modules"]:
                    if platform:
                        found["platform imports business module", name] += 1
                    elif (
                        business
                        and len(parts) >= 4
                        and parts[2] != owner
                        and parts[3]
                        in (
                            "repository",
                            "service",
                            "models",
                            "handler",
                            "config",
                        )
                    ):
                        found["use module public_api", name] += 1
                if (business or runtime) and parts[0] in PROVIDERS:
                    found["use app.core.llm", name] += 1
                if (
                    ordinary
                    and name.startswith("app.core.llm.")
                    and name.endswith(".llm_client")
                    and name != "app.core.llm.llm_client"
                ):
                    found["import public llm_client", name] += 1
        if ordinary and isinstance(node, ast.Constant) and isinstance(node.value, str):
            if "/chat/completions" in node.value or "/api/v1/agent/llm/" in node.value:
                found["direct model endpoint", ""] += 1
        if (
            ordinary
            and isinstance(node, ast.Attribute)
            and node.attr.startswith(ENV_PREFIXES)
        ):
            if ast.unparse(node.value) in (
                "settings",
                "get_settings()",
                "self.settings",
            ):
                found["private model settings", node.attr] += 1
        if ordinary and isinstance(node, (ast.Call, ast.Subscript)):
            if isinstance(node, ast.Call):
                key = node.args[0] if node.args else None
                access = symbol(node.func) in (
                    "os.getenv",
                    "getenv",
                    "os.environ.get",
                    "environ.get",
                )
            else:
                key = node.slice
                access = symbol(node.value) in ("os.environ", "environ")
            if (
                access
                and isinstance(key, ast.Constant)
                and isinstance(key.value, str)
                and key.value.startswith(ENV_PREFIXES)
            ):
                found["private model environment", key.value] += 1
        if not isinstance(node, ast.Call):
            continue
        call = symbol(node.func)
        args = {kw.arg: kw.value for kw in node.keywords}
        if business and call == "llm_client.chat" and "response_format" not in args:
            found["choose response_format explicitly", ""] += 1
        if call.split(".")[-1] not in ("agent_tool", "AgentToolSpec"):
            continue
        direct = call.split(".")[-1] == "AgentToolSpec"
        if direct and len(node.args) > 4:
            found["pass tool policy flags by keyword", ""] += 1
        flags = {k: v.value for k, v in args.items() if isinstance(v, ast.Constant)}
        if flags.get("write") is True and (
            flags.get("confirmation_required") is False
            or (direct and flags.get("confirmation_required") is not True)
        ):
            found["write tool needs confirmation", ""] += 1
        if flags.get("human_decision_required") is True and (
            flags.get("workflow_allowed") is True
            or (direct and flags.get("workflow_allowed") is not False)
        ):
            found["human decision cannot run in workflow", ""] += 1
    return found


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args])


def example_keys(content: bytes) -> set[bytes]:
    return set(re.findall(rb"(?m)^\s*(?:export\s+)?([A-Za-z_]\w*)\s*=", content))


def new_env_mismatches(base: str) -> set[bytes]:
    def keys(name: str, revision: str | None = None) -> set[bytes]:
        data = (
            git("show", f"{revision}:{name}") if revision else Path(name).read_bytes()
        )
        return example_keys(data)

    prod, dev = ".env.example", ".env.local.example"
    previous = keys(prod, base) ^ keys(dev, base)
    return (keys(prod) ^ keys(dev)) - previous


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default=os.getenv("CI_BASE_SHA") or "HEAD")
    args = parser.parse_args()
    base = (
        git("rev-parse", "--verify", "--end-of-options", f"{args.base}^{{commit}}")
        .decode()
        .strip()
    )
    previous = set(git("ls-tree", "-r", "--name-only", "-z", base).decode().split("\0"))
    paths = git(
        "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *PROJECTS
    )
    errors = []
    if new_env_mismatches(base):
        errors.append("New environment key mismatch between root example files")
    for path in paths.decode().split("\0"):
        if not path or not Path(path).is_file():
            continue
        if Path(path).name == ".env" or Path(path).name.startswith(".env."):
            errors.append(f"{path}: environment files belong at repository root")
        if not path.startswith((APP, RUNTIME)) or not path.endswith(".py"):
            continue
        current = violations(path, Path(path).read_text(encoding="utf-8-sig"))
        if current and path in previous:
            current -= violations(
                path, git("show", f"{base}:{path}").decode("utf-8-sig")
            )
        for (rule, _), count in current.items():
            errors.append(f"{path}: {rule} (+{count})")
    for error in errors:
        print(error)
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
