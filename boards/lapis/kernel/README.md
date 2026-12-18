# Ti50 kernel and ramdisk

Use the Arch linux packaging tag `7.3.9.arch1-1` with
`patch -p1 < arch-linux.patch` in the packaging checkout. Retain the Arch
source signatures, config digest and module signing. Build and sign the
resulting linux package for the lapis ISO only. Keep it separate from the
four-package runtime database used by the installer. The package keeps the
linux name because the slot publisher locates the kernel through Pacman.
Keep this patch when refreshing that package. A stock kernel will fall back
to the passphrase.

Use the same package in the board ISO, live ramdisk and installed root. Refresh
the ISO, base receipt, kernel release, kernel digest and system image pins
together. The ISO and installed kernel must agree before the installer writes
a boot set. Include intel_lpss_pci and tpm_tis_i2c_cr50 in both ramdisks.

On this transport the kernel tries to save a null primary during probe.
Ti50 refuses ContextSave. Disabling kernel TPM2 HMAC removes the associated
bus integrity and confidentiality protection. Limit this configuration to
this board. The disk unlock helper also uses unencrypted NV commands.
