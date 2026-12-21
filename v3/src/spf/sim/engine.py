"""One simulated run: a Unit's state, changed row by row and Round by Round."""

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Literal, Protocol

from spf.schemas.type_aliases import DamageTableName
from spf.sim.dice import Dice, Roller
from spf.sim.effects import (
    AmplifyBleeding,
    DamageOn,
    Effect,
    FutureCrewDamage,
    FutureDamage,
    Kill,
    PlaceToken,
    RollAgain,
    RowReference,
    Spillover,
    UnitDestroyed,
    Unparsed,
)
from spf.sim.scenario import Healer, HealingKind, HealingPhase, Hit, Scenario
from spf.sim.tables import NoteRules

type EndedBy = Literal["destroyed", "no continuing damage", "max rounds"]

MIN_STRENGTH = 4
"""The weakest Bleed or Poison: `[4]`."""

MAX_STRENGTH = 12
"""The strongest Bleed or Poison: `[12]`."""

STRENGTH_STEP = 2
"""How far one downgrade or amplification moves a strength: 4, 6, 8, 10, 12."""

FIRE_OUT = 2
"""A Fire roll at or below this, after fire resistance, puts the Fire out."""

BLEED_STOPS = 2
"""A Bleed roll at or below this removes the Bleed (`token.bleed`)."""

MINOR_ACID_HOLDS = 3
"""A Minor Acid roll at or above this adds Future Damage; below it, it is removed."""

ACID_ROLLS_AGAIN = 8
"""The Acid result that rolls three more times on the acid table."""

ACID_SPILLS = {
    4: "poison cloud[4] and minor acid to other Units in the hex",
    5: "minor acid to Units within range 2",
}
"""Acid results whose effect lands beyond this Unit, from `token.acid`."""

TERROR_SPILLS = "terror on friendly Units"

_COUNTED_CONTINUING = ["fire", "acid", "minor_acid"]
"""Continuing Damage Tokens without a strength, tracked as plain counts."""

_RESISTED_BY = {"Regular": "regular", "Psychic": "psychic"}
"""The resistance that reduces a hit on each Damage table, where one does."""

DISABLED_REPAIR = "disabled_repair"
"""The Critical Damage Effect that stops the Unit's Repair (`token.disabled_repair`)."""


class HealingAction(StrEnum):
    """One thing a Heal or Repair point buys; the value is how the report names it."""

    EXTINGUISH_FIRE = "Extinguish one Fire"
    DOWNGRADE_POISON = "Downgrade one Poison"
    DOWNGRADE_BLEED = "Downgrade one Bleed"
    NEUTRALIZE_MINOR_ACID = "Neutralize one Minor Acid"
    REMOVE_FUTURE = "Remove one Future Damage"
    DOWNGRADE_ACID = "Downgrade one Acid to Minor Acid"
    REMOVE_SHAKEN = "Remove one Shaken"
    REMOVE_CRITICAL = "Remove one Critical Damage Effect"


ACTION_COST: dict[HealingAction, int] = {
    HealingAction.EXTINGUISH_FIRE: 3,
    HealingAction.DOWNGRADE_POISON: 1,
    HealingAction.DOWNGRADE_BLEED: 1,
    HealingAction.NEUTRALIZE_MINOR_ACID: 1,
    HealingAction.REMOVE_FUTURE: 1,
    HealingAction.DOWNGRADE_ACID: 4,
    HealingAction.REMOVE_SHAKEN: 1,
    HealingAction.REMOVE_CRITICAL: 3,
}
"""Points per action, from `special.heal` and `special.repair`.

An action both lists offer costs the same in each.
"""

_ACTS_ON = {
    HealingAction.EXTINGUISH_FIRE: "fire",
    HealingAction.NEUTRALIZE_MINOR_ACID: "minor_acid",
    HealingAction.DOWNGRADE_ACID: "acid",
    HealingAction.REMOVE_SHAKEN: "shaken",
}
"""The counted Token each plain action removes one of."""


def _downgrade_strongest(strengths: list[int]) -> None:
    """Downgrade the strongest Bleed or Poison one step; a `[4]` is removed."""
    index = strengths.index(max(strengths))
    strengths[index] -= STRENGTH_STEP
    if strengths[index] < MIN_STRENGTH:
        del strengths[index]


