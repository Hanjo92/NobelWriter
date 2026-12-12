"""Regression tests for story recall using the writer-facing command."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "skills/novel-writing/scripts/story_recall.py"


class StoryRecallTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name)
        self.rt = "projects/glass/ledger/"
        self.write("drafts/원고/glass-ch003.md", "# 3화\n" + "파도는 잔잔했다. " * 80 + "\n윤서가 유리새의 깨진 부리를 보았다.")
        self.write("drafts/원고/glass-ch018.md", "윤서는 유리새를 돌려주었다.")
        self.write("drafts/원고/glass-ch019.md", "미래유출 유리새")
        self.write("drafts/원고/brass-ch003.md", "다른작품유출 유리새")
        self.write("drafts/초고/glass-ch003.md", "초고유출 유리새")
        self.write(self.rt + "payoff-tracker.md",
                   "| Setup | Introduced | Expected Return | Status |\n| --- | --- | --- | --- |\n"
                   "| 깨진 부리 | ch003 | 아크2(12화 환기, 18화 회수) | 미래유출 |\n"
                   "| 은침 | 3화 | 20~22화 | pending |\n")
        self.write(self.rt + "knowledge-state.md",
                   "| Character | Knows | Since | Notes |\n| --- | --- | --- | --- |\n"
                   "| 윤서 | 깨진 부리를 보았다 | ch003 | 미래유출 |\n"
                   "| 윤서 | 미래유출 유리새 | ch020 | 후일 |\n")
        self.write(self.rt + "continuity.md",
                   "| Range | Fact | Status | Source |\n| --- | --- | --- | --- |\n"
                   "| ch003 | 유리새는 윤서 소유 | 확인 | 원고 |\n"
                   "| ch003 | ch18-20에서 미래유출 | 미정 | 설계 |\n"
                   "| 아크2 | 미래유출 | 미정 | 설계 |\n")

    def write(self, rel, content):
        p = self.ws / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")

    def run_cli(self, mode="draft", query="유리새가 윤서의 깨진 부리", *args):
        return subprocess.run([sys.executable, str(SCRIPT), "--series", "glass", "--mode", mode,
                               "--chapter", "18", "--query", query, *args], cwd=self.ws,
                              text=True, capture_output=True)

    def pack(self, *args):
        run = self.run_cli(*args)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def test_evidence_provenance_and_visibility(self):
        result = self.pack()
        self.assertEqual(result["through"], 17)
        self.assertEqual({i["kind"] for i in result["evidence"]}, {"원고", "continuity", "knowledge-state", "payoff-tracker"})
        for item in result["evidence"]:
            self.assertNotIn("유출", item["excerpt"])
            if item["kind"] == "원고":
                self.assertTrue(item["path"].endswith("glass-ch003.md"))
                first, last = item["lines"]
                lines = (self.ws / item["path"]).read_text().splitlines()
                self.assertIn(item["excerpt"], "\n".join(lines[first - 1:last]))
            else:
                self.assertEqual(item["source_finals"], ["drafts/원고/glass-ch003.md"])
        self.assertTrue(any("자동 판독" in s for s in result["gaps"]))
        qa = self.pack("qa", "돌려주었다")
        self.assertTrue(any(i["path"].endswith("glass-ch018.md") for i in qa["evidence"]))

    def test_due_routing_separate_from_query_and_history(self):
        plan = self.pack("plan", "일식", "--end", "21")
        self.assertEqual(plan["through"], 17)
        self.assertEqual([i["return_window"] for i in plan["evidence"]], [[18, 18], [20, 22]])
        self.assertNotIn("미래유출", json.dumps(plan, ensure_ascii=False))

    def test_edit_and_budget(self):
        self.write("drafts/원고/glass-ch003.md", "새로 고친 호박단추")
        after = self.pack("draft", "호박단추")
        self.assertIn("호박단추", after["evidence"][0]["excerpt"])
        self.assertEqual(after, self.pack("draft", "호박단추"))
        tiny = self.pack("draft", "호박단추", "--max-chars", "1")
        self.assertEqual(tiny["evidence"], [])
        self.assertGreater(tiny["budget"]["omitted"], 0)

    def test_handoff_final_and_scope_errors(self):
        rel = "drafts/원고/20260307-ch010-012-last-stop.md"
        self.write(rel, "정차장에서 찾은 모래시계")
        result = self.pack("draft", "모래시계", "--final", "ch010-012", rel)
        self.assertEqual(result["evidence"][0]["path"], rel)
        for span, path in (("ch16-18", rel), ("ch3", "drafts/원고/glass-ch019.md"),
                           ("ch3", "drafts/원고/brass-ch003.md"), ("ch1", "drafts/초고/glass-ch003.md")):
            self.assertNotEqual(self.run_cli("draft", "윤서", "--final", span, path).returncode, 0)

    def test_no_evidence_at_opening(self):
        result = self.pack("draft", "무지개", "--chapter", "1")
        self.assertEqual(result["through"], 0)
        self.assertFalse(result["evidence"])
        self.assertTrue(result["gaps"])


if __name__ == "__main__":
    unittest.main()
