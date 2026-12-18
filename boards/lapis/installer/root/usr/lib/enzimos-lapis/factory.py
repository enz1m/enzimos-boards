# SPDX-License-Identifier: MIT
"""Admission of unmodified Intel Googlebook disks before any destructive operation."""
import hashlib
import json
from pathlib import Path
import struct

from lapis.common import require
from slot import read_region, slot_state

HERE = Path(__file__).parent
HELP = "Send googlebook-diagnostics and the refusal reason to hello@enzim.dev."
RUBY_PACKAGES = ("libfprint-tod-enzimos-1.94.100-1-x86_64.pkg.tar.zst",
                 "enzimos-driver-fpmcu-tod-0.1.0-6-x86_64.pkg.tar.zst")
MODELS = ("moonstone", "ruby")


def check_layout(model, gpt, installed=False):
    require(model in MODELS, "Unknown Googlebook layout")
    profile = json.loads((HERE / f"{model}.json").read_text())
    reference = json.loads((HERE / "lapis-512gb.json").read_text())
    require(gpt.disk_bytes in profile["disk_bytes"], f"Unsupported {model} NVMe capacity")
    require(profile["model"] == model, "Googlebook profile mismatch")
    expected = reference["partitions"]
    # Only userdata expands. The final recovery partition ends immediately
    # before the 32 backup GPT sectors and their header on either capacity.
    delta = gpt.disk_bytes - reference["disk_bytes"]
    for row in expected:
        if row["name"] == "userdata":
            row["size"] += delta
        elif row["name"] == "ota_recovery_b":
            row["start_lba"] += delta // 512
        elif installed and row["name"] in ("pvmfw_a", "pvmfw_b"):
            row["name"] = "factory_" + row["name"]
    actual = gpt.partitions()
    require(len(actual) == len(expected), f"Unexpected {model} partition count")
    for row, part in zip(expected, actual):
        for key, value in row.items():
            require(part[key] == value, f"{model} partition {row['index']} ({row['name']}): wrong {key}")
        require(part["partuuid"] != "00000000-0000-0000-0000-000000000000",
                f"Missing partition GUID for {row['name']}")


def check_header(role, data):
    if role == "vbmeta":
        auth, aux = struct.unpack_from(">QQ", data, 12)
        return (data[:4] == b"AVB0" and struct.unpack_from(">I", data, 4)[0] == 1
                and auth > 0 and aux > 0 and auth % 64 == aux % 64 == 0
                and 256 + auth + aux <= len(data))
    if role == "vendor_boot":
        version, page = struct.unpack_from("<II", data, 8)
        ramdisk = struct.unpack_from("<I", data, 24)[0]
        return (data[:8] == b"VNDRBOOT" and version == 4 and page == 4096
                and struct.unpack_from("<I", data, 2096)[0] == 2128
                and 4096 + ramdisk <= len(data))
    kernel, ramdisk, _, header = struct.unpack_from("<IIII", data, 8)
    return (data[:8] == b"ANDROID!" and header == 1584
            and struct.unpack_from("<I", data, 40)[0] == 4
            and (kernel > 0 if role == "boot" else kernel == 0 and ramdisk > 0)
            and 4096 + ((kernel + 4095) & ~4095) + ramdisk <= len(data))


def check_slots(fd, parts):
    digest = hashlib.sha256()
    confirmed = False
    for slot in ("a", "b"):
        state = slot_state(parts[f"vbmeta_{slot}"]["attributes"])
        confirmed |= bool(state["priority"] and state["successful"])
        for role in ("boot", "init_boot", "vendor_boot", "vbmeta"):
            name = f"{role}_{slot}"
            part = parts[name]
            data = read_region(fd, part["start_lba"] * 512, part["size"])
            require(check_header(role, data), f"Unexpected Android boot image in {name}")
            digest.update(data)
    require(confirmed, "No confirmed factory boot slot")
    return digest.hexdigest()
