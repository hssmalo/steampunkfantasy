"""One simulated run, on synthetic Damage tables, against a scripted die."""

from collections.abc import Mapping
from dataclasses import replace
from typing import Literal, cast

import pytest

from spf.schemas.type_aliases import DamageTable, DamageTableName
from spf.sim.dice import Dice
from spf.sim.effects import PlaceToken, Vocabulary
from spf.sim.engine import FixedPolicy, RunResult, UnitState, run_once
from spf.sim.scenario import Healer, Hit, Scenario, Start
from spf.sim.tables import compile_table
from tests.sim.conftest import ScriptedRoller

VOCABULARY = Vocabulary(
    tokens={
        "dazed": "dazed",
        "shaken": "shaken",
        "crippled crew": "crippled_crew",
        "bleed": "bleed",
        "poison": "poison",
        "fire": "fire",
        "acid": "acid",
        "minor acid": "minor_acid",
    }
)
"""Token names the synthetic tables use. The Continuing Damage ids are real."""

LADDER = ["1-3: +1 to future damage", "4-5: Kill 1 model", "6+: Unit destroyed"]
"""A small Regular table: a nudge, a kill, and destruction at the top."""


def _scenario(  # noqa: PLR0913
    tables: Mapping[DamageTableName, list[str]] | None = None,
    *,
    models: int = 3,
    hits: list[str] | None = None,
    tokens: list[PlaceToken] | None = None,
    future: int = 0,
    notes: list[str] | None = None,
    resistance: Mapping[str, str] | None = None,
    endurance: int = 0,
    incoming: list[str] | None = None,
    incoming_rounds: int | None = None,
    max_rounds: int = 20,
    healers: list[Healer] | None = None,
    critical: frozenset[str] = frozenset(),
) -> Scenario:
    tables = tables or {"Regular": LADDER}
    scenario = Scenario(
        unit="Squad",
        models=models,
        tables={
            name: compile_table(
                name,
                DamageTable.model_validate(
                    {"rows": rows, "notes": (notes or []) if name == "Regular" else []}
                ),
                vocabulary=VOCABULARY,
            )
            for name, rows in tables.items()
        },
        start=Start(
            hits=[_hit(hit) for hit in hits or []],
            tokens=tokens or [],
            future=future,
        ),
        incoming=[_hit(hit) for hit in incoming or []],
        resistance={
            kind: [Dice.parse(dice)] for kind, dice in (resistance or {}).items()
        },
        endurance=endurance,
        healers=healers or [],
        critical=critical,
        max_rounds=max_rounds,
    )
    if incoming_rounds is None:
        return scenario
    return replace(scenario, incoming_rounds=incoming_rounds)


def _hit(spelled: str) -> Hit:
    """Spell a hit `d6` for the Regular table or `table:d6` for another."""
    table, _, dice = spelled.rpartition(":")
    return Hit(
        dice=Dice.parse(dice),
        table=cast("DamageTableName", table.capitalize() or "Regular"),
    )


def _run(scenario: Scenario, rolls: list[tuple[int, int]]) -> RunResult:
    roller = ScriptedRoller(rolls)
    result = run_once(scenario, roller)
    assert roller.exhausted, "the run used fewer rolls than scripted"
    return result


def test_a_starting_hit_applies_its_row() -> None:
    result = _run(_scenario(hits=["d6"]), [(6, 4)])
    assert (result.destroyed, result.models_lost, result.rounds) == (False, 1, 0)
    assert result.ended_by == "no continuing damage"


def test_future_damage_adds_to_the_regular_roll() -> None:
    result = _run(_scenario(hits=["d6"], future=2), [(6, 4)])
    assert result.destroyed


def test_future_damage_is_placed_by_a_row() -> None:
    result = _run(_scenario(hits=["d6", "d6"]), [(6, 1), (6, 2)])
    assert result.snapshots[-1].future == 2
    assert result.models_lost == 0


def test_killing_the_last_model_destroys_the_unit() -> None:
    result = _run(_scenario(models=1, hits=["d6"]), [(6, 5)])
    assert (result.destroyed, result.models_lost) == (True, 1)
    assert result.ended_by == "destroyed"


def test_a_destroyed_unit_stops_resolving() -> None:
    result = _run(_scenario(hits=["d6", "d6"]), [(6, 6), (6, 1)])
    assert result.destroyed
    assert result.models_lost == 3


def test_damage_on_another_table_ignores_future_damage() -> None:
    tables: dict[DamageTableName, list[str]] = {
        "Regular": ["1+: d6 psychic damage"],
        "Psychic": ["1-4: Dazed", "5+: Kill 1 model"],
    }
    result = _run(_scenario(tables, hits=["d6"], future=5), [(6, 1), (6, 4)])
    assert result.models_lost == 0
    assert result.snapshots[-1].tokens["dazed"] == 1
    assert result.table_rolls == {"Regular": 1, "Psychic": 1}


def test_a_missing_table_has_no_effect_but_is_counted() -> None:
    tables: dict[DamageTableName, list[str]] = {"Regular": ["1+: d6 critical damage"]}
    result = _run(_scenario(tables, hits=["d6"]), [(6, 1), (6, 6)])
    assert result.missing_tables == {"Critical": 1}


