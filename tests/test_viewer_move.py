"""Tests for the image viewer's target-and-move second bar.

Paul's design: a Target button opens a folder walk; the folder he claims
there is remembered in his session and shown on the button. A Move button
then moves the pictured image to that target, one tap per picture,
landing on the neighbouring image in the listing's own order — the same
landing /delete_image uses. The move mirrors the listing move's
(/move_do) validation and outcomes: collisions at the destination are
refused with a "move"/"failed" log entry, never overwritten.
"""
import json
import os
import shutil
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import patch

from flask import Flask

import auth
import browser
import operation_log
from config_loader import Directory


CONTEXT = {"page": "2", "per_page": "25", "q": "", "sort": "1", "order": "asc"}


class ViewerMoveTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.files = self.root / "files"
        self.files.mkdir()
        for name in ("a.png", "b.png", "c.png", "red-1.png", "red-2.png", "blue-1.png"):
            (self.files / name).write_bytes(b"png")
        (self.files / "notes.txt").write_text("text", encoding="utf-8")
        self.cats = self.files / "archive" / "cats"
        self.dogs = self.files / "archive" / "dogs"
        self.cats.mkdir(parents=True)
        self.dogs.mkdir(parents=True)
        solo = self.files / "solo"
        solo.mkdir()
        (solo / "only.png").write_bytes(b"png")
        self.other = self.root / "other"
        self.other.mkdir()
        (self.other / "secret.png").write_bytes(b"png")
        (self.root / "users.json").write_text(json.dumps([
            dict(username="tester", password="unused", groups="members"),
            dict(username="guest", password="unused", groups="members"),
        ]), encoding="utf-8")
        self.environment = patch.dict(os.environ, {
            "FLASK_SECRET_KEY": "test-key",
            "JOB_DATA_DIR": str(self.root / "jobs"),
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)
        app = Flask(__name__, root_path=str(self.root))
        app.config.update(TESTING=True)
        self.directories = [
            Directory(str(self.files), "/files", "Files", "members"),
            Directory(str(self.other), "/other", "Other", "others"),
        ]
        auth.register(app, self.directories)
        browser.register(app, self.directories)
        self.app = app
        self.client = self._client_for("tester")
        self.guest = self._client_for("guest")

    def _client_for(self, username):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["username"] = username
            session["groups"] = ["members"]
        return client

    # ---------------------------------------------------------------
    # Helpers
    # ---------------------------------------------------------------
    def viewer(self, name, path="", client=None, **context_override):
        query = {"dir": 0, "path": path, "name": name, **CONTEXT, **context_override}
        return (client or self.client).get("/view_image?" + urllib.parse.urlencode(query))

    def picker(self, name="b.png", path="", client=None, **extra):
        query = {"dir": 0, "path": path, "name": name, **CONTEXT, **extra}
        return (client or self.client).get(
            "/pick_move_target?" + urllib.parse.urlencode(query))

    def set_target(self, dest_path, dest_dir=0, name="b.png", path="", client=None):
        data = {
            "dir": 0, "path": path, "name": name,
            "dest_dir": dest_dir, "dest_path": dest_path, **CONTEXT,
        }
        return (client or self.client).post("/set_move_target", data=data)

    def move(self, name, path="", client=None, **context_override):
        data = {"dir": 0, "path": path, "name": name, **CONTEXT, **context_override}
        return (client or self.client).post("/move_image", data=data)

    def location_query(self, response):
        parsed = urllib.parse.urlparse(response.location)
        return parsed, urllib.parse.parse_qs(parsed.query)

    # ---------------------------------------------------------------
    # The buttons on the viewer page
    # ---------------------------------------------------------------
    def test_viewer_shows_select_target_and_disabled_move_when_unset(self):
        page = self.viewer("b.png").get_data(as_text=True)
        self.assertIn("Select target folder", page)
        self.assertIn("action='/move_image'", page)
        self.assertIn("<button type='submit' class='move' disabled>Move</button>", page)
        self.assertIn("name='csrf_token'", page)
        # The second bar sits below the first: Delete comes before Target.
        self.assertLess(page.index("action='/delete_image'"),
                        page.index("Select target folder"))

    def test_button_label_shows_destination_name_after_selection(self):
        self.set_target("archive/cats")
        page = self.viewer("b.png").get_data(as_text=True)
        self.assertIn("Target: cats", page)
        self.assertIn("<button type='submit' class='move'>Move</button>", page)

    def test_root_target_is_labelled_with_the_directory_name(self):
        self.set_target("")
        page = self.viewer("b.png").get_data(as_text=True)
        self.assertIn("Target: Files", page)

    def test_target_is_per_user(self):
        self.set_target("archive/cats")
        page = self.viewer("b.png", client=self.guest).get_data(as_text=True)
        self.assertIn("Select target folder", page)
        self.assertIn("<button type='submit' class='move' disabled>Move</button>", page)
        response = self.move("b.png", client=self.guest)
        self.assertIn("No target folder selected yet",
                      response.get_data(as_text=True))
        self.assertTrue((self.files / "b.png").exists())

    # ---------------------------------------------------------------
    # The folder walk
    # ---------------------------------------------------------------
    def test_picker_lists_subfolders_and_the_use_button(self):
        page = self.picker().get_data(as_text=True)
        self.assertIn("Now in: Files", page)
        self.assertIn("dest_path=archive", page)
        self.assertIn("dest_path=solo", page)
        self.assertIn("action='/set_move_target'", page)
        self.assertIn("Use this folder", page)
        # Cancel leads back to the same picture; the other configured
        # directory is not offered to a user without access to it.
        self.assertIn("/view_image?", page)
        self.assertIn("name=b.png", page)
        self.assertNotIn("Other", page)

    def test_picker_descends_and_goes_back_up(self):
        page = self.picker(dest_dir=0, dest_path="archive").get_data(as_text=True)
        self.assertIn("Now in: Files / archive", page)
        self.assertIn("dest_path=archive/cats", page)
        self.assertIn("dest_path=archive/dogs", page)
        self.assertIn("Up", page)

    def test_picker_starts_at_the_remembered_target(self):
        self.set_target("archive/cats")
        page = self.picker().get_data(as_text=True)
        self.assertIn("Now in: Files / archive/cats", page)

    def test_select_target_returns_to_the_same_picture(self):
        response = self.set_target("archive/cats")
        self.assertEqual(response.status_code, 302)
        parsed, query = self.location_query(response)
        self.assertEqual(parsed.path, "/view_image")
        self.assertEqual(query["name"], ["b.png"])
        self.assertEqual(query["page"], ["2"])
        self.assertEqual(query["per_page"], ["25"])

    def test_cancel_leaves_the_target_unset(self):
        page = self.picker().get_data(as_text=True)
        # The cancel link is the plain viewer URL in the page; following it
        # changes nothing.
        response = self.viewer("b.png")
        self.assertIn("Select target folder", response.get_data(as_text=True))
        self.assertIn("Cancel", page)

    def test_picker_cannot_enter_a_directory_without_access(self):
        response = self.picker(dest_dir=1)
        self.assertEqual(response.status_code, 403)
        response = self.set_target("", dest_dir=1)
        self.assertEqual(response.status_code, 403)
        page = self.viewer("b.png").get_data(as_text=True)
        self.assertIn("Select target folder", page)

    def test_picker_rejects_traversal(self):
        response = self.picker(dest_dir=0, dest_path="..")
        self.assertEqual(response.status_code, 400)
        response = self.picker(dest_dir=0, dest_path="archive/../..")
        self.assertEqual(response.status_code, 400)
        response = self.set_target("..")
        self.assertEqual(response.status_code, 400)

    # ---------------------------------------------------------------
    # Moving
    # ---------------------------------------------------------------
    def test_move_without_a_target_is_refused_gracefully(self):
        response = self.move("b.png")
        page = response.get_data(as_text=True)
        self.assertIn("No target folder selected yet", page)
        self.assertIn("/view_image?", page)
        self.assertIn("name=b.png", page)
        self.assertTrue((self.files / "b.png").exists())
        self.assertFalse((self.cats / "b.png").exists())

    def test_move_middle_lands_on_successor(self):
        self.set_target("archive/cats")
        response = self.move("b.png")
        self.assertEqual(response.status_code, 302)
        parsed, query = self.location_query(response)
        self.assertEqual(parsed.path, "/view_image")
        self.assertEqual(query["name"], ["blue-1.png"])
        self.assertFalse((self.files / "b.png").exists())
        self.assertTrue((self.cats / "b.png").exists())

    def test_move_last_lands_on_predecessor(self):
        self.set_target("archive/cats")
        response = self.move("red-2.png", q="red")
        self.assertEqual(response.status_code, 302)
        _, query = self.location_query(response)
        self.assertEqual(query["name"], ["red-1.png"])
        self.assertTrue((self.cats / "red-2.png").exists())

    def test_move_only_image_lands_on_the_listing(self):
        self.set_target("archive/cats", name="only.png", path="solo")
        response = self.move("only.png", path="solo")
        self.assertEqual(response.status_code, 302)
        parsed, query = self.location_query(response)
        self.assertEqual(parsed.path, "/")
        self.assertEqual(query["path"], ["solo"])
        self.assertTrue((self.cats / "only.png").exists())

    def test_select_once_then_move_many(self):
        self.set_target("archive/cats")
        self.move("b.png")
        response = self.move("blue-1.png")
        self.assertEqual(response.status_code, 302)
        _, query = self.location_query(response)
        self.assertEqual(query["name"], ["c.png"])
        self.assertTrue((self.cats / "b.png").exists())
        self.assertTrue((self.cats / "blue-1.png").exists())

    def test_move_is_logged_like_a_listing_move(self):
        self.set_target("archive/cats")
        self.move("b.png")
        records = operation_log.search("tester", operation="move", outcome="complete")
        self.assertEqual([record["item"] for record in records], ["b.png"])
        self.assertTrue(records[0]["destination"].endswith(
            os.path.join("archive", "cats", "b.png")))

    def test_move_collision_is_refused_warned_and_logged(self):
        (self.cats / "b.png").write_bytes(b"original")
        self.set_target("archive/cats")
        response = self.move("b.png")
        page = response.get_data(as_text=True)
        self.assertIn("already exists in the target folder", page)
        self.assertIn("/view_image?", page)
        self.assertTrue((self.files / "b.png").exists())
        self.assertEqual((self.cats / "b.png").read_bytes(), b"original")
        records = operation_log.search("tester", operation="move", outcome="failed")
        self.assertEqual([record["item"] for record in records], ["b.png"])
        self.assertEqual(records[0]["detail"], "Destination already exists")

    def test_move_with_a_deleted_target_is_refused_and_the_target_kept(self):
        self.set_target("archive/cats")
        shutil.rmtree(self.cats)
        response = self.move("a.png")
        self.assertIn("target folder no longer exists",
                      response.get_data(as_text=True))
        self.assertTrue((self.files / "a.png").exists())
        # The selection survives the warning: the button still names the
        # target, and once the folder is back the same selection works.
        page = self.viewer("a.png").get_data(as_text=True)
        self.assertIn("Target: cats", page)
        self.cats.mkdir()
        response = self.move("a.png")
        self.assertEqual(response.status_code, 302)
        self.assertTrue((self.cats / "a.png").exists())

    def test_move_vanished_file_lands_on_the_listing(self):
        self.set_target("archive/cats")
        response = self.move("ghost.png")
        self.assertEqual(response.status_code, 302)
        parsed, _ = self.location_query(response)
        self.assertEqual(parsed.path, "/")

    def test_move_validation_mirrors_the_viewer(self):
        self.set_target("archive/cats")
        response = self.move("notes.txt")
        self.assertEqual(response.status_code, 400)
        self.assertTrue((self.files / "notes.txt").exists())
        response = self.client.post("/move_image", data={
            "dir": 1, "path": "", "name": "secret.png", **CONTEXT})
        self.assertEqual(response.status_code, 403)
        self.assertTrue((self.other / "secret.png").exists())
        response = self.move("../a.png")
        self.assertEqual(response.status_code, 400)
        response = self.client.get("/move_image?dir=0&path=&name=b.png")
        self.assertEqual(response.status_code, 405)
        self.assertTrue((self.files / "b.png").exists())


if __name__ == "__main__":
    unittest.main()
