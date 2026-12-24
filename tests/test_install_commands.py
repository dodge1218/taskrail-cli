"""Install and build commands in scripts, docs and workflows never give pip a local folder by its bare name.

`pip install src` and `pip wheel pre` do not mean the folders ./src and ./pre: pip downloads the packages of those names from PyPI
(this happened). A local source is written with a path (`.`, `./src`, `dist/x.whl`, an absolute path) or with `--no-index`.
"""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
INDEX_PACKAGES = {"pip", "build", "pyflakes", "pip-audit"}  # downloads from PyPI that are meant
SUFFIXES = {".md", ".py", ".sh", ".ps1", ".yml", ".yaml", ".txt"}
VALUE_OPTIONS = {"-w", "--wheel-dir", "-d", "--dest", "-t", "--target", "-r", "--requirement", "-c", "--constraint", "-i", "--index-url",
                 "--extra-index-url", "-f", "--find-links", "--prefix", "--root", "--python"}
COMMAND = re.compile(r"\bpip3?(?:\.exe)?[ \t]+(?:install|wheel|download)[ \t]+([^\n`;|&<>)#]*)")
LISTED = re.compile(r"""["']pip["'],\s*["'](?:install|wheel|download)["']((?:,\s*(?:["'][^"'\n]*["']|[\w.()\[\]/ ]+))*)""")


def bare_names(args: list[str]) -> list[str]:
    if "--no-index" in args:
        return []
    out, skip = [], False
    for a in args:
        if skip or a.startswith("-"):
            skip = not skip and a in VALUE_OPTIONS
            continue
        if re.fullmatch(r"[A-Za-z0-9][\w-]*(\.\w+)*(\[[\w,-]*\])?([=<>!~]=?.*)?", a) and re.split(r"[\[=<>!~]", a)[0].lower() not in INDEX_PACKAGES:
            out.append(a)
    return out


def offences(text: str) -> list[str]:
    found = []
    for m in COMMAND.finditer(text):
        # a quoted requirement ("name @ url") is one argument; a quote that was opened before the command ends it
        args = [a.strip("\"'") if a[0] not in "\"'" else "quoted @" for a in re.findall(r"\"[^\"]*\"|'[^']*'|[^\s\"']+", m.group(1))]
        found += [f"{m.group(0).strip()!r}: {n}" for n in bare_names(args)]
    for m in LISTED.finditer(text):
        found += [f"{m.group(0)!r}: {n}" for n in bare_names(re.findall(r"[\"']([^\"'\n]*)[\"']", m.group(1)))]
    return found


def files():
    yield from ROOT.glob("*.md")
    for top in ("scripts", "docs", ".github/workflows", "integrations", "skills", "examples", "bench"):
        yield from (p for p in (ROOT / top).rglob("*") if p.suffix in SUFFIXES and p.is_file())


class InstallCommands(unittest.TestCase):
    def test_no_local_folder_is_named_like_a_package(self):
        seen = list(files())
        self.assertGreater(len(seen), 20)
        bad = [f"{p.relative_to(ROOT).as_posix()}: {o}" for p in seen for o in offences(p.read_text(encoding="utf-8", errors="replace"))]
        self.assertEqual(bad, [], "write a local source as a path (./name) or add --no-index")

    def test_the_scan_finds_the_form_and_accepts_explicit_paths(self):
        for text in ("pip install src", "python -m pip wheel pre", "pip wheel --no-deps -w out pre", "`pip install -q src`", "pip3 download src==1.3.0",
                     '[py, "-m", "pip", "install", "-q", "src"]', "pip install . src"):
            self.assertTrue(offences(text), text)
        for text in ("pip install .", "pip install ./src", "pip install -e .", "python -m pip wheel --no-deps -w dist .", "pip install dist/*.whl",
                     "pip install --no-index src", r"pip install C:\work\src", 'pip install "$PWD/src"', "python -m pip install pyflakes",
                     '[py, "-m", "pip", "install", "-q", whl]', 'pip install "taskrail @ git+https://github.com/x/y"'):
            self.assertEqual(offences(text), [], text)


if __name__ == "__main__":
    unittest.main()
