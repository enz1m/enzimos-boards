# SPDX-License-Identifier: MIT
"""Bind board overrides to their original desktop inventory."""
import hashlib
import json

MANIFEST = "usr/share/enzimos-desktop/manifest.json"
LAUNCHER = "usr/share/enzimos-desktop/scripts/start-shell-platform"
CONFIG = (LAUNCHER, "usr/share/enzimos-desktop/config/hyprland.lua",
          "usr/share/enzimos-desktop/greeter/hyprland.lua")


def digest(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected regular file: {path}")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def capture(root, paths):
    return {path: digest(root / path) for path in paths}


def refresh(root, before, packages):
    path = root / MANIFEST
    base = digest(path)
    manifest = json.loads(path.read_text())
    rows = {item["path"].lstrip("/"): item for item in manifest["files"]}
    changes = {}
    for name, old in before.items():
        new = digest(root / name)
        if name in rows:
            row = rows[name]
            if row["sha256"] != old:
                raise ValueError(f"Base manifest mismatch: {name}")
            row.update(sha256=new, size=(root / name).stat().st_size)
        if "/shell-plugins/scene-" in name:
            manifest["compositor"]["plugin_sha256"] = new
        if old != new:
            changes[name] = {"before": old, "after": new}
    manifest["board_delta"] = {"base_sha256": base, "packages": packages, "changes": changes}
    path.write_text(json.dumps(manifest, indent=2) + "\n")
