import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import updater as u


def example_files():
    files = {name: b"example = 2\n" for name in u.REQUIRED}
    files["version.txt"] = b"1.10.0\n"
    return files


def package(files):
    buf = io.BytesIO()
    with ZipFile(buf, "w") as archive:
        for name, data in files.items():
            archive.writestr("app/" + name, data)
    blob = buf.getvalue()
    return u.Release("1.10.0", hashlib.sha256(blob).hexdigest(), len(blob)), blob


class UpdateTests(unittest.TestCase):
    def test_latest_release(self):
        release, data = package(example_files())
        info = {"tag_name": "v1.10.0", "assets": [
            {"name": u.ASSET, "digest": "sha256:" + release.digest, "size": len(data),
             "state": "uploaded"}]}
        with patch.object(u, "fetch", return_value=json.dumps(info)):
            self.assertEqual(u.latest("1.9.0"), release)
            self.assertIsNone(u.latest("1.10.0"))
            self.assertIsNone(u.latest("2.0.0"))
        with patch.object(u, "fetch", return_value=json.dumps(dict(info, prerelease=True))):
            self.assertIsNone(u.latest("1.9.0"))
        info["assets"][0].pop("digest")
        with patch.object(u, "fetch", return_value=json.dumps(info)):
            with self.assertRaises(ValueError):
                u.latest("1.9.0")

    def test_checksum_and_contents(self):
        files = example_files()
        release, data = package(files)
        with patch.object(u, "fetch", return_value=data):
            self.assertEqual(u.download(release), files)
        with patch.object(u, "fetch", return_value=data[:-1] + b"!"):
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                u.download(release)

    def test_unsafe_or_invalid_package(self):
        for key, data in [("../x.py", b""), ("sub/x.py", b""), ("settings.json", b"{}"),
                          ("..\\bad.py", b""), ("version.txt", b"1.10.1"), ("a.py", b"if")]:
            files = example_files()
            files[key] = data
            rel, blob = package(files)
            with self.subTest(key=key), patch.object(u, "fetch", return_value=blob):
                with self.assertRaises((ValueError, SyntaxError)):
                    u.download(rel)
        with self.assertRaises(ValueError):
            u.validate({}, "1.0.0")

    def make_app(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = Path(tmp.name) / "app"
        app.mkdir()
        (app / "version.txt").write_text("1.9.0")
        (app / "settings.json").write_text("personal")
        (app / "checkpoints.py").write_text("old")
        return app

    def test_update_and_backup(self):
        app = self.make_app()
        backup = u.install(example_files(), "1.10.0", app)
        self.assertEqual((backup / "checkpoints.py").read_text(), "old")
        self.assertEqual((app / "version.txt").read_text().strip(), "1.10.0")
        self.assertEqual((app / "settings.json").read_text(), "personal")
        with self.assertRaises(ValueError):
            u.install(example_files(), "1.10.0", app)

    def test_mid_install_error_restores_all_files(self):
        app = self.make_app()
        real_replace = os.replace

        def replace(source, dest):
            if dest.name == "updater.py":
                raise PermissionError()
            real_replace(source, dest)

        with patch.object(os, "replace", side_effect=replace):
            with self.assertRaises(PermissionError):
                u.install(example_files(), "1.10.0", app)
        self.assertEqual((app / "checkpoints.py").read_text(), "old")
        self.assertEqual((app / "version.txt").read_text(), "1.9.0")
        self.assertEqual((app / "settings.json").read_text(), "personal")
        self.assertEqual(len(list(app.iterdir())), 3)


if __name__ == "__main__":
    unittest.main()
