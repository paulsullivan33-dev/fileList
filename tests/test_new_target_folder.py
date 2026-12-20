"""Viewer New Folder tests: creating a sibling of the move target from
the picture viewer, having it become the target, and the refusals that
must leave both the filesystem and the remembered target untouched."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask

import auth
import browser
from config_loader import Directory


class NewTargetFolderTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.files = self.root / "files"
        (self.files / "pics").mkdir(parents=True)
        (self.files / "pics" / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (self.files / "pics" / "pic2.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (self.files / "photos" / "2024").mkdir(parents=True)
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
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session["username"] = "tester"
            session["groups"] = ["members"]

    def set_target(self, path):
        with self.client.session_transaction() as session:
            session["move_target_dir"] = 0
            session["move_target_path"] = path

    def get_target(self):
        with self.client.session_transaction() as session:
            return session.get("move_target_dir"), session.get("move_target_path")

    def create(self, folder_name, name="pic.png"):
        return self.client.post("/new_target_folder", data={
            "dir": "0", "path": "pics", "name": name,
            "folder_name": folder_name,
        })

    def viewer_page(self):
        return self.client.get(
            "/view_image?dir=0&path=pics&name=pic.png").get_data(as_text=True)

    def test_creates_sibling_not_child_and_selects_it(self):
        self.set_target("photos/2024")
        response = self.create("parade")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/view_image", response.headers["Location"])
        self.assertIn("name=pic.png", response.headers["Location"])
        # Beside the target (in photos/), not inside it (in photos/2024/).
        self.assertTrue((self.files / "photos" / "parade").is_dir())
        self.assertFalse((self.files / "photos" / "2024" / "parade").exists())
        self.assertEqual(self.get_target(), (0, "photos/parade"))

    def test_sibling_of_a_top_level_folder_lands_in_the_root(self):
        self.set_target("photos")
        response = self.create("parade")
        self.assertEqual(response.status_code, 302)
        self.assertTrue((self.files / "parade").is_dir())
        self.assertEqual(self.get_target(), (0, "parade"))

    def test_sibling_of_the_root_target_lands_in_the_root(self):
        self.set_target("")
        response = self.create("parade")
        self.assertEqual(response.status_code, 302)
        self.assertTrue((self.files / "parade").is_dir())
        self.assertEqual(self.get_target(), (0, "parade"))

    def test_collision_refused_and_selection_kept(self):
        (self.files / "photos" / "parade").mkdir()
        self.set_target("photos/2024")
        response = self.create("parade")
        self.assertEqual(response.status_code, 200)
        self.assertIn("already exists", response.get_data(as_text=True))
        self.assertEqual(self.get_target(), (0, "photos/2024"))

    def test_invalid_names_refused_and_selection_kept(self):
        self.set_target("photos/2024")
        for bad in ("../evil", "a/b", "..", ""):
            response = self.create(bad)
            self.assertEqual(response.status_code, 200, bad)
            self.assertIn("not a valid folder name",
                          response.get_data(as_text=True), bad)
        self.assertFalse((self.files / "evil").exists())
        self.assertFalse((self.root / "evil").exists())
        self.assertEqual(self.get_target(), (0, "photos/2024"))

    def test_no_target_refused(self):
        response = self.create("parade")
        self.assertEqual(response.status_code, 200)
        self.assertIn("No target folder selected yet",
                      response.get_data(as_text=True))
        self.assertFalse((self.files / "parade").exists())
        self.assertEqual(self.get_target(), (None, None))

    def test_viewer_offers_new_folder_only_with_a_target(self):
        self.assertNotIn("new_target_folder", self.viewer_page())
        self.set_target("photos/2024")
        page = self.viewer_page()
        self.assertIn("/new_target_folder", page)
        self.assertIn("New Folder", page)

    def test_move_uses_the_new_folder_after_creation(self):
        self.set_target("photos/2024")
        self.create("parade")
        response = self.client.post("/move_image", data={
            "dir": "0", "path": "pics", "name": "pic.png",
        })
        self.assertEqual(response.status_code, 302)
        self.assertIn("name=pic2.png", response.headers["Location"])
        self.assertTrue((self.files / "photos" / "parade" / "pic.png").is_file())
        self.assertFalse((self.files / "pics" / "pic.png").exists())


if __name__ == "__main__":
    unittest.main()
