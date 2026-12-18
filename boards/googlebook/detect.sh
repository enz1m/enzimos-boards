#!/usr/bin/bash
# SPDX-License-Identifier: MIT
set -eu
sys=${1:-/sys}
dmi=$sys/class/dmi/id
[[ ! -d $sys/firmware/efi && -r $dmi/product_name && -r $dmi/sys_vendor &&
   $(<"$dmi/sys_vendor") == Google ]] || exit 1
product=$(<"$dmi/product_name")
case $product in
    Lapis|Moonstone|Ruby) ;;
    *) exit 1 ;;
esac
if [[ -r $dmi/board_name ]]; then
    case $(<"$dmi/board_name") in
        Lapis|Moonstone|Ruby|Mica|Quartz) [[ $(<"$dmi/board_name") == "$product" ]] || exit 1 ;;
    esac
fi
if [[ -r $dmi/bios_version ]]; then
    firmware=$(<"$dmi/bios_version")
    [[ $firmware != Google_* || $firmware == Google_"$product".* ]] || exit 1
fi
# Fatcat is shared. Require the variant firmware and corroborating ACPI or
# coreboot evidence before applying a community overlay.
if [[ $product != Lapis ]]; then
    [[ ${firmware:-} == Google_"$product".* &&
       ( -d $sys/firmware/coreboot || -d $sys/bus/acpi/devices/GOOG0005:00 ||
         -d $sys/bus/coreboot/devices/coreboot0 ) ]] || exit 1
fi
printf '%s\n' "${product,,}"
