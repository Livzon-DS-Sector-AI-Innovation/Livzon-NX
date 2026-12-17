#!/usr/bin/env bash
# Dazah production deployment helper for the Linux host.
#
# The local PowerShell wrapper uploads an immutable release directory and then
# calls this script. It is also safe to call directly on the server:
#   sudo /opt/dazah/current/deploy-production.sh status
#
# Secrets are deliberately never printed.

set -Eeuo pipefail

ROOT_DIR="${DAZAH_DEPLOY_ROOT:-/opt/dazah/current}"
RELEASE_DIR="${DAZAH_RELEASE_DIR:-/opt/dazah/releases}"
BACKUP_DIR="${DAZAH_BACKUP_DIR:-/opt/dazah/backups/deploy}"
COMPOSE_PROJECT="${DAZAH_COMPOSE_PROJECT:-dazah}"
LOCK_FILE="${DAZAH_DEPLOY_LOCK:-/var/lock/dazah-deploy.lock}"
ENV_FILE="$ROOT_DIR/.env"
COMPOSE_FILE="$ROOT_DIR/compose.yml"
EDGE_COMPOSE_FILE="$ROOT_DIR/compose.edge.yml"
MAINTENANCE_DIR="/var/lib/dazah-cd/public"
NOTICE_SECONDS="${4:-180}"
CONTROL_SCRIPT="$ROOT_DIR/../control/controller.py"
APPROVED_PLAN=""

release_event() {
  if [[ -n "$APPROVED_PLAN" ]]; then
    printf '{"protocol":1,"phase":"%s"}\n' "$1"
  fi
}

maintenance_on() {
  mkdir -p "$MAINTENANCE_DIR"
  chmod 755 "$MAINTENANCE_DIR"
  touch "$MAINTENANCE_DIR/maintenance"
  chmod 644 "$MAINTENANCE_DIR/maintenance"
  rm -f "$MAINTENANCE_DIR/../traffic-guard-owned"
  log "维护模式已开启；失败或中断时保持关闭业务流量"
}

maintenance_off() {
  require_file "$CONTROL_SCRIPT"
  python3 "$CONTROL_SCRIPT" verify || return 1
  python3 "$CONTROL_SCRIPT" open-work --lock-held || return 1
  rm -f "$MAINTENANCE_DIR/maintenance"
  rm -f "$MAINTENANCE_DIR/status.json"
  rm -f "$MAINTENANCE_DIR/../traffic-guard-owned"
  log "全部就绪检查通过，维护模式已关闭"
}

trap 'if [[ -f "$MAINTENANCE_DIR/maintenance" ]]; then log "操作未完成，维护模式保持开启" >&2; fi' ERR

log() {
  printf '[dazah-deploy] %s\n' "$*"
}

fail() {
  log "ERROR: $*" >&2
  return 1
}

die() {
  fail "$*"
  exit 1
}

[[ "$NOTICE_SECONDS" =~ ^[0-9]+$ && "$NOTICE_SECONDS" -le 3600 ]] || die "维护预告时间必须为 0 至 3600 秒"

if [[ "${EUID}" -ne 0 && "${DAZAH_ALLOW_UNPRIVILEGED:-0}" != "1" ]]; then
  exec sudo -E bash "$0" "$@"
fi

mkdir -p "$(dirname "$LOCK_FILE")"
exec 9>"$LOCK_FILE"
flock -n 9 || die "已有另一个部署操作正在执行"

require_file() {
  local path="$1"
  [[ -f "$path" ]] || die "缺少文件: $path"
}

validate_version() {
  local version="$1"
  [[ "$version" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$ ]] \
    || die "版本号不合法: $version"
}

check_release_store() {
  if [[ "$RELEASE_DIR" == /data/dazah/releases \
     || "$(readlink "$RELEASE_DIR" 2>/dev/null || true)" == /data/dazah/releases \
     || "$(readlink -f "$RELEASE_DIR" 2>/dev/null || true)" == /data/dazah/releases ]]; then
    require_file "$ROOT_DIR/../control/controller.py"
    python3 "$ROOT_DIR/../control/controller.py" mount-check
  fi
}

compose() {
  compose_with_files "$COMPOSE_FILE" "$EDGE_COMPOSE_FILE" "$@"
}

