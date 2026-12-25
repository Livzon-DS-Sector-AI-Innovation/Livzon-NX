"""Safety boundaries of the single-host controller, without a live Docker daemon."""
import contextlib
import datetime as dt
import importlib.util
import json
import os
import stat
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

PATH = Path(__file__).parents[1] / "cd" / "controller.py"
SPEC = importlib.util.spec_from_file_location("cd_controller", PATH)
cd = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cd)


def evidence():
    candidate = {"sha": "a" * 40, "repository": "org/repo", "run_id": 1}
    branch = {"commit": {"sha": candidate["sha"]}, "protected": True}
    run = {"head_sha": candidate["sha"], "head_branch": "main", "event": "push",
           "path": ".github/workflows/ci.yml", "repository": {"full_name": "org/repo"},
           "conclusion": "success"}
    return candidate, branch, run, [{"name": "CI Gate", "conclusion": "success"}]


def test_successful_protected_main():
    assert cd.validate_candidate(*evidence()) == "a" * 40


@pytest.mark.parametrize("change", ["pr", "branch", "old", "unprotected", "missing", "failure", "cancelled", "foreign"])
def test_reject_untrusted_or_unverified_candidate(change):
    candidate, branch, run, jobs = evidence()
    if change == "pr":
        run["event"] = "pull_request"
    elif change == "branch":
        run["head_branch"] = "dev"
    elif change == "old":
        branch["commit"]["sha"] = "b" * 40
    elif change == "unprotected":
        branch["protected"] = False
    elif change == "missing":
        jobs.clear()
    elif change == "foreign":
        run["repository"]["full_name"] = "other/repo"
    else:
        jobs[0]["conclusion"] = change
    with pytest.raises(cd.Refused):
        cd.validate_candidate(candidate, branch, run, jobs)


@pytest.mark.parametrize("hour,minute,allowed,switch", [(1, 59, False, False), (2, 0, True, False), (4, 30, False, True), (4, 59, True, False), (5, 0, False, False)])
def test_shanghai_window(hour, minute, allowed, switch):
    now = dt.datetime(2026, 9, 9, hour, minute, tzinfo=dt.timezone(dt.timedelta(hours=8)))
    assert cd.in_window(now, switch=switch) is allowed


def test_disabled_scheduler_never_contacts_docker_or_github(tmp_path, monkeypatch):
    control = cd.Controller({"data_root": str(tmp_path), "current": str(tmp_path), "state_dir": str(tmp_path / "state"), "enabled": False})
    monkeypatch.setattr(cd, "command", lambda *a, **k: pytest.fail("unexpected operation"))
    control.schedule()
    assert "deployment_disabled" in (control.state_dir / "events.jsonl").read_text()


@pytest.mark.parametrize("case", ["valid", "wrong_uuid", "stacked", "missing", "subdirectory", "wrong_device", "not_block"])
def test_effective_data_mount_identity(tmp_path, monkeypatch, case):
    control = cd.Controller({"data_root": "/data/dazah", "data_uuid": "expected", "current": str(tmp_path), "state_dir": str(tmp_path)})
    mount = {"target": "/data", "source": "/dev/sdb1", "fstype": "ext4", "uuid": "expected", "fsroot": "/"}
    mounts = [mount]
    if case == "wrong_uuid":
        mount["uuid"] = "other"
    elif case == "stacked":
        mounts.append({"target": "/data", "source": "tmpfs", "fstype": "tmpfs", "uuid": None, "fsroot": "/"})
    elif case == "missing":
        mounts = []
    elif case == "subdirectory":
        mount["fsroot"] = "/another-directory"
    def mount_inventory(args, **kwargs):
        if "--json" in args:
            return json.dumps({"filesystems": mounts})
        return "\n".join(item.get("uuid") or "" for item in mounts).strip()

    monkeypatch.setattr(cd, "command", mount_inventory)
    original_stat, original_resolve = Path.stat, Path.resolve

    def mount_stat(path, *args, **kwargs):
        if path == Path("/data"):
            return SimpleNamespace(st_dev=123)
        if path == Path("/dev/sdb1"):
            return SimpleNamespace(st_rdev=456 if case == "wrong_device" else 123,
                                   st_mode=stat.S_IFREG if case == "not_block" else stat.S_IFBLK)
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", mount_stat)
    monkeypatch.setattr(Path, "resolve", lambda path, *a, **k: path if path == Path("/data/dazah") else original_resolve(path, *a, **k))
    if case == "valid":
        control.mount_check()
    else:
        with pytest.raises(cd.Refused, match="UUID or effective mount"):
            control.mount_check()


def test_malformed_mount_inventory_fails_closed(tmp_path, monkeypatch):
    control = cd.Controller({"data_root": "/data/dazah", "data_uuid": "expected", "current": str(tmp_path), "state_dir": str(tmp_path)})
    monkeypatch.setattr(cd, "command", lambda *a, **k: "wrong-disk")
    with pytest.raises(cd.Refused, match="UUID or effective mount"):
        control.mount_check()


def test_ssh_build_proxy_checks_tunnel_and_scopes_worker_arguments(monkeypatch):
    requests = []

    def open_request(request, timeout):
        requests.append((request.full_url, request.get_method(), timeout))
        return contextlib.nullcontext(SimpleNamespace(status=200))

    opener = SimpleNamespace(open=open_request)
    handlers = []
    monkeypatch.setattr(cd.urllib.request, "build_opener", lambda handler: handlers.append(handler) or opener)
    result, args = cd.build_network(True)
    assert result is opener
    assert handlers[0].proxies == {"http": "http://127.0.0.1:17897", "https": "http://127.0.0.1:17897"}
    assert requests == [("https://github.com/", "HEAD", 10)]
    assert args == [item for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")
                    for item in ("--opt", f"build-arg:{name}=http://127.0.0.1:17898")]


def test_disabled_build_proxy_does_not_probe_network(monkeypatch):
    opener = SimpleNamespace(open=lambda *a, **k: pytest.fail("unexpected network probe"))
    monkeypatch.setattr(cd.urllib.request, "build_opener", lambda: opener)
    assert cd.build_network(False) == (opener, [])


@pytest.mark.parametrize("value", ["true", 1, None])
def test_build_proxy_rejects_non_boolean_settings(value):
    with pytest.raises(cd.Refused, match="boolean"):
        cd.build_network(value)


def test_unavailable_ssh_proxy_leaves_no_partial_build_directory(tmp_path, monkeypatch):
    control = cd.Controller({"data_root": str(tmp_path), "current": str(tmp_path),
                             "state_dir": str(tmp_path / "state"), "ssh_build_proxy": True})
    sha = "a" * 40
    monkeypatch.setattr(control, "verify_candidate", lambda candidate: sha)
    monkeypatch.setattr(control, "mount_check", lambda: None)
    monkeypatch.setattr(cd.shutil, "disk_usage", lambda path: SimpleNamespace(free=100 * 1024**3))
    original_read = Path.read_text
    monkeypatch.setattr(Path, "read_text", lambda path, *a, **k: "MemAvailable: 4194304 kB" if path == Path("/proc/meminfo") else original_read(path, *a, **k))

    def unavailable(*args, **kwargs):
        raise OSError("private connection details must not escape")

    monkeypatch.setattr(cd.urllib.request, "build_opener", lambda *args: SimpleNamespace(open=unavailable))
    with pytest.raises(cd.Refused, match="SSH build proxy unavailable; postpone build"):
        control.build({"sha": sha})
    assert not (tmp_path / "work" / sha).exists()
    assert not control.state_file.exists()


def test_maintenance_prevents_watchdog_interference(tmp_path, monkeypatch):
    control = cd.Controller({"data_root": str(tmp_path), "current": str(tmp_path), "state_dir": str(tmp_path)})
    cd.atomic_json(control.state_file, {"phase": "migrating"})
    monkeypatch.setattr(cd, "command", lambda *a, **k: pytest.fail("must not restart during migration"))
    control.watchdog()


def test_digest_and_atomic_state(tmp_path):
    target = tmp_path / "state.json"
    cd.atomic_json(target, {"phase": "backup"})
    assert cd.read_json(target)["phase"] == "backup"
    first = cd.digest(target)
    cd.atomic_json(target, {"phase": "migrating"})
    assert cd.digest(target) != first