@dataclass(frozen=True, kw_only=True)
class Cause:
    """What made a Damage table roll, and how to roll the same damage again."""

    source: Literal["hit", "fire", "poison", "bleed"]
    roll: Callable[[], int]
    bleed: int | None = None
    """Where in `state.bleeds` the Bleed that rolled sits, so it can be Raised."""
    poison: int | None = None
    """Where in `state.poisons` the Poison that rolled sits."""


@dataclass(frozen=True, kw_only=True)
class _PhaseStart:
    """The Unit as it stood when a Phase began; every roll of it is looked up here."""

    future: int
    future_crew: int
    psychic_to_crew: bool


@dataclass(frozen=True, kw_only=True)
class _LookedUp:
    """One roll of a Phase, looked up but not yet applied (ADR 0043)."""

    table: DamageTableName
    label: str
    effects: list[Effect]
    cause: Cause


@dataclass(frozen=True, kw_only=True)
class _Casualties:
    """Which rolls of a Phase killed a Model, and which Endurance saved."""

    killed_by: tuple[Cause, ...] = ()
    saved_from: tuple[Cause, ...] = ()


def _amplified(strength: int) -> int:
    """Step one Bleed up a size, capped at the strongest; 0 stays removed."""
    return min(strength + STRENGTH_STEP, MAX_STRENGTH) if strength else 0


@dataclass(frozen=True, kw_only=True)
class Snapshot:
    """The Unit at the end of a Round: Models alive and every Token count."""

    destroyed: bool
    """A destroyed Unit's Tokens are kept as they were; the report leaves it out."""
    models: int
    future: int
    future_crew: int
    tokens: Counter[str]


@dataclass(frozen=True, kw_only=True)
class RunResult:
    """How one run ended, and what it rolled along the way."""

    destroyed: bool
    models_lost: int
    rounds: int
    ended_by: EndedBy
    snapshots: list[Snapshot]
    """One per Round, after the starting hits as Round 0."""
    table_rolls: Counter[DamageTableName]
    missing_tables: Counter[DamageTableName]
    spillover: Counter[str]
    unparsed: Counter[tuple[DamageTableName, str, str]]
    """Hits on unparsed text, keyed by table, row label and the text itself."""
    healing: Counter[HealingAction] = field(default_factory=Counter)
    """How often each Heal or Repair action was taken."""


@dataclass(kw_only=True)
class UnitState:
    """Everything a run tracks about its one Unit."""

    models: int
    destroyed: bool = False
    future: int = 0
    future_crew: int = 0
    counters: Counter[str] = field(default_factory=Counter)
    """Tokens without a strength, by id."""
    bleeds: list[int] = field(default_factory=list)
    """The strength of each Bleed; a 0 marks one removed mid-Phase."""
    poisons: list[int] = field(default_factory=list)
    """The strength of each Poison; a 0 marks one removed mid-Phase."""

    @property
    def continuing(self) -> bool:
        """Whether a Token that deals Continuing Damage remains."""
        return (
            any(self.bleeds)
            or any(self.poisons)
            or any(self.counters[token] for token in _COUNTED_CONTINUING)
        )

    def snapshot(self) -> Snapshot:
        """Freeze the state as the report sees it.

        Bleed and Poison are counted per strength, as `bleed[4]`, since a
        smaller die stops or fades sooner.
        """
        tokens = Counter(self.counters)
        tokens.update(f"bleed[{strength}]" for strength in self.bleeds if strength)
        tokens.update(f"poison[{strength}]" for strength in self.poisons if strength)
        return Snapshot(
            destroyed=self.destroyed,
            models=0 if self.destroyed else self.models,
            future=self.future,
            future_crew=self.future_crew,
            tokens=+tokens,
        )


class Policy(Protocol):
    """The player's choices during a run, kept apart so they can be swapped."""

    def spend_endurance(self, state: UnitState) -> bool:
        """Decide whether to spend an Endurance Token to save a dying Model."""
        ...

    def healing_priority(self, kind: HealingKind) -> Sequence[HealingAction]:
        """Order the actions a Heal or Repair point may buy, most wanted first."""
        ...


