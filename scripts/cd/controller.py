#!/usr/bin/env python3
"""Root-owned single-host CD controller. Never execute scripts from a release.

Configuration: /etc/dazah-cd/config.json (root-owned, not writable by runner).
The runner's candidate is a hint only; GitHub provenance is rechecked here.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

APPS = ("app", "agent-worker", "frontend")
QUALITY_WORKER = "quality-read-mirror-worker"
QUALITY_WORKER_PROFILE = "quality-mirror-worker"
QUALITY_WORKER_COMMAND = (".venv/bin/python", "-m", "app.modules.quality.read_mirror_worker")
QUALITY_WORKER_PROBE = (".venv/bin/python", "-m", "app.platform.scheduler.worker_health")
DEPS = ("db", "redis", "minio")
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
UNSAFE_PHASES = {"quiescing", "backup", "migrating", "starting", "verifying", "observing", "recovery_required"}
SHA = re.compile(r"[0-9a-f]{40}\Z")
CANDIDATES = Path("/var/lib/dazah-candidates")
# Runner hints are one small JSON file per merged SHA. The controller only reads the
# file for the SHA it is about to consider, so anything old is dead weight. Keep the
# newest few, whatever the controller state still references, and a time window so a
# delayed investigation can still see recent history.
CANDIDATE_RETENTION_DAYS = 30
CANDIDATE_MIN_KEEP = 5


class Refused(RuntimeError):
    """A safety precondition was not met; leave the existing deployment alone."""


def command(args: list[str], *, timeout: int = 60, output=None, input_data=None) -> str:
    result = subprocess.run(args, input=input_data, stdout=output or subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=timeout, check=False)
    if result.returncode:
        # Do not include command arguments, stderr, URLs or config in public logs.
        raise Refused(f"operation failed: {Path(args[0]).name}, exit={result.returncode}")
    return result.stdout.decode().strip() if output is None else ""


def atomic_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8") as handle:
        os.chmod(temp, 0o600)
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)


def read_json(path: Path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def digest(path: Path) -> str:
    checksum = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def archive_directory(source: Path, target: Path, *, timeout: int = 600) -> dict[str, object]:
    """Archive an online file set and prove the result is readable.

    ``tar`` exits 1 when files change or vanish while it reads them. That is the
    normal case for live volume data (MinIO keeps writing during the archive), and
    the archive it writes is still usable. Treating exit 1 as fatal made every
    daily backup fail with "backup archive changed during all attempts" while the
    files were in fact complete. So exit 1 is accepted, but only after listing the
    archive end-to-end; exit codes >= 2 stay fatal, and unreadable archives retry.
    """
    deadline = time.monotonic() + timeout
    for attempt in range(1, 4):
        remaining = max(1, int(deadline - time.monotonic()))
        try:
            result = subprocess.run(
                ["tar", "-czf", str(target), "-C", str(source), "."],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=remaining,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            if attempt == 3 or deadline - time.monotonic() <= 2:
                raise Refused("backup archive timed out") from exc
            time.sleep(2)
            continue
        # 2 is fatal (bad usage, unreadable path); retrying cannot help.
        if result.returncode >= 2:
            raise Refused(f"operation failed: tar, exit={result.returncode}")
        if result.returncode == 0 or target.is_file():
            listed = subprocess.run(
                ["tar", "-tzf", str(target)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=max(1, int(deadline - time.monotonic())),
                check=False,
            )
            if listed.returncode == 0:
                return {"attempts": attempt, "changed_during_read": result.returncode == 1}
        if attempt == 3 or deadline - time.monotonic() <= 2:
            raise Refused("backup archive changed during all attempts")
        time.sleep(2)
    raise Refused("backup archive did not complete")


def verified_backup_manifest(path: Path) -> dict | None:
    """Incomplete, corrupt or linked backups must never qualify for retention deletion."""
    try:
        manifest_path = path / "manifest.json"
        if path.is_symlink() or manifest_path.is_symlink() or not manifest_path.is_file():
            return None
        manifest = read_json(manifest_path)
        if not isinstance(manifest, dict) or manifest.get("kind") not in ("daily", "predeploy"):
            return None
        files = manifest.get("files")
        if not isinstance(files, dict) or not {"database.dump", "config.tar.gz", "redis.rdb"} <= files.keys():
            return None
        for name, expected in files.items():
            if not isinstance(name, str) or Path(name).name != name:
                return None
            file = path / name
            if (file.is_symlink() or not file.is_file() or not isinstance(expected, str)
                    or not re.fullmatch(r"[a-f0-9]{64}", expected) or digest(file) != expected):
                return None
        if not (path / "database.dump").stat().st_size:
            return None
        return manifest
    except (OSError, ValueError, TypeError):
        return None


def protected_release_versions(current: Path) -> set[str]:
    """Read only public deployment metadata, never the production environment file."""
    marker = current.parent / "backups" / "deploy" / "last-success"
    versions = set()
    if marker.is_symlink() or not marker.is_file():
        return versions
    record = dict(line.split("=", 1) for line in marker.read_text().splitlines() if "=" in line)
    version = record.get("version", "")
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}", version):
        versions.add(version)
    backup = Path(record.get("backup", ""))
    if (backup.is_absolute() and not backup.is_symlink()
            and backup.resolve().parent == marker.parent.resolve()):
        prior = backup / "current-version"
        if prior.is_file() and not prior.is_symlink():
            version = prior.read_text().strip()
            if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}", version):
                versions.add(version)
    return versions


def restore_archive(archive: Path, target: Path) -> None:
    """Restore only inside a new root-private drill directory, never into live volumes."""
    target.mkdir(mode=0o700)
    with tarfile.open(archive) as package:
        for member in package:
            destination = target / member.name
            if (Path(member.name).is_absolute() or not destination.resolve().is_relative_to(target.resolve())
                    or not (member.isfile() or member.isdir())):
                raise Refused("unsupported or unsafe backup archive entry")
    command(["tar", "-xzf", str(archive), "-C", str(target), "--no-same-owner", "--no-same-permissions"], timeout=600)


def in_window(now: dt.datetime, *, switch: bool = False) -> bool:
    local = now.astimezone(ZoneInfo("Asia/Shanghai"))
    minute = local.hour * 60 + local.minute
    return 120 <= minute < (270 if switch else 300)


def migration_target(policy: dict, source_head: str, before: str) -> str:
    """A reviewed temporary hold never stamps or downgrades a database."""
    hold = policy.get("deployment_hold")
    if hold is None:
        return source_head
    target = hold.get("target_revision", "")
    if (hold.get("source_head") != source_head
            or not re.fullmatch(r"[A-Za-z0-9_]+", target)
            or target == source_head or not hold.get("review_reference")
            or before not in hold.get("allowed_from_revisions", [])):
        raise Refused("deployment migration hold requires renewed review")
    return target


def root_readonly(path: Path) -> None:
    info = path.stat()
    if path.is_symlink() or info.st_uid != 0 or info.st_mode & 0o022:
        raise Refused("offline cache must be root-owned and not group/world writable")


def offline_context_args(references: set[str], policy: dict, root: Path) -> list[str]:
    """Bind only verified pinned OCI content; never substitute mutable image tags."""
    args = []
    for number, ref in enumerate(sorted(references)):
        if not re.fullmatch(r"[A-Za-z0-9./:_-]+@sha256:[a-f0-9]{64}", ref):
            raise Refused("offline image reference is not pinned")
        name = policy.get("images", {}).get(ref, "")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            raise Refused("verified offline image is missing")
        layout = root / name
        if layout.is_symlink() or layout.resolve().parent != root.resolve():
            raise Refused("unsafe offline image directory")
        blobs = layout / "blobs" / "sha256"
        if not blobs.is_dir() or not blobs.resolve().is_relative_to(layout.resolve()):
            raise Refused("offline image content is missing")
        for blob in blobs.iterdir():
            if (blob.is_symlink() or not blob.is_file()
                    or not re.fullmatch(r"[a-f0-9]{64}", blob.name) or digest(blob) != blob.name):
                raise Refused("offline image checksum mismatch")
        expected = ref.rsplit(":", 1)[1]
        try:
            if (layout / "oci-layout").is_symlink():
                raise ValueError("layout symlink")
            if read_json(layout / "oci-layout")["imageLayoutVersion"] != "1.0.0":
                raise ValueError("layout version")
            image = read_json(blobs / expected)
            if "manifests" in image:
                descriptor = next(item for item in image["manifests"]
                                  if item.get("platform", {}).get("os") == "linux"
                                  and item["platform"].get("architecture") == "amd64")
                if not re.fullmatch(r"sha256:[a-f0-9]{64}", descriptor["digest"]):
                    raise ValueError("manifest digest")
                image = read_json(blobs / descriptor["digest"][7:])
            for descriptor in [image["config"], *image["layers"]]:
                value = descriptor["digest"]
                if not re.fullmatch(r"sha256:[a-f0-9]{64}", value):
                    raise ValueError("descriptor digest")
                if (blobs / value[7:]).stat().st_size != descriptor["size"]:
                    raise ValueError("descriptor size")
            config = read_json(blobs / image["config"]["digest"][7:])
            if config.get("os") != "linux" or config.get("architecture") != "amd64":
                raise ValueError("platform")
        except (KeyError, TypeError, ValueError, OSError, StopIteration) as exc:
            raise Refused("offline image is incomplete or has the wrong platform") from exc
        store = f"dazah-cache-{number}"
        args += ["--oci-layout", f"{store}={layout}"]
        canonical = ref
        if "/" not in ref:
            canonical = "docker.io/library/" + ref
        elif not any(char in ref.split("/", 1)[0] for char in ".:"):
            canonical = "docker.io/" + ref
        for alias in sorted({ref, canonical}):
            args += ["--opt", f"context:{alias}=oci-layout://{store}@sha256:{expected}"]
    return args


def validate_candidate(candidate: dict, branch: dict, run: dict, jobs: list[dict]) -> str:
    sha = candidate.get("sha", "")
    if not SHA.fullmatch(sha):
        raise Refused("invalid candidate SHA")
    if branch.get("commit", {}).get("sha") != sha or not branch.get("protected"):
        raise Refused("candidate is not the current protected main")
    if (run.get("head_sha") != sha or run.get("head_branch") != "main"
            or run.get("event") != "push" or run.get("path") != ".github/workflows/ci.yml"
            or run.get("repository", {}).get("full_name") != candidate.get("repository")
            or run.get("conclusion") not in (None, "success")):
        raise Refused("CI provenance mismatch")
    gates = [job for job in jobs if job.get("name") == "CI Gate"]
    if len(gates) != 1 or gates[0].get("conclusion") != "success":
        raise Refused("CI Gate did not succeed")
    if any(job.get("conclusion") in ("failure", "cancelled", "timed_out")
           for job in jobs if job.get("name") != "Frontend Flaky Quarantine"):
        raise Refused("CI has a failed required job")
    return sha


def build_network(ssh_proxy: bool) -> tuple[urllib.request.OpenerDirector, list[str]]:
    """Use only the operator's fixed loopback bridge, never application proxy settings."""
    if not isinstance(ssh_proxy, bool):
        raise Refused("ssh_build_proxy must be a boolean")
    if not ssh_proxy:
        return urllib.request.build_opener(), []
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({
        "http": "http://127.0.0.1:17897", "https": "http://127.0.0.1:17897",
    }))
    try:
        request = urllib.request.Request("https://github.com/", method="HEAD")
        with opener.open(request, timeout=10) as response:
            if response.status != 200:
                raise Refused("SSH build proxy unavailable; postpone build")
    except OSError as exc:
        raise Refused("SSH build proxy unavailable; postpone build") from exc
    args = []
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        args.extend(["--opt", f"build-arg:{name}=http://127.0.0.1:17898"])
    return opener, args


