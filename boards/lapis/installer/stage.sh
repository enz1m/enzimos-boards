#!/usr/bin/bash
# SPDX-License-Identifier: MIT
set -euo pipefail

/usr/bin/bash /usr/lib/enzimos-lapis/preview-stage.sh
cp -a /usr/lib/enzimos-lapis/installer/. /sysroot/
chmod 0440 /sysroot/etc/sudoers.d/enzimos-lapis-power
rm -f /sysroot/usr/bin/enzimos-installer-ui
chroot /sysroot /usr/bin/zstd -qd /usr/lib/enzimos-lapis/installer-ui.zst -o /usr/bin/enzimos-installer-ui
chmod 0755 /sysroot/usr/bin/enzimos-installer-ui
rm -f /sysroot/usr/lib/enzimos-lapis/installer-ui.zst