def test_shaken_is_placed_twice_the_first_time() -> None:
    tables: dict[DamageTableName, list[str]] = {"Regular": ["1+: Shaken"]}
    once = _run(_scenario(tables, hits=["d6"]), [(6, 1)])
    twice = _run(_scenario(tables, hits=["d6", "d6"]), [(6, 1), (6, 1)])
    assert once.snapshots[0].tokens["shaken"] == 2
    assert twice.snapshots[0].tokens["shaken"] == 3


def test_crippled_crew_and_shaken_turn_psychic_into_crew_damage() -> None:
    tables: dict[DamageTableName, list[str]] = {
        "Regular": ["1+: d6 psychic damage"],
        "Psychic": ["1+: Dazed"],
        "Crew": ["1-5: +1 to future crew damage", "6+: Unit destroyed"],
    }
    tokens = [PlaceToken(name="crippled_crew"), PlaceToken(name="shaken")]
    result = _run(_scenario(tables, hits=["d6"], tokens=tokens), [(6, 1), (6, 6)])
    assert result.table_rolls == {"Regular": 1, "Crew": 1}
    assert result.destroyed


def test_unparsed_and_spillover_are_counted() -> None:
    tables: dict[DamageTableName, list[str]] = {
        "Regular": ["1+: Rotate unit, d4 damage to all transported units"]
    }
    result = _run(_scenario(tables, hits=["d6", "d6"]), [(6, 1), (6, 2)])
    assert result.unparsed == {("Regular", "1+", "Rotate unit"): 2}
    assert result.spillover == {"d4 damage to all transported units": 2}


def _bleed(strength: int) -> PlaceToken:
    return PlaceToken(name="bleed", strength=strength)


@pytest.mark.parametrize("roll", [1, 2])
def test_bleed_ends_at_a_one_or_two(roll: int) -> None:
    result = _run(_scenario(tokens=[_bleed(4)]), [(4, roll)])
    assert (result.rounds, result.ended_by) == (1, "no continuing damage")
    assert result.snapshots[0].tokens["bleed[4]"] == 1
    assert result.snapshots[1].tokens["bleed[4]"] == 0
    assert result.snapshots[1].future == 0


def test_bleed_rolls_on_the_regular_table_with_future_damage() -> None:
    result = _run(_scenario(tokens=[_bleed(6)], future=1), [(6, 3)])
    assert (result.rounds, result.models_lost) == (1, 1)


def test_bleed_that_kills_a_model_is_removed() -> None:
    result = _run(_scenario(tokens=[_bleed(4)]), [(4, 4)])
    assert (result.rounds, result.models_lost) == (1, 1)
    assert result.snapshots[-1].tokens["bleed[4]"] == 0


def test_each_bleed_rolls_on_its_own() -> None:
    result = _run(_scenario(tokens=[_bleed(4), _bleed(8)]), [(4, 1), (8, 1)])
    assert result.rounds == 1


def test_bleeds_are_counted_by_strength() -> None:
    scenario = _scenario(tokens=[_bleed(4), _bleed(6), _bleed(6)], max_rounds=1)
    result = _run(scenario, [(4, 1), (6, 1), (6, 1)])
    assert result.snapshots[0].tokens == {"bleed[4]": 1, "bleed[6]": 2}


def test_a_run_stops_at_the_round_cap() -> None:
    tables: dict[DamageTableName, list[str]] = {"Regular": ["1+: Dazed"]}
    scenario = _scenario(tables, tokens=[_bleed(4)], max_rounds=3)
    result = _run(scenario, [(4, 3)] * 3)
    assert (result.rounds, result.ended_by) == (3, "max rounds")
    assert result.snapshots[-1].tokens["dazed"] == 3


def _poison(strength: int) -> PlaceToken:
    return PlaceToken(name="poison", strength=strength)


def test_poison_downgrades_when_it_does_not_kill() -> None:
    result = _run(_scenario(tokens=[_poison(6)]), [(6, 2), (4, 2)])
    assert (result.rounds, result.ended_by) == (2, "no continuing damage")
    assert [snapshot.future for snapshot in result.snapshots] == [0, 1, 2]
    assert [dict(snapshot.tokens) for snapshot in result.snapshots] == [
        {"poison[6]": 1},
        {"poison[4]": 1},
        {},
    ]


def test_poison_that_kills_a_model_is_removed() -> None:
    result = _run(_scenario(tokens=[_poison(8)]), [(8, 5)])
    assert (result.rounds, result.models_lost) == (1, 1)
    assert result.snapshots[-1].tokens["poison[8]"] == 0


FIRE = PlaceToken(name="fire")


@pytest.mark.parametrize("roll", [1, 2])
def test_fire_goes_out_at_a_one_or_two(roll: int) -> None:
    result = _run(_scenario(tokens=[FIRE]), [(6, roll)])
    assert (result.rounds, result.snapshots[-1].tokens["fire"]) == (1, 0)


def test_fire_burns_on_the_regular_table_and_keeps_burning() -> None:
    tables: dict[DamageTableName, list[str]] = {"Regular": ["1+: +1 to future damage"]}
    scenario = _scenario(tables, tokens=[FIRE], max_rounds=2)
    result = _run(scenario, [(6, 3), (6, 3)])
    assert result.ended_by == "max rounds"
    assert [snapshot.future for snapshot in result.snapshots] == [0, 1, 2]
    assert result.snapshots[-1].tokens["fire"] == 1


