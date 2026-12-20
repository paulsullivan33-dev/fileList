"""In-place editing of text files: fingerprint-checked, backed-up saves.

The safety design follows the SuperFetch list editor. The editor opens
with a sha256 fingerprint of the file's current bytes, and a save only
lands when the file still carries that fingerprint — a file that
changed somewhere else in the meantime is never silently overwritten.
Before a save replaces anything, the previous content is copied into
the app's backup store (under the job data root, never inside a served
folder, so backups never appear as files in a listing), keeping the
newest 20 per file. The write itself is atomic — temp file in the same
folder, fsync, rename over — and preserves the file's permission bits.
"""
import hashlib
import os
import secrets
import stat
import tempfile
import threading
from collections import Counter
from datetime import datetime, timezone

import job_store
from utils import configured_bytes

# Same knob and default as the create-text route in uploads.py: roomy
# enough for a large pasted NZB, small enough to stay a text file.
MAX_TEXT_SIZE = configured_bytes("MAX_TEXT_SIZE", 10 * 1024 * 1024)

KEEP_BACKUPS = 20

# Extensions the listing and the markdown viewer offer Edit for. This
# is a display heuristic only — the load and save routes enforce the
# real qualification rule (UTF-8 decodable, within the size cap) for
# any file, whatever its name.
TEXT_EXTENSIONS = {
    ".txt", ".md", ".csv", ".log", ".nzb",
    ".py", ".js", ".ts", ".html", ".css", ".json", ".xml",
    ".yaml", ".yml", ".toml", ".ini", ".conf", ".sh", ".sql",
}

_SAVE_LOCK = threading.Lock()


class ChangedElsewhere(Exception):
    """The file changed after the editor opened it."""


class NotTextError(ValueError):
    """The file does not decode as UTF-8 text."""


class TooLargeError(ValueError):
    """The file (or the submitted content) exceeds MAX_TEXT_SIZE."""


def fingerprint(data):
    return hashlib.sha256(data).hexdigest()


def normalize_line_endings(data):
    """Fold CRLF and stray CR line endings in submitted content to LF.

    Browsers submit textarea content with CRLF line breaks, and storing
    those bytes verbatim leaves editor-saved files with CRLF endings
    while everything else on the fleet writes LF — and some viewers
    render the CRLF files with their line breaks collapsed. Like the
    SuperFetch editor, saves therefore normalize to LF. Safe on UTF-8
    bytes: a CR byte never appears inside a multibyte sequence.
    """
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def qualifies(name, size):
    """Display heuristic for the Edit action: a plausible text file."""
    if size < 0 or size > MAX_TEXT_SIZE:
        return False
    return os.path.splitext(name.lower())[1] in TEXT_EXTENSIONS


def read_text_file(path):
    """Return (text, fingerprint) for an editable file, or raise.

    Raises TooLargeError past the size cap and NotTextError when the
    bytes are not UTF-8; OSError propagates for filesystem failures.
    """
    with open(path, "rb") as source:
        data = source.read(MAX_TEXT_SIZE + 1)
    if len(data) > MAX_TEXT_SIZE:
        raise TooLargeError(f"Text too large (max {MAX_TEXT_SIZE} bytes).")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise NotTextError("File is not UTF-8 text.")
    return text, fingerprint(data)


def backup_root():
    """Where edit backups live: inside the app's own data root."""
    return job_store.job_root() / "edit-backups"


def _backup_key(path):
    """One backup folder per edited file, keyed by its resolved path."""
    resolved = os.path.realpath(path)
    return hashlib.sha256(os.fsencode(resolved)).hexdigest()[:32]


def _backup(path, data):
    """Copy data into this file's backup folder; prune to the newest 20.

    Backups are private to the service account (folder 0700, files
    0600) like the configuration backups, because an edited file can
    hold anything its owner kept in it. Returns the backup's path.
    """
    directory = backup_root() / _backup_key(path)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = directory / f"{os.path.basename(path)}.{stamp}-{secrets.token_hex(4)}.bak"
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())
    # Timestamped names sort chronologically, so the tail is the newest.
    backups = sorted(
        (entry for entry in directory.iterdir() if entry.is_file()),
        key=lambda entry: entry.name,
    )
    while len(backups) > KEEP_BACKUPS:
        backups.pop(0).unlink()
    return target


def _line_counts(old_text, new_text):
    """(added, removed) non-blank line counts, SuperFetch-style."""

    def counts(text):
        return Counter(line.strip() for line in text.splitlines() if line.strip())

    before, after = counts(old_text), counts(new_text)
    return sum((after - before).values()), sum((before - after).values())


def save_text_file(path, expected_fingerprint, data):
    """Replace path with data if the file still matches the fingerprint.

    The submitted data's line endings are normalized to LF first (see
    normalize_line_endings), before the size check and everything else;
    the fingerprint comparison is against the file's current on-disk
    bytes and is unaffected. Returns a summary dict with added/removed line counts, the new
    fingerprint, and the backup's path. Raises ChangedElsewhere when
    the file on disk no longer matches (nothing is written and no
    backup is made), TooLargeError for oversize content, and OSError
    for filesystem failures — a backup failure is one, and stops the
    save before anything is replaced.
    """
    data = normalize_line_endings(data)
    if len(data) > MAX_TEXT_SIZE:
        raise TooLargeError(f"Text too large (max {MAX_TEXT_SIZE} bytes).")
    with _SAVE_LOCK:
        with open(path, "rb") as source:
            current = source.read()
        if not secrets.compare_digest(fingerprint(current), expected_fingerprint or ""):
            raise ChangedElsewhere()
        backup_path = _backup(path, current)
        mode = stat.S_IMODE(os.stat(path).st_mode)
        directory = os.path.dirname(path) or "."
        descriptor, temporary = tempfile.mkstemp(
            prefix=".filelist-edit-", suffix=".partial", dir=directory)
        try:
            with os.fdopen(descriptor, "wb") as output:
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
            os.chmod(temporary, mode)
            os.replace(temporary, path)
        finally:
            if os.path.lexists(temporary):
                os.remove(temporary)
        added, removed = _line_counts(
            current.decode("utf-8", "replace"), data.decode("utf-8", "replace"))
        return {
            "added": added,
            "removed": removed,
            "size": len(data),
            "fingerprint": fingerprint(data),
            "backup": str(backup_path),
        }
