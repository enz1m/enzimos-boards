# Build and test

Run the commands below from `boards/lapis`.

Use Linux with Git, Python 3, OpenSSL, xorriso, unsquashfs, depmod, zstd, a C compiler and make.
Use the pinned public toolkit and let it fetch its pinned AOSP and ChromiumOS
sources.

```sh
git clone https://github.com/wendelltron/setup-cachyos-on-asus-googlebook-14-2026-unofficial.git vendor/lapis-toolkit
git -C vendor/lapis-toolkit checkout --detach 6171ccbefdb3de800a04c323b52758677ba041c1
LAPIS_KIT="$PWD/vendor/lapis-toolkit"
python3 "$LAPIS_KIT/tools/fetch_sources.py"
python3 "$LAPIS_KIT/tools/build_loader.py"
PYTHONPATH="$LAPIS_KIT" python3 -m unittest discover -s tools/tests -v
```

The current integration snapshot needs a verified enzimOS input ISO whose
SHA-256 matches `ISO_HASH` in `tools/build_live.py`. Obtain that ISO from the
release build inputs or reconstruct it from its build receipt. An official
download with different bytes requires updating the ISO, kernel and embedded
installer payload pins together and requalifying the build.

For an installer image, check out
[`enzimos-installer-ui`](https://github.com/enz1m/enzimos-installer-ui) at
`5f153b3`, run
`git apply --unidiff-zero /path/to/board/installer/patches/installer-lapis.patch`
and build `cargo build --release --locked -j2`. Set `LAPIS_INSTALLER_UI` to
the resulting binary's absolute path. The overlay supplies board disk
admission and the install backend. The Rust patch keeps the shared pages
and answer stream. A live-only preview can omit `--installer-ui`.

For installation media set `FINGERPRINT_DRIVERS` and pass `--fingerprint-drivers DIR`. Put
`libfprint-tod-enzimos-1.94.100-1-x86_64.pkg.tar.zst` and
`enzimos-driver-fpmcu-tod-0.1.0-8-x86_64.pkg.tar.zst` with their detached
`.sig` files in DIR. The builder checks archive signatures and metadata.
Lapis and Ruby install them. Without this bundle both refuse before disk writes.
Live previews do not install the driver.

Use the signed board repository directory, including its database, the four
archives named in it and all detached signatures. Never select files by basename.
Use the public archive keyring. Run the base check as root on a build host with
the matching enzimos-build checkout on PYTHONPATH, bsdtar and unsquashfs.
Pin the resulting receipt digest in BASE_RECEIPT_HASH when changing the ISO.
Verify that the desktop compositor build revisions match the board scene plugin.
Supply the independently recorded SHA-256 of the patched installer executable.
The build reads back the GPT, boot payloads, installer and every staged executable.
The installation checks the base hashes again before applying the board delta.
Installed systems list the `enzimos-lapis` board
repository first, so Pacman takes the four runtime packages from it. Build that
repository's packages with `migration/build.py` from the verified shared runtime
archives and the same executables. The admission hook refuses a transaction that
replaces the runtime executables without the complete board set.

```sh
install -d -m 700 keys build
(umask 077; openssl genrsa -out keys/media-avb.pem 2048)
sudo env PYTHONPATH="$ENZIMOS_BUILD" python3 -B tools/verify_base.py "$ENZIMOS_ISO" "$PWD/build/base.json"
sha256sum build/base.json
python3 -B tools/build_live.py --kit "$LAPIS_KIT" --iso "$ENZIMOS_ISO" \
    --key keys/media-avb.pem --installer-ui "$LAPIS_INSTALLER_UI" \
    --base-receipt build/base.json --archive-keyring "$ARCHIVE_PUBLIC_KEYRING" \
    --lapis-update-runtime "$LAPIS_UPDATE_RUNTIME" --installer-sha256 "$INSTALLER_SHA256" \
    --fingerprint-drivers "$FINGERPRINT_DRIVERS" \
    --output build/enzimos-lapis-installer.img
(cd build && sha256sum -c SHA256SUMS)
(cd build && "$LAPIS_KIT/build/load_android_test" -b 1 enzimos-lapis-installer.img)
```

Check for `vb2api_load_kernel() returned 0`. The loader reads the boot
partitions before Linux can show a splash. The installer stores its compressed
executables in a separate `ENZIMOS_PAYLOAD` partition. The signed ramdisk binds
its exact size and SHA-256. Keep the whole GPT when writing the USB drive.
During boot, check that the progress bar appears, Esc toggles details, and
the graphical installer reaches the board check. Confirm the same toggle at
the installed disk prompt and unlock through to the greeter.

The live ramdisk selects the 06-cc-02 and 06-cc-03 CPU patches and builds
a module index for the firmware display, boot storage, keyboard and live
filesystems. When updating the kernel pin, check that the board CPU is
covered and boot the image with a USB mass-storage device.

Use a fresh output directory for each build. The local AVB key and the archive signing key serve different
purposes. The installer generates an independent AVB key for each system.

Use `tools/qemu_factory_disk.py --help` to generate regular-file disk fixtures
for synthetic boot tests. Use `republisher/tests/slot_matrix.py --help` with
the toolkit and board runtime modules on `PYTHONPATH` for the interruption
matrix. CI checks the installer answer handling, GPT label validation, and
overlay assembly. Physical install, cold boot, updates and rollback need a
separate acceptance run.
