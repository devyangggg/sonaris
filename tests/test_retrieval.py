import pytest

from sonaris.domain import Analysis, AspectFeature, Candidate, Permissions, SearchOptions
from sonaris.retrieval import rank


RIGHTS = Permissions(catalogue_storage=True, catalogue_analysis=True, recommendation_visibility=True, lyrics_analysis=True)


def feature(aspect, vector=(1.0, 0.0), state="ready", version="v1", descriptors=None):
    return AspectFeature(aspect, state, vector, descriptors or {}, version)


def analysis(hash_, **features):
    return Analysis(hash_, 100.0, "v1", features)


def candidate(id_, features=None, hash_=None, rights=RIGHTS, version="v1"):
    return Candidate(id_, hash_ or id_, id_, "artist", Analysis(hash_ or id_, 100.0, version, features or {}), rights)


def options(*aspects, weights=None, filters=None):
    return SearchOptions(aspects=aspects, weights=weights, filters=filters)


def test_empty_one_five_and_six_plus():
    ref = analysis("ref", rhythm=feature("rhythm"))
    opts = options("rhythm")
    for count in (0, 1, 5, 7):
        hits = rank(ref, [candidate(str(i), {"rhythm": feature("rhythm")}) for i in range(count)], opts)
        assert len(hits) == min(count, 5)
        assert [h.rank for h in hits] == list(range(1, len(hits) + 1))
        assert [h.track_id for h in hits] == [str(i) for i in range(min(count, 5))]


def test_weighted_mean_coverage_missing_and_weights_change_order():
    ref = analysis("ref", rhythm=feature("rhythm"), vocals=feature("vocals"), lyrics=feature("lyrics", None, "missing_input"))
    candidates = [candidate("a", {"rhythm": feature("rhythm"), "vocals": feature("vocals", (-1., 0.))}), candidate("b", {"rhythm": feature("rhythm", (-1., 0.)), "vocals": feature("vocals")}), candidate("c", {"rhythm": feature("rhythm", (0., 1.))})]
    first = rank(ref, candidates, options("rhythm", "vocals", "lyrics", weights={"rhythm": 3, "vocals": 1, "lyrics": 20}))
    assert [x.track_id for x in first] == ["a", "c", "b"]
    assert first[0].score == pytest.approx(.75)
    assert first[1].score == pytest.approx(.5)
    assert first[1].coverage == pytest.approx(.75)
    assert first[1].aspects == {"rhythm": .5}
    second = rank(ref, candidates, options("rhythm", "vocals", weights={"rhythm": 1, "vocals": 3}))
    assert second[0].track_id == "b"


def test_balanced_candidate_is_not_prefiltered():
    ref = analysis("ref", rhythm=feature("rhythm"), vocals=feature("vocals"))
    candidates = [candidate(f"r{i}", {"rhythm": feature("rhythm"), "vocals": feature("vocals", (-1., 0.))}) for i in range(6)]
    candidates += [candidate(f"v{i}", {"rhythm": feature("rhythm", (-1., 0.)), "vocals": feature("vocals")}) for i in range(6)]
    candidates.append(candidate("balanced", {"rhythm": feature("rhythm", (.5, .866025403784)), "vocals": feature("vocals", (.5, .866025403784))}))
    assert rank(ref, candidates, options("rhythm", "vocals"))[0].track_id == "balanced"


def test_no_comparable_and_incompatible_versions_dimensions():
    ref = analysis("ref", rhythm=feature("rhythm"))
    cs = [candidate("missing"), candidate("absent", {"rhythm": feature("rhythm", None, "missing_input")}), candidate("dimension", {"rhythm": feature("rhythm", (1.,))}), candidate("version", {"rhythm": feature("rhythm", version="v2")}), candidate("analysis-version", {"rhythm": feature("rhythm")}, version="v2"), candidate("zero", {"rhythm": feature("rhythm", (0., 0.))})]
    assert rank(ref, cs, options("rhythm")) == []
    with pytest.raises(ValueError, match="Reference"):
        rank(analysis("ref", rhythm=feature("rhythm", None, "missing_input")), cs, options("rhythm"))
    with pytest.raises(ValueError, match="Reference"):
        rank(ref, cs, options("rhythm", "vocals", weights={"rhythm": 0, "vocals": 1}))


def test_ties_duplicates_self_and_rights():
    ref = analysis("ref", rhythm=feature("rhythm"))
    f = {"rhythm": feature("rhythm")}
    cs = [candidate("z", f, "dup"), candidate("a", f, "dup"), candidate("b", f), candidate("self", f, "ref"), candidate("id", f), candidate("unauthorized", f, rights=Permissions())]
    hits = rank(ref, cs, options("rhythm"), exclude_track_id="id", exclude_sha256="b")
    assert [h.track_id for h in hits] == ["a"]


def test_filters_and_missing_metadata():
    ref = analysis("ref", rhythm=feature("rhythm"))
    cs = [candidate("a", {"rhythm": feature("rhythm", descriptors={"tempo_bpm": 110}), "vocals": feature("vocals", None, "missing_input", descriptors={"presence": "absent"})}), candidate("b", {"rhythm": feature("rhythm")})]
    assert [h.track_id for h in rank(ref, cs, options("rhythm", filters={"tempo_min": 100, "tempo_max": 120, "instrumental_only": True}))] == ["a"]
    with pytest.raises(ValueError, match="Unknown"):
        rank(ref, cs, options("rhythm", filters={"genre": "jazz"}))


def test_lyrics_permission_is_independent():
    ref = analysis("ref", rhythm=feature("rhythm"), lyrics=feature("lyrics"))
    rights = Permissions(catalogue_storage=True, catalogue_analysis=True, recommendation_visibility=True)
    hit = rank(ref, [candidate("a", {"rhythm": feature("rhythm"), "lyrics": feature("lyrics")}, rights=rights)], options("rhythm", "lyrics"))[0]
    assert hit.aspects == {"rhythm": 1.0}
    assert hit.coverage == .5
