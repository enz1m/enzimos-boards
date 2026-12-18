#!/usr/bin/bash
# SPDX-License-Identifier: MIT
set -euo pipefail

cp -a /usr/lib/enzimos-lapis/root/. /sysroot/
chmod 0440 /sysroot/etc/sudoers.d/enzimos-lapis-power
# Keep installer preview mode if graphics preparation fails.
ln -sfn /dev/null /sysroot/etc/systemd/system/enzimos-installer.service
ln -sfn /dev/null /sysroot/etc/systemd/system/enzimos-installer-serial.service

base=/usr/lib/enzimos-lapis
model=$(/usr/bin/bash "$base/detect.sh") || model=unknown
helpers=/sysroot/usr/lib/enzimos-installer
rm -f /sysroot/etc/sudoers.d/enzimos-live "$helpers/ui-install.sh" "$helpers/enzimos-install.sh"
if [[ ${1:-} == --install ]]; then
    [[ $model =~ ^(lapis|moonstone|ruby)$ && $model == "${2:-}" ]] || exit 1
else
    # The stock selector invokes the native installer even in UI demo mode.
    rm -f "$helpers/enzimos-installer-native" "$helpers/enzimos-installer-package-worker" \
        "$helpers/ui-partition.sh" "$helpers/ui-remote.sh" "$helpers/ui-network.sh"
    printf '%s\n' 'exec /usr/bin/systemctl --no-block start enzimos-installer-ui.service' \
        > "$helpers/live-select.sh"
fi
case $model in
    lapis)
        if [[ $(cat /sys/bus/pci/devices/0000:00:02.0/device 2>/dev/null) == 0xb090 ]]; then
            cp -a "$base/board/." /sysroot/
        fi
        ;;
    moonstone|ruby)
        cp -a "$base/$model/." /sysroot/
        ;;
    *) exit 0 ;;
esac
printf '\nhl.config({ cursor = { no_hardware_cursors = 1 } })\n' \
    >> /sysroot/usr/share/enzimos-installer-ui/hyprland.lua
