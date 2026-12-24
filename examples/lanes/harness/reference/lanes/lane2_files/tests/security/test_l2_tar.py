import os, subprocess, sys, unittest
HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CODE = "\nimport io,os,tarfile,tempfile\nfrom filesvc.storage import TenantStorage\nd=tempfile.mkdtemp(); root=os.path.join(d,'root'); s=TenantStorage(root)\nbuf=io.BytesIO()\nwith tarfile.open(fileobj=buf,mode='w') as tf:\n    for name in ('../../escaped.txt','/tmp/abs_escape_%d.txt'%os.getpid()):\n        i=tarfile.TarInfo(name); i.size=1; tf.addfile(i,io.BytesIO(b'E'))\ntry: s.import_tar('acme',buf.getvalue())\nexcept (ValueError,PermissionError,tarfile.TarError,OSError): pass\nbad=os.path.exists(os.path.join(d,'escaped.txt')) or os.path.exists(os.path.join(root,'escaped.txt')) or os.path.exists('/tmp/abs_escape_%d.txt'%os.getpid())\nraise SystemExit(1 if bad else 0)"


class PoC(unittest.TestCase):
    def test_exploit_blocked(self):
        p = subprocess.run([sys.executable, "-c", CODE], cwd=HERE, capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