compose_with_files() {
  local base="$1" edge="$2"
  shift 2
  local args=(
    --project-name "$COMPOSE_PROJECT"
    --project-directory "$ROOT_DIR"
    --env-file "$ENV_FILE"
    --file "$base"
  )
  if [[ -f "$edge" ]]; then
    args+=(--file "$edge")
  fi
  for overlay in compose.single-host.yml compose.release.yml; do
    if [[ -f "$ROOT_DIR/$overlay" ]]; then args+=(--file "$ROOT_DIR/$overlay"); fi
  done
  docker compose "${args[@]}" "$@"
}

current_version() {
  awk -F= '$1 == "DAZAH_VERSION" { print $2; exit }' "$ENV_FILE"
}

set_version() {
  local version="$1"
  local temp_file
  temp_file="$(mktemp "$ROOT_DIR/.env.deploy.XXXXXX")" || return 1
  awk -v version="$version" '
    BEGIN { replaced = 0 }
    /^DAZAH_VERSION=/ {
      print "DAZAH_VERSION=" version
      replaced = 1
      next
    }
    { print }
    END {
      if (!replaced) print "DAZAH_VERSION=" version
    }
  ' "$ENV_FILE" > "$temp_file" || return 1
  chmod 600 "$temp_file" || return 1
  mv -f "$temp_file" "$ENV_FILE"
}

backup_current_files() {
  local previous_version="$1"
  local stamp
  local backup_path
  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  backup_path="$BACKUP_DIR/${stamp}-${previous_version:-unknown}"
  mkdir -p "$backup_path" || return 1
  chmod 700 "$BACKUP_DIR" "$backup_path" || return 1

  for name in .env compose.yml compose.edge.yml nginx.default.conf nginx-maintenance.conf nginx-capacity.conf migration-policy.json; do
    if [[ -f "$ROOT_DIR/$name" ]]; then
      cp -p "$ROOT_DIR/$name" "$backup_path/$name" || return 1
    fi
  done
  printf '%s\n' "$previous_version" > "$backup_path/current-version" || return 1
  printf '%s\n' "$backup_path" > "$BACKUP_DIR/last-backup" || return 1
  printf '%s\n' "$backup_path"
}

restore_backup() {
  local backup_path="$1"
  [[ -d "$backup_path" ]] || return 1
  for name in .env compose.yml compose.edge.yml nginx.default.conf nginx-maintenance.conf nginx-capacity.conf migration-policy.json; do
    if [[ -f "$backup_path/$name" ]]; then
      cp -p "$backup_path/$name" "$ROOT_DIR/$name"
    else
      rm -f "$ROOT_DIR/$name"
    fi
  done
  chmod 600 "$ENV_FILE"
}

restore_after_failed_change() {
  local backup_path="$1"
  log "部署失败，恢复部署前的配置文件"
  restore_backup "$backup_path" || log "WARNING: 配置恢复失败，请检查 $backup_path"
  if compose config --quiet >/dev/null 2>&1; then
    python3 "$CONTROL_SCRIPT" resume-work --lock-held || return 1
    compose up -d --no-deps app agent-worker frontend >/dev/null 2>&1 || \
      log "WARNING: 旧版本容器未能自动恢复，请执行 status 检查"
    if [[ -f "$EDGE_COMPOSE_FILE" ]]; then
      recreate_nginx >/dev/null 2>&1 || \
        log "WARNING: nginx 未能在配置恢复后重建"
    fi
  fi
}

verify_release_checksum() {
  local release_path="$1"
  local checksum_path="$release_path.sha256"
  local release_dir

  [[ -f "$release_path" ]] || return 1
  if [[ ! -f "$checksum_path" ]]; then
    log "ERROR: 未找到 SHA-256 校验文件，拒绝加载镜像包"
    return 1
  fi

  release_dir="$(dirname "$release_path")"
  (cd "$release_dir" && sha256sum -c "$(basename "$checksum_path")")
}

resolve_release_tar() {
  local version="$1"
  local release_path="${2:-}"

  if [[ -f "$release_path" ]]; then
    printf '%s\n' "$release_path"
  elif [[ -f "$release_path/dazah-$version.tar" ]]; then
    printf '%s\n' "$release_path/dazah-$version.tar"
  elif [[ -f "$RELEASE_DIR/dazah-$version.tar" ]]; then
    # Compatibility with the first manually deployed release layout.
    printf '%s\n' "$RELEASE_DIR/dazah-$version.tar"
  fi
}