class FixedPolicy:
    """Always spend Endurance when it is legal; heal and repair by fixed lists.

    Each point goes, greedily, on the first action in the list that the Unit
    has a Token for and the points left can pay.
    """

    HEAL: Sequence[HealingAction] = (
        HealingAction.EXTINGUISH_FIRE,
        HealingAction.DOWNGRADE_POISON,
        HealingAction.DOWNGRADE_BLEED,
        HealingAction.NEUTRALIZE_MINOR_ACID,
        HealingAction.REMOVE_FUTURE,
        HealingAction.DOWNGRADE_ACID,
    )
    REPAIR: Sequence[HealingAction] = (
        HealingAction.REMOVE_SHAKEN,
        HealingAction.EXTINGUISH_FIRE,
        HealingAction.REMOVE_CRITICAL,
        HealingAction.REMOVE_FUTURE,
        HealingAction.DOWNGRADE_ACID,
        HealingAction.NEUTRALIZE_MINOR_ACID,
    )

    def spend_endurance(self, state: UnitState) -> bool:
        """Spend Endurance whenever the Unit has some."""
        return state.counters["endurance"] > 0

    def healing_priority(self, kind: HealingKind) -> Sequence[HealingAction]:
        """Return the fixed Heal or Repair list."""
        return self.HEAL if kind == "heal" else self.REPAIR


