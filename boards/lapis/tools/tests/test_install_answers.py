# SPDX-License-Identifier: MIT
from contextlib import redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] /
                       "installer/root/usr/lib/enzimos-lapis"))

from install import answers, keyboard_config, mark_storage_write_started, multilib_text, require_fresh_attempt


ANSWERS = dict(PARTITION_MODE="googlebook-whole", PARTITION_PLAN="", DISK="/dev/nvme0n1", DISK_SEQUENCE="7",
               ERASE_CONFIRM="yes", HOSTNAME="fixture", USER="fixture", FULLNAME="Fixture User",
               ENCRYPT="yes", VERIFY_MEDIA="yes", TIMEZONE="UTC", LOCALE="en_US.UTF-8",
               KEYMAP="us", XKB_LAYOUT="us", FINISH="reboot", PASSWORD="account password",
               PASSPHRASE="disk passphrase")


def parse(values):
    payload = "".join(f"ENZIMOS_{key}={value}\n" for key, value in values.items())
    with patch("sys.stdin", SimpleNamespace(buffer=BytesIO(payload.encode()))):
        return answers()


class InstallAnswers(unittest.TestCase):
    def test_keyboard_groups(self):
        entry = parse(ANSWERS | {"XKB_LAYOUT": "us,ru(phonetic_YAZHERTY)"})["XKB_LAYOUT"]
        config = keyboard_config(entry)
        self.assertIn('"XkbModel" "chromebook"', config)
        self.assertIn('"XkbVariant" ",phonetic_YAZHERTY"', config)
        self.assertIn('"XkbOptions" "grp:alt_shift_toggle"', config)
        self.assertNotIn("XkbOptions", keyboard_config("hu"))
        self.assertNotIn("XkbOptions", keyboard_config("ru(cv_latin)"))
        with self.assertRaises(RuntimeError):
            parse(ANSWERS | {"XKB_LAYOUT": "us,ru(bad/name)"})

    def test_media_verification_accepts_both_answers(self):
        for value in ("yes", "no"):
            with self.subTest(value=value):
                self.assertEqual(parse(ANSWERS | {"VERIFY_MEDIA": value})["VERIFY_MEDIA"], value)

    def test_validation_identifies_the_failed_answer(self):
        for key in ("PARTITION_MODE", "PARTITION_PLAN", "DISK", "DISK_SEQUENCE", "ERASE_CONFIRM",
                    "ENCRYPT", "VERIFY_MEDIA", "FINISH"):
            with self.subTest(key=key), self.assertRaisesRegex(RuntimeError, f"ENZIMOS_{key}"):
                parse(ANSWERS | {key: "invalid"})

    def test_old_userdata_only_consent_is_invalid(self):
        with self.assertRaisesRegex(RuntimeError, "ENZIMOS_PARTITION_MODE"):
            parse(ANSWERS | {"PARTITION_MODE": "lapis"})

    def test_password_refusal_omits_the_secret(self):
        secret = "private" * 100
        with self.assertRaisesRegex(RuntimeError, "^Invalid ENZIMOS_PASSWORD length$"):
            parse(ANSWERS | {"PASSWORD": secret})

    def test_storage_write_state_is_retained_and_refuses_a_second_attempt(self):
        with TemporaryDirectory() as state, patch("install.STATE", Path(state)):
            with redirect_stdout(StringIO()) as output:
                require_fresh_attempt()
            self.assertEqual(output.getvalue(), "")
            with redirect_stdout(StringIO()) as output:
                mark_storage_write_started()
            self.assertEqual(output.getvalue(), "ENZIMOS_INSTALL_STORAGE_STATE write-started\n")
            with redirect_stdout(StringIO()) as output, self.assertRaises(RuntimeError):
                require_fresh_attempt()
            self.assertEqual(output.getvalue(), "ENZIMOS_INSTALL_STORAGE_STATE write-started\n")


class Multilib(unittest.TestCase):
    STOCK = "[options]\n\n[core]\nInclude = /etc/pacman.d/mirrorlist\n\n#[multilib-testing]\n#Include = /etc/pacman.d/mirrorlist\n\n#[multilib]\n#Include = /etc/pacman.d/mirrorlist\n"

    def test_enables_the_commented_repository(self):
        enabled = multilib_text(self.STOCK)
        self.assertIn("\n[multilib]\nInclude = /etc/pacman.d/mirrorlist\n", enabled)
        self.assertIn("#[multilib-testing]", enabled)
        self.assertEqual(multilib_text(enabled), enabled)

    def test_refuses_an_unknown_configuration(self):
        for config in ("[options]\n", self.STOCK + "#[multilib]\n"):
            with self.subTest(config=config), self.assertRaises(RuntimeError):
                multilib_text(config)
