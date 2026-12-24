import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class OpenclawSkillCopy(unittest.TestCase):
    def test_packaged_skill_matches_integration_source(self):
        a = (ROOT / "integrations" / "openclaw" / "skills" / "taskrail" / "SKILL.md").read_bytes().replace(b"\r\n", b"\n")
        b = (ROOT / "taskrail" / "data" / "openclaw_skill" / "SKILL.md").read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(a, b, "run: cp integrations/openclaw/skills/taskrail/SKILL.md taskrail/data/openclaw_skill/SKILL.md")


if __name__ == "__main__":
    unittest.main()
