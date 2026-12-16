# Build and test

Run the commands below from `boards/lapis`.

Use Linux with Git, Python 3, OpenSSL, xorriso, zstd, a C compiler and make.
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

For the Settings update path, supply
`--lapis-update-runtime "$LAPIS_UPDATE_RUNTIME"` with the four native update
executables from the enzimos-packages `lapis-r28` tag and
`enzimos-settings` from the enzimos-shell `lapis-r28` tag. The builder
records their digests. Installed systems list the `enzimos-lapis` board
repository first, so Pacman takes the four runtime packages from it. Build that
repository's packages with `migration/build.py` from the verified shared runtime
archives and the same executables. The admission hook refuses a transaction that
replaces the runtime executables without the complete board set.

```sh
install -d -m 700 keys build
(umask 077; openssl genrsa -out keys/media-avb.pem 2048)
python3 tools/build_live.py --kit "$LAPIS_KIT" --iso "$ENZIMOS_ISO" \
    --key keys/media-avb.pem --installer-ui "$LAPIS_INSTALLER_UI" \
    --output build/enzimos-lapis-installer.img
(cd build && sha256sum -c SHA256SUMS)
(cd build && "$LAPIS_KIT/build/load_android_test" -b 1 enzimos-lapis-installer.img)
```

Check for `vb2api_load_kernel() returned 0`. Use a fresh output directory for
each build. The local AVB key and the archive signing key serve different
purposes. The installer generates an independent AVB key for each system.

Use `tools/qemu_factory_disk.py --help` to generate regular-file disk fixtures
for synthetic boot tests. Use `republisher/tests/slot_matrix.py --help` with
the toolkit and board runtime modules on `PYTHONPATH` for the interruption
matrix. CI checks the installer answer handling, GPT label validation, and
overlay assembly. Physical install, cold boot, updates and rollback need a
separate acceptance run.
