"""Tests for the image viewer's one-click Delete button.

The viewer page carries a red Delete button between "Back to listing" and
the next arrow; it posts to /delete_image, which must validate exactly
like /view_image, remove the file exactly like the listing's /delete
(operation log included), and land on the neighbouring image in the
listing's own order — or on the exact listing page when none is left.
"""
import json
import os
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


class ViewerDeleteTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.files = self.root / "files"
        self.files.mkdir()
        for name in ("a.png", "b.png", "c.png", "red-1.png", "red-2.png", "blue-1.png"):
            (self.files / name).write_bytes(b"png")
        (self.files / "notes.txt").write_text("text", encoding="utf-8")
        solo = self.files / "solo"
        solo.mkdir()
        (solo / "only.png").write_bytes(b"png")
        self.other = self.root / "other"
        self.other.mkdir()
        (self.other / "secret.png").write_bytes(b"png")
        (self.root / "users.json").write_text(json.dumps([
            dict(username="tester", password="unused", groups="members")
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
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session["username"] = "tester"
            session["groups"] = ["members"]

    def delete(self, name, path="", directory=0, **context_override):
        data = {"dir": directory, "path": path, "name": name, **CONTEXT, **context_override}
        return self.client.post("/delete_image", data=data)

    def location_query(self, response):
        parsed = urllib.parse.urlparse(response.location)
        return parsed, urllib.parse.parse_qs(parsed.query)

    # ---------------------------------------------------------------
    # The button itself
    # ---------------------------------------------------------------
    def test_viewer_page_has_red_delete_button_between_back_and_next(self):
        response = self.client.get(
            "/view_image?dir=0&path=&name=b.png&page=2&per_page=25&q=&sort=1&order=asc"
        )
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        self.assertIn("action='/delete_image'", page)
        self.assertIn("<button type='submit' class='delete'>Delete</button>", page)
        self.assertIn("name='csrf_token'", page)
        self.assertIn("name='name' value='b.png'", page)
        self.assertIn("name='page' value='2'", page)
        self.assertIn("button.delete", page)
        self.assertIn("#b02a2a", page)
        back_at = page.index("Back to listing")
        delete_at = page.index("action='/delete_image'")
        next_at = page.index("Next image")
        self.assertLess(back_at, delete_at)
        self.assertLess(delete_at, next_at)

    # ---------------------------------------------------------------
    # Landing spots
    # ---------------------------------------------------------------
    def test_delete_middle_lands_on_successor_with_context_intact(self):
        # Listing order is a, b, blue-1, c, red-1, red-2: b's successor is
        # blue-1, and landing there proves the order came from the listing.
        response = self.delete("b.png")
        self.assertEqual(response.status_code, 302)
        parsed, query = self.location_query(response)
        self.assertEqual(parsed.path, "/view_image")
        self.assertEqual(query["name"], ["blue-1.png"])
        self.assertEqual(query["dir"], ["0"])
        self.assertEqual(query["page"], ["2"])
        self.assertEqual(query["per_page"], ["25"])
        self.assertEqual(query["sort"], ["1"])
        self.assertEqual(query["order"], ["asc"])
        self.assertFalse((self.files / "b.png").exists())
        self.assertTrue((self.files / "a.png").exists())
        self.assertTrue((self.files / "c.png").exists())

    def test_delete_first_lands_on_successor(self):
        response = self.delete("a.png")
        self.assertEqual(response.status_code, 302)
        _, query = self.location_query(response)
        self.assertEqual(query["name"], ["b.png"])
        self.assertFalse((self.files / "a.png").exists())

    def test_delete_last_lands_on_predecessor(self):
        response = self.delete("red-2.png", q="red")
        self.assertEqual(response.status_code, 302)
        parsed, query = self.location_query(response)
        self.assertEqual(parsed.path, "/view_image")
        self.assertEqual(query["name"], ["red-1.png"])

    def test_delete_only_image_lands_on_the_exact_listing(self):
        response = self.delete("only.png", path="solo")
        self.assertEqual(response.status_code, 302)
        parsed, query = self.location_query(response)
        self.assertEqual(parsed.path, "/")
        self.assertEqual(query["dir"], ["0"])
        self.assertEqual(query["path"], ["solo"])
        self.assertEqual(query["page"], ["2"])
        self.assertEqual(query["per_page"], ["25"])
        self.assertFalse((self.files / "solo" / "only.png").exists())

    def test_delete_follows_the_search_filtered_order(self):
        # With q=red the sequence is red-1, red-2: deleting red-1 must land
        # on red-2, not on an unfiltered neighbour like blue-1 or c.
        response = self.delete("red-1.png", q="red")
        self.assertEqual(response.status_code, 302)
        _, query = self.location_query(response)
        self.assertEqual(query["name"], ["red-2.png"])
        self.assertEqual(query["q"], ["red"])

    def test_delete_is_logged_like_a_listing_delete(self):
        self.delete("b.png")
        records = operation_log.search("tester", operation="delete", outcome="complete")
        self.assertEqual([record["item"] for record in records], ["b.png"])

    # ---------------------------------------------------------------
    # Graceful and rejected cases
    # ---------------------------------------------------------------
    def test_delete_vanished_file_lands_on_listing_without_error(self):
        response = self.delete("ghost.png")
        self.assertEqual(response.status_code, 302)
        parsed, query = self.location_query(response)
        self.assertEqual(parsed.path, "/")
        self.assertEqual(query["dir"], ["0"])

    def test_delete_non_image_is_rejected_and_kept(self):
        response = self.delete("notes.txt")
        self.assertEqual(response.status_code, 400)
        self.assertTrue((self.files / "notes.txt").exists())

    def test_delete_in_directory_without_access_is_rejected_and_kept(self):
        response = self.delete("secret.png", directory=1)
        self.assertEqual(response.status_code, 403)
        self.assertTrue((self.other / "secret.png").exists())

    def test_delete_with_traversal_is_rejected_and_kept(self):
        response = self.delete("../notes.txt")
        self.assertEqual(response.status_code, 400)
        response = self.delete("a.png", path="..")
        self.assertEqual(response.status_code, 400)
        self.assertTrue((self.files / "a.png").exists())
        self.assertTrue((self.files / "notes.txt").exists())

    def test_delete_requires_post(self):
        response = self.client.get("/delete_image?dir=0&path=&name=b.png")
        self.assertEqual(response.status_code, 405)
        self.assertTrue((self.files / "b.png").exists())


if __name__ == "__main__":
    unittest.main()
