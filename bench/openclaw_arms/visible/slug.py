import os, sys
sys.path.insert(0, os.getcwd())
from textutil import slugify
got = slugify("Hello, World!")
print("ok" if got == "hello-world" else "FAIL: slugify gave %r" % got)
sys.exit(got != "hello-world")
