#!/usr/bin/env bash
# Keep the shell entry point used by GitHub Pages and existing local builds.
set -euo pipefail
exec python3 "$(dirname "$0")/build_site.py" "$@"
