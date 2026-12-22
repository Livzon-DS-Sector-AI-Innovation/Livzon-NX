import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]


def test_backend_development_fetches_apt_indexes_over_https() -> None:
    dockerfile = (ROOT / "Dockerfile.dev").read_text(encoding="utf-8")
    backend = dockerfile.split(" AS backend", 1)[1].split("\nFROM ", 1)[0]
    before_update = backend.split("apt-get update", 1)[0]
    assert "s|http://deb.debian.org|https://mirrors.tuna.tsinghua.edu.cn|g" in before_update
    assert "/etc/apt/sources.list.d/debian.sources" in before_update
    assert 'ENV HTTP_PROXY' not in backend
    assert 'ENV HTTPS_PROXY' not in backend


def test_backend_browser_cache_is_copied_into_the_runtime_image() -> None:
    dockerfile = (ROOT / "Dockerfile.dev").read_text(encoding="utf-8")
    backend = dockerfile.split(" AS backend", 1)[1].split("\nFROM ", 1)[0]
    assert "id=dazah-ms-playwright" in backend
    assert "PLAYWRIGHT_BROWSERS_PATH=/tmp/dazah-ms-playwright" in backend
    assert "cp -a /tmp/dazah-ms-playwright/. /home/app/.cache/ms-playwright/" in backend
    assert "ENV PLAYWRIGHT_BROWSERS_PATH" not in backend


def test_backend_development_precompiles_dependencies_before_copying_app() -> None:
    dockerfile = (ROOT / "Dockerfile.dev").read_text(encoding="utf-8")
    backend = dockerfile.split(" AS backend", 1)[1].split("\nFROM ", 1)[0]
    dependency_layers, _, _ = backend.partition("COPY --chown=app:app dazah-backend/")
    assert "uv sync --frozen --group dev --compile-bytecode" in dependency_layers
    assert "PYTHONDONTWRITEBYTECODE=1" in backend


@pytest.mark.parametrize("filename", ["compose.dev.yml", "compose.yml"])
def test_agent_worker_probe_checks_heartbeat_without_importing_app(tmp_path: Path, filename: str) -> None:
    compose = (ROOT / filename).read_text(encoding="utf-8")
    worker = compose.split("\n  agent-worker:\n", 1)[1]
    probe = json.loads(worker.split("test: ", 1)[1].splitlines()[0])
    assert probe[:4] == ["CMD", ".venv/bin/python", "-I", "-c"]
    heartbeat = tmp_path / "worker.ready"
    code = probe[4].replace("'/tmp/dazah-agent-worker.ready'", repr(str(heartbeat)))

    def check() -> int:
        return subprocess.run(
            [sys.executable, "-I", "-c", code], check=False, timeout=10
        ).returncode

    assert check() == 1
    heartbeat.touch()
    assert check() == 0
    stale = time.time() - 61
    os.utime(heartbeat, (stale, stale))
    assert check() == 1


def test_docker_frontend_uses_turbopack_development_command() -> None:
    dockerfile = (ROOT / "Dockerfile.dev").read_text(encoding="utf-8")

    assert 'CMD ["pnpm", "dev", "--hostname", "0.0.0.0", "--port", "3000"]' in dockerfile
    assert 'CMD ["pnpm", "dev:webpack", "--hostname", "0.0.0.0", "--port", "3000"]' not in dockerfile


def test_docker_frontend_installs_dependencies_as_the_runtime_user() -> None:
    dockerfile = (ROOT / "Dockerfile.dev").read_text(encoding="utf-8")
    frontend = dockerfile.split(" AS frontend", 1)[1]

    assert frontend.index("chown node:node /app") < frontend.index("USER node")
    assert frontend.index("USER node") < frontend.index("RUN pnpm install --frozen-lockfile")


def test_native_launcher_preserves_frontend_cache_unless_reset_is_requested() -> None:
    script = (ROOT / "scripts/dev-native.ps1").read_text(encoding="utf-8")

    assert "[switch]$ResetFrontendCache" in script
    assert "if (-not $ResetCache)" in script
    assert "-ResetCache:$ResetFrontendCache" in script
    assert "Remove-Item -LiteralPath $DevDirectory -Recurse -Force" in script


def _tool_environment() -> dict[str, str]:
    return {
        key: os.environ[key]
        for key in (
            "PATH", "SystemRoot", "WINDIR", "TEMP", "TMP", "USERPROFILE",
            "APPDATA", "LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)",
            "ProgramData", "HOME", "HOMEDRIVE", "HOMEPATH",
        ) if key in os.environ
    }