def test_fire_accumulates_and_every_token_rolls() -> None:
    tables: dict[DamageTableName, list[str]] = {
        "Regular": ["1-5: Fire", "6+: Kill 1 model"]
    }
    scenario = _scenario(tables, hits=["d6", "d6"], max_rounds=1)
    result = _run(scenario, [(6, 1), (6, 1), (6, 6), (6, 1)])
    assert result.snapshots[0].tokens["fire"] == 2
    assert result.snapshots[1].tokens["fire"] == 1
    assert result.models_lost == 1


MINOR_ACID = PlaceToken(name="minor_acid")
ACID = PlaceToken(name="acid")


def test_minor_acid_adds_future_damage_until_it_fails() -> None:
    result = _run(_scenario(tokens=[MINOR_ACID]), [(6, 3), (6, 2)])
    assert (result.rounds, result.ended_by) == (2, "no continuing damage")
    assert result.snapshots[-1].future == 1


def test_acid_at_one_downgrades_to_minor_acid_that_rolls_the_same_round() -> None:
    result = _run(_scenario(tokens=[ACID]), [(8, 1), (6, 1)])
    assert result.rounds == 1
    tokens = result.snapshots[1].tokens
    assert (tokens["acid"], tokens["minor_acid"]) == (0, 0)


def test_acid_adds_future_damage_and_stays() -> None:
    result = _run(_scenario(tokens=[ACID], max_rounds=1), [(8, 2)])
    assert result.ended_by == "max rounds"
    assert result.snapshots[-1].future == 1
    assert result.snapshots[-1].tokens["acid"] == 1


def test_acid_spills_onto_the_hex_and_places_terror() -> None:
    result = _run(_scenario(tokens=[ACID], max_rounds=1), [(8, 6), (6, 3)])
    assert result.snapshots[-1].tokens["terror"] == 1
    assert sum(result.spillover.values()) == 2


def test_acid_at_four_gives_the_unit_in_the_hex_minor_acid_too() -> None:
    result = _run(_scenario(tokens=[ACID], max_rounds=1), [(8, 4), (6, 3)])
    assert result.snapshots[-1].tokens["minor_acid"] == 1
    assert result.snapshots[-1].future == 2


def test_terror_spills_onto_friendly_units_each_round() -> None:
    scenario = _scenario(tokens=[ACID, PlaceToken(name="terror")], max_rounds=1)
    result = _run(scenario, [(8, 2)])
    assert sum(result.spillover.values()) == 1


def test_acid_at_seven_sets_the_unit_on_fire() -> None:
    result = _run(_scenario(tokens=[ACID], max_rounds=1), [(8, 7), (6, 3), (6, 1)])
    assert result.snapshots[-1].tokens["terror"] == 1


def test_acid_at_eight_rolls_three_more_times() -> None:
    scenario = _scenario(tokens=[ACID], max_rounds=1)
    result = _run(scenario, [(8, 8), (8, 2), (8, 2), (8, 2)])
    assert result.snapshots[-1].future == 3


def test_amplify_bleeding_steps_every_bleed_up_to_twelve() -> None:
    tables: dict[DamageTableName, list[str]] = {"Regular": ["1+: Amplify all bleeding"]}
    scenario = _scenario(tables, hits=["d6"], tokens=[_bleed(4), _bleed(12)])
    result = _run(scenario, [(6, 1), (6, 1), (12, 1)])
    assert result.rounds == 1


def test_amplify_if_caused_by_bleeding_ignores_other_hits() -> None:
    tables: dict[DamageTableName, list[str]] = {
        "Regular": ["1-2: Dazed", "3+: if caused by bleeding, amplify bleeding"]
    }
    scenario = _scenario(tables, hits=["d6"], tokens=[_bleed(4)])
    result = _run(scenario, [(6, 3), (4, 3), (6, 1)])
    assert result.rounds == 2


def test_roll_again_rerolls_the_same_dice() -> None:
    tables: dict[DamageTableName, list[str]] = {
        "Regular": ["1: Dazed", "2: Roll two times on this table"]
    }
    result = _run(_scenario(tables, hits=["d6"]), [(6, 2), (6, 1), (6, 1)])
    assert result.snapshots[0].tokens["dazed"] == 2


def test_attrition_lands_incoming_hits_every_round() -> None:
    scenario = _scenario(incoming=["d6"], max_rounds=2)
    result = _run(scenario, [(6, 1), (6, 1)])
    assert (result.rounds, result.ended_by) == (2, "max rounds")
    assert [snapshot.future for snapshot in result.snapshots] == [0, 1, 2]


def test_incoming_hits_stop_after_their_rounds() -> None:
    tables: dict[DamageTableName, list[str]] = {"Regular": ["1+: +1 to future damage"]}
    scenario = _scenario(tables, incoming=["d6"], incoming_rounds=2, max_rounds=5)
    result = _run(scenario, [(6, 1), (6, 1)])
    assert result.table_rolls["Regular"] == 2
    assert (result.rounds, result.ended_by) == (2, "no continuing damage")


def test_continuing_damage_outlasts_the_incoming_rounds() -> None:
    tables: dict[DamageTableName, list[str]] = {
        "Regular": ["1-2: Bleed[4]", "3+: Dazed"]
    }
    scenario = _scenario(tables, incoming=["d6"], incoming_rounds=1)
    # Round 1: the hit places a Bleed. Rounds 2 and 3 roll only for the Bleed.
    result = _run(scenario, [(6, 1), (4, 3), (4, 4), (4, 1)])
    assert result.table_rolls["Regular"] == 3
    assert (result.rounds, result.ended_by) == (3, "no continuing damage")


