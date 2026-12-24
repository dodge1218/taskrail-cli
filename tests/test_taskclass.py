import types, unittest

from taskrail import taskclass

CFG = {"task_classes": {
    "default": "standard",
    "classes": {"basic": {"tier": "cheap", "effort": "none", "max_turns": 12, "max_output_tokens": 2000},
                "standard": {"tier": "cheap", "effort": "low"},
                "intense": {"tier": "mid", "effort": "medium", "max_turns": 40}},
    "rules": [{"class": "intense", "if_any": ["refactor", "concurren"]},
              {"class": "basic", "if_any": ["rename", "typo"], "max_task_chars": 200}]}}


def args(**kw):
    base = dict(tier=None, effort=None, max_turns=None, task_class=None, max_output_tokens=None)
    base.update(kw)
    return types.SimpleNamespace(**base)


class TaskClassTest(unittest.TestCase):
    def test_no_section_keeps_old_defaults(self):
        a = args()
        d = taskclass.apply(a, {}, "anything")
        self.assertEqual((a.tier, a.effort, a.max_turns), ("cheap", "low", 30))
        self.assertIsNone(d["task_class"])

    def test_basic_rule_and_size_limit(self):
        a = args()
        d = taskclass.apply(a, CFG, "Fix the typo in README.")
        self.assertEqual(d["task_class"], "basic")
        self.assertEqual((a.tier, a.effort, a.max_turns, a.max_output_tokens), ("cheap", "none", 12, 2000))
        a = args()
        self.assertEqual(taskclass.apply(a, CFG, "Fix the typo. " + "x" * 300)["task_class"], "standard")

    def test_intense_rule_first(self):
        a = args()
        self.assertEqual(taskclass.apply(a, CFG, "rename and refactor the parser")["task_class"], "intense")
        self.assertEqual(a.tier, "mid")

    def test_header_wins_and_cli_flags_are_kept(self):
        a = args(effort="high")
        d = taskclass.apply(a, CFG, "priority: basic\nrefactor everything")
        self.assertEqual(d["task_class"], "basic")
        self.assertEqual((a.tier, a.effort), ("cheap", "high"))

    def test_requested_class(self):
        a = args(task_class="intense")
        self.assertEqual(taskclass.apply(a, CFG, "fix typo")["task_class"], "intense")
        with self.assertRaises(SystemExit):
            taskclass.apply(args(task_class="nope"), CFG, "x")


if __name__ == "__main__":
    unittest.main()
