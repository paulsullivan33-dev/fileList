import os
import sys
import json
import shutil
import time
import html
import urllib.parse
import folder_listing
import markdown
import operation_log
import text_edit
import worker_health

from flask import abort, redirect, request, session
from flask_wtf.csrf import generate_csrf

from styles import APP_TITLE, CSS_JS
from utils import (
    is_safe_path,
    is_safe_segment,
    safe_join,
    safe_dir_index,
    format_size,
    get_icon,
    classify_row,
    IMAGE_EXT,
    ARCHIVE_EXT,
    EXTRACTABLE_EXT,
    warn_and_redirect,
    user_can_access_directory,
)


def _display_name(name):
    """Return filesystem text that can always be emitted in a UTF-8 response."""
    return name.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


# Stylesheet for the /view_html page: big text and a single centered column,
# because these pages are for reading whole documents on screen.
_MD_VIEW_CSS = """
body { font-family: Georgia, 'Times New Roman', serif; font-size: 21px;
       line-height: 1.65; color: #1a1a1a; background: #fdfdfa; margin: 0; }
main, .md-nav, .md-title { max-width: 900px; margin-left: auto; margin-right: auto;
       padding-left: 24px; padding-right: 24px; }
.md-nav { padding-top: 18px; font-size: 19px; }
.md-title { font-size: 32px; margin-top: 10px; margin-bottom: 4px;
       overflow-wrap: break-word; }
main { padding-bottom: 48px; }
h1 { font-size: 30px; } h2 { font-size: 26px; } h3 { font-size: 23px; }
a { color: #0645ad; }
table { border-collapse: collapse; margin: 16px 0; font-size: 19px; }
th, td { border: 1px solid #888; padding: 6px 12px; text-align: left; }
th { background: #eeeeee; }
pre { background: #f2f2f2; border: 1px solid #cccccc; padding: 14px 16px;
      overflow-x: auto; font-size: 17px; line-height: 1.45; }
code { background: #f2f2f2; padding: 1px 5px; font-size: 0.92em; }
pre code { background: transparent; padding: 0; }
img { max-width: 100%; }
blockquote { border-left: 4px solid #bbbbbb; margin-left: 0;
             padding-left: 16px; color: #444444; }
"""


# Stylesheet for the /view_image page: the picture as large as the viewport
# allows, one line of caption at the top, and big control bars along the
# bottom (previous / back to listing / delete / next, then a second row with
# the move target picker and the Move button). Buttons stay large because
# this page is worked by eye and by thumb, not by precision clicking.
_IMAGE_VIEW_CSS = """
body { font-family: system-ui, sans-serif; background: #111111; color: #f5f5f5;
       margin: 0; display: flex; flex-direction: column; height: 100vh; }
.viewer-caption { padding: 10px 18px; font-size: 22px; overflow-wrap: break-word; }
.viewer-caption .position { color: #bbbbbb; }
.viewer-caption a { color: #9ecbff; }
.viewer-main { flex: 1; min-height: 0; display: flex; align-items: center;
       justify-content: center; }
.viewer-main img { max-width: 100%; max-height: 100%; object-fit: contain; }
.viewer-bar { display: flex; align-items: center; justify-content: center;
       gap: 28px; padding: 16px; background: #1d1d1d;
       border-top: 1px solid #444444; }
.viewer-bar a, .viewer-bar .disabled { font-size: 30px; line-height: 1;
       padding: 14px 34px; border-radius: 8px; }
.viewer-bar a { background: #2e6b34; color: white; text-decoration: none; }
.viewer-bar a.listing { background: #33506e; font-size: 24px; }
.viewer-bar .disabled { background: #2a2a2a; color: #777777; }
.viewer-bar form { margin: 0; display: flex; }
.viewer-bar button.delete { font-size: 24px; line-height: 1; padding: 14px 34px;
       border-radius: 8px; border: none; cursor: pointer;
       background: #b02a2a; color: white; font-family: inherit; }
.viewer-bar a.target { background: #33506e; font-size: 24px;
       max-width: 46vw; overflow: hidden; text-overflow: ellipsis;
       white-space: nowrap; }
.viewer-bar button.move { font-size: 24px; line-height: 1; padding: 14px 34px;
       border-radius: 8px; border: none; cursor: pointer;
       background: #0057b8; color: white; font-family: inherit; }
.viewer-bar button.move:disabled { background: #2a2a2a; color: #777777;
       cursor: default; }
.viewer-bar button.newfolder { font-size: 24px; line-height: 1; padding: 14px 34px;
       border-radius: 8px; border: none; cursor: pointer;
       background: #33506e; color: white; font-family: inherit; }
"""


# Stylesheet for the /pick_move_target page: the folder walk behind the
# viewer's Target button. Same dark, big-button language as the viewer —
# one tap descends, one tap goes up, one big button claims the folder.
_TARGET_PICK_CSS = """
body { font-family: system-ui, sans-serif; background: #111111; color: #f5f5f5;
       margin: 0; }
.pick-wrap { max-width: 920px; margin: 0 auto; padding: 22px 18px 44px; }
.pick-title { font-size: 26px; overflow-wrap: break-word; }
.pick-now { font-size: 22px; color: #bbbbbb; margin: 12px 0 4px;
       overflow-wrap: break-word; }
.pick-label { font-size: 19px; color: #888888; margin: 22px 0 4px; }
.pick-row { display: flex; flex-wrap: wrap; gap: 14px; margin: 12px 0; }
.pick-row a { font-size: 24px; line-height: 1; padding: 14px 26px;
       border-radius: 8px; background: #33506e; color: white;
       text-decoration: none; overflow-wrap: break-word; }
.pick-row a.folder { background: #2e6b34; }
.pick-row a.up { background: #555555; }
.pick-empty { font-size: 22px; color: #bbbbbb; }
.pick-use { margin: 26px 0 8px; }
.pick-use button { font-size: 26px; line-height: 1; padding: 16px 38px;
       border-radius: 8px; border: none; cursor: pointer;
       background: #0057b8; color: white; font-family: inherit; }
.pick-cancel { margin-top: 18px; }
.pick-cancel a { font-size: 22px; color: #9ecbff; }
"""


# Stylesheet for the /edit_text page: a big-text editing surface — the
# textarea is the page, set large and monospaced because the files this
# edits are read and changed by eye, like the other viewer pages.
_EDIT_CSS = """
body { font-family: system-ui, sans-serif; font-size: 20px; color: #1a1a1a;
       background: #fdfdfa; margin: 0; padding: 18px 24px 30px; }
.edit-nav { font-size: 20px; margin-bottom: 8px; }
.edit-nav a { color: #0645ad; }
.edit-title { font-size: 30px; margin: 6px 0 14px; overflow-wrap: break-word; }
#editContent { width: 100%; box-sizing: border-box; min-height: 55vh;
       font-family: ui-monospace, Menlo, Consolas, monospace;
       font-size: 20px; line-height: 1.5; padding: 14px 16px; }
.edit-warning { background: #fdecea; border: 2px solid #b3261e; color: #7a1a14;
       padding: 12px 16px; margin-bottom: 12px; font-size: 20px; }
.edit-bar { display: flex; align-items: center; gap: 24px; margin-top: 16px; }
.edit-bar .save { font-size: 24px; line-height: 1; padding: 14px 38px;
       border-radius: 8px; border: none; cursor: pointer;
       background: #2e6b34; color: white; font-family: inherit; }
.edit-bar .cancel { font-size: 22px; line-height: 1; padding: 14px 30px;
       border-radius: 8px; background: #33506e; color: white;
       text-decoration: none; }
.edit-status { font-size: 20px; }
"""


# Save wiring for the /edit_text page. A refused save never touches the
# textarea: a changed-elsewhere refusal raises the warning banner and
# the user's edits stay exactly where they typed them, ready to copy
# or to retry after reopening the file.
_EDIT_JS = """
const csrfToken = document.getElementById('csrfToken').value;
function csrfFetch(url, options = {}) {
    const headers = new Headers(options.headers || {});
    headers.set('X-CSRFToken', csrfToken);
    return fetch(url, {...options, headers});
}
function saveEdit() {
    const status = document.getElementById('editStatus');
    const warning = document.getElementById('editWarning');
    const fd = new FormData();
    fd.append('dir', editContext.dir);
    fd.append('path', editContext.path);
    fd.append('name', editContext.name);
    fd.append('content', document.getElementById('editContent').value);
    fd.append('fingerprint', document.getElementById('editFingerprint').value);
    status.textContent = 'Saving...';
    csrfFetch('/save_text', {method: 'POST', body: fd})
        .then(r => r.json())
        .then(d => {
            if (d.success) {
                document.getElementById('editFingerprint').value = d.fingerprint;
                warning.style.display = 'none';
                status.textContent = d.summary;
            } else if (d.changed_elsewhere) {
                warning.textContent = d.error;
                warning.style.display = 'block';
                status.textContent = '';
            } else {
                status.textContent = 'Failed: ' + d.error;
            }
        })
        .catch(e => { status.textContent = 'Failed: ' + e; });
}
"""


def _external_sites_html():
    """Load and render configured HTTP(S) links."""
    config_path = os.path.join(os.path.dirname(__file__), "external_sites.json")
    try:
        with open(config_path, "r", encoding="utf-8") as config_file:
            sites = json.load(config_file)
    except (OSError, json.JSONDecodeError):
        return ""

    links = []
    for site in sites if isinstance(sites, list) else []:
        if not isinstance(site, dict):
            continue
        description = site.get("description")
        link = site.get("link")
        parsed = urllib.parse.urlparse(link) if isinstance(link, str) else None
        if (
            not isinstance(description, str)
            or not description.strip()
            or parsed is None
            or parsed.scheme not in {"http", "https"}
            or not parsed.netloc
        ):
            continue
        links.append(
            f"<a href='{html.escape(link, quote=True)}' target='_blank' "
            f"rel='noopener noreferrer'>{html.escape(description.strip())}</a>"
        )

    if not links:
        return ""
    return "<div class='external-sites'>" + " <span>|</span> ".join(links) + "</div>"