def test_incoming_hits_land_for_five_rounds_by_default() -> None:
    tables: dict[DamageTableName, list[str]] = {"Regular": ["1+: Dazed"]}
    scenario = _scenario(tables, incoming=["d6"], max_rounds=10)
    result = _run(scenario, [(6, 1)] * 5)
    assert (result.rounds, result.ended_by) == (5, "no continuing damage")


def test_the_round_cap_cuts_the_incoming_rounds_short() -> None:
    tables: dict[DamageTableName, list[str]] = {"Regular": ["1+: Dazed"]}
    scenario = _scenario(tables, incoming=["d6"], incoming_rounds=8, max_rounds=3)
    result = _run(scenario, [(6, 1)] * 3)
    assert (result.rounds, result.ended_by) == (3, "max rounds")


def test_incoming_hits_land_before_the_agony_phases() -> None:
    tables: dict[DamageTableName, list[str]] = {
        "Regular": ["1-3: Bleed[4]", *LADDER[1:]]
    }
    scenario = _scenario(tables, models=1, incoming=["d6"])
    result = _run(scenario, [(6, 1), (4, 4)])
    assert (result.rounds, result.ended_by) == (1, "destroyed")


HALVING = "If one model is killed remove half of the +1 future damage tokens"


def test_a_kill_halves_future_damage_rounding_down() -> None:
    scenario = _scenario(hits=["d6"], future=3, notes=[HALVING])
    result = _run(scenario, [(6, 1)])
    assert (result.models_lost, result.snapshots[0].future) == (1, 1)


def test_without_the_note_future_damage_stays() -> None:
    result = _run(_scenario(hits=["d6"], future=3), [(6, 1)])
    assert result.snapshots[0].future == 3


@pytest.mark.parametrize(("strength", "key"), [(4, "bleed[4]"), (6, "bleed[6]")])
def test_bleed_placing_a_bleed_no_larger_changes_nothing(
    strength: int, key: str
) -> None:
    tables: dict[DamageTableName, list[str]] = {"Regular": ["1+: Bleed[4]"]}
    scenario = _scenario(tables, tokens=[_bleed(strength)], max_rounds=1)
    result = _run(scenario, [(strength, 3)])
    assert result.snapshots[1].tokens == {key: 1}


RAISE_NOTE = (
    "Bleed does not cause more {Bleed:token.bleed}. If a Bleed[N] would cause a"
    " Bleed[M] and M is higher than N, it is raised to Bleed[M] instead."
)


@pytest.mark.parametrize(
    "notes",
    [
        [],
        ["Bleed does not cause more Bleed"],
        ["Bleed does not cause more {Bleed[4]:token.bleed}"],
        [RAISE_NOTE],
    ],
)
def test_bleed_placing_a_larger_bleed_raises_the_rolling_bleed(
    notes: list[str],
) -> None:
    tables: dict[DamageTableName, list[str]] = {"Regular": ["1+: Bleed[8]"]}
    scenario = _scenario(tables, tokens=[_bleed(4)], notes=notes, max_rounds=2)
    result = _run(scenario, [(4, 3), (8, 1)])
    assert result.snapshots[1].tokens == {"bleed[8]": 1}


KILL_AND_RAISE: dict[DamageTableName, list[str]] = {
    "Regular": ["1+: Kill 1 model, Bleed[8]"]
}


def test_a_kill_removes_the_bleed_even_when_it_was_raised() -> None:
    scenario = _scenario(KILL_AND_RAISE, tokens=[_bleed(4)], max_rounds=1)
    result = _run(scenario, [(4, 3)])
    assert result.models_lost == 1
    assert result.snapshots[1].tokens == {}


def test_a_bleed_saved_by_endurance_is_bleed_four_even_when_it_was_raised() -> None:
    scenario = _scenario(KILL_AND_RAISE, tokens=[_bleed(4)], endurance=1, max_rounds=1)
    result = _run(scenario, [(4, 3)])
    assert result.models_lost == 0
    assert result.snapshots[1].tokens == {"bleed[4]": 1}


@pytest.mark.parametrize(("strength", "key"), [(4, "bleed[8]"), (8, "bleed[10]")])
def test_amplify_comes_after_a_raise_in_the_same_row(strength: int, key: str) -> None:
    tables: dict[DamageTableName, list[str]] = {
        "Regular": ["1+: Bleed[6], Amplify all bleeding"]
    }
    scenario = _scenario(tables, tokens=[_bleed(strength)], max_rounds=1)
    result = _run(scenario, [(strength, 3)])
    assert result.snapshots[1].tokens == {key: 1}


def test_bleed_from_hits_stacks() -> None:
    tables: dict[DamageTableName, list[str]] = {"Regular": ["1+: Bleed[4]"]}
    scenario = _scenario(tables, hits=["d6", "d6"], max_rounds=0)
    result = _run(scenario, [(6, 1), (6, 1)])
    assert result.snapshots[0].tokens == {"bleed[4]": 2}


def test_a_raise_leaves_other_bleeds_alone() -> None:
    tables: dict[DamageTableName, list[str]] = {"Regular": ["3: Bleed[8]", "4+: Dazed"]}
    scenario = _scenario(tables, tokens=[_bleed(4), _bleed(4)], max_rounds=1)
    result = _run(scenario, [(4, 3), (4, 4)])
    assert result.snapshots[1].tokens == {"bleed[8]": 1, "bleed[4]": 1, "dazed": 1}


