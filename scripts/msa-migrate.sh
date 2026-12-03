#!/usr/bin/env bash
# Convenience entry point; all maintenance commands are implemented by msa-local.sh.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec bash "$root/msa-local.sh" migrate "$@"
