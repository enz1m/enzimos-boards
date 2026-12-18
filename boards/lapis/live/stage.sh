#!/usr/bin/bash
# SPDX-License-Identifier: MIT
set -euo pipefail

cp -a /usr/lib/enzimos-lapis/root/. /sysroot/
# Keep installer preview mode if graphics preparation fails.
ln -sfn /dev/null /sysroot/etc/systemd/system/enzimos-installer.service
ln -sfn /dev/null /sysroot/etc/systemd/system/enzimos-installer-serial.service

base=/usr/lib/enzimos-lapis
model=$(/usr/bin/bash "$base/detect.sh") || exit 0
case $model in
    lapis)
        if [[ $(cat /sys/bus/pci/devices/0000:00:02.0/device 2>/dev/null) == 0xb090 ]]; then
            cp -a "$base/board/." /sysroot/
        fi
        ;;
    moonstone|ruby)
        cp -a "$base/$model/." /sysroot/
        ;;
esac
printf '\nhl.config({ cursor = { no_hardware_cursors = 1 } })\n' \
    >> /sysroot/usr/share/enzimos-installer-ui/hyprland.lua
