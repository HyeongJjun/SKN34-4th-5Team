"""하이라이트 장면 설명을 임베딩해 Qdrant 에 넣고, "슈퍼캐치"·"극적인 역전"처럼 말로 묘사한 장면을 의미로 찾는다.

장면표(llm.highlights)가 원본이고 이 컬렉션은 검색용 색인이다. 영상마다 지우고 다시 넣어서(재분석으로 장면이 바뀌어도)
낡은 점이 남지 않는다. 임베딩은 OpenRouter(HIGHLIGHT_EMBEDDING_MODEL, 기본 google/gemini-embedding-2)를 쓴다.
"""
import os
import uuid
import urllib.error

from qdrant_client import models

from llm.highlights import HighlightError, _http_json, env

DEFAULT_MODEL = "google/gemini-embedding-2"


def model_name():
    return os.getenv("HIGHLIGHT_EMBEDDING_MODEL") or DEFAULT_MODEL


def collection_name():
    return os.getenv("HIGHLIGHT_QDRANT_COLLECTION") or "kbo_highlight_scenes"


def client():
    from llm.vector_store import client as qdrant
    return qdrant()


def scene_text(scene):
    video = scene.video
    matchup = " vs ".join(t.team_code for t in (video.away_team, video.home_team) if t)
    when = f"{scene.inning}회{scene.half}" if scene.inning else ""
    who = " ".join(part for part in (
        scene.batting_team.team_code if scene.batting_team else "", scene.batter_name,
        f"투수 {scene.pitcher_name}" if scene.pitcher_name else "") if part)
    head = " ".join(part for part in (str(video.game_date or ""), matchup, when, who, scene.event) if part)
    return f"{head}: {scene.description}" if scene.description else head


def embed(texts, _http=_http_json):
    key = env("OPENROUTER_API_KEY")
    if not key:
        raise HighlightError("OPENROUTER_API_KEY 가 없습니다.")
    try:
        response = _http("https://openrouter.ai/api/v1/embeddings", {"model": model_name(), "input": list(texts)},
                         {"Authorization": f"Bearer {key}"}, timeout=60)
    except urllib.error.HTTPError as exc:
        raise HighlightError(f"임베딩 {exc.code}: {exc.read()[:300].decode(errors='replace')}") from None
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise HighlightError(f"임베딩 호출 실패: {type(exc).__name__}: {exc}") from None
    try:
        rows = sorted(response["data"], key=lambda row: row["index"])
        vectors = [row["embedding"] for row in rows]
    except (KeyError, TypeError) as exc:
        raise HighlightError(f"임베딩 응답 형식 오류: {str(response)[:300]}") from exc
    if len(vectors) != len(texts):
        raise HighlightError("임베딩 개수가 입력과 다릅니다.")
    return vectors


def ensure_collection(size):
    db, name = client(), collection_name()
    if not db.collection_exists(name):
        db.create_collection(name, vectors_config=models.VectorParams(size=size, distance=models.Distance.COSINE))
    elif db.get_collection(name).config.params.vectors.size != size:
        raise HighlightError(f"{name} 컬렉션 차원이 {size} 와 다릅니다. 모델을 바꿨다면 컬렉션 이름도 바꾸세요.")
    return name


def index_video(video, _embed=None):
    """영상 하나의 장면을 모두 다시 색인한다. 넣은 장면 수를 돌려준다."""
    scenes = list(video.scenes.select_related("video__home_team", "video__away_team", "batting_team"))
    if not scenes:
        return 0
    vectors = (_embed or embed)([scene_text(s) for s in scenes])
    name = ensure_collection(len(vectors[0]))
    by_video = models.Filter(must=[models.FieldCondition(key="video_id", match=models.MatchValue(value=video.video_id))])
    client().delete(name, points_selector=models.FilterSelector(filter=by_video), wait=True)
    client().upsert(name, wait=True, points=[models.PointStruct(
        id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"highlight:{model_name()}:{s.pk}")), vector=vector,
        payload={"scene_id": s.pk, "video_id": video.video_id, "model": model_name()}) for s, vector in zip(scenes, vectors)])
    return len(scenes)


