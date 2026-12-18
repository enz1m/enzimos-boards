#!/usr/bin/bash
# SPDX-License-Identifier: MIT
set -euo pipefail

/usr/bin/bash /usr/lib/enzimos-lapis/preview-stage.sh
# Verify a bounded private copy before extracting any installer executable.
base=/usr/lib/enzimos-lapis
device=/dev/disk/by-partlabel/ENZIMOS_PAYLOAD
[[ -b $device && $(lsblk -bdno SIZE "$device") == "$(<"$base/payload.size")" ]]
(
    mkdir -m 0700 /run/enzimos-payload
    cd /run/enzimos-payload
    ulimit -f $(( ( $(<"$base/payload.size") + 1023 ) / 1024 ))
    cp "$device" payload.cpio
    sha256sum -c "$base/payload.sha256"
    cp -a "$base/installer/." /sysroot/
    LC_ALL=C bsdtar -xpf payload.cpio -C /sysroot --strip-components 4
    rm -f payload.cpio
)
chmod 0440 /sysroot/etc/sudoers.d/enzimos-lapis-power
rm -f /sysroot/usr/bin/enzimos-installer-ui
chroot /sysroot /usr/bin/zstd -qd /usr/lib/enzimos-lapis/installer-ui.zst -o /usr/bin/enzimos-installer-ui
chmod 0755 /sysroot/usr/bin/enzimos-installer-ui
rm -f /sysroot/usr/lib/enzimos-lapis/installer-ui.zst
