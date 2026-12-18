#!/usr/bin/sh
# SPDX-License-Identifier: MIT
# Leave the graphical agent in charge only while its daemon answers.
while /usr/bin/plymouth --ping >/dev/null 2>&1; do
    sleep 1
done
# tty0 follows the active VT. VT1 is reserved for the graphical handoff.
chvt 2
# A killed renderer can leave the console blank until keyboard input.
TERM=linux setterm --blank poke </dev/tty2 >/dev/tty2
exec /usr/bin/systemd-tty-ask-password-agent --watch --console
