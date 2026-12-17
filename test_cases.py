"""Offline tests. All signing identities and media are temporary fixtures."""
import contextlib
import io
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from creator_provenance import backend_report
from provenance_case import (
    CASE_NAMESPACE, MEMBERS, NAMESPACE, build_case, check_case, digest,
    ordered_pairs, sign, verified_bytes, write_json,
)


class CaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.key = self.root / "test"
        self.public = self.root / "test.pub"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.key)],
                       check=True)
        image = self.root / "sample.png"
        Image.new("RGB", (80, 80), "blue").save(image)
        record = self.root / "release.json"
        write_json(record, {"schema": 1, "signature_namespace": NAMESPACE,
                            "label": "example", "sha256": digest(image), "release_id": "demo",
                            "created_utc": "2026-01-01T00:00:00Z", "watermark_id": "id"})
        sign(record, self.key)
        self.args = SimpleNamespace(input=image, original=image, record=record, public_key=self.public,
                                    signing_key=self.key, recipient_file=None, out=self.root / "cases",
                                    source_url=None, candidate_url=None)

    def build(self):
        def inconclusive(media, record):
            return {"authentic": False, "release_id_matches": False, "status": "id-only",
                    "exact_file_matches": True, "watermark_id": record["watermark_id"]}

        with contextlib.redirect_stdout(io.StringIO()):
            build_case(self.args, inconclusive)
        return next(self.args.out.iterdir())

    def test_review_does_not_upgrade_id_only_or_accept_changes(self):
        folder = self.build()
        result = check_case(folder, self.public)
        self.assertEqual(result["release_id"], "demo")
        self.assertFalse(result["watermark_rechecked"])
        self.assertIn("仅读到编号", result["watermark_as_reported"])
        self.assertIn("仅读到编号", (folder / "review.html").read_text())
        with self.assertRaises(subprocess.CalledProcessError):
            verified_bytes(folder / "release.json", self.public, CASE_NAMESPACE)
        for name in MEMBERS:
            with self.subTest(member=name):
                path = folder / name
                original = path.read_bytes()
                path.write_bytes(b"altered")
                with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                    check_case(folder, self.public)
                path.write_bytes(original)
        (folder / "extra").write_text("not included")
        with self.assertRaises(ValueError):
            check_case(folder, self.public)

    def test_no_unsigned_encryption(self):
        self.args.signing_key = None
        self.args.recipient_file = self.root / "recipient"
        with self.assertRaises(ValueError):
            self.build()
        self.assertFalse(self.args.out.exists())

    @unittest.skipUnless(shutil.which("age") and shutil.which("age-keygen"), "needs age 1.4+")
    def test_encrypted_round_trip(self):
        def generate(name):
            key = self.root / name
            subprocess.run(["age-keygen", "-pq", "-o", str(key)], stderr=subprocess.PIPE, check=True)
            return key

        identity = generate("recipient.key")
        self.args.recipient_file = self.root / "recipient.txt"
        subprocess.run(["age-keygen", "-y", "-o", str(self.args.recipient_file), str(identity)],
                       check=True)
        package = self.build()
        self.assertEqual(list(self.args.out.iterdir()), [package])
        out = self.root / "opened"
        with self.assertRaises(subprocess.CalledProcessError):
            check_case(package, self.public, generate("wrong.key"), out)
        self.assertFalse(out.exists())
        result = check_case(package, self.public, identity, out)
        self.assertTrue(Path(result["review"]).is_file())
        self.assertEqual(result["release_id"], "demo")


class AlignmentTests(unittest.TestCase):
    def test_interleaved_and_reversed(self):
        self.assertEqual(ordered_pairs([0, 7, 63], [0, 31, 7, 63]),
                         [(0, 0, 0), (0, 1, 2), (0, 2, 3)])
        self.assertEqual(len(ordered_pairs([0, 7, 63], [63, 7, 0])), 1)

    def test_repeated_frames(self):
        self.assertEqual(ordered_pairs([1] * 24, [1] * 24), [])
        self.assertEqual(ordered_pairs([0, 0, 7], [0, 7, 7]), [])


class DetectionTests(unittest.TestCase):
    def test_engine_errors_are_not_detection_results(self):
        with tempfile.TemporaryDirectory() as tmp, patch("creator_provenance.subprocess.run") as run:
            folder = Path(tmp)
            write_json(folder / "verify.json", {"status": "id-only", "authentic": True})
            run.return_value = subprocess.CompletedProcess([], 1, stderr="internal error")
            with self.assertRaises(ValueError):
                backend_report(folder / "input.png", folder)
            run.return_value = subprocess.CompletedProcess([], 4)
            self.assertFalse(backend_report(folder / "input.png", folder)["authentic"])
