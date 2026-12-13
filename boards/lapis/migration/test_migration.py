# SPDX-License-Identifier: MIT
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import admission
import build
from admission import PACKAGES, review_versions


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.review = {"packages": [
            {"name": name, "version": "2-1.1", "repo": "enzimos-lapis"} for name in PACKAGES
        ] + [{"name": "linux", "version": "7-1", "repo": "core"}]}

    def test_requires_the_complete_board_set(self):
        self.assertEqual(set(review_versions(self.review)), PACKAGES)
        self.review["packages"].pop(0)
        with self.assertRaisesRegex(ValueError, "all members"):
            review_versions(self.review)

    def test_refuses_a_shared_runtime_package(self):
        self.review["packages"][0]["repo"] = "enzimos-os"
        with self.assertRaisesRegex(ValueError, "board repository"):
            review_versions(self.review)

    def test_refuses_an_archive_without_the_board_capability(self):
        with TemporaryDirectory() as work:
            cache = Path(work)
            for name in PACKAGES:
                (cache / f"{name}-2-1.1-any.pkg.tar.zst").touch()
            info = "pkgver = 2-1.1\nprovides = enzimos-lapis-runtime-abi=1\n"
            with (patch.object(admission, "board", return_value=True),
                  patch.object(admission, "stage"),
                  patch.object(admission, "json_file", return_value=self.review),
                  patch.object(admission, "CACHE", cache),
                  patch.object(admission.subprocess, "check_output", return_value=info)):
                admission.admit()
            with (patch.object(admission, "board", return_value=True),
                  patch.object(admission, "stage"),
                  patch.object(admission, "json_file", return_value=self.review),
                  patch.object(admission, "CACHE", cache),
                  patch.object(admission.subprocess, "check_output", return_value="pkgver = 2-1\n")):
                with self.assertRaisesRegex(ValueError, "capability"):
                    admission.admit()

    def test_other_boards_are_untouched(self):
        with (patch.object(admission, "board", return_value=False),
              patch.object(admission, "stage") as stage):
            admission.admit()
        stage.assert_not_called()


class BuildTests(unittest.TestCase):
    versions = {
        build.DESKTOP: ("0.1.0-60", "0.1.0-60.1"),
        build.RUST: ("0.2.1-59", "0.2.1-59.1"),
        build.POLICY: ("0.1.0-227", "0.1.0-227.1"),
        build.BACKEND: ("0.1.0-227", "0.1.0-227.1"),
    }

    def test_backend_follows_the_board_set(self):
        body = ("pkgname = enzimos-system-backend\npkgver = 0.1.0-227\n"
                "provides = enzimos-backend-prototype=0.1.0-227\n"
                "depend = enzimos-native-policy=0.1.0-227\ndepend = enzimos-rust-packages=0.2.1-59\n"
                "depend = polkit\n")
        lines = build.rewrite(body, build.BACKEND, "0.1.0-227", self.versions).splitlines()
        self.assertIn("pkgver = 0.1.0-227.1", lines)
        self.assertIn("provides = enzimos-backend-prototype=0.1.0-227.1", lines)
        self.assertIn("depend = enzimos-native-policy=0.1.0-227.1", lines)
        self.assertIn("depend = enzimos-rust-packages=0.2.1-59.1", lines)
        self.assertIn("depend = polkit", lines)
        self.assertIn("provides = enzimos-lapis-runtime-abi=1", lines)

    def test_policy_requires_the_board_desktop(self):
        body = ("pkgver = 0.1.0-227\nprovides = enzimos-native-policy=0.1.0-227\n"
                "depend = enzimos-rust-packages=0.2.1-59\n")
        lines = build.rewrite(body, build.POLICY, "0.1.0-227", self.versions).splitlines()
        self.assertIn("depend = enzimos-rust-packages=0.2.1-59.1", lines)
        self.assertIn("depend = enzimos-desktop-runtime-v2=0.1.0-60.1", lines)

    def test_refuses_an_unexpected_source(self):
        with self.assertRaisesRegex(ValueError, "unexpected version"):
            build.rewrite("pkgver = 0.1.0-59\n", build.DESKTOP, "0.1.0-60", self.versions)
        with self.assertRaisesRegex(ValueError, "provides"):
            build.rewrite("pkgver = 0.1.0-60\nprovides = enzui-desktop=0.1.0-59\n",
                          build.DESKTOP, "0.1.0-60", self.versions)


if __name__ == "__main__":
    unittest.main()
