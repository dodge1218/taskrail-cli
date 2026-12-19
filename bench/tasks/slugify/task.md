# Task: implement slugify

`textutil.py` has a stub `slugify(text)`. Implement it: lower-case the text, replace every run of characters that are not
ASCII letters or digits with a single hyphen, and strip hyphens from both ends. `"Hello, World!"` becomes `"hello-world"`;
`"  --A  b--  "` becomes `"a-b"`; text with no letters or digits gives `""`.
Edit only files in the current directory; do not edit anything else.
