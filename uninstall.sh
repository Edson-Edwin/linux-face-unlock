#!/usr/bin/env bash
# SPDX-License-Identifier: BSL-1.0
set -euo pipefail
exec "$(dirname -- "$0")/install.sh" --uninstall "$@"
