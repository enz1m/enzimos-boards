# SPDX-License-Identifier: MIT
"""Validate the exact signed package set and select private paths for installation."""
import gzip
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import tarfile

PACKAGES = {"enzimos-desktop-runtime": "x86_64", "enzimos-native-runtime": "x86_64",
            "enzimos-native-policy": "any", "enzimos-system-backend": "any"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def mtree(data):
    defaults = {}
    files = {}
    for line in gzip.decompress(data).splitlines():
        if not line or line.startswith(b"#"):
            continue
        name, *fields = line.split()
        attrs = dict(item.split(b"=", 1) for item in fields if b"=" in item)
        if name == b"/set":
            defaults.update(attrs)
            continue
        path = re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m[1], 8)]), name).decode()
        path = path.removeprefix("./")
        require(path not in files, f"Duplicate inventory entry: {path}")
        files[path] = defaults | attrs
    return files


def verify_archive(archive, package, version, selected=None):
    selected = selected or {}
    seen = set()
    elf = set()
    wrappers = {}
    inventory = None
    scenes = {}
    plugin = None
    with subprocess.Popen(["zstd", "-dc", "--", archive], stdout=subprocess.PIPE) as proc:
        with tarfile.open(fileobj=proc.stdout, mode="r|", bufsize=1024 * 1024) as tar:
            for item in tar:
                name = item.name.removeprefix("./")
                require(name not in seen and not name.startswith("/") and ".." not in name.split("/"),
                        f"Invalid or duplicate member: {name}")
                seen.add(name)
                require(item.uid == item.gid == 0, f"Non-root archive owner: {name}")
                if name == ".MTREE":
                    inventory = mtree(tar.extractfile(item).read())
                    continue
                require(inventory is not None and name in inventory, f"Unrecorded member: {name}")
                attrs = inventory.pop(name)
                require(int(attrs[b"uid"]) == int(attrs[b"gid"]) == 0, f"Non-root inventory: {name}")
                kind = attrs[b"type"]
                if name == "usr/lib/enzimos-desktop/compositor/shell-plugins/enzui-pointer-events.so":
                    plugin = item.linkname
                if item.isdir() and kind == b"dir":
                    continue
                if item.issym() and kind == b"link":
                    require(item.linkname.encode() == attrs[b"link"], f"Wrong link: {name}")
                    continue
                require(item.isfile() and kind == b"file", f"Unexpected member type: {name}")
                stream = tar.extractfile(item)
                data = stream.read()
                require(hashlib.sha256(data).hexdigest().encode() == attrs[b"sha256digest"],
                        f"Digest mismatch: {name}")
                if name == ".PKGINFO":
                    lines = data.decode().splitlines()
                    for field, value in (("pkgname", package), ("pkgver", version), ("arch", PACKAGES[package])):
                        require([line for line in lines if line.startswith(field + " = ")]
                                == [f"{field} = {value}"], f"Incorrect {field} in {archive}")
                    require("provides = enzimos-lapis-runtime-abi=1" in lines,
                            f"Missing board runtime capability in {archive}")
                if data.startswith(b"#!/bin/sh\nLD_LIBRARY_PATH="):
                    match = re.search(rb' exec (/usr/lib/[^ ]+) "\$@"\n', data)
                    require(match, f"Malformed wrapper: {name}")
                    wrappers[name] = match[1].decode().lstrip("/")
                if data.startswith(b"\x7fELF") and item.mode & 0o111:
                    elf.add(name)
                if (selected and re.fullmatch(r"usr/lib/enzimos-desktop/compositor/shell-plugins/scene-[a-f0-9]+[.]so", name)
                        and name not in selected):
                    scenes[name.rsplit("/", 1)[1]] = data
                if name in selected:
                    producer = ("enzimos-desktop-runtime" if name.startswith("usr/lib/enzimos-desktop/")
                                else "enzimos-native-runtime")
                    require(package == producer, f"Wrong producer for {name}")
                    require(name in elf, f"Expected executable ELF: {name}")
                    with selected[name].open("xb") as target:
                        target.write(data)
        proc.stdout.read()
        require(proc.wait() == 0, f"Cannot decompress {archive}")
    require(inventory == {} and ".PKGINFO" in seen, f"Incomplete archive: {archive}")
    for wrapper, target in wrappers.items():
        require(wrapper != target and target in elf, f"Invalid wrapper: {wrapper} -> {target}")
    if package == "enzimos-desktop-runtime":
        require("usr/bin/enzimos-settings" in wrappers, "Missing Settings wrapper")
        if selected:
            require(plugin in scenes and scenes[plugin].startswith(b"\x7fELF"), "Missing scene provider")
            with selected["scene"].open("xb") as target:
                target.write(scenes[plugin])
    return seen


def extract(directory, keyring, destination, binaries):
    db = directory / "enzimos-lapis.db"
    def verify(path):
        subprocess.run(["gpgv", "--keyring", keyring.resolve(), str(path) + ".sig", path], check=True)

    verify(db)
    destination.mkdir(mode=0o700)
    archive_dir = destination / "packages"
    archive_dir.mkdir(mode=0o700)
    packages = {}
    with tarfile.open(db) as database:
        for entry in database:
            if not entry.name.endswith("/desc"):
                continue
            lines = database.extractfile(entry).read().decode().splitlines()
            name, version, filename, digest = [lines[lines.index("%" + key + "%") + 1]
                                               for key in ("NAME", "VERSION", "FILENAME", "SHA256SUM")]
            require(name in PACKAGES and name not in packages, f"Unexpected package: {name}")
            require(filename == f"{name}-{version}-{PACKAGES[name]}.pkg.tar.zst"
                    and "/" not in filename, f"Incorrect archive name: {filename}")
            path = directory / filename
            verify(path)
            with path.open("rb") as source:
                require(hashlib.file_digest(source, "sha256").hexdigest() == digest, filename)
            selected = {relative: destination / binary for binary, relative in binaries.items()}
            selected["scene"] = destination / "scene"
            verify_archive(path, name, version, selected)
            shutil.copyfile(path, archive_dir / filename)
            shutil.copyfile(path.with_name(filename + ".sig"), archive_dir / (filename + ".sig"))
            packages[name] = {"version": version, "sha256": digest}
    require(packages.keys() == PACKAGES.keys(), "Incomplete board repository")
    require({p.name for p in destination.iterdir() if p.is_file()} == set(binaries) | {"scene"},
            "Missing runtime executables")
    require(len({p["version"].rsplit(".", 1)[-1] for p in packages.values()}) == 1,
            "Mixed board release suffixes")
    return packages