def _render_dev_services(tmp_path: Path, *compose_options: str) -> dict:
    env_file = tmp_path / "synthetic.env"
    env_file.write_text("", encoding="utf-8")
    env = _tool_environment()
    # --env-file controls interpolation; service env_file needs its own override.
    env["DAZAH_ENV_FILE"] = str(env_file)
    result = subprocess.run([
        "docker", "compose", "--env-file", str(env_file), "-f",
        str(ROOT / "compose.dev.yml"), *compose_options, "config", "--no-env-resolution",
        "--format", "json",
    ], cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, "Synthetic development Compose failed"
    return json.loads(result.stdout)["services"]


@pytest.mark.skipif(shutil.which("node") is None, reason="Node unavailable")
def test_frontend_source_mirror():
    subprocess.run(
        ["node", "--test", "scripts/tests/dev-frontend.test.mjs"],
        cwd=ROOT, timeout=30, check=True,
    )


@pytest.mark.skipif(shutil.which("docker") is None, reason="Docker Compose unavailable")
def test_frontend_sees_live_sources_without_a_host_watcher(tmp_path: Path):
    frontend = _render_dev_services(tmp_path)["frontend"]
    assert frontend["command"] == ["node", "/opt/dev-frontend.mjs"]
    assert frontend["init"] is True
    assert "develop" not in frontend
    assert frontend["environment"]["WATCHPACK_POLLING"] == "1500"
    mounts = {mount["target"]: mount for mount in frontend["volumes"]}
    assert mounts.pop("/app/.next")["type"] == "volume"
    script = mounts.pop("/opt/dev-frontend.mjs")
    assert script["read_only"] and Path(script["source"]).resolve() == ROOT / "scripts/dev-frontend.mjs"
    source = mounts.pop("/workspace/src")
    assert source["read_only"] and Path(source["source"]).resolve() == ROOT / "dazah-frontend/src"
    for name in ("public", "next.config.ts", "postcss.config.mjs", "tsconfig.json"):
        mount = mounts.pop(f"/app/{name}")
        assert mount["type"] == "bind" and mount["read_only"]
        assert Path(mount["source"]).resolve() == ROOT / "dazah-frontend" / name
    assert not mounts  # Never shadow image dependencies with host node_modules.


@pytest.mark.skipif(shutil.which("docker") is None, reason="Docker Compose unavailable")
def test_dev_workers_watch_mounted_backend_and_agent_sources(tmp_path: Path):
    services = _render_dev_services(tmp_path, "--profile", "quality-mirror-worker")
    assert services["app"]["environment"]["WATCHFILES_POLL_DELAY_MS"] == "350"
    for name, module in (
        ("agent-worker", "app.modules.agent.worker"),
        ("quality-read-mirror-worker", "app.modules.quality.read_mirror_worker"),
    ):
        worker = services[name]
        assert worker["command"] == [
            ".venv/bin/python", "-m", "app.core.dev_reload", "--worker", module,
        ]
        assert worker["environment"]["WATCHFILES_FORCE_POLLING"] == "true"
        mounts = {v["target"]: v for v in worker["volumes"]}
        for target in ("/app/app", "/dazah-agent-runtime/src"):
            assert mounts[target]["type"] == "bind" and mounts[target]["read_only"]


@pytest.mark.skipif(shutil.which("docker") is None, reason="Docker Compose unavailable")
def test_rendered_dev_stack_cannot_start_an_implicit_migration(tmp_path: Path):
    assert "migrate" not in _render_dev_services(tmp_path)
    services = _render_dev_services(tmp_path, "--profile", "migration")
    migrate = services["migrate"]
    assert migrate["profiles"] == ["migration"]
    assert migrate["restart"] == "no"
    assert migrate.get("stdin_open", False) is False
    assert migrate["entrypoint"] == [".venv/bin/python", "-m", "app.core.dev_migration"]
    assert migrate["command"] == ["check"]
    assert "migrate" not in services["app"]["depends_on"]
    assert services["app"]["depends_on"]["db"]["condition"] == "service_healthy"
    assert services["app"]["command"][-2:] == ["app.core.dev_migration", "serve"]


def test_native_startup_has_no_unconfirmed_migration_branch() -> None:
    script = (ROOT / "scripts/dev-native.ps1").read_text(encoding="utf-8")
    assert '"alembic", "upgrade"' not in script
    assert '"python", "-m", "app.core.dev_migration", "check"' in script
    assert '@("rm", "--force", "migrate")' in script


def _run_dev_launcher(tmp_path, *, migrate=False, approval=None, no_watch=False,
                      legacy="", pending=True):
    shell = shutil.which("pwsh")
    if shell is None:
        pytest.skip("PowerShell unavailable")
    workspace = tmp_path / "workspace"
    (workspace / "scripts").mkdir(parents=True)
    launcher = workspace / "scripts/dev.ps1"
    shutil.copyfile(ROOT / "scripts/dev.ps1", launcher)
    (workspace / ".env.local").write_text("", encoding="utf-8")
    trace = tmp_path / "docker-trace.jsonl"
    plan = {
        "database": "db:5432/development", "current_revision": "old",
        "target_revision": "reviewed", "pending_revisions": ["reviewed"] if pending else [],
        "confirmation": "MIGRATE db:5432/development old reviewed",
    }
    env = _tool_environment()
    env.update(TEST_LAUNCHER=str(launcher), TEST_TRACE=str(trace),
               TEST_PLAN=json.dumps(plan), TEST_LEGACY=legacy,
               TEST_APPROVAL=approval or "", TEST_MIGRATE=str(migrate), TEST_NO_WATCH=str(no_watch))
    # Only the OS shell and the launcher execute. Every Docker operation is
    # captured, including the stdin pipe, without any daemon or real env file.
    code = r'''
function global:docker {
  $NativeArguments = @($args | ForEach-Object { [string]$_ })
  Add-Content -LiteralPath $env:TEST_TRACE -Value (ConvertTo-Json -Compress -InputObject @{ args=$NativeArguments })
  $global:LASTEXITCODE = 0
  if ($NativeArguments[0] -eq 'inspect') {
    if ($env:TEST_LEGACY -eq 'running') { 'true' } else { 'false' }
    return
  }
  if ($NativeArguments -contains 'ps') {
    if ($env:TEST_LEGACY) { 'legacy-migrate' }
    return
  }
  if ($NativeArguments[-1] -eq 'plan') { $env:TEST_PLAN; return }
  if ($NativeArguments[-1] -eq 'upgrade') {
    $Approval = @($input) -join "`n"
    Add-Content -LiteralPath $env:TEST_TRACE -Value (ConvertTo-Json -Compress -InputObject @{ stdin=$Approval })
    return
  }
}
$LaunchArguments = @{ NoBuild=$true }
if ($env:TEST_MIGRATE -eq 'True') { $LaunchArguments.Migrate=$true }
if ($env:TEST_NO_WATCH -eq 'True') { $LaunchArguments.NoWatch=$true }
if ($env:TEST_APPROVAL) { $LaunchArguments.MigrationApproval=$env:TEST_APPROVAL }
try { & $env:TEST_LAUNCHER @LaunchArguments } catch { exit 1 }
'''
    result = subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-Command", code],
        env=env, capture_output=True, text=True, timeout=30,
    )
    events = [json.loads(line) for line in trace.read_text(encoding="utf-8-sig").splitlines()] if trace.exists() else []
    return result, events, plan


