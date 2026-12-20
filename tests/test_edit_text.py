"""Text editor tests: fingerprint-checked saves, backup rotation, and
the load/save routes' validation (size cap, UTF-8, path jail), plus the
editor page and the listing's Edit action."""
import hashlib
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask

import auth
import browser
import text_edit
import uploads
from config_loader import Directory


class EditHelperTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.target = self.root / "notes.txt"
        self.target.write_text("one\ntwo\n", encoding="utf-8")
        self.environment = patch.dict(os.environ, {
            "FILELIST_OPERATION_LOG": str(self.root / "operations.sqlite3"),
            "JOB_DATA_DIR": str(self.root / "jobs"),
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def backups(self):
        directory = text_edit.backup_root() / text_edit._backup_key(str(self.target))
        if not directory.is_dir():
            return []
        return sorted(directory.iterdir(), key=lambda entry: entry.name)

    def test_read_returns_content_and_fingerprint(self):
        text, digest = text_edit.read_text_file(str(self.target))
        self.assertEqual(text, "one\ntwo\n")
        self.assertEqual(digest, hashlib.sha256(b"one\ntwo\n").hexdigest())

    def test_read_rejects_binary_content(self):
        self.target.write_bytes(b"\x89PNG\r\n\x1a\n\x00\xff\xfe")
        with self.assertRaises(text_edit.NotTextError):
            text_edit.read_text_file(str(self.target))

    def test_read_rejects_oversize_file(self):
        with patch.object(text_edit, "MAX_TEXT_SIZE", 4):
            with self.assertRaises(text_edit.TooLargeError):
                text_edit.read_text_file(str(self.target))

    def test_save_round_trip_reports_line_counts(self):
        _, digest = text_edit.read_text_file(str(self.target))
        result = text_edit.save_text_file(
            str(self.target), digest, "one\nthree\nfour\n".encode("utf-8"))
        self.assertEqual(self.target.read_text(encoding="utf-8"), "one\nthree\nfour\n")
        self.assertEqual(result["added"], 2)
        self.assertEqual(result["removed"], 1)
        self.assertEqual(result["fingerprint"],
                         hashlib.sha256(b"one\nthree\nfour\n").hexdigest())
        self.assertFalse(list(self.root.glob("*.partial")))

    def test_save_refuses_when_file_changed_elsewhere(self):
        _, digest = text_edit.read_text_file(str(self.target))
        self.target.write_text("someone else was here\n", encoding="utf-8")
        with self.assertRaises(text_edit.ChangedElsewhere):
            text_edit.save_text_file(str(self.target), digest, b"my edits\n")
        # The other writer's version is untouched, and no backup was made.
        self.assertEqual(self.target.read_text(encoding="utf-8"),
                         "someone else was here\n")
        self.assertEqual(self.backups(), [])

    def test_save_backs_up_previous_content(self):
        _, digest = text_edit.read_text_file(str(self.target))
        text_edit.save_text_file(str(self.target), digest, b"new\n")
        backups = self.backups()
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), b"one\ntwo\n")

    def test_backups_rotate_to_twenty(self):
        for number in range(25):
            _, digest = text_edit.read_text_file(str(self.target))
            text_edit.save_text_file(
                str(self.target), digest, f"version {number}\n".encode("utf-8"))
        backups = self.backups()
        self.assertEqual(len(backups), text_edit.KEEP_BACKUPS)
        # 25 backups were made and the oldest 5 pruned: the survivors
        # start with the backup taken by save 5, which preserved the
        # content save 4 had written.
        self.assertEqual(backups[0].read_bytes(), b"version 4\n")

    def test_save_normalizes_crlf_line_endings(self):
        # Browsers submit textarea content with CRLF breaks; the saved
        # file must carry LF only, like everything else on the fleet.
        _, digest = text_edit.read_text_file(str(self.target))
        result = text_edit.save_text_file(
            str(self.target), digest,
            b"This is a test\r\nThis is another test")
        self.assertEqual(self.target.read_bytes(),
                         b"This is a test\nThis is another test")
        self.assertNotIn(b"\r", self.target.read_bytes())
        self.assertEqual(result["fingerprint"], hashlib.sha256(
            b"This is a test\nThis is another test").hexdigest())
        # The load round-trip shows the two lines as two lines.
        text, _ = text_edit.read_text_file(str(self.target))
        self.assertEqual(text.splitlines(),
                         ["This is a test", "This is another test"])

    def test_save_normalizes_stray_cr_line_endings(self):
        _, digest = text_edit.read_text_file(str(self.target))
        text_edit.save_text_file(
            str(self.target), digest, b"alpha\rbeta\r\ngamma\n")
        self.assertEqual(self.target.read_bytes(), b"alpha\nbeta\ngamma\n")

    def test_save_rejects_oversize_content(self):
        _, digest = text_edit.read_text_file(str(self.target))
        with patch.object(text_edit, "MAX_TEXT_SIZE", 4):
            with self.assertRaises(text_edit.TooLargeError):
                text_edit.save_text_file(str(self.target), digest, b"12345")
        self.assertEqual(self.target.read_text(encoding="utf-8"), "one\ntwo\n")

    @unittest.skipIf(os.name == "nt", "Unix permission bits; Windows uses NTFS ACLs")
    def test_save_preserves_permission_bits(self):
        os.chmod(self.target, 0o640)
        _, digest = text_edit.read_text_file(str(self.target))
        text_edit.save_text_file(str(self.target), digest, b"changed\n")
        mode = stat.S_IMODE(os.stat(self.target).st_mode)
        self.assertEqual(mode, 0o640)


class EditRouteTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.files = self.root / "files"
        self.files.mkdir()
        (self.files / "notes.txt").write_text("one\ntwo\n", encoding="utf-8")
        self.environment = patch.dict(os.environ, {
            "FILELIST_OPERATION_LOG": str(self.root / "operations.sqlite3"),
            "JOB_DATA_DIR": str(self.root / "jobs"),
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)
        app = Flask(__name__)
        app.secret_key = "test-key"
        uploads.register(app, [(str(self.files), "")])
        self.client = app.test_client()

    def load(self, name="notes.txt", path="", dir_index="0"):
        return self.client.get("/load_text", query_string={
            "dir": dir_index, "path": path, "name": name,
        }).get_json()

    def save(self, content, digest, name="notes.txt", path="", dir_index="0"):
        return self.client.post("/save_text", data={
            "dir": dir_index, "path": path, "name": name,
            "content": content, "fingerprint": digest,
        }).get_json()

    def test_load_returns_content_and_fingerprint(self):
        response = self.load()
        self.assertTrue(response["success"])
        self.assertEqual(response["content"], "one\ntwo\n")
        self.assertEqual(response["fingerprint"],
                         hashlib.sha256(b"one\ntwo\n").hexdigest())

    def test_edit_round_trip_through_routes(self):
        loaded = self.load()
        response = self.save("one\nthree\n", loaded["fingerprint"])
        self.assertTrue(response["success"])
        self.assertEqual(response["summary"], "Saved notes.txt: 1 added, 1 removed.")
        self.assertEqual((self.files / "notes.txt").read_text(encoding="utf-8"),
                         "one\nthree\n")
        # The returned fingerprint authorizes the next save.
        follow_up = self.save("one\nthree\nfour\n", response["fingerprint"])
        self.assertTrue(follow_up["success"])

    def test_save_normalizes_crlf_through_route(self):
        loaded = self.load()
        response = self.save("one\r\ntwo\r\n", loaded["fingerprint"])
        self.assertTrue(response["success"])
        self.assertEqual((self.files / "notes.txt").read_bytes(), b"one\ntwo\n")
        reloaded = self.load()
        self.assertEqual(reloaded["content"], "one\ntwo\n")
        self.assertEqual(reloaded["content"].splitlines(), ["one", "two"])

    def test_save_refuses_after_external_change(self):
        loaded = self.load()
        (self.files / "notes.txt").write_text("changed elsewhere\n", encoding="utf-8")
        response = self.save("my edits\n", loaded["fingerprint"])
        self.assertFalse(response["success"])
        self.assertTrue(response["changed_elsewhere"])
        self.assertEqual((self.files / "notes.txt").read_text(encoding="utf-8"),
                         "changed elsewhere\n")

    def test_save_rejects_oversize_content(self):
        loaded = self.load()
        with patch.object(text_edit, "MAX_TEXT_SIZE", 4):
            response = self.save("12345", loaded["fingerprint"])
        self.assertFalse(response["success"])
        self.assertEqual((self.files / "notes.txt").read_text(encoding="utf-8"),
                         "one\ntwo\n")

    def test_load_rejects_binary_file(self):
        (self.files / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\xff\xfe")
        response = self.load(name="pic.png")
        self.assertFalse(response["success"])

    def test_load_rejects_oversize_file(self):
        with patch.object(text_edit, "MAX_TEXT_SIZE", 4):
            response = self.load()
        self.assertFalse(response["success"])

    def test_load_rejects_missing_file(self):
        response = self.load(name="nope.txt")
        self.assertFalse(response["success"])

    def test_routes_reject_escaping_paths(self):
        digest = hashlib.sha256(b"one\ntwo\n").hexdigest()
        self.assertFalse(self.load(path="../")["success"])
        self.assertFalse(self.load(name="../evil.txt")["success"])
        self.assertFalse(self.save("x", digest, path="../")["success"])
        self.assertFalse(self.save("x", digest, name="../evil.txt")["success"])
        self.assertFalse((self.root / "evil.txt").exists())
        self.assertEqual((self.files / "notes.txt").read_text(encoding="utf-8"),
                         "one\ntwo\n")

    def test_routes_reject_reserved_name(self):
        self.assertFalse(self.load(name=".htaccess")["success"])

    def test_routes_reject_invalid_dir_index(self):
        self.assertFalse(self.load(dir_index="9")["success"])

    def test_save_rejects_malformed_fingerprint(self):
        response = self.save("x", "not-a-fingerprint")
        self.assertFalse(response["success"])

    @unittest.skipIf(os.name == "nt", "Unix permission bits; Windows uses NTFS ACLs")
    def test_save_preserves_permissions_through_route(self):
        target = self.files / "notes.txt"
        os.chmod(target, 0o600)
        loaded = self.load()
        response = self.save("changed\n", loaded["fingerprint"])
        self.assertTrue(response["success"])
        self.assertEqual(stat.S_IMODE(os.stat(target).st_mode), 0o600)


class EditorPageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.files = self.root / "files"
        self.files.mkdir()
        (self.files / "notes.txt").write_text("one\ntwo\n", encoding="utf-8")
        (self.files / "notes.md").write_text("# Title\n", encoding="utf-8")
        (self.files / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\xff\xfe")
        (self.root / "users.json").write_text(json.dumps([
            dict(username="tester", password="unused", groups="members")
        ]), encoding="utf-8")
        self.environment = patch.dict(os.environ, {
            "FLASK_SECRET_KEY": "test-key",
            "FILELIST_OPERATION_LOG": str(self.root / "operations.sqlite3"),
            "JOB_DATA_DIR": str(self.root / "jobs"),
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)
        app = Flask(__name__, root_path=str(self.root))
        app.config.update(TESTING=True)
        directories = [Directory(str(self.files), "/files", "Files", "members")]
        auth.register(app, directories)
        browser.register(app, directories)
        uploads.register(app, directories)
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session["username"] = "tester"
            session["groups"] = ["members"]

    def test_editor_page_shows_content_and_fingerprint(self):
        response = self.client.get("/edit_text?dir=0&path=&name=notes.txt")
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        self.assertIn("one\ntwo", page)
        self.assertIn(hashlib.sha256(b"one\ntwo\n").hexdigest(), page)
        self.assertIn("saveEdit()", page)

    def test_editor_page_refuses_binary_file(self):
        response = self.client.get("/edit_text?dir=0&path=&name=pic.png")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Cannot edit pic.png", response.get_data(as_text=True))

    def test_listing_offers_edit_for_text_files_only(self):
        page = self.client.get("/?dir=0").get_data(as_text=True)
        # notes.txt and notes.md qualify; pic.png does not.
        self.assertEqual(page.count("/edit_text?"), 2)
        self.assertIn("name=notes.txt'>Edit</a>", page)
        self.assertNotIn("name=pic.png'>Edit</a>", page)

    def test_markdown_viewer_offers_edit(self):
        page = self.client.get(
            "/view_html?dir=0&path=&name=notes.md").get_data(as_text=True)
        self.assertIn("/edit_text?", page)
        self.assertIn("name=notes.md'>Edit</a>", page)


if __name__ == "__main__":
    unittest.main()