@dataclass(kw_only=True)
class _Run:
    """The mutable working of one run; `run_once` is its only caller."""

    scenario: Scenario
    roller: Roller
    state: UnitState
    notes: NoteRules
    """What every one of the Unit's table notes says, taken together."""
    policy: Policy
    table_rolls: Counter[DamageTableName] = field(default_factory=Counter)
    missing_tables: Counter[DamageTableName] = field(default_factory=Counter)
    spillover: Counter[str] = field(default_factory=Counter)
    unparsed: Counter[tuple[DamageTableName, str, str]] = field(default_factory=Counter)
    healing: Counter[HealingAction] = field(default_factory=Counter)
    rounds: int = 0
    """How many Rounds have started."""

    def resisted(self, dice: Dice, table: DamageTableName) -> int:
        """Roll a hit's damage, less the resistance that table's damage meets."""
        return dice.roll(self.roller) - self.resistance(_RESISTED_BY.get(table, ""))

    def hit(self, hit: Hit) -> tuple[DamageTableName, int, Cause]:
        """Roll one landed hit, ready to be looked up."""
        cause = Cause(source="hit", roll=lambda: self.resisted(hit.dice, hit.table))
        return hit.table, cause.roll(), cause

    def phase_start(self) -> _PhaseStart:
        """Fix what a Phase's rolls are looked up against."""
        state = self.state
        return _PhaseStart(
            future=state.future,
            future_crew=state.future_crew,
            psychic_to_crew=bool(
                state.counters["crippled_crew"] and state.counters["shaken"]
            ),
        )

    def phase(self, rolls: list[tuple[DamageTableName, int, Cause]]) -> _Casualties:
        """Resolve one Phase: look every roll up, then apply them (ADR 0043)."""
        start = self.phase_start()
        looked_up = [
            entry
            for table, value, cause in rolls
            for entry in self.look_up(table, value, cause=cause, start=start)
        ]
        return self.resolve(looked_up)

    def look_up(
        self,
        table: DamageTableName,
        value: int,
        *,
        cause: Cause,
        start: _PhaseStart,
    ) -> list[_LookedUp]:
        """Look `value` up, with the rolls its row sets off right after it."""
        if table == "Psychic" and start.psychic_to_crew:
            table = "Crew"
        if table == "Regular":
            value += start.future
        elif table == "Crew":
            value += start.future_crew
        compiled = self.scenario.tables.get(table)
        if compiled is None:
            self.missing_tables[table] += 1
            return []
        self.table_rolls[table] += 1
        for note in compiled.notes.unparsed:
            self.unparsed[table, "note", note] += 1
        row = compiled.row_for(value)
        if row is None:
            return []
        entry = _LookedUp(
            table=table, label=row.label, effects=row.effects, cause=cause
        )
        return [
            entry,
            *(
                set_off
                for effect in row.effects
                for set_off in self.set_off(
                    effect, table=table, cause=cause, start=start
                )
            ),
        ]

    def set_off(
        self,
        effect: Effect,
        *,
        table: DamageTableName,
        cause: Cause,
        start: _PhaseStart,
    ) -> list[_LookedUp]:
        """Roll and look up what a row sets off, as part of the same Phase."""
        match effect:
            case DamageOn(dice=dice, table=other):
                onward = replace(cause, roll=lambda: self.resisted(dice, other))
                return self.look_up(other, onward.roll(), cause=onward, start=start)
            case RollAgain(times=times):
                return [
                    entry
                    for _ in range(times)
                    for entry in self.look_up(
                        table, cause.roll(), cause=cause, start=start
                    )
                ]
            case _:
                return []

    def resolve(self, looked_up: list[_LookedUp]) -> _Casualties:
        """Apply a Phase's looked-up rows in layers (ADR 0043).

        Unit destroyed first, then every other effect in roll order, then
        Amplify, and casualties last.
        """
        effects = [(entry, effect) for entry in looked_up for effect in entry.effects]
        if any(isinstance(effect, UnitDestroyed) for _, effect in effects):
            self.state.destroyed = True
            return _Casualties()
        for entry, effect in effects:
            if not isinstance(effect, AmplifyBleeding | Kill):
                self.apply(
                    effect, table=entry.table, label=entry.label, cause=entry.cause
                )
        for entry, effect in effects:
            if isinstance(effect, AmplifyBleeding):
                self.amplify(effect, cause=entry.cause)
        killed_by: list[Cause] = []
        saved_from: list[Cause] = []
        for entry, effect in effects:
            if self.state.destroyed:
                break
            if isinstance(effect, Kill):
                for died in self.kill(effect, table=entry.table, cause=entry.cause):
                    (killed_by if died else saved_from).append(entry.cause)
        return _Casualties(killed_by=tuple(killed_by), saved_from=tuple(saved_from))

    def apply(
        self, effect: Effect, *, table: DamageTableName, label: str, cause: Cause
    ) -> None:
        """Apply one effect of a row that is neither a kill nor a set-off roll."""
        state = self.state
        match effect:
            case FutureDamage(amount=amount):
                state.future += amount
            case FutureCrewDamage(amount=amount):
                state.future_crew += amount
            case PlaceToken():
                self.place(effect, cause=cause)
            case UnitDestroyed():
                state.destroyed = True
            case AmplifyBleeding():
                self.amplify(effect, cause=cause)
            case DamageOn() | RollAgain() | Kill():
                pass
            case _:
                self.record(effect, table=table, label=label)

    def amplify(self, effect: AmplifyBleeding, *, cause: Cause) -> None:
        """Step every Bleed up one size, if this roll's cause allows it."""
        if cause.source == "bleed" or not effect.only_from_bleeding:
            self.state.bleeds[:] = [
                _amplified(strength) for strength in self.state.bleeds
            ]

    def kill(self, effect: Kill, *, table: DamageTableName, cause: Cause) -> list[bool]:
        """Kill Models one at a time; once all are temporarily killed, replace it.

        Return, for each Model the kill reached, whether it died or Endurance
        saved it.
        """
        reached: list[bool] = []
        for _ in range(effect.count):
            if self.state.models > 0:
                reached.append(self.kill_one(cause=cause, temporary=effect.temporary))
                continue
            for replacement in self.notes.replace_kill_when_all_temporarily_killed:
                if self.state.destroyed:
                    return reached
                self.apply(replacement, table=table, label="note", cause=cause)
        return reached

    def record(self, effect: Effect, *, table: DamageTableName, label: str) -> None:
        """Count an effect the run does not follow."""
        match effect:
            case Spillover(text=text):
                self.spillover[text] += 1
            case Unparsed(text=text):
                self.unparsed[table, label, text] += 1
            case RowReference():
                self.unparsed[table, label, str(effect)] += 1

    def kill_one(self, *, cause: Cause, temporary: bool = False) -> bool:
        """Kill one Model; the last one takes the Unit with it, unless temporary.

        Spending Endurance instead saves the Model and Future Damage is not
        halved (`token.endurance`). The Unit gains Bleed[4], unless a Bleed was
        killing: `agony_bleed` sets that one back to Bleed[4]. Return whether
        the Model died.
        """
        state = self.state
        if state.counters["endurance"] and self.policy.spend_endurance(state):
            state.counters["endurance"] -= 1
            if cause.bleed is None:
                state.bleeds.append(MIN_STRENGTH)
            return False
        self.state.models -= 1
        if self.notes.halve_future_on_kill:
            self.state.future //= 2
        if self.state.models <= 0 and not temporary:
            self.state.destroyed = True
        return True

    def place(self, token: PlaceToken, *, cause: Cause | None = None) -> None:
        """Place one Token.

        Shaken is placed twice on a Unit that has none (`explanation` in
        `rules/tokens.toml`).
        """
        state = self.state
        if token.name in self.notes.immune:
            return
        if token.name == "bleed" and cause is not None and cause.source == "bleed":
            if token.strength and cause.bleed is not None:
                bleeds = state.bleeds
                bleeds[cause.bleed] = max(bleeds[cause.bleed], token.strength)
            return
        if token.name == "bleed" and token.strength:
            state.bleeds.append(token.strength)
            return
        if token.name == "poison" and token.strength:
            state.poisons.append(token.strength)
            return
        if token.name == "shaken" and not state.counters["shaken"]:
            state.counters["shaken"] += 1
        state.counters[token.name] += 1

    def agony_bleed(self) -> None:
        """Agony 4: each Bleed rolls on its own (`token.bleed`).

        A Bleed that stops is removed before any Bleed deals damage (ADR 0043).
        """
        bleeds = self.state.bleeds
        rolls = [self.roller.roll(strength) for strength in bleeds]
        for index, roll in enumerate(rolls):
            if roll <= BLEED_STOPS:
                bleeds[index] = 0
        casualties = self.phase(
            [
                ("Regular", roll, self.bleed_cause(index))
                for index, roll in enumerate(rolls)
                if bleeds[index]
            ]
        )
        for cause in casualties.saved_from:
            if cause.bleed is not None:
                bleeds[cause.bleed] = MIN_STRENGTH
        for cause in casualties.killed_by:
            if cause.bleed is not None:
                bleeds[cause.bleed] = 0
        self.state.bleeds = [strength for strength in bleeds if strength]

    def bleed_cause(self, index: int) -> Cause:
        """Make the Bleed at `index` a cause; it rolls again at its size now."""
        strength = self.state.bleeds[index]
        return Cause(
            source="bleed", roll=lambda: self.roller.roll(strength), bleed=index
        )

    def agony_poison(self) -> None:
        """Agony 3: each Poison rolls, then goes or downgrades (`token.poison`)."""
        poisons = self.state.poisons
        rolls: list[tuple[DamageTableName, int, Cause]] = []
        for index, strength in enumerate(poisons):
            cause = Cause(
                source="poison",
                roll=lambda strength=strength: (
                    self.roller.roll(strength) - self.resistance("poison")
                ),
                poison=index,
            )
            rolls.append(("Regular", cause.roll(), cause))
        casualties = self.phase(rolls)
        killed = {cause.poison for cause in casualties.killed_by}
        # A Poison placed during this Phase sits past the ones that rolled.
        self.state.poisons = [
            strength - STRENGTH_STEP
            for index, strength in enumerate(poisons[: len(rolls)])
            if index not in killed and strength - STRENGTH_STEP >= MIN_STRENGTH
        ] + poisons[len(rolls) :]

    def agony_acid(self) -> None:
        """Agony 0: Terror spills onto friends, then each Acid rolls (`token.acid`)."""
        counters = self.state.counters
        if counters["terror"]:
            self.spillover[TERROR_SPILLS] += counters["terror"]
        for _ in range(counters["acid"]):
            self.acid_result(self.acid_roll(8))

    def acid_roll(self, sides: int) -> int:
        """Roll an Acid or Minor Acid die, less acid resistance."""
        return self.roller.roll(sides) - self.resistance("acid")

    def acid_result(self, result: int) -> None:
        """Apply one result of the acid table; each row is the one below plus more."""
        state = self.state
        if result < 1:
            return
        if result >= ACID_ROLLS_AGAIN:
            for _ in range(3):
                self.acid_result(self.acid_roll(8))
            return
        if result == 1:
            if state.counters["acid"]:
                state.counters["acid"] -= 1
                state.counters["minor_acid"] += 1
            return
        state.future += 1
        steps: list[tuple[int, Callable[[], None]]] = [
            (3, lambda: self.place(PlaceToken(name="armor_reduced"))),
            (4, lambda: self.place(PlaceToken(name="minor_acid"))),
            (4, lambda: self.spill(ACID_SPILLS[4])),
            (5, lambda: self.spill(ACID_SPILLS[5])),
            (6, lambda: self.place(PlaceToken(name="terror"))),
            (7, lambda: self.place(PlaceToken(name="fire"))),
        ]
        for threshold, step in steps:
            if result >= threshold:
                step()

    def spill(self, text: str) -> None:
        """Count one spillover event."""
        self.spillover[text] += 1

    def agony_minor_acid(self) -> None:
        """Agony 1: each Minor Acid adds Future Damage or is removed."""
        counters = self.state.counters
        for _ in range(counters["minor_acid"]):
            if self.acid_roll(6) >= MINOR_ACID_HOLDS:
                self.state.future += 1
            else:
                counters["minor_acid"] -= 1

    def agony_fire(self) -> None:
        """Agony 2: every Fire rolls before any of its damage applies (`token.fire`)."""
        counters = self.state.counters
        cause = Cause(
            source="fire", roll=lambda: self.roller.roll(6) - self.resistance("fire")
        )
        rolls = [cause.roll() for _ in range(counters["fire"])]
        burning = [roll for roll in rolls if roll > FIRE_OUT]
        counters["fire"] = len(burning)
        self.phase([("Regular", roll, cause) for roll in burning])

    def resistance(self, kind: str) -> int:
        """Roll the Unit's resistance against one damage type; 0 if it has none."""
        return sum(
            dice.roll(self.roller) for dice in self.scenario.resistance.get(kind, [])
        )

    def incoming(self) -> None:
        """Land this Round's incoming hits, ahead of the Agony Phases."""
        inputs = self.scenario.inputs
        if inputs.incoming_lands(self.rounds):
            self.phase([self.hit(hit) for hit in inputs.incoming])

    def incoming_left(self) -> bool:
        """Whether incoming hits will land in a later Round."""
        return self.scenario.inputs.incoming_lands(self.rounds + 1)

    def healing_1(self) -> None:
        """Healing 1, before Agony 0."""
        self.heal_phase(1)

    def healing_2(self) -> None:
        """Healing 2, after Agony 4."""
        self.heal_phase(2)

    def heal_phase(self, phase: HealingPhase) -> None:
        """Let every Healer of this Healing Phase spend its points in turn.

        A Unit with Disabled Repair cannot Repair (`token.disabled_repair`).
        Points that buy nothing more are lost.
        """
        for healer in self.scenario.healers:
            if healer.phase != phase:
                continue
            if healer.kind == "repair" and self.state.counters[DISABLED_REPAIR]:
                continue
            self.spend(healer)

    def spend(self, healer: Healer) -> None:
        """Take the first possible, affordable action until none is left."""
        points = self.state.models if healer.points == "alive" else healer.points
        priority = self.policy.healing_priority(healer.kind)
        while action := next(
            (
                action
                for action in priority
                if ACTION_COST[action] <= points and self.can_take(action)
            ),
            None,
        ):
            self.take(action)
            self.healing[action] += 1
            points -= ACTION_COST[action]

    def can_take(self, action: HealingAction) -> bool:
        """Tell whether the Unit carries what `action` acts on."""
        state, counters = self.state, self.state.counters
        match action:
            case HealingAction.DOWNGRADE_POISON:
                return bool(state.poisons)
            case HealingAction.DOWNGRADE_BLEED:
                return bool(state.bleeds)
            case HealingAction.REMOVE_FUTURE:
                return state.future > 0
            case HealingAction.REMOVE_CRITICAL:
                return bool(self.critical_effects())
            case _:
                return counters[_ACTS_ON[action]] > 0

    def take(self, action: HealingAction) -> None:
        """Take one Heal or Repair action (`special.heal`, `special.repair`)."""
        state, counters = self.state, self.state.counters
        match action:
            case HealingAction.DOWNGRADE_POISON:
                _downgrade_strongest(state.poisons)
            case HealingAction.DOWNGRADE_BLEED:
                _downgrade_strongest(state.bleeds)
            case HealingAction.REMOVE_FUTURE:
                state.future -= 1
            case HealingAction.REMOVE_CRITICAL:
                counters[self.critical_effects()[0]] -= 1
            case HealingAction.DOWNGRADE_ACID:
                counters["acid"] -= 1
                counters["minor_acid"] += 1
            case _:
                counters[_ACTS_ON[action]] -= 1

    def critical_effects(self) -> list[str]:
        """List the Critical Damage Effects the Unit carries, in removal order."""
        carried = [
            token for token in self.scenario.critical if self.state.counters[token]
        ]
        return sorted(carried, key=lambda token: (token != DISABLED_REPAIR, token))

    def aftermath(self) -> None:
        """Aftermath: remove one Shaken Token, if the Unit has any (`token.shaken`)."""
        if self.state.counters["shaken"]:
            self.state.counters["shaken"] -= 1

    def play_round(self) -> None:
        """Play one Round.

        Incoming hits, Healing 1, the Agony Phases, Healing 2, then Aftermath.
        """
        self.rounds += 1
        phases = [
            self.incoming,
            self.healing_1,
            self.agony_acid,
            self.agony_minor_acid,
            self.agony_fire,
            self.agony_poison,
            self.agony_bleed,
            self.healing_2,
            self.aftermath,
        ]
        for phase in phases:
            if self.state.destroyed:
                return
            phase()

    def result(
        self, *, rounds: int, ended_by: EndedBy, snapshots: list[Snapshot]
    ) -> RunResult:
        """Gather the run's outcome."""
        state = self.state
        return RunResult(
            destroyed=state.destroyed,
            models_lost=self.scenario.models
            if state.destroyed
            else self.scenario.models - state.models,
            rounds=rounds,
            ended_by=ended_by,
            snapshots=snapshots,
            table_rolls=self.table_rolls,
            missing_tables=self.missing_tables,
            spillover=self.spillover,
            unparsed=self.unparsed,
            healing=self.healing,
        )