@pytest.mark.parametrize("entry", ["../escape", "/absolute", "symlink"])
def test_restore_archive_rejects_unsafe_members(tmp_path, monkeypatch, entry):
    import tarfile
    archive = tmp_path / "backup.tar.gz"
    with tarfile.open(archive, "w:gz") as package:
        item = tarfile.TarInfo(entry)
        if entry == "symlink":
            item.type = tarfile.SYMTYPE
            item.linkname = "/etc"
        package.addfile(item)
    monkeypatch.setattr(cd, "command", lambda *a, **kw: pytest.fail("unsafe archive must never be extracted"))
    with pytest.raises(cd.Refused, match="unsafe"):
        cd.restore_archive(archive, tmp_path / "restored")


def test_site_checksums_and_compose_ignore_the_retired_cd_overlay(tmp_path, monkeypatch):
    """compose.single-host.yml belonged to the retired CD flow; the manual release
    only ships compose.yml and compose.edge.yml, so neither the verified site
    surface nor the compose invocation may still depend on it."""
    control, _ = deployment_control(tmp_path, monkeypatch)
    for name in ("compose.yml", "compose.edge.yml", ".env", "compose.single-host.yml"):
        (control.current / name).write_text("fixture")

    checksums = control.site_checksums()
    assert "compose.single-host.yml" not in checksums
    assert set(checksums) == {"compose.yml", "compose.edge.yml", ".env"}

    argv: list[list[str]] = []
    monkeypatch.setattr(cd, "command", lambda args, **kwargs: argv.append(args) or "")
    control.compose("ps")
    assert ["-f", str(control.current / "compose.single-host.yml")] not in [
        argv[0][index:index + 2] for index in range(len(argv[0]) - 1)
    ]
    assert any(str(control.current / "compose.edge.yml") == value for value in argv[0])


def deployment_control(tmp_path, monkeypatch):
    current = tmp_path / "current"
    current.mkdir()
    control = cd.Controller({"data_root": str(tmp_path), "current": str(current), "state_dir": str(tmp_path / "state")})
    monkeypatch.setattr(cd, "command", lambda *a, **k: "sha256:" + "a" * 64)
    monkeypatch.setattr(control, "containers", lambda: {s: {"id": s, "state": "running", "health": "healthy"} for s in (*cd.APPS, *cd.DEPS)})
    monkeypatch.setattr(control, "mount_check", lambda: None)
    from types import SimpleNamespace
    monkeypatch.setattr(cd.shutil, "disk_usage", lambda _: SimpleNamespace(free=100 * 1024**3))
    monkeypatch.setattr(control, "drain", lambda: None)
    monkeypatch.setattr(control, "announce", lambda seconds: None)
    monkeypatch.setattr(control, "release_backend", lambda operation, *args:
                        {"pause_owned": True, "blocking": 0, "activities": {}}
                        if operation == "release_preflight" else True)
    monkeypatch.setattr(control, "business_phase", lambda phase: None)
    monkeypatch.setattr(control, "wait_work_finished", lambda: None)
    monkeypatch.setattr(control, "wait_ready", lambda **kw: None)
    monkeypatch.setattr(control, "revision", lambda: "old")
    monkeypatch.setattr(control, "backup", lambda kind: tmp_path / "backup")
    manifest = {"site_files": {}, "images": {s: "sha256:" + "b" * 64 for s in (*cd.APPS, "migrate")},
                "migration": {"from_revision": "old", "to_revision": "new", "backward_compatible": True}}
    return control, manifest


def test_site_configuration_drift_refuses_before_maintenance(tmp_path, monkeypatch):
    control, manifest = deployment_control(tmp_path, monkeypatch)
    (control.current / "compose.yml").write_text("services: {}")
    monkeypatch.setattr(control, "compose", lambda *a, **kw: pytest.fail("configuration drift must fail before writes"))
    with pytest.raises(cd.Refused, match="configuration changed"):
        control.deploy("a" * 40, manifest)
    assert not (control.state_dir / "public" / "maintenance").exists()


