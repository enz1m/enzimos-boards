#!/usr/bin/bash
# SPDX-License-Identifier: MIT
set -euo pipefail
[[ $# == 0 ]]
exec /usr/bin/unshare --mount --propagation private /usr/bin/python3 /usr/lib/enzimos-lapis/install.py