class Controller:
    def __init__(self, config: dict):
        self.config = config
        self.data = Path(config["data_root"])
        self.current = Path(config["current"])
        self.state_dir = Path(config.get("state_dir", "/var/lib/dazah-cd"))
        self.state_dir.mkdir(parents=True, exist_ok=True)
        (self.state_dir / "public").mkdir(exist_ok=True)
        os.chmod(self.state_dir / "public", 0o755)
        self.state_file = self.state_dir / "state.json"

    def event(self, kind: str, **fields) -> None:
        value = {"time": dt.datetime.now(dt.timezone.utc).isoformat(), "event": kind,
                 "remote_alert": "not_enabled", "external_backup": "not_enabled", **fields}
        # Host state stays on SSD, so mount failures remain observable.
        with (self.state_dir / "events.jsonl").open("a") as handle:
            handle.write(json.dumps(value) + "\n")
        print(json.dumps(value), flush=True)

    def phase(self, name: str, **fields) -> None:
        previous = read_json(self.state_file, {})
        atomic_json(self.state_file, {**previous, **fields, "phase": name})
        self.event("phase", phase=name)

    def mount_check(self) -> None:
        # Plain UUID output loses empty rows after strip(): an overlaid tmpfs can
        # hide the expected disk while the old mount's UUID still appears valid.
        try:
            mounts = json.loads(command([
                "findmnt", "--json", "--output", "TARGET,SOURCE,FSTYPE,UUID,FSROOT",
                "--mountpoint", "/data",
            ]))["filesystems"]
            if not isinstance(mounts, list) or len(mounts) != 1:
                raise ValueError("ambiguous mount stack")
            mount = mounts[0]
            if (not isinstance(mount, dict) or not self.config.get("data_uuid")
                    or mount.get("uuid") != self.config["data_uuid"]
                    or mount.get("target") != "/data" or mount.get("fsroot") != "/"
                    or mount.get("fstype") != "ext4"):
                raise ValueError("unexpected mount identity")
            source = Path(mount["source"]).stat()
            if not stat.S_ISBLK(source.st_mode) or Path("/data").stat().st_dev != source.st_rdev:
                raise ValueError("path does not resolve to the expected block device")
        except (KeyError, TypeError, ValueError, OSError) as exc:
            raise Refused("data disk UUID or effective mount mismatch") from exc
        if self.data.resolve() != Path("/data/dazah"):
            raise Refused("unexpected data root")

    def compose(self, *args: str, timeout=180, output=None) -> str:
        files = ["compose.yml", "compose.edge.yml", "compose.release.yml"]
        argv = ["docker", "compose", "--project-name", "dazah", "--env-file", str(self.current / ".env")]
        for name in files:
            if (self.current / name).exists():
                argv += ["-f", str(self.current / name)]
        if QUALITY_WORKER in self.runtime_apps():
            argv += ["--profile", QUALITY_WORKER_PROFILE]
        return command(argv + list(args), timeout=timeout, output=output)

    def worker_requested(self) -> bool:
        mode = self.config.get("quality_read_mirror_scheduler", "api")
        if mode not in ("api", "worker"):
            raise Refused("invalid quality read mirror scheduler mode")
        return mode == "worker"

    def runtime_apps(self) -> tuple[str, ...]:
        overlay = read_json(self.current / "compose.release.yml", {})
        return (*APPS, QUALITY_WORKER) if QUALITY_WORKER in overlay.get("services", {}) else APPS

    def applications_ready(self, inventory: dict, *, proxy: bool = True) -> bool:
        apps = self.runtime_apps()
        required = (*DEPS, *apps)
        if proxy:
            required += ("nginx",)
        if not all(self.healthy(inventory.get(service, {})) for service in required):
            return False
        worker = inventory.get(QUALITY_WORKER, {})
        if QUALITY_WORKER in apps:
            return worker.get("health") == "healthy"
        return worker.get("state") in (None, "created", "exited")

    def probe_quality_worker(self, inventory: dict) -> None:
        services = read_json(self.current / "compose.release.yml", {})["services"]
        expected = services["app"]["image"]
        if services[QUALITY_WORKER]["image"] != expected:
            raise Refused("quality mirror worker image differs from the pinned backend")
        for service in ("app", QUALITY_WORKER):
            actual = command(["docker", "inspect", "--format", "{{.Image}}", inventory[service]["id"]])
            if actual != expected:
                raise Refused("running quality mirror worker or backend image differs from the release")
        mode_selector = ('{{range .Config.Env}}{{if eq . "QUALITY_READ_MIRROR_SCHEDULER=worker"}}'
                         'worker{{end}}{{end}}')
        if command(["docker", "inspect", "--format", mode_selector, inventory["app"]["id"]]) != "worker":
            raise Refused("API is not configured to hand off quality mirror scheduling")
        self.compose("exec", "-T", QUALITY_WORKER, *QUALITY_WORKER_PROBE, timeout=20)

    def stop_quality_worker(self) -> None:
        if QUALITY_WORKER not in self.runtime_apps():
            return
        was_running = self.containers().get(QUALITY_WORKER, {}).get("state") == "running"
        self.compose("stop", "--timeout", "120", QUALITY_WORKER, timeout=150)
        stopped = self.containers().get(QUALITY_WORKER, {})
        if stopped.get("state") not in (None, "created", "exited"):
            raise Refused("quality mirror worker did not stop")
        if was_running and stopped.get("state") == "exited":
            exit_code = command(["docker", "inspect", "--format", "{{.State.ExitCode}}", stopped["id"]])
            if exit_code != "0":
                raise Refused("quality mirror worker did not stop cleanly")

    def restore_application_release(self, images: dict, phase: str) -> None:
        try:
            self.stop_quality_worker()
            self.release_overlay(images)
            self.resume_work()
            self.compose("up", "-d", "--no-deps", *self.runtime_apps())
            self.compose("up", "-d", "--no-deps", "--force-recreate", "nginx")
            self.wait_ready()
            self.maintenance(False)
        except Exception:
            self.phase("recovery_required", traffic_opened=False)
            raise
        self.phase(phase, traffic_opened=True)

    def maintenance(self, active: bool) -> None:
        marker = self.state_dir / "public" / "maintenance"
        if active:
            marker.touch(mode=0o600)
            # nginx runs unprivileged inside its container; marker contains no data.
            os.chmod(marker, 0o644)
        else:
            if marker.exists():
                self.business_phase("draining")
                self.wait_work_finished()
            self.business_phase("normal")
            marker.unlink(missing_ok=True)
            (self.state_dir / "public" / "status.json").unlink(missing_ok=True)

    def business_phase(self, phase: str) -> None:
        code = "import asyncio,sys; from app.core.maintenance import set_release_phase; asyncio.run(set_release_phase(sys.argv[1]))"
        self.compose("exec", "-T", "app", ".venv/bin/python", "-c", code, phase, timeout=15)

    def release_backend(self, operation: str, *args):
        code = ("import asyncio,json,sys; from app.core import maintenance; "
                "print(json.dumps(asyncio.run(getattr(maintenance, sys.argv[1])(*json.loads(sys.argv[2])))))")
        return json.loads(self.compose("exec", "-T", "app", ".venv/bin/python", "-c", code,
                                       operation, json.dumps(args), timeout=15))

    def release_preflight(self) -> None:
        report = self.release_backend("release_preflight")
        self.event("release_preflight", blocking=report["blocking"], activities=report["activities"])

    def prepare_release(self, seconds: int | None = None, *, timeout: int = 120,
                        enforce_window: bool = False) -> None:
        seconds = self.notice_seconds(seconds)
        marker = self.state_dir / "public" / "maintenance"
        if marker.exists():
            self.maintenance_on()
            return

        token = uuid4().hex
        # Cover the online wait, notice and final checks. Expiry recovers from a killed controller.
        if not self.release_backend("pause_background_work", token, timeout + seconds + 120):
            raise Refused("background scheduling is already paused by another release")
        draining = False
        try:
            deadline = time.monotonic() + timeout
            report = self.release_backend("release_preflight", token)
            self.event("release_preflight", blocking=report["blocking"], activities=report["activities"])
            while report["pause_owned"] and report["blocking"] and time.monotonic() < deadline:
                time.sleep(max(0, min(3, deadline - time.monotonic())))
                report = self.release_backend("release_preflight", token)
            if not report["pause_owned"]:
                raise Refused("background scheduling pause was lost before maintenance")
            if report["blocking"] or time.monotonic() >= deadline:
                self.event("online_drain_timeout", blocking=report["blocking"], activities=report["activities"])
                raise Refused("online drain timed out; public traffic remains open")

            self.announce(seconds)
            if enforce_window and not in_window(dt.datetime.now(dt.timezone.utc), switch=True):
                raise Refused("switch cutoff reached during maintenance notice")
            report = self.release_backend("release_preflight", token)
            if not report["pause_owned"] or report["blocking"]:
                self.event("release_preflight_changed", blocking=report["blocking"], activities=report["activities"])
                raise Refused("online drain could not be confirmed at cutover; public traffic remains open")
            self.maintenance_on()
            draining = True
        finally:
            if not marker.exists():
                (marker.parent / "status.json").unlink(missing_ok=True)
            if draining or not marker.exists():
                try:
                    self.release_backend("resume_background_work", token)
                except (Refused, OSError, ValueError, subprocess.TimeoutExpired):
                    self.event("background_pause_release_failed", recovery="lease expiry")

    def resume_work(self) -> None:
        """Permit bootstrap work while the public gate stays closed."""
        code = "import asyncio; from app.core.maintenance import set_release_phase; asyncio.run(set_release_phase('starting'))"
        self.compose("run", "--rm", "--no-deps", "--entrypoint", ".venv/bin/python", "migrate", "-c", code)

    def open_work(self) -> None:
        self.wait_ready()
        self.business_phase("draining")
        self.wait_work_finished()
        self.business_phase("normal")

    def wait_work_finished(self, timeout: int = 120) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            code = "import asyncio; from app.core.maintenance import drain_report; print(asyncio.run(drain_report()))"
            report = json.loads(self.compose("exec", "-T", "app", ".venv/bin/python", "-c", code, timeout=15))
            if report.get("active") == 0:
                return
            time.sleep(3)
        raise Refused("unfinished business work blocks reopening; maintenance remains closed")

    def notice_seconds(self, seconds: int | None) -> int:
        seconds = self.config.get("maintenance_notice_seconds", 180) if seconds is None else seconds
        if isinstance(seconds, bool) or not isinstance(seconds, int) or not 0 <= seconds <= 3600:
            raise Refused("maintenance notice must be between 0 and 3600 seconds")
        return seconds

    def announce(self, seconds: int | None = None) -> None:
        seconds = self.notice_seconds(seconds)
        if (self.state_dir / "public" / "maintenance").exists():
            return
        # Capability check happens before publishing a promise to users.
        self.business_phase("normal")
        path = self.state_dir / "public" / "status.json"
        atomic_json(path, {"phase": "announced", "starts_at": int(time.time()) + seconds})
        os.chmod(path, 0o644)
        self.event("maintenance_announced", notice_seconds=seconds)
        deadline = time.monotonic() + seconds
        try:
            # A local marker is not proof that the running proxy exposes it.
            # Check the mounted config and HTML injection before counting down.
            status = self.compose("exec", "-T", "nginx", "wget", "-Y", "off", "-qO-",
                                  "http://127.0.0.1:8090/__dazah_maintenance_status", timeout=15)
            try:
                delivered = json.loads(status)
            except (ValueError, TypeError) as exc:
                raise Refused("maintenance announcement is not served by the running proxy") from exc
            if delivered != read_json(path):
                raise Refused("maintenance announcement differs from the published countdown")
            html = self.compose("exec", "-T", "nginx", "wget", "-Y", "off", "-qO-",
                                "--header=Accept: text/html", "http://127.0.0.1:8090/login", timeout=15)
            if '<script src="/__dazah_maintenance_watch.js"></script>' not in html:
                raise Refused("maintenance observer is not attached to the running frontend")
            while time.monotonic() < deadline:
                inventory = self.containers()
                if not all(self.healthy(inventory.get(s, {})) for s in (*DEPS, *APPS, "nginx")):
                    self.maintenance(True)
                    raise Refused("service became unavailable during maintenance notice")
                if not self.applications_ready(inventory):
                    raise Refused("quality mirror scheduler became unavailable during maintenance notice")
                time.sleep(min(3, max(0, deadline - time.monotonic())))
        except BaseException:
            path.unlink(missing_ok=True)
            raise

    def wait_ready(self, timeout=180, *, include_worker=True) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            inventory = self.containers()
            ready = all(self.healthy(inventory.get(s, {})) for s in (*DEPS, *APPS, "nginx"))
            if ready and (not include_worker or self.applications_ready(inventory)):
                self.compose("exec", "-T", "db", "sh", "-c", 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"')
                self.compose("exec", "-T", "redis", "redis-cli", "ping")
                self.compose("exec", "-T", "minio", "curl", "-fsS", "http://127.0.0.1:9000/minio/health/ready")
                self.compose("exec", "-T", "nginx", "nginx", "-t")
                self.compose("exec", "-T", "nginx", "wget", "-Y", "off", "-q", "--spider", "http://frontend:3000/login")
                self.compose("exec", "-T", "app", ".venv/bin/python", "-c",
                             "from urllib.request import urlopen; assert urlopen('http://127.0.0.1:8000/health', timeout=5).status == 200")
                for route in ("health", "login"):
                    self.compose("exec", "-T", "nginx", "wget", "-Y", "off", "-q", "--spider",
                                 f"http://127.0.0.1:8090/{route}")
                probe = Path(__file__).with_name("readiness.py").read_text()
                self.compose("exec", "-T", "app", ".venv/bin/python", "-c", probe, timeout=20)
                self.verify_schema()
                if include_worker and QUALITY_WORKER in self.runtime_apps():
                    self.probe_quality_worker(inventory)
                return
            time.sleep(5)
        raise Refused("application readiness timeout")

    def verify_schema(self) -> None:
        heads = self.compose("exec", "-T", "app", ".venv/bin/python", "-c",
                             "from alembic.config import Config; from alembic.script import ScriptDirectory; "
                             "print('\\n'.join(ScriptDirectory.from_config(Config('alembic.ini')).get_heads()))").splitlines()
        before = self.revision()
        if len(heads) != 1 or not re.fullmatch(r"[A-Za-z0-9_]+", before):
            raise Refused("schema must have one code head and one database revision")
        policy = read_json(self.current / "migration-policy.json", {})
        if before != heads[0] and before != migration_target(policy, heads[0], before):
            raise Refused("database revision does not match the reviewed deployment target")

    def maintenance_on(self) -> None:
        (self.state_dir / "traffic-guard-owned").unlink(missing_ok=True)
        self.maintenance(True)
        self.business_phase("draining")
        self.event("maintenance_enabled")

    def maintenance_off(self) -> None:
        self.wait_ready()
        self.maintenance(False)
        self.event("maintenance_disabled_after_verification")

    def guard_readiness(self) -> tuple[bool, bool]:
        """An empty drain may need to admit worker DB probes before full readiness."""
        inventory = self.containers()
        worker = inventory.get("agent-worker", {})
        bootstrap = (
            all(self.healthy(inventory.get(s, {})) for s in (*DEPS, "app", "frontend", "nginx"))
            and inventory.get("migrate", {}).get("state") != "running"
            and worker.get("state") == "running"
        )
        return bootstrap, bootstrap and self.healthy(worker)

    def recover_boot(self, history: Path, boot: str, gate_owned: bool) -> None:
        """Only trust boots previously witnessed by the root-owned controller."""
        boots = read_json(history, [])
        if not isinstance(boots, list) or not all(isinstance(b, str) for b in boots):
            raise Refused("invalid host boot history")
        previous = [b for b in boots if b != boot]
        # On a fast boot the first poll may find all services healthy. Clean up
        # once in that case too, without changing admission or closing traffic.
        if gate_owned or (previous and boot not in boots):
            removed = self.release_backend("recover_boot_activities", boot, previous, gate_owned)
            if removed:
                self.event("preboot_activities_removed", count=removed)
        if boot not in boots:
            atomic_json(history, [*previous[-7:], boot])

    def traffic_guard(self) -> None:
        """Close on unavailability; only reopen gates owned by this observer."""
        marker = self.state_dir / "public" / "maintenance"
        owned = self.state_dir / "traffic-guard-owned"
        try:
            bootstrap, ready = self.guard_readiness()
        except (Refused, OSError, ValueError, subprocess.TimeoutExpired):
            bootstrap = ready = False
        if not ready and not (bootstrap and marker.exists() and owned.exists()):
            # A deployment can hold the lock for several minutes with the gate
            # already closed. There is no state to change or ownership to claim.
            if marker.exists():
                return
            with lock(Path("/var/lock/dazah-deploy.lock")):
                if not marker.exists():
                    owned.touch()
                    self.maintenance(True)
                    self.event("traffic_guard_closed")
            return
        history = self.state_dir / "traffic-guard-boots.json"
        boot = BOOT_ID.read_text().strip() if BOOT_ID.exists() else None
        if boot and (UUID(boot).version != 4 or str(UUID(boot)) != boot):
            raise Refused("invalid host boot identity")
        if not owned.exists() and (marker.exists() or not boot or boot in read_json(history, [])):
            return
        with lock(Path("/var/lock/dazah-deploy.lock")):
            # Ownership and deployment blockers may change before lock acquisition.
            gate_owned = owned.exists()
            if marker.exists() != gate_owned:
                return
            if read_json(self.state_file, {}).get("phase") in UNSAFE_PHASES:
                return
            if any(record.get("blocked") for record in read_json(self.state_dir / "watchdog.json", {}).values()):
                return
            bootstrap, ready = self.guard_readiness()
            if not bootstrap:
                return
            if boot:
                self.recover_boot(history, boot, gate_owned)
            if not gate_owned or not ready:
                return
            self.wait_ready(timeout=15, include_worker=False)
            self.maintenance(False)
            owned.unlink(missing_ok=True)
            self.event("traffic_guard_reopened")

    def drain(self) -> None:
        self.business_phase("draining")
        end = time.monotonic() + 120
        while time.monotonic() < end:
            status = self.compose("exec", "-T", "nginx", "wget", "-Y", "off", "-qO-", "http://127.0.0.1:8089/status")
            match = re.search(r"Reading:\s+(\d+) Writing:\s+(\d+)", status)
            if match and sum(map(int, match.groups())) <= 1:
                code = "import asyncio; from app.core.maintenance import drain_report; print(asyncio.run(drain_report()))"
                report = json.loads(self.compose("exec", "-T", "app", ".venv/bin/python", "-c", code, timeout=15))
                if report.get("active") == 0:
                    return
            time.sleep(3)
        raise Refused("active requests or business tasks did not drain; maintenance remains closed")

    def revision(self) -> str:
        # Only schema revision is returned; no connection settings or row data.
        return self.compose("exec", "-T", "db", "sh", "-c",
                            'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "select version_num from alembic_version order by version_num"')

    @staticmethod
    def validate_release_images(images: dict, *, worker: bool) -> None:
        required = {*APPS, "migrate"}
        if worker:
            required.add(QUALITY_WORKER)
        if not isinstance(images, dict) or set(images) != required:
            raise Refused("incomplete application image set for the quality mirror scheduler mode")
        if any(not isinstance(image, str) or not re.fullmatch(r"sha256:[a-f0-9]{64}", image)
               for image in images.values()):
            raise Refused("image must be pinned by local content ID")
        if images["agent-worker"] != images["app"]:
            raise Refused("Agent worker must use the pinned backend image")
        if worker and images[QUALITY_WORKER] != images["app"]:
            raise Refused("quality mirror worker must use the pinned backend image")

    def release_overlay(self, images: dict) -> None:
        worker = QUALITY_WORKER in images
        self.validate_release_images(images, worker=worker)
        services = {service: {"image": image, "pull_policy": "never"} for service, image in images.items()}
        services["app"]["environment"] = {
            "QUALITY_READ_MIRROR_SCHEDULER": "worker" if worker else "api",
        }
        atomic_json(self.current / "compose.release.yml", {"services": services})

    def site_checksums(self) -> dict:
        names = ("compose.yml", "compose.edge.yml", ".env", "nginx.default.conf",
                 "nginx-maintenance.conf", "nginx-capacity.conf", "migration-policy.json")
        return {name: digest(self.current / name) for name in names if (self.current / name).is_file()}

    def deploy(self, sha: str, manifest: dict, *, enforce_window: bool = False) -> None:
        self.mount_check()
        if shutil.disk_usage("/").free < 20 * 1024**3 or shutil.disk_usage(self.data).free < 50 * 1024**3:
            raise Refused("disk headroom insufficient for release switch")
        if manifest.get("site_files") != self.site_checksums():
            raise Refused("site configuration changed since validation")
        worker = self.worker_requested()
        self.validate_release_images(manifest.get("images", {}), worker=worker)
        if worker and QUALITY_WORKER not in self.compose(
            "--profile", QUALITY_WORKER_PROFILE, "config", "--services"
        ).splitlines():
            raise Refused("site Compose does not define the quality mirror worker")
        prior_state = read_json(self.state_file, {})
        before = self.revision()
        migration = manifest.get("migration", {})
        if migration.get("from_revision") != before or not migration.get("to_revision"):
            raise Refused("migration baseline changed since validation")
        changed = before != migration["to_revision"]
        if changed and migration.get("backward_compatible") is not True:
            raise Refused("migration not approved for unattended deployment")
        previous = {}
        inventory = self.containers()
        if not self.applications_ready(inventory, proxy=False):
            raise Refused("existing deployment is not healthy; refusing upgrade")
        previous_apps = self.runtime_apps()
        if QUALITY_WORKER in previous_apps:
            self.probe_quality_worker(inventory)
        for service in previous_apps:
            previous[service] = command(["docker", "inspect", "--format", "{{.Image}}", inventory[service]["id"]])
        previous["migrate"] = previous["app"]
        atomic_json(self.state_dir / "previous-images.json", previous)
        self.prepare_release(enforce_window=enforce_window)
        self.phase("quiescing", candidate_sha=sha, previous_revision=before, traffic_opened=False)
        migrated = False
        # Failure to drain must not restart containers or reopen traffic.
        self.drain()
        try:
            self.stop_quality_worker()
        except Exception:
            self.phase("recovery_required", traffic_opened=False)
            raise
        try:
            self.compose("stop", "--timeout", "120", "agent-worker", "app", "frontend", timeout=400)
            self.phase("backup")
            backup = self.backup("predeploy")
            self.phase("backup", backup=str(backup))
            self.release_overlay(manifest["images"])
            profile = ("--profile", QUALITY_WORKER_PROFILE) if worker else ()
            self.compose(*profile, "config", "--quiet")
        except Exception:
            self.restore_application_release(previous, "aborted_before_migration")
            raise
        try:
            self.phase("migrating")
            self.compose("run", "--rm", "--no-deps", "migrate", ".venv/bin/alembic", "upgrade", migration["to_revision"], timeout=300)
            if self.revision() != migration["to_revision"]:
                raise Refused("migration revision verification failed")
            migrated = True
            self.phase("starting")
            self.resume_work()
            for service in self.runtime_apps():
                self.compose("up", "-d", "--no-deps", service)
            self.compose("up", "-d", "--no-deps", "--force-recreate", "nginx")
            self.phase("verifying")
            self.wait_ready()
        except Exception:
            if migrated and (not changed or migration.get("backward_compatible") is True):
                self.restore_application_release(previous, "application_rolled_back")
            else:
                self.phase("recovery_required")
            raise
        self.maintenance(False)
        self.phase("observing", traffic_opened=True)
        try:
            for _ in range(10):
                command(["curl", "-fsS", "--max-time", "10", "http://127.0.0.1/health"])
                command(["curl", "-fsS", "--max-time", "10", "http://127.0.0.1/login"])
                self.wait_ready(timeout=15)
                time.sleep(30)
        except Exception:
            # Never restore an old database after new writes have been admitted.
            self.phase("recovery_required", traffic_opened=True)
            self.maintenance(True)
            raise
        self.phase("success", successful_sha=sha,
                   previous_successful_sha=prior_state.get("successful_sha"),
                   previous_backup=prior_state.get("backup"), traffic_opened=True)
        atomic_json(self.data / "releases" / sha / "success.json", {"completed": time.time()})
        self.prune_releases()

    def prune_releases(self) -> None:
        self.mount_check()
        root = self.data / "releases"
        state = read_json(self.state_file, {})
        completed = [p for p in root.iterdir() if SHA.fullmatch(p.name) and not p.is_symlink()
                     and (p / "success.json").is_file() and (p / "manifest.json").is_file()]
        completed.sort(key=lambda p: read_json(p / "success.json")["completed"], reverse=True)
        protected = {state.get("successful_sha"), state.get("previous_successful_sha")}
        keep = set(completed[:3]) | {p for p in completed if p.name in protected}
        backup_images = set()
        for manifest_path in (self.data / "backups").glob("*/manifest.json"):
            if not manifest_path.parent.is_symlink():
                backup_images.update(read_json(manifest_path).get("images", {}).values())
        keep.update(p for p in completed if set(read_json(p / "manifest.json")["images"].values()) & backup_images)
        kept_images = {image for p in keep for image in read_json(p / "manifest.json")["images"].values()}
        for path in completed:
            if path in keep:
                continue
            if path.resolve().parent != root.resolve():
                raise Refused("release cleanup escaped root")
            old_images = set(read_json(path / "manifest.json")["images"].values()) - kept_images
            for image in old_images:
                if re.fullmatch(r"sha256:[a-f0-9]{64}", image):
                    # No force: Docker refuses images referenced by any container/tag.
                    subprocess.run(["docker", "image", "rm", image], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=30)
            shutil.rmtree(path)
            self.event("expired_release_removed", sha=path.name)

    def containers(self) -> dict:
        ids = command(["docker", "ps", "-aq", "--filter", "label=com.docker.compose.project=dazah"]).split()
        result = {}
        for cid in ids:
            # Select only non-secret fields; never read Config.Env.
            value = command(["docker", "inspect", "--format",
                             '{"name":{{json .Name}},"state":{{json .State.Status}},'
                             '"health":{{if .State.Health}}{{json .State.Health.Status}}{{else}}"none"{{end}},'
                             '"restarts":{{.RestartCount}},"service":{{json (index .Config.Labels "com.docker.compose.service")}}}', cid])
            item = json.loads(value)
            result[item["service"]] = {**item, "id": cid}
        return result

    @staticmethod
    def healthy(item: dict) -> bool:
        return item.get("state") == "running" and item.get("health") in ("healthy", "none")

    def backup(self, kind="daily") -> Path:
        self.mount_check()
        if shutil.disk_usage(self.data).free < 10 * 1024**3:
            raise Refused("backup disk space insufficient")
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        target = self.data / "backups" / f"{kind}-{stamp}"
        target.mkdir(parents=True, mode=0o700)
        inventory = self.containers()
        if not all(self.healthy(inventory.get(s, {})) for s in DEPS):
            raise Refused("backup dependencies not ready")
        with (target / "database.dump").open("wb") as handle:
            command(["docker", "exec", inventory["db"]["id"], "sh", "-c",
                     'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc'],
                    timeout=600, output=handle)
        # Use a Redis-generated snapshot; copying live AOF files alone is not a restore point.
        redis_snapshot = f"/tmp/dazah-cd-{stamp}.rdb"
        try:
            command(["docker", "exec", inventory["redis"]["id"], "redis-cli", "--rdb", redis_snapshot], timeout=300)
            command(["docker", "cp", f"{inventory['redis']['id']}:{redis_snapshot}", str(target / "redis.rdb")], timeout=120)
        finally:
            command(["docker", "exec", inventory["redis"]["id"], "rm", "-f", redis_snapshot])
        # Persistent file stores. Online copies are explicitly not a cross-store snapshot.
        volumes: list[str] = []
        archive_attempts = {}
        for service in ("app", "agent-worker", "minio", "redis"):
            if service not in inventory:
                raise Refused("persistent service missing")
            mounts = json.loads(command(["docker", "inspect", "--format", "{{json .Mounts}}", inventory[service]["id"]]))
            for mount in mounts:
                if mount["Type"] == "volume" and mount["Source"] not in volumes:
                    source = Path(mount["Source"])
                    if not source.is_relative_to("/var/lib/docker/volumes"):
                        raise Refused("unrecognized volume location")
                    volumes.append(str(source))
                    filename = f"{mount['Name']}.tar.gz"
                    archive_attempts[filename] = archive_directory(source, target / filename)
        archive_attempts["config.tar.gz"] = archive_directory(self.current, target / "config.tar.gz", timeout=120)
        files = {p.name: digest(p) for p in target.iterdir() if p.is_file()}
        if not (target / "database.dump").stat().st_size:
            raise Refused("empty database backup")
        references = [command(["docker", "inspect", "--format", "{{.Config.Image}}", inventory[s]["id"]]) for s in APPS]
        tagged = [ref for ref in references
                  if re.fullmatch(r"dazah/(backend|frontend):[A-Za-z0-9][A-Za-z0-9._-]{0,80}", ref)]
        versions = {ref.rsplit(":", 1)[1] for ref in tagged}
        release_version = next(iter(versions)) if len(versions) == 1 and len(tagged) == len(APPS) else None
        atomic_json(target / "manifest.json", {"kind": kind, "files": files,
                    "release_version": release_version, "archive_attempts": archive_attempts,
                    "database_revision": self.revision(),
                    "consistency": "writers_stopped" if kind == "predeploy" else "online_independent_copies",
                    "images": {s: command(["docker", "inspect", "--format", "{{.Image}}", inventory[s]["id"]]) for s in (*self.runtime_apps(), *DEPS)},
                    "external": False})
        self.event("backup_complete", backup=target.name)
        self.prune_backups()
        return target

    def prune_backups(self) -> None:
        """Remove only completed backups under the checked data mount."""
        self.mount_check()
        root = self.data / "backups"
        state = read_json(self.state_file, {})
        protected = {state.get("backup"), state.get("previous_backup")}
        manifests = {p: manifest for p in (*root.glob("daily-*"), *root.glob("predeploy-*"))
                     if (manifest := verified_backup_manifest(p)) is not None}
        daily = sorted((p for p in manifests if p.name.startswith("daily-")), reverse=True)
        before = sorted((p for p in manifests if p.name.startswith("predeploy-")), reverse=True)
        weeks = {}
        months = {}
        for path in daily:
            try:
                date = dt.datetime.strptime(path.name[6:14], "%Y%m%d").date()
            except ValueError:
                continue
            weeks.setdefault(date.isocalendar()[:2], path)
            months.setdefault((date.year, date.month), path)
        keep = set(daily[:7] + list(weeks.values())[:4] + list(months.values())[:6] + before[:3])
        for version in protected_release_versions(self.current):
            match = next((p for p in sorted(manifests, reverse=True)
                          if manifests[p].get("release_version") == version), None)
            if match is not None:
                keep.add(match)
        for path in (*daily, *before):
            if path in keep or str(path) in protected:
                continue
            if path.resolve().parent != root.resolve():
                raise Refused("backup cleanup escaped root")
            shutil.rmtree(path)
            self.event("expired_backup_removed", backup=path.name)

    def prune_candidates(self, keep_days: int = CANDIDATE_RETENTION_DAYS,
                         keep_newest: int = CANDIDATE_MIN_KEEP) -> list[str]:
        """Delete stale runner candidate hints; never touch anything else.

        Only regular files named after a full commit SHA are candidates, so the
        runner cannot smuggle other names into the directory and have this clean
        them up. The newest hints, anything the controller state still references
        and everything inside the retention window are preserved.
        """
        if not CANDIDATES.is_dir() or CANDIDATES.is_symlink():
            return []
        state = read_json(self.state_file, {})
        referenced = {
            value
            for key in ("sha", "candidate", "candidate_sha", "deployed_sha")
            if isinstance(value := state.get(key), str) and SHA.fullmatch(value)
        }
        cutoff = time.time() - keep_days * 86400
        entries: list[Path] = []
        for path in CANDIDATES.glob("*.json"):
            if path.is_symlink() or not path.is_file() or not SHA.fullmatch(path.stem):
                continue
            entries.append(path)
        entries.sort(key=lambda item: item.stat().st_mtime, reverse=True)
        removed: list[str] = []
        for index, path in enumerate(entries):
            if index < keep_newest or path.stem in referenced:
                continue
            if path.stat().st_mtime >= cutoff:
                continue
            path.unlink()
            removed.append(path.name)
        if removed:
            self.event("candidates_pruned", removed=len(removed), kept=len(entries) - len(removed))
        return removed

    def drill(self) -> None:
        self.mount_check()
        backups = sorted((p for p in (self.data / "backups").glob("daily-*")
                          if not p.is_symlink() and (p / "manifest.json").is_file()), reverse=True)
        if not backups:
            raise Refused("no completed daily backup available")
        backup = backups[0]
        manifest = read_json(backup / "manifest.json")
        for name, expected in manifest["files"].items():
            if Path(name).name != name or (backup / name).is_symlink() or digest(backup / name) != expected:
                raise Refused("backup checksum failed")
        name = "dazah-cd-drill-dev"
        command(["docker", "run", "-d", "--name", name, "--network", "none", "--memory", "384m", "--cpus", ".5",
                 "--tmpfs", "/var/lib/postgresql/data:rw,size=512m", "-e", "POSTGRES_HOST_AUTH_METHOD=trust", "postgres:17"])
        start = time.monotonic()
        try:
            for _ in range(30):
                try:
                    command(["docker", "exec", name, "pg_isready", "-U", "postgres"])
                    break
                except Refused:
                    time.sleep(1)
            with (backup / "database.dump").open("rb") as handle:
                result = subprocess.run(["docker", "exec", "-i", name, "pg_restore", "-U", "postgres", "-d", "postgres",
                                         "--no-owner", "--no-privileges", "--exit-on-error"],
                                        stdin=handle, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=600)
                if result.returncode:
                    raise Refused("database restore drill failed")
            count = command(["docker", "exec", name, "psql", "-U", "postgres", "-Atc",
                             "select count(*) from information_schema.tables where table_schema not in ('pg_catalog','information_schema')"])
            if int(count) < 1:
                raise Refused("restore produced no application tables")
            if manifest.get("database_revision"):
                restored_revision = command(["docker", "exec", name, "psql", "-U", "postgres", "-Atc",
                                             "select version_num from alembic_version order by version_num"])
                if restored_revision != manifest["database_revision"]:
                    raise Refused("restored database revision mismatch")
            drill_root = self.data / "backups" / ".drills"
            drill_root.mkdir(mode=0o700, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="restore-", dir=drill_root) as directory:
                archives = [n for n in manifest["files"] if n.endswith(".tar.gz")]
                for index, filename in enumerate(archives):
                    restore_archive(backup / filename, Path(directory) / str(index))
            redis_verified = False
            if "redis.rdb" in manifest["files"]:
                redis_name = "dazah-cd-redis-drill-dev"
                command(["docker", "run", "-d", "--name", redis_name, "--network", "none", "--user", "0",
                         "--memory", "192m", "--cpus", ".25", "--cap-drop", "ALL",
                         "-v", f"{backup / 'redis.rdb'}:/data/dump.rdb:ro", "redis:8-alpine",
                         "redis-server", "--appendonly", "no", "--save", ""])
                try:
                    for _ in range(30):
                        try:
                            if command(["docker", "exec", redis_name, "redis-cli", "ping"]) == "PONG":
                                redis_verified = True
                                break
                        except Refused:
                            pass
                        time.sleep(1)
                    if not redis_verified:
                        raise Refused("Redis restore did not become ready")
                finally:
                    command(["docker", "rm", "-f", redis_name])
            self.event("restore_drill_passed", backup=backup.name, archives_restored=len(archives),
                       redis_restored=redis_verified, seconds=round(time.monotonic() - start, 1))
        finally:
            command(["docker", "rm", "-f", name])

    def github(self, suffix: str) -> dict:
        repo = self.config["repository"]
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
            raise Refused("invalid repository")
        request = urllib.request.Request(f"https://api.github.com/repos/{repo}/{suffix}",
                                         headers={"Accept": "application/vnd.github+json", "User-Agent": "dazah-cd"})
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.load(response)

    def verify_candidate(self, candidate: dict) -> str:
        if candidate.get("repository") != self.config["repository"]:
            raise Refused("wrong repository")
        run_id = candidate.get("run_id")
        if not isinstance(run_id, int) or run_id <= 0:
            raise Refused("invalid CI run ID")
        branch = self.github("branches/main")
        run = self.github(f"actions/runs/{run_id}")
        jobs, page = [], 1
        while True:
            batch = self.github(f"actions/runs/{run_id}/jobs?per_page=100&page={page}")
            jobs.extend(batch["jobs"])
            if len(jobs) >= batch["total_count"]:
                break
            page += 1
            if page > 10:
                raise Refused("CI job inventory too large")
        return validate_candidate(candidate, branch, run, jobs)

    def watchdog(self) -> None:
        state = read_json(self.state_file, {})
        if state.get("phase") in UNSAFE_PHASES or (self.state_dir / "public" / "maintenance").exists():
            return
        inventory = self.containers()
        if not all(self.healthy(inventory.get(s, {})) for s in DEPS):
            command(["systemctl", "stop", "dazah-build.service"])
            self.event("dependency_unhealthy")
            return
        path = self.state_dir / "watchdog.json"
        records = read_json(path, {})
        now = time.time()
        for service in APPS:
            item = inventory.get(service, {})
            record = records.setdefault(service, {"failures": 0, "attempts": [], "blocked": False})
            record["attempts"] = [t for t in record["attempts"] if now - t < 900]
            # Stopped/missing containers are operator-owned decisions, not recoverable probes.
            if item.get("state") not in ("running", "restarting") or record["blocked"]:
                continue
            restarts = item.get("restarts", 0)
            delta = max(0, restarts - record.get("docker_restarts", restarts))
            record["docker_restarts"] = restarts
            record["attempts"].extend([now] * min(delta, 3))
            record["failures"] = 0 if self.healthy(item) else record["failures"] + 1
            if len(record["attempts"]) >= 3 and (record["failures"] >= 3 or item.get("state") == "restarting"):
                self.maintenance(True)
                command(["docker", "update", "--restart=no", item["id"]])
                command(["docker", "stop", "--time", "30", item["id"]])
                record["blocked"] = True
                self.event("recovery_budget_exhausted", service=service)
                continue
            if record["failures"] >= 3 and (not record["attempts"] or now - record["attempts"][-1] >= 60):
                command(["docker", "restart", "--time", "30", item["id"]])
                record["attempts"].append(now)
                record["failures"] = 0
                self.event("application_restarted", service=service)
        atomic_json(path, records)

    def schedule(self) -> None:
        if not self.config.get("enabled"):
            self.event("deployment_disabled_pending_acceptance")
            return
        if not in_window(dt.datetime.now(dt.timezone.utc)):
            raise Refused("outside maintenance window")
        if read_json(self.state_file, {}).get("phase") in UNSAFE_PHASES:
            raise Refused("interrupted deployment requires operator recovery")
        self.mount_check()
        current_sha = self.github("branches/main").get("commit", {}).get("sha", "")
        if not SHA.fullmatch(current_sha):
            raise Refused("invalid main revision from GitHub")
        source = CANDIDATES / f"{current_sha}.json"
        if not source.exists():
            self.event("waiting_for_current_main_candidate")
            return
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd) as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
                raise Refused("invalid candidate file")
            candidate = json.loads(handle.read(4097))
        sha = self.verify_candidate(candidate)
        if read_json(self.state_file, {}).get("successful_sha") == sha:
            return
        # Acceptance marker is root-owned and produced only after isolated release validation.
        release = self.data / "releases" / sha
        if not (release / "build.json").exists():
            self.build(candidate)
        if not (self.state_dir / "accepted" / f"{sha}.json").exists():
            self.validate_release(candidate)
        manifest = read_json(release / "manifest.json", {})
        accepted = read_json(self.state_dir / "accepted" / f"{sha}.json", {})
        if not accepted or accepted.get("manifest_sha256") != digest(release / "manifest.json"):
            raise Refused("release has no independent acceptance record")
        for name, expected in manifest.get("files", {}).items():
            if Path(name).name != name or (release / name).is_symlink() or digest(release / name) != expected:
                raise Refused("release checksum mismatch")
        if not in_window(dt.datetime.now(dt.timezone.utc), switch=True):
            raise Refused("switch cutoff reached")
        self.verify_candidate(candidate)
        self.deploy(sha, manifest, enforce_window=True)

    def build(self, candidate: dict) -> None:
        sha = self.verify_candidate(candidate)
        self.mount_check()
        available = int(re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text()).group(1)) * 1024
        if available < 3 * 1024**3 or shutil.disk_usage("/").free < 20 * 1024**3 or shutil.disk_usage(self.data).free < 50 * 1024**3:
            raise Refused("insufficient resources for build")
        use_proxy = self.config.get("ssh_build_proxy", False)
        # Check the SSH tunnel before creating work so an offline laptop does
        # not leave a partial directory that prevents the next window's retry.
        source_opener, proxy_args = build_network(use_proxy)
        work = self.data / "work" / sha
        if work.exists():
            raise Refused("previous build directory exists; inspect failed build before retry")
        work.mkdir(mode=0o700)
        archive = work / "source.tar.gz"
        # Keep GitHub API admission checks direct: shared proxy exits may have
        # exhausted the anonymous API quota. Only archive/dependency downloads
        # use the optional tunnel; both archive routes identify the fixed SHA.
        source_url = (f"https://github.com/{self.config['repository']}/archive/{sha}.tar.gz" if use_proxy
                      else f"https://api.github.com/repos/{self.config['repository']}/tarball/{sha}")
        request = urllib.request.Request(source_url,
                                         headers={"User-Agent": "dazah-cd"})
        with source_opener.open(request, timeout=60) as response, archive.open("wb") as handle:
            shutil.copyfileobj(response, handle)
        source_archive_checksum = digest(archive)
        source = work / "source"
        source.mkdir()
        with tarfile.open(archive) as package:
            for member in package.getmembers():
                parts = Path(member.name).parts[1:]
                if not parts:
                    continue
                destination = source.joinpath(*parts)
                if member.issym() or member.islnk() or not destination.resolve().is_relative_to(source.resolve()):
                    raise Refused("unsafe source archive entry")
                if member.isdir():
                    destination.mkdir(parents=True, exist_ok=True)
                elif member.isfile():
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with package.extractfile(member) as inp, destination.open("wb") as out:
                        shutil.copyfileobj(inp, out)
                    destination.chmod(member.mode & 0o755)
                else:
                    raise Refused("unsupported source archive entry")
        # Operator-owned pinned base policy, not arbitrary mutable registry tags.
        pins = read_json(Path("/etc/dazah-cd/base-images.json"), {})
        cache_references = set()
        for filename in ("Dockerfile", "Dockerfile.dev"):
            dockerfile = (source / filename).read_text()
            syntax = re.search(r"^# syntax=(\S+)", dockerfile, re.MULTILINE)
            if syntax:
                cache_references.add(syntax[1])
            for base in re.findall(r"^FROM\s+(\S+)", dockerfile, re.MULTILINE):
                if base not in pins or not re.fullmatch(r"[A-Za-z0-9./:_-]+@sha256:[a-f0-9]{64}", pins[base]):
                    raise Refused("base image digest policy missing")
                dockerfile = dockerfile.replace(f"FROM {base} ", f"FROM {pins[base]} ")
                cache_references.add(pins[base])
            (source / filename).write_text(dockerfile)
        cache_args, cache_checksum = [], None
        cache_policy_file = Path("/etc/dazah-cd/offline-images.json")
        if cache_policy_file.exists():
            root_readonly(cache_policy_file)
            cache_policy = read_json(cache_policy_file)
            cache_root = Path("/data/dazah/build-inputs")
            root_readonly(cache_root)
            for ref in cache_references:
                name = cache_policy.get("images", {}).get(ref, "")
                if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
                    raise Refused("verified offline image is missing")
                layout = cache_root / name
                root_readonly(layout)
                for entry in layout.rglob("*"):
                    root_readonly(entry)
            cache_args = offline_context_args(cache_references, cache_policy, cache_root)
            cache_checksum = digest(cache_policy_file)
        output_dir = work / "output"
        output_dir.mkdir()
        migration_policy = read_json(source / "deploy" / "migration-policy.json", {"transitions": []})
        command(["chown", "-R", "dazah-build:dazah-build", str(work)])
        self.phase("building", candidate_sha=sha)
        started = time.monotonic()
        command(["systemctl", "start", "dazah-build.service"])
        try:
            deadline = time.monotonic() + 30
            while not Path("/run/dazah-build/buildkitd.sock").is_socket():
                if time.monotonic() >= deadline:
                    raise Refused("rootless builder did not become ready")
                time.sleep(.5)
            for target in ("backend", "frontend", "backend-dev"):
                out = output_dir / f"{target}.tar"
                args = ["systemd-run", "--quiet", "--wait", "--pipe", "--collect", "--unit=dazah-build-client",
                        "--uid=dazah-build", "--gid=dazah-build", "--slice=dazah-build.slice",
                        "--property=MemoryMax=128M", "--property=MemorySwapMax=0", "--property=TasksMax=32",
                        "--property=RuntimeMaxSec=7200", "--property=NoNewPrivileges=yes",
                        "/usr/local/bin/buildctl", "--addr",
                        "unix:///run/dazah-build/buildkitd.sock", "build", "--frontend", "dockerfile.v0",
                        "--local", f"context={source}", "--local", f"dockerfile={source}",
                        "--opt", f"target={'backend' if target == 'backend-dev' else target}",
                        "--opt", f"filename={'Dockerfile.dev' if target == 'backend-dev' else 'Dockerfile'}",
                        "--output", f"type=docker,name=dazah/{target}:cd-{sha},dest={out}", *cache_args, *proxy_args]
                with (work / f"{target}.log").open("wb") as log:
                    process = subprocess.Popen(args, stdout=log, stderr=log, start_new_session=True)
                    low_since = None
                    unhealthy = 0
                    try:
                        while process.poll() is None:
                            time.sleep(5)
                            free = int(re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text()).group(1))
                            low_since = (low_since or time.monotonic()) if free < 1024**2 else None
                            inventory = self.containers()
                            unhealthy = 0 if all(self.healthy(inventory.get(s, {})) for s in (*DEPS, *APPS)) else unhealthy + 1
                            if (not in_window(dt.datetime.now(dt.timezone.utc))
                                    or time.monotonic() - started > 7200 or unhealthy >= 3
                                    or low_since and time.monotonic() - low_since >= 30):
                                raise Refused("build stopped to protect online service")
                        if process.returncode:
                            raise Refused("bounded build failed; inspect protected build log")
                    finally:
                        if process.poll() is None:
                            subprocess.run(["systemctl", "stop", "dazah-build-client.service"],
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
                        if process.poll() is None:
                            process.terminate()
                            try:
                                process.wait(timeout=10)
                            except subprocess.TimeoutExpired:
                                process.kill()
                                process.wait()
        finally:
            command(["systemctl", "stop", "dazah-build.service"])
        # Output remains untrusted until copied and checksummed by the controller.
        release = self.data / "releases" / sha
        release.mkdir(mode=0o700)
        for target in ("backend", "frontend", "backend-dev"):
            item = output_dir / f"{target}.tar"
            if item.is_symlink() or not item.is_file():
                raise Refused("invalid build output")
            shutil.copyfile(item, release / item.name)
        atomic_json(release / "build.json", {"sha": sha, "run_id": candidate["run_id"],
                    "source_archive_sha256": source_archive_checksum, "base_images": pins,
                    "ssh_build_proxy": use_proxy,
                    "offline_cache_policy_sha256": cache_checksum,
                    "files": {p.name: digest(p) for p in release.iterdir() if p.suffix == ".tar"}})
        atomic_json(release / "migration-policy.json", migration_policy)
        self.phase("awaiting_isolated_validation")

    def validate_release(self, candidate: dict) -> None:
        sha = self.verify_candidate(candidate)
        release = self.data / "releases" / sha
        build = read_json(release / "build.json", {})
        if build.get("sha") != sha or set(build.get("files", {})) != {f"{s}.tar" for s in ("backend", "frontend", "backend-dev")}:
            raise Refused("incomplete build record")
        for name, expected in build["files"].items():
            if digest(release / name) != expected:
                raise Refused("build output checksum mismatch")
            command(["docker", "load", "--input", str(release / name)], timeout=300)
        before = self.revision()
        network = f"dazah-cd-test-{sha[:12]}"
        database = f"{network}-db"
        backend = f"{network}-backend"
        redis = f"{network}-redis"
        worker = f"{network}-quality-worker"
        worker_enabled = self.worker_requested()
        if worker_enabled and QUALITY_WORKER not in self.compose(
            "--profile", QUALITY_WORKER_PROFILE, "config", "--services"
        ).splitlines():
            raise Refused("site Compose does not define the quality mirror worker")
        command(["docker", "network", "create", "--internal", network])
        try:
            command(["docker", "run", "-d", "--name", database, "--network", network,
                     "--memory", "384m", "--cpus", ".5", "--pids-limit", "128",
                     "--tmpfs", "/var/lib/postgresql/data:rw,size=512m",
                     "-e", "POSTGRES_HOST_AUTH_METHOD=trust", "postgres:17"])
            for _ in range(30):
                try:
                    command(["docker", "exec", database, "pg_isready", "-U", "postgres"])
                    break
                except Refused:
                    time.sleep(1)
            dump = release / "validation.dump"
            try:
                with dump.open("wb") as handle:
                    self.compose("exec", "-T", "db", "sh", "-c", 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc', timeout=600, output=handle)
                with dump.open("rb") as handle:
                    result = subprocess.run(["docker", "exec", "-i", database, "pg_restore", "-U", "postgres",
                                             "-d", "postgres", "--no-owner", "--no-privileges", "--exit-on-error"],
                                            stdin=handle, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=300)
                    if result.returncode:
                        raise Refused("isolated database restore failed")
            finally:
                dump.unlink(missing_ok=True)
            args = ["docker", "run", "--rm", "--name", backend, "--network", network,
                    "--memory", "1024m", "--cpus", "1", "--pids-limit", "128",
                    "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                    "-e", "APP_ENV=test", "-e", "FRONTEND_URL=http://localhost:3000",
                    "-e", f"DATABASE_URL=postgresql+asyncpg://postgres@{database}:5432/postgres",
                    "-e", "MINIO_ENABLED=false", f"dazah/backend-dev:cd-{sha}"]
            heads = command(args + [".venv/bin/alembic", "heads"], timeout=120)
            revisions = re.findall(r"^([A-Za-z0-9_]+) \(head\)", heads, re.MULTILINE)
            if len(revisions) != 1:
                raise Refused("expected one Alembic head")
            policy = read_json(release / "migration-policy.json", {})
            after = migration_target(policy, revisions[0], before)
            compatible = before == after or any(
                p.get("from_revision") == before and p.get("to_revision") == after
                and p.get("backward_compatible") is True and p.get("review_reference")
                for p in policy.get("transitions", []))
            if not compatible:
                raise Refused("reviewed migration compatibility declaration missing")
            command(args + [".venv/bin/alembic", "upgrade", after], timeout=300)
            actual = command(["docker", "exec", database, "psql", "-U", "postgres", "-Atc",
                              "select version_num from alembic_version order by version_num"])
            if actual != after:
                raise Refused("isolated migration revision mismatch")
            # Import smoke runs without lifespan or any external network access.
            command(args + [".venv/bin/python", "-c", "from app.main import app; assert app.openapi()['paths']"], timeout=120)
            images = {service: command(["docker", "image", "inspect", "--format", "{{.Id}}", f"dazah/{target}:cd-{sha}"])
                      for service, target in (("app", "backend"), ("migrate", "backend"), ("frontend", "frontend"), ("agent-worker", "backend"))}
            if worker_enabled:
                images[QUALITY_WORKER] = images["app"]
                redis_container = self.containers().get("redis", {})
                if not self.healthy(redis_container):
                    raise Refused("no healthy site Redis image for isolated quality mirror validation")
                redis_image = command(["docker", "inspect", "--format", "{{.Image}}", redis_container["id"]])
                if not re.fullmatch(r"sha256:[a-f0-9]{64}", redis_image):
                    raise Refused("isolated Redis image must be pinned by local content ID")
                self.validate_quality_worker(network, database, redis, worker, images["app"], redis_image)
            self.validate_release_images(images, worker=worker_enabled)
            manifest = {"sha": sha, "run_id": candidate["run_id"], "images": images, "files": build["files"],
                        "base_images": build["base_images"], "source_archive_sha256": build["source_archive_sha256"],
                        "site_files": self.site_checksums(),
                        "migration": {"from_revision": before, "to_revision": after,
                                      "source_head": revisions[0], "backward_compatible": compatible}}
            atomic_json(release / "manifest.json", manifest)
            atomic_json(self.state_dir / "accepted" / f"{sha}.json", {"manifest_sha256": digest(release / "manifest.json")})
            self.phase("validated")
        finally:
            for name in (worker, redis, backend, database):
                subprocess.run(["docker", "rm", "-f", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
            command(["docker", "network", "rm", network])


    def validate_quality_worker(self, network: str, database: str, redis: str,
                                worker: str, image: str, redis_image: str) -> None:
        command(["docker", "run", "-d", "--pull", "never", "--name", redis, "--network", network,
                 "--memory", "128m", "--pids-limit", "64", redis_image])
        # Keep the scheduler idle while validating registration and dependency readiness.
        for _ in range(15):
            try:
                if command(["docker", "exec", redis, "redis-cli", "SET",
                            "dazah:maintenance:phase", "starting"], timeout=5) == "OK":
                    break
            except Refused:
                pass
            time.sleep(1)
        else:
            raise Refused("isolated quality mirror Redis readiness failed")
        command(["docker", "run", "-d", "--pull", "never", "--name", worker, "--network", network,
                 "--memory", "1024m", "--cpus", "1", "--pids-limit", "128",
                 "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                 "--read-only", "--tmpfs", "/tmp:rw,mode=1777,size=16m",
                 "-e", "APP_ENV=test", "-e", "FRONTEND_URL=http://localhost:3000",
                 "-e", "QUALITY_READ_MIRROR_SCHEDULER=worker",
                 "-e", f"DATABASE_URL=postgresql+asyncpg://postgres@{database}:5432/postgres",
                 "-e", f"REDIS_URL=redis://{redis}:6379/0",
                 "-e", "MINIO_ENABLED=false", image, *QUALITY_WORKER_COMMAND])
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if command(["docker", "inspect", "--format", "{{.State.Status}}", worker]) != "running":
                break
            try:
                command(["docker", "exec", worker, *QUALITY_WORKER_PROBE], timeout=15)
            except Refused:
                time.sleep(2)
                continue
            command(["docker", "stop", "--time", "15", worker], timeout=20)
            if command(["docker", "inspect", "--format", "{{.State.ExitCode}}", worker]) != "0":
                raise Refused("quality mirror worker failed to stop cleanly in isolation")
            return
        raise Refused("isolated quality mirror worker readiness failed")


@contextlib.contextmanager
def lock(path: Path):
    import fcntl
    with path.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Refused("another operation holds deployment lock") from exc
        yield


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["backup", "drill", "watchdog", "schedule", "status", "mount-check",
                                         "verify", "drain", "traffic-guard", "maintenance-on", "maintenance-off",
                                         "announce", "prepare-release", "release-preflight", "resume-work",
                                         "open-work", "prune-candidates"])
    parser.add_argument("--config", default="/etc/dazah-cd/config.json")
    parser.add_argument("--notice-seconds", type=int, default=None)
    parser.add_argument("--lock-held", action="store_true", help="Called by the deployment helper which already owns the release lock")
    args = parser.parse_args()
    os.umask(0o077)
    config_path = Path(args.config)
    info = config_path.stat()
    if info.st_uid != 0 or info.st_mode & 0o022:
        raise Refused("configuration must be root-owned and not group/world writable")
    controller = Controller(read_json(config_path))
    try:
        # Read-only check is also used by BuildKit ExecStartPre while schedule owns the lock.
        if args.action == "mount-check":
            controller.mount_check()
            return 0
        if args.action in ("verify", "traffic-guard", "release-preflight"):
            {"verify": controller.wait_ready,
             "traffic-guard": controller.traffic_guard,
             "release-preflight": controller.release_preflight}[args.action]()
            return 0
        with (contextlib.nullcontext() if args.lock_held else lock(Path("/var/lock/dazah-deploy.lock"))):
            if args.action == "status":
                controller.event("status", state=read_json(controller.state_file, {}), enabled=controller.config.get("enabled", False))
            elif args.action == "announce":
                controller.announce(args.notice_seconds)
            elif args.action == "prepare-release":
                controller.prepare_release(args.notice_seconds)
            else:
                getattr(controller, args.action.replace("-", "_"))()
        return 0
    except Exception as exc:
        # Network/OS exceptions can contain URLs or subprocess details.
        controller.event("operation_failed", action=args.action, reason=str(exc) if isinstance(exc, Refused) else type(exc).__name__)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