def test_an_immune_unit_never_takes_the_token() -> None:
    tables: dict[DamageTableName, list[str]] = {"Regular": ["1+: Poison[6]"]}
    scenario = _scenario(tables, hits=["d6"], notes=["Immune to Poison"])
    result = _run(scenario, [(6, 1)])
    assert result.snapshots[0].tokens == {}


def test_an_unparsed_note_is_reported_each_time_its_table_rolls() -> None:
    note = "Count the alive models first"
    result = _run(_scenario(hits=["d6", "d6"], notes=[note]), [(6, 1), (6, 1)])
    assert result.unparsed == {("Regular", "note", note): 2}


def test_endurance_turns_a_kill_into_bleed() -> None:
    scenario = _scenario(hits=["d6"], future=3, notes=[HALVING], endurance=1)
    result = _run(scenario, [(6, 1), (4, 1)])
    assert result.models_lost == 0
    first = result.snapshots[0]
    assert (first.future, first.tokens["bleed[4]"], first.tokens["endurance"]) == (
        3,
        1,
        0,
    )


def test_endurance_runs_out() -> None:
    scenario = _scenario(hits=["d6", "d6"], endurance=1)
    result = _run(scenario, [(6, 4), (6, 4), (4, 1)])
    assert result.models_lost == 1


def test_a_bleed_saved_by_endurance_continues_as_bleed_four() -> None:
    scenario = _scenario(tokens=[_bleed(8)], endurance=1)
    result = _run(scenario, [(8, 5), (4, 1)])
    assert (result.models_lost, result.rounds) == (0, 2)


class _NeverSpend(FixedPolicy):
    def spend_endurance(self, state: UnitState) -> bool:  # noqa: ARG002
        return False


def test_the_player_policy_decides_whether_to_spend_endurance() -> None:
    scenario = _scenario(hits=["d6"], endurance=1)
    result = run_once(scenario, ScriptedRoller([(6, 4)]), policy=_NeverSpend())
    assert result.models_lost == 1


def test_regular_resistance_reduces_a_hit() -> None:
    scenario = _scenario(hits=["d6"], resistance={"regular": "2"})
    assert _run(scenario, [(6, 5)]).models_lost == 0


def test_a_resistance_may_be_a_die() -> None:
    scenario = _scenario(hits=["d6"], resistance={"regular": "d4"})
    assert _run(scenario, [(6, 6), (4, 2)]).models_lost == 1


def test_continuing_damage_ignores_regular_resistance() -> None:
    scenario = _scenario(tokens=[_bleed(4)], resistance={"regular": "2"})
    assert _run(scenario, [(4, 4)]).models_lost == 1


def test_fire_resistance_helps_put_fire_out() -> None:
    scenario = _scenario(tokens=[FIRE], resistance={"fire": "1"})
    assert _run(scenario, [(6, 3)]).snapshots[-1].tokens["fire"] == 0


def test_poison_resistance_reduces_poison_damage() -> None:
    scenario = _scenario(tokens=[_poison(6)], resistance={"poison": "2"})
    result = _run(scenario, [(6, 5), (4, 1)])
    assert (result.models_lost, result.snapshots[-1].future) == (0, 1)


def test_psychic_resistance_reduces_psychic_damage() -> None:
    tables: dict[DamageTableName, list[str]] = {
        "Regular": ["1+: d6 psychic damage"],
        "Psychic": ["1-3: Dazed", "4+: Kill 1 model"],
    }
    scenario = _scenario(tables, hits=["d6"], resistance={"psychic": "1"})
    assert _run(scenario, [(6, 1), (6, 4)]).models_lost == 0


def test_acid_resistance_reduces_acid_dice() -> None:
    scenario = _scenario(tokens=[ACID], resistance={"acid": "1"})
    result = _run(scenario, [(8, 2), (6, 3)])
    assert result.snapshots[-1].future == 0


def test_acid_resisted_below_one_has_no_effect() -> None:
    scenario = _scenario(tokens=[ACID], resistance={"acid": "2"}, max_rounds=1)
    result = _run(scenario, [(8, 2)])
    assert result.snapshots[-1].tokens["acid"] == 1
    assert result.snapshots[-1].future == 0


def test_a_run_stops_when_the_unit_is_destroyed() -> None:
    result = _run(_scenario(models=1, tokens=[_bleed(4)]), [(4, 4)])
    assert (result.rounds, result.ended_by, result.destroyed) == (1, "destroyed", True)


TEMPORARY = [
    "1-3: +1 to future damage",
    "4-5: Temporarily kill 1 model",
    "6+: Unit destroyed",
]
"""The ladder with a Temporary Kill in place of the kill."""


def test_a_temporary_kill_of_the_last_model_leaves_the_unit_standing() -> None:
    result = _run(_scenario({"Regular": TEMPORARY}, models=1, hits=["d6"]), [(6, 5)])
    assert (result.destroyed, result.models_lost) == (False, 1)
    assert result.snapshots[-1].models == 0


def test_a_kill_with_every_model_temporarily_killed_does_nothing() -> None:
    scenario = _scenario(
        {"Regular": TEMPORARY}, models=1, hits=["d6"], tokens=[_bleed(4)]
    )
    result = _run(scenario, [(6, 5), (4, 4), (4, 1)])
    assert (result.destroyed, result.models_lost, result.rounds) == (False, 1, 2)
    assert result.snapshots[1].tokens == {"bleed[4]": 1}


