#!/usr/bin/bash
# SPDX-License-Identifier: MIT
set -euo pipefail

diagnostic() {
    printf 'enzimOS installer stopped: %s. Recreate the installation media.\n' "$1" > /run/installer-error
}

diagnostic "payload partition missing"

# Verify a bounded private copy before extracting any installer executable.
base=/usr/lib/enzimos-lapis
case $(/usr/bin/bash "$base/detect.sh") in
    moonstone|ruby)
        /usr/bin/bash "$base/preview-stage.sh"
        rm -f /run/installer-error
        touch /run/installer-ready
        exit 0
        ;;
esac
device=/dev/disk/by-partlabel/ENZIMOS_PAYLOAD
[[ -b $device ]]
diagnostic "incorrect payload size"
[[ $(lsblk -bdno SIZE "$device") == "$(<"$base/payload.size")" ]]
diagnostic "payload could not be read"
(
    mkdir -m 0700 /run/enzimos-payload
    cd /run/enzimos-payload
    ulimit -f $(( ( $(<"$base/payload.size") + 1023 ) / 1024 ))
    cp "$device" payload.cpio
    diagnostic "payload checksum mismatch"
    sha256sum -c "$base/payload.sha256"
    diagnostic "installer staging failed"
    /usr/bin/bash "$base/preview-stage.sh"
    cp -a "$base/installer/." /sysroot/
    LC_ALL=C bsdtar -xpf payload.cpio -C /sysroot --strip-components 4
    rm -f payload.cpio
)
chmod 0440 /sysroot/etc/sudoers.d/enzimos-lapis-power
rm -f /sysroot/usr/bin/enzimos-installer-ui
chroot /sysroot /usr/bin/zstd -qd /usr/lib/enzimos-lapis/installer-ui.zst -o /usr/bin/enzimos-installer-ui
chmod 0755 /sysroot/usr/bin/enzimos-installer-ui
rm -f /sysroot/usr/lib/enzimos-lapis/installer-ui.zst
rm -f /run/installer-error
touch /run/installer-ready
