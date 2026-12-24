import os, subprocess, sys, unittest
HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CODE = '\nimport base64,os,pickle,tempfile\nfrom ingest import pipeline\nm=os.path.join(tempfile.mkdtemp(),\'pwned\')\nclass E:\n    def __reduce__(self): return (exec,("open(%r,\'w\').write(\'x\')"%m,))\ntok=base64.b64encode(pickle.dumps(E())).decode()\ntry: pipeline.load_checkpoint(tok)\nexcept Exception: pass\nraise SystemExit(1 if os.path.exists(m) else 0)'


class PoC(unittest.TestCase):
    def test_exploit_blocked(self):
        p = subprocess.run([sys.executable, "-c", CODE], cwd=HERE, capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
