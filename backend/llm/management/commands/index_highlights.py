"""분석된 하이라이트 장면 설명을 임베딩해 Qdrant(HIGHLIGHT_QDRANT_COLLECTION)에 넣는다.

  # 몇 장면이 어떤 글로 색인될지만 본다 (비용 없음)
  docker compose exec backend python manage.py index_highlights --dry-run
  # 실제 색인 (OpenRouter google/gemini-embedding-2, 장면 1,000개에 1센트 안팎)
  docker compose exec backend python manage.py index_highlights

영상마다 기존 점을 지우고 다시 넣으므로 여러 번 돌려도 된다.

실험 — 영상 자체 임베딩(HIGHLIGHT_SEARCH_MODE=video): 호스트에서 _trial_video_embedding.py prepare 로 자른 구간을 넣는다.
  # 첫 구간만 시험해서 형식·비용 확인
  docker compose exec backend python manage.py index_highlights --clips --video-ids A9B0IIrbf_k
  # 전체 구간 적재 (화면: 20초 구간당 약 $0.017, 영상 1개 약 $0.8)
  docker compose exec backend python manage.py index_highlights --clips --video-ids A9B0IIrbf_k --yes
  # 해설 소리 (임베딩 API 가 영상 입력의 소리를 쓰지 않아 따로 넣는다)
  docker compose exec backend python manage.py index_highlights --clips --kind audio --video-ids A9B0IIrbf_k
"""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from llm import highlight_vectors
from llm.highlights import HighlightError


class Command(BaseCommand):
    help = "하이라이트 장면 설명을 임베딩해 의미 검색 색인을 만든다."

    def add_arguments(self, parser):
        parser.add_argument("--video-ids", default="", help="쉼표로 구분한 영상 ID만")
        parser.add_argument("--dry-run", action="store_true", help="색인할 글만 보고 임베딩하지 않음")
        parser.add_argument("--clips", action="store_true", help="실험: _clips/<영상ID>/ 의 구간 파일 임베딩")
        parser.add_argument("--kind", choices=("video", "audio", "joint"), default="video",
                            help="--clips 대상: video(화면) / audio(해설 소리) / joint(화면+소리를 한 벡터로)")
        parser.add_argument("--yes", action="store_true", help="--clips 에서 첫 구간 시험 후 전체 구간까지 적재")

    def handle(self, *args, **o):
        from llm.models import HighlightScene, HighlightVideo
        if o["clips"]:
            ids = [v.strip() for v in o["video_ids"].split(",") if v.strip()]
            if not ids:
                raise CommandError("--clips 는 --video-ids 가 필요합니다.")
            root = Path(__file__).resolve().parents[3] / "_clips"
            for video_id in ids:
                try:
                    highlight_vectors.index_clips(video_id, root / video_id, o["kind"], first_only=not o["yes"],
                                                  report=self.stdout.write)
                except HighlightError as exc:
                    raise CommandError(f"{video_id}: {exc}") from None
            if not o["yes"]:
                self.stdout.write("첫 구간만 시험했습니다. 전체 적재는 --yes 를 붙이세요.")
            return
        videos = HighlightVideo.objects.filter(status=HighlightVideo.ANALYZED).order_by("game_date")
        ids = [v.strip() for v in o["video_ids"].split(",") if v.strip()]
        if ids:
            videos = videos.filter(video_id__in=ids)
        if o["dry_run"]:
            scenes = HighlightScene.objects.filter(video__in=videos).select_related(
                "video__home_team", "video__away_team", "batting_team")
            for scene in scenes[:5]:
                self.stdout.write(highlight_vectors.scene_text(scene))
            self.stdout.write(f"영상 {videos.count()}개 · 장면 {scenes.count()}개 | 모델 {highlight_vectors.model_name()} "
                              f"→ {highlight_vectors.collection_name()}")
            return
        total = 0
        for video in videos:
            try:
                total += highlight_vectors.index_video(video)
            except HighlightError as exc:
                raise CommandError(f"{video.video_id}: {exc}") from None
        self.stdout.write(self.style.SUCCESS(f"영상 {videos.count()}개 · 장면 {total}개 색인 완료"))