def test_countdown_keeps_traffic_open_until_notice_has_elapsed(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    phases, elapsed = [], [0]
    monkeypatch.setattr(control, "business_phase", phases.append)
    monkeypatch.setattr(control, "compose", lambda *a, **k:
                        (control.state_dir / "public" / "status.json").read_text()
                        if a[-1].endswith("_status") else '<script src="/__dazah_maintenance_watch.js"></script>')
    monkeypatch.setattr(cd.time, "time", lambda: 1000)
    monkeypatch.setattr(cd.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(control, "containers", lambda: {
        s: {"state": "running", "health": "healthy"} for s in (*cd.APPS, *cd.DEPS, "nginx")})

    def wait(seconds):
        assert not (control.state_dir / "public" / "maintenance").exists()
        assert cd.read_json(control.state_dir / "public" / "status.json") == {"phase": "announced", "starts_at": 1180}
        elapsed[0] += seconds

    monkeypatch.setattr(cd.time, "sleep", wait)
    cd.Controller.announce(control)
    assert elapsed[0] == 180
    assert phases == ["normal"]


def test_notice_dependency_failure_closes_gate_and_clears_countdown(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    monkeypatch.setattr(control, "compose", lambda *a, **k:
                        (control.state_dir / "public" / "status.json").read_text()
                        if a[-1].endswith("_status") else '<script src="/__dazah_maintenance_watch.js"></script>')
    monkeypatch.setattr(control, "containers", lambda: {})
    with pytest.raises(cd.Refused, match="unavailable during"):
        cd.Controller.announce(control, 300)
    assert (control.state_dir / "public" / "maintenance").exists()
    assert not (control.state_dir / "public" / "status.json").exists()


@pytest.mark.parametrize("fault", ["missing_status", "stale_status", "missing_observer"])
def test_notice_delivery_failure_aborts_before_countdown(tmp_path, monkeypatch, fault):
    control, _ = deployment_control(tmp_path, monkeypatch)
    def compose(*args, **kwargs):
        if args[-1].endswith("_status"):
            if fault == "missing_status":
                return ""
            if fault == "stale_status":
                return '{"phase":"announced","starts_at":1}'
            return (control.state_dir / "public" / "status.json").read_text()
        return "<html><body>login</body></html>"
    monkeypatch.setattr(control, "compose", compose)
    monkeypatch.setattr(cd.time, "sleep", lambda *a: pytest.fail("undelivered notice must not count down"))
    with pytest.raises(cd.Refused, match="announcement|observer"):
        cd.Controller.announce(control)
    assert not (control.state_dir / "public" / "status.json").exists()
    assert not (control.state_dir / "public" / "maintenance").exists()


def test_notice_cannot_extend_unattended_switch_past_cutoff(tmp_path, monkeypatch):
    control, manifest = deployment_control(tmp_path, monkeypatch)
    monkeypatch.setattr(cd, "in_window", lambda *a, **k: False)
    with pytest.raises(cd.Refused, match="cutoff reached during"):
        control.deploy("a" * 40, manifest, enforce_window=True)
    assert not (control.state_dir / "public" / "maintenance").exists()


@pytest.mark.parametrize("seconds", [-1, 3601, True, "300"])
def test_invalid_notice_refused_before_announcement(tmp_path, monkeypatch, seconds):
    control, _ = deployment_control(tmp_path, monkeypatch)
    with pytest.raises(cd.Refused, match="notice"):
        cd.Controller.announce(control, seconds)
    assert not (control.state_dir / "public" / "status.json").exists()


@pytest.mark.parametrize("blocked", [False, True])
def test_prepare_release_waits_online_then_closes_or_resumes(tmp_path, monkeypatch, blocked):
    control, _ = deployment_control(tmp_path, monkeypatch)
    elapsed = [0]
    calls = []
    marker = control.state_dir / "public" / "maintenance"
    monkeypatch.setattr(cd.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(cd.time, "sleep", lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds))
    monkeypatch.setattr(control, "business_phase", lambda phase: calls.append(phase))
    monkeypatch.setattr(control, "announce", lambda seconds: calls.append("notice"))

    def backend(operation, *args):
        calls.append(operation)
        if operation == "pause_background_work":
            return True
        if operation == "release_preflight":
            assert not marker.exists()
            return {"pause_owned": True, "blocking": int(blocked or elapsed[0] < 3), "activities": {}}
        assert marker.exists() is not blocked

    monkeypatch.setattr(control, "release_backend", backend, raising=False)
    if blocked:
        with pytest.raises(cd.Refused, match="timed out"):
            cd.Controller.prepare_release(control, 0, timeout=6)
        assert elapsed[0] == 6
        assert "notice" not in calls
        assert "draining" not in calls
        assert not marker.exists()
        assert not (control.state_dir / "public" / "status.json").exists()
    else:
        cd.Controller.prepare_release(control, 0, timeout=6)
        assert elapsed[0] == 3
        assert marker.exists()
        assert calls[-4:] == ["notice", "release_preflight", "draining", "resume_background_work"]
    assert calls[-1] == "resume_background_work"


@pytest.mark.parametrize("pause_owned,blocking", [(False, 0), (True, 1)])
def test_prepare_release_rechecks_online_preconditions_at_cutover(tmp_path, monkeypatch, pause_owned, blocking):
    control, _ = deployment_control(tmp_path, monkeypatch)
    notice = control.state_dir / "public" / "status.json"
    reports = iter([{"pause_owned": True, "blocking": 0, "activities": {}},
                    {"pause_owned": pause_owned, "blocking": blocking, "activities": {}}])
    released = []

    def backend(operation, *args):
        if operation == "release_preflight":
            return next(reports)
        if operation == "resume_background_work":
            released.append(args[0])
        return True

    monkeypatch.setattr(control, "release_backend", backend)
    monkeypatch.setattr(control, "announce", lambda seconds: notice.write_text("countdown"))
    with pytest.raises(cd.Refused, match="could not be confirmed at cutover"):
        control.prepare_release(0)
    assert len(released) == 1
    assert not notice.exists()
    assert not notice.with_name("maintenance").exists()


def test_drain_waits_for_business_work_after_nginx_becomes_idle(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    phases, reports, elapsed = [], iter([2, 1, 0]), [0]
    monkeypatch.setattr(control, "business_phase", phases.append)
    monkeypatch.setattr(cd.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(cd.time, "sleep", lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds))

    def compose(*args, **kwargs):
        if "nginx" in args:
            return "Reading: 0 Writing: 1 Waiting: 8"
        return json.dumps({"active": next(reports)})

    monkeypatch.setattr(control, "compose", compose)
    cd.Controller.drain(control)
    assert phases == ["draining"]
    assert elapsed[0] == 6


def test_undrained_tasks_never_stop_restart_or_reopen_apps(tmp_path, monkeypatch):
    control, manifest = deployment_control(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(control, "compose", lambda *a, **kw: calls.append(a))
    monkeypatch.setattr(control, "drain", lambda: (_ for _ in ()).throw(cd.Refused("business work did not drain")))
    with pytest.raises(cd.Refused, match="did not drain"):
        control.deploy("a" * 40, manifest)
    assert calls == []
    assert (control.state_dir / "public" / "maintenance").exists()
    assert cd.read_json(control.state_file)["traffic_opened"] is False


def test_unfinished_bootstrap_or_interrupted_work_prevents_reopening(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    control.maintenance(True)
    phases = []
    monkeypatch.setattr(control, "business_phase", phases.append)
    monkeypatch.setattr(control, "wait_work_finished", lambda: (_ for _ in ()).throw(cd.Refused("unfinished business work")))
    with pytest.raises(cd.Refused, match="unfinished"):
        control.maintenance_off()
    assert phases == ["draining"]
    assert (control.state_dir / "public" / "maintenance").exists()


def test_backup_failure_restores_apps_before_reopening(tmp_path, monkeypatch):
    control, manifest = deployment_control(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(control, "compose", lambda *a, **kw: calls.append(a))
    monkeypatch.setattr(control, "backup", lambda kind: (_ for _ in ()).throw(cd.Refused("backup failed")))
    with pytest.raises(cd.Refused, match="backup failed"):
        control.deploy("a" * 40, manifest)
    assert cd.read_json(control.state_file)["phase"] == "aborted_before_migration"
    assert not (control.state_dir / "public" / "maintenance").exists()
    assert not any("upgrade" in args for args in calls)
    assert ("up", "-d", "--no-deps", "--force-recreate", "nginx") in calls


def test_migration_failure_keeps_maintenance_and_never_restarts_old_apps(tmp_path, monkeypatch):
    control, manifest = deployment_control(tmp_path, monkeypatch)
    cd.atomic_json(control.state_file, {"traffic_opened": True})
    calls = []
    def compose(*args, **kwargs):
        calls.append(args)
        if "upgrade" in args:
            raise cd.Refused("migration failed")
        return ""
    monkeypatch.setattr(control, "compose", compose)
    with pytest.raises(cd.Refused, match="migration failed"):
        control.deploy("a" * 40, manifest)
    assert cd.read_json(control.state_file)["phase"] == "recovery_required"
    assert cd.read_json(control.state_file)["traffic_opened"] is False
    assert (control.state_dir / "public" / "maintenance").exists()
    assert not any(args[0] == "up" for args in calls)


def test_compatible_migration_start_failure_rolls_back_images_and_gateway(tmp_path, monkeypatch):
    control, manifest = deployment_control(tmp_path, monkeypatch)
    revisions = iter(["old", "new"])
    monkeypatch.setattr(control, "revision", lambda: next(revisions))
    calls = []
    failed = False
    def compose(*args, **kwargs):
        nonlocal failed
        calls.append(args)
        if args == ("up", "-d", "--no-deps", "app") and not failed:
            failed = True
            raise cd.Refused("new image startup failed")
        return ""
    monkeypatch.setattr(control, "compose", compose)
    with pytest.raises(cd.Refused, match="startup failed"):
        control.deploy("a" * 40, manifest)
    assert cd.read_json(control.state_file)["phase"] == "application_rolled_back"
    assert not (control.state_dir / "public" / "maintenance").exists()
    overlay = cd.read_json(control.current / "compose.release.yml")
    assert overlay["services"]["app"]["image"] == "sha256:" + "a" * 64
    assert ("up", "-d", "--no-deps", "--force-recreate", "nginx") in calls
    assert sum("upgrade" in args for args in calls) == 1
    assert ("run", "--rm", "--no-deps", "migrate", ".venv/bin/alembic", "upgrade", "new") in calls
    assert not any("downgrade" in args for args in calls)


def test_dependency_failure_stops_build_without_restarting_services(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    inventory = {s: {"state": "running", "health": "healthy", "id": s} for s in (*cd.DEPS, *cd.APPS)}
    inventory["db"]["health"] = "unhealthy"
    monkeypatch.setattr(control, "containers", lambda: inventory)
    calls = []
    monkeypatch.setattr(cd, "command", lambda args, **kw: calls.append(args) or "")
    control.watchdog()
    assert calls == [["systemctl", "stop", "dazah-build.service"]]


def test_missing_migration_approval_does_not_quiesce(tmp_path, monkeypatch):
    control, manifest = deployment_control(tmp_path, monkeypatch)
    manifest["migration"]["backward_compatible"] = False
    monkeypatch.setattr(control, "compose", lambda *a, **kw: pytest.fail("must not stop applications"))
    with pytest.raises(cd.Refused, match="approved"):
        control.deploy("a" * 40, manifest)
    assert not (control.state_dir / "public" / "maintenance").exists()


def test_stopped_application_is_not_restarted_by_watchdog(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    inventory = {s: {"state": "running", "health": "healthy", "id": s} for s in cd.DEPS}
    inventory.update({s: {"state": "exited", "health": "unhealthy", "id": s} for s in cd.APPS})
    monkeypatch.setattr(control, "containers", lambda: inventory)
    monkeypatch.setattr(cd, "command", lambda *a, **kw: pytest.fail("manual stop must be respected"))
    control.watchdog()


def test_watchdog_recovers_one_service_and_observes_budget(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    inventory = {s: {"state": "running", "health": "healthy", "id": s} for s in (*cd.DEPS, *cd.APPS)}
    inventory["app"]["health"] = "unhealthy"
    monkeypatch.setattr(control, "containers", lambda: inventory)
    now = [1000.0]
    monkeypatch.setattr(cd.time, "time", lambda: now[0])
    calls = []
    monkeypatch.setattr(cd, "command", lambda args, **kw: calls.append(args) or "")
    for _ in range(3):
        for _ in range(3):
            control.watchdog()
        now[0] += 61
    assert len([a for a in calls if a[:2] == ["docker", "restart"]]) == 3
    for _ in range(3):
        control.watchdog()
    assert ["docker", "update", "--restart=no", "app"] in calls
    assert (control.state_dir / "public" / "maintenance").exists()
    assert cd.read_json(control.state_dir / "watchdog.json")["app"]["blocked"]


def test_recovered_service_is_not_stopped_at_restart_budget(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    inventory = {s: {"state": "running", "health": "healthy", "id": s} for s in (*cd.DEPS, *cd.APPS)}
    monkeypatch.setattr(control, "containers", lambda: inventory)
    monkeypatch.setattr(cd.time, "time", lambda: 1000)
    cd.atomic_json(control.state_dir / "watchdog.json", {"app": {"failures": 0, "attempts": [900, 930, 960], "blocked": False}})
    monkeypatch.setattr(cd, "command", lambda *a, **kw: pytest.fail("recovered app must stay running"))
    control.watchdog()
    assert not (control.state_dir / "public" / "maintenance").exists()


def test_reboot_during_observation_requires_review(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    control.config["enabled"] = True
    cd.atomic_json(control.state_file, {"phase": "observing", "traffic_opened": True})
    monkeypatch.setattr(cd, "in_window", lambda *a, **kw: True)
    monkeypatch.setattr(cd, "command", lambda *a, **kw: pytest.fail("must not resume interrupted release"))
    with pytest.raises(cd.Refused, match="interrupted"):
        control.schedule()


@pytest.mark.skipif(not hasattr(cd.os, "O_NOFOLLOW"), reason="Linux candidate file safety")
def test_late_old_ci_cannot_replace_current_main_candidate(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    control.config["enabled"] = True
    monkeypatch.setattr(cd, "in_window", lambda *a, **kw: True)
    monkeypatch.setattr(cd, "CANDIDATES", tmp_path)
    current_sha = "b" * 40
    cd.atomic_json(tmp_path / (current_sha + ".json"), {"sha": current_sha, "run_id": 2})
    cd.atomic_json(tmp_path / ("a" * 40 + ".json"), {"sha": "a" * 40, "run_id": 1})
    monkeypatch.setattr(control, "github", lambda _: {"commit": {"sha": current_sha}})
    monkeypatch.setattr(control, "verify_candidate", lambda item: item["sha"])
    selected = []
    def build(candidate):
        selected.append(candidate["sha"])
        raise cd.Refused("stop before real build")
    monkeypatch.setattr(control, "build", build)
    with pytest.raises(cd.Refused, match="stop before real build"):
        control.schedule()
    assert selected == [current_sha]


def test_retention_preserves_recovery_points_and_unfinished_backups(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    monkeypatch.setattr(control, "mount_check", lambda: None)
    root = tmp_path / "backups"
    root.mkdir()
    paths = []
    for day in range(1, 16):
        path = root / f"daily-202609{day:02d}T010000Z"
        path.mkdir()
        write_backup_manifest(path)
        paths.append(path)
    unfinished = root / "daily-20260801T010000Z"
    unfinished.mkdir()
    cd.atomic_json(control.state_file, {"backup": str(paths[0])})
    control.prune_backups()
    assert paths[0].exists() and unfinished.exists()
    assert all(path.exists() for path in paths[-7:])
    assert not paths[1].exists()


def write_backup_manifest(path, *, version=None):
    files = {}
    for name in ("database.dump", "config.tar.gz", "redis.rdb"):
        file = path / name
        file.write_bytes(b"isolated backup test fixture")
        files[name] = cd.digest(file)
    cd.atomic_json(path / "manifest.json", {"kind": "daily", "files": files, "release_version": version})


def test_online_archive_accepts_changed_files_after_listing_archive(tmp_path, monkeypatch):
    """tar exit 1 means "a file changed while reading"; the archive is still valid."""
    calls = []
    target = tmp_path / "files.tar.gz"

    def run(args, **kwargs):
        calls.append((args, kwargs))
        if args[1] == "-czf":
            target.write_bytes(b"complete online archive")
        return SimpleNamespace(returncode=1 if args[1] == "-czf" else 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(cd.subprocess, "run", run)
    monkeypatch.setattr(cd.time, "sleep", lambda _: None)
    result = cd.archive_directory(tmp_path, target)
    assert result == {"attempts": 1, "changed_during_read": True}
    # Only one archiving attempt: a changing file is expected for live volumes,
    # not something to retry until it happens to stop moving.
    assert [args[1] for args, _ in calls] == ["-czf", "-tzf"]
    assert all(0 < options["timeout"] <= 600 for _, options in calls)


def test_online_archive_retries_when_written_archive_is_unreadable(tmp_path, monkeypatch):
    calls = []
    target = tmp_path / "files.tar.gz"

    def run(args, **kwargs):
        calls.append(args)
        if args[1] == "-czf":
            target.write_bytes(b"truncated archive")
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        return SimpleNamespace(returncode=2 if len(calls) == 2 else 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(cd.subprocess, "run", run)
    monkeypatch.setattr(cd.time, "sleep", lambda _: None)
    assert cd.archive_directory(tmp_path, target) == {"attempts": 2, "changed_during_read": False}
    assert [args[1] for args in calls] == ["-czf", "-tzf", "-czf", "-tzf"]


@pytest.mark.parametrize("returncode,expected_archives", [(1, 3), (2, 1)])
def test_archive_never_accepts_a_failed_or_unreadable_tar(tmp_path, monkeypatch, returncode, expected_archives):
    archives = []

    def run(args, **kwargs):
        if args[1] == "-czf":
            archives.append(args)
        return SimpleNamespace(returncode=returncode, stdout=b"", stderr=b"")

    monkeypatch.setattr(cd.subprocess, "run", run)
    monkeypatch.setattr(cd.time, "sleep", lambda _: None)
    with pytest.raises(cd.Refused):
        cd.archive_directory(tmp_path, tmp_path / "files.tar.gz")
    assert len(archives) == expected_archives


@pytest.mark.parametrize("archive_failure", [False, True])
def test_backup_completes_manifest_only_after_all_archives(tmp_path, monkeypatch, archive_failure):
    control = cd.Controller({"data_root": str(tmp_path), "current": str(tmp_path / "current"),
                             "state_dir": str(tmp_path / "state")})
    inventory = {s: {"id": s, "state": "running", "health": "healthy"} for s in (*cd.APPS, *cd.DEPS)}
    monkeypatch.setattr(control, "mount_check", lambda: None)
    monkeypatch.setattr(control, "containers", lambda: inventory)
    monkeypatch.setattr(control, "revision", lambda: "revision")
    monkeypatch.setattr(control, "prune_backups", lambda: None)
    monkeypatch.setattr(cd.shutil, "disk_usage", lambda _: SimpleNamespace(free=11 * 1024**3))

    def run(args, **kwargs):
        if args[1:3] == ["exec", "db"]:
            kwargs["output"].write(b"database")
        elif args[1] == "cp":
            Path(args[-1]).write_bytes(b"redis")
        elif "{{json .Mounts}}" in args:
            return json.dumps([{"Type": "volume", "Source": "/var/lib/docker/volumes/fixture/_data", "Name": "fixture"}])
        elif "{{.Config.Image}}" in args:
            return {"app": "dazah/backend:release", "frontend": "dazah/frontend:release",
                    "agent-worker": "dazah/backend:release"}[args[-1]]
        elif "{{.Image}}" in args:
            return "sha256:" + "a" * 64
        return ""

    def archive(source, target, **kwargs):
        if archive_failure:
            raise cd.Refused("backup archive changed during all attempts")
        target.write_bytes(b"archive")
        return {"attempts": 2, "changed_during_read": False}

    monkeypatch.setattr(cd, "command", run)
    monkeypatch.setattr(cd, "archive_directory", archive)
    if archive_failure:
        with pytest.raises(cd.Refused):
            control.backup()
        assert not list((tmp_path / "backups").glob("*/manifest.json"))
    else:
        backup = control.backup()
        manifest = cd.verified_backup_manifest(backup)
        assert manifest["release_version"] == "release"
        assert manifest["archive_attempts"] == {
            "fixture.tar.gz": {"attempts": 2, "changed_during_read": False},
            "config.tar.gz": {"attempts": 2, "changed_during_read": False},
        }
        assert manifest["database_revision"] == "revision"


def test_archive_rejects_corrupt_output_and_exhausted_time(tmp_path, monkeypatch):
    def run(args, **kwargs):
        if args[1] == "-tzf":
            return SimpleNamespace(returncode=2, stdout=b"", stderr=b"")
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(cd.subprocess, "run", run)
    monkeypatch.setattr(cd.time, "sleep", lambda _: None)
    with pytest.raises(cd.Refused):
        cd.archive_directory(tmp_path, tmp_path / "files.tar.gz")

    attempts = []
    monkeypatch.setattr(cd.time, "monotonic", iter([0, 1, 599]).__next__)
    monkeypatch.setattr(
        cd.subprocess,
        "run",
        lambda *a, **k: attempts.append(a) or SimpleNamespace(returncode=1, stdout=b"", stderr=b""),
    )
    with pytest.raises(cd.Refused, match="changed during all attempts"):
        cd.archive_directory(tmp_path, tmp_path / "files.tar.gz")
    assert len(attempts) == 1


def test_retention_keeps_monthly_and_current_previous_release_points(tmp_path, monkeypatch):
    current = tmp_path / "opt" / "dazah" / "current"
    current.mkdir(parents=True)
    control = cd.Controller({"data_root": str(tmp_path / "data"), "current": str(current),
                             "state_dir": str(tmp_path / "state")})
    monkeypatch.setattr(control, "mount_check", lambda: None)
    root = control.data / "backups"
    root.mkdir(parents=True)
    paths = {}
    dates = [f"2026{month:02d}01" for month in range(1, 9)] + [f"202609{day:02d}" for day in range(15, 30)]
    for date in dates:
        path = root / f"daily-{date}T010000Z"
        path.mkdir()
        write_backup_manifest(path, version={"20260101": "current", "20260201": "previous"}.get(date))
        paths[date] = path
    marker = current.parent / "backups" / "deploy" / "last-success"
    prior = marker.parent / "prior"
    prior.mkdir(parents=True)
    (prior / "current-version").write_text("previous\n")
    marker.write_text(f"version=current\nbackup={prior}\n")
    control.prune_backups()
    assert all(paths[f"202609{day:02d}"].exists() for day in range(23, 30))
    assert all(paths[f"2026{month:02d}01"].exists() for month in range(4, 9))
    assert paths["20260101"].exists() and paths["20260201"].exists()
    assert not paths["20260301"].exists()


def candidate_fixture(tmp_path, monkeypatch, shas, *, ages_days, state=None):
    """Create candidate hints with controlled ages and point CANDIDATES at them."""
    control, _ = deployment_control(tmp_path, monkeypatch)
    directory = tmp_path / "candidates"
    directory.mkdir()
    monkeypatch.setattr(cd, "CANDIDATES", directory)
    if state is not None:
        cd.atomic_json(control.state_file, state)
    now = time.time()
    for index, (sha, age) in enumerate(zip(shas, ages_days, strict=True)):
        path = directory / f"{sha}.json"
        path.write_text('{"run_id": 1}')
        # Keep equal-age samples ordered even on coarse Windows filesystem clocks.
        timestamp = now - age * 86400 - (len(shas) - index)
        os.utime(path, (timestamp,) * 2)
    return control, directory


def sha_of(index: int) -> str:
    return f"{index:040x}"


def test_candidate_prune_keeps_recent_newest_and_referenced(tmp_path, monkeypatch):
    shas = [sha_of(index) for index in range(1, 9)]
    # Newest five by mtime are always kept; 1 and 2 are stale, and 2 is still
    # referenced by the controller state, so only 1 may disappear.
    ages = [400, 400, 400, 300, 200, 100, 10, 1]
    control, directory = candidate_fixture(
        tmp_path, monkeypatch, shas, ages_days=ages, state={"sha": shas[1]}
    )
    removed = control.prune_candidates()
    assert removed == [f"{shas[2]}.json", f"{shas[0]}.json"]
    assert not (directory / f"{shas[0]}.json").exists()
    assert not (directory / f"{shas[2]}.json").exists()
    assert (directory / f"{shas[1]}.json").exists()
    assert all((directory / f"{sha}.json").exists() for sha in shas[3:])


def test_candidate_prune_minimum_floor_keeps_newest_even_when_all_are_stale(tmp_path, monkeypatch):
    shas = [sha_of(index) for index in range(10, 18)]
    control, directory = candidate_fixture(
        tmp_path, monkeypatch, shas, ages_days=[400] * 8
    )
    control.prune_candidates(keep_days=30, keep_newest=3)
    kept = sorted(path.stem for path in directory.glob("*.json"))
    assert kept == sorted(shas[-3:])


def test_candidate_fixture_orders_equal_ages_with_a_coarse_clock(tmp_path, monkeypatch):
    monkeypatch.setattr(time, "time", lambda: 1_800_000_000.0)
    shas = [sha_of(index) for index in range(8)]
    _, directory = candidate_fixture(tmp_path, monkeypatch, shas, ages_days=[400] * 8)
    timestamps = [(directory / f"{sha}.json").stat().st_mtime for sha in shas]
    assert all(later - earlier >= 1 for earlier, later in zip(timestamps, timestamps[1:]))


@pytest.mark.parametrize("name", ["notes.json", "not-a-sha.txt", ".hidden.json"])
def test_candidate_prune_ignores_files_that_are_not_sha_hints(tmp_path, monkeypatch, name):
    control, directory = candidate_fixture(tmp_path, monkeypatch, [sha_of(1)], ages_days=[400])
    foreign = directory / name
    foreign.write_text("keep me")
    os.utime(foreign, (time.time() - 900 * 86400,) * 2)
    removed = control.prune_candidates(keep_newest=0)
    # The stale SHA hint is collectable; the foreign file must survive untouched.
    assert removed == [f"{sha_of(1)}.json"]
    assert foreign.exists()


@pytest.mark.skipif(os.name == "nt", reason="creating symlinks needs a Windows privilege")
def test_candidate_prune_skips_symlinked_candidates(tmp_path, monkeypatch):
    control, directory = candidate_fixture(tmp_path, monkeypatch, [sha_of(2)], ages_days=[400])
    target = tmp_path / "outside.json"
    target.write_text("{}")
    link = directory / f"{sha_of(3)}.json"
    link.symlink_to(target)
    os.utime(link, (time.time() - 900 * 86400,) * 2, follow_symlinks=False)
    control.prune_candidates(keep_newest=0)
    assert link.is_symlink() and target.exists()


def test_candidate_prune_is_a_noop_when_directory_is_absent(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    monkeypatch.setattr(cd, "CANDIDATES", tmp_path / "missing")
    assert control.prune_candidates() == []


@pytest.mark.parametrize("damage", ["checksum", "traversal", "missing", "invalid_json", "empty_database"])
def test_corrupt_backups_never_qualify_for_retention_deletion(tmp_path, monkeypatch, damage):
    control, _ = deployment_control(tmp_path, monkeypatch)
    monkeypatch.setattr(control, "mount_check", lambda: None)
    path = tmp_path / "backups" / "daily-20200101T010000Z"
    path.mkdir(parents=True)
    write_backup_manifest(path)
    manifest = cd.read_json(path / "manifest.json")
    if damage == "checksum":
        (path / "config.tar.gz").write_bytes(b"corrupt")
    elif damage == "traversal":
        manifest["files"]["../outside"] = "0" * 64
        cd.atomic_json(path / "manifest.json", manifest)
    elif damage == "missing":
        (path / "redis.rdb").unlink()
    elif damage == "invalid_json":
        (path / "manifest.json").write_text("invalid")
    else:
        (path / "database.dump").write_bytes(b"")
        manifest["files"]["database.dump"] = cd.digest(path / "database.dump")
        cd.atomic_json(path / "manifest.json", manifest)
    assert cd.verified_backup_manifest(path) is None
    control.prune_backups()
    assert path.exists()


def test_deployment_metadata_does_not_follow_arbitrary_backup_path(tmp_path):
    current = tmp_path / "current"
    marker = tmp_path / "backups" / "deploy" / "last-success"
    marker.parent.mkdir(parents=True)
    unrelated = tmp_path / "outside"
    unrelated.mkdir()
    (unrelated / "current-version").write_text("must-not-be-protected")
    marker.write_text(f"version=current\nbackup={unrelated}\n")
    assert cd.protected_release_versions(current) == {"current"}


def test_complete_backup_references_protect_old_release(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    monkeypatch.setattr(control, "mount_check", lambda: None)
    root = tmp_path / "releases"
    root.mkdir()
    releases = []
    for index in range(5):
        path = root / (str(index) * 40)
        path.mkdir()
        cd.atomic_json(path / "success.json", {"completed": index})
        cd.atomic_json(path / "manifest.json", {"images": {"app": "sha256:" + str(index) * 64}})
        releases.append(path)
    cd.atomic_json(tmp_path / "backups" / "daily-test" / "manifest.json", {"images": {"app": "sha256:" + "0" * 64}})
    monkeypatch.setattr(cd.subprocess, "run", lambda *a, **kw: None)
    control.prune_releases()
    assert releases[0].exists()
    assert not releases[1].exists()
    assert all(path.exists() for path in releases[-3:])


def test_migration_hold_keeps_destructive_head_unapplied():
    policy = {"deployment_hold": {"source_head": "drop", "target_revision": "keep",
              "allowed_from_revisions": ["old", "keep"], "review_reference": "review"}}
    assert cd.migration_target(policy, "drop", "old") == "keep"
    assert cd.migration_target(policy, "drop", "keep") == "keep"
    for source, before in [("later", "old"), ("drop", "drop"), ("drop", "unknown")]:
        with pytest.raises(cd.Refused):
            cd.migration_target(policy, source, before)
    policy["deployment_hold"]["review_reference"] = ""
    with pytest.raises(cd.Refused):
        cd.migration_target(policy, "drop", "old")


def oci_fixture(tmp_path, architecture="amd64", manifest_digest=None):
    import hashlib
    import json
    root = tmp_path / "inputs"
    layout = root / "node"
    blobs = layout / "blobs" / "sha256"
    blobs.mkdir(parents=True)
    def blob(value):
        data = json.dumps(value).encode()
        checksum = hashlib.sha256(data).hexdigest()
        (blobs / checksum).write_bytes(data)
        return {"digest": "sha256:" + checksum, "size": len(data)}
    config = blob({"architecture": architecture, "os": "linux"})
    layer = blob({"fixture": "not executable"})
    manifest = blob({"schemaVersion": 2, "config": config, "layers": [layer]})
    if manifest_digest:
        manifest["digest"] = manifest_digest
    manifest["platform"] = {"os": "linux", "architecture": architecture}
    index = blob({"schemaVersion": 2, "manifests": [manifest]})
    cd.atomic_json(layout / "oci-layout", {"imageLayoutVersion": "1.0.0"})
    ref = "node:24.22.1-alpine@" + index["digest"]
    return root, {"images": {ref: "node"}}, ref, blobs / layer["digest"][7:]


def test_offline_oci_preserves_pinned_digest_without_registry_substitution(tmp_path):
    root, policy, ref, _ = oci_fixture(tmp_path)
    args = cd.offline_context_args({ref}, policy, root)
    expected = "oci-layout://dazah-cache-0@" + ref.split("@", 1)[1]
    assert f"context:{ref}={expected}" in args
    assert f"context:docker.io/library/{ref}={expected}" in args
    assert f"dazah-cache-0={root / 'node'}" in args


@pytest.mark.parametrize("failure", ["missing", "traversal", "tamper", "incomplete", "mutable", "layout"])
def test_offline_cache_fails_closed(tmp_path, failure):
    root, policy, ref, layer = oci_fixture(tmp_path)
    if failure == "missing":
        policy["images"].clear()
    elif failure == "traversal":
        policy["images"][ref] = "../outside"
    elif failure == "tamper":
        layer.write_text("changed")
    elif failure == "incomplete":
        layer.unlink()
    elif failure == "mutable":
        ref = "node:latest"
    else:
        cd.atomic_json(root / "node" / "oci-layout", {"imageLayoutVersion": "0"})
    with pytest.raises(cd.Refused):
        cd.offline_context_args({ref}, policy, root)


@pytest.mark.parametrize("options", [{"architecture": "arm64"}, {"manifest_digest": "../../outside"}])
def test_offline_cache_rejects_wrong_platform_and_manifest_traversal(tmp_path, options):
    root, policy, ref, _ = oci_fixture(tmp_path, **options)
    with pytest.raises(cd.Refused, match="incomplete|platform"):
        cd.offline_context_args({ref}, policy, root)


@pytest.mark.parametrize("uid,mode,symlink", [(1002, 0o600, False), (0, 0o666, False), (0, 0o640, True)])
def test_offline_policy_rejects_untrusted_ownership(uid, mode, symlink):
    from types import SimpleNamespace
    path = SimpleNamespace(stat=lambda: SimpleNamespace(st_uid=uid, st_mode=mode),
                           is_symlink=lambda: symlink)
    with pytest.raises(cd.Refused, match="root-owned"):
        cd.root_readonly(path)


def test_without_migration_hold_target_is_source_head():
    assert cd.migration_target({}, "head_revision", "old") == "head_revision"


@pytest.mark.parametrize("heads,revision", [("head", "old"), ("head\nother", "head"), ("head", "head\nother")])
def test_schema_mismatch_keeps_manual_gate_closed(tmp_path, monkeypatch, heads, revision):
    control, _ = deployment_control(tmp_path, monkeypatch)
    control.maintenance(True)
    monkeypatch.setattr(control, "compose", lambda *a, **kw: heads)
    monkeypatch.setattr(control, "revision", lambda: revision)
    monkeypatch.setattr(control, "wait_ready", lambda: control.verify_schema())
    with pytest.raises(cd.Refused):
        control.maintenance_off()
    assert (control.state_dir / "public" / "maintenance").exists()


def test_schema_respects_only_reviewed_hold(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    monkeypatch.setattr(control, "compose", lambda *a, **kw: "source")
    monkeypatch.setattr(control, "revision", lambda: "held")
    cd.atomic_json(control.current / "migration-policy.json", {"deployment_hold": {
        "source_head": "source", "target_revision": "held", "allowed_from_revisions": ["held"], "review_reference": "review"}})
    control.verify_schema()
    monkeypatch.setattr(control, "compose", lambda *a, **kw: "later")
    with pytest.raises(cd.Refused):
        control.verify_schema()


@pytest.mark.parametrize("service", [*cd.DEPS, *cd.APPS, "nginx"])
def test_traffic_guard_closes_on_missing_service_and_verifies_before_reopening(tmp_path, monkeypatch, service):
    control, _ = deployment_control(tmp_path, monkeypatch)
    inventory = {s: {"state": "running", "health": "healthy"} for s in (*cd.DEPS, *cd.APPS, "nginx")}
    del inventory[service]
    monkeypatch.setattr(control, "containers", lambda: inventory)
    monkeypatch.setattr(cd, "lock", lambda _: contextlib.nullcontext())
    control.traffic_guard()
    marker = control.state_dir / "public" / "maintenance"
    assert marker.exists()
    inventory[service] = {"state": "running", "health": "healthy"}
    monkeypatch.setattr(control, "wait_ready", lambda **kw: (_ for _ in ()).throw(cd.Refused("probe failed")))
    with pytest.raises(cd.Refused):
        control.traffic_guard()
    assert marker.exists()
    monkeypatch.setattr(control, "wait_ready", lambda **kw: None)
    control.traffic_guard()
    assert not marker.exists()


def test_traffic_guard_recovers_after_host_reboot_before_worker_is_healthy(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    monkeypatch.setattr(cd, "lock", lambda _: contextlib.nullcontext())
    old, current = str(cd.uuid4()), str(cd.uuid4())
    boot = tmp_path / "boot_id"
    boot.write_text(old)
    monkeypatch.setattr(cd, "BOOT_ID", boot)
    inventory = {s: {"state": "running", "health": "healthy"} for s in (*cd.DEPS, *cd.APPS, "nginx")}
    monkeypatch.setattr(control, "containers", lambda: inventory)
    calls = []
    monkeypatch.setattr(control, "release_backend", lambda *args: calls.append(args) or 2)
    monkeypatch.setattr(control, "wait_ready", lambda **kw: calls.append("verified"))
    monkeypatch.setattr(control, "business_phase", calls.append)
    control.traffic_guard()
    boot.write_text(current)
    inventory["agent-worker"]["health"] = "unhealthy"
    control.traffic_guard()
    marker = control.state_dir / "public" / "maintenance"
    assert marker.exists()
    control.traffic_guard()
    assert calls == [("recover_boot_activities", current, [old], True)]
    assert marker.exists()
    inventory["agent-worker"]["health"] = "healthy"
    control.traffic_guard()
    assert calls[-3:] == ["verified", "draining", "normal"]
    assert not marker.exists()
    boot.write_text(str(cd.uuid4()))
    control.traffic_guard()
    assert calls[-1] == ("recover_boot_activities", boot.read_text(), [old, current], False)
    count = len(calls)
    control.traffic_guard()
    assert len(calls) == count and not marker.exists()


def test_traffic_guard_retries_failed_reconciliation_without_opening(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    monkeypatch.setattr(cd, "lock", lambda _: contextlib.nullcontext())
    boot = tmp_path / "boot_id"
    boot.write_text(str(cd.uuid4()))
    monkeypatch.setattr(cd, "BOOT_ID", boot)
    inventory = {s: {"state": "running", "health": "healthy"} for s in (*cd.DEPS, *cd.APPS, "nginx")}
    monkeypatch.setattr(control, "containers", lambda: inventory)
    control.maintenance(True)
    (control.state_dir / "traffic-guard-owned").touch()
    marker = control.state_dir / "public" / "maintenance"
    def fail(*args):
        raise cd.Refused("reconciliation failed")
    monkeypatch.setattr(control, "release_backend", fail)
    with pytest.raises(cd.Refused, match="reconciliation"):
        control.traffic_guard()
    assert marker.exists()
    inventory["migrate"] = {"state": "running"}
    control.traffic_guard()
    assert marker.exists()
    del inventory["migrate"]
    monkeypatch.setattr(control, "release_backend", lambda *args: 0)
    control.traffic_guard()
    assert not marker.exists()


def test_traffic_guard_never_reopens_manual_or_failed_deployment(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    monkeypatch.setattr(cd, "lock", lambda _: contextlib.nullcontext())
    monkeypatch.setattr(control, "containers", lambda: {s: {"state": "running", "health": "healthy"} for s in (*cd.DEPS, *cd.APPS, "nginx")})
    monkeypatch.setattr(control, "wait_ready", lambda **kw: pytest.fail("manual gate belongs to operator"))
    control.maintenance_on()
    control.traffic_guard()
    owned = control.state_dir / "traffic-guard-owned"
    owned.touch()
    cd.atomic_json(control.state_file, {"phase": "recovery_required"})
    control.traffic_guard()
    assert (control.state_dir / "public" / "maintenance").exists()
    control.maintenance_on()
    assert not owned.exists()


def test_readiness_includes_health_proxy_and_schema_before_opening(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    monkeypatch.setattr(control, "containers", lambda: {s: {"state": "running", "health": "healthy"} for s in (*cd.DEPS, *cd.APPS, "nginx")})
    calls = []
    monkeypatch.setattr(control, "compose", lambda *a, **kw: calls.append(a) or "")
    monkeypatch.setattr(control, "verify_schema", lambda: calls.append(("schema",)))
    cd.Controller.wait_ready(control)
    assert calls[-1] == ("schema",)
    for path in ("health", "login"):
        assert any(f"http://127.0.0.1:8090/{path}" in args for args in calls)


def test_traffic_guard_closes_on_unknown_docker_state(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    monkeypatch.setattr(cd, "lock", lambda _: contextlib.nullcontext())
    monkeypatch.setattr(control, "containers", lambda: (_ for _ in ()).throw(cd.Refused("docker unavailable")))
    control.traffic_guard()
    assert (control.state_dir / "public" / "maintenance").exists()


def test_traffic_guard_closes_while_migration_container_runs(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    monkeypatch.setattr(cd, "lock", lambda _: contextlib.nullcontext())
    inventory = {s: {"state": "running", "health": "healthy"} for s in (*cd.DEPS, *cd.APPS, "nginx", "migrate")}
    monkeypatch.setattr(control, "containers", lambda: inventory)
    control.traffic_guard()
    assert (control.state_dir / "public" / "maintenance").exists()


@pytest.mark.parametrize("change", ["manual", "deployment", "watchdog", "migration"])
def test_traffic_guard_rechecks_gate_owner_and_blockers_after_lock(tmp_path, monkeypatch, change):
    control, _ = deployment_control(tmp_path, monkeypatch)
    control.maintenance(True)
    (control.state_dir / "traffic-guard-owned").touch()
    inventory = {s: {"state": "running", "health": "healthy"} for s in (*cd.DEPS, *cd.APPS, "nginx")}
    monkeypatch.setattr(control, "containers", lambda: inventory)
    monkeypatch.setattr(control, "wait_ready", lambda **kw: pytest.fail("gate ownership or blocker changed"))
    monkeypatch.setattr(control, "release_backend", lambda *args: pytest.fail("cleanup blocked"))

    @contextlib.contextmanager
    def changed_before_lock(_):
        if change == "manual":
            control.maintenance_on()
        elif change == "deployment":
            cd.atomic_json(control.state_file, {"phase": "migrating"})
        elif change == "migration":
            inventory["migrate"] = {"state": "running"}
        else:
            cd.atomic_json(control.state_dir / "watchdog.json", {"app": {"blocked": True}})
        yield

    monkeypatch.setattr(cd, "lock", changed_before_lock)
    control.traffic_guard()
    assert (control.state_dir / "public" / "maintenance").exists()


@pytest.mark.parametrize("guard_owned", [False, True])
def test_traffic_guard_leaves_closed_gate_untouched_while_unready(tmp_path, monkeypatch, guard_owned):
    control, _ = deployment_control(tmp_path, monkeypatch)
    control.maintenance_on()
    owned = control.state_dir / "traffic-guard-owned"
    if guard_owned:
        owned.touch()
    monkeypatch.setattr(control, "containers", lambda: {})
    monkeypatch.setattr(cd, "lock", lambda _: pytest.fail("closed gate needs no deployment lock"))
    control.traffic_guard()
    assert (control.state_dir / "public" / "maintenance").exists()
    assert owned.exists() is guard_owned


def test_traffic_guard_does_not_claim_manual_gate_created_before_close_lock(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    monkeypatch.setattr(control, "containers", lambda: {})
    locked = []

    @contextlib.contextmanager
    def manual_gate_before_lock(_):
        locked.append(True)
        control.maintenance_on()
        yield

    monkeypatch.setattr(cd, "lock", manual_gate_before_lock)
    control.traffic_guard()
    assert locked
    assert (control.state_dir / "public" / "maintenance").exists()
    assert not (control.state_dir / "traffic-guard-owned").exists()


def test_quality_worker_overlay_uses_backend_content_id_and_profile(tmp_path, monkeypatch):
    control, manifest = deployment_control(tmp_path, monkeypatch)
    images = manifest["images"]
    worker = cd.QUALITY_WORKER
    with pytest.raises(cd.Refused, match="pinned backend"):
        control.release_overlay({**images, worker: "sha256:" + "c" * 64})
    assert not (control.current / "compose.release.yml").exists()

    control.release_overlay({**images, worker: images["app"]})
    overlay = cd.read_json(control.current / "compose.release.yml")["services"]
    assert overlay[worker]["image"] == overlay["app"]["image"]
    assert overlay["app"]["environment"] == {"QUALITY_READ_MIRROR_SCHEDULER": "worker"}
    assert control.runtime_apps() == (*cd.APPS, worker)
    seen = []
    monkeypatch.setattr(cd, "command", lambda args, **kwargs: seen.append(args))
    control.compose("stop", worker)
    assert seen[0][-4:] == ["--profile", cd.QUALITY_WORKER_PROFILE, "stop", worker]

    control.release_overlay(images)
    overlay = cd.read_json(control.current / "compose.release.yml")["services"]
    assert worker not in overlay
    assert overlay["app"]["environment"] == {"QUALITY_READ_MIRROR_SCHEDULER": "api"}


def test_quality_worker_readiness_checks_pin_and_api_handoff(tmp_path, monkeypatch):
    control, manifest = deployment_control(tmp_path, monkeypatch)
    worker = cd.QUALITY_WORKER
    image = manifest["images"]["app"]
    inventory = control.containers()
    inventory[worker] = {"id": worker, "state": "running", "health": "healthy"}
    assert not control.applications_ready(inventory, proxy=False)
    control.release_overlay({**manifest["images"], worker: image})
    for health in ("starting", "unhealthy", "none"):
        inventory[worker]["health"] = health
        assert not control.applications_ready(inventory, proxy=False)
    inventory[worker]["health"] = "healthy"
    assert control.applications_ready(inventory, proxy=False)

    engine_image, api_mode, probes = image, "worker", []
    monkeypatch.setattr(cd, "command", lambda args, **kw: (
        api_mode if ".Config.Env" in args[-2] else engine_image
    ))
    monkeypatch.setattr(control, "compose", lambda *args, **kw: probes.append(args))
    control.probe_quality_worker(inventory)
    assert probes == [("exec", "-T", worker, *cd.QUALITY_WORKER_PROBE)]
    api_mode = ""
    with pytest.raises(cd.Refused, match="hand off"):
        control.probe_quality_worker(inventory)
    api_mode = "worker"
    engine_image = "sha256:" + "c" * 64
    with pytest.raises(cd.Refused, match="differs from the release"):
        control.probe_quality_worker(inventory)


@pytest.mark.parametrize("prior_worker", [False, True])
def test_quality_worker_release_readiness_failure_restores_prior_owner(
    tmp_path, monkeypatch, prior_worker,
):
    control, manifest = deployment_control(tmp_path, monkeypatch)
    worker = cd.QUALITY_WORKER
    old_image = "sha256:" + "a" * 64
    new_image = manifest["images"]["app"]
    control.config["quality_read_mirror_scheduler"] = "api" if prior_worker else "worker"
    inventory = control.containers()
    if prior_worker:
        prior = {s: old_image for s in (*cd.APPS, "migrate", worker)}
        control.release_overlay(prior)
        inventory[worker] = {"id": worker, "state": "running", "health": "healthy"}
    else:
        manifest["images"][worker] = new_image

    calls, revisions = [], iter(["old", "new"])
    monkeypatch.setattr(control, "revision", lambda: next(revisions))
    monkeypatch.setattr(control, "containers", lambda: inventory)
    monkeypatch.setattr(control, "probe_quality_worker", lambda _: None)
    monkeypatch.setattr(cd, "command", lambda args, **kwargs: (
        "0" if "{{.State.ExitCode}}" in args else old_image
    ))
    monkeypatch.setattr(control, "drain", lambda: calls.append(("drain",)))

    def compose(*args, **kwargs):
        calls.append(args)
        if args[-1] == "--services":
            return f"app\n{worker}"
        if args == ("stop", "--timeout", "120", worker):
            inventory[worker]["state"] = "exited"
        if args[:3] == ("up", "-d", "--no-deps") and worker in args:
            inventory[worker] = {"id": worker, "state": "running", "health": "healthy"}
        return ""

    def wait_ready():
        overlay = cd.read_json(control.current / "compose.release.yml")["services"]
        if overlay["app"]["image"] == new_image:
            raise cd.Refused("candidate readiness failed")
        assert (worker in control.runtime_apps()) is prior_worker
        assert control.applications_ready(inventory, proxy=False)

    monkeypatch.setattr(control, "compose", compose)
    monkeypatch.setattr(control, "wait_ready", wait_ready)
    with pytest.raises(cd.Refused, match="candidate readiness failed"):
        control.deploy("a" * 40, manifest)

    stop_worker = ("stop", "--timeout", "120", worker)
    assert calls.index(("drain",)) < calls.index(stop_worker)
    if prior_worker:
        assert calls.index(stop_worker) < calls.index(("stop", "--timeout", "120", "agent-worker", "app", "frontend"))
    else:
        assert calls.index(("up", "-d", "--no-deps", worker)) < calls.index(stop_worker)
        assert calls.index(stop_worker) < calls.index(("up", "-d", "--no-deps", *cd.APPS))
    overlay = cd.read_json(control.current / "compose.release.yml")["services"]
    assert overlay["app"]["image"] == old_image
    assert (worker in overlay) is prior_worker
    assert (inventory[worker]["state"] == "running") is prior_worker
    assert cd.read_json(control.state_file)["phase"] == "application_rolled_back"
    assert not (control.state_dir / "public" / "maintenance").exists()


def test_unclean_worker_stop_keeps_maintenance_closed(tmp_path, monkeypatch):
    control, manifest = deployment_control(tmp_path, monkeypatch)
    worker = cd.QUALITY_WORKER
    old_image = "sha256:" + "a" * 64
    control.release_overlay({s: old_image for s in (*cd.APPS, "migrate", worker)})
    inventory = control.containers()
    inventory[worker] = {"id": worker, "state": "running", "health": "healthy"}
    monkeypatch.setattr(control, "containers", lambda: inventory)
    monkeypatch.setattr(control, "probe_quality_worker", lambda _: None)
    monkeypatch.setattr(cd, "command", lambda args, **kw: "137" if "{{.State.ExitCode}}" in args else old_image)
    calls = []

    def compose(*args, **kwargs):
        calls.append(args)
        if args[0] == "stop":
            inventory[worker]["state"] = "exited"

    monkeypatch.setattr(control, "compose", compose)
    with pytest.raises(cd.Refused, match="did not stop cleanly"):
        control.deploy("a" * 40, manifest)
    assert calls == [("stop", "--timeout", "120", worker)]
    assert (control.state_dir / "public" / "maintenance").exists()
    assert cd.read_json(control.state_file)["phase"] == "recovery_required"


def test_traffic_guard_preserves_online_access_during_worker_outage(tmp_path, monkeypatch):
    control, manifest = deployment_control(tmp_path, monkeypatch)
    worker = cd.QUALITY_WORKER
    control.release_overlay({**manifest["images"], worker: manifest["images"]["app"]})
    inventory = {
        s: {"state": "running", "health": "healthy"} for s in (*cd.DEPS, *cd.APPS, "nginx")
    }
    inventory[worker] = {"state": "running", "health": "unhealthy"}
    monkeypatch.setattr(control, "containers", lambda: inventory)
    monkeypatch.setattr(cd, "lock", lambda _: contextlib.nullcontext())
    assert not control.applications_ready(inventory)
    control.traffic_guard()
    assert not (control.state_dir / "public" / "maintenance").exists()

    control.maintenance(True)
    (control.state_dir / "traffic-guard-owned").touch()
    calls = []
    monkeypatch.setattr(control, "wait_ready", lambda **kwargs: calls.append(kwargs))
    control.traffic_guard()
    assert calls == [{"timeout": 15, "include_worker": False}]
    assert not (control.state_dir / "public" / "maintenance").exists()


def test_isolated_worker_validation_uses_pinned_images_and_requires_clean_exit(tmp_path, monkeypatch):
    control, _ = deployment_control(tmp_path, monkeypatch)
    backend_id = "sha256:" + "b" * 64
    redis_id = "sha256:" + "d" * 64
    calls = []

    def command(args, **kwargs):
        calls.append(args)
        if "redis-cli" in args:
            return "OK"
        if "{{.State.Status}}" in args:
            return "running"
        if "{{.State.ExitCode}}" in args:
            return "137"
        return ""

    monkeypatch.setattr(cd, "command", command)
    with pytest.raises(cd.Refused, match="failed to stop cleanly in isolation"):
        control.validate_quality_worker("isolated", "fixture-db", "fixture-redis",
                                        "fixture-worker", backend_id, redis_id)
    assert calls[0][-1] == redis_id
    assert calls[1][-2:] == ["dazah:maintenance:phase", "starting"]
    assert calls[2][-4:] == [backend_id, *cd.QUALITY_WORKER_COMMAND]
    assert ("docker", "exec", "fixture-worker", *cd.QUALITY_WORKER_PROBE) in map(tuple, calls)
    assert all("never" in args for args in calls if args[:2] == ["docker", "run"])
