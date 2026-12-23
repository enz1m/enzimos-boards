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

from install import answers, mark_storage_write_started, require_fresh_attempt


ANSWERS = dict(PARTITION_MODE="googlebook-whole", PARTITION_PLAN="", DISK="/dev/nvme0n1", DISK_SEQUENCE="7",
               ERASE_CONFIRM="yes", HOSTNAME="fixture", USER="fixture", FULLNAME="Fixture User",
               ENCRYPT="yes", VERIFY_MEDIA="yes", TIMEZONE="UTC", LOCALE="en_US.UTF-8",
               KEYMAP="us", XKB_LAYOUT="us", FINISH="reboot", PASSWORD="account password",
               PASSPHRASE="disk passphrase", RECOVERY_KEY="ABCD-EFGH-JKMN-PQRS-TUWX-3467")


def parse(values):
    payload = "".join(f"ENZIMOS_{key}={value}\n" for key, value in values.items())
    with patch("sys.stdin", SimpleNamespace(buffer=BytesIO(payload.encode()))):
        return answers()


class InstallAnswers(unittest.TestCase):

    def test_old_userdata_only_consent_is_invalid(self):
        with self.assertRaisesRegex(RuntimeError, "ENZIMOS_PARTITION_MODE"):
            parse(ANSWERS | {"PARTITION_MODE": "lapis"})

    def test_the_recovery_key_is_kept_exactly_as_shown(self):
        self.assertEqual(parse(ANSWERS)["RECOVERY_KEY"], ANSWERS["RECOVERY_KEY"])
        for key in ("", "ABCD-EFGH", ANSWERS["RECOVERY_KEY"].lower()):
            with self.assertRaisesRegex(RuntimeError, "^Invalid ENZIMOS_RECOVERY_KEY$"):
                parse(ANSWERS | {"RECOVERY_KEY": key})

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
