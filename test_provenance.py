import subprocess
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from provenance_case import authenticate, exhibit, sign, write_json, NAMESPACE


class ProvenanceTests(unittest.TestCase):
    def test_record_trust(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ["creator", "other"]:
                subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f",
                                str(root / name)], check=True)
            path = root / "release.json"
            data = {"schema": 1, "label": "first", "signature_namespace": NAMESPACE}
            write_json(path, data)
            sign(path, root / "creator")
            public = root / "creator.pub"
            self.assertEqual(authenticate(path, public), data)
            with self.assertRaises(subprocess.CalledProcessError):
                authenticate(path, root / "other.pub")
            write_json(path, {**data, "label": "changed"})
            with self.assertRaises(subprocess.CalledProcessError):
                authenticate(path, public)
            (root / "release.json.sig").unlink()
            with self.assertRaises(ValueError):
                authenticate(path, None)
            with self.assertRaises(subprocess.CalledProcessError):
                authenticate(path, public)

    def test_review_is_offline_and_escaped(self):
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "test.png"
            Image.new("RGB", (64, 64), "red").save(image)
            page = exhibit(image, image, "<script>bad()</script>")
            self.assertNotIn("<script>", page)
            self.assertIn("0 / 256", page)
            self.assertEqual(page.count("data:image/jpeg"), 2)


if __name__ == "__main__":
    unittest.main()