def test_default_launcher_removes_legacy_job_without_running_migrations(tmp_path):
    result, events, _ = _run_dev_launcher(tmp_path, legacy="stopped")
    assert result.returncode == 0, result.stderr
    calls = [e["args"] for e in events if "args" in e]
    assert ["rm", "legacy-migrate"] in calls
    assert not any("upgrade" in args or "run" in args for args in calls)
    assert any("up" in args for args in calls)
    assert calls[-1][-2:] == ["up", "-d"]
    assert not any("watch" in args for args in calls)
    assert not any("--volumes" in args or "-v" in args for args in calls)


def test_detached_launcher_does_not_start_a_watcher(tmp_path):
    result, events, _ = _run_dev_launcher(tmp_path, no_watch=True)
    assert result.returncode == 0, result.stderr
    calls = [e["args"] for e in events if "args" in e]
    assert calls[-1][-2:] == ["up", "-d"]
    assert not any("watch" in args for args in calls)


def test_running_legacy_migration_blocks_start_without_killing_it(tmp_path):
    result, events, _ = _run_dev_launcher(tmp_path, legacy="running")
    assert result.returncode != 0
    calls = [e["args"] for e in events if "args" in e]
    assert not any(args[0] in {"rm", "stop", "kill"} or "up" in args for args in calls)


def test_unconfirmed_migration_never_executes_upgrade(tmp_path):
    result, events, _ = _run_dev_launcher(tmp_path, migrate=True, approval="wrong")
    assert result.returncode != 0
    assert not any("upgrade" in event.get("args", []) for event in events)


def test_noninteractive_migration_without_confirmation_is_refused(tmp_path):
    result, events, _ = _run_dev_launcher(tmp_path, migrate=True)
    assert result.returncode != 0
    assert not any("upgrade" in event.get("args", []) for event in events)


def test_confirmed_migration_uses_ephemeral_stdin_and_removes_its_container(tmp_path):
    phrase = "MIGRATE db:5432/development old reviewed"
    result, events, _ = _run_dev_launcher(tmp_path, migrate=True, approval=phrase)
    assert result.returncode == 0, result.stderr
    assert not any("watch" in event.get("args", []) for event in events)
    call = next(event["args"] for event in events if "upgrade" in event.get("args", []))
    assert call[-6:] == ["run", "--rm", "--no-deps", "-T", "migrate", "upgrade"]
    assert "--rm" in call and "-T" in call and "--no-deps" in call
    assert any("--wait" in event.get("args", []) for event in events)
    assert phrase not in call
    assert {"stdin": phrase} in events
    assert any(event.get("args", [])[-2:] == ["migrate", "check"] for event in events)


def test_already_current_database_needs_no_confirmation_or_upgrade(tmp_path):
    result, events, _ = _run_dev_launcher(tmp_path, migrate=True, pending=False)
    assert result.returncode == 0, result.stderr
    assert not any("upgrade" in event.get("args", []) for event in events)


def test_approval_without_explicit_migration_intent_is_refused(tmp_path):
    result, events, _ = _run_dev_launcher(tmp_path, approval="stale-approval")
    assert result.returncode != 0
    assert not events
