"""History is private editorial context, never evidence or pilot authority."""

from girlframe.ai.mission_direction import (
    CharacterHook,
    HookContext,
    MissionIdea,
    editorial_memory,
    pattern,
)


def hook(ref, names):
    return HookContext(
        hook=CharacterHook(
            source=ref,
            intro="line-1",
            kind="history",
            trigger="T",
            opportunity="O",
            payoff="P",
            boundary="B",
        ),
        cast=names,
        source_text="Private source prose",
        last_suggested=False,
    )


def test_recency_and_spotlight_follow_the_pilot_across_hooks():
    hooks = (
        hook("story-1", ("MICA",)),
        hook("story-2", ("TERN",)),
        hook("handler-2", ("TERN", "Anwen")),
        hook("bond-1", ("TERN", "MICA")),
    )
    history = [["story-2", "handler-2"], ["bond-1"], ["handler-2"], [], ["story-1"]]
    m = editorial_memory(hooks, history, [])
    assert m.suggestions_by_pilot == {"TERN": 3, "MICA": 1}
    assert m.consider_first == ("MICA",)
    assert "Private source" not in m.model_dump_json()
    assert editorial_memory(hooks[:1], history, []).suggestions_by_pilot == {"MICA": 0}
    assert editorial_memory((), history, []).consider_first == ()


def test_repeated_dilemmas_across_different_jobs():
    job = MissionIdea(
        structure="Rescue",
        intensity=7,
        foundation_priority="Save the dock",
        opposition="Directed Sentinel",
        hard_choice="Disobey orders or expose Rebels",
        reward="Keep an extra tug",
    )
    a = pattern(job)
    b = pattern(job.model_copy(update={"structure": "Defence"}))
    assert a.structure != b.structure and a.motifs == b.motifs
    assert {"sentinel", "rebel", "obedience", "secrecy"} <= set(a.motifs)
    m = editorial_memory((), [], [a, b, a, b])
    assert len(m.recent_proposals) == 3
    assert "tug" not in m.model_dump_json()