def rank(query, scene_ids, k=50, _embed=None):
    """scene_ids 안에서 query 와 가까운 장면 id 를 가까운 순으로. 색인이 없거나 임베딩이 실패하면 None."""
    scene_ids = list(scene_ids)
    if not scene_ids:
        return []
    try:
        name = collection_name()
        if not client().collection_exists(name):
            return None
        vector = (_embed or embed)([query])[0]
        # 후보가 너무 많으면(필터 없는 시즌 전체) 필터 없이 넉넉히 받아 후보와 겹치는 것만 쓴다
        narrow = len(scene_ids) <= 5000
        only = models.Filter(must=[models.FieldCondition(key="scene_id", match=models.MatchAny(any=scene_ids))])
        points = client().query_points(name, query=vector, query_filter=only if narrow else None,
                                       limit=k if narrow else 500, with_payload=True).points
    except Exception:  # noqa: BLE001 - 의미 검색은 보조라 실패해도 기존 정렬로 답한다
        return None
    allowed = set(scene_ids)
    return [point.payload["scene_id"] for point in points if point.payload["scene_id"] in allowed][:k]




# ---- 실험: 유튜브 영상 자체 임베딩 RAG (HIGHLIGHT_SEARCH_MODE=video) ----
# 하이라이트를 CLIP_SEC 초 구간으로 잘라(_trial_video_embedding.py, 호스트에서) 화면(mp4)과 해설 소리(mp3)를 따로 임베딩한다.
# 임베딩 API 는 영상 입력에서 소리를 쓰지 않는다(20초 = 20프레임 x 66토큰). 검색은 두 컬렉션 순위를 RRF 로 합친다.
# 장면 설명이 없어서 무슨 장면인지는 모른다. 장면표 방식과 챗봇에서 비교하기 위한 것.
CLIP_SEC = 20
RRF_K = 60
# kind: (파일 패턴, mime, OpenRouter content type(문서에 없어 오류 메시지로 확인), 기본 컬렉션)
MEDIA = {
    "video": ("clip_*.mp4", "video/mp4", "input_video", "kbo_highlight_clips"),
    "audio": ("audio_*.mp3", "audio/mp3", "input_audio", "kbo_highlight_clips_audio"),
    # 화면+소리를 한 요청에 같이 넣어 벡터 하나로 (clip_NNN.mp4 옆의 audio_NNN.mp3 를 함께 보낸다)
    "joint": ("clip_*.mp4", None, None, "kbo_highlight_clips_joint"),
}


def search_mode():
    return os.getenv("HIGHLIGHT_SEARCH_MODE", "").strip().lower()


def clip_collection(kind="video"):
    return os.getenv(f"HIGHLIGHT_CLIP_COLLECTION_{kind.upper()}") or MEDIA[kind][3]


def clip_sources():
    """HIGHLIGHT_CLIP_SOURCES=video|audio|video,audio (기본 둘 다) — 챗봇에서 화면만/소리만/합침을 비교할 때."""
    raw = os.getenv("HIGHLIGHT_CLIP_SOURCES") or "video,audio"
    return [kind for kind in (part.strip() for part in raw.split(",")) if kind in MEDIA]


def clip_weights():
    """HIGHLIGHT_CLIP_WEIGHTS=video:0.5,audio:1 — RRF 에서 각 컬렉션 순위에 곱할 가중치(기본 1)."""
    weights = {kind: 1.0 for kind in MEDIA}
    for part in (os.getenv("HIGHLIGHT_CLIP_WEIGHTS") or "").split(","):
        kind, _, value = part.partition(":")
        if kind.strip() in MEDIA and value.strip():
            weights[kind.strip()] = float(value)
    return weights


