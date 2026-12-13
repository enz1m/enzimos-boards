#!/usr/bin/bash
# SPDX-License-Identifier: MIT
set -euo pipefail

cp -a /usr/lib/enzimos-lapis/root/. /sysroot/
# Keep installer preview mode if graphics preparation fails.
ln -sfn /dev/null /sysroot/etc/systemd/system/enzimos-installer.service
ln -sfn /dev/null /sysroot/etc/systemd/system/enzimos-installer-serial.service

if [[ $(cat /sys/class/dmi/id/product_name 2>/dev/null) == Lapis &&
      $(cat /sys/bus/pci/devices/0000:00:02.0/device 2>/dev/null) == 0xb090 ]]; then
    cp -a /usr/lib/enzimos-lapis/board/. /sysroot/
fi

if [[ $(cat /sys/class/dmi/id/product_name 2>/dev/null) == Lapis ]]; then
    printf '\nhl.config({ cursor = { no_hardware_cursors = 1 } })\n' \
        >> /sysroot/usr/share/enzimos-installer-ui/hyprland.lua
fi
