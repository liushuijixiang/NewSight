"""NewSight configuration.

All tunables live here so that experiments (scripts/calibrate_weights.py) can
override them without touching business logic.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("NEWSIGHT_DATA_DIR", ROOT / "data"))
FIXTURE_DIR = ROOT / "tests" / "fixtures"
WEIGHTS_FILE = ROOT / "config" / "weights.json"

ZHIHU_BASE = "https://developer.zhihu.com"

# Endpoints verified against the official open platform on 2026-12-04.
EP_HOT_LIST = "/api/v1/content/hot_list"
EP_ZHIHU_SEARCH = "/api/v1/content/zhihu_search"
EP_GLOBAL_SEARCH = "/api/v1/content/global_search"
EP_ZHIDA = "/v1/chat/completions"


@dataclass
class QualityWeights:
    """Q = wF*F + wI*I + wE*E + wA*A + wC*C  (each feature in [0, 1])."""

    freshness: float = 0.20
    information_gain: float = 0.30
    evidence: float = 0.25
    author: float = 0.15
    discussion: float = 0.10
    # provenance of these numbers; overwritten by the calibration script
    calibration: str = "default-prior (uncalibrated)"

    def normalized(self) -> "QualityWeights":
        total = (
            self.freshness
            + self.information_gain
            + self.evidence
            + self.author
            + self.discussion
        )
        if total <= 0:
            raise ValueError("quality weights must sum to a positive number")
        return QualityWeights(
            freshness=self.freshness / total,
            information_gain=self.information_gain / total,
            evidence=self.evidence / total,
            author=self.author / total,
            discussion=self.discussion / total,
            calibration=self.calibration,
        )

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class TopicWeights:
    """TopicScore = wF*freshness + wN*valid_new + wQ*quality + wE*external
    - wC*read_coverage  (coverage is a penalty)."""

    freshness: float = 0.28
    valid_new_answers: float = 0.26
    answer_quality: float = 0.20
    external_heat: float = 0.16
    read_coverage_penalty: float = 0.30
    stale_penalty: float = 0.10


@dataclass
class Settings:
    access_secret: str = field(default_factory=lambda: os.environ.get("ZHIHU_ACCESS_SECRET", ""))
    db_path: Path = field(default_factory=lambda: DATA_DIR / "newsight.sqlite3")
    # cache / quota
    cache_ttl_seconds: int = 900
    daily_call_budget: int = 900  # official free tier is 1000 search calls/day
    request_timeout: float = 30.0
    # data mode: live | cache_only | fixture
    data_mode: str = field(default_factory=lambda: os.environ.get("NEWSIGHT_DATA_MODE", "live"))
    # scoring
    quality: QualityWeights = field(default_factory=QualityWeights)
    topic: TopicWeights = field(default_factory=TopicWeights)
    # thresholds
    freshness_half_life_hours: float = 72.0
    substantive_change_ratio: float = 0.08
    substantive_change_chars: int = 80
    valid_answer_quality_gate: float = 0.55
    # Derived from the calibrated score distribution: D-grade chatter <= 0.37,
    # C-grade single-fact posts ~0.50, A-grade cited analysis ~0.90.
    # 0.62 keeps the D/C tail out of the radar feed.
    radar_injection_gate: float = 0.62
    radar_relevance_gate: float = 0.34
    exhausted_coverage: float = 0.70
    stale_after_hours: float = 72.0
    reactivation_quality: float = 0.68

    def __post_init__(self) -> None:
        self.db_path = Path(self.db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if WEIGHTS_FILE.exists():
            try:
                blob = json.loads(WEIGHTS_FILE.read_text(encoding="utf-8"))
                if "quality" in blob:
                    self.quality = QualityWeights(**blob["quality"])
                if "topic" in blob:
                    self.topic = TopicWeights(**blob["topic"])
            except Exception:  # pragma: no cover - config must never hard-fail
                pass

    @property
    def has_credentials(self) -> bool:
        return bool(self.access_secret)


RADAR_CATEGORIES = [
    ("breaking_news", "新闻与突发事件", ["突发 事件 最新消息", "今日 重大新闻"], 1.00),
    ("tech_ai", "科技与 AI", ["AI 大模型 最新进展", "芯片 半导体 最新消息"], 0.95),
    ("research", "学术研究", ["最新 论文 研究成果", "科学 发现 研究团队"], 0.80),
    ("economy", "经济与商业", ["财报 业绩 市场 最新", "行业 政策 影响 企业"], 0.85),
    ("world", "国际动态", ["国际 局势 最新进展", "外交 会谈 最新"], 0.80),
    ("society", "社会热点", ["社会 热点 事件 讨论", "民生 政策 新规"], 0.70),
]

settings = Settings()
