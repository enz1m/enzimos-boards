#!/usr/bin/bash
# SPDX-License-Identifier: MIT
set -eu
sys=${1:-/sys}
dmi=$sys/class/dmi/id
[[ ! -e $sys/firmware/efi && -d $sys/bus/acpi/devices/GOOG0005:00 &&
   -r $sys/bus/platform/devices && -x $sys/bus/platform/devices &&
   $(<"$dmi/sys_vendor") == Google ]] || exit 1
product=$(<"$dmi/product_name")
case $product in
    Lapis|Moonstone|Ruby) ;;
    *) exit 1 ;;
esac
[[ $(<"$dmi/board_name") == "$product" ]] || exit 1
# Coreboot identifies its variant in SMBIOS. ChromeOS ACPI can expose
# additional firmware and hardware IDs once its platform driver binds.
firmware="^Google_${product}[.][0-9]+([.][0-9]+)*$"
[[ $(<"$dmi/bios_version") =~ $firmware ]] || exit 1
for device in "$sys"/bus/platform/devices/{GOOG0016,GGL0001}:*; do
    for field in fwid frid; do
        if [[ -e $device/$field ]]; then
            [[ $(<"$device/$field") =~ $firmware ]] || exit 1
        fi
    done
    if [[ -e $device/hwid ]]; then
        hwid=$(<"$device/hwid")
        [[ ${hwid%% *} == "${product^^}" ]] || exit 1
    fi
done
printf '%s\n' "${product,,}"
