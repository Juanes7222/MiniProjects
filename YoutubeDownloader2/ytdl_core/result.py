"""
DownloadResult dataclass — the single return type of the entire pipeline.
All consumers (CLI, library users, tests) work with this object.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Literal, Optional


@dataclass
class DownloadResult:
    artist: str
    song: str

    status: Literal["downloaded", "failed", "skipped", "verified"] = "failed"
    reason: Optional[str] = None

    source: Optional[str] = None
    url: Optional[str] = None
    matched_title: Optional[str] = None
    fuzzy_score: int = 0

    heuristic_score: int = 0
    composite_score: int = 0
    score_breakdown: dict[str, int] = field(default_factory=dict)
    decision_id: Optional[str] = None
    selection_snapshot: Optional[dict] = None
    selection_trace: dict = field(default_factory=dict)
    audio_evidence: Optional[dict] = None
    initial_candidate_id: Optional[str] = None
    final_candidate_id: Optional[str] = None
    recording_id: Optional[str] = None
    decision_contract: Optional[int] = None
    decision_stability_measured: bool = False
    decision_provider: str = "heuristic"
    decision_probability: Optional[float] = None
    decision_samples: list[float] = field(default_factory=list)
    decision_runs: int = 0
    decision_threshold: Optional[float] = None
    decision_dimensions: dict[str, float] = field(default_factory=dict)
    decision_failed_gates: list[str] = field(default_factory=list)
    decision_spread: float = 0.0
    decision_stable: bool = True
    decision_choice_probability: Optional[float] = None
    decision_confidence: Optional[float] = None
    decision_needs_review: bool = False
    selection_method: str = "heuristic"
    stage_ms: dict[str, float] = field(default_factory=dict)
    queue_ms: dict[str, float] = field(default_factory=dict)
    calibrated_probability: Optional[float] = None
    acceptance_probability: Optional[float] = None
    candidates_ranked: int = 0
    fallback_used: bool = False

    duration_seconds: int = 0
    file_path: Optional[Path] = None
    file_size_bytes: int = 0
    md5: Optional[str] = None

    musicbrainz_enriched: bool = False
    album: Optional[str] = None
    year: Optional[str] = None
    genre: Optional[str] = None

    fingerprint_verified: bool = False
    fingerprint_confidence: float = 0.0
    fingerprint_matched_title: Optional[str] = None
    fingerprint_label: Optional[str] = None
    silence_ratio: float = 0.0
    duration_verified: bool = True

    def to_dict(self) -> dict:
        """Serialise to a plain dict (suitable for JSON / CSV export)."""
        d = asdict(self)
        if self.file_path is not None:
            d["file_path"] = str(self.file_path)
        return d

    @property
    def ok(self) -> bool:
        return self.status == "downloaded"
