r"""규정 검색을 방식을 고를 때 쓰지 않은 새 문항 60개로 잰다. Docker · DB 없이 돌고, 설정을 바꾸지 않고 한 번만 잰다.

  uv run --no-project --python 3.12 --with-requirements backend/requirements.txt python rag_test/eval_rule_unseen.py

- 레포 루트 .env 에 OPENAI_API_KEY(임베딩) · OPENROUTER_API_KEY(리랭커)가 있어야 한다. 비용이 든다.
- 규정집 387청크만 메모리 Qdrant 에 넣는다. 구장 문서가 없어 운영 색인보다 쉬우므로, 옛 31문항도 같은 조건으로 다시 잰다.
- 리랭커가 한 번이라도 실패하면 이전 방식 순서로 조용히 바뀌므로 멈춘다.
- --smoke: 키 없이 가짜 임베딩으로 연결만 확인한다(점수는 뜻이 없다).

측정 결과 (2026-12-23, 새 60문항, 문항은 AI가 작성)

  방식                          Hit@1        MRR
  이전 방식(벡터+키워드 재정렬)  50% (30개)   0.585
  벡터 + BM25                   43% (26개)   0.557
  벡터 + 리랭커                 87% (52개)   0.883
  벡터 + BM25 + 리랭커 (선택)   92% (55개)   0.942
"""
import csv
import hashlib
import os
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "backend/llm/v2/evaluation/golden"
sys.path.insert(0, str(ROOT / "backend"))
sys.stdout.reconfigure(encoding="utf-8")


def fake_vectors(texts):
    return [[b / 255 for b in hashlib.sha512(t.encode()).digest()] * 24 for t in texts]  # 64 × 24 = 1536


def main(smoke):
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    missing = [k for k in ("OPENAI_API_KEY", "OPENROUTER_API_KEY") if not os.getenv(k)]
    if missing and not smoke:
        sys.exit(f".env 에 {', '.join(missing)} 가 없습니다.")
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django
    django.setup()
    from django.core.management import call_command
    from qdrant_client import QdrantClient

    from llm import reranker, sparse_index, vector_store
    from llm.v2.club import retrieval

    real_rerank = reranker.rerank

    def strict_rerank(query, rows, *args, **kwargs):
        ranked = real_rerank(query, rows, *args, **kwargs)
        if rows and not ranked:  # 후보 0개는 실패가 아니다: 검색이 분류를 풀고 다시 찾는다
            sys.exit("리랭커 호출이 실패해 멈췄습니다. 키와 네트워크를 확인하세요.")
        return ranked

    if smoke:
        retrieval.embed_many = fake_vectors
        strict_rerank = lambda query, rows, top_n, model=None: rows[:top_n]  # noqa: E731
    with open(ROOT / "data/preprocessed/kbo_rulebook_chunks.csv", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    db = QdrantClient(":memory:")
    with patch("llm.vector_store.client", return_value=db), patch("llm.reranker.rerank", strict_rerank):
        for i in range(0, len(rows), 100):
            part = rows[i:i + 100]
            vectors = retrieval.embed_many([r["content"].strip() for r in part])
            vector_store.upsert_documents([
                {"id": r["doc_id"], "content": r["content"].strip(), "embedding": v,
                 "metadata": {k: x for k, x in r.items() if k != "content"}} for r, v in zip(part, vectors)])
        sparse_index.build_from_documents(report=lambda _: None)
        for label, name in (("옛 31문항", "golden_rule.jsonl"), ("새 60문항", "golden_rule_unseen.jsonl")):
            call_command("eval_retrieval", golden=str(GOLDEN / name), label=("연결확인_" if smoke else "") + label, detail=True,
                         modes="vector,hybrid,vector_rerank,rerank")


if __name__ == "__main__":
    main("--smoke" in sys.argv)
