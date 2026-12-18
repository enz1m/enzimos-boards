#!/usr/bin/python3
# SPDX-License-Identifier: MIT
"""Exercise interruption and trial transitions on a synthetic regular GPT disk."""
import argparse
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from slots import (BOOT_FLAGS, CONFIRMED, ROLES, TRIAL, confirm, flags, identity,
                   layout, publish, read_region, read_tables)
from slot import publish_tables, write_gpt_copy, write_region


class Interrupted(Exception):
    pass


def selected(loader, disk, gpt, slot, workspace):
    result = subprocess.run([loader, "-b", "1", disk], cwd=workspace, capture_output=True,
                            text=True, check=True)
    assert "vb2api_load_kernel() returned 0" in result.stdout, result.stdout
    assert layout(gpt)[f"vbmeta_{slot}"]["partuuid"] in result.stdout, result.stdout


def copy_installed(source, disk):
    size = source.stat().st_size
    with source.open("rb") as src, disk.open("xb") as dst:
        gpt = read_tables(src.fileno(), size)
        dst.truncate(size)
        dst.write(gpt.primary)
        dst.seek(size - len(gpt.secondary))
        dst.write(gpt.secondary)
        for part in layout(gpt).values():
            if part["name"] == "misc":
                amount = 512
            elif part["name"] in {f"{role}_{slot}" for role in ROLES for slot in ("a", "b")}:
                amount = part["size"]
            else:
                continue
            offset = part["start_lba"] * 512
            dst.seek(offset)
            dst.write(read_region(src.fileno(), offset, amount))
    return size, gpt


def test_cut(source, loader, images, workspace, cut):
    disk = workspace / "disk.img"
    size, baseline = copy_installed(source, disk)
    published = {}

    def checkpoint(phase):
        if phase == cut:
            raise Interrupted

    def receipt(disk_layout, digests, _):
        published.update(layout=disk_layout, images=digests)

    try:
        with disk.open("r+b", buffering=0) as stream:
            fd = stream.fileno()
            try:
                publish(fd, baseline, "a", images, loader, workspace, receipt, checkpoint)
            except Interrupted:
                assert cut is not None
                assert read_tables(fd, size).entries == baseline.entries
                selected(loader, disk, baseline, "a", workspace)
                print(f"{cut}: slot A selected")
                return

            assert cut is None
            gpt = read_tables(fd, size)
            parts = layout(gpt)
            assert parts["vbmeta_b"]["attributes"] & BOOT_FLAGS == TRIAL
            selected(loader, disk, gpt, "b", workspace)
            # vboot burns the last try by clearing priority and tries.
            publish_tables(fd, gpt, *flags(gpt, "a", "b", parts["vbmeta_a"]["attributes"] & BOOT_FLAGS, 0))
            selected(loader, disk, gpt, "a", workspace)
            confirm(fd, size, "b", published["layout"], published["images"])
            confirm(fd, size, "b", published["layout"], published["images"])
            confirmed = read_tables(fd, size)
            assert identity(confirmed) == published["layout"]
            assert layout(confirmed)["vbmeta_b"]["attributes"] & BOOT_FLAGS == CONFIRMED
            selected(loader, disk, confirmed, "b", workspace)

            reverse = workspace / "original-a"
            reverse.mkdir()
            for role in ROLES:
                part = layout(baseline)[f"{role}_a"]
                (reverse / f"{role}.img").write_bytes(read_region(fd, part["start_lba"] * 512, part["size"]))
            reverse_images = {role: reverse / f"{role}.img" for role in ROLES}
            publish(fd, confirmed, "b", reverse_images, loader, workspace, receipt, lambda _: None)
            selected(loader, disk, baseline, "a", workspace)
            print("A → B; exhausted B falls back to A; confirmed B → A")
    finally:
        disk.unlink()


def test_gpt_cut(source, loader, images, workspace, cut_primary):
    disk = workspace / "selector.img"
    size, baseline = copy_installed(source, disk)

    def interrupt(fd, gpt, primary, backup):
        write_gpt_copy(fd, size - len(backup), backup, primary=False)
        if cut_primary:
            # Publish the entry sectors and stop before the primary CRC header.
            write_region(fd, 1024, primary[1024:])
        raise Interrupted

    try:
        with disk.open("r+b", buffering=0) as stream, patch("slots.publish_tables", interrupt):
            try:
                publish(stream.fileno(), baseline, "a", images, loader, workspace, lambda *_: None, lambda _: None)
            except Interrupted:
                expected = "b" if cut_primary else "a"
                selected(loader, disk, baseline, expected, workspace)
                side = "primary entries" if cut_primary else "backup header"
                print(f"cut after {side}: slot {expected.upper()} selected")
            else:
                raise AssertionError("did not simulate the GPT cut")
    finally:
        disk.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("installed_fixture", type=Path)
    parser.add_argument("loader", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    source, loader, candidate = [p.resolve(strict=True) for p in
                                 (args.installed_fixture, args.loader, args.candidate)]
    assert source.is_file() and not source.is_block_device()
    images = {role: candidate / f"{role}_b.img" for role in ROLES}
    with tempfile.TemporaryDirectory(prefix="lapis-slots-", dir=Path.cwd()) as temp:
        workspace = Path(temp)
        for cut in ("validated", "after-boot", "after-init_boot", "before-vbmeta", "after-vbmeta", "before-selector", None):
            test_cut(source, loader, images, workspace, cut)
        for cut_primary in (False, True):
            test_gpt_cut(source, loader, images, workspace, cut_primary)


if __name__ == "__main__":
    main()
