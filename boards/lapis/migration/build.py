#!/usr/bin/python3
# SPDX-License-Identifier: MIT
"""Repack verified shared runtime archives as the board runtime set.

The board set carries the board’s Shell, Settings and native update executables, the board
compositor defaults and the board runtime capability. Each package keeps its shared
version with a board release suffix, so the board repository can follow every shared
runtime release.
"""
import argparse
import ast
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "installer/root/usr/lib/enzimos-lapis"))
from package_gate import verify_archive
import compositors  # noqa: E402
import receipt  # noqa: E402

DESKTOP = "enzimos-desktop-runtime"
RUST = "enzimos-native-runtime"
POLICY = "enzimos-native-policy"
BACKEND = "enzimos-system-backend"
FILES = {
    DESKTOP: {
        "enzimos-shell": "usr/lib/enzimos-desktop/bin/enzimos-shell",
        "enzimos-settings": "usr/lib/enzimos-desktop/bin/enzimos-settings",
    },
    RUST: {
        "enzimos-system-backend": "usr/lib/enzimos-backend/enzimos-system-backend",
        **{name: f"usr/lib/enzimos-native/{name}" for name in
           ("enzimos-policy", "enzimos-live-gate", "enzimos-rolling-transaction",
            "enzimos-media-rescue-init", "enzimos-recovery-run-init")},
        "enzimos-backup-worker": "usr/lib/enzimos-backend/enzimos-backup-worker",
    },
    POLICY: {},
    BACKEND: {},
}
ARCH = {DESKTOP: "x86_64", RUST: "x86_64", POLICY: "any", BACKEND: "any"}
CAPABILITY = "enzimos-lapis-runtime-abi=1"
# In every program that reads the installed data folders.
FOLDERS = b"data subvolume mount point"


def run(*cmd, **kwargs):
    return subprocess.run(cmd, check=True, **kwargs)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def pkginfo(archive):
    return run("bsdtar", "-xOf", str(archive), ".PKGINFO", capture_output=True, text=True).stdout


def version_of(archive):
    rows = [line.removeprefix("pkgver = ") for line in pkginfo(archive).splitlines()
            if line.startswith("pkgver = ")]
    if len(rows) != 1:
        raise ValueError(f"{archive.name} has no single version")
    return rows[0]


def source_archive(base, package):
    found = sorted(base.glob(f"{package}-[0-9]*-{ARCH[package]}.pkg.tar.zst"))
    if len(found) != 1:
        raise ValueError(f"Expected one shared archive for {package} in {base}")
    return found[0]


def rewrite(body, package, old, versions):
    out = []
    for line in body.splitlines():
        key, _, value = line.partition(" = ")
        if key == "pkgver":
            if value != old:
                raise ValueError(f"{package} has an unexpected version")
            line = f"pkgver = {versions[package][1]}"
        elif key == "depend":
            for dependency, (shared, board) in (("enzimos-native-runtime", versions[RUST]),
                                                ("enzimos-native-policy", versions[POLICY])):
                if value == f"{dependency}={shared}":
                    line = f"depend = {dependency}={board}"
        out.append(line)
    out.append(f"provides = {CAPABILITY}")
    if package == POLICY:
        out.append(f"depend = {DESKTOP}={versions[DESKTOP][1]}")
    return "\n".join(out) + "\n"


def installed_folders():
    """The data folders that the board installer sets up."""
    source = (HERE.parent / "installer/root/usr/lib/enzimos-lapis/install.py").read_text()
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == "DATA_SUBVOLUMES":
            return list(ast.literal_eval(node.value).values())
    raise ValueError("The board installer has no data folder list")


def check_folders(tree, replaced):
    """Programs that read the installed data folders must all come from the board source
    and know every folder that the board installer sets up."""
    for path in sorted(tree.rglob("*")):
        if path.is_file() and not path.is_symlink() and FOLDERS in path.read_bytes() \
                and str(path.relative_to(tree)) not in replaced:
            raise ValueError(f"{path.name} is not a board program but reads the data folders")
    policy = (tree / FILES[RUST]["enzimos-policy"]).read_bytes()
    for folder in installed_folders():
        if folder.encode() not in policy:
            raise ValueError(f"The board programs do not know the data folder {folder}")


