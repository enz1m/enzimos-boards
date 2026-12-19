# SPDX-License-Identifier: MIT
"""Admission of factory and installed Intel Googlebook disks before any destructive operation."""
import hashlib
import json
from pathlib import Path
import re
import struct
import uuid

from lapis.common import require
from slot import read_region, slot_state

HERE = Path(__file__).parent
HELP = "Send googlebook-diagnostics and the refusal reason to hello@enzim.dev."
FINGERPRINT_PACKAGES = ("libfprint-tod-enzimos-1.94.100-1-x86_64.pkg.tar.zst",
                 "enzimos-driver-fpmcu-tod-0.1.0-8-x86_64.pkg.tar.zst")
MODELS = ("moonstone", "ruby")


UNCONFIRMED = "layout not confirmed yet — please send diagnostics"
ROLES = ("boot", "init_boot", "vendor_boot", "vbmeta")


def reference(model, size):
    require(model in ("lapis", *MODELS), "Unknown Googlebook layout")
    path = HERE / "layouts" / f"{model}-{size}.json"
    require(path.is_file(), UNCONFIRMED)
    result = json.loads(path.read_text())
    require(result["model"] == model and result["disk_bytes"] == size and result["evidence"], UNCONFIRMED)
    return result


def check_layout(model, gpt, installed=False):
    profile = reference(model, gpt.disk_bytes)
    expected = profile["partitions"]
    actual = gpt.partitions()
    require(len(actual) == len(expected),
            f"Expected {len(expected)} partitions on {model}, found {len(actual)}")
    labels = {p["name"] for p in actual}
    hidden = {s for s in "ab" if f"factory_pvmfw_{s}" in labels}
    require(installed or not hidden, "Found installed boot labels instead of the factory layout")
    # Older Lapis disks leave one extra sector before the backup GPT. Accept
    # only the observed pair of boundaries, never an offset tolerance.
    variant = profile.get("installed_variant", {})
    if len(hidden) == 2 and variant and all(
            all(part[k] == value for k, value in variant.get(part["name"], {}).items()) for part in actual):
        for row in expected:
            row.update(variant.get(row["name"], {}))
    fields = {"index": "partition number", "name": "label", "type_guid": "partition type",
              "size": "size in bytes", "start_lba": "starting sector"}
    for row, part in zip(expected, actual):
        if row["name"] in {f"pvmfw_{s}" for s in hidden}:
            row["name"] = "factory_" + row["name"]
        for key, value in row.items():
            detail = f"expected {value}, found {part[key]}" if key in ("index", "size", "start_lba") else "does not match"
            require(part[key] == value, f"Partition {row['index']} ({row['name']}) {fields[key]} {detail}")
        require(part["partuuid"] != "00000000-0000-0000-0000-000000000000",
                f"Missing partition GUID for {row['name']}")


def review_boot(fd, gpt, model):
    check_layout(model, gpt, installed=True)
    parts = {p["name"]: p for p in gpt.partitions()}
    return check_slots(fd, parts, model, gpt.disk_bytes)


def installed_slots(parts):
    return {s for s in "ab" if f"factory_pvmfw_{s}" in parts}


def installed_root(fd, parts):
    if not installed_slots(parts):
        return None
    data = read_region(fd, parts["userdata"]["start_lba"] * 512, 4096)
    require(data[:8] == b"LUKS\xba\xbe\x00\x02" and data[24:72].rstrip(b"\0") == b"enzimOS",
            "The installed userdata partition is not an enzimOS encrypted volume")
    try:
        return str(uuid.UUID(data[168:208].rstrip(b"\0").decode("ascii")))
    except ValueError:
        raise RuntimeError("The installed encrypted volume has no valid identifier") from None


