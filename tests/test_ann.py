import math

from sonaris.ann import ApproximateIndex
from sonaris.domain import Analysis, AspectFeature, Candidate, Permissions, SearchOptions


ALLOWED = Permissions(catalogue_storage=True, catalogue_analysis=True, recommendation_visibility=True)


def feature(aspect, vector, version="f1", state="ready"):
    return AspectFeature(aspect, state, vector, {}, version)


def analysis(features, version="a1", sha="reference"):
    return Analysis(sha, 1.0, version, {item.aspect: item for item in features})


def candidate(track_id, features, rights=ALLOWED, version="a1"):
    return Candidate(track_id, track_id, track_id, "artist", analysis(features, version, track_id), rights)


def test_nearest_normalized_vectors_and_union_of_weighted_aspects():
    index = ApproximateIndex([
        candidate("rhythm", [feature("rhythm", (1e308, 1e307)), feature("bass", (0.0, 1.0))]),
        candidate("bass", [feature("rhythm", (0.0, 1.0)), feature("bass", (1e-300, 0.0))]),
        candidate("opposite", [feature("rhythm", (-1.0, 0.0))]),
    ])
    reference = analysis([feature("rhythm", (1e-300, 0.0)), feature("bass", (1.0, 0.0))])
    assert index.search(reference, SearchOptions(aspects=("rhythm", "bass")), 1) == {"rhythm", "bass"}
    assert index.search(reference, SearchOptions(aspects=("rhythm", "bass"), weights={"rhythm": 1, "bass": 0}), 1) == {"rhythm"}
    assert index.max_k == 3


def test_sparse_unusable_and_invalid_vectors():
    invalid = feature("bass", (1.0, 0.0))
    object.__setattr__(invalid, "vector", (math.inf, 0.0))
    index = ApproximateIndex([
        candidate("zero", [feature("rhythm", (0.0, 0.0))]),
        candidate("invalid", [invalid]),
        candidate("low", [feature("rhythm", (1.0, 0.0), state="low_confidence")]),
        candidate("valid", [feature("rhythm", (0.0, 1.0))]),
    ])
    assert index.max_k == 1
    assert index.search(analysis([feature("rhythm", (0.0, 1.0))]), SearchOptions(aspects=("rhythm",)), 40) == {"valid"}
    assert index.search(analysis([feature("rhythm", (0.0, 0.0))]), SearchOptions(aspects=("rhythm",)), 1) == set()
    assert ApproximateIndex([]).max_k == 0


def test_permissions_lyrics_and_compatibility():
    lyrics_allowed = Permissions(catalogue_storage=True, catalogue_analysis=True, recommendation_visibility=True, lyrics_analysis=True)
    index = ApproximateIndex([
        candidate("denied", [feature("rhythm", (1.0, 0.0))], Permissions()),
        candidate("no_lyrics", [feature("lyrics", (1.0, 0.0))]),
        candidate("yes_lyrics", [feature("lyrics", (1.0, 0.0))], lyrics_allowed),
        candidate("wrong_analysis", [feature("rhythm", (1.0, 0.0))], version="a2"),
        candidate("wrong_feature", [feature("rhythm", (1.0, 0.0), version="f2")]),
        candidate("wrong_dimension", [feature("rhythm", (1.0, 0.0, 0.0))]),
        candidate("right", [feature("rhythm", (1.0, 0.0))]),
    ])
    reference = analysis([feature("rhythm", (1.0, 0.0)), feature("lyrics", (1.0, 0.0))])
    assert index.search(reference, SearchOptions(aspects=("rhythm", "lyrics")), 40) == {"right", "yes_lyrics"}
    assert index.search(reference, SearchOptions(aspects=("rhythm",)), 0) == set()