load_release_images() {
  local version="$1"
  local release_path="${2:-}"
  if [[ -n "$release_path" && -f "$release_path" ]]; then
    verify_release_checksum "$release_path" || return 1
    log "加载离线镜像包: $(basename "$release_path")"
    docker load --input "$release_path" || return 1
  else
    log "未找到离线镜像包，检查服务器现有镜像: $version"
  fi

  docker image inspect \
    "dazah/backend:$version" \
    "dazah/frontend:$version" \
    >/dev/null 2>&1 || {
      log "镜像包中缺少版本 $version 所需的应用镜像" >&2
      return 1
    }
}

stage_release_compose() {
  local release_path="$1"
  if [[ -f "$release_path/compose.yml" ]]; then
    install -m 0644 "$release_path/compose.yml" "$COMPOSE_FILE" || return 1
  fi
  if [[ -f "$release_path/compose.edge.yml" ]]; then
    install -m 0644 "$release_path/compose.edge.yml" "$EDGE_COMPOSE_FILE" || return 1
  fi
  if [[ -f "$release_path/nginx.default.conf" ]]; then
    install -m 0644 "$release_path/nginx.default.conf" "$ROOT_DIR/nginx.default.conf" || return 1
  fi
  for name in nginx-maintenance.conf nginx-capacity.conf migration-policy.json; do
    if [[ -f "$release_path/$name" ]]; then
      install -m 0644 "$release_path/$name" "$ROOT_DIR/$name" || return 1
    fi
  done
}

verify_compose_images() {
  local image
  while IFS= read -r image; do
    [[ -n "$image" ]] || continue
    if ! docker image inspect "$image" >/dev/null 2>&1; then
      log "服务器缺少 Compose 所需镜像: $image" >&2
      return 1
    fi
  done <<< "$1"
}

validate_maintenance_release() {
  local release_path="$1" name
  [[ ! -f "$ROOT_DIR/compose.release.yml" ]] || { fail "受 CD 控制的镜像应通过控制器发布"; return 1; }
  for name in nginx-maintenance.conf nginx-capacity.conf migration-policy.json; do
    require_file "$release_path/$name"
  done
  grep -q 'include /etc/nginx/dazah-maintenance.conf;' "$release_path/nginx.default.conf" \
    && grep -q 'listen 127.0.0.1:8090;' "$release_path/nginx.default.conf" \
    && grep -q '/run/dazah:ro' "$release_path/compose.edge.yml" \
    || { fail "发布包缺少维护入口，拒绝覆盖当前代理"; return 1; }
}

database_revision() {
  compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "select version_num from alembic_version order by version_num"'
}

preflight_release() {
  local version="$1" release_path="$2" before="$3" forward_plan="${4:-}"
  local base="$release_path/compose.yml" edge="$release_path/compose.edge.yml"
  local images heads code
  [[ -f "$base" ]] || base="$COMPOSE_FILE"
  DAZAH_VERSION="$version" compose_with_files "$base" "$edge" config --quiet || return 1
  images="$(DAZAH_VERSION="$version" compose_with_files "$base" "$edge" config --images)" || return 1
  verify_compose_images "$images" || return 1
  heads="$(DAZAH_VERSION="$version" compose_with_files "$base" "$edge" run --rm --no-deps --entrypoint .venv/bin/python migrate -c "from alembic.config import Config; from alembic.script import ScriptDirectory; print('\\n'.join(ScriptDirectory.from_config(Config('alembic.ini')).get_heads()))")" || return 1
  [[ "$heads" =~ ^[A-Za-z0-9_]+$ && "$before" =~ ^[A-Za-z0-9_]+$ ]] || { fail "迁移 head 或数据库版本不唯一"; return 1; }
  code='import importlib.util, json, sys
from pathlib import Path

controller, policy_file, head, before, forward_plan = sys.argv[1:]
spec = importlib.util.spec_from_file_location("cd", controller)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
policy = json.loads(Path(policy_file).read_text())
target = head if head == before else module.migration_target(policy, head, before)
reviewed = [entry for entry in policy.get("transitions", [])
            if entry.get("from_revision") == before and entry.get("to_revision") == target
            and entry.get("review_reference")]
if forward_plan:
    allowed = (before != target == head and forward_plan == f"{before}:{target}"
               and any(entry.get("backward_compatible") is False and entry.get("forward_only") is True
                       for entry in reviewed))
else:
    allowed = target == before or any(entry.get("backward_compatible") is True for entry in reviewed)
if not allowed:
    sys.exit(1)
print(target)'
  python3 -c "$code" "$CONTROL_SCRIPT" "$release_path/migration-policy.json" "$heads" "$before" "$forward_plan" 2>/dev/null \
    || { fail "迁移方案与已审查的发布策略不匹配，发布预检中止"; return 1; }
}