def _merged_notes(scenario: Scenario) -> NoteRules:
    """Take every table's notes together: they describe one Unit."""
    notes = [table.notes for table in scenario.tables.values()]
    return NoteRules(
        halve_future_on_kill=any(note.halve_future_on_kill for note in notes),
        immune=frozenset().union(*(note.immune for note in notes)),
        replace_kill_when_all_temporarily_killed=tuple(
            effect
            for note in notes
            for effect in note.replace_kill_when_all_temporarily_killed
        ),
    )


def run_once(
    scenario: Scenario, roller: Roller, *, policy: Policy | None = None
) -> RunResult:
    """Simulate one run of a Scenario: the starting hits, then Rounds.

    A run stops when the Unit is destroyed, when no Continuing Damage remains
    and no incoming hits are left to land, or at the Scenario's Round cap.
    """
    start = scenario.inputs.start
    run = _Run(
        scenario=scenario,
        roller=roller,
        notes=_merged_notes(scenario),
        policy=policy or FixedPolicy(),
        state=UnitState(
            models=scenario.models, future=start.future, future_crew=start.future_crew
        ),
    )
    state = run.state
    state.counters["endurance"] = scenario.endurance
    for token in start.tokens:
        run.place(token)
    run.phase([run.hit(hit) for hit in start.hits])
    snapshots = [state.snapshot()]
    ended_by: EndedBy = "max rounds"
    while True:
        if state.destroyed:
            ended_by = "destroyed"
            break
        if not (state.continuing or run.incoming_left()):
            ended_by = "no continuing damage"
            break
        if run.rounds == scenario.inputs.max_rounds:
            break
        run.play_round()
        snapshots.append(state.snapshot())
    return run.result(rounds=run.rounds, ended_by=ended_by, snapshots=snapshots)
