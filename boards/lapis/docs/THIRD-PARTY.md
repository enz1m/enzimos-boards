# Third-party notices

The GPT/AVB wrapping, the appended initramfs pattern and the Xe reload
sequence use code adapted from the [CachyOS lapis toolkit](https://github.com/wendelltron/setup-cachyos-on-asus-googlebook-14-2026-unofficial/blob/6171ccbefdb3de800a04c323b52758677ba041c1/NOTICE.md)
and the [Omarchy toolkit](https://github.com/jmklex/asus-googlebook-omarchy).
See [LICENSE.lapis-toolkit](../../../LICENSE.lapis-toolkit).

The toolkit fetches the pinned Android boot-image tools from AOSP mkbootimg,
AOSP AVB and ChromiumOS vboot. Keep their upstream notices with distributed
tools and preserve any applicable source and attribution obligations. The
installer patch targets the MIT enzimOS installer.

The source checkout carries no firmware blobs. The live image consumes the
Arch and enzimOS packages already present in its verified input ISO, including
the SOF topology and Cirrus tunings. Media release review must map each firmware
file to its package and license and include required notices and source offers.
Keep device-extracted firmware and factory images outside the release. A
firmware input without redistribution permission requires a separately reviewed
owner-supplied path.