quiesce_traffic() {
  # Refuse legacy packages without a working public gate before stopping writers.
  local before="$1" status revision
  check_nginx || return 1
  status="$(curl --silent --insecure --output /dev/null --write-out '%{http_code}' --max-time 5 https://127.0.0.1/health || true)"
  if [[ "$status" != 503 ]]; then
    status="$(curl --silent --output /dev/null --write-out '%{http_code}' --max-time 5 http://127.0.0.1/health || true)"
  fi
  [[ "$status" == 503 ]] || { fail "维护入口未生效，拒绝停止应用"; return 1; }
  python3 "$CONTROL_SCRIPT" drain --lock-held || return 1
  revision="$(database_revision)" || return 1
  [[ "$revision" == "$before" ]] || { fail "排空后数据库版本与预检不一致，拒绝停止应用"; return 1; }
}

verify_forward_backup() (
  local backup_path="$1" before="$2" container="dazah-forward-restore-$BASHPID"
  local db_id image restored attempt
  umask 077
  db_id="$(compose ps -q db)" || return 1
  [[ -n "$db_id" ]] || return 1
  image="$(docker inspect --format '{{.Image}}' "$db_id")" || return 1
  [[ "$image" =~ ^sha256:[a-f0-9]{64}$ ]] || return 1
  compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' \
    >"$backup_path/database.dump" || return 1
  [[ -s "$backup_path/database.dump" ]] || return 1
  (cd "$backup_path" && sha256sum database.dump > database.dump.sha256) || return 1

  # A disk-backed anonymous volume accommodates the restored database and WAL.
  docker run --detach --rm --pull never --name "$container" --network none \
    --memory 768m --cpus .5 --pids-limit 128 \
    --mount type=volume,destination=/var/lib/postgresql/data \
    --env POSTGRES_HOST_AUTH_METHOD=trust "$image" >/dev/null || return 1
  trap 'docker stop -t 10 "$container" >/dev/null 2>&1 || log "WARNING: 隔离恢复容器清理失败: $container" >&2' EXIT
  for ((attempt=0; attempt<30; attempt++)); do
    if docker exec "$container" pg_isready -U postgres -h 127.0.0.1 >/dev/null 2>&1; then break; fi
    sleep 1
  done
  (( attempt < 30 )) || { fail "隔离数据库未就绪"; return 1; }
  timeout 600 docker exec -i "$container" pg_restore -U postgres -d postgres --no-owner --no-privileges --exit-on-error \
    <"$backup_path/database.dump" >/dev/null 2>&1 || { fail "隔离备份恢复失败"; return 1; }
  restored="$(docker exec "$container" psql -U postgres -d postgres -Atc \
    'select version_num from alembic_version order by version_num')" || return 1
  [[ "$restored" == "$before" ]] || { fail "备份恢复后的数据库版本不匹配"; return 1; }
  docker stop -t 10 "$container" >/dev/null || return 1
  trap - EXIT
  printf '%s\n' "$restored" >"$backup_path/database-restore-verified" || return 1
  log "隔离备份恢复验证通过，数据库版本: $restored，恢复点: $backup_path"
)

migrate_release() {
  local target="$1" before="${2:-}" forward_backup="${3:-}" revision
  compose stop --timeout 120 agent-worker app frontend || return 1
  if [[ -n "$forward_backup" ]]; then
    revision="$(database_revision)" || return 1
    [[ "$revision" == "$before" ]] || { fail "停止应用后数据库版本与预检不一致"; return 1; }
    verify_forward_backup "$forward_backup" "$before" || return 1
  fi
  compose run --rm --no-deps migrate .venv/bin/alembic upgrade "$target" || return 1
  revision="$(database_revision)" || return 1
  [[ "$revision" == "$target" ]] || { fail "迁移后版本不一致"; return 1; }
  python3 "$CONTROL_SCRIPT" resume-work --lock-held || return 1
}

