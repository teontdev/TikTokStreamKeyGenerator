import json
import os
import tempfile
import unittest
from unittest import mock

from Libs import app_paths


class AppPathsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.join(tmp.name, "home")
        self.other = os.path.join(tmp.name, "onedrive")
        os.makedirs(self.home)
        patcher = mock.patch.object(app_paths, "app_home_dir", return_value=self.home)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_pointer(self, text):
        with open(app_paths.data_location_path(), "w", encoding="utf-8") as file:
            file.write(text)

    def test_no_pointer_returns_home(self):
        self.assertEqual(app_paths.user_data_dir(), self.home)

    def test_valid_pointer_returns_configured_dir(self):
        self.write_pointer(json.dumps({"data_dir": self.other}))
        self.assertEqual(app_paths.user_data_dir(), os.path.abspath(self.other))

    def test_broken_or_relative_pointer_returns_home(self):
        for text in ("{not json", json.dumps({"data_dir": "relative/dir"}), json.dumps({"data_dir": ""}),
                     json.dumps([1]), json.dumps({"data_dir": 5})):
            self.write_pointer(text)
            self.assertEqual(app_paths.user_data_dir(), self.home, text)

    def test_logs_dir_ignores_pointer(self):
        self.write_pointer(json.dumps({"data_dir": self.other}))
        self.assertEqual(app_paths.logs_dir(), os.path.join(self.home, "logs"))

    def test_user_data_dir_does_not_create_missing_dir(self):
        self.write_pointer(json.dumps({"data_dir": self.other}))
        app_paths.user_data_dir()
        self.assertEqual(app_paths.data_dir_available(), (False, os.path.abspath(self.other)))
        self.assertFalse(os.path.exists(self.other))

    def test_set_configured_data_dir(self):
        app_paths.set_configured_data_dir(self.other)
        self.assertEqual(app_paths.configured_data_dir(), os.path.abspath(self.other))
        app_paths.set_configured_data_dir(None)
        app_paths.set_configured_data_dir(None)  # missing pointer is fine
        self.assertIsNone(app_paths.configured_data_dir())

    def test_atomic_write_retries_permission_error_then_succeeds(self):
        target = os.path.join(self.home, "sub", "a.json")
        real = os.replace
        calls = []

        def flaky(src, dst):
            calls.append(src)
            if len(calls) == 1:
                raise PermissionError("locked")
            return real(src, dst)

        with mock.patch.object(app_paths.os, "replace", flaky):
            app_paths.atomic_write_json(target, {"a": 1}, delay=0)
        with open(target, encoding="utf-8") as file:
            self.assertEqual(json.load(file), {"a": 1})
        self.assertEqual(len(calls), 2)

    def test_atomic_write_raises_after_retries_and_removes_tmp(self):
        target = os.path.join(self.home, "a.json")
        with mock.patch.object(app_paths.os, "replace", side_effect=PermissionError("locked")) as replace:
            with self.assertRaises(PermissionError):
                app_paths.atomic_write_json(target, {}, retries=2, delay=0)
        self.assertEqual(replace.call_count, 3)
        self.assertEqual(os.listdir(self.home), [])


    def test_atomic_write_removes_tmp_when_data_not_serializable(self):
        with self.assertRaises(TypeError):
            app_paths.atomic_write_json(os.path.join(self.home, "a.json"), {"a": object()})
        self.assertEqual(os.listdir(self.home), [])


if __name__ == "__main__":
    unittest.main()