def installed_command(model, slot, line, luks):
    words = line.decode("ascii").split()

    def values(prefix):
        return [w[len(prefix):] for w in words if w.startswith(prefix)]

    boards = values("enzimos.googlebook=")
    require(boards == [model] or (model == "lapis" and not boards),
            f"Installed slot {slot.upper()} does not identify this Googlebook")
    require(values("root=") == ["/dev/mapper/enzimos-crypt"] and values("rootfstype=") == ["btrfs"],
            f"Installed slot {slot.upper()} does not use enzimOS encrypted storage")
    markers = values("enzimos.lapis-slot")
    require(len(markers) == 1, "Missing or conflicting enzimOS boot slot markers")
    marker = markers[0]
    if re.fullmatch(f"={slot}:[a-f0-9]{{32}}", marker):
        generation = marker[3:]
        require(values("rootflags=") in ([f"subvol=enzimos-{kind}-{generation}"] for kind in ("lapis", "old-api")),
                "Installed update slot and root generation disagree")
    else:
        require(re.fullmatch(f"-{slot}=[a-f0-9]{{8}}(?:-[a-f0-9]{{4}}){{3}}-[a-f0-9]{{12}}", marker)
                and values("rootflags=") == ["subvol=enzimos-root"], "Unexpected installed boot slot or root")
        require(luks is None or marker[3:] == luks, "The preferred boot slot points to a different encrypted volume")


def inactive(parts):
    states = {s: slot_state(parts[f"vbmeta_{s}"]["attributes"]) for s in "ab"}
    for active, candidate in (("a", "b"), ("b", "a")):
        old, new = states[active], states[candidate]
        if (old["successful"] and old["priority"] > new["priority"]
                and not old["tries"] and not new["tries"]):
            return candidate
    raise RuntimeError("No unambiguous successful fallback and safe inactive slot")


def aligned(size, page):
    return (size + page - 1) // page * page


def command_line(field, required):
    text, separator, tail = field.partition(b"\0")
    return separator and not any(tail) and (not required or text.strip()) and all(32 <= c < 127 for c in text)


def check_header(role, data, *, candidate=False):
    if len(data) < 4096 or len(data) % 4096:
        return False
    if role == "vbmeta":
        auth, aux = struct.unpack_from(">QQ", data, 12)
        return (data[:4] == b"AVB0" and struct.unpack_from(">I", data, 4)[0] == 1
                and auth > 0 and aux > 0 and auth % 64 == aux % 64 == 0
                and 256 + auth + aux <= len(data) and any(data[256:256 + auth])
                and any(data[256 + auth:256 + auth + aux]))
    if data[-64:-60] != b"AVBf":
        return False
    length, offset, metadata = struct.unpack_from(">QQQ", data, len(data) - 52)
    if not (0 < length <= offset and offset % 4096 == 0 and metadata >= 256
            and offset + metadata <= len(data) - 64 and data[offset:offset+4] == b"AVB0"):
        return False
    if role == "vendor_boot":
        version, page = struct.unpack_from("<II", data, 8)
        ramdisk = struct.unpack_from("<I", data, 24)[0]
        header, dtb, _, table, count, entry, config = struct.unpack_from("<IIQIIII", data, 2096)
        if not (data[:8] == b"VNDRBOOT" and version == 4 and page in (2048, 4096)
                and header == 2128 and ramdisk and command_line(data[28:2076], True)
                and 0 < count <= 64 and entry == 108 and table == count * entry):
            return False
        start = aligned(header, page)
        index = start + aligned(ramdisk, page) + aligned(dtb, page)
        if index + aligned(table, page) + aligned(config, page) > length or length % page:
            return False
        used = 0
        for n in range(count):
            size, pos, kind = struct.unpack_from("<III", data, index + n * entry)
            if not (size and pos == used and pos + size <= ramdisk and kind in (1, 2, 3)
                    and any(data[start + pos:start + pos + size])):
                return False
            used += size
        return used == ramdisk
    kernel, ramdisk, _, header = struct.unpack_from("<IIII", data, 8)
    signature = struct.unpack_from("<I", data, 1580)[0]
    end = 4096 + aligned(kernel, 4096) + aligned(ramdisk, 4096) + aligned(signature, 4096)
    if not (data[:8] == b"ANDROID!" and header == 1584 and not any(data[24:40])
            and struct.unpack_from("<I", data, 40)[0] == 4 and length % 4096 == 0
            and end <= length and command_line(data[44:1580], candidate and role == "boot")):
        return False
    if role == "boot":
        return kernel >= 1024 and not ramdisk and data[4610:4614] == b"HdrS"
    return role == "init_boot" and not kernel and ramdisk >= 110 and any(data[4096:4096 + ramdisk])