def build(archive, out, package, versions, binaries):
    old, new = versions[package]
    candidate = out / f"{package}-{new}-{ARCH[package]}.pkg.tar.zst"
    if candidate.exists():
        raise FileExistsError(candidate)
    with tempfile.TemporaryDirectory(dir=out) as name:
        tree = Path(name)
        run("bsdtar", "-xpf", str(archive), "-C", str(tree))
        for filename in (".MTREE", ".BUILDINFO"):
            (tree / filename).unlink(missing_ok=True)
        info = tree / ".PKGINFO"
        info.write_text(rewrite(info.read_text(), package, old, versions))
        if package == DESKTOP:
            before = receipt.capture(tree, [*receipt.CONFIG, *FILES[package].values()])
        for binary, path in FILES[package].items():
            target = tree / path
            if not target.is_file() or target.is_symlink():
                raise ValueError(f"Missing packaged executable: {path}")
            replacement = binaries / binary
            with replacement.open("rb") as stream:
                if stream.read(4) != b"\x7fELF":
                    raise ValueError(f"Invalid staged executable: {binary}")
            mode = target.stat().st_mode & 0o7777
            shutil.copyfile(replacement, target)
            target.chmod(mode)
        if package == RUST:
            check_folders(tree, FILES[package].values())
        if package == DESKTOP:
            compositors.configure(tree)
            spec = importlib.util.spec_from_file_location(
                "launcher_policy", HERE.parent / "installer/root/usr/lib/enzimos-lapis/desktop-launcher-policy.py")
            policy = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(policy)
            policy.configure(tree)
            receipt.refresh(tree, before, {name: pair[1] for name, pair in versions.items()})
            # The generic autostart entry must not race the managed input method.
            mask = tree / "usr/lib/systemd/user/app-org.fcitx.Fcitx5@autostart.service"
            mask.parent.mkdir(parents=True, exist_ok=True)
            mask.symlink_to("/dev/null")
        entries = sorted(item.name for item in tree.iterdir())
        owner = ["--uid", "0", "--gid", "0", "--uname", "root", "--gname", "root", "--no-xattrs"]
        with (tree / ".MTREE").open("wb") as stream:
            run("bsdtar", "-czf", "-", "--format=mtree",
                "--options=!all,use-set,type,uid,gid,mode,time,size,sha256,link", *owner, "--", *entries, cwd=tree, stdout=stream)
        run("bsdtar", "--zstd", "-cf", str(candidate), *owner, "--", ".MTREE", *entries, cwd=tree)
    verify_archive(candidate, package, new)
    return candidate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True, help="verified shared runtime archives")
    parser.add_argument("--binaries", type=Path, required=True, help="board executables")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--release", type=int, default=1, help="board release suffix")
    args = parser.parse_args()
    if args.release < 1:
        parser.error("the board release starts at 1")
    base, binaries, out = (path.absolute() for path in (args.base, args.binaries, args.output))
    out.mkdir(mode=0o755, parents=True, exist_ok=True)
    sources = {package: source_archive(base, package) for package in FILES}
    versions = {package: (version_of(archive), f"{version_of(archive)}.{args.release}")
                for package, archive in sources.items()}
    packages = {}
    for package, archive in sources.items():
        candidate = build(archive, out, package, versions, binaries)
        packages[package] = {"version": versions[package][1], "archive": candidate.name,
                             "sha256": sha(candidate),
                             "source": {"archive": archive.name, "sha256": sha(archive)}}
    executables = {name: sha(binaries / name) for files in FILES.values() for name in files}
    plan = {"schema": 2, "packages": packages, "executables": executables}
    (out / "plan.json").write_text(json.dumps(plan, sort_keys=True, indent=2) + "\n")
    print(json.dumps(plan, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
