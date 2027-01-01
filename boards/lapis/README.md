# enzimOS for ASUS Googlebook 14

This port targets the ASUS Googlebook 14 CX9406CAA (board `lapis`) with
[whole-disk installation](../googlebook/). The board boots through Depthcharge and Android
boot slots. It needs the Googlebook raw USB image listed on the
[enzimOS download page](https://enzim.dev/download).

## Install and recover

1. Back up your files and prepare a separate Googlebook recovery USB using
   [Google's recovery guide](https://support.google.com/googlebook/answer/17452429).
2. Enable Developer options and OEM unlocking in Googlebook OS. Follow
   [Google's bootloader unlock guide](https://support.google.com/googlebook/answer/17389679).
   Unlocking erases the device and disables its stock verified-boot protection.
3. Verify the detached archive signature on `SHA256SUMS`, then use
   `sha256sum -c SHA256SUMS` to verify the image. Compare the archive key
   fingerprint with the one on the download page before importing it.
4. Write the `.img` to a whole USB drive of at least 16 GB with a raw
   image writer. This erases the USB drive.
5. Connect the drive and choose **Boot from external drive** at the developer
   startup screen. Choose **Erase Disk & Install** only when ready to erase
   all operating systems. There is no fallback slot. Set a disk passphrase and keep it available for
   first boot. Write down the recovery key as well.
6. Remove the installer USB after completion. Boot from internal disk,
   unlock the disk and sign in locally so the first boot slot can be confirmed.

Use the installer USB to get back into the live environment if an internal
boot fails. Use Google's recovery USB to restore Googlebook OS. Factory
recovery erases the enzimOS installation.

## Hardware status

External boot, encrypted installation, the desktop, Wi-Fi, Bluetooth, audio,
camera, fingerprint sign-in and the lid light bar work on the target board.
The available sleep mode is s2idle. S3 and hibernation are unsupported.

Type the disk passphrase at startup. At the start screen, Tab switches to
the recovery key, which opens the disk too. Automatic disk unlock with the
Titan security chip needs a kernel change and is unavailable with the stock kernel.

Lenovo (`ruby`) and Acer (`moonstone`) use the same image and still need
testing on real devices.

## Build and contribute

See [build and test instructions](docs/BUILD.md) and
[third-party notices](docs/THIRD-PARTY.md).

Original code is available under [MIT](../../LICENSE). Adapted toolkit code retains
[its upstream MIT notice](../../LICENSE.lapis-toolkit).
