# Task: rename a function everywhere

`money.py` defines `fmt_money(cents)`. Rename it to `format_money` everywhere: the definition, every caller in the `.py` files, and the README.
Behavior must not change. When you are done no file in the current directory may still mention `fmt_money`, and `python -m unittest -q` must pass
(the tests already use the new name). Edit only files in the current directory.
