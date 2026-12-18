# SPDX-License-Identifier: MIT
"""Gate board services on every boot, including the first one-shot trial."""
import json
from pathlib import Path
import subprocess

from lapis.common import output, require


def verify(runtime, control, tokens):
    model = (runtime / "installed-board").read_text().strip()
    require(model in ("lapis", "moonstone", "ruby")
            and [t for t in tokens if t.startswith("enzimos.googlebook=")] == [f"enzimos.googlebook={model}"]
            and output(["/usr/bin/bash", runtime / "detect.sh"]) == model,
            "Missing or inconsistent Googlebook identity")
    if not (control / "confirmed").is_file():
        trial = json.loads((control / "trial.json").read_text())
        require(trial["model"] == model and trial["slot"] in ("a", "b")
                and [t for t in tokens if t.startswith("enzimos.lapis-slot-")] ==
                [f"enzimos.lapis-slot-{trial['slot']}={trial['luks']}"], "Wrong trial identity")
    return model


if __name__ == "__main__":
    root = Path(__file__).parent
    verify(root, Path("/var/lib/enzimos-control/lapis"), Path("/proc/cmdline").read_text().split())
    if (root / "modules.conf").is_file():
        subprocess.run(["/usr/lib/systemd/systemd-modules-load", root / "modules.conf"], check=False)
