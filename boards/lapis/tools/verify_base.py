#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Read the pinned ISO back through SquashFS with ownership and capabilities."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from build_live import ISO_HASH, update_runtime
from image_integrity import verify_root
import receipt


def main(iso, destination):
    if receipt.digest(iso) != ISO_HASH:
        raise ValueError("Unexpected base ISO")
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        work = Path(directory)
        subprocess.run(["bsdtar", "-xf", iso, "-C", work, "enzimos/live.sfs"], check=True)
        root = work / "root"
        subprocess.run(["unsquashfs", "-strict-errors", "-no-progress", "-processors", "4",
                        "-d", root, work / "enzimos/live.sfs"], check=True)
        count = verify_root(root)
        paths = update_runtime.targets(root)
        report = {"iso": ISO_HASH, "files": count, "paths": paths,
                  "before": receipt.capture(root, [*receipt.CONFIG, *paths.values(), receipt.MANIFEST])}
        with destination.open("x") as stream:
            json.dump(report, stream, sort_keys=True, indent=2)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
