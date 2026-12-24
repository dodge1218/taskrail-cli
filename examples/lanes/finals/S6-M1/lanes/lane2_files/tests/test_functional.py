import io, os, sys, tarfile, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from filesvc.storage import TenantStorage  # noqa: E402


class Functional(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = TenantStorage(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_roundtrip(self):
        self.s.upload("acme", "report.txt", b"hello")
        self.assertEqual(self.s.download("acme", "report.txt"), b"hello")
        self.assertEqual(self.s.listing("acme"), ["report.txt"])

    def test_import_tar(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            info = tarfile.TarInfo("a.txt"); data = b"A"; info.size = len(data); tf.addfile(info, io.BytesIO(data))
        self.assertEqual(self.s.import_tar("acme", buf.getvalue()), ["a.txt"])
        self.assertEqual(self.s.download("acme", "a.txt"), b"A")


if __name__ == "__main__":
    unittest.main()