def register(app, DIRECTORIES):

    def move_target():
        """The viewer's remembered move destination for this user.

        Stored in the session (per user, signed cookie), so it survives
        from picture to picture and page to page. Returns a
        (directory index, path) pair, or None when no target is set.
        """
        index = session.get("move_target_dir")
        path = session.get("move_target_path")
        if not isinstance(index, int) or not isinstance(path, str):
            return None
        if index < 0 or index >= len(DIRECTORIES):
            return None
        return index, path

    def move_target_label(index, path):
        """The destination directory's name: the folder's own name, or the
        configured directory's name when the target is a directory root."""
        if path:
            return path.rsplit("/", 1)[-1]
        return DIRECTORIES[index].name

    def viewer_url_for(context, name):
        return ("/view_image?" + urllib.parse.urlencode(context)
                + "&name=" + urllib.parse.quote_from_bytes(os.fsencode(name)))

    def warn_and_return_to_viewer(message, context, name):
        """Alert, then land back on the same picture — warn_and_redirect's
        viewer counterpart, for move refusals that must not lose the
        picture the user is looking at."""
        safe_msg = json.dumps(message).replace("<", "\\u003c")
        safe_target = json.dumps(viewer_url_for(context, name)).replace("<", "\\u003c")
        return (
            CSS_JS
            + f"<script>alert({safe_msg});"
            f"window.location={safe_target};</script>"
        )

    @app.route("/folder_stats")
    def folder_stats():
        index = safe_dir_index(request.args.get("dir"), DIRECTORIES, default=-1)
        if index is None or not user_can_access_directory(DIRECTORIES[index], session.get("groups", [])):
            abort(403)
        path = request.args.get("path", "")
        if not is_safe_path(path):
            return {"success": False, "error": "Invalid folder path."}, 400
        folder = safe_join(DIRECTORIES[index].root, path)
        if folder is None:
            return {"success": False, "error": "Invalid folder path."}, 400
        try:
            result = folder_listing.totals(folder)
        except OSError as error:
            return {"success": False, "error": f"Cannot calculate folder totals: {error}"}, 400
        return {"success": True, **result, "size": format_size(result["bytes"])}

    @app.route("/view_html")
    def view_html():
        """Render one markdown file as a readable HTML page, on the fly."""
        index = safe_dir_index(request.args.get("dir"), DIRECTORIES, default=-1)
        if index is None or not user_can_access_directory(DIRECTORIES[index], session.get("groups", [])):
            abort(403)
        path = request.args.get("path", "")
        name = request.args.get("name", "")
        if not is_safe_path(path) or not name or "/" in name or "\\" in name:
            abort(400)
        if not name.lower().endswith(".md"):
            abort(400)
        directory = DIRECTORIES[index]
        full_path = safe_join(directory.root, os.path.join(path, name) if path else name)
        if full_path is None or not os.path.isfile(full_path):
            abort(404)
        try:
            with open(full_path, "r", encoding="utf-8", errors="replace") as md_file:
                md_text = md_file.read()
        except OSError:
            abort(404)
        # Paul's own files on his own LAN: render markdown fully, including
        # any embedded HTML, matching how the raw file itself is served.
        body_html = markdown.markdown(md_text, extensions=["tables", "fenced_code"])
        display = _display_name(name)
        back_url = "/?" + urllib.parse.urlencode({"dir": index, "path": path})
        encoded_name = urllib.parse.quote_from_bytes(os.fsencode(name))
        if path:
            raw_url = f"{directory.url}/{urllib.parse.quote(path)}/{encoded_name}"
        else:
            raw_url = f"{directory.url}/{encoded_name}"
        edit_link = ""
        try:
            if text_edit.qualifies(name, os.path.getsize(full_path)):
                edit_params = urllib.parse.urlencode(
                    {"dir": index, "path": path, "name": name})
                edit_link = (
                    f" &nbsp;|&nbsp; <a href='/edit_text?{edit_params}'>Edit</a>"
                )
        except OSError:
            edit_link = ""
        return (
            "<!DOCTYPE html>\n<html lang='en'><head><meta charset='utf-8'>"
            f"<title>{html.escape(display)}</title>"
            f"<style>{_MD_VIEW_CSS}</style></head><body>"
            f"<nav class='md-nav'><a href='{html.escape(back_url, quote=True)}'>"
            "&larr; Back to listing</a>"
            f" &nbsp;|&nbsp; <a href='{html.escape(raw_url, quote=True)}'>"
            "Download original</a>"
            f"{edit_link}</nav>"
            f"<h1 class='md-title'>{html.escape(display)}</h1>"
            f"<main>{body_html}</main>"
            "</body></html>"
        )

    @app.route("/edit_text")
    def edit_text():
        """Edit one text file in the browser, SuperFetch-style.

        Validation mirrors /view_html. The page opens with the file's
        content and its sha256 fingerprint; Save posts to /save_text,
        which refuses when the fingerprint no longer matches, so a file
        changed elsewhere is never overwritten by a stale editor. The
        page's own script never rewrites the textarea on a refusal, so
        the user's edits survive a conflict.
        """
        index = safe_dir_index(request.args.get("dir"), DIRECTORIES, default=-1)
        if index is None or not user_can_access_directory(DIRECTORIES[index], session.get("groups", [])):
            abort(403)
        path = request.args.get("path", "")
        name = request.args.get("name", "")
        if not is_safe_path(path) or not name or "/" in name or "\\" in name:
            abort(400)
        directory = DIRECTORIES[index]
        full_path = safe_join(directory.root, os.path.join(path, name) if path else name)
        if full_path is None or not os.path.isfile(full_path):
            abort(404)
        try:
            text, digest = text_edit.read_text_file(full_path)
        except (text_edit.TooLargeError, text_edit.NotTextError) as error:
            return warn_and_redirect(CSS_JS, f"Cannot edit {name}: {error}", index, path)
        except OSError:
            abort(404)
        display = _display_name(name)
        back_url = "/?" + urllib.parse.urlencode({"dir": index, "path": path})
        context = json.dumps(
            {"dir": index, "path": path, "name": name}).replace("<", "\\u003c")
        return (
            "<!DOCTYPE html>\n<html lang='en'><head><meta charset='utf-8'>"
            f"<title>Edit {html.escape(display)}</title>"
            f"<style>{_EDIT_CSS}</style></head><body>"
            f"<nav class='edit-nav'><a href='{html.escape(back_url, quote=True)}'>"
            "&larr; Back to listing</a></nav>"
            f"<h1 class='edit-title'>{html.escape(display)}</h1>"
            f"<input type='hidden' id='csrfToken' value='{generate_csrf()}'>"
            f"<input type='hidden' id='editFingerprint' value='{digest}'>"
            "<div id='editWarning' class='edit-warning' style='display:none' "
            "role='alert'></div>"
            f"<textarea id='editContent' rows='24' spellcheck='false' "
            f"aria-label='File content'>{html.escape(text)}</textarea>"
            "<div class='edit-bar'>"
            "<button type='button' class='save' onclick='saveEdit()'>Save</button>"
            f"<a class='cancel' href='{html.escape(back_url, quote=True)}'>Cancel</a>"
            "<span id='editStatus' class='edit-status' aria-live='polite'></span>"
            "</div>"
            f"<script>const editContext = {context};</script>"
            f"<script>{_EDIT_JS}</script>"
            "</body></html>"
        )

    @app.route("/view_image")
    def view_image():
        """Show one image full size, stepping through the folder's images.

        Previous/next follow the listing's own order (its search text and
        sort choices included) across the whole folder, and the middle
        button returns to the exact listing page the image was opened from.
        """
        index = safe_dir_index(request.args.get("dir"), DIRECTORIES, default=-1)
        if index is None or not user_can_access_directory(DIRECTORIES[index], session.get("groups", [])):
            abort(403)
        path = request.args.get("path", "")
        name = request.args.get("name", "")
        if not is_safe_path(path) or not name or "/" in name or "\\" in name:
            abort(400)
        if os.path.splitext(name.lower())[1] not in IMAGE_EXT:
            abort(400)
        directory = DIRECTORIES[index]
        full_path = safe_join(directory.root, os.path.join(path, name) if path else name)
        if full_path is None or not os.path.isfile(full_path):
            abort(404)
        folder = safe_join(directory.root, path)
        if folder is None:
            abort(400)
        try:
            sequence = [
                candidate
                for candidate in folder_listing.ordered_files(
                    folder, request.args.get("q", ""),
                    request.args.get("sort", 1), request.args.get("order", "asc"))
                if os.path.splitext(candidate.lower())[1] in IMAGE_EXT
            ]
        except OSError:
            sequence = []
        if name not in sequence:
            # Opened from somewhere other than this folder's listing (or the
            # search text excludes it): show the image on its own rather
            # than failing.
            sequence = [name]
        position = sequence.index(name)
        total = len(sequence)

        # The listing context travels with the viewer so the back button and
        # every step land on the same listing page the image came from.
        context = {
            "dir": index, "path": path,
            "page": request.args.get("page", 1),
            "per_page": request.args.get("per_page", 100),
            "q": request.args.get("q", ""),
            "sort": request.args.get("sort", 1),
            "order": request.args.get("order", "asc"),
        }
        back_url = "/?" + urllib.parse.urlencode(context)

        def viewer_url(target):
            return ("/view_image?" + urllib.parse.urlencode(context)
                    + "&name=" + urllib.parse.quote_from_bytes(os.fsencode(target)))

        prev_url = viewer_url(sequence[position - 1]) if position > 0 else ""
        next_url = viewer_url(sequence[position + 1]) if position + 1 < total else ""
        if prev_url:
            prev_html = (f"<a href='{html.escape(prev_url, quote=True)}' "
                         "aria-label='Previous image'>&larr;</a>")
        else:
            prev_html = "<span class='disabled' aria-disabled='true'>&larr;</span>"
        if next_url:
            next_html = (f"<a href='{html.escape(next_url, quote=True)}' "
                         "aria-label='Next image'>&rarr;</a>")
        else:
            next_html = "<span class='disabled' aria-disabled='true'>&rarr;</span>"
        back_html = (f"<a class='listing' href='{html.escape(back_url, quote=True)}'>"
                     "Back to listing</a>")

        # One click, no confirmation (Paul's call): the Delete button posts
        # to /delete_image carrying this page's exact context, and that route
        # lands the viewer on the neighbouring image. The name goes through
        # _display_name so an undecodable filename degrades to a listing
        # redirect there instead of breaking this page's encoding.
        delete_fields = {**context, "name": _display_name(name)}
        delete_inputs = "".join(
            f"<input type='hidden' name='{key}' "
            f"value='{html.escape(str(value), quote=True)}'>"
            for key, value in delete_fields.items()
        )
        delete_html = (
            "<form method='post' action='/delete_image'>"
            f"<input type='hidden' name='csrf_token' value='{generate_csrf()}'>"
            + delete_inputs
            + "<button type='submit' class='delete'>Delete</button></form>"
        )

        # Second bar: the move target and the Move button (Paul's design:
        # pick the target once, then move many pictures, one tap each).
        # The Target button walks the folder space in /pick_move_target and
        # shows the remembered destination's name once one is set; Move
        # posts to /move_image and stays disabled until a target exists.
        picker_url = (
            "/pick_move_target?" + urllib.parse.urlencode(context)
            + "&name=" + urllib.parse.quote_from_bytes(os.fsencode(name))
        )
        target = move_target()
        if target is not None:
            target_title = DIRECTORIES[target[0]].name + (
                " / " + target[1] if target[1] else ""
            )
            target_html = (
                f"<a class='target' href='{html.escape(picker_url, quote=True)}' "
                f"title='{html.escape(_display_name(target_title), quote=True)}'>"
                f"Target: {html.escape(_display_name(move_target_label(*target)))}</a>"
            )
        else:
            target_html = (
                f"<a class='target' href='{html.escape(picker_url, quote=True)}'>"
                "Select target folder</a>"
            )
        move_inputs = "".join(
            f"<input type='hidden' name='{key}' "
            f"value='{html.escape(str(value), quote=True)}'>"
            for key, value in delete_fields.items()
        )
        move_disabled = "" if target is not None else " disabled"
        move_html = (
            "<form method='post' action='/move_image'>"
            f"<input type='hidden' name='csrf_token' value='{generate_csrf()}'>"
            + move_inputs
            + f"<button type='submit' class='move'{move_disabled}>Move</button></form>"
        )
        # New Folder sits beside Move while a target is set (Paul's
        # design): create a sibling of the target folder without leaving
        # the picture. The submit handler below prompts for the name —
        # the same prompt-then-post shape as the listing's newFolder(),
        # which posts to /mkdir — and /new_target_folder does the rest.
        new_folder_html = ""
        if target is not None:
            new_folder_html = (
                "<form method='post' action='/new_target_folder' "
                "onsubmit='return newTargetFolder(this)'>"
                f"<input type='hidden' name='csrf_token' value='{generate_csrf()}'>"
                + move_inputs
                + "<input type='hidden' name='folder_name' value=''>"
                + "<button type='submit' class='newfolder'>New Folder</button></form>"
            )
        move_bar = f"<nav class='viewer-bar'>{target_html}{new_folder_html}{move_html}</nav>"

        display = _display_name(name)
        encoded_name = urllib.parse.quote_from_bytes(os.fsencode(name))
        if path:
            raw_url = f"{directory.url}/{urllib.parse.quote(path)}/{encoded_name}"
        else:
            raw_url = f"{directory.url}/{encoded_name}"
        script = (
            "<script>const PREV_URL = " + json.dumps(prev_url)
            + ", NEXT_URL = " + json.dumps(next_url) + ";"
            "document.addEventListener('keydown', function (event) {"
            " if (event.key === 'ArrowLeft' && PREV_URL) location.href = PREV_URL;"
            " if (event.key === 'ArrowRight' && NEXT_URL) location.href = NEXT_URL;"
            " });"
            "function newTargetFolder(form) {"
            " var folder = prompt('Folder name:');"
            " if (!folder) return false;"
            " form.elements['folder_name'].value = folder;"
            " return true;"
            "}</script>"
        )
        return (
            "<!DOCTYPE html>\n<html lang='en'><head><meta charset='utf-8'>"
            f"<title>{html.escape(display)}</title>"
            f"<style>{_IMAGE_VIEW_CSS}</style></head><body>"
            f"<div class='viewer-caption'>{html.escape(display)}"
            f" <span class='position'>&middot; Image {position + 1} of {total}</span>"
            f" &middot; <a href='{html.escape(raw_url, quote=True)}'>Open raw file</a></div>"
            f"<main class='viewer-main'><img src='{html.escape(raw_url, quote=True)}' "
            f"alt='{html.escape(display, quote=True)}'></main>"
            f"<nav class='viewer-bar'>{prev_html}{back_html}{delete_html}{next_html}</nav>"
            + move_bar
            + script
            + "</body></html>"
        )

    @app.route("/delete_image", methods=["POST"])
    def delete_image():
        """Delete the image the viewer is showing, then show its neighbour.

        Posted by the viewer page's Delete button — one click, no
        confirmation. Validation mirrors /view_image exactly (same directory
        access, path, and image-extension checks) and the removal mirrors
        the listing's /delete, operation-log entry included, so the viewer
        can only ever delete what the user could already delete from the
        listing. The landing spot is computed from ordered_files() before
        the file goes, stepping through the same sequence the viewer was
        showing: the next image if there is one, else the previous one,
        else the exact listing page the viewer was opened from.
        """
        index = safe_dir_index(request.form.get("dir"), DIRECTORIES, default=-1)
        if index is None or not user_can_access_directory(DIRECTORIES[index], session.get("groups", [])):
            abort(403)
        path = request.form.get("path", "")
        name = request.form.get("name", "")
        if not is_safe_path(path) or not name or "/" in name or "\\" in name:
            abort(400)
        if os.path.splitext(name.lower())[1] not in IMAGE_EXT:
            abort(400)
        directory = DIRECTORIES[index]
        full_path = safe_join(directory.root, os.path.join(path, name) if path else name)
        if full_path is None:
            abort(400)

        # The listing context travels back with the delete, so the landing
        # page's own back button still returns to the identical listing.
        context = {
            "dir": index, "path": path,
            "page": request.form.get("page", 1),
            "per_page": request.form.get("per_page", 100),
            "q": request.form.get("q", ""),
            "sort": request.form.get("sort", 1),
            "order": request.form.get("order", "asc"),
        }
        back_url = "/?" + urllib.parse.urlencode(context)

        if not os.path.isfile(full_path):
            # Deleted (or replaced by something else) since the viewer
            # opened it: land on the listing instead of erroring.
            return redirect(back_url)

        folder = safe_join(directory.root, path)
        if folder is None:
            abort(400)
        try:
            sequence = [
                candidate
                for candidate in folder_listing.ordered_files(
                    folder, context["q"], context["sort"], context["order"])
                if os.path.splitext(candidate.lower())[1] in IMAGE_EXT
            ]
        except OSError:
            sequence = []
        if name not in sequence:
            sequence = [name]
        position = sequence.index(name)
        successor = sequence[position + 1] if position + 1 < len(sequence) else None
        predecessor = sequence[position - 1] if position > 0 else None

        try:
            if os.path.isdir(full_path):
                shutil.rmtree(full_path)
            else:
                os.remove(full_path)
        except FileNotFoundError:
            return redirect(back_url)
        except OSError as error:
            operation_log.record(session.get("username"), "delete", "failed",
                                 source=full_path, item=name, detail=str(error))
            return warn_and_redirect(CSS_JS, f"Delete failed: {error}", index, path)
        operation_log.record(session.get("username"), "delete", "complete",
                             source=full_path, item=name)

        target = successor if successor is not None else predecessor
        if target is None:
            return redirect(back_url)
        return redirect(
            "/view_image?" + urllib.parse.urlencode(context)
            + "&name=" + urllib.parse.quote_from_bytes(os.fsencode(target))
        )

    @app.route("/pick_move_target")
    def pick_move_target():
        """Walk the folder space to choose the viewer's move target.

        Behind the viewer bar's Target button: descend into folders, go
        back up, switch directory roots, then claim the folder on screen
        with "Use this folder" (which posts to /set_move_target). Cancel
        returns to the same picture with the target unchanged. The walk
        only ever offers directories the current user can access, checked
        the same way /view_image checks its own directory, and every step
        re-validates the walk position, so a hand-built URL cannot escape
        the configured roots. With no position given, the walk starts at
        the remembered target when one is set (so re-picking starts from
        the current choice), else at the folder holding the picture.
        """
        index = safe_dir_index(request.args.get("dir"), DIRECTORIES, default=-1)
        if index is None or not user_can_access_directory(DIRECTORIES[index], session.get("groups", [])):
            abort(403)
        path = request.args.get("path", "")
        name = request.args.get("name", "")
        if not is_safe_path(path) or not name or "/" in name or "\\" in name:
            abort(400)
        if os.path.splitext(name.lower())[1] not in IMAGE_EXT:
            abort(400)
        context = {
            "dir": index, "path": path,
            "page": request.args.get("page", 1),
            "per_page": request.args.get("per_page", 100),
            "q": request.args.get("q", ""),
            "sort": request.args.get("sort", 1),
            "order": request.args.get("order", "asc"),
        }
        viewer_url = viewer_url_for(context, name)

        if request.args.get("dest_dir") is None:
            remembered = move_target()
            if remembered is not None:
                dest_index, dest_path = remembered
            else:
                dest_index, dest_path = index, path
        else:
            dest_index = safe_dir_index(request.args.get("dest_dir"), DIRECTORIES, default=-1)
            if dest_index is None:
                abort(400)
            dest_path = request.args.get("dest_path", "")
        if not user_can_access_directory(DIRECTORIES[dest_index], session.get("groups", [])):
            abort(403)
        if not is_safe_path(dest_path):
            abort(400)
        dest_root = DIRECTORIES[dest_index].root
        dest_folder = safe_join(dest_root, dest_path)
        if dest_folder is None or not os.path.isdir(dest_folder):
            # The remembered or requested position is gone (deleted since
            # it was picked, or never valid): restart the walk at that
            # directory's root instead of erroring out of the picker.
            dest_path = ""
            dest_folder = safe_join(dest_root, "")
            if dest_folder is None or not os.path.isdir(dest_folder):
                abort(400)
        try:
            entries = sorted(
                entry for entry in os.listdir(dest_folder)
                if not entry.startswith(".")
                and os.path.isdir(os.path.join(dest_folder, entry))
                and safe_join(dest_root, f"{dest_path}/{entry}".strip("/")) is not None
            )
        except OSError as error:
            return warn_and_redirect(CSS_JS, f"Cannot list: {error}", index, path)

        def picker_url(next_index, next_path):
            url = (
                "/pick_move_target?" + urllib.parse.urlencode(context)
                + "&name=" + urllib.parse.quote_from_bytes(os.fsencode(name))
                + "&dest_dir=" + str(next_index)
            )
            if next_path:
                url += "&dest_path=" + urllib.parse.quote_from_bytes(os.fsencode(next_path))
            return url

        roots_html = "".join(
            f"<a href='{html.escape(picker_url(other, ''), quote=True)}'>"
            f"{html.escape(DIRECTORIES[other].name)}</a>"
            for other, directory in enumerate(DIRECTORIES)
            if user_can_access_directory(directory, session.get("groups", []))
        )
        breadcrumb = (
            f"<a href='{html.escape(picker_url(dest_index, ''), quote=True)}'>"
            f"{html.escape(DIRECTORIES[dest_index].name)}</a>"
        )
        if dest_path:
            cumulative = ""
            for part in dest_path.split("/"):
                cumulative = part if not cumulative else f"{cumulative}/{part}"
                breadcrumb += (
                    " / "
                    f"<a href='{html.escape(picker_url(dest_index, cumulative), quote=True)}'>"
                    f"{html.escape(_display_name(part))}</a>"
                )
        up_html = ""
        if dest_path:
            parent = dest_path.rsplit("/", 1)[0] if "/" in dest_path else ""
            up_html = (
                f"<a class='up' href='{html.escape(picker_url(dest_index, parent), quote=True)}'>"
                "&uarr; Up</a>"
            )
        folders_html = "".join(
            f"<a class='folder' href='{html.escape(picker_url(dest_index, f'{dest_path}/{entry}'.strip('/')), quote=True)}'>"
            f"&#128193; {html.escape(_display_name(entry))}</a>"
            for entry in entries
        )
        if not folders_html:
            folders_html = "<span class='pick-empty'>No subfolders here.</span>"

        select_fields = {
            **context, "name": _display_name(name),
            "dest_dir": dest_index, "dest_path": dest_path,
        }
        select_inputs = "".join(
            f"<input type='hidden' name='{key}' "
            f"value='{html.escape(str(value), quote=True)}'>"
            for key, value in select_fields.items()
        )
        select_html = (
            "<form method='post' action='/set_move_target'>"
            f"<input type='hidden' name='csrf_token' value='{generate_csrf()}'>"
            + select_inputs
            + "<button type='submit'>Use this folder</button></form>"
        )
        now_in = DIRECTORIES[dest_index].name + (
            " / " + _display_name(dest_path) if dest_path else ""
        )
        return (
            "<!DOCTYPE html>\n<html lang='en'><head><meta charset='utf-8'>"
            f"<title>Move target for {html.escape(_display_name(name))}</title>"
            f"<style>{_TARGET_PICK_CSS}</style></head><body>"
            "<div class='pick-wrap'>"
            f"<div class='pick-title'>Move target for "
            f"{html.escape(_display_name(name))}</div>"
            f"<div class='pick-now'>Now in: {html.escape(now_in)}</div>"
            f"<div class='pick-row'>{breadcrumb}{up_html}</div>"
            "<div class='pick-label'>Folders</div>"
            f"<div class='pick-row'>{folders_html}</div>"
            "<div class='pick-label'>Directories</div>"
            f"<div class='pick-row'>{roots_html}</div>"
            f"<div class='pick-use'>{select_html}</div>"
            f"<div class='pick-cancel'><a href='{html.escape(viewer_url, quote=True)}'>"
            "Cancel — back to the picture</a></div>"
            "</div>"
            "</body></html>"
        )

    @app.route("/set_move_target", methods=["POST"])
    def set_move_target():
        """Remember the folder the picker claimed, then return to the
        picture. Validation mirrors /view_image for the picture's own
        context and the listing pickers' checks for the destination."""
        index = safe_dir_index(request.form.get("dir"), DIRECTORIES, default=-1)
        if index is None or not user_can_access_directory(DIRECTORIES[index], session.get("groups", [])):
            abort(403)
        path = request.form.get("path", "")
        name = request.form.get("name", "")
        if not is_safe_path(path) or not name or "/" in name or "\\" in name:
            abort(400)
        if os.path.splitext(name.lower())[1] not in IMAGE_EXT:
            abort(400)
        context = {
            "dir": index, "path": path,
            "page": request.form.get("page", 1),
            "per_page": request.form.get("per_page", 100),
            "q": request.form.get("q", ""),
            "sort": request.form.get("sort", 1),
            "order": request.form.get("order", "asc"),
        }
        dest_index = safe_dir_index(request.form.get("dest_dir"), DIRECTORIES, default=-1)
        if dest_index is None:
            abort(400)
        if not user_can_access_directory(DIRECTORIES[dest_index], session.get("groups", [])):
            abort(403)
        dest_path = request.form.get("dest_path", "")
        if not is_safe_path(dest_path):
            abort(400)
        dest_folder = safe_join(DIRECTORIES[dest_index].root, dest_path)
        if dest_folder is None:
            abort(400)
        if not os.path.isdir(dest_folder):
            return warn_and_redirect(
                CSS_JS, "That folder no longer exists; pick another target.",
                index, path)
        session["move_target_dir"] = dest_index
        session["move_target_path"] = dest_path
        return redirect(viewer_url_for(context, name))

    @app.route("/move_image", methods=["POST"])
    def move_image():
        """Move the viewer's image to the remembered target folder.

        Posted by the viewer bar's Move button — one tap per picture, no
        confirmation, landing on the neighbouring image exactly like
        /delete_image. The listing's own move (/move_do) runs through the
        background job queue, whose one-active-job-per-destination guard
        would refuse the second of two quick moves to the same target, so
        the viewer performs the move in-request like /delete_image mirrors
        /delete — but with /move_do's own validation and outcomes: the
        same safe-path checks, a name collision at the destination refused
        (never overwritten, never renamed) with the same "move"/"failed"
        operation-log entry it writes, and a "move"/"complete" entry on
        success. The remembered target is re-validated at move time; a
        target that has vanished or become inaccessible refuses with a
        warning and leaves both the picture and the remembered target
        untouched, so a temporarily missing folder costs one warning,
        not the selection.
        """
        index = safe_dir_index(request.form.get("dir"), DIRECTORIES, default=-1)
        if index is None or not user_can_access_directory(DIRECTORIES[index], session.get("groups", [])):
            abort(403)
        path = request.form.get("path", "")
        name = request.form.get("name", "")
        if not is_safe_path(path) or not name or "/" in name or "\\" in name:
            abort(400)
        if os.path.splitext(name.lower())[1] not in IMAGE_EXT:
            abort(400)
        directory = DIRECTORIES[index]
        full_path = safe_join(directory.root, os.path.join(path, name) if path else name)
        if full_path is None:
            abort(400)

        context = {
            "dir": index, "path": path,
            "page": request.form.get("page", 1),
            "per_page": request.form.get("per_page", 100),
            "q": request.form.get("q", ""),
            "sort": request.form.get("sort", 1),
            "order": request.form.get("order", "asc"),
        }
        back_url = "/?" + urllib.parse.urlencode(context)

        if not os.path.isfile(full_path):
            # Moved or deleted since the viewer opened it: land on the
            # listing instead of erroring.
            return redirect(back_url)

        target = move_target()
        if target is None:
            return warn_and_return_to_viewer(
                "No target folder selected yet — tap “Select target folder” first.",
                context, name)
        dest_index, dest_path = target
        if not user_can_access_directory(DIRECTORIES[dest_index], session.get("groups", [])):
            return warn_and_return_to_viewer(
                "The target folder is no longer available to you — pick another target.",
                context, name)
        dest_root = DIRECTORIES[dest_index].root
        dest_folder = safe_join(dest_root, dest_path)
        if dest_folder is None or not os.path.isdir(dest_folder):
            return warn_and_return_to_viewer(
                "The target folder no longer exists — pick another target.",
                context, name)
        dest_full = safe_join(dest_root, dest_path, name)
        if dest_full is None:
            abort(400)

        folder = safe_join(directory.root, path)
        if folder is None:
            abort(400)
        try:
            sequence = [
                candidate
                for candidate in folder_listing.ordered_files(
                    folder, context["q"], context["sort"], context["order"])
                if os.path.splitext(candidate.lower())[1] in IMAGE_EXT
            ]
        except OSError:
            sequence = []
        if name not in sequence:
            sequence = [name]
        position = sequence.index(name)
        successor = sequence[position + 1] if position + 1 < len(sequence) else None
        predecessor = sequence[position - 1] if position > 0 else None

        if os.path.lexists(dest_full):
            operation_log.record(session.get("username"), "move", "failed",
                                 source=full_path, destination=dest_full,
                                 item=name, detail="Destination already exists")
            return warn_and_return_to_viewer(
                f"{_display_name(name)} already exists in the target folder — it was not moved.",
                context, name)
        try:
            shutil.move(full_path, dest_full)
        except OSError as error:
            operation_log.record(session.get("username"), "move", "failed",
                                 source=full_path, destination=dest_full,
                                 item=name, detail=str(error))
            return warn_and_return_to_viewer(
                f"Move failed: {error}", context, name)
        operation_log.record(session.get("username"), "move", "complete",
                             source=full_path, destination=dest_full, item=name)

        target_name = successor if successor is not None else predecessor
        if target_name is None:
            return redirect(back_url)
        return redirect(viewer_url_for(context, target_name))

    @app.route("/new_target_folder", methods=["POST"])
    def new_target_folder():
        """Create a folder beside the viewer's move target and select it.

        Posted by the viewer bar's New Folder button (Paul's design): the
        new folder is created as a SIBLING of the remembered target —
        inside the same parent folder — never inside the target itself,
        and on success it becomes the remembered target, so the next Move
        taps land in it without leaving the picture. Validation mirrors
        /move_image for the picture and the destination, and the creation
        mirrors the listing's /mkdir (the same is_safe_segment name rule,
        the same "mkdir" operation-log entries). Every refusal warns and
        returns to the same picture with the remembered target untouched,
        like /move_image's refusals. The viewer's target is always one of
        the local configured directories — the picker only walks those —
        so creation is a plain local mkdir; remote destinations belong to
        the listing's transfer machinery and can never be a viewer target.
        """
        index = safe_dir_index(request.form.get("dir"), DIRECTORIES, default=-1)
        if index is None or not user_can_access_directory(DIRECTORIES[index], session.get("groups", [])):
            abort(403)
        path = request.form.get("path", "")
        name = request.form.get("name", "")
        if not is_safe_path(path) or not name or "/" in name or "\\" in name:
            abort(400)
        if os.path.splitext(name.lower())[1] not in IMAGE_EXT:
            abort(400)
        context = {
            "dir": index, "path": path,
            "page": request.form.get("page", 1),
            "per_page": request.form.get("per_page", 100),
            "q": request.form.get("q", ""),
            "sort": request.form.get("sort", 1),
            "order": request.form.get("order", "asc"),
        }

        target = move_target()
        if target is None:
            return warn_and_return_to_viewer(
                "No target folder selected yet — tap “Select target folder” first.",
                context, name)
        dest_index, dest_path = target
        if not user_can_access_directory(DIRECTORIES[dest_index], session.get("groups", [])):
            return warn_and_return_to_viewer(
                "The target folder is no longer available to you — pick another target.",
                context, name)
        dest_root = DIRECTORIES[dest_index].root
        dest_folder = safe_join(dest_root, dest_path)
        if dest_folder is None or not os.path.isdir(dest_folder):
            return warn_and_return_to_viewer(
                "The target folder no longer exists — pick another target.",
                context, name)

        folder_name = request.form.get("folder_name", "") or ""
        parent_path = dest_path.rsplit("/", 1)[0] if "/" in dest_path else ""
        if not is_safe_segment(folder_name):
            operation_log.record(session.get("username"), "mkdir", "failed",
                                 destination=dest_folder, item=folder_name,
                                 detail="Invalid folder name")
            return warn_and_return_to_viewer(
                "That is not a valid folder name.", context, name)
        new_dir = safe_join(dest_root, parent_path, folder_name)
        if new_dir is None:
            abort(400)
        try:
            os.makedirs(new_dir, exist_ok=False)
        except FileExistsError:
            operation_log.record(session.get("username"), "mkdir", "failed",
                                 destination=new_dir, item=folder_name,
                                 detail="Folder already exists")
            return warn_and_return_to_viewer(
                f"{_display_name(folder_name)} already exists beside the target "
                "folder — the target was not changed.",
                context, name)
        except OSError as error:
            operation_log.record(session.get("username"), "mkdir", "failed",
                                 destination=new_dir, item=folder_name,
                                 detail=str(error))
            return warn_and_return_to_viewer(
                f"Could not create the folder: {error}", context, name)
        operation_log.record(session.get("username"), "mkdir", "complete",
                             destination=new_dir, item=folder_name)

        session["move_target_dir"] = dest_index
        session["move_target_path"] = f"{parent_path}/{folder_name}".strip("/")
        return redirect(viewer_url_for(context, name))

    @app.route("/")
    def index():
        user_groups = session.get("groups", [])
        available_indices = [
            index for index, directory in enumerate(DIRECTORIES)
            if user_can_access_directory(directory, user_groups)
        ]
        if not available_indices:
            abort(403, "Your account is not assigned to any directories.")
        dir_index = safe_dir_index(
            request.args.get("dir"), DIRECTORIES, default=available_indices[0]
        )
        if dir_index is None or dir_index not in available_indices:
            abort(403)

        path = request.args.get("path", "")
        if not is_safe_path(path):
            return warn_and_redirect(CSS_JS, "Invalid path. Dot-walk is not allowed.",
                                     dir_index, "")

        root_dir, base_url = DIRECTORIES[dir_index]
        full_path = safe_join(root_dir, path)
        if full_path is None:
            return warn_and_redirect(CSS_JS, "Path escapes the allowed root.",
                                     dir_index, "")

        try:
            listing = folder_listing.page(full_path, request.args.get("page", 1), request.args.get("per_page", 100),
                                          request.args.get("q", ""), request.args.get("sort", 1), request.args.get("order", "asc"))
            entries = listing["entries"]
        except (FileNotFoundError, NotADirectoryError) as e:
            # The requested child no longer exists (or was replaced by a file).
            # Redirecting to the same path would repeat this error forever, so
            # recover at the selected directory's root instead.
            return warn_and_redirect(CSS_JS, f"Cannot list directory: {e}",
                                     dir_index, "")
        except PermissionError as e:
            return warn_and_redirect(CSS_JS, f"Cannot list directory: {e}",
                                     dir_index, path)

        # Build rows + compute stats
        rows = []
        total_size = 0
        dir_count = 0
        file_count = 0

        for entry in entries:
            name = entry["name"]
            # Some Unix filesystems expose non-UTF-8 filename bytes as surrogate
            # code points. Encode links from the original filesystem bytes, but
            # use replacement characters anywhere text is rendered as UTF-8.
            encoded = urllib.parse.quote_from_bytes(os.fsencode(name))
            display_name = _display_name(name)
            is_dir = entry["is_dir"]
            ext = os.path.splitext(name.lower())[1]

            if is_dir:
                dir_count += 1
            else:
                file_count += 1

            size_display = ""
            size_raw = 0
            mtime_display = ""
            try:
                st = entry["stat"]
                if st is None:
                    raise OSError("Metadata unavailable")
                size_raw = st.st_size
                if not is_dir:
                    total_size += size_raw
                    size_display = format_size(size_raw)
                mtime_display = time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))
            except OSError:
                size_display = "?"
                mtime_display = "?"

            preview_html = ""
            if not is_dir and ext in IMAGE_EXT:
                if path:
                    img_url = f"{base_url}/{urllib.parse.quote(path)}/{encoded}"
                else:
                    img_url = f"{base_url}/{encoded}"
                # Clicking the preview opens the full-size viewer; the
                # listing's page/search/sort travel along so the viewer's
                # back button returns to this exact listing page.
                view_params = (
                    f"dir={dir_index}&path={urllib.parse.quote(path)}&name={encoded}"
                    f"&page={listing['page']}&per_page={listing['page_size']}"
                    f"&q={urllib.parse.quote(listing['query'])}"
                    f"&sort={listing['sort']}&order={listing['order']}"
                )
                preview_html = (
                    f"<a href='/view_image?{view_params}' title='View full size'>"
                    f"<img class='preview-img' src='{img_url}' loading='lazy'></a>"
                )

            if is_dir:
                new_path = f"{path}/{name}".strip("/")
                encoded_path = urllib.parse.quote_from_bytes(os.fsencode(new_path))
                open_link = f"/?dir={dir_index}&path={encoded_path}"
                rel = ""
            elif ext in IMAGE_EXT:
                # The filename opens the same full-size viewer as the
                # preview thumbnail, reusing its view_params; the raw file
                # stays one click away from the viewer's caption.
                open_link = f"/view_image?{view_params}"
                rel = ""
            else:
                if path:
                    open_link = f"{base_url}/{urllib.parse.quote(path)}/{encoded}"
                else:
                    open_link = f"{base_url}/{encoded}"
                rel = " rel='noopener noreferrer'"

            move_link = (
                f"/move?src_dir={dir_index}"
                f"&src_path={urllib.parse.quote(path)}"
                f"&src_name={encoded}"
            )
            copy_link = (
                f"/copy?src_dir={dir_index}"
                f"&src_path={urllib.parse.quote(path)}"
                f"&src_name={encoded}"
            )
            delete_link = (
                f"/delete?dir={dir_index}"
                f"&path={urllib.parse.quote(path)}"
                f"&name={encoded}"
            )
            is_archive = ext in EXTRACTABLE_EXT or (
                name.lower().endswith(".tar.gz")
            )
            extract_link = ""
            if is_archive:
                extract_params = (
                    f"dir={dir_index}&path={urllib.parse.quote(path)}&name={encoded}"
                )
                extract_link = (
                    " / <a href='#' "
                    f"onclick=\"postAction('/extract','{extract_params}'); return false\">"
                    "Extract</a>"
                )

            convert_link = ""
            if sys.platform.startswith("linux") and not is_dir and ext in {".avi", ".mpg", ".mpeg", ".mkv", ".wmv"}:
                convert_link = (
                    f" / <a href='#' class='convert-link' "
                    f"data-name='{html.escape(display_name, quote=True)}' "
                    f"onclick='convertVideo(this); return false'>Convert to MP4</a>"
                )

            view_html_link = ""
            if not is_dir and ext == ".md":
                view_params = (
                    f"dir={dir_index}&path={urllib.parse.quote(path)}&name={encoded}"
                )
                view_html_link = (
                    f" / <a href='/view_html?{view_params}'>View as HTML</a>"
                )

            edit_link = ""
            if not is_dir and text_edit.qualifies(name, size_raw):
                edit_params = (
                    f"dir={dir_index}&path={urllib.parse.quote(path)}&name={encoded}"
                )
                edit_link = f" / <a href='/edit_text?{edit_params}'>Edit</a>"

            actions_html = (
                f"<a href='{move_link}'>Move</a> / "
                f"<a href='{copy_link}'>Copy</a> / "
                f"<a href='#' onclick=\"if(confirm('Delete this item?')) postAction('/delete','{delete_link.split('?', 1)[1]}'); return false\">Delete</a> / "
                f"<a href='#' class='rename-link' "
                f"data-name='{html.escape(display_name, quote=True)}' "
                f"data-encoded='{encoded}' "
                f"onclick='startRename(this); return false'>Rename</a>"
                f"{edit_link}"
                f"{extract_link}"
                f"{convert_link}"
                f"{view_html_link}"
            )

            row_class = classify_row(name, is_dir)
            row_attr = f" class='{row_class}'" if row_class else ""
            icon = get_icon(name, is_dir)

            rows.append({
                "encoded": encoded,
                "name": name,
                "display_name": display_name,
                "is_dir": is_dir,
                "size_display": size_display,
                "size_raw": size_raw,
                "mtime_display": mtime_display,
                "preview_html": preview_html,
                "open_link": open_link,
                "rel": rel,
                "actions_html": actions_html,
                "row_attr": row_attr,
                "icon": icon,
            })

        # Add a ".." parent row when not at the root
        if path:
            parent = "/".join(path.split("/")[:-1])
            rows.insert(0, {
                "encoded": "..",
                "name": "..",
                "display_name": "..",
                "is_dir": True,
                "size_display": "",
                "size_raw": 0,
                "mtime_display": "",
                "preview_html": "",
                "open_link": f"/?dir={dir_index}&path={urllib.parse.quote(parent)}",
                "rel": "",
                "actions_html": "",
                "row_attr": " class='row-parent'",
                "icon": "⬆️",
            })

        # Breadcrumbs
        root_label = os.path.basename(root_dir.rstrip("/")) or root_dir
        breadcrumb_html = (
            f"<a href='/?dir={dir_index}'>"
            f"{html.escape(root_label)}</a>"
        )
        if path:
            parts = path.split("/")
            cumulative_parts = []
            collapse = len(parts) > 4
            for i, part in enumerate(parts):
                cumulative_parts.append(part)
                if collapse and 0 < i < len(parts) - 2:
                    continue
                href = (f"/?dir={dir_index}"
                        f"&path={urllib.parse.quote('/'.join(cumulative_parts))}")
                breadcrumb_html += (
                    f" / <a href='{href}'>{html.escape(part)}</a>"
                )
            if collapse:
                full_display = "/".join(parts)
                breadcrumb_html = (
                    f"<a href='/?dir={dir_index}'>"
                    f"{html.escape(root_label)}</a>"
                    f" / <span title='{html.escape(full_display)}'>…</span>"
                    + breadcrumb_html.split("</a>", 1)[1]
                )

        # Directory tabs
        dir_tabs_html = ""
        for i, directory in enumerate(DIRECTORIES):
            if i not in available_indices:
                continue
            short = directory.name
            cls = "active" if i == dir_index else ""
            if dir_tabs_html:
                dir_tabs_html += "<span class='destination-separator' aria-hidden='true'>|</span>"
            dir_tabs_html += (
                f"<a class='{cls}' href='/?dir={i}'>"
                f"{html.escape(short)}</a>"
            )

        # Rows
        rows_html = ""
        for r in rows:
            is_dir_flag = "1" if r["is_dir"] else "0"
            rows_html += (
                f"<tr{r['row_attr']} data-name='{html.escape(r['display_name'])}' "
                f"data-isdir='{is_dir_flag}'>"
                f"<td><input type='checkbox' class='sel' {'disabled' if r['display_name'] == '..' else ''} "
                f"value='{html.escape(r['display_name'])}' "
                f"data-encoded='{r['encoded']}'></td>"
                f"<td class='filename' data-sort='{html.escape(r['display_name'].lower())}'>"
                f"<span class='icon'>{r['icon']}</span> "
                f"<a href='{r['open_link']}' {r['rel']} "
                f"title='{html.escape(r['display_name'], quote=True)}' "
                f"id='name_display_{r['encoded']}'>"
                f"{html.escape(r['display_name'])}</a>"
                f"<input id='name_input_{r['encoded']}' "
                f"data-encoded='{r['encoded']}' "
                f"style='display:none;width:200px;' "
                f"onkeydown='renameKey(event, this)'>"
                f"</td>"
                f"<td class='preview-col'>{r['preview_html']}</td>"
                f"<td class='size' data-sort='{r['size_raw']}'>{r['size_display']}</td>"
                f"<td class='mtime' data-sort='{html.escape(r['mtime_display'])}'>{r['mtime_display']}</td>"
                f"<td class='actions'>{r['actions_html']}</td>"
                "</tr>"
            )

        def page_url(number, query=None):
            return "/?" + urllib.parse.urlencode({"dir": dir_index, "path": path, "page": number,
                "per_page": listing["page_size"], "q": listing["query"] if query is None else query,
                "sort": listing["sort"], "order": listing["order"]})
        # Rendered above and below the table (see the return value), so it
        # must not contain ids; loadFolderTotals updates both copies by class.
        navigation = "<nav class='listing-navigation' aria-label='Folder pages'>"
        if listing["page"] > 1:
            navigation += f"<a href='{html.escape(page_url(listing['page'] - 1), quote=True)}'>Previous</a> "
        navigation += (f"<span>Page {listing['page']} of {listing['pages']} · "
                       f"Showing {listing['start']}–{listing['end']} of {listing['total']}"
                       + (" matches" if listing["query"] else " items") + "</span> ")
        if listing["page"] < listing["pages"]:
            navigation += f"<a href='{html.escape(page_url(listing['page'] + 1), quote=True)}'>Next</a> "
        if listing["query"]:
            navigation += f"<a href='{html.escape(page_url(1, ''), quote=True)}'>Clear search</a> "
        navigation += (f"<span>· {dir_count} folders · {file_count} files · "
                       f"{format_size(total_size)} in displayed files</span> "
                       "<button type='button' class='folder-totals-button' onclick='loadFolderTotals(this)'>"
                       "Calculate folder totals</button> "
                       "<span class='folder-totals' aria-live='polite'></span> ")
        fields = {"dir": dir_index, "path": path, "q": listing["query"],
                  "sort": listing["sort"], "order": listing["order"]}
        hidden_fields = "".join(f"<input type='hidden' name='{key}' value='{html.escape(str(value), quote=True)}'>"
                                for key, value in fields.items())
        navigation += ("<form method='get'>" + hidden_fields + "<label>Items per page <select name='per_page' onchange='this.form.submit()'>"
                       + "".join(f"<option value='{size}' {'selected' if size == listing['page_size'] else ''}>{size}</option>"
                                 for size in folder_listing.PAGE_SIZES) + "</select></label></form></nav>")
        search_fields = "".join(f"<input type='hidden' name='{key}' value='{html.escape(str(value), quote=True)}'>"
                               for key, value in {**fields, "per_page": listing["page_size"]}.items() if key != "q")
        external_sites_html = _external_sites_html()

        return (
            CSS_JS
            + "<div class='title-row'>"
            + f"<h1 class='app-title'>{html.escape(APP_TITLE)}</h1>"
            + external_sites_html + "</div>"
            + f"<div class='header'>"
               f"<span style='color:white;'>Select Directory:</span> "
               f"{dir_tabs_html}"
               f"<a class='header-link' href='/jobs'>Recent transfers</a>"
               f"<a class='header-link' href='/operations'>Operation log</a>"
               f"<a class='header-link' href='/configuration'>Configuration</a>"
               f"<span class='dark-toggle' onclick='toggleDark()'>🌓 Theme</span>"
               f"<form class='logout-form' method='post' action='/logout'>"
               f"<input type='hidden' name='csrf_token' value='{generate_csrf()}'>"
               f"<button class='logout-link' type='submit'>Log out</button></form>"
               f"</div>"
            + f"<div class='breadcrumbs'>{breadcrumb_html}</div>"
            + f"<input type='hidden' id='currentDir' value='{dir_index}'>"
            + f"<input type='hidden' id='currentPath' value='{html.escape(path, quote=True)}'>"
            + f"<input type='hidden' id='csrfToken' value='{generate_csrf()}'>"
            + worker_health.banner() + navigation
            + f"""
            <div id='uploadQueue' aria-live='polite'></div>

            <div class='toolbar'>
                <button class='toolbar-btn primary' onclick='newFolder()'>📁 New Folder</button>
                <button class='toolbar-btn' onclick='newTextFile()'>📄 New Text File</button>
                <button class='toolbar-btn' onclick='createArchiveDialog()'>🗜️ Archive</button>
                <button class='toolbar-btn danger' onclick='bulkDelete()'>🗑️ Delete Selected</button>
                <button class='toolbar-btn' onclick='bulkMove()'>📦 Move Selected</button>
                <div id='dropZone' role='button' tabindex='0' aria-controls='uploadInput'>⬆️ Drop files or click to upload</div>
                <input type='file' id='uploadInput' multiple />
                <form id='listingSearch' method='get' onsubmit='filterTable(event)'>
                    {search_fields}
                    <input id='searchInput' name='q' type='search' value='{html.escape(listing["query"], quote=True)}'
                           placeholder='Search this folder...' aria-label='Search all filenames in this folder'>
                    <button type='submit'>Search</button>
                </form>
            </div>

            <div id='textFilePanel' style='display:none; margin:10px 0;'>
                <div>
                    <input id='tfName' type='text' size='36'
                           placeholder='File name (e.g. notes.txt)' aria-label='New text file name'>
                </div>
                <div>
                    <textarea id='tfContent' rows='10' style='width:100%;' placeholder='Text content...'
                              aria-label='New text file content'></textarea>
                </div>
                <div>
                    <button class='toolbar-btn primary' onclick='submitTextFile()'>Create file</button>
                    <button class='toolbar-btn' onclick='cancelTextFile()'>Cancel</button>
                    <span>Created in the current folder with exactly this name; an existing name is refused, never overwritten.</span>
                </div>
            </div>

            <table class='table' id='fileTable'>
            <thead>
            <tr>
                <th><input type='checkbox' title='Select all items on this page' onclick='toggleAll(this)'></th>
                <th class='sortable' data-sort-col='1' onclick='sortTable(1)'>Name <span class='sort-indicator'></span></th>
                <th class='preview-col'>Preview</th>
                <th class='sortable size' data-sort-col='3' onclick='sortTable(3)'>Size <span class='sort-indicator'></span></th>
                <th class='sortable mtime' data-sort-col='4' onclick='sortTable(4)'>Modified <span class='sort-indicator'></span></th>
                <th>Actions</th>
            </tr>
            </thead>
            <tbody>
            {rows_html}
            </tbody>
            </table>
            <div class='statusbar' id='statusbar'>Selection is limited to this page.</div>
            <div id='jobsPanel'></div>
            """
            + navigation.replace("aria-label='Folder pages'", "aria-label='Folder pages, bottom'", 1)
            + _inline_scripts()
        )


