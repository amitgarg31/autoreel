from __future__ import annotations

import copy

import pytest
from pydantic import ValidationError

from autoreel.schemas.reel_spec import Flow, ReelSpec


def _with(data: dict, mutate) -> dict:
    changed = copy.deepcopy(data)
    mutate(changed)
    return changed


def test_fixture_is_valid(idempotency_spec: ReelSpec) -> None:
    assert idempotency_spec.topic_id == "idempotency-keys"
    assert len(idempotency_spec.slides) == 7


def test_flow_edges_round_trip_with_from_and_to(idempotency_spec: ReelSpec) -> None:
    dumped = idempotency_spec.model_dump(mode="json")
    edge = dumped["slides"][1]["steps"][0]["elements"][1]["edges"][0]
    assert edge == {"from": "client", "to": "server", "label": None}
    assert ReelSpec.model_validate(dumped) == idempotency_spec


def test_cue_must_be_in_the_narration(idempotency_spec_data: dict) -> None:
    def set_cue(d: dict) -> None:
        d["slides"][0]["steps"][1]["cue"] = "refund issued"

    with pytest.raises(ValidationError, match="does not appear in the narration"):
        ReelSpec.model_validate(_with(idempotency_spec_data, set_cue))


def test_cue_matching_ignores_case_and_punctuation(idempotency_spec_data: dict) -> None:
    def set_cue(d: dict) -> None:
        d["slides"][0]["steps"][1]["cue"] = "Charged TWICE?!"

    ReelSpec.model_validate(_with(idempotency_spec_data, set_cue))


def test_at_most_five_hashtags(idempotency_spec_data: dict) -> None:
    def add_tag(d: dict) -> None:
        d["caption"]["hashtags"].append("#sixth")

    with pytest.raises(ValidationError):
        ReelSpec.model_validate(_with(idempotency_spec_data, add_tag))


def test_hashtags_get_a_hash_prefix(idempotency_spec_data: dict) -> None:
    def strip_hash(d: dict) -> None:
        d["caption"]["hashtags"] = ["backend", "#api"]

    spec = ReelSpec.model_validate(_with(idempotency_spec_data, strip_hash))
    assert spec.caption.hashtags == ["#backend", "#api"]
    assert spec.caption.render().endswith("\n\n#backend #api")


def test_code_wider_than_the_screen_is_rejected(idempotency_spec_data: dict) -> None:
    def widen(d: dict) -> None:
        d["slides"][4]["steps"][1]["elements"][0]["code"] = "x = " + "1" * 60

    with pytest.raises(ValidationError, match="columns"):
        ReelSpec.model_validate(_with(idempotency_spec_data, widen))


def test_flow_edges_must_join_neighbours() -> None:
    nodes = [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}, {"id": "c", "label": "C"}]
    with pytest.raises(ValidationError, match="adjacent"):
        Flow.model_validate({"type": "flow", "nodes": nodes, "edges": [{"from": "a", "to": "c"}]})


def test_unknown_element_type_is_rejected(idempotency_spec_data: dict) -> None:
    def add_video(d: dict) -> None:
        d["slides"][0]["steps"][0]["elements"].append({"type": "video", "url": "x"})

    with pytest.raises(ValidationError):
        ReelSpec.model_validate(_with(idempotency_spec_data, add_video))


def test_narration_word_limit(idempotency_spec_data: dict) -> None:
    def ramble(d: dict) -> None:
        d["slides"][0]["narration"] = "word " * 41

    with pytest.raises(ValidationError, match="words"):
        ReelSpec.model_validate(_with(idempotency_spec_data, ramble))


def test_delivery_tags_are_not_words() -> None:
    from autoreel.schemas.reel_spec import strip_tags, words

    assert words("[excited] You tapped [pause] Pay") == ["you", "tapped", "pay"]
    assert strip_tags("[excited] You  tapped [pause] Pay.") == "You tapped Pay."


def test_unknown_or_too_many_tags_are_rejected(idempotency_spec_data: dict) -> None:
    def tag(narration: str):
        def mutate(d: dict) -> None:
            d["slides"][0]["narration"] = narration

        return mutate

    with pytest.raises(ValidationError, match="unknown delivery tags"):
        ReelSpec.model_validate(
            _with(idempotency_spec_data, tag("[shouting] Charged twice? tapped again"))
        )
    with pytest.raises(ValidationError, match="at most 2 delivery tags"):
        ReelSpec.model_validate(
            _with(
                idempotency_spec_data,
                tag("[excited] a [pause] b [curious] charged twice tapped again"),
            )
        )
    ReelSpec.model_validate(
        _with(idempotency_spec_data, tag("[excited] You tapped again. [pause] Charged twice?"))
    )
