"""python -I rag_test/chat_eval/test_to_ragas.py"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import to_ragas  # noqa: E402

GOLD = {"r16": {"id": "r16", "reference": "18초, 23초", "reference_doc_ids": ["D1"]}}


def record(cid, answer="18초입니다", results=None, src=None, status="passed"):
    results = [{"name": "search_kbo_documents", "status": "success", "content": "피치클락 18초 23초"}] if results is None else results
    case = {"id": cid, "turns": ["피치클락?"], **({"src": src} if src else {})}
    return json.dumps({"id": cid, "case": case, "status": status, "turn": {"question": "피치클락?", "answer": answer, "tool_results": results}}, ensure_ascii=False)


class ToRagasTest(unittest.TestCase):
    meta = json.dumps({"meta": {"label": "rag", "llm_model": "m", "rag_search_mode": "rerank", "result_chars": 0}})

    def test_maps_golden_by_id_or_src_and_filters_contexts(self):
        results = [{"name": "ask_baseball", "status": "success", "content": "요약"},
                   {"name": "get_games", "status": "error", "content": "실패"},
                   {"name": "present_planning_questions", "status": "success", "content": "UI"},
                   {"name": "search_kbo_documents", "status": "success", "content": "근거"}]
        rows, skipped = to_ragas.convert([self.meta, record("r16", results=results), record("rule1", src="golden r16 / 1013"),
                                          record("x1"), record("rule4", src="golden r28"), record("r16b", src="golden r16", answer=" "),
                                          record("r16c", src="golden r16", results=[])], GOLD)
        self.assertEqual([r["id"] for r in rows], ["r16", "rule1"])
        self.assertEqual(rows[0]["retrieved_contexts"], ["근거"])
        self.assertEqual(rows[1]["reference"], "18초, 23초")
        self.assertEqual(rows[0]["metadata"]["scope"], "chat_e2e_final_answer")
        self.assertEqual(skipped, {"x1": "정답 문장 없음", "rule4": "정답 문장 없음", "r16b": "빈 답변", "r16c": "도구 결과 없음"})

    def test_rejects_truncated_runs_unless_allowed(self):
        truncated = json.dumps({"meta": {"label": "old"}})
        with self.assertRaises(ValueError):
            to_ragas.convert([truncated, record("r16")], GOLD)
        rows, _ = to_ragas.convert([truncated, record("r16")], GOLD, allow_truncated=True)
        self.assertEqual(len(rows), 1)


if __name__ == "__main__":
    unittest.main()
