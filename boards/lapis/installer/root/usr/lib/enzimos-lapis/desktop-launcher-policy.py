#!/usr/bin/python3
# SPDX-License-Identifier: MIT
"""Apply the board's display policy to the installed desktop launcher."""
import os
from pathlib import Path
import stat
import sys
import tempfile


LAUNCHER = "usr/share/enzimos-desktop/scripts/start-shell-platform"
ENVIRONMENT = "    clean = {key: os.environ[key] for key in SESSION_ENVIRONMENT if key in os.environ}\n"
LEGACY = '    clean.update(AQ_NO_MODIFIERS="1", AQ_NO_ATOMIC="1")\n'
POLICY = '    clean.update(AQ_NO_MODIFIERS="1", AQ_NO_ATOMIC="1", ENZUI_SLEEP_KEEP_INTERNAL_SCANOUT="1")\n'


def configure(root):
    launcher = root / LAUNCHER
    mode = launcher.lstat().st_mode
    if not stat.S_ISREG(mode):
        raise ValueError(f"Expected a regular launcher at {launcher}")
    source = launcher.read_text()
    if source.count(ENVIRONMENT) != 1:
        raise ValueError("The installed compositor launcher has changed")
    if ENVIRONMENT + POLICY in source:
        return
    anchor = ENVIRONMENT + LEGACY if ENVIRONMENT + LEGACY in source else ENVIRONMENT
    updated = source.replace(anchor, ENVIRONMENT + POLICY, 1)
    with tempfile.NamedTemporaryFile(mode="w", dir=launcher.parent, delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(updated)
            out.close()
            os.chmod(temp, stat.S_IMODE(mode))
            temp.replace(launcher)
        finally:
            temp.unlink(missing_ok=True)


if __name__ == "__main__":
    configure(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/"))
