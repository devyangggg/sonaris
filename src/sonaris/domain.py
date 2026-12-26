"""Shared domain values for whole-song analysis and retrieval."""

from dataclasses import dataclass
from math import isfinite

ASPECTS = ("rhythm", "drums", "bass", "melody", "harmony", "vocals", "lyrics", "production", "structure", "overall")
TOP_RESULTS = 5
ANALYSIS_VERSION = "dsp-v3-htdemucs"
ASPECT_STATES = frozenset({"ready", "missing_input", "low_confidence", "failed", "not_run", "not_permitted"})


@dataclass(frozen=True)
class AspectFeature:
    aspect: str
    state: str
    vector: tuple[float, ...] | None
    descriptors: dict[str, float | str]
    version: str
    quality: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.aspect not in ASPECTS:
            raise ValueError(f"Unknown aspect: {self.aspect}")
        if self.state not in ASPECT_STATES:
            raise ValueError(f"Unknown aspect state: {self.state}")
        if self.vector is not None and (not self.vector or not all(isfinite(v) for v in self.vector)):
            raise ValueError("A feature vector must be nonempty and finite")
        if self.state == "ready" and self.vector is None:
            raise ValueError("A ready feature must have a vector")
        if self.state not in {"ready", "low_confidence"} and self.vector is not None:
            raise ValueError("An unavailable feature cannot have a vector")


@dataclass(frozen=True)
class Analysis:
    sha256: str
    duration_s: float
    version: str
    features: dict[str, AspectFeature]
    recording_fingerprint: str | None = None

    def __post_init__(self) -> None:
        if not isfinite(self.duration_s) or self.duration_s < 0:
            raise ValueError("Duration must be finite and nonnegative")
        if any(key != value.aspect for key, value in self.features.items()):
            raise ValueError("Feature keys must match their aspects")


@dataclass(frozen=True)
class Permissions:
    catalogue_storage: bool = False
    catalogue_analysis: bool = False
    recommendation_visibility: bool = False
    model_training: bool = False
    public_derived_demo: bool = False
    audio_redistribution: bool = False
    lyrics_analysis: bool = False


@dataclass(frozen=True)
class RightsRecord:
    rights_id: str
    source_id: str
    owner_id: str
    license_identifier: str
    evidence: str
    permissions: Permissions
    verified: bool = False
    approved_sha256: str | None = None


@dataclass(frozen=True)
class SearchOptions:
    aspects: tuple[str, ...] = ASPECTS
    weights: dict[str, float] | None = None
    filters: dict[str, str | float | bool] | None = None

    def __post_init__(self) -> None:
        if not self.aspects or any(aspect not in ASPECTS for aspect in self.aspects):
            raise ValueError("Select at least one known aspect")
        if len(set(self.aspects)) != len(self.aspects):
            raise ValueError("Aspects must not be duplicated")
        if self.weights is not None:
            for aspect, weight in self.weights.items():
                if aspect not in ASPECTS:
                    raise ValueError(f"Unknown weighted aspect: {aspect}")
                if not isfinite(weight) or weight < 0:
                    raise ValueError("Weights must be finite and nonnegative")


@dataclass(frozen=True)
class Candidate:
    track_id: str
    sha256: str
    title: str
    artist: str
    analysis: Analysis
    rights: Permissions


@dataclass(frozen=True)
class SearchHit:
    track_id: str
    title: str
    artist: str
    score: float
    coverage: float
    aspects: dict[str, float]
    rank: int
