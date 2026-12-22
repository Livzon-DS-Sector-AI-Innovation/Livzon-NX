import os
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_schedule_archive_migration_has_a_reviewed_upgrade_path() -> None:
    policy = json.loads((ROOT / "deploy/migration-policy.json").read_text(encoding="utf-8"))
    entry, = (item for item in policy["transitions"] if item["to_revision"] == "d9ce37b640a1")
    assert entry["from_revision"] == "9c4e7a2d61bf"
    assert entry["backward_compatible"] is True
    assert not entry.get("forward_only")
    path, heading = entry["review_reference"].split("#", 1)
    assert f"### {heading}" in (ROOT / path).read_text(encoding="utf-8")


def test_reviewed_release_binds_database_plan_before_cutover() -> None:
    script = (ROOT / "scripts/deploy-production-remote.sh").read_text(encoding="utf-8")
    branch = script.split("deploy-reviewed-if-current|rollback-reviewed-if-current)", 1)[1].split(";;", 1)[0]
    assert branch.index('check_expected_version "$5"') < branch.index('APPROVED_PLAN="$6"')
    assert 'switch_version "${action%-reviewed-if-current}" "$2" "$3"' in branch
    release = script.split("apply_release() {", 1)[1].split("switch_version() {", 1)[0]
    guard = release.index('"$APPROVED_PLAN" != "$before:$target"')
    assert release.index("target=") < guard < release.index("backup_current_files")
    assert release.index("release_event drain") < release.index("release_event migrate")
    assert release.index("release_event start_services") < release.index("release_event verify_and_open")


def test_reviewed_progress_is_opt_in() -> None:
    script = (ROOT / "scripts/deploy-production-remote.sh").read_text(encoding="utf-8")
    event = script.split("release_event() {", 1)[1].split("\n}", 1)[0]
    assert 'APPROVED_PLAN=""' in script
    assert 'if [[ -n "$APPROVED_PLAN" ]]' in event
    assert '{"protocol":1,"phase":"%s"}' in event


@pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="Linux shell guard")
def test_reviewed_deploy_rejects_migration_drift_before_any_cutover() -> None:
    script = (ROOT / "scripts/deploy-production-remote.sh").read_text(encoding="utf-8")
    functions = "\n".join(
        re.search(rf"{name}\(\) \{{.*?\n\}}", script, re.DOTALL).group()
        for name in ("release_event", "apply_release")
    )
    shell = f"""
set -eu
APPROVED_PLAN=old:approved
CONTROL_SCRIPT=unused
resolve_release_tar() {{ :; }}
require_file() {{ :; }}
python3() {{ :; }}
load_release_images() {{ :; }}
database_revision() {{ printf old; }}
preflight_release() {{ printf changed; }}
fail() {{ printf '%s' "$*" >&2; return 1; }}
{functions}
apply_release v2 release v1 deploy
"""
    result = subprocess.run(["bash", "-c", shell], capture_output=True, text=True)
    assert result.returncode != 0
    assert "审批记录不符" in result.stderr
    assert json.loads(result.stdout) == {"protocol": 1, "phase": "preflight"}


def test_manual_release_defaults_to_current_production_site() -> None:
    local = (ROOT / "scripts/deploy-production.ps1").read_text(encoding="utf-8")
    assert re.search(r"\[string\]\$Server\s*=\s*'192\.168\.40\.251'", local)
    assert re.search(r"\[string\]\$PublicHost\s*=\s*'192\.168\.40\.251'", local)
    assert re.search(r"\[string\]\$SshUser\s*=\s*'livzon'", local)


def test_manual_release_defaults_to_three_minute_notice() -> None:
    local = (ROOT / "scripts/deploy-production.ps1").read_text(encoding="utf-8")
    remote = (ROOT / "scripts/deploy-production-remote.sh").read_text(encoding="utf-8")
    assert re.search(r"\[int\]\$NoticeSeconds\s*=\s*180\b", local)
    assert 'NOTICE_SECONDS="${4:-180}"' in remote


