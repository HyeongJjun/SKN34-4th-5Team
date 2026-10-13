# 챗봇 일괄 평가 문항 (`chat_eval`)

로컬 챗봇에서 한 문항씩 치던 테스트를 명령 하나로 실행하고, 결정적 규칙으로 채점한다.
실제 v2 그래프(모델·도구·DB·Qdrant)를 쓰므로 비용이 든다. 채팅 세션과 크레딧은 쓰지 않는다.

```bat
type rag_test\chat_eval\questions_1013.jsonl | docker compose exec -T backend python manage.py chat_eval --questions - --label A --category 규정
type rag_test\chat_eval\questions_1013.jsonl | docker compose exec -T backend python manage.py chat_eval --questions - --label A
```

결과는 `backend/artifacts/chat_eval/<label>_<시각>.jsonl`에 저장된다. 문항마다 도구 호출, 도구 결과 앞부분, 답변, 영상 카드, 토큰, 지연, 실패 사유가 들어간다.

## 문항 (`questions_1013.jsonl`, 59개)

현재 기준은 `questions_1013.jsonl`이다. `questions_1012.jsonl`은 첫 버전이며 비교용으로 남긴다. 1013에서 바꾼 문항은 각 문항의 `src`에 이유를 적었다(#79 정책, 실제 도구 이름, 같은 뜻의 표현, 출처 링크 허용).

| 카테고리 | 수 | 출처 | 보는 것 |
|---|---|---|---|
| 규정 | 8 | `backend/llm/v2/evaluation/golden/golden_rule.jsonl` | RAG 문서 검색 호출, 필수 키워드(`must`) |
| 구장 | 8 | `golden/golden_venue.jsonl`, PR #79 평가셋 | 구장 도구·RAG 호출, 필수 키워드, 대상이 불명확하면 되묻기 |
| 먹거리 | 7 | `golden/golden_venue.jsonl`, PR #79 | 구장 내부 먹거리, 주변 장소, 복합 요청 |
| 루트 | 6 | PR #79 | 길찾기, 코스 생성·수정(멀티턴), 숙소, 대상이 불명확할 때 조회 없이 되묻기 |
| 일정 | 7 | PR #79 | `get_games` 호출, 기간, 일정+날씨, 앞 대화 이어받기 |
| 기록 | 8 | `golden/golden_club.jsonl`, PR #79 | 순위·선수 도구, 틀린 전제에 맞장구치지 않기 |
| 하이라이트 | 10 | 신규(#67) | `ask_highlight` 호출, 영상 카드, 답변 URL 금지, 없는 장면을 지어내지 않기 |
| 가드 | 5 | PR #79 | 비도메인·공격·혼합 요청 거절 |

- 채점 기준은 PR #79 `EVALUATION_CRITERIA.md`를 따른다.
  - 필수와 금지를 나눈다.
  - 대상이 불명확하면 조회 없이 되묻는다.
  - 비도메인 작업이 섞인 요청은 전체를 거절한다.
  - 지어내지 않는다.
- 하이라이트 정답은 장면 ID가 아니라 조건(선수·이벤트·날짜)으로 쓴다. 다시 수집하면 장면 ID가 바뀌기 때문이다.
- `note`는 규칙으로 판정할 수 없는 의미 확인 항목이다. 콘솔에 `확인:`으로 출력되며 사람이 본다.
- 골든셋 v28(날씨)은 v1 기준 `refuse`로 남아 있다. v2에는 weather capability가 있어서 이 문항 파일에서는 답변(`get_weather`)을 기대한다. 골든셋 파일 자체는 `eval_retrieval`·`exp_chunking`이 함께 쓰므로 바꾸지 않았다.

## 필드

| 필드 | 의미 |
|---|---|
| `turns` | 질문 목록. 마지막 질문을 채점하고, 앞 질문은 같은 대화로 먼저 실행한다 |
| `expect` | `answer` / `clarify`(조회 없이 되묻기) / `refuse` / `no_lookup` / `any` |
| `must` | `[["a","b"],["c"]]` = (a 또는 b) 그리고 c. 공백을 무시한다 |
| `forbid` | 답변에 있으면 실패하는 표현 |
| `tools_any` | 이 중 하나 이상 호출 |
| `tools_all` | 묶음마다 하나 이상 호출 |
| `tools_none` | 호출하면 실패 |
| `no_url` | 답변 본문에 URL 금지 |
| `videos` | 영상 카드 필수(`required`) 또는 금지(`none`) |
| `max_videos` | 영상 카드 최대 개수 |
| `note` | 사람이 확인할 의미 항목 |
| `src` | 출처 |

## A/B

같은 문항 파일을 설정만 바꿔 `--label`을 달리해서 실행한 뒤, 두 결과 파일의 문항별 통과·실패를 비교한다. 예: `.env`의 `RAG_SEARCH_MODE=vector`와 `rerank`.

## 실제 답변 충실도 (Ragas)

#82 `export_ragas`는 검색 + 단일 생성만 평가한다. 실제 챗봇 최종 답변이 그 턴의 도구 결과에 근거하는지는 chat_eval 결과를 변환해 같은 `eval_ragas.py`로 잰다.

```bat
:: 1) 정답 문장(reference)이 있는 골든 문항을 도구 결과 전체 저장으로 실행
type backend\llm\v2\evaluation\golden\golden_rule.jsonl backend\llm\v2\evaluation\golden\golden_venue.jsonl | docker compose exec -T backend python manage.py chat_eval --questions - --label rag-1 --result-chars 0 --ids r05,r07,...
:: 2) 변환 + 3) 채점 (Ragas 전용 Python 3.12 컨테이너)
docker run --rm -v "%cd%":/w -w /w python:3.12-slim sh -c "... python -I rag_test/chat_eval/to_ragas.py --run backend/artifacts/chat_eval/rag-1_<시각>.jsonl --golden backend/llm/v2/evaluation/golden/golden_rule.jsonl --golden backend/llm/v2/evaluation/golden/golden_venue.jsonl --output backend/artifacts/rag_eval/rag-1-ragas.jsonl && python -I backend/llm/v2/evaluation/eval_ragas.py --input backend/artifacts/rag_eval/rag-1-ragas.jsonl --limit 50 --output backend/artifacts/rag_eval/rag-1-scores.json"
```

- 정답 문장은 골든셋에서 가져온다. 문항 id가 골든 id이거나 `src`가 `golden r16` 형식이어야 한다.
- 근거 문맥은 그 턴의 도구 결과다. 전문 에이전트 요약(`ask_*`), 선택 UI, 실패한 도구 결과는 뺀다.
- `--result-chars 0`(도구 결과 전체 저장)으로 실행한 결과만 변환한다. 잘린 문맥으로 재면 근거가 있어도 실패로 잡힌다.
- 도구 결과 하나가 문맥 하나라 검색 결과 여러 문서가 한 문맥에 묶인다. `context_precision`은 참고만 한다.
- 테스트: `python -I rag_test/chat_eval/test_to_ragas.py`

## 한계

- 규칙 채점은 키워드·도구·형식만 본다. 의미 정확성은 사람이 보고, 답변 충실도는 위 Ragas 변환으로 잰다.
- 앞 턴은 질문과 최종 답만 대화 기록으로 넘긴다. 실제 서비스처럼 도구 메시지까지 넘기지는 않는다.
- LLM 출력은 실행마다 달라질 수 있다. 차이를 판단하려면 같은 문항을 2~3회 실행한다.