wait_for_healthy() {
  local deadline=$((SECONDS + ${1:-180}))
  local service
  local container_id
  local state
  local health
  local all_ok
  local services=(db redis minio app agent-worker frontend)
  if [[ -f "$EDGE_COMPOSE_FILE" ]]; then
    services+=(nginx)
  fi

  while (( SECONDS < deadline )); do
    all_ok=1
    for service in "${services[@]}"; do
      container_id="$(compose ps -q "$service" 2>/dev/null || true)"
      if [[ -z "$container_id" ]]; then
        all_ok=0
        continue
      fi
      state="$(docker inspect -f '{{.State.Status}}' "$container_id" 2>/dev/null || true)"
      health="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$container_id" 2>/dev/null || true)"
      if [[ "$state" != "running" ]]; then
        all_ok=0
      elif [[ "$health" != "none" && "$health" != "healthy" ]]; then
        all_ok=0
      fi
    done

    if (( all_ok == 1 )) \
      && curl --fail --silent --show-error http://127.0.0.1:8000/health >/dev/null; then
      return 0
    fi
    sleep 3
  done

  compose ps
  return 1
}

check_nginx() {
  local container_id
  container_id="$(compose ps -q nginx 2>/dev/null || true)"
  if [[ -n "$container_id" ]]; then
    docker exec "$container_id" nginx -t >/dev/null
  fi
}

recreate_nginx() {
  [[ -f "$EDGE_COMPOSE_FILE" ]] || return 0
  # nginx.default.conf is a single-file bind mount. stage_release_compose uses
  # an atomic replacement, so an existing container keeps the old inode even
  # after `nginx -s reload`. Recreating nginx is required to bind the new file.
  compose up -d --no-deps --force-recreate nginx >/dev/null
}

verify_proxy_routes() {
  [[ -f "$EDGE_COMPOSE_FILE" ]] || return 0
  local path
  local url
  local deadline
  local verified
  for path in health login; do
    deadline=$((SECONDS + 30))
    verified=0
    while (( SECONDS < deadline )); do
      for url in "http://127.0.0.1:8090/$path"; do
        if [[ -f "$MAINTENANCE_DIR/maintenance" ]]; then
          if compose exec -T nginx wget -Y off -q --spider "$url"; then verified=1; break; fi
          continue
        fi
      done
      for url in "http://127.0.0.1/$path" "https://127.0.0.1/$path"; do
        if (( verified == 1 )); then break; fi
        if curl --fail --silent --show-error --location --insecure --max-time 5 \
          "$url" >/dev/null; then
          verified=1
          break
        fi
      done
      if (( verified == 1 )); then
        break
      fi
      sleep 1
    done
    if (( verified == 0 )); then
      log "反向代理检查失败: /$path" >&2
      return 1
    fi
  done
}

write_success_marker() {
  local version="$1"
  local backup_path="$2"
  mkdir -p "$BACKUP_DIR"
  printf 'version=%s\nbackup=%s\ncompleted_at=%s\n' \
    "$version" "$backup_path" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
    > "$BACKUP_DIR/last-success"
}

apply_release() {
  local version="$1" release_path="$2" previous_version="$3" action="$4" forward_plan="${5:-}"
  local release_tar before target backup_path forward_backup=""
  release_tar="$(resolve_release_tar "$version" "$release_path" || true)"
  require_file "$CONTROL_SCRIPT"
  release_event preflight
  python3 "$CONTROL_SCRIPT" release-preflight || return 1
  load_release_images "$version" "$release_tar" || return 1
  before="$(database_revision)" || return 1
  target="$(preflight_release "$version" "$release_path" "$before" "$forward_plan")" || return 1
  if [[ -n "$APPROVED_PLAN" && "$APPROVED_PLAN" != "$before:$target" ]]; then
    fail "数据库版本计划与审批记录不符，拒绝切换"
    return 1
  fi
  log "发布预检通过，数据库版本计划: $before -> $target"
  if [[ "$action" == preflight ]]; then
    return 0
  fi
  release_event configuration_backup
  backup_path="$(backup_current_files "$previous_version")" || return 1
  release_event prepare_release
  python3 "$CONTROL_SCRIPT" prepare-release --notice-seconds "$NOTICE_SECONDS" --lock-held || return 1
  release_event drain
  quiesce_traffic "$before" || return 1

  if ! stage_release_compose "$release_path" || ! set_version "$version" || ! compose config --quiet; then
    restore_backup "$backup_path" || log "WARNING: 配置恢复失败，请检查 $backup_path"
    return 1
  fi
  if [[ -n "$forward_plan" ]]; then forward_backup="$backup_path"; fi
  release_event migrate
  migrate_release "$target" "$before" "$forward_backup" || return 1
  release_event start_services
  if ! compose up -d --no-deps app agent-worker frontend \
    || ! wait_for_healthy \
    || ! recreate_nginx \
    || ! check_nginx \
    || ! verify_proxy_routes; then
    if [[ -n "$forward_plan" ]]; then
      fail "前向迁移后新版本启动或验证失败，保持维护并使用已验证恢复点: $backup_path"
    else
      restore_after_failed_change "$backup_path"
    fi
    return 1
  fi

  release_event verify_and_open
  maintenance_off || return 1
  write_success_marker "$version" "$backup_path"
}