ALL_TEMPORARILY_KILLED = (
    "When all models are temporarily killed: replace kill 1 model with +1 to future"
    " damage and keep all remaining Bleed."
)


def test_with_every_model_temporarily_killed_the_note_replaces_the_kill() -> None:
    scenario = _scenario(
        {"Regular": TEMPORARY},
        models=1,
        hits=["d6"],
        tokens=[_bleed(4)],
        notes=[ALL_TEMPORARILY_KILLED],
    )
    result = _run(scenario, [(6, 5), (4, 4), (4, 1)])
    assert (result.destroyed, result.models_lost, result.rounds) == (False, 1, 2)
    assert (result.snapshots[1].future, result.snapshots[1].tokens) == (
        1,
        {"bleed[4]": 1},
    )


def test_the_replacement_waits_until_every_model_is_temporarily_killed() -> None:
    tables: dict[DamageTableName, list[str]] = {
        "Regular": ["1+: Temporarily kill 2 models"]
    }
    scenario = _scenario(tables, models=1, hits=["d6"], notes=[ALL_TEMPORARILY_KILLED])
    result = _run(scenario, [(6, 1)])
    assert (result.models_lost, result.snapshots[0].future) == (1, 1)


def test_a_replacement_stops_once_the_unit_is_destroyed() -> None:
    note = (
        "When all models are temporarily killed: replace kill 1 model with Unit"
        " destroyed, +1 to future damage"
    )
    scenario = _scenario(
        {"Regular": TEMPORARY}, models=1, hits=["d6", "d6"], notes=[note]
    )
    result = _run(scenario, [(6, 5), (6, 5)])
    assert (result.destroyed, result.snapshots[0].future) == (True, 0)


NUDGE = ["1-3: +1 to future damage", "4+: +1 to future damage, Bleed[4]"]
"""A table where Future Damage alone decides whether a Bleed is placed."""


def test_starting_hits_see_the_future_damage_the_phase_began_with() -> None:
    scenario = _scenario({"Regular": NUDGE}, hits=["d4-1"] * 4, max_rounds=0)
    result = _run(scenario, [(4, 4)] * 4)
    assert (result.snapshots[0].future, result.snapshots[0].tokens) == (4, {})


def test_a_rounds_incoming_hits_see_the_future_damage_the_round_began_with() -> None:
    scenario = _scenario({"Regular": NUDGE}, incoming=["d4-1"] * 4, max_rounds=1)
    result = _run(scenario, [(4, 4)] * 4)
    assert (result.snapshots[1].future, result.snapshots[1].tokens) == (4, {})


def test_a_roll_a_row_sets_off_sees_the_phases_future_damage() -> None:
    tables: dict[DamageTableName, list[str]] = {
        "Regular": [
            "1: Dazed",
            "2: +1 to future damage, roll one times on this table",
            "3+: Kill 1 model",
        ]
    }
    result = _run(_scenario(tables, hits=["d6"]), [(6, 2), (6, 1)])
    assert result.models_lost == 0
    assert (result.snapshots[0].future, result.snapshots[0].tokens) == (1, {"dazed": 1})


def test_future_crew_damage_is_fixed_for_the_phase() -> None:
    tables: dict[DamageTableName, list[str]] = {
        "Crew": ["1-3: +1 to future crew damage", "4+: Dazed"]
    }
    result = _run(_scenario(tables, hits=["crew:d4-1"] * 2), [(4, 4), (4, 4)])
    assert (result.snapshots[0].future_crew, result.snapshots[0].tokens) == (2, {})


def test_shaken_placed_in_a_phase_does_not_reroute_its_psychic_rolls() -> None:
    tables: dict[DamageTableName, list[str]] = {
        "Regular": ["1+: Shaken"],
        "Psychic": ["1+: Dazed"],
        "Crew": ["1+: Unit destroyed"],
    }
    scenario = _scenario(
        tables, hits=["d6", "psychic:d6"], tokens=[PlaceToken(name="crippled_crew")]
    )
    result = _run(scenario, [(6, 1), (6, 1)])
    assert result.table_rolls == {"Regular": 1, "Psychic": 1}
    assert result.snapshots[0].tokens["dazed"] == 1


EDGE = ["1-3: +1 to future damage", "4+: Kill 1 model"]
"""A nudge just below a kill: one more Future Damage turns the one into the other."""


def test_fires_see_the_future_damage_the_phase_began_with() -> None:
    scenario = _scenario({"Regular": EDGE}, tokens=[FIRE, FIRE], max_rounds=1)
    result = _run(scenario, [(6, 3), (6, 3)])
    assert (result.models_lost, result.snapshots[1].future) == (0, 2)


def test_poisons_see_the_future_damage_the_phase_began_with() -> None:
    scenario = _scenario(
        {"Regular": EDGE}, tokens=[_poison(6), _poison(6)], max_rounds=1
    )
    result = _run(scenario, [(6, 3), (6, 3)])
    assert (result.models_lost, result.snapshots[1].future) == (0, 2)
    assert result.snapshots[1].tokens == {"poison[4]": 2}


