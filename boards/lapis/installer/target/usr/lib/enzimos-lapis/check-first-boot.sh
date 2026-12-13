#!/bin/bash
# SPDX-License-Identifier: MIT
set -u
if [[ ${1:-} == --speaker ]]; then
    exec speaker-test -D default -c 2 -t wav -l 1
fi
echo 'Storage and display'
findmnt /
uname -r
systemctl --no-pager status enzimos-lapis-graphics.service
echo 'Audio devices and amplifier firmware'
aplay -l
wpctl status
journalctl -kb --no-pager | grep -Ei 'cs35l56|cs42l43|snd_sof|sof-audio' || :
echo 'Suspend mode and recent transitions'
sleep_status=0
/usr/lib/systemd/system-sleep/enzimos-lapis boot || sleep_status=$?
journalctl -kb --no-pager -g 'PM: suspend|Low-power S0|s2idle' || :
find /sys/kernel/debug/pmc_core -maxdepth 1 -name '*residency*' -print -exec cat {} \; 2>/dev/null || :
exit "$sleep_status"