def test_nginx_uses_dynamic_docker_dns_for_application_upstreams() -> None:
    config = (ROOT / "deploy/nginx.default.conf.template").read_text(encoding="utf-8")

    assert "resolver 127.0.0.11 valid=5s ipv6=off;" in config
    assert "zone app_upstream 64k;" in config
    assert "server app:8000 resolve;" in config
    assert "zone frontend_upstream 64k;" in config
    assert "server frontend:3000 resolve;" in config
    assert "proxy_pass http://app_upstream;" in config
    assert "proxy_pass http://frontend_upstream;" in config
    assert "proxy_pass http://app:8000" not in config
    assert "proxy_pass http://frontend:3000" not in config


def test_client_ip_is_sanitized_at_edge_and_trusted_only_from_proxy_networks() -> None:
    for template in ("nginx.default.conf.template", "nginx.http.conf.template"):
        config = (ROOT / "deploy" / template).read_text(encoding="utf-8")
        assert config.count("proxy_set_header X-Forwarded-For $remote_addr;") == 2
        assert "$proxy_add_x_forwarded_for" not in config

    for filename in ("compose.yml", "compose.dev.yml"):
        config = (ROOT / filename).read_text(encoding="utf-8")
        # Check the app environment, rather than an unrelated service.
        app = config.split("\n  app:\n", 1)[1].split("\n  agent-worker:", 1)[0]
        assert (
            "FORWARDED_ALLOW_IPS: "
            "${FORWARDED_ALLOW_IPS:-127.0.0.1,::1,172.16.0.0/12}"
        ) in app

    for filename in (".env.example", ".env.local.example"):
        config = (ROOT / filename).read_text(encoding="utf-8")
        assert "FORWARDED_ALLOW_IPS=127.0.0.1,::1,172.16.0.0/12" in config


def test_nginx_injects_page_context_from_referer() -> None:
    """nginx 直连后端时必须补齐前端 proxy.ts 的页面上下文注入。

    后端页面权限体系（共享业务接口）依赖 X-Dazah-Page-Path 解析 page_key；
    缺失该头时管理员调用多页面共享接口会收到 400，页面组件静默隐藏。
    """
    for template in (
        ROOT / "deploy/nginx.default.conf.template",
        ROOT / "deploy/nginx.http.conf.template",
    ):
        config = template.read_text(encoding="utf-8")

        assert 'map "$scheme://$http_host|$http_referer" $dazah_referer_page_path' in config
        assert "map $http_x_dazah_page_path $dazah_page_path" in config
        assert "default $http_x_dazah_page_path;" in config
        assert "'' $dazah_referer_page_path;" in config
        # 显式上下文与同源 Referer 均缺失时不发送页面路径头。
        assert "default '';" in config
        # 只取 path，剥离 query 与 fragment，与 proxy.ts 的 URL 解析一致
        assert "(/[^?#]*)" in config
        # 注入必须位于 server 级：location 内出现任何 proxy_set_header 都会
        # 整组覆盖继承，/api/ 自身不能声明（否则丢失 Host/X-Forwarded-*）
        header = "proxy_set_header X-Dazah-Page-Path $dazah_page_path;"
        assert config.count(header) == 1
        backend_server = config.index("client_max_body_size 100m;")
        assert backend_server < config.index(header) < config.index("location /api/ {")
        assert "proxy_set_header X-Dazah-Page-Key" not in config


def test_deploy_recreates_nginx_and_runs_proxy_smoke_checks() -> None:
    script = (ROOT / "scripts/deploy-production-remote.sh").read_text(encoding="utf-8")

    assert "recreate_nginx()" in script
    assert "--no-deps --force-recreate nginx" in script
    assert "single-file bind mount" in script
    assert "verify_proxy_routes()" in script
    assert "for path in health login" in script
    assert '"http://127.0.0.1/$path"' in script
    assert '"https://127.0.0.1/$path"' in script
    assert "--location" in script
    assert "--max-time 5" in script
    assert "deadline=$((SECONDS + 30))" in script
    assert "recreate_nginx >/dev/null" in script


@pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="Linux shell guard")
@pytest.mark.parametrize("failure", ["", "agent-worker", "app-health"])
def test_wait_for_healthy_checks_current_services(tmp_path, failure):
    script = (ROOT / "scripts/deploy-production-remote.sh").read_text(encoding="utf-8")
    function = re.search(r"wait_for_healthy\(\) \{.*?\n\}", script, re.DOTALL).group()
    edge_compose = tmp_path / "compose.edge.yml"
    edge_compose.touch()
    shell = f'''
EDGE_COMPOSE_FILE='{edge_compose}'
compose() {{
 if [[ "$*" == 'ps -q '* ]]; then printf '%s' "$3"; fi
}}
docker() {{
 if [[ "$3" == *State.Status* ]]; then printf 'running';
 elif [[ "${{@: -1}}" == '{failure}' ]]; then printf 'unhealthy';
 elif [[ "${{@: -1}}" == nginx ]]; then printf 'none';
 else printf 'healthy'; fi
}}
curl() {{ [[ "${{@: -1}}" == http://127.0.0.1:8000/health && '{failure}' != app-health ]]; }}
sleep() {{ SECONDS=100; }}
{function}
wait_for_healthy 30
'''
    result = subprocess.run(["bash", "-c", shell], capture_output=True, text=True)
    assert result.returncode == (1 if failure else 0), result.stderr


@pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="Linux shell guard")
@pytest.mark.parametrize("store,configured,missing,expected_status,expected_checks", [
    ("/data/dazah/releases", "/opt/dazah/releases", False, 1, "checked"),
    ("/data/dazah/releases", "/opt/dazah/releases", True, 1, "checked"),
    ("", "/data/dazah/releases", True, 1, "checked"),
    ("/opt/dazah/releases", "/opt/dazah/releases", False, 0, ""),
])
def test_archive_mount_failure_blocks_data_disk_store(tmp_path, store, configured, missing, expected_status, expected_checks):
    script = (ROOT / "scripts/deploy-production-remote.sh").read_text(encoding="utf-8")
    function = re.search(r"check_release_store\(\) \{.*?\n\}", script, re.DOTALL).group()
    marker = tmp_path / "checks"
    shell = f'''
readlink() {{ if [[ "$1" == -f && '{missing}' == True ]]; then return 1; fi; printf '%s\\n' '{store}'; }}
require_file() {{ return 0; }}
python3() {{ printf 'checked' > '{marker}'; return 1; }}
ROOT_DIR=/opt/dazah/current
RELEASE_DIR={configured}
{function}
check_release_store
'''
    result = subprocess.run(["bash", "-c", shell], capture_output=True, text=True)
    assert result.returncode == expected_status
    assert (marker.read_text() if marker.exists() else "") == expected_checks


@pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="Linux shell guard")
@pytest.mark.parametrize("verified", [False, True])
def test_failed_verification_cannot_remove_maintenance_marker(tmp_path, verified):
    script = (ROOT / "scripts/deploy-production-remote.sh").read_text(encoding="utf-8")
    function = re.search(r"maintenance_off\(\) \{.*?\n\}", script, re.DOTALL).group()
    public = tmp_path / "public"
    public.mkdir()
    marker = public / "maintenance"
    marker.touch()
    shell = f'''
MAINTENANCE_DIR='{public}'
CONTROL_SCRIPT=unused
require_file() {{ return 0; }}
python3() {{ return {0 if verified else 1}; }}
log() {{ :; }}
{function}
maintenance_off
'''
    result = subprocess.run(["bash", "-c", shell], capture_output=True, text=True)
    assert result.returncode == (0 if verified else 1)
    assert marker.exists() is not verified


def test_release_bundles_gate_and_checks_before_reopening():
    wrapper = (ROOT / "scripts/deploy-production.ps1").read_text(encoding="utf-8")
    remote = (ROOT / "scripts/deploy-production-remote.sh").read_text(encoding="utf-8")
    for file in ("nginx-maintenance.conf", "nginx-capacity.conf", "migration-policy.json"):
        assert file in wrapper
    switch = re.search(r"switch_version\(\) \{.*?\n\}", remote, re.DOTALL).group()
    apply = re.search(r"apply_release\(\) \{.*?\n\}", remote, re.DOTALL).group()
    assert switch.index("validate_maintenance_release") < switch.index("apply_release")
    operations = ("release-preflight", "load_release_images", "preflight_release", "backup_current_files", "prepare-release",
                  "quiesce_traffic", "stage_release_compose", "migrate_release", "verify_proxy_routes",
                  "maintenance_off", "write_success_marker")
    assert [apply.index(op) for op in operations] == sorted(apply.index(op) for op in operations)


@pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="Linux shell guard")
@pytest.mark.parametrize("action", ["deploy", "rollback", "preflight"])
def test_preflight_and_online_drain_refusal_do_not_change_live_release(tmp_path, action):
    script = (ROOT / "scripts/deploy-production-remote.sh").read_text(encoding="utf-8")
    functions = "\n".join(re.search(rf"{name}\(\) \{{.*?\n\}}", script, re.DOTALL).group()
                          for name in ("release_event", "apply_release", "switch_version"))
    env_file = tmp_path / ".env"
    env_file.write_text("DAZAH_VERSION=v1\n")
    shell = f'''
set -Eeuo pipefail
ENV_FILE='{env_file}'
COMPOSE_FILE='compose.yml'
CONTROL_SCRIPT='controller.py'
NOTICE_SECONDS=0
APPROVED_PLAN=""
log() {{ :; }}
validate_version() {{ :; }}
check_release_store() {{ :; }}
require_file() {{ :; }}
validate_maintenance_release() {{ :; }}
current_version() {{ printf 'v1'; }}
backup_current_files() {{ touch '{tmp_path / "config-backup"}'; printf 'backup'; }}
resolve_release_tar() {{ printf 'archive'; }}
load_release_images() {{ printf 'images\\n'; }}
database_revision() {{ printf 'old'; }}
preflight_release() {{ printf 'plan\\n' >&2; printf 'new'; }}
python3() {{ printf '%s\\n' "$2"; [[ "$2" != prepare-release ]]; }}
quiesce_traffic() {{ printf 'unexpected quiesce\\n'; }}
set_version() {{ printf 'DAZAH_VERSION=%s\\n' "$1" > "$ENV_FILE"; }}
{functions}
switch_version {action} v2 release
'''
    result = subprocess.run(["bash", "-c", shell], capture_output=True, text=True)
    assert result.stderr == "plan\n"
    calls = ["release-preflight", "images"]
    if action == "preflight":
        assert result.returncode == 0
        assert not (tmp_path / "config-backup").exists()
    else:
        assert result.returncode == 1
        assert (tmp_path / "config-backup").exists()
        calls.append("prepare-release")
    assert result.stdout.splitlines() == calls
    assert env_file.read_text() == "DAZAH_VERSION=v1\n"


@pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="Linux shell guard")
@pytest.mark.parametrize("action", ["preflight-if-current", "deploy-if-current", "rollback-if-current",
                                    "preflight-forward-if-current", "deploy-forward-if-current"])
def test_remote_release_rejects_stale_current_version_before_reading_candidate(tmp_path, action):
    (tmp_path / ".env").write_text("DAZAH_VERSION=actual-release\n")
    forward_plan = ["old:new"] if "-forward-" in action else []
    result = subprocess.run(
        ["bash", str(ROOT / "scripts/deploy-production-remote.sh"), action,
         "candidate", str(tmp_path / "missing-candidate"), "180", "expected-release", *forward_plan],
        env={**os.environ, "DAZAH_DEPLOY_ROOT": str(tmp_path),
             "DAZAH_DEPLOY_LOCK": str(tmp_path / "deploy.lock"), "DAZAH_ALLOW_UNPRIVILEGED": "1"},
        capture_output=True, text=True,
    )
    assert result.returncode != 0
    assert "当前部署版本已变化" in result.stderr
    assert "缺少文件" not in result.stderr


@pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="Linux shell guard")
def test_verify_checks_images_from_the_active_compose_configuration(tmp_path):
    script = (ROOT / "scripts/deploy-production-remote.sh").read_text(encoding="utf-8")
    functions = "\n".join(re.search(rf"{name}\(\) \{{.*?\n\}}", script, re.DOTALL).group()
                          for name in ("verify", "verify_compose_images"))
    calls = tmp_path / "image-checks"
    shell = f'''
set -Eeuo pipefail
ENV_FILE=unused
COMPOSE_FILE=unused
CONTROL_SCRIPT=unused
require_file() {{ :; }}
compose() {{ if [[ "$2" == --images ]]; then printf 'app:test\\nfrontend:test\\n'; fi; }}
docker() {{ printf '%s\\n' "$*" >> '{calls}'; }}
wait_for_healthy() {{ :; }}
check_nginx() {{ :; }}
verify_proxy_routes() {{ :; }}
python3() {{ :; }}
current_version() {{ printf 'test'; }}
log() {{ :; }}
{functions}
verify
'''
    result = subprocess.run(["bash", "-c", shell], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert calls.read_text().splitlines() == ["image inspect app:test", "image inspect frontend:test"]


@pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="Linux shell guard")
@pytest.mark.parametrize("head,before,approved,drift,forward_plan,expected", [
    ("same", "same", False, False, "", 0),
    ("new", "old", False, False, "", 1),
    ("new", "old", True, False, "", 0),
    ("new", "old", True, True, "", 1),
    ("new\nother", "old", True, False, "", 1),
    ("f9a3d5c7e1b2", "4bd62e5d78a1", None, False, "", 0),
    ("f9a3d5c7e1b2", "e7c2a9f4b6d8", None, False, "", 1),
    ("4a78c37fb128", "5782405bdc8b", None, False, "", 1),
    ("4a78c37fb128", "5782405bdc8b", None, False, "5782405bdc8b:4a78c37fb128", 0),
    ("4a78c37fb128", "5782405bdc8b", None, False, "5782405bdc8b:other", 1),
    ("3db04b72c161", "4a78c37fb128", None, False, "", 1),
    ("3db04b72c161", "4a78c37fb128", None, False, "4a78c37fb128:3db04b72c161", 0),
    ("3db04b72c161", "4a78c37fb128", None, False, "4a78c37fb128:other", 1),
    ("9c4e7a2d61bf", "3db04b72c161", None, False, "", 1),
    ("9c4e7a2d61bf", "3db04b72c161", None, False, "3db04b72c161:9c4e7a2d61bf", 0),
    ("9c4e7a2d61bf", "3db04b72c161", None, False, "3db04b72c161:other", 1),
    ("d9ce37b640a1", "9c4e7a2d61bf", None, False, "", 0),
    ("d9ce37b640a1", "9c4e7a2d61bf", None, True, "", 1),
    ("d9ce37b640a1", "9c4e7a2d61bf", None, False, "9c4e7a2d61bf:d9ce37b640a1", 1),
    ("d9ce37b640a1", "3db04b72c161", None, False, "", 1),
    ("d9ce37b640a1", "3db04b72c161", None, False, "3db04b72c161:9c4e7a2d61bf", 1),
    ("3b7f1a2c5e40", "c7e3a1b9d5f2", None, False, "c7e3a1b9d5f2:3b7f1a2c5e40", 1),
])
def test_migration_preconditions_block_writers_before_unapproved_change(
    tmp_path, head, before, approved, drift, forward_plan, expected
):
    script = (ROOT / "scripts/deploy-production-remote.sh").read_text(encoding="utf-8")
    functions = "\n".join(re.search(rf"{name}\(\) \{{.*?\n\}}", script, re.DOTALL).group()
                          for name in ("database_revision", "preflight_release", "quiesce_traffic", "migrate_release"))
    if approved is None:
        policy = json.loads((ROOT / "deploy/migration-policy.json").read_text(encoding="utf-8"))
    else:
        policy = {"transitions": [{"from_revision": "old", "to_revision": "new", "backward_compatible": approved,
                                  "review_reference": "test review"}]}
    (tmp_path / "migration-policy.json").write_text(json.dumps(policy))
    revision = tmp_path / "revision"
    revision.write_text(before)
    calls = tmp_path / "calls"
    shell = f'''
ROOT_DIR='{tmp_path}'
CONTROL_SCRIPT='{ROOT / "scripts/cd/controller.py"}'
COMPOSE_FILE='{tmp_path / "compose.yml"}'
require_file() {{ return 0; }}
check_nginx() {{ return 0; }}
fail() {{ return 1; }}
curl() {{ printf '503'; }}
python3() {{ if [[ "$1" == "$CONTROL_SCRIPT" && ( "$2" == drain || "$2" == resume-work ) ]]; then printf '%s\n' "$2" >> '{calls}'; return 0; fi; command python3 "$@"; }}
verify_compose_images() {{ return 0; }}
compose_with_files() {{
 [[ "$DAZAH_VERSION" == v2 ]] || return 1
 if [[ "$*" == *--entrypoint* ]]; then printf '%s' '{head}'; fi
 return 0
}}
compose() {{
 if [[ "$1" == exec ]]; then cat '{revision}'; return 0; fi
 printf '%s\\n' "$*" >> '{calls}'
 if [[ "$1" == run ]]; then printf '%s' "${{@: -1}}" > '{revision}'; fi
}}
{functions}
before="$(database_revision)"
target="$(preflight_release v2 '{tmp_path}' "$before" '{forward_plan}')" || exit 1
if [[ '{drift}' == True ]]; then printf 'drift' > '{revision}'; fi
quiesce_traffic "$before" || exit 1
migrate_release "$target"
'''
    result = subprocess.run(["bash", "-c", shell], capture_output=True, text=True)
    assert result.returncode == expected, result.stderr
    operations = calls.read_text() if calls.exists() else ""
    if expected:
        assert operations == ("drain\n" if drift else "")
        assert revision.read_text() == ("drift" if drift else before)
    else:
        assert "stop --timeout 120 agent-worker app frontend" in operations
        assert f"migrate .venv/bin/alembic upgrade {head}" in operations
        assert revision.read_text() == head
        assert operations.index("upgrade") < operations.index("resume-work")


@pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="Linux shell guard")
@pytest.mark.parametrize("restored_revision", ["old", "wrong", "restore-failed"])
def test_forward_migration_restores_final_backup_before_upgrade(tmp_path, restored_revision):
    script = (ROOT / "scripts/deploy-production-remote.sh").read_text(encoding="utf-8")
    functions = "\n".join(
        re.search(rf"{name}\(\) [{{(].*?\n[}})]", script, re.DOTALL).group()
        for name in ("verify_forward_backup", "migrate_release")
    )
    calls = tmp_path / "calls"
    shell = f'''
set -Eeuo pipefail
CONTROL_SCRIPT=unused
fake_revision=old
database_revision() {{ printf '%s' "$fake_revision"; }}
compose() {{
 case "$1" in
   ps) printf 'db';;
   exec) printf 'stopped database backup';;
   stop) printf 'app-stop\\n' >> '{calls}';;
   run) printf 'upgrade\\n' >> '{calls}'; fake_revision=new;;
 esac
}}
docker() {{
 case "$1" in
   inspect) printf 'sha256:%064d' 0;;
   run) [[ "$*" == *'--network none'* && "$*" == *'--rm --pull never'* ]];;
   stop) printf 'restore-cleanup\\n' >> '{calls}';;
   exec)
     if [[ "$*" == *pg_restore* ]]; then
       grep -qx 'stopped database backup'; printf 'restore\\n' >> '{calls}'
       [[ '{restored_revision}' != restore-failed ]]
     elif [[ "$*" == *psql* ]]; then
       printf '%s' '{restored_revision}'
     fi;;
 esac
}}
python3() {{ printf 'resume\\n' >> '{calls}'; }}
timeout() {{ shift; "$@"; }}
fail() {{ return 1; }}
log() {{ :; }}
{functions}
migrate_release new old '{tmp_path}'
'''
    result = subprocess.run(["bash", "-c", shell], capture_output=True, text=True)
    assert result.returncode == (0 if restored_revision == "old" else 1), result.stderr
    expected = ["app-stop", "restore", "restore-cleanup"]
    if restored_revision == "old":
        expected.extend(["upgrade", "resume"])
        assert (tmp_path / "database-restore-verified").read_text().strip() == "old"
    else:
        assert not (tmp_path / "database-restore-verified").exists()
    assert calls.read_text().splitlines() == expected


@pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="Linux shell guard")
@pytest.mark.parametrize("forward_plan", ["", "old:new"])
def test_failed_forward_release_does_not_restart_the_old_application(forward_plan):
    script = (ROOT / "scripts/deploy-production-remote.sh").read_text(encoding="utf-8")
    function = 'APPROVED_PLAN=""\n' + "\n".join(
        re.search(rf"{name}\(\) \{{.*?\n\}}", script, re.DOTALL).group()
        for name in ("release_event", "apply_release")
    )
    shell = f'''
CONTROL_SCRIPT=unused
NOTICE_SECONDS=180
resolve_release_tar() {{ :; }}
require_file() {{ :; }}
python3() {{ :; }}
load_release_images() {{ :; }}
database_revision() {{ printf old; }}
preflight_release() {{ printf new; }}
backup_current_files() {{ printf recovery-point; }}
quiesce_traffic() {{ :; }}
stage_release_compose() {{ :; }}
set_version() {{ :; }}
compose() {{ [[ "$1" == config ]]; }}
migrate_release() {{ printf 'migration %s %s %s\\n' "$1" "$2" "$3"; }}
restore_after_failed_change() {{ printf 'restart old app\\n'; }}
maintenance_off() {{ printf 'reopened\\n'; }}
fail() {{ printf '%s\\n' "$*" >&2; return 1; }}
log() {{ :; }}
{function}
apply_release v2 release v1 deploy '{forward_plan}'
'''
    result = subprocess.run(["bash", "-c", shell], capture_output=True, text=True)
    assert result.returncode == 1
    if forward_plan:
        assert result.stdout.splitlines() == ["migration new old recovery-point"]
        assert "recovery-point" in result.stderr
    else:
        assert result.stdout.splitlines() == ["migration new old ", "restart old app"]


def test_production_frontend_cannot_be_republished_by_old_bind_host_setting():
    compose = (ROOT / "compose.yml").read_text(encoding="utf-8")
    frontend = re.search(
        r"^  frontend:\n(.*?)(?=^\S|^  \w|\Z)", compose, re.M | re.S
    ).group(1)
    assert "${FRONTEND_BIND_HOST" not in frontend
    assert '"127.0.0.1:${FRONTEND_PORT:-3000}:3000"' in frontend


@pytest.mark.skipif(
    shutil.which("docker") is None, reason="Docker Compose not installed"
)
@pytest.mark.parametrize("legacy_host", ["", "0.0.0.0", "::", "192.0.2.10"])
def test_rendered_production_ports_ignore_legacy_wildcard_env(tmp_path, legacy_host):
    compose = (ROOT / "compose.yml").read_text(encoding="utf-8")
    required = set(re.findall(r"\$\{([A-Z0-9_]+):\?", compose))
    env_file = tmp_path / "synthetic.env"
    env_file.write_text(
        "\n".join(f"{name}=synthetic" for name in required), encoding="utf-8"
    )
    env = {
        name: os.environ[name]
        for name in (
            "PATH",
            "SystemRoot",
            "WINDIR",
            "TEMP",
            "TMP",
            "USERPROFILE",
            "APPDATA",
            "LOCALAPPDATA",
            "ProgramFiles",
            "ProgramFiles(x86)",
            "ProgramData",
            "HOME",
            "HOMEDRIVE",
            "HOMEPATH",
        )
        if name in os.environ
    }
    env["FRONTEND_BIND_HOST"] = legacy_host
    # --env-file controls interpolation; service env_file needs its own override.
    env["DAZAH_ENV_FILE"] = str(env_file)
    result = subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            str(env_file),
            "-f",
            str(ROOT / "compose.yml"),
            "-f",
            str(ROOT / "deploy/compose.edge.yml"),
            "config",
            "--no-env-resolution",
            "--format",
            "json",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, "Synthetic Compose configuration failed"
    ports = json.loads(result.stdout)["services"]["frontend"]["ports"]
    assert all(port["host_ip"] == "127.0.0.1" for port in ports)
