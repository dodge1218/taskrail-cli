"""Files are brought into a project whose folders another program changes at the same moment."""
import contextlib, io, os, subprocess, sys, tarfile, tempfile, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from taskrail import isolation, projectcopy  # noqa: E402


def link(target: Path, at: Path) -> None:
    if os.name == "nt":  # a junction needs no privilege
        subprocess.run(["cmd", "/c", "mklink", "/J", str(at), str(target)], check=True, stdout=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        os.symlink(target, at)


class FolderSwap(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        base = Path(os.path.realpath(t.name))
        self.root, self.outside, self.place = base / "p", base / "outside", base / "p" / ".taskrail" / "copies" / "r"
        (self.root / "out").mkdir(parents=True); self.outside.mkdir()
        self.swapped = 0

    def swap(self):
        """The folder is replaced by a link, once."""
        if not self.swapped:
            self.swapped = 1
            os.rename(self.root / "out", self.root / "gone"); link(self.outside, self.root / "out")

    def after_check(self, module, nth):
        """Swap directly after the nth check of the path `out/...` in the project."""
        real, seen = projectcopy._straight, []
        def check(root, d):
            ok = real(root, d)
            if Path(root) == self.root:
                seen.append(d)
                if len(seen) == nth:
                    self.swap()
            return ok
        return mock.patch.object(module, "_straight", check)

    def untouched(self, **files):
        self.assertEqual(self.swapped, 1)
        self.assertEqual({p.name: p.read_text() for p in self.outside.iterdir()}, files)

    # ---- a private copy
    def copied(self, old=None):
        if old is not None:
            (self.root / "out" / "r").write_text(old)
        (self.place / "project" / "out").mkdir(parents=True); (self.place / "project" / "out" / "r").write_text("new")
        return projectcopy.digests(self.root, ["out/r"])

    def before_move(self):
        """Swap after every check, directly before the first move."""
        real = projectcopy._move
        def move(src, dst):
            self.swap()
            real(src, dst)
        return mock.patch.object(projectcopy, "_move", move)

    def test_a_new_file_is_not_delivered_through_a_swapped_folder(self):
        base = self.copied()
        with self.before_move():
            ok = projectcopy.deliver(self.root, self.place, base, lambda p: None)[0]
        self.untouched(); self.assertFalse(ok)
        self.assertEqual((self.place / "project" / "out" / "r").read_text(), "new")

    def test_a_file_outside_is_not_moved_away_through_a_swapped_folder(self):
        base = self.copied("old")
        (self.outside / "r").write_text("theirs")
        with self.before_move(), mock.patch.object(projectcopy, "undo", return_value=[]):  # it would hide the move
            ok = projectcopy.deliver(self.root, self.place, base, lambda p: None)[0]
        self.untouched(r="theirs"); self.assertFalse(ok)

    def test_no_folder_is_made_through_a_swapped_folder(self):
        self.copied()
        os.makedirs(self.place / "project" / "out" / "sub"); os.rename(self.place / "project" / "out" / "r", self.place / "project" / "out" / "sub" / "r")
        base = {"out/sub/r": None}
        if hasattr(projectcopy, "safedir"):
            real = projectcopy.safedir.hold
            swap = mock.patch.object(projectcopy.safedir, "hold", lambda *a, **k: self.swap() or real(*a, **k))
        else:
            swap = self.after_check(projectcopy, 2)
        with swap:
            ok = projectcopy.deliver(self.root, self.place, base, lambda p: None)[0]
        self.assertEqual((self.swapped, list(self.outside.iterdir()), ok), (1, [], False))

    def test_the_moment_directly_before_the_operation(self):
        """The folder is swapped when it is already open: on Windows that is refused, elsewhere the open folder is used."""
        base, plans, tried = self.copied(), [], []
        def late(real):
            def call(*a, **k):
                if not tried:
                    tried.append(1)
                    with contextlib.suppress(PermissionError):
                        self.swap()
                return real(*a, **k)
            return call
        name = "rename" if os.name == "nt" else "link"
        real_rename = os.rename
        if os.name == "nt":  # swap() uses rename itself
            def rename(*a, **k):
                if not tried:
                    tried.append(1)
                    with self.assertRaises(PermissionError):
                        real_rename(self.root / "out", self.root / "gone")
                    self.assertTrue(list((self.root / "out").iterdir()))  # not empty: it cannot be made a junction in place
                return real_rename(*a, **k)
        else:
            rename = late(os.link)
        with mock.patch.object(os, name, rename):
            ok = projectcopy.deliver(self.root, self.place, base, plans.append)[0]
        self.assertTrue(ok and tried)
        self.assertEqual(list(self.outside.iterdir()), [])
        self.assertEqual((self.root / ("out" if os.name == "nt" else "gone") / "r").read_text(), "new")

    def test_taking_back_does_not_delete_through_a_swapped_folder(self):
        self.copied()
        os.link(self.place / "project" / "out" / "r", self.outside / "r")  # one file under two names, as after a cut-off move
        plan = {"items": ["out/r"], "had": [False], "new": ["x"]}
        with self.after_check(projectcopy, 1):
            left = projectcopy.undo(self.root, self.place, plan)
            self.swap()
            left = projectcopy.undo(self.root, self.place, plan) or left
        self.assertEqual(left, ["out/r"]); self.untouched(r="new")

    def test_normal_deliveries_leave_nothing_behind(self):
        base = self.copied("old")
        (self.place / "project" / "deep" / "er").mkdir(parents=True); (self.place / "project" / "deep" / "er" / "f").write_text("f")
        base["deep/er/f"] = None
        self.assertEqual(projectcopy.deliver(self.root, self.place, base, lambda p: None), (True, ""))
        self.assertEqual(sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*") if p.is_file() and ".taskrail" not in p.parts), ["deep/er/f", "out/r"])
        self.assertEqual((self.root / "out" / "r").read_text(), "new")

    def test_a_delivery_that_never_made_its_folder_has_nothing_to_take_back(self):
        self.copied()
        self.assertEqual(projectcopy.undo(self.root, self.place, {"items": ["not/there/f"], "had": [False], "new": ["x"]}), [])

    # ---- files out of a sandbox
    def take(self, files, inputs=(), nth=0, wanted=("out",)):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as t:
            for name, data in files.items():
                m = tarfile.TarInfo(name); m.size = len(data); t.addfile(m, io.BytesIO(data))
        with mock.patch.object(isolation, "_ask", return_value=(0, "\n".join(wanted), "")), mock.patch.object(isolation, "_run", return_value=(0, buf.getvalue(), "")), \
                self.after_check(isolation, nth):
            return isolation._take({"openshell": "x", "inputs": list(inputs)}, "s", list(wanted), self.root, {})

    def test_files_of_a_sandbox_do_not_go_through_a_swapped_folder(self):
        (self.outside / "r").write_text("theirs")
        for name in ("out/r", "out/new", "out/sub/new"):
            with self.subTest(name):
                self.swapped = 0
                with self.assertRaises(OSError):
                    self.take({name: b"evil"}, nth=2)
                self.untouched(r="theirs")
                (os.rmdir if os.name == "nt" else os.unlink)(self.root / "out"); os.rename(self.root / "gone", self.root / "out")

    def test_deleting_what_a_sandbox_deleted_does_not_go_through_a_swapped_folder(self):
        (self.outside / "r").write_text("theirs"); (self.root / "out" / "r").write_text("mine")
        real = isolation.hashlib.sha256
        def after_write(*a):
            self.swap()
            return real(*a)
        with mock.patch.object(isolation.hashlib, "sha256", after_write), self.assertRaises(OSError):
            self.take({"out/k": b"k"}, inputs=["out/r"])
        self.untouched(r="theirs")

    def test_normal_files_of_a_sandbox_arrive(self):
        (self.root / "out" / "r").write_text("old"); (self.root / "out" / "k").write_text("old")
        back, missing = self.take({"out/k": b"new", "out/a/b": b"deep"}, inputs=["out/r", "out/never/there"])
        self.assertEqual(([b["path"] for b in back], missing), (["out/a/b", "out/k"], []))
        self.assertEqual(sorted((p.name, p.read_text()) for p in self.root.rglob("*") if p.is_file()), [("b", "deep"), ("k", "new")])


if __name__ == "__main__":
    unittest.main()