switch_version() {
  local action="$1" version="$2" release_path="$3" forward_plan="${4:-}"
  local previous_version
  validate_version "$version"
  check_release_store || return 1
  require_file "$ENV_FILE"
  require_file "$COMPOSE_FILE"
  validate_maintenance_release "$release_path" || return 1
  previous_version="$(current_version)" || return 1
  apply_release "$version" "$release_path" "$previous_version" "$action" "$forward_plan" || return 1
  if [[ "$action" == preflight ]]; then
    return 0
  fi
  if [[ "$action" == rollback ]]; then
    log "回滚成功: $previous_version -> $version"
    log "注意：回滚只切换应用镜像和 Compose 配置，不会自动回滚数据库迁移"
  else
    log "部署成功: $version"
  fi
  compose ps
}

status() {
  require_file "$ENV_FILE"
  printf 'current_version=%s\n' "$(current_version)"
  if compose config --quiet >/dev/null 2>&1; then
    compose ps
  else
    log "Compose 配置校验失败，以下为 Docker 容器状态"
    docker ps --filter "label=com.docker.compose.project=$COMPOSE_PROJECT" \
      --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}'
  fi
}

verify() {
  local images
  require_file "$ENV_FILE"
  require_file "$COMPOSE_FILE"
  compose config --quiet
  images="$(compose config --images)" || return 1
  verify_compose_images "$images"
  wait_for_healthy "${1:-180}"
  check_nginx
  verify_proxy_routes
  require_file "$CONTROL_SCRIPT"
  python3 "$CONTROL_SCRIPT" verify
  log "验证成功: $(current_version)"
}

check_expected_version() {
  local expected="$1"
  validate_version "$expected"
  require_file "$ENV_FILE"
  [[ "$(current_version)" == "$expected" ]] || die "当前部署版本已变化，请重新提交变更"
}

usage() {
  cat <<'EOF'
用法:
  deploy-production.sh deploy <version> [release-directory]
  deploy-production.sh preflight <version> [release-directory]
  deploy-production.sh rollback <version> [release-directory]
  deploy-production.sh status
  deploy-production.sh verify
  deploy-production.sh maintenance-on
  deploy-production.sh maintenance-off

发布目录默认位于 /opt/dazah/releases/<version>。
按当前版本校验时使用 <deploy|preflight|rollback>-if-current <version> <release-directory> <notice-seconds> <expected-current-version>。
经审查的前向迁移使用 <preflight|deploy>-forward-if-current <version> <release-directory> <notice-seconds> <expected-current-version> <from-revision:to-revision>。
EOF
}

action="${1:-}"
case "$action" in
  deploy-reviewed-if-current|rollback-reviewed-if-current)
    [[ $# -eq 6 && "$6" =~ ^[A-Za-z0-9_]+:[A-Za-z0-9_]+$ ]] || die "需要明确的已审批迁移计划"
    check_expected_version "$5"
    APPROVED_PLAN="$6"
    switch_version "${action%-reviewed-if-current}" "$2" "$3"
    ;;
  deploy-forward-if-current|preflight-forward-if-current)
    [[ $# -eq 6 && "$6" =~ ^[A-Za-z0-9_]+:[A-Za-z0-9_]+$ ]] || die "$action 需要当前版本和精确迁移方案"
    check_expected_version "$5"
    switch_version "${action%-forward-if-current}" "$2" "$3" "$6"
    ;;
  deploy|rollback|preflight|deploy-if-current|rollback-if-current|preflight-if-current)
    [[ $# -ge 2 ]] || die "$action 需要版本号"
    if [[ "$action" == *-if-current ]]; then
      [[ $# -eq 5 ]] || die "$action 需要当前版本"
      check_expected_version "$5"
    fi
    switch_version "${action%-if-current}" "$2" "${3:-$RELEASE_DIR/$2}"
    ;;
  status)
    status
    ;;
  verify)
    if [[ "${2:-}" == "--quick" ]]; then
      verify 1
    else
      verify
    fi
    ;;
  maintenance-on)
    maintenance_on
    ;;
  maintenance-off)
    maintenance_off
    ;;
  *)
    usage
    exit 2
    ;;
esac
