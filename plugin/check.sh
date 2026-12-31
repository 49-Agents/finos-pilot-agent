#!/usr/bin/env bash
# Checks the Agent Kit package with FINOS Workspace's own validator, offline, in a throwaway
# container of the backend image.
#   plugin/check.sh           check; fails on an error, a warning or a stale checksum
#   plugin/check.sh --write   after changing a file: write the new checksum, then check
set -euo pipefail

plugins="$(cd "$(dirname "$0")" && pwd)"
versions=("$plugins"/agent-kit/*/plugin.json)
[ "${#versions[@]}" -eq 1 ] && [ -f "${versions[0]}" ] || { echo "expected one Agent Kit version" >&2; exit 1; }
package="${versions[0]#"$plugins"/}"
package="${package%/plugin.json}"
image="${WORKSPACE_IMAGE:-finos/workspace-backend:latest}"

validator() {
  docker run --rm --network none --user "$(id -u):$(id -g)" -e PYTHONDONTWRITEBYTECODE=1 \
    -v "$plugins":/p:ro "$image" python -m scripts.plugin_check "$@"
}

case "${1:-}" in
  --write)
    checksum="$(validator --digest "/p/$package" | awk '$1 == "checksum" { print $2 }')"
    [ -n "$checksum" ] || { echo "no checksum came back" >&2; exit 1; }
    sed -i -E "s|\"checksum\": \"sha256-[A-Za-z0-9_-]{43}\"|\"checksum\": \"$checksum\"|" "$plugins/$package/plugin.json"
    ;;
  "") ;;
  *)
    echo "usage: $0 [--write]" >&2
    exit 2
    ;;
esac

status=0
report="$(validator "/p/$package" 2>&1)" || status=$?
printf '%s\n' "$report"
if [ "$status" -ne 0 ]; then exit "$status"; fi
if grep -q '^  warning ' <<<"$report"; then
  echo "failed: the validator has a warning" >&2
  exit 1
fi
