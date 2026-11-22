"""Follow-up tests for the second review round.

Covers: the login throttle keyed on username + address, safe post-login
redirects, the worker's single-instance lock, malformed byte settings
warning instead of failing silently, per-directory upload extensions,
and the percent-encoded name round-trip the browser UI relies on.
"""
import io
import json
import os
import tempfile
import unittest
import urllib.parse
import zipfile
from pathlib import Path
from unittest.mock import patch

from flask import Flask
from werkzeug.security import generate_password_hash

import actions
import auth
import job_worker
import uploads
import utils
from config_loader import Directory, read_directories


class FollowUpTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.files = self.root / "files"
        self.files.mkdir()
        self.comics = self.root / "comics"
        self.comics.mkdir()
        users = [{
            "username": name,
            "password": generate_password_hash("correct-password"),
            "groups": "members",
        } for name in ("tester", "other")]
        (self.root / "users.json").write_text(json.dumps(users), encoding="utf-8")
        self.environment = patch.dict(os.environ, {
            "FLASK_SECRET_KEY": "test-key",
            "JOB_DATA_DIR": str(self.root / "jobs"),
            "LOGIN_MAX_ATTEMPTS": "2",
            "LOGIN_WINDOW_SECONDS": "60",
            "LOGIN_LOCK_SECONDS": "60",
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.app = Flask(__name__, root_path=str(self.root))
        self.app.config.update(TESTING=True)
        self.app.jinja_env.globals["csrf_token"] = lambda: "test-token"

        @self.app.route("/", endpoint="index")
        def index():
            return "home"

        self.directories = [
            Directory(str(self.files), "/files", "Files", "members"),
            Directory(str(self.comics), "/comics", "Comics", "members",
                      upload_extensions=(".epub", ".cbz")),
        ]
        auth.register(self.app, self.directories)
        actions.register(self.app, self.directories)
        uploads.register(self.app, self.directories)
        self.client = self.app.test_client()

    def sign_in(self):
        with self.client.session_transaction() as session:
            session["username"] = "tester"
            session["groups"] = ["members"]

    def run_worker(self):
        with patch.object(job_worker.config_loader, "load_directories", return_value=self.directories), \
                patch.object(job_worker, "current_user_groups", return_value=["members"]):
            return job_worker.run_once()

    # ---------------------------------------------------------
    # Login throttle: keyed on username + address
    # ---------------------------------------------------------
    def fail_login(self, username, address=None):
        if address:
            return self.client.post("/login", data={"username": username, "password": "wrong"},
                                    environ_base={"REMOTE_ADDR": address})
        return self.client.post("/login", data={"username": username, "password": "wrong"})

    def test_throttle_does_not_lock_a_different_account_from_the_same_address(self):
        self.assertEqual(self.fail_login("tester").status_code, 401)
        self.assertEqual(self.fail_login("tester").status_code, 401)
        # tester is now locked from this address...
        response = self.client.post("/login", data={"username": "tester", "password": "correct-password"})
        self.assertEqual(response.status_code, 429)
        # ...but a different account from the same address is not.
        response = self.client.post("/login", data={"username": "other", "password": "correct-password"})
        self.assertEqual(response.status_code, 302)

    def test_throttle_does_not_follow_the_account_to_a_new_address(self):
        self.assertEqual(self.fail_login("tester", "10.0.0.1").status_code, 401)
        self.assertEqual(self.fail_login("tester", "10.0.0.1").status_code, 401)
        response = self.client.post("/login", data={"username": "tester", "password": "correct-password"},
                                    environ_base={"REMOTE_ADDR": "10.0.0.2"})
        self.assertEqual(response.status_code, 302)

    # ---------------------------------------------------------
    # Safe post-login redirects
    # ---------------------------------------------------------
    def login_with_next(self, target):
        return self.client.post("/login", data={
            "username": "tester", "password": "correct-password", "next": target,
        })

    def test_login_next_rejects_scheme_relative_and_absolute_urls(self):
        for target in ("//evil.example/path", "https://evil.example/", "http://evil.example"):
            response = self.login_with_next(target)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.headers["Location"], "/")
            self.client.get("/logout")  # no-op without a session route need; clear cookies below
            with self.client.session_transaction() as session:
                session.clear()

    def test_login_next_allows_local_paths(self):
        response = self.login_with_next("/operations")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/operations")

    # ---------------------------------------------------------
    # Worker single-instance lock
    # ---------------------------------------------------------
    def test_second_worker_lock_is_refused(self):
        first = job_worker._worker_lock()
        try:
            with self.assertRaises(RuntimeError):
                job_worker._worker_lock()
        finally:
            first.close()

    # ---------------------------------------------------------
    # Malformed byte settings warn instead of failing silently
    # ---------------------------------------------------------
    def test_configured_bytes_warns_on_a_malformed_value(self):
        with patch.dict(os.environ, {"FILELIST_MIN_FREE_BYTES": "not-a-number"}):
            with self.assertLogs("utils", level="WARNING") as logs:
                self.assertEqual(utils.minimum_free_bytes(), 256 * 1024 * 1024)
        self.assertTrue(any("FILELIST_MIN_FREE_BYTES" in line for line in logs.output))

    # ---------------------------------------------------------
    # Per-directory upload extensions
    # ---------------------------------------------------------
    def test_upload_extensions_apply_only_to_the_configured_directory(self):
        self.sign_in()
        response = self.client.post("/upload", data={
            "dir": "0", "path": "", "files": (io.BytesIO(b"data"), "book.epub"),
        })
        self.assertFalse(response.get_json()["success"])
        response = self.client.post("/upload", data={
            "dir": "1", "path": "", "files": (io.BytesIO(b"data"), "book.epub"),
        })
        self.assertTrue(response.get_json()["success"])
        self.assertTrue((self.comics / "book.epub").is_file())

    def test_upload_extensions_are_validated_and_normalized(self):
        config = self.root / "directories.json"
        config.write_text(json.dumps([{
            "root": str(self.files), "url": "/files", "group": "members",
            "upload_extensions": [".EPUB", ".cbz"],
        }]), encoding="utf-8")
        directories = read_directories(config)
        self.assertEqual(directories[0].upload_extensions, (".cbz", ".epub"))
        config.write_text(json.dumps([{
            "root": str(self.files), "url": "/files", "group": "members",
            "upload_extensions": ["epub"],
        }]), encoding="utf-8")
        with self.assertRaises(ValueError):
            read_directories(config)

    # ---------------------------------------------------------
    # Percent-encoded name round-trip (the browser sends names
    # quote_from_bytes-encoded; the routes unquote exactly once)
    # ---------------------------------------------------------
    @staticmethod
    def encoded(name):
        return urllib.parse.quote_from_bytes(os.fsencode(name))

    def test_bulk_delete_targets_exactly_the_selected_names(self):
        self.sign_in()
        for name in ("a,b.txt", "a%20b.txt", "a b.txt", "100%.txt"):
            (self.files / name).write_text("content", encoding="utf-8")
        names = ",".join(self.encoded(name) for name in ("a,b.txt", "a%20b.txt"))
        response = self.client.post("/bulk_delete", query_string={
            "dir": "0", "path": "", "names": names,
        })
        self.assertTrue(response.get_json()["success"])
        self.assertFalse((self.files / "a,b.txt").exists())
        self.assertFalse((self.files / "a%20b.txt").exists())
        self.assertTrue((self.files / "a b.txt").exists())
        self.assertTrue((self.files / "100%.txt").exists())

    def test_rename_targets_the_percent_named_file_not_its_decoding(self):
        self.sign_in()
        (self.files / "x%41y.txt").write_text("percent", encoding="utf-8")
        (self.files / "xAy.txt").write_text("decoy", encoding="utf-8")
        response = self.client.post("/rename", json={
            "dir": 0, "path": "", "old": self.encoded("x%41y.txt"), "new": "renamed.txt",
        })
        self.assertTrue(response.get_json()["success"])
        self.assertFalse((self.files / "x%41y.txt").exists())
        self.assertEqual((self.files / "renamed.txt").read_text(), "percent")
        self.assertEqual((self.files / "xAy.txt").read_text(), "decoy")

    def test_extract_targets_the_percent_named_archive(self):
        self.sign_in()
        with zipfile.ZipFile(self.files / "pack%20one.zip", "w") as archive:
            archive.writestr("hello.txt", "inside")
        (self.files / "pack one.zip").write_bytes(b"not a zip")
        response = self.client.post("/extract", data={
            "dir": "0", "path": "", "name": self.encoded("pack%20one.zip"),
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.run_worker())
        self.assertEqual((self.files / "pack%20one" / "hello.txt").read_text(), "inside")
        self.assertFalse((self.files / "pack one").exists())


if __name__ == "__main__":
    unittest.main()