def embed_media(path, kind="video", _http=_http_json):
    """구간 파일 하나를 임베딩한다. (벡터, usage)"""
    import base64
    key = env("OPENROUTER_API_KEY")
    if not key:
        raise HighlightError("OPENROUTER_API_KEY 가 없습니다.")
    def part(file, media):
        _, mime, content_type, _ = MEDIA[media]
        return {"type": content_type, content_type: {"data": f"data:{mime};base64," + base64.b64encode(file.read_bytes()).decode()}}

    parts = ([part(path, "video"), part(path.with_name(path.name.replace("clip_", "audio_").replace(".mp4", ".mp3")), "audio")]
             if kind == "joint" else [part(path, kind)])
    try:
        response = _http("https://openrouter.ai/api/v1/embeddings",
                         {"model": model_name(), "input": [{"content": parts}]},
                         {"Authorization": f"Bearer {key}"}, timeout=180)
        if len(response["data"]) != 1:
            raise ValueError(f"벡터가 {len(response['data'])}개 왔습니다(1개여야 함)")
        return response["data"][0]["embedding"], response.get("usage") or {}
    except urllib.error.HTTPError as exc:
        raise HighlightError(f"{kind} 임베딩 {exc.code}: {exc.read()[:300].decode(errors='replace')}") from None
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, IndexError, TypeError) as exc:
        raise HighlightError(f"{kind} 임베딩 실패: {type(exc).__name__}: {exc}") from None


def index_clips(video_id, folder, kind="video", first_only=False, report=print, _embed_media=None):
    """folder 의 구간 파일을 임베딩해 넣는다. first_only 면 첫 구간만 시험하고 사용량만 알려 준다."""
    from pathlib import Path
    pattern = MEDIA[kind][0]
    files = sorted(Path(folder).glob(pattern))
    if not files:
        raise HighlightError(f"{folder} 에 {pattern} 가 없습니다. 호스트에서 _trial_video_embedding.py 먼저.")
    embed_one = _embed_media or embed_media
    vector, usage = embed_one(files[0], kind)
    report(f"{kind} 첫 구간 성공 · 차원 {len(vector)} · 사용량 {usage} · 구간 {len(files)}개")
    if first_only:
        return 0
    db, name = client(), clip_collection(kind)
    if not db.collection_exists(name):
        db.create_collection(name, vectors_config=models.VectorParams(size=len(vector), distance=models.Distance.COSINE))
    points, cost = [], float(usage.get("cost") or 0)
    for number, path in enumerate(files):
        if number:
            vector, usage = embed_one(path, kind)
            cost += float(usage.get("cost") or 0)
        points.append(models.PointStruct(id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"clip:{kind}:{model_name()}:{video_id}:{number}")),
                                         vector=vector, payload={"video_id": video_id, "start_sec": number * CLIP_SEC}))
    db.upsert(name, points=points, wait=True)
    report(f"{kind} {len(points)}개 구간 적재 · 보고된 비용 ${cost:.4f}")
    return len(points)


def search_clips(text, video_ids, k=3, sources=None):
    """video_ids 안에서 text 와 가까운 구간 [(video_id, start_sec, 점수, {kind: 순위})]. 색인이 하나도 없으면 None.

    화면·소리 컬렉션에서 각각 순위를 받아 RRF(1/(60+순위)) 로 합친다. 한쪽에만 있는 구간도 그쪽 점수만큼 오른다."""
    kinds = [kind for kind in (sources or clip_sources()) if client().collection_exists(clip_collection(kind))]
    if not kinds:
        return None
    vector = embed([text])[0]
    only = models.Filter(must=[models.FieldCondition(key="video_id", match=models.MatchAny(any=list(video_ids)))])
    fused, ranks, weights = {}, {}, clip_weights()
    for kind in kinds:
        points = client().query_points(clip_collection(kind), query=vector, query_filter=only,
                                       limit=max(k * 10, 30), with_payload=True).points
        for rank, point in enumerate(points, 1):
            key = (point.payload["video_id"], point.payload["start_sec"])
            fused[key] = fused.get(key, 0.0) + weights[kind] / (RRF_K + rank)
            ranks.setdefault(key, {})[kind] = rank
    best = sorted(fused, key=fused.get, reverse=True)[:k]
    return [(vid, start, round(fused[(vid, start)], 4), ranks[(vid, start)]) for vid, start in best]
