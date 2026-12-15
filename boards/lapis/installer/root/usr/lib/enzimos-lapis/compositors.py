# SPDX-License-Identifier: MIT
"""Board compositor rules shared by the installer and the board runtime packages."""


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def configure(root):
    cursor_rule = '\nhl.config({ cursor = { no_hardware_cursors = 1 } })\n'
    desktop = root / "usr/share/enzimos-desktop/config/hyprland.lua"
    with desktop.open("a") as stream:
        stream.write(cursor_rule)
        stream.write('hl.monitor({ output = "eDP-1", mode = "preferred", position = "auto", '
                     'scale = 1.5, reserved = { top = 36 } })\n')

    greeter = root / "usr/share/enzimos-desktop/greeter/hyprland.lua"
    content = greeter.read_text()
    default_rule = 'hl.monitor({ output = "", mode = "preferred", position = "auto", scale = 1 })'
    kiosk_rule = 'scale = kiosk_scale(monitor.width, monitor.height)'
    require(content.count(default_rule) == 1 and content.count(kiosk_rule) == 1,
            "The installed greeter monitor rules have changed")
    content = content.replace(default_rule, default_rule + '\n'
                              'hl.monitor({ output = "eDP-1", mode = "preferred", '
                              'position = "auto", scale = 1.5 })')
    content = content.replace(kiosk_rule, 'scale = monitor.name == "eDP-1" and 1.5 '
                              'or kiosk_scale(monitor.width, monitor.height)')
    greeter.write_text(content + cursor_rule)
