# Intel Googlebook installation and preview

Use the [Lapis builder](../lapis/docs/BUILD.md) and its pinned toolkit.
Omit the installer and runtime options for community USB testing. The same
Panther Lake live ramdisk contains the union of input modules. Its stage
script selects one overlay before switching root. The installed Lapis
module list, wake rules, slot publisher and repository stay board-specific.

| Board | Status | Installation policy |
| --- | --- | --- |
| [Lapis](../lapis/) | Whole disk | Original Xe and Cirrus SoundWire configuration |
| [Moonstone](../moonstone/googlebook.json) | Whole disk, community-test needed | Single Xe load with PSR disabled, I²C HID and ELAN input |
| [Ruby](../ruby/googlebook.json) | Whole disk, community-test needed | Single Xe load with default power management and I²C HID |

### Whole-disk installation

Unlocking erases the device. Installation erases every operating system,
including other Linux installations. There is no fallback slot. Back up
your files and prepare the exact model's USB recovery media first.
[Google recovery](https://support.google.com/googlebook/answer/17452429?hl=en)
can restore the OS over a suitable network or from USB. It cannot restore
your files or lost device calibration.

Rebuild the patched installer UI. Previous userdata-only consent is rejected.
The installer needs one idle, fixed internal PCIe NVMe or UFS disk with
512-byte logical sectors and at least 80 GiB. Both 256 and 512 GB layouts
derive from the internal Lapis offsets. Only userdata and the tail scale.
The [Ruby survey](https://github.com/nbarrios/lenovo-googlebook-ruby-cachyos/blob/7019334aefd3d1aa58a572555f85462a655cbdfd/docs/cachyos-ruby.md)
confirms the fixed layout. The [Moonstone port](https://github.com/FixItFoundry/googlebook-dualboot/blob/76766bcfe19b632dddb55496ad963f9961de9498/README.md)
and all three [Google recovery images](https://dl.google.com/dl/edgedl/device/recovery/production_recovery.json)
corroborate the boot slot numbers and sizes. USB offsets are not internal
offsets. The [ChromiumOS GPT guide](https://www.chromium.org/chromium-os/developer-library/reference/device/disk-format/)
explains RWFW and priority fields. The new selector arms A for one attempt
after readback and reserves B for updates.

The installer preserves named OEM, RWFW, pvmfw, desktop security and FRP
partitions, plus recognized persist and calibration labels listed in
`whole_disk.py`. Missing standard partitions are reported and created
empty. There is no way to recognize renamed or unlabeled calibration data.
A corrupt GPT or ambiguous preservation request stops the install. Moved
data is staged in RAM and vulnerable to power loss. This is not a secure
erase. Physical testing is still required on all three boards.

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
