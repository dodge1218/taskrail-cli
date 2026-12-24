import os, sys
sys.path.insert(0, os.getcwd())
from cfgparse import parse_kv
got = parse_kv("# note\nname = x\nurl=a=b\n")
print("ok" if got == {"name": "x", "url": "a=b"} else "FAIL: parse_kv gave %r" % got)
sys.exit(got != {"name": "x", "url": "a=b"})