def bindings(model, key, data, installed=False):
    # Factory identity is pinned. An installed AVB key is generated locally:
    # its signature checks integrity, not origin. Require the exact enzimOS
    # disk, encrypted volume, model, slot and root conventions independently.
    from vendor.avb import avbtool
    require(check_header("vbmeta", data), "Malformed factory vbmeta")
    header = avbtool.AvbVBMetaHeader(data[:256])
    aux = 256 + header.authentication_data_block_size
    start = aux + header.public_key_offset
    if installed:
        require(header.algorithm_type == 1 and header.public_key_size == 520, "Unexpected installed AVB key")
    else:
        require(header.algorithm_type == 2 and header.public_key_size == 1032
                and hashlib.sha256(data[start:start+1032]).hexdigest() == key, "Untrusted factory AVB key")
    require(header.flags == 0 and avbtool.verify_vbmeta_signature(header, data), "Invalid AVB signature")
    start = aux + header.descriptors_offset
    descriptors = avbtool.parse_descriptors(data[start:start + header.descriptors_size])
    result = {}
    for desc in descriptors:
        if isinstance(desc, avbtool.AvbHashDescriptor):
            require(desc.partition_name not in result, "Duplicate AVB binding")
            result[desc.partition_name] = desc
    if installed:
        require(set(result) == set(ROLES[:-1]) and len(descriptors) == len(result),
                "Unexpected installed AVB partitions")
        return result
    for role in (*ROLES[:-1], "pvmfw"):
        fingerprints = [d.value for d in descriptors if isinstance(d, avbtool.AvbPropertyDescriptor)
                        and d.key == f"com.android.build.{role}.fingerprint"]
        require(role in result and len(fingerprints) == 1
                and f"/{model}/{model}:".encode() in fingerprints[0], f"Missing {model} AVB binding for {role}")
    return result


def check_slots(fd, parts, model, size, *, new_luks=None):
    key = reference(model, size)["avb_key_sha256"]
    trial = inactive(parts)
    local = installed_slots(parts)
    require(not local or local - {trial}, "The successful slot has no installed enzimOS boot label")
    luks = installed_root(fd, parts)
    if local and new_luks is not None:
        require(luks == new_luks, "The new encrypted volume changed before boot publication")
    digest = hashlib.sha256()
    for slot in "ab":
        installed = slot in local

        def payload(role):
            part = parts[f"{role}_{slot}"]
            data = read_region(fd, part["start_lba"] * 512, part["size"])
            digest.update(data)
            return data

        try:
            signed = bindings(model, key, payload("vbmeta"), installed)
        except Exception as error:
            kind = "installed enzimOS" if installed else "factory Android"
            raise RuntimeError(f"Slot {slot.upper()} failed {kind} boot signature verification") from error
        for role in (ROLES[:-1] if installed else (*ROLES[:-1], "pvmfw")):
            data = payload(role)
            desc = signed[role]
            require(desc.hash_algorithm in ("sha256", "sha512") and 0 < desc.image_size <= len(data)
                    and hashlib.new(desc.hash_algorithm, desc.salt + data[:desc.image_size]).digest() == desc.digest,
                    f"Corrupt boot image in {role}_{slot}")
            if role != "pvmfw":
                require(check_header(role, data, candidate=installed) and struct.unpack_from(">Q", data, len(data)-52)[0] == desc.image_size,
                        f"Unexpected Android boot image in {role}_{slot}")
            if installed and role == "boot":
                cmdline = data[44:1580].split(b"\0", 1)[0]
                installed_command(model, slot, cmdline, luks if slot != trial and new_luks is None else None)
            if installed and role == "vendor_boot":
                require(data[28:2076].split(b"\0", 1)[0] == cmdline,
                        f"Slot {slot.upper()} boot and vendor command lines disagree")
        if installed:
            payload("factory_pvmfw")
    return digest.hexdigest()