def test_bleeds_see_the_future_damage_the_phase_began_with() -> None:
    scenario = _scenario({"Regular": EDGE}, tokens=[_bleed(4), _bleed(4)], max_rounds=1)
    result = _run(scenario, [(4, 3), (4, 3)])
    assert (result.models_lost, result.snapshots[1].future) == (0, 2)
    assert result.snapshots[1].tokens == {"bleed[4]": 2}


def test_a_unit_destroyed_in_a_phase_takes_nothing_else_from_it() -> None:
    tables: dict[DamageTableName, list[str]] = {
        "Regular": ["1: Dazed", "2+: Unit destroyed"]
    }
    result = _run(_scenario(tables, hits=["d6", "d6"]), [(6, 1), (6, 2)])
    assert result.destroyed
    assert result.snapshots[0].tokens == {}


@pytest.mark.parametrize("kill_at", [0, 1, 2])
def test_a_kill_halves_future_damage_after_the_phases_additions(kill_at: int) -> None:
    rolls = [(6, 1), (6, 1)]
    rolls.insert(kill_at, (6, 2))
    scenario = _scenario(hits=["d6"] * 3, future=2, notes=[HALVING])
    result = _run(scenario, rolls)
    assert (result.models_lost, result.snapshots[0].future) == (1, 2)


def test_endurance_saves_the_first_kill_in_roll_order() -> None:
    scenario = _scenario(tokens=[_bleed(8), _bleed(6)], endurance=1, max_rounds=1)
    result = _run(scenario, [(8, 4), (6, 5)])
    assert result.models_lost == 1
    assert result.snapshots[1].tokens == {"bleed[4]": 1}


AMPLIFY_AT_THREE: dict[DamageTableName, list[str]] = {
    "Regular": ["3: Amplify all bleeding", "4+: Dazed"]
}


def test_a_bleed_that_stops_is_removed_before_another_amplifies() -> None:
    scenario = _scenario(AMPLIFY_AT_THREE, tokens=[_bleed(4), _bleed(4)], max_rounds=1)
    result = _run(scenario, [(4, 3), (4, 2)])
    assert result.snapshots[1].tokens == {"bleed[6]": 1}


def test_a_bleeds_amplify_leaves_the_other_bleed_dice_alone_this_round() -> None:
    scenario = _scenario(AMPLIFY_AT_THREE, tokens=[_bleed(4), _bleed(4)], max_rounds=1)
    result = _run(scenario, [(4, 3), (4, 4)])
    assert result.snapshots[1].tokens == {"bleed[6]": 2, "dazed": 1}


def test_every_roll_of_the_phase_counts_after_the_unit_is_destroyed() -> None:
    result = _run(_scenario(hits=["d6", "d6"]), [(6, 6), (6, 1)])
    assert result.destroyed
    assert result.table_rolls == {"Regular": 2}


def test_amplify_comes_after_a_later_rows_bleed() -> None:
    tables: dict[DamageTableName, list[str]] = {
        "Regular": ["1: Amplify all bleeding", "2+: Bleed[4]"]
    }
    scenario = _scenario(tables, hits=["d6", "d6"], max_rounds=0)
    result = _run(scenario, [(6, 1), (6, 2)])
    assert result.snapshots[0].tokens == {"bleed[6]": 1}


def test_each_amplify_of_a_phase_steps_once() -> None:
    tables: dict[DamageTableName, list[str]] = {"Regular": ["1+: Amplify all bleeding"]}
    scenario = _scenario(tables, hits=["d6", "d6"], tokens=[_bleed(4)], max_rounds=0)
    result = _run(scenario, [(6, 1), (6, 1)])
    assert result.snapshots[0].tokens == {"bleed[8]": 1}


def test_amplify_written_before_a_raise_still_comes_after_it() -> None:
    tables: dict[DamageTableName, list[str]] = {
        "Regular": ["1+: Amplify all bleeding, Bleed[6]"]
    }
    scenario = _scenario(tables, tokens=[_bleed(4)], max_rounds=1)
    result = _run(scenario, [(4, 3)])
    assert result.snapshots[1].tokens == {"bleed[8]": 1}


def test_a_poison_placed_in_agony_three_does_not_step_down_that_round() -> None:
    tables: dict[DamageTableName, list[str]] = {"Regular": ["1+: Poison[6]"]}
    scenario = _scenario(tables, tokens=[_poison(6)], max_rounds=1)
    result = _run(scenario, [(6, 1)])
    assert result.snapshots[1].tokens == {"poison[4]": 1, "poison[6]": 1}


def test_aftermath_removes_one_shaken_each_round() -> None:
    scenario = _scenario(
        tokens=[PlaceToken(name="shaken")], incoming=["d6"], max_rounds=3
    )
    result = _run(scenario, [(6, 1)] * 3)
    shaken = [snapshot.tokens["shaken"] for snapshot in result.snapshots]
    assert shaken == [2, 1, 0, 0]


def test_psychic_damage_returns_to_its_table_once_aftermath_clears_shaken() -> None:
    tables: dict[DamageTableName, list[str]] = {
        "Psychic": ["1+: Dazed"],
        "Crew": ["1+: Dazed"],
    }
    tokens = [PlaceToken(name="crippled_crew"), PlaceToken(name="shaken")]
    scenario = _scenario(tables, tokens=tokens, incoming=["psychic:d6"], max_rounds=3)
    result = _run(scenario, [(6, 1)] * 3)
    assert result.table_rolls == {"Crew": 2, "Psychic": 1}


