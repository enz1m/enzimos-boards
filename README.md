# enzimOS board support

This repository adapts the shared enzimOS installer and runtime to board-specific
boot and update requirements. [Lapis](boards/lapis/) supports the ASUS Googlebook
14. It uses Depthcharge and Android A/B boot slots.

[Intel Googlebook profiles](boards/googlebook/) also cover Acer Moonstone and
Lenovo Ruby for community testing. Installation replaces the entire internal disk and leaves no fallback OS. Lapis and Ruby need the signed driver bundle.

## Build a Lapis image

Start with the [pinned inputs and build steps](boards/lapis/docs/BUILD.md).
The image builder verifies the input ISO, adds the live and installer overlays,
and wraps the kernel and initramfs for Android Verified Boot. The republisher
stages boot updates in the inactive slot. The launcher policy and udev rules
apply to the installed system. The optional kernel fragment is experimental.

For the matching runtime, use the `lapis-r27` tags in
[Shell](https://github.com/enz1m/enzimos-shell/tree/lapis-r27) and
[Packages](https://github.com/enz1m/enzimos-packages/tree/lapis-r27).
Keep signing keys, firmware, device captures and generated images outside Git.

## Add a board

Create a directory under `boards/` using the board name. Document supported
storage layouts, boot requirements, recovery steps and pinned inputs. Keep each
overlay, image builder and update policy with its board. Put Python tests in
`tools/tests` within that directory. Run `tools/check-board NAME` from the
repository root and add a CI job for any board-specific prerequisites.
Test installation, slot confirmation and rollback before distributing media.

## Community

Questions, ideas or something to show? Join the [enzimOS forum](https://forum.enzim.dev).

## Licence

Original code uses the [MIT licence](LICENSE). Keep the
[toolkit licence](LICENSE.lapis-toolkit) with adapted code. See the
[third-party notices](boards/lapis/docs/THIRD-PARTY.md) for image dependencies.