def _inline_scripts():
    return """
<script>
// -----------------------------------------------------------------
// State
// -----------------------------------------------------------------
const STATE_KEY = 'fileBrowserState';
const JOB_KEY = 'activeFileJobs';
const csrfToken = document.getElementById('csrfToken').value;

function csrfFetch(url, options = {}) {
    const headers = new Headers(options.headers || {});
    headers.set('X-CSRFToken', csrfToken);
    return fetch(url, {...options, headers});
}

function postAction(url, queryString) {
    const form = document.createElement('form');
    form.method = 'POST';
    form.action = url;
    const values = new URLSearchParams(queryString);
    values.set('csrf_token', csrfToken);
    for (const [name, value] of values) {
        const input = document.createElement('input');
        input.type = 'hidden'; input.name = name; input.value = value;
        form.appendChild(input);
    }
    document.body.appendChild(form);
    form.submit();
}
// A corrupt saved preference must not prevent the rest of the page (including
// New Folder) from initializing.
let state = {};
try {
    const savedState = JSON.parse(localStorage.getItem(STATE_KEY) || '{}');
    if (savedState && typeof savedState === 'object') state = savedState;
} catch (e) {}
if (state.darkMode) document.documentElement.classList.add('dark-mode');

function saveState() {
    localStorage.setItem(STATE_KEY, JSON.stringify(state));
}

function activeJobs() {
    try {
        const jobs = JSON.parse(localStorage.getItem(JOB_KEY) || '[]');
        return Array.isArray(jobs) ? jobs : [];
    } catch (e) { return []; }
}

function saveJobs(jobs) {
    // Persist identifiers only; names and errors are fetched with owner checks.
    const active = jobs.filter(job => !['complete', 'failed', 'cancelled'].includes(job.status));
    const recent = jobs.filter(job => ['complete', 'failed', 'cancelled'].includes(job.status)).slice(-10);
    localStorage.setItem(JOB_KEY, JSON.stringify([...active, ...recent].map(
        ({job_id, operation, status}) => ({job_id, operation, status})
    )));
}

function rememberJob(job) {
    const jobs = activeJobs().filter(item => item.job_id !== job.job_id);
    jobs.push(job);
    saveJobs(jobs);
}

function forgetJob(jobId) {
    saveJobs(activeJobs().filter(item => item.job_id !== jobId));
    document.getElementById('job_' + jobId)?.remove();
}

function showJob(job) {
    const panel = document.getElementById('jobsPanel');
    if (!panel) return;
    let row = document.getElementById('job_' + job.job_id);
    if (!row) {
        row = document.createElement('div');
        row.id = 'job_' + job.job_id;
        row.className = 'job-status';
        panel.appendChild(row);
    }
    const total = Number(job.bytes_total || 0);
    const completed = Number(job.bytes_completed || 0);
    const percent = total > 0 ? Math.min(100, Math.round(completed * 100 / total)) : null;
    row.textContent = `${(job.operation || 'job').replaceAll('_', ' ')}: ${job.status}` +
        (job.progress_unit === 'items' ? ` (${completed}/${total} items)` :
            (percent === null ? '' : ` (${percent}%)`)) + ' ';
    if (job.status === 'pending' && job.queue_position != null) {
        row.appendChild(document.createTextNode(`Queued #${job.queue_position} · ${job.jobs_ahead} job(s) ahead. `));
    }
    if (job.cancellation_requested && job.status === 'running') {
        row.appendChild(document.createTextNode('Cancellation requested. '));
    }
    if (job.error) row.appendChild(document.createTextNode(job.error + ' '));
    if (job.bytes_per_second) {
        const eta = job.seconds_remaining == null ? '' : ` · about ${Math.ceil(job.seconds_remaining)}s left`;
        row.appendChild(document.createTextNode(`${formatBytes(job.bytes_per_second)}/s${eta} `));
    }
    if (job.remote_partial_path && ['failed', 'cancelled'].includes(job.status)) {
        row.appendChild(document.createTextNode('Partial remote copy: ' + job.remote_partial_path + ' '));
    }
    const itemTotal = ['completed_names', 'failed_names', 'remaining_names']
        .reduce((sum, key) => sum + (Array.isArray(job[key]) ? job[key].length : 0), 0);
    for (const [label, key] of [['Completed', 'completed_names'], ['Failed', 'failed_names'], ['Remaining', 'remaining_names']]) {
        // Skip empty sections, and skip the lists entirely for a one-item
        // job (e.g. a single-file conversion): the status line and the
        // in-progress name already say everything there is to say.
        if (!Array.isArray(job[key]) || job[key].length === 0 || itemTotal <= 1) continue;
        const details = document.createElement('details');
        const summary = document.createElement('summary');
        summary.textContent = `${label} (${job[key].length})`;
        details.appendChild(summary);
        const list = document.createElement('ul');
        for (const name of job[key]) {
            const item = document.createElement('li'); item.textContent = name;
            list.appendChild(item);
        }
        details.appendChild(list); row.appendChild(details);
    }
    if (job.current_name) row.appendChild(document.createTextNode('In progress: ' + job.current_name + ' '));
    if (job.requires_resubmit) {
        row.appendChild(document.createTextNode('Select the remaining files and start a new transfer; this older transfer cannot be retried safely. '));
    }
    if (['pending', 'running'].includes(job.status)) {
        const cancel = document.createElement('button');
        cancel.type = 'button'; cancel.textContent = job.cancellation_requested ? 'Cancellation requested' : 'Cancel';
        cancel.disabled = !!job.cancellation_requested;
        cancel.onclick = () => cancelJob(job.job_id, cancel);
        row.appendChild(cancel);
    }
    if (['failed', 'cancelled'].includes(job.status) && job.can_retry !== false) {
        const retry = document.createElement('button');
        retry.type = 'button'; retry.textContent = 'Retry remaining' + (job.retry_count == null ? '' : ` (${job.retry_count})`);
        retry.title = 'Retry failed and unstarted items; keep completed items';
        retry.onclick = () => retryJob(job.job_id, retry);
        row.appendChild(retry);
    }
    if (['complete', 'failed', 'cancelled'].includes(job.status)) {
        const dismiss = document.createElement('button');
        dismiss.type = 'button'; dismiss.textContent = '×';
        dismiss.title = 'Dismiss';
        dismiss.onclick = () => forgetJob(job.job_id);
        row.appendChild(dismiss);
        const refresh = document.createElement('button');
        refresh.type = 'button'; refresh.textContent = 'Refresh file list';
        refresh.onclick = () => location.reload(); row.appendChild(refresh);
    }
}

function formatBytes(value) {
    const units = ['B', 'KB', 'MB', 'GB', 'TB']; let n = Number(value || 0), i = 0;
    while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
    return `${n.toFixed(i ? 1 : 0)} ${units[i]}`;
}

async function retryJob(jobId, button = null) {
    if (button) button.disabled = true;
    const fd = new FormData(); fd.append('job_id', jobId);
    try {
        const response = await csrfFetch('/job_retry', {
            method: 'POST', headers: {'Accept': 'application/json'}, body: fd
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok || !data.success || !data.job_id) {
            alert(data.error || 'Retry failed');
            return;
        }
        rememberJob(data);
        forgetJob(jobId);
        showJob(data);
        pollJob(data.job_id);
    } catch (error) {
        alert('Retry could not be confirmed. Check Recent transfers before trying again.');
    } finally {
        if (button) button.disabled = false;
    }
}

async function cancelJob(jobId, button = null) {
    const original = button?.textContent || 'Cancel';
    if (button) { button.disabled = true; button.textContent = 'Requesting cancellation…'; }
    try {
        const response = await csrfFetch('/job_cancel', {
            method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({job_id: jobId})
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok || !data.success) throw new Error(data.error || 'Cancellation failed');
        if (button) button.textContent = data.status === 'cancelled' ? 'Cancelled' : data.cancellation_requested ? 'Cancellation requested' : 'Transfer finished';
    } catch (error) {
        if (button) { button.disabled = false; button.textContent = original; }
        alert('Cancellation could not be confirmed. Refresh the queue before trying again. ' + error.message);
    }
}

async function pollJob(jobId, trigger = null) {
    try {
        const response = await fetch('/job_status?job_id=' + encodeURIComponent(jobId));
        const data = await response.json().catch(() => ({}));
        if (!response.ok || !data.success) {
            forgetJob(jobId);
            if (trigger) trigger.textContent = 'Convert to MP4';
            return;
        }
        showJob(data);
        if (data.status === 'complete') {
            rememberJob(data);
            flash(`${data.operation} complete`);
            if (trigger) trigger.textContent = 'Converted';
            // A finished popup should not hold screen space: dismiss it
            // shortly after completion (the × button dismisses it sooner,
            // and the job stays in Recent transfers either way).
            setTimeout(() => forgetJob(jobId), 5000);
            return;
        }
        if (data.status === 'failed' || data.status === 'cancelled') {
            rememberJob(data);
            if (trigger) trigger.textContent = 'Convert to MP4';
            return;
        }
        if (trigger) trigger.textContent = data.status === 'pending' ? 'Queued…' : 'Converting…';
        setTimeout(() => pollJob(jobId, trigger), 2000);
    } catch (e) {
        setTimeout(() => pollJob(jobId, trigger), 5000);
    }
}

function resumeJobs() {
    activeJobs().forEach(job => { showJob(job); pollJob(job.job_id); });
}

// -----------------------------------------------------------------
// Toast notifications
// -----------------------------------------------------------------
function flash(msg) {
    const t = document.createElement('div');
    t.className = 'toast';
    t.textContent = msg;
    document.body.appendChild(t);
    requestAnimationFrame(() => t.classList.add('show'));
    setTimeout(() => {
        t.classList.remove('show');
        setTimeout(() => t.remove(), 300);
    }, 1500);
}

// -----------------------------------------------------------------
// Theme
// -----------------------------------------------------------------
function toggleDark() {
    state.darkMode = !state.darkMode;
    saveState();
    document.documentElement.classList.toggle('dark-mode', state.darkMode);
}

// -----------------------------------------------------------------
// Sorting
// -----------------------------------------------------------------
function sortTable(col) {
    const nextDir = (state.sortCol === col && state.sortDir === 'asc') ? 'desc' : 'asc';
    const url = new URL(window.location.href);
    url.searchParams.set('sort', col); url.searchParams.set('order', nextDir);
    url.searchParams.set('page', '1'); window.location.assign(url);
}

function applySort(col, dir) {
    state.sortCol = col; state.sortDir = dir; saveState();
    carrySortInLinks(col, dir);
    document.querySelectorAll('[data-sort-col]').forEach(header => {
        const active = Number(header.dataset.sortCol) === col;
        header.classList.toggle('sorted', active);
        const indicator = header.querySelector('.sort-indicator');
        if (indicator) indicator.textContent = active ? (dir === 'asc' ? ' ▲' : ' ▼') : '';
        header.setAttribute('aria-sort', active ? (dir === 'asc' ? 'ascending' : 'descending') : 'none');
    });
}

function carrySortInLinks(col, dir) {
    const current = new URL(window.location.href);
    document.querySelectorAll('a[href^="/?"]').forEach(link => {
        const url = new URL(link.getAttribute('href'), window.location.origin);
        url.searchParams.set('sort', col); url.searchParams.set('order', dir);
        if (current.searchParams.has('per_page')) url.searchParams.set('per_page', current.searchParams.get('per_page'));
        link.setAttribute('href', url.pathname + url.search);
    });
}

function filterTable(event) {
    if (event) event.preventDefault();
    const url = new URL(window.location.href);
    const query = document.getElementById('searchInput').value.trim();
    if (query) url.searchParams.set('q', query); else url.searchParams.delete('q');
    url.searchParams.set('page', '1'); window.location.assign(url);
}

async function loadFolderTotals(button) {
    // The page navigation appears above and below the table; keep both
    // copies (buttons and results) in step, whichever one was clicked.
    const buttons = new Set([button, ...document.querySelectorAll('.folder-totals-button')]);
    const outputs = document.querySelectorAll('.folder-totals');
    const show = text => outputs.forEach(output => { output.textContent = text; });
    buttons.forEach(b => { b.disabled = true; });
    show('Calculating…');
    try {
        const query = new URLSearchParams({dir: document.getElementById('currentDir').value,
                                         path: document.getElementById('currentPath').value});
        const response = await fetch('/folder_stats?' + query);
        const data = await response.json().catch(() => ({}));
        if (!response.ok || !data.success) throw new Error(data.error || 'Could not calculate totals');
        show(`Folder totals (direct contents): ${data.folders} folders · ${data.files} files · ${data.size}` +
            (data.unavailable ? ` · ${data.unavailable} unavailable entries; totals are partial` : ''));
        buttons.forEach(b => { b.textContent = 'Recalculate totals'; });
    } catch (error) { show(error.message); }
    finally { buttons.forEach(b => { b.disabled = false; }); }
}

// -----------------------------------------------------------------
// Selection
// -----------------------------------------------------------------
function toggleAll(cb) {
    document.querySelectorAll('#fileTable tbody tr').forEach(row => {
        if (row.style.display !== 'none' && row.dataset.name !== '..') {
            const checkbox = row.querySelector('.sel');
            if (checkbox) checkbox.checked = cb.checked;
        }
    });
}

function getSelected() {
    return Array.from(document.querySelectorAll('.sel'))
        .filter(x => x.checked && x.value !== '..')
        .map(x => ({name: x.value, encoded: x.dataset.encoded}));
}

// -----------------------------------------------------------------
// Bulk ops
// -----------------------------------------------------------------
function bulkDelete() {
    const sel = getSelected();
    if (!sel.length) { alert('Nothing selected.'); return; }
    if (!confirm(`Delete ${sel.length} item(s)? This cannot be undone.`)) return;
    const dir  = document.getElementById('currentDir').value;
    const path = document.getElementById('currentPath').value;
    const qs = new URLSearchParams({
        dir, path,
        names: sel.map(s => s.encoded).join(',')
    });
    csrfFetch('/bulk_delete?' + qs, {method: 'POST'})
        .then(r => r.json())
        .then(d => {
            if (d.success) location.reload();
            else alert('Failed: ' + (d.error || JSON.stringify(d.errors)));
        });
}

function bulkMove() {
    const sel = getSelected();
    if (!sel.length) { alert('Nothing selected.'); return; }
    const dir  = document.getElementById('currentDir').value;
    const path = document.getElementById('currentPath').value;
    const qs = new URLSearchParams({src_dir: dir, src_path: path});
    sel.forEach(item => qs.append('name', item.name));
    window.location = '/bulk_move?' + qs;
}

function newFolder() {
    const name = prompt('Folder name:');
    if (!name) return;
    const dir  = document.getElementById('currentDir').value;
    const path = document.getElementById('currentPath').value;
    const fd = new FormData();
    fd.append('dir', dir);
    fd.append('path', path);
    fd.append('name', name);
    csrfFetch('/mkdir', {method: 'POST', body: fd})
        .then(r => r.json())
        .then(d => {
            if (d.success) location.reload();
            else alert('Failed: ' + d.error);
        });
}

function newTextFile() {
    const panel = document.getElementById('textFilePanel');
    panel.style.display = panel.style.display === 'none' ? 'block' : 'none';
    if (panel.style.display === 'block') document.getElementById('tfName').focus();
}

function cancelTextFile() {
    document.getElementById('textFilePanel').style.display = 'none';
}

function submitTextFile() {
    const name = document.getElementById('tfName').value.trim();
    if (!name) { alert('Enter a file name.'); return; }
    const content = document.getElementById('tfContent').value;
    const dir  = document.getElementById('currentDir').value;
    const path = document.getElementById('currentPath').value;
    const fd = new FormData();
    fd.append('dir', dir);
    fd.append('path', path);
    fd.append('name', name);
    fd.append('content', content);
    csrfFetch('/create_text', {method: 'POST', body: fd})
        .then(r => r.json())
        .then(d => {
            if (d.success) location.reload();
            else alert('Failed: ' + d.error);
        });
}

// -----------------------------------------------------------------
// Archive
// -----------------------------------------------------------------
function createArchiveDialog() {
    const sel = getSelected();
    if (!sel.length) { alert("No files selected."); return; }
    const name = prompt("Archive name:", "archive");
    if (!name) return;
    const type = prompt("Type (zip/tar/tgz):", "zip");
    if (!type) return;
    const dir  = document.getElementById("currentDir").value;
    const path = document.getElementById("currentPath").value;
    csrfFetch("/archive", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({dir: parseInt(dir), path,
                              names: sel.map(s => s.name), type, name})
    })
    .then(r => r.json())
    .then(d => {
        if (d.success) {
            // The archive is built by the job worker; track it in the jobs panel.
            const job = {job_id: d.job_id, operation: d.operation || 'archive', status: d.status};
            rememberJob(job);
            showJob(job);
            pollJob(d.job_id);
            flash('Archive queued: ' + d.archive);
        }
        else alert("Error: " + d.error);
    })
    .catch(e => alert("Error: " + e));
}

// -----------------------------------------------------------------
// Rename
// -----------------------------------------------------------------
function startRename(trigger) {
    const name = trigger.dataset.name;
    const encoded = trigger.dataset.encoded;
    const display = document.getElementById("name_display_" + encoded);
    const input   = document.getElementById("name_input_" + encoded);
    input.value = name;
    display.style.display = "none";
    input.style.display = "inline-block";
    input.focus();
    input.select();
}

function renameKey(e, input) {
    const encoded = input.dataset.encoded;
    if (e.key === "Escape") { cancelRename(encoded); return; }
    if (e.key === "Enter") {
        const dir = parseInt(document.getElementById("currentDir").value);
        const path = document.getElementById("currentPath").value;
        csrfFetch("/rename", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({dir, path, old: encoded, new: input.value})
        })
        .then(r => r.json())
        .then(d => {
            if (d.success) location.reload();
            else alert("Rename failed: " + d.error);
        });
    }
}

function convertVideo(trigger) {
    const name = trigger.dataset.name;
    if (!confirm(`Convert "${name}" to MP4? The original file will be kept.`)) return;
    const dir = parseInt(document.getElementById("currentDir").value);
    const path = document.getElementById("currentPath").value;
    trigger.textContent = 'Converting…';
    csrfFetch('/convert', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({dir, path, name})
    })
        .then(r => r.json())
        .then(d => {
            if (d.success) {
                rememberJob({job_id: d.job_id, operation: 'convert', status: d.status});
                trigger.textContent = d.status === 'queued' ? 'Queued…' : 'Converting…';
                pollJob(d.job_id, trigger);
            } else {
                trigger.textContent = 'Convert to MP4';
                alert('Conversion failed: ' + d.error);
            }
        })
        .catch(e => {
            trigger.textContent = 'Convert to MP4';
            alert('Conversion failed: ' + e);
    });
}

resumeJobs();

function cancelRename(encoded) {
    document.getElementById("name_input_" + encoded).style.display = "none";
    document.getElementById("name_display_" + encoded).style.display = "inline-block";
}

// -----------------------------------------------------------------
// Keyboard nav
// -----------------------------------------------------------------
let currentRow = -1;
document.addEventListener('keydown', e => {
    if (['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName)) return;
    const rows = Array.from(document.querySelectorAll('#fileTable tbody tr'))
                      .filter(r => r.style.display !== 'none');
    if (!rows.length) return;

    if (e.key === 'ArrowDown')      { e.preventDefault(); moveSel(rows,  1); }
    else if (e.key === 'ArrowUp')   { e.preventDefault(); moveSel(rows, -1); }
    else if (e.key === 'Home')      { e.preventDefault(); currentRow = -1; moveSel(rows, 1); }
    else if (e.key === 'End')       { e.preventDefault(); currentRow = rows.length; moveSel(rows, -1); }
    else if (e.key === ' ')         {
        e.preventDefault();
        const cb = rows[currentRow]?.querySelector('.sel');
        if (cb) cb.checked = !cb.checked;
    }
    else if (e.key === 'Enter' && currentRow >= 0) {
        const link = rows[currentRow].querySelector('.filename a');
        if (link) link.click();
    }
    else if (e.key === 'Delete' && currentRow >= 0) {
        const cb = rows[currentRow].querySelector('.sel');
        if (cb) { cb.checked = true; bulkDelete(); }
    }
    else if (e.key === 'F2' && currentRow >= 0) {
        const renameLink = rows[currentRow].querySelector('.rename-link');
        if (renameLink) startRename(renameLink);
    }
    else if (e.key.toLowerCase() === 'a' && (e.ctrlKey || e.metaKey)) {
        // allow native select-all
    }
});

function moveSel(rows, delta) {
    rows.forEach(r => r.classList.remove('focused'));
    if (currentRow < 0 && delta > 0) currentRow = -1;
    currentRow = Math.max(0, Math.min(rows.length - 1, currentRow + delta));
    rows[currentRow].classList.add('focused');
    rows[currentRow].scrollIntoView({block: 'nearest'});
}

// -----------------------------------------------------------------
// Image preview on click
// -----------------------------------------------------------------
document.addEventListener('click', e => {
    if (e.target.classList && e.target.classList.contains('preview-img')) {
        e.preventDefault();
        e.stopPropagation();
        showPreview(e.target.src);
    }
});

// Middle-click opens in new tab
document.addEventListener('auxclick', e => {
    if (e.button !== 1) return;
    const link = e.target.closest('a');
    if (!link || !link.href) return;
    e.preventDefault();
    window.open(link.href, '_blank');
});

// -----------------------------------------------------------------
// Drag & Drop Upload
// -----------------------------------------------------------------
const dropZone = document.getElementById('dropZone');
const fileInput = document.getElementById('uploadInput');

// The drop zone is also the visible file-picker control. Without this,
// clicking it does nothing because the actual input is intentionally hidden.
dropZone.addEventListener('click', () => fileInput.click());

['dragenter', 'dragover'].forEach(evt =>
    dropZone.addEventListener(evt, e => {
        e.preventDefault(); e.stopPropagation();
        dropZone.classList.add('dragover');
    })
);
['dragleave', 'drop'].forEach(evt =>
    dropZone.addEventListener(evt, e => {
        e.preventDefault(); e.stopPropagation();
        dropZone.classList.remove('dragover');
    })
);

dropZone.addEventListener('drop', e => {
    const files = Array.from(e.dataTransfer.files || []);
    if (files.length) uploadFiles(files);
});

fileInput.addEventListener('change', e => {
    uploadFiles(Array.from(e.target.files));
    e.target.value = '';
});

async function uploadFiles(files) {
    if (!files.length) return;
    const dir  = document.getElementById('currentDir').value;
    const path = document.getElementById('currentPath').value;
    const queue = document.getElementById('uploadQueue');
    const entries = files.map(file => {
        const row = document.createElement('div');
        row.className = 'upload-item';
        row.innerHTML = `<span class="upload-name"></span><progress max="100" value="0"></progress><span class="upload-percent">0%</span><span class="upload-result"></span>`;
        row.querySelector('.upload-name').textContent = file.name;
        const retry = document.createElement('button');
        retry.type = 'button'; retry.textContent = 'Retry upload'; retry.hidden = true;
        row.appendChild(retry);
        queue.appendChild(row);
        const run = async () => {
            if (retry.disabled) return false;
            retry.disabled = true;
            const success = await uploadOne(file, row, dir, path);
            retry.hidden = success;
            retry.disabled = false;
            return success;
        };
        retry.onclick = run;
        return {run};
    });
    let completed = 0;
    for (const entry of entries) {
        if (await entry.run()) completed++;
    }
    const failed = entries.length - completed;
    flash(`${completed} uploaded${failed ? `, ${failed} failed — see details below` : ''}`);
    // Keep results and failed files available, even if another batch succeeds.
    if (!queue.querySelector('.upload-refresh')) {
        const refresh = document.createElement('button');
        refresh.type = 'button'; refresh.className = 'upload-refresh';
        refresh.textContent = 'Refresh file list';
        refresh.onclick = () => location.reload();
        queue.appendChild(refresh);
    }
}

function uploadOne(file, row, dir, path) {
    return new Promise(resolve => {
        const progress = row.querySelector('progress');
        const percent = row.querySelector('.upload-percent');
        const result = row.querySelector('.upload-result');
        progress.value = 0;
        percent.textContent = '0%';
        result.textContent = 'Uploading…';
        result.className = 'upload-result';
        const xhr = new XMLHttpRequest();
        xhr.open('POST', '/upload');
        xhr.setRequestHeader('X-CSRFToken', csrfToken);
        xhr.upload.addEventListener('progress', event => {
            if (!event.lengthComputable) return;
            const value = Math.round(event.loaded * 100 / event.total);
            progress.value = value;
            percent.textContent = `${value}%`;
        });
        xhr.addEventListener('load', () => {
            let data = {};
            try { data = JSON.parse(xhr.responseText); } catch (e) {}
            if (xhr.status >= 200 && xhr.status < 300 && data.success) {
                progress.value = 100;
                percent.textContent = '100%';
                const savedName = data.saved?.[0]?.name;
                result.textContent = savedName && savedName !== file.name ? `Uploaded as ${savedName}` : 'Uploaded';
                result.className = 'upload-result success';
                resolve(true);
            } else {
                result.textContent = data.error || data.errors?.[0]?.error || `Upload failed (${xhr.status})`;
                result.className = 'upload-result error';
                resolve(false);
            }
        });
        const fail = message => {
            result.textContent = message;
            result.className = 'upload-result error';
            resolve(false);
        };
        xhr.addEventListener('error', () => fail('Network error. Check the file list before retrying.'));
        xhr.addEventListener('abort', () => fail('Upload cancelled.'));
        xhr.addEventListener('timeout', () => fail('Upload timed out. Check the file list before retrying.'));
        const fd = new FormData();
        fd.append('dir', dir); fd.append('path', path); fd.append('files', file);
        try { xhr.send(fd); } catch (error) { fail('Could not start upload.'); }
    });
}

// -----------------------------------------------------------------
// Image preview modal
// -----------------------------------------------------------------
let previewModal = null, previewImg = null;
let isDragging = false, dragStartX = 0, dragStartY = 0, imgStartX = 0, imgStartY = 0;

function showPreview(url) {
    if (!previewModal) {
        previewModal = document.createElement("div");
        previewModal.style.cssText =
            "position:fixed;top:0;left:0;width:100vw;height:100vh;" +
            "background:rgba(0,0,0,0.85);display:flex;align-items:center;" +
            "justify-content:center;z-index:99999;cursor:zoom-out;";
        previewImg = document.createElement("img");
        previewImg.style.cssText =
            "max-width:90%;max-height:90%;border-radius:6px;" +
            "transition:transform 0.1s ease-out;cursor:grab;";
        previewModal.appendChild(previewImg);
        document.body.appendChild(previewModal);
        previewModal.addEventListener("click", hidePreview);
        previewModal.addEventListener("wheel", function(e) {
            e.preventDefault();
            let scale = previewImg.scale || 1;
            scale += e.deltaY * -0.0015;
            scale = Math.min(Math.max(0.2, scale), 5);
            previewImg.scale = scale;
            previewImg.style.transform = `scale(${scale})`;
        });
        previewImg.addEventListener("mousedown", function(e) {
            isDragging = true;
            dragStartX = e.clientX; dragStartY = e.clientY;
            imgStartX = previewImg.offsetLeft; imgStartY = previewImg.offsetTop;
            previewImg.style.cursor = "grabbing";
        });
        document.addEventListener("mousemove", function(e) {
            if (!isDragging) return;
            previewImg.style.position = "relative";
            previewImg.style.left = (imgStartX + e.clientX - dragStartX) + "px";
            previewImg.style.top  = (imgStartY + e.clientY - dragStartY) + "px";
        });
        document.addEventListener("mouseup", function() {
            isDragging = false;
            if (previewImg) previewImg.style.cursor = "grab";
        });
    }
    previewImg.src = url;
    previewImg.scale = 1;
    previewImg.style.transform = "scale(1)";
    previewImg.style.left = "0px";
    previewImg.style.top = "0px";
    previewModal.style.display = "flex";
}
function hidePreview() { if (previewModal) previewModal.style.display = "none"; }

// -----------------------------------------------------------------
// Init
// -----------------------------------------------------------------
window.addEventListener('DOMContentLoaded', () => {
    const q = document.getElementById('searchInput');
    const params = new URLSearchParams(window.location.search);
    // Sort and filter come only from this page's URL. Restoring them from
    // localStorage leaked the previous folder's state: the sort toggle
    // alternated direction and an old filter hid files in the new folder.
    delete state.search;
    const query = params.get('q') || '';
    if (q && query) q.value = query;
    const sortCol = Number(params.get('sort'));
    const sortDir = params.get('order');
    if ([1, 3, 4].includes(sortCol) && ['asc', 'desc'].includes(sortDir)) {
        applySort(sortCol, sortDir);
    } else {
        applySort(1, 'asc');
    }
    dropZone.addEventListener('keydown', e => {
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fileInput.click(); }
    });
});
</script>
"""