def test_a_shaken_placed_during_a_round_has_lost_one_by_its_end() -> None:
    tables: dict[DamageTableName, list[str]] = {"Regular": ["1+: Shaken"]}
    scenario = _scenario(tables, incoming=["d6"], max_rounds=1)
    result = _run(scenario, [(6, 1)])
    assert result.snapshots[1].tokens["shaken"] == 1


def _heal(points: int | Literal["alive"], phase: Literal[1, 2] = 1) -> Healer:
    return Healer(kind="heal", points=points, phase=phase)


def _repair(points: int, phase: Literal[1, 2] = 1) -> Healer:
    return Healer(kind="repair", points=points, phase=phase)


def _tokens(*names: str) -> list[PlaceToken]:
    return [PlaceToken(name=name) for name in names]


def test_heal_in_healing_one_puts_a_fire_out_before_it_rolls() -> None:
    scenario = _scenario(tokens=_tokens("fire"), healers=[_heal(3)])
    result = _run(scenario, [])
    assert (result.rounds, result.snapshots[1].tokens) == (1, {})
    assert result.healing == {"Extinguish one Fire": 1}


def test_points_go_on_the_first_action_they_can_pay_for() -> None:
    scenario = _scenario(tokens=[*_tokens("fire"), _poison(6)], healers=[_heal(2)])
    result = _run(scenario, [(6, 1)])
    assert result.snapshots[1].tokens == {}
    assert result.healing == {"Downgrade one Poison": 2}


def test_a_downgrade_takes_the_strongest_bleed() -> None:
    scenario = _scenario(tokens=[_bleed(4), _bleed(8)], healers=[_heal(1)])
    result = _run(scenario, [(4, 1), (6, 1)])
    assert result.healing == {"Downgrade one Bleed": 1}


def test_healing_two_comes_after_the_agony_phases() -> None:
    scenario = _scenario(tokens=_tokens("fire"), healers=[_heal(3, phase=2)])
    result = _run(scenario, [(6, 3)])
    assert (result.rounds, result.snapshots[1].future) == (1, 1)
    assert result.snapshots[1].tokens == {}


def test_healing_two_comes_before_aftermath() -> None:
    scenario = _scenario(
        tokens=_tokens("shaken", "fire"), future=1, healers=[_repair(2, phase=2)]
    )
    result = _run(scenario, [(6, 1)])
    assert result.snapshots[1].future == 1
    assert result.healing == {"Remove one Shaken": 2}


def test_repair_skips_what_it_cannot_afford_and_spends_the_rest() -> None:
    scenario = _scenario(
        tokens=_tokens("shaken", "fire", "cannot_move"),
        future=1,
        healers=[_repair(3)],
        critical=frozenset({"cannot_move"}),
    )
    result = _run(scenario, [(6, 1)])
    assert result.snapshots[1].tokens == {"cannot_move": 1}
    assert result.snapshots[1].future == 0
    assert result.healing == {"Remove one Shaken": 2, "Remove one Future Damage": 1}


def test_repair_removes_a_critical_damage_effect_and_nothing_else() -> None:
    scenario = _scenario(
        tokens=[*_tokens("cannot_move", "dazed"), _bleed(4)],
        healers=[_repair(3)],
        critical=frozenset({"cannot_move"}),
    )
    result = _run(scenario, [(4, 1)])
    assert result.snapshots[1].tokens == {"dazed": 1}
    assert result.healing == {"Remove one Critical Damage Effect": 1}


def test_disabled_repair_stops_repair_but_not_heal() -> None:
    scenario = _scenario(
        tokens=[*_tokens("disabled_repair", "cannot_move"), _bleed(6)],
        healers=[_repair(3), _heal(1)],
        critical=frozenset({"disabled_repair", "cannot_move"}),
    )
    result = _run(scenario, [(4, 1)])
    assert result.snapshots[1].tokens == {"disabled_repair": 1, "cannot_move": 1}
    assert result.healing == {"Downgrade one Bleed": 1}


def test_one_point_per_alive_model_counts_the_models_alive_now() -> None:
    scenario = _scenario(hits=["d6"], tokens=[_bleed(4)] * 3, healers=[_heal("alive")])
    result = _run(scenario, [(6, 4), (4, 1)])
    assert result.healing == {"Downgrade one Bleed": 2}


def test_acid_downgraded_in_healing_one_rolls_as_minor_acid_that_round() -> None:
    scenario = _scenario(tokens=_tokens("acid"), healers=[_heal(4)])
    result = _run(scenario, [(6, 1)])
    assert result.snapshots[1].tokens == {}
    assert result.healing == {"Downgrade one Acid to Minor Acid": 1}


def test_healing_the_last_continuing_damage_ends_the_run() -> None:
    scenario = _scenario(tokens=[_poison(4)], healers=[_heal(1)])
    result = _run(scenario, [])
    assert (result.rounds, result.ended_by) == (1, "no continuing damage")


class _NeverHeal(FixedPolicy):
    def healing_priority(self, kind: str) -> tuple[()]:  # noqa: ARG002
        return ()


def test_the_player_policy_decides_what_healing_buys() -> None:
    scenario = _scenario(tokens=_tokens("fire"), healers=[_heal(3)])
    roller = ScriptedRoller([(6, 1)])
    result = run_once(scenario, roller, policy=_NeverHeal())
    assert (roller.exhausted, result.healing) == (True, {})
