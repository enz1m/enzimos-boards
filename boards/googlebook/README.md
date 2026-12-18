# Intel Googlebook installation and preview

Use the [Lapis builder](../lapis/docs/BUILD.md) and its pinned toolkit.
Omit the installer and runtime options for community USB testing. The same
Panther Lake live ramdisk contains the union of input modules. Its stage
script selects one overlay before switching root. The installed Lapis
module list, wake rules, slot publisher and repository stay board-specific.

| Board | Status | Installation policy |
| --- | --- | --- |
| [Lapis](../lapis/) | Reviewed 512 GB layout | Original Xe and Cirrus SoundWire configuration |
| [Moonstone](../moonstone/googlebook.json) | Live only | Single Xe load with PSR disabled, I²C HID and ELAN input |
| [Ruby](../ruby/googlebook.json) | 512 GB only, community-test needed | Single Xe load with default power management and I²C HID |

Only Lapis and Ruby 512 GB (512110190592 bytes) have confirmed factory
layouts. All other capacities and Moonstone are live only. Never repartition
to bypass refusal. The [Ruby survey](https://github.com/nbarrios/lenovo-googlebook-ruby-cachyos/blob/7019334aefd3d1aa58a572555f85462a655cbdfd/docs/cachyos-ruby.md)
confirms all 30 entries. Add a reviewed board/capacity record under
`../lapis/installer/root/usr/lib/enzimos-lapis/layouts/<model>-<bytes>.json`
with its complete factory geometry, evidence URL and independently verified
release AVB key digest. The installer discovers the file automatically.
Diagnostics expose only allowlisted labels and types alongside numeric
geometry. A report is evidence for review, never a trusted install input.

Both slots require Android v4 images authenticated by the board release
key. The preferred successful slot passes a loader check before formatting.
Only the inactive slot and its pvmfw label change. A one-shot trial preserves
the previous boot images and selector fallback. Formatting shared userdata
destroys local data and Android may require full recovery even with intact
boot images. Unlocking erases the drive and disables device security. Make
separate recovery media with [Google's instructions](https://support.google.com/googlebook/answer/17452429?hl=en)
using the exact model before unlocking. Recovery wipes the drive.

Both new profiles use SDR and start SOF after Xe. Moonstone selects the
RT721/RT1320 SoundWire topology and sensor drivers. Ruby includes the
[community UCM files](https://github.com/nbarrios/lenovo-googlebook-ruby-cachyos/tree/7019334aefd3d1aa58a572555f85462a655cbdfd/assets/installed/ucm2/sof-rt5682)
without the optional DAX extension. Audio may require factory firmware and
per-unit tuning. Never reuse another unit's calibration.

Check display handoff, keyboard, touch, wireless and lid resume on external
media before qualifying a layout. Save the output of `googlebook-diagnostics`
from a live console. It reports numeric IDs and counts, suppresses free-form
kernel messages, and makes no network requests. Recover with official media
for the exact model. Developer mode and recovery erase local data.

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
only the unprivileged UI. The installation path requires another
identity check and restores the board-specific helper and limited grant.

## Reinstallation

The same 512 GB Lapis and Ruby profiles accept an installed disk when the
preferred successful slot has the enzimOS pvmfw label, the expected signed
boot images and an enzimOS LUKS2 userdata volume. The other slot may still
hold a verified factory image or a second signed enzimOS generation. Locally
generated AVB keys check integrity, not manufacturer identity. Legacy Lapis
images predate the model command-line marker. The captured Lapis variant
has both installed labels and a specific one-sector difference at the
userdata / ota_recovery_b boundary. No tolerance is applied to other disks.

A reinstall is destructive. Boot selection can fall back to the untouched
slot, but replacing the shared encrypted volume erases the old system and
its files. Back up first and keep matching recovery media.
