#!/usr/bin/env bash
set -euo pipefail

# Prepare the OS-level boundary used only by the Codex subprocess. This script
# intentionally does not alter sudo, Docker, or sockets under /run.

TARGET_USER="codex-agent"
TARGET_HOME="/home/codex-agent"
WORKSPACE=""
TEMP_ROOT=""
WRITABLE_PATHS=()

fail() {
  echo "prepare-codex-user: $*" >&2
  exit 1
}

usage() {
  cat >&2 <<'EOF'
usage: prepare-codex-user.sh \
  --workspace ABSOLUTE_PATH \
  --writable-path ABSOLUTE_PATH [--writable-path ABSOLUTE_PATH ...] \
  --temp-root ABSOLUTE_PATH \
  [--user NAME] [--home ABSOLUTE_PATH]
EOF
  exit 2
}

while (($#)); do
  case "$1" in
    --workspace)
      (($# >= 2)) || usage
      WORKSPACE="$2"
      shift 2
      ;;
    --writable-path)
      (($# >= 2)) || usage
      WRITABLE_PATHS+=("$2")
      shift 2
      ;;
    --temp-root)
      (($# >= 2)) || usage
      TEMP_ROOT="$2"
      shift 2
      ;;
    --user)
      (($# >= 2)) || usage
      TARGET_USER="$2"
      shift 2
      ;;
    --home)
      (($# >= 2)) || usage
      TARGET_HOME="$2"
      shift 2
      ;;
    *)
      usage
      ;;
  esac
done

[[ "$(id -u)" == "0" ]] || fail "must run as root"
[[ "$TARGET_USER" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || fail "invalid target user"
[[ "$TARGET_USER" != "root" ]] || fail "target user must not be root"
[[ "$WORKSPACE" == /* ]] || fail "workspace must be an absolute path"
[[ "$TEMP_ROOT" == /* ]] || fail "temp root must be an absolute path"
[[ "$TARGET_HOME" == /* ]] || fail "home must be an absolute path"
[[ ${#WRITABLE_PATHS[@]} -gt 0 ]] || fail "at least one writable path is required"

WORKSPACE="$(realpath --canonicalize-existing "$WORKSPACE")"
[[ -d "$WORKSPACE/.git" ]] || fail "workspace must contain .git"

RUNNER_USER="${SUDO_USER:-}"
if [[ -z "$RUNNER_USER" || "$RUNNER_USER" == "root" ]]; then
  RUNNER_USER="$(stat -c '%U' "$WORKSPACE")"
fi
[[ "$RUNNER_USER" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || fail "cannot identify runner user"
[[ "$RUNNER_USER" != "root" ]] || fail "workspace must be owned by a non-root runner user"

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install --no-install-recommends -y \
  acl \
  apparmor-profiles \
  apparmor-utils \
  bubblewrap

# Ubuntu 24.04 may block bwrap user namespaces until this profile is loaded.
# Prefer the scoped profile. Only use the documented sysctl fallback when the
# profile cannot be installed or loaded.
APPARMOR_SOURCE="/usr/share/apparmor/extra-profiles/bwrap-userns-restrict"
APPARMOR_TARGET="/etc/apparmor.d/bwrap-userns-restrict"
APPARMOR_READY=false
if [[ -r "$APPARMOR_SOURCE" ]]; then
  install -m 0644 "$APPARMOR_SOURCE" "$APPARMOR_TARGET"
fi
if [[ -r "$APPARMOR_TARGET" ]] && apparmor_parser -r "$APPARMOR_TARGET"; then
  APPARMOR_READY=true
fi
if [[ "$APPARMOR_READY" != "true" ]]; then
  if sysctl -n kernel.apparmor_restrict_unprivileged_userns >/dev/null 2>&1; then
    sysctl -w kernel.apparmor_restrict_unprivileged_userns=0
  else
    fail "cannot enable the user namespace required by the Codex sandbox"
  fi
fi

if getent passwd "$TARGET_USER" >/dev/null; then
  PASSWD_ENTRY="$(getent passwd "$TARGET_USER")"
  IFS=: read -r _ _ TARGET_UID _ _ EXISTING_HOME _ <<<"$PASSWD_ENTRY"
  [[ "$TARGET_UID" != "0" ]] || fail "target user resolves to uid 0"
  [[ "$EXISTING_HOME" == "$TARGET_HOME" ]] || fail "target user has an unexpected home"
else
  useradd --create-home --home-dir "$TARGET_HOME" --shell /bin/bash "$TARGET_USER"
fi

TARGET_GROUP="$(id -gn "$TARGET_USER")"
install -d -m 0700 -o "$TARGET_USER" -g "$TARGET_GROUP" "$TARGET_HOME"

for forbidden_group in sudo docker; do
  if id -nG "$TARGET_USER" | tr ' ' '\n' | grep -Fxq "$forbidden_group"; then
    fail "target user must not belong to the ${forbidden_group} group"
  fi
done

# The repository can be inspected, while write ACLs are limited to explicitly
# listed application paths. In particular, .git never receives write access.
# Override broad directory modes on each workspace ancestor: Codex may traverse
# the known checkout path but cannot list the runner's home or work roots.
ancestor="$(dirname "$WORKSPACE")"
while [[ "$ancestor" != "/" ]]; do
  setfacl -m "u:${TARGET_USER}:--x" "$ancestor"
  ancestor="$(dirname "$ancestor")"
done
setfacl -R -m "u:${TARGET_USER}:rX" "$WORKSPACE"
for requested_path in "${WRITABLE_PATHS[@]}"; do
  [[ "$requested_path" == /* ]] || fail "writable paths must be absolute"
  writable_path="$(realpath --canonicalize-existing "$requested_path")"
  case "${writable_path}/" in
    "${WORKSPACE}/"*) ;;
    *) fail "writable path escapes the workspace: ${writable_path}" ;;
  esac
  case "${writable_path}/" in
    "${WORKSPACE}/.git/"*) fail ".git cannot be writable by the target user" ;;
  esac

  setfacl -R -m "u:${TARGET_USER}:rwX" "$writable_path"
  while IFS= read -r -d '' directory; do
    setfacl -m \
      "d:u:${TARGET_USER}:rwx,d:u:${RUNNER_USER}:rwx,d:m::rwx" \
      "$directory"
  done < <(find "$writable_path" -type d -print0)
done

# Runner creates per-invocation directories; default ACLs keep Codex-created
# output readable by the runner without granting access to all of RUNNER_TEMP.
install -d -m 0770 -o "$RUNNER_USER" -g "$TARGET_GROUP" "$TEMP_ROOT"
setfacl -m "u:${TARGET_USER}:--x" "$(dirname "$TEMP_ROOT")"
setfacl -m \
  "u:${RUNNER_USER}:rwx,u:${TARGET_USER}:rwx,m::rwx" \
  "$TEMP_ROOT"
setfacl -m \
  "d:u:${RUNNER_USER}:rwx,d:u:${TARGET_USER}:rwx,d:m::rwx" \
  "$TEMP_ROOT"

# The checkout remains runner-owned, so Git must explicitly trust it when
# commands are launched inside the Codex sandbox as the dedicated user.
runuser -u "$TARGET_USER" -- env HOME="$TARGET_HOME" \
  git config --global --add safe.directory "$WORKSPACE"

echo "prepared ${TARGET_USER}: read=${WORKSPACE} write=${WRITABLE_PATHS[*]} temp=${TEMP_ROOT}"
