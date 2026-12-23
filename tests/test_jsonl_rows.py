import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from test_codex_repair import IMPORT_SCRIPT, SCRIPT, load_script


repair = load_script(SCRIPT, "repair_rows")
ingest = load_script(IMPORT_SCRIPT, "ingest_rows")


class IndexRows(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.path = self.home / "session_index.jsonl"
        self.path.touch(mode=0o600)

    def test_repair_preserves_unknown_bytes_mixed_endings_and_missing_final_newline(self):
        head = b'future row\xff\r\n{"id":"i","model_provider":["old"]}\r\n'
        tail = b'{"id":"end","title":"A\xe2\x80\xa8B"}'
        self.path.write_bytes(head + b'{"id":"j","model_provider":"old"}\r\n' + tail)
        self.assertEqual(repair.patch_session_index(self.path, {"old"}, "new", False), 1)
        self.assertEqual(self.path.read_bytes(), head + b'{"id":"j","model_provider":"new"}\r\n' + tail)
        self.assertEqual(repair.patch_session_index(self.path, {"old"}, "new", False), 0)

    def test_non_string_fields_are_not_implicitly_converted(self):
        original = b'{"id":["x"],"model_provider":"old"}\n{"id":"x","archived":"false"}\n'
        self.path.write_bytes(original)
        self.assertEqual(repair.patch_session_index(self.path, {"old"}, "new", True), 0)
        self.assertEqual(self.path.read_bytes(), original)

    def test_append_only_adds_valid_ids_and_preserves_first_seen_newline(self):
        old = b'{"id":{"x":"y"}}\r\n{"id":"a"}\r\nbad\xff'
        self.path.write_bytes(old)
        rows = [{"id": "b"}, {"id": "b"}, {"id": "a"}, {"id": []}, {}, None]
        self.assertEqual(ingest.append_session_index(self.path, rows), 1)
        self.assertEqual(self.path.read_bytes(), old + b'\r\n{"id":"b"}\r\n')
        self.assertEqual(ingest.append_session_index(self.path, rows), 0)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_failed_rename_keeps_index(self):
        original = b'{"id":"x","model_provider":"old"}'
        self.path.write_bytes(original)
        with patch.object(repair.os, "replace", side_effect=OSError("simulated error")):
            with self.assertRaises(OSError):
                repair.patch_session_index(self.path, {"old"}, "new", False)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.home.iterdir()), [self.path])

    def test_session_metadata_rewrite_does_not_normalize_unrelated_bytes(self):
        raw = b'{"type":"session_meta","payload":{"model_provider":"old"}}\r\n\xffmixed\n'
        self.path.write_bytes(raw)
        backup = self.home / "backup"
        backup.mkdir()
        self.assertEqual(repair.patch_jsonl([self.path], {"old"}, "new", self.home, backup), 1)
        self.assertEqual(self.path.read_bytes(), raw.replace(b"old", b"new"))
