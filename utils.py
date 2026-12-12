from __future__ import annotations

import logging
import os
import json
import urllib.parse
import shutil
import time
from contextlib import contextmanager

import worker_health

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"}
ARCHIVE_EXT = {".zip", ".tar", ".gz", ".tgz", ".7z"}
# Formats extract_archive can actually open (archive_ops.py handles zip
# and tar; a ".gz" only works as a .tar.gz). .7z and plain .gz files get
# the archive icon but no Extract link, instead of a job that always
# fails (fixed 2026-12-12).
EXTRACTABLE_EXT = {".zip", ".tar", ".tgz"}


def configured_bytes(name: str, default: int) -> int:
    """Read a non-negative byte setting without making a bad setting fatal.

    A malformed value falls back to the default, but no longer silently:
    the warning is the only sign an operator gets that the setting they
    exported is not the one in force.
    """
    try:
        return max(0, int(os.environ.get(name, default)))
    except (TypeError, ValueError):
        logging.getLogger(__name__).warning(
            "Ignoring malformed %s=%r; using the default of %d bytes.",
            name, os.environ.get(name), default,
        )
        return default


def minimum_free_bytes() -> int:
    return configured_bytes("FILELIST_MIN_FREE_BYTES", 256 * 1024 * 1024)


def remote_minimum_free_bytes() -> int:
    return configured_bytes("FILELIST_REMOTE_MIN_FREE_BYTES", minimum_free_bytes())


class FreeSpaceGuard:
    """Re-check free space while writing, without a statvfs per chunk.

    On network storage every free-space check is a round trip, and checking
    each chunk (or each small file) adds up. The first write is always
    checked; after that, at most once per INTERVAL_BYTES written or
    INTERVAL_SECONDS elapsed. The unchecked gap (64 MiB) stays well inside
    the default FILELIST_MIN_FREE_BYTES reserve (256 MiB).
    """
    INTERVAL_BYTES = 64 * 1024 * 1024
    INTERVAL_SECONDS = 1.0

    def __init__(self, directory, check=None):
        self.directory = directory
        self.check = check or ensure_free_space
        self.unchecked = 0
        self.last_check = None

    def before_write(self, nbytes):
        now = time.monotonic()
        if (self.last_check is None or self.unchecked >= self.INTERVAL_BYTES
                or now - self.last_check >= self.INTERVAL_SECONDS):
            self.check(self.directory, nbytes)
            self.unchecked = 0
            self.last_check = now
        self.unchecked += nbytes


def ensure_free_space(directory: str, required_bytes: int, reserve_bytes: int | None = None) -> None:
    """Fail before an operation consumes space needed by the application."""
    required = max(0, int(required_bytes))
    reserve = minimum_free_bytes() if reserve_bytes is None else max(0, int(reserve_bytes))
    free = shutil.disk_usage(directory).free
    if free < required + reserve:
        raise OSError(
            f"Not enough free disk space: need {format_size(required + reserve)}, "
            f"but only {format_size(free)} is available."
        )


# -------------------------------------------------------------------
# Path safety
# -------------------------------------------------------------------
def is_safe_segment(s: object) -> bool:
    """A single path segment (no separators, no traversal)."""
    if not isinstance(s, str) or s in {"", ".", ".."}:
        return False
    if s.startswith("/") or s.startswith("\\"):
        return False
    if ":" in s:
        return False
    if "/" in s or "\\" in s or "\x00" in s:
        return False
    if "／" in s or "＼" in s:
        return False
    return True


def is_safe_path(p: str | None) -> bool:
    """A relative POSIX-style path made of safe segments."""
    if p is None or p == "":
        return True
    p_norm = p.replace("\\", "/")
    parts = [seg for seg in p_norm.split("/") if seg != ""]
    return all(is_safe_segment(part) for part in parts)


def safe_join(root: str, *parts: str) -> str | None:
    """Join parts to root and verify the result is still inside root.

    Returns the resolved absolute path, or None on escape attempt.
    """
    candidate = os.path.normpath(os.path.join(root, *parts))
    real_root = os.path.realpath(root)
    real_candidate = os.path.realpath(candidate)
    if real_candidate == real_root or real_candidate.startswith(real_root + os.sep):
        return real_candidate
    return None


def measure(path: str) -> int:
    """Total byte size of a file or folder tree, ignoring symlinks.

    Shared by the job worker and remote copies so a transfer is always
    sized the same way. Reports worker activity while walking, so a big
    tree does not look like a hung worker.
    """
    if os.path.islink(path):
        return 0
    if os.path.isfile(path):
        return os.path.getsize(path)
    total = 0
    for root, directories, files in os.walk(path, followlinks=False):
        worker_health.checkpoint()
        directories[:] = [name for name in directories if not os.path.islink(os.path.join(root, name))]
        for name in files:
            worker_health.checkpoint()
            item = os.path.join(root, name)
            if not os.path.islink(item):
                total += os.path.getsize(item)
    return total


def remove(path: str) -> None:
    """Remove a file or a whole folder tree."""
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        os.remove(path)


