# Googlebook live previews

Use the [Lapis builder](../lapis/docs/BUILD.md) and its pinned toolkit.
Omit the installer and runtime options for community USB testing. The same
Panther Lake live ramdisk contains the union of input modules. Its stage
script selects one overlay before switching root. The installed Lapis
module list, wake rules, slot publisher and repository stay board-specific.

| Board | Status | Preview policy |
| --- | --- | --- |
| [Lapis](../lapis/) | Reviewed 512 GB layout | Original Xe and Cirrus SoundWire configuration |
| [Moonstone](../moonstone/googlebook.json) | community-test needed | Single Xe load with PSR disabled, I²C HID and ELAN input |
| [Ruby](../ruby/googlebook.json) | community-test needed | Single Xe load with default power management and I²C HID |

The two previews bypass the installer payload even on installation media.
The backend independently requires Lapis before disk selection and writes.
Keep the previews in SDR. The topology is selected in modprobe configuration
but SOF autoload stays blocked. The UCM entries describe required profiles,
not supplied calibration. Do not bind the amps until routing and the device's
own tuning have been validated. Never copy calibration from another unit.

Check display handoff, keyboard, touch, wireless and lid resume on external
media before qualifying a layout. Save the output of `googlebook-diagnostics`
from a live console. It reports numeric IDs and counts, suppresses free-form
kernel messages, and makes no network requests. Recover with official media
for the exact model. Developer mode or recovery may erase local data.

The detection fixtures combine the [Lapis survey](https://github.com/wendelltron/setup-cachyos-on-asus-googlebook-14-2026-unofficial/blob/6171ccbefdb3de800a04c323b52758677ba041c1/docs/support.md),
[Moonstone firmware check](https://github.com/FixItFoundry/googlebook-dualboot/blob/76766bcfe19b632dddb55496ad963f9961de9498/android-once/init),
[Moonstone keyboard match](https://github.com/FixItFoundry/googlebook-dualboot/blob/76766bcfe19b632dddb55496ad963f9961de9498/bin/googlebook-sysroot-sync),
[Ruby survey](https://github.com/nbarrios/lenovo-googlebook-ruby-cachyos/blob/7019334aefd3d1aa58a572555f85462a655cbdfd/docs/cachyos-ruby.md)
and [Fatcat ACPI definitions](https://chromium.googlesource.com/chromiumos/third_party/coreboot/+/HEAD/src/mainboard/google/fatcat/variants/).
Run `tools/check-board lapis` with the toolkit on PYTHONPATH to exercise all three.

## Admission

All three variants require Google DMI vendor, equal product and board names,
a matching numeric Google firmware version, no EFI and the GOOG0005 ACPI
device. An exposed ChromeOS ACPI HWID, FWID or FRID must agree too. Missing
or conflicting evidence stops installation media before payload extraction.
A preview-only image can still start a restricted demo on unknown hardware.

The signed base contains a generic installer. Before switching root, every
preview removes its native backend, package worker, command wrappers and
live sudo grant from the active filesystem. The replacement selector starts
only the unprivileged UI. The Lapis installation path requires another
identity check and restores the board-specific helper and limited grant.
