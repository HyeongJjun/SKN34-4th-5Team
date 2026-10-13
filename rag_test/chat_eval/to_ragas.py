"""chat_eval 결과(실제 챗봇 최종 답변 + 도구 결과)를 eval_ragas.py 입력으로 바꾼다. 표준 라이브러리만 쓴다.

#82 export_ragas 는 '검색 + 단일 생성'을 평가한다. 이 변환은 실제 v2 그래프(JEV → 메인 → 전문 에이전트·도구)가
만든 최종 답변이 그 턴의 도구 결과에 근거하는지(Faithfulness)를 같은 eval_ragas.py 로 재기 위한 것이다.

    python -I rag_test/chat_eval/to_ragas.py --run backend/artifacts/chat_eval/<label>_<시각>.jsonl \
        --golden backend/llm/v2/evaluation/golden/golden_rule.jsonl --golden backend/llm/v2/evaluation/golden/golden_venue.jsonl \
        --output backend/artifacts/rag_eval/<label>-ragas.jsonl

- 정답 문장(reference)은 골든셋에서 가져온다. 문항 id 가 골든 id 이거나 src 가 "golden r16" 형식이어야 한다.
- 근거 문맥은 그 턴의 도구 결과다. 전문 에이전트 요약(ask_*)과 선택 UI(present_planning_questions), 실패한 도구 결과는 뺀다.
- chat_eval 을 --result-chars 0 으로 돌린 결과만 받는다(잘린 문맥으로 충실도를 재면 근거 누락이 실패로 잡힌다).
- 도구 결과 하나가 문맥 하나다. 검색 도구 결과는 여러 문서가 한 문맥에 묶이므로 context_precision 은 참고만 한다.
"""
import argparse
import json
import re
import sys
from pathlib import Path

EXCLUDED = {"present_planning_questions"}
SRC = re.compile(r"golden\s+([a-z]\d+)", re.I)


def load_references(paths):
    references = {}
    for path in paths:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                if isinstance(row.get("reference"), str) and row["reference"].strip():
                    references[row["id"]] = row
    return references


def golden_id(case, references):
    if case["id"] in references:
        return case["id"]
    found = SRC.search(case.get("src") or "")
    return found.group(1) if found and found.group(1) in references else None


def contexts(turn):
    return [r["content"] for r in turn.get("tool_results", [])
            if r.get("status") != "error" and not r["name"].startswith("ask_") and r["name"] not in EXCLUDED
            and str(r.get("content") or "").strip()]


def convert(run_lines, references, allow_truncated=False):
    meta, rows, skipped = {}, [], {}
    for line in run_lines:
        if not line.strip():
            continue
        record = json.loads(line)
        if "meta" in record:
            meta = record["meta"]
            if meta.get("result_chars", 3000) != 0 and not allow_truncated:
                raise ValueError("chat_eval 을 --result-chars 0 으로 다시 실행해야 한다(도구 결과가 잘려 있음)")
            continue
        case, turn = record["case"], record.get("turn") or {}
        gid = golden_id(case, references)
        reason = ("정답 문장 없음" if gid is None else "실행 오류" if record.get("status") == "error"
                  else "빈 답변" if not str(turn.get("answer") or "").strip() else "도구 결과 없음" if not contexts(turn) else None)
        if reason:
            skipped[case["id"]] = reason
            continue
        gold = references[gid]
        rows.append({"id": case["id"], "question": turn["question"], "user_input": turn["question"],
                     "reference": gold["reference"], "reference_doc_ids": gold.get("reference_doc_ids", []),
                     "response": turn["answer"], "retrieved_contexts": contexts(turn), "retrieved_doc_ids": [],
                     "metadata": {"dataset": f"chat_eval:{meta.get('label', '')} golden:{gid}", "scope": "chat_e2e_final_answer",
                                  "generation_model": str(meta.get("llm_model", "")), "mode": str(meta.get("rag_search_mode", ""))}})
    return rows, skipped


def main(argv=None):
    parser = argparse.ArgumentParser(description="chat_eval 결과 → eval_ragas.py 입력(jsonl)")
    parser.add_argument("--run", required=True, help="chat_eval 결과 jsonl")
    parser.add_argument("--golden", action="append", required=True, help="reference 가 있는 골든 jsonl (여러 번 지정)")
    parser.add_argument("--output", required=True)
    parser.add_argument("--allow-truncated", action="store_true", help="잘린 도구 결과도 허용(비교용, 충실도 과소평가 주의)")
    o = parser.parse_args(argv)
    try:
        rows, skipped = convert(Path(o.run).read_text(encoding="utf-8").splitlines(), load_references(o.golden), o.allow_truncated)
        if not rows:
            raise ValueError("변환된 문항이 없다: " + json.dumps(skipped, ensure_ascii=False))
        with Path(o.output).open("x", encoding="utf-8") as out:
            out.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    except (ValueError, OSError) as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(f"변환 {len(rows)}개 -> {o.output}")
    for cid, reason in skipped.items():
        print(f"  제외 {cid}: {reason}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
