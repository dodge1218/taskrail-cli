# Task: make parse_kv tolerant

`cfgparse.py` has `parse_kv(text)` which parses `key = value` lines into a dict. It must: ignore blank lines and lines whose
first non-space character is `#`; strip whitespace around keys and values; split on the FIRST `=` only (so values may
contain `=`); and skip lines with no `=`. Duplicate keys: the last one wins. It currently handles none of this.
Edit only files in the current directory; do not edit anything else.