# -------------------------------------------------------------------
# UI helpers
# -------------------------------------------------------------------
def warn_and_redirect(css_js, msg, dir_index=0, path=""):
    safe_path = urllib.parse.quote(path or "")
    safe_msg = json.dumps(msg).replace("<", "\\u003c")
    return (
        css_js
        + f"<script>alert({safe_msg});"
        f"window.location='/?dir={dir_index}&path={safe_path}';</script>"
    )


@contextmanager
def transfer_item(name):
    """Keep the selected item in worker errors, including terse tool errors."""
    try:
        yield
    except (OSError, RuntimeError, ValueError) as error:
        raise RuntimeError(f"Transfer failed for {name!r}: {error}") from error


def format_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num < 1024.0:
            return f"{num:.1f} {unit}" if unit != "B" else f"{num} {unit}"
        num /= 1024.0
    return f"{num:.1f} PB"


def get_icon(name: str, is_dir: bool) -> str:
    if is_dir:
        return "📁"
    ext = os.path.splitext(name.lower())[1]
    if ext in IMAGE_EXT:
        return "🖼️"
    if ext in ARCHIVE_EXT:
        return "🗜️"
    if ext in {".txt", ".md", ".log"}:
        return "📄"
    return "📎"


def classify_row(name: str, is_dir: bool) -> str:
    if name.startswith("."):
        return "row-hidden"
    if is_dir:
        return "row-dir"
    return ""


def is_subpath(child: str, parent: str) -> bool:
    try:
        rc = os.path.realpath(child)
        rp = os.path.realpath(parent)
        return rc == rp or rc.startswith(rp + os.sep)
    except Exception:
        return False


def safe_dir_index(value: object, directories: list, default: int = 0) -> int | None:
    try:
        i = int(value)  # type: ignore[call-overload]  # any int()-able value; the except is the guard
    except (TypeError, ValueError):
        i = default
    if i < 0 or i >= len(directories):
        return None
    return i


def user_can_access_directory(directory, groups: list) -> bool:
    """A directory is available only to users in its configured group."""
    return bool(directory.group) and directory.group in groups


def current_user_groups(username, users_path=None):
    """Read current grants; missing users or unreadable configuration deny access."""
    users_path = users_path or os.path.join(os.path.dirname(__file__), "users.json")
    try:
        with open(users_path, encoding="utf-8") as source:
            users = json.load(source)
    except (OSError, ValueError):
        return []
    if not isinstance(users, list):
        return []
    for user in users:
        if isinstance(user, dict) and user.get("username") == username:
            groups = user.get("groups", "")
            return [group.strip() for group in groups.split(",") if group.strip()] if isinstance(groups, str) else []
    return []


def resolve_job_directory(selection, directories):
    """Never reinterpret a durable job's old list position as a new folder."""
    identifier = selection.get("directory_id")
    root = selection.get("directory_root")
    if not identifier or not root:
        raise ValueError("This older job has no stable folder identity; submit the operation again.")
    matches = [(index, directory) for index, directory in enumerate(directories)
               if directory.stable_id == identifier]
    if len(matches) != 1:
        raise ValueError("A folder required by this job was removed or its identity changed; submit the operation again.")
    index, directory = matches[0]
    if os.path.normcase(os.path.realpath(directory.root)) != root:
        raise ValueError("A folder root changed since this job was submitted; submit the operation again.")
    return index


def bind_job_selection(selection, directories):
    selection = dict(selection)
    if "directory_id" in selection or "directory_root" in selection:
        index = resolve_job_directory(selection, directories)
    else:
        index = safe_dir_index(selection.get("directory_index"), directories, default=-1)
        if index is None:
            raise ValueError("Invalid job directory.")
    directory = directories[index]
    selection.update(directory_index=index, directory_id=directory.stable_id,
                     directory_root=os.path.normcase(os.path.realpath(directory.root)))
    return selection


# Operations whose destination is a configured local folder, so it is bound to
# a stable folder identity at queue time like the source. Remote operations
# bind only the source: their destination is a remote id, not a folder.
LOCAL_DESTINATION_OPERATIONS = frozenset({"copy", "move", "convert", "archive", "extract"})


def bind_job_selections(operation, source, destination, directories):
    """Bind a new job's selections to stable folder identities.

    The single place that decides what gets bound, used by both the web
    routes and job_store.create, so the two cannot drift apart again.
    """
    source = bind_job_selection(source, directories)
    if operation in LOCAL_DESTINATION_OPERATIONS:
        destination = bind_job_selection(destination, directories)
    return source, destination


def authorize_job(job, directories, groups):
    """Resolve immutable folder references before checking current grants."""
    operation = job.get("operation")
    if operation not in {"copy", "move", "convert", "archive", "extract", "remote_copy", "remote_move"}:
        raise ValueError("Unknown job operation.")
    selections = [job["source"]]
    if operation in {"copy", "move", "archive", "extract"}:
        selections.append(job["destination"])
    for selection in selections:
        index = resolve_job_directory(selection, directories)
        if not user_can_access_directory(directories[index], groups):
            raise PermissionError("You cannot access a directory required by this job.")
    if operation in {"remote_copy", "remote_move"}:
        import remote_copy
        remote_copy.destination_for(job["destination"].get("remote_id"), groups)
