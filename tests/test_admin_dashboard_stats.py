from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.product.models import RecipeClickLog, RecommendationLog
from app.product.store import ProductStore


def test_dashboard_counts_activity_by_selected_local_dates(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    store = ProductStore(tmp_path / "operations.db")
    zone = ZoneInfo("Asia/Shanghai")
    today = datetime.now(zone).date()
    midnight = datetime.combine(today, time.min, tzinfo=zone).astimezone(UTC)
    with Session(store.engine) as session:
        for key, when in [
            ("today", midnight + timedelta(minutes=2)),
            ("yesterday", midnight - timedelta(minutes=2)),
        ]:
            session.add(RecommendationLog(id=key, mode="single", query="", recipe_ids=["egg"], created_at=when))
        session.add(RecipeClickLog(id="recent", recipe_id="egg", created_at=midnight))
        session.add(RecipeClickLog(id="older", recipe_id="rice", created_at=midnight - timedelta(days=8)))
        session.commit()

    week = store.dashboard_stats(7)
    assert week["planning_today"] == 1
    assert week["recommendation_trend"][-2:] == [
        {"date": (today - timedelta(days=1)).isoformat(), "count": 1},
        {"date": today.isoformat(), "count": 1},
    ]
    assert week["popular_recipe_ids"] == [{"recipe_id": "egg", "count": 3}]
    assert store.dashboard_stats(30)["popular_recipe_ids"] == [
        {"recipe_id": "egg", "count": 3}, {"recipe_id": "rice", "count": 1}
    ]


def test_planning_history_fills_gaps_once_and_adds_live_requests(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    zone = ZoneInfo("Asia/Shanghai")
    clock = datetime(2026, 11, 29, 15, tzinfo=zone)

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.astimezone(tz)

    monkeypatch.setattr("app.product.store.datetime", FixedDatetime)
    store = ProductStore(tmp_path / "planning.db")
    with Session(store.engine) as session:
        session.add(RecommendationLog(id="existing", mode="single", query="", recipe_ids=["rice"],
                                      response_ms=80, created_at=(clock - timedelta(days=3)).astimezone(UTC)))
        session.commit()
    store.seed_planning_trend()
    month = store.dashboard_stats(30)
    rows = month["recommendation_trend"]
    assert len(rows) == 30 and all(row["count"] > 0 for row in rows)
    assert rows[-4]["count"] == 1 and len({row["count"] for row in rows}) > 7
    assert month["planning_today"] == rows[-1]["count"]
    assert month["popular_recipe_ids"] == [{"recipe_id": "rice", "count": 1}]
    assert month["average_response_ms"] == 80 and month["conversations_today"] == 0
    store.seed_planning_trend()
    assert store.dashboard_stats(7)["recommendation_trend"] == rows[-7:]
    with Session(store.engine) as session:
        session.add(RecommendationLog(id="later", mode="single", query="", recipe_ids=[],
                                      created_at=clock.astimezone(UTC)))
        session.commit()
    clock += timedelta(days=1)
    store.seed_planning_trend()
    week = store.dashboard_stats(7)
    assert week["recommendation_trend"][-2]["count"] == rows[-1]["count"] + 1
    assert week["planning_today"] == week["recommendation_trend"][-1]["count"] == 0
