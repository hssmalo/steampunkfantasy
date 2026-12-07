"""Build-time army data structures for assembling and mutating army lists.

These classes (ArmyList, ArmyUnit, ArmyModel) are the mutable assembly layer.
They carry config references for validation but are not self-contained.
Call ArmyList.resolve(race_config) to obtain a fully resolved Army.
"""

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Self

from spf.armies import holders
from spf.schemas import type_aliases as t
from spf.schemas.race import ModelConfig, RaceConfig, UnitConfig

if TYPE_CHECKING:
    from spf.armies import Army


@dataclass(frozen=True)
class ArmyModel:
    """One model slot within an army unit, with any equipment upgrade keys applied."""

    name: str
    config: ModelConfig = field(repr=False)
    upgrades: list[str]
    nick: str | None = None

    def upgrade(self, equipment_name: str, *, race_config: RaceConfig) -> Self:
        """Return a new ArmyModel with the given equipment upgrade added.

        Raises ValueError if the equipment has no cost or its requires are not
        satisfied.

        """
        equip = race_config.equipment[equipment_name]
        if equip.cost is None:
            msg = (
                f"Equipment '{equipment_name}' has no cost"
                " and cannot be used as an upgrade"
            )
            raise ValueError(msg)
        failed = _unsatisfied_groups(
            equip.requires, model=self, race_config=race_config
        )
        if failed:
            remaining = _remaining_slots(self, race_config=race_config)
            detail = "; ".join(
                _format_failed_group(g, remaining_slots=remaining) for g in failed
            )
            msg = (
                f"Equipment '{equipment_name}' requires not satisfied"
                f" by model '{self.name}': {detail}"
            )
            raise ValueError(msg)
        return replace(self, upgrades=[*self.upgrades, equipment_name])


@dataclass(frozen=True)
class ArmyUnit:
    """One unit instance within an army list, with its model slots."""

    name: str
    config: UnitConfig = field(repr=False)
    models: list[ArmyModel]
    nick: str | None = None

    def upgrade_model(
        self,
        model_key: tuple[t.ModelName, int],
        *,
        equipment_name: str,
        race_config: RaceConfig,
    ) -> Self:
        """Return a new ArmyUnit with an equipment upgrade applied to one model.

        A Unit Fixture has no price for a fraction of one (ADR 0026), so asking
        for one on a single Model buys the Unit's whole purchase rather than
        refusing: there is only one thing the request can legally mean.
        """
        model_idx, model = _resolve_model(self, model_key=model_key)
        if race_config.equipment[equipment_name].upgrade_all:
            return self.equip_unit(
                equipment_name=equipment_name, race_config=race_config
            )
        return self._equip(model_idx, model, equipment_name, race_config=race_config)

    def equip_unit(self, *, equipment_name: str, race_config: RaceConfig) -> Self:
        """Return a new ArmyUnit with one purchase of `equipment_name` on every model.

        This is how a Unit Fixture is bought: one purchase, one copy on every
        Model that can carry it. A Model whose `requires` the Equipment does not
        satisfy — the wrong Type, or no Holder left — is passed over rather than
        refused, so a Fixture only a promoted Tinkerer can hold is still a
        single purchase for the whole Unit (ADR 0026). Per-model equipment may
        be bought this way too — it is then simply charged once per model.

        Raises ValueError when no Model in the Unit can carry it.
        """
        equip = race_config.equipment[equipment_name]
        result = self
        carriers = 0
        for model_idx in range(len(self.models)):
            model = result.models[model_idx]
            if not _satisfies_requires(
                equip.requires, model=model, race_config=race_config
            ):
                continue
            result = result._equip(
                model_idx, model, equipment_name, race_config=race_config
            )
            carriers += 1
        if not carriers:
            # Nothing was sold. Put the first Model through the door it failed
            # at, so the refusal names the requirement it did not meet.
            return self._equip(
                0, self.models[0], equipment_name, race_config=race_config
            )
        return result

    def _equip(
        self,
        model_idx: int,
        model: ArmyModel,
        equipment_name: str,
        *,
        race_config: RaceConfig,
    ) -> Self:
        """Return a new ArmyUnit with `equipment_name` added to one resolved slot."""
        new_model = model.upgrade(equipment_name, race_config=race_config)
        new_models = [
            *self.models[:model_idx],
            new_model,
            *self.models[model_idx + 1 :],
        ]
        return replace(self, models=new_models)

    def upgrade_unit(
        self,
        model_key: tuple[t.ModelName, int],
        *,
        upgrade_model_name: str,
        race_config: RaceConfig,
    ) -> Self:
        """Return a new ArmyUnit with the identified model replaced by an upgrade model.

        The upgrade model's replaces field must equal the name of the model being
        replaced.

        """
        model_idx, existing = _resolve_model(self, model_key=model_key)
        upgrade_config = race_config.models[upgrade_model_name]
        if upgrade_config.replaces is None or existing.name != upgrade_config.replaces:
            msg = (
                f"Model '{upgrade_model_name}' cannot replace '{existing.name}': "
                f"not listed in its replaces field"
            )
            raise ValueError(msg)
        # A Nick belongs to the slot, not the model type: the promoted model keeps
        # it even though `upgrades` resets (that reset exists for a rules reason,
        # and a Nick carries no rules weight).
        new_model = ArmyModel(
            name=upgrade_model_name,
            config=upgrade_config,
            upgrades=[],
            nick=existing.nick,
        )
        new_models = [
            *self.models[:model_idx],
            new_model,
            *self.models[model_idx + 1 :],
        ]
        return replace(self, models=new_models)

    def nick_model(
        self, model_key: tuple[t.ModelName, int], *, nick: str | None
    ) -> Self:
        """Return a new ArmyUnit with the identified model slot's Nick set."""
        check_nick(nick)
        model_idx, model = _resolve_model(self, model_key=model_key)
        new_models = [
            *self.models[:model_idx],
            replace(model, nick=nick),
            *self.models[model_idx + 1 :],
        ]
        return replace(self, models=new_models)


@dataclass(frozen=True)
class ArmyList:
    """A player's assembled force during construction, belonging to a single race."""

    race: t.RaceName
    nick: str
    units: list[ArmyUnit]

    def add_unit(
        self,
        unit_name: t.UnitName,
        *,
        nick: str | None = None,
        race_config: RaceConfig,
    ) -> Self:
        """Return a new ArmyList with the given unit appended at its default state."""
        if unit_name not in race_config.units:
            msg = f"Unknown unit '{unit_name}'"
            raise ValueError(msg)
        check_nick(nick)
        new_unit = _make_default_army_unit(
            unit_name, nick=nick, race_config=race_config
        )
        return replace(self, units=[*self.units, new_unit])

    def upgrade_unit(
        self,
        unit_key: tuple[t.UnitName, int],
        *,
        model_key: tuple[t.ModelName, int],
        upgrade_model_name: t.ModelName,
        race_config: RaceConfig,
    ) -> Self:
        """Return a new ArmyList with one model slot replaced by an upgrade model."""
        unit_idx, unit = _resolve_unit(self, unit_key=unit_key)
        new_unit = unit.upgrade_unit(
            model_key=model_key,
            upgrade_model_name=upgrade_model_name,
            race_config=race_config,
        )
        new_units = [*self.units[:unit_idx], new_unit, *self.units[unit_idx + 1 :]]
        return replace(self, units=new_units)

    def upgrade_model(
        self,
        unit_key: tuple[t.UnitName, int],
        *,
        model_key: tuple[t.ModelName, int],
        equipment_name: t.EquipmentName,
        race_config: RaceConfig,
    ) -> Self:
        """Return a new ArmyList with one equipment upgrade added to a model slot."""
        unit_idx, unit = _resolve_unit(self, unit_key=unit_key)
        new_unit = unit.upgrade_model(
            model_key=model_key, equipment_name=equipment_name, race_config=race_config
        )
        new_units = [*self.units[:unit_idx], new_unit, *self.units[unit_idx + 1 :]]
        return replace(self, units=new_units)

    def upgrade_full_unit(
        self,
        unit_key: tuple[t.UnitName, int],
        *,
        upgrade_model_name: t.ModelName,
        race_config: RaceConfig,
    ) -> Self:
        """Replace all models in a unit with an upgrade model."""
        _, unit = _resolve_unit(self, unit_key=unit_key)
        result = self
        for i in range(len(unit.models)):
            _, updated_unit = _resolve_unit(result, unit_key=unit_key)
            model_name = updated_unit.models[i].name
            # Find which occurrence of this model is at position i
            occurrence = sum(
                1 for j in range(i) if updated_unit.models[j].name == model_name
            )
            result = result.upgrade_unit(
                unit_key,
                model_key=(model_name, occurrence),
                upgrade_model_name=upgrade_model_name,
                race_config=race_config,
            )
        return result

    def equip_unit(
        self,
        unit_key: tuple[t.UnitName, int],
        *,
        equipment_name: t.EquipmentName,
        race_config: RaceConfig,
    ) -> Self:
        """Add the same equipment upgrade to all models in a unit.

        One call is one purchase, so calling it twice buys a Unit Fixture twice
        (ADR 0026).
        """
        unit_idx, unit = _resolve_unit(self, unit_key=unit_key)
        new_unit = unit.equip_unit(
            equipment_name=equipment_name, race_config=race_config
        )
        new_units = [*self.units[:unit_idx], new_unit, *self.units[unit_idx + 1 :]]
        return replace(self, units=new_units)

    def nick_unit(self, unit_key: tuple[t.UnitName, int], *, nick: str | None) -> Self:
        """Return a new ArmyList with the identified unit's Nick set.

        Nicking never changes how anything is addressed: the unit keeps its
        `(toml_key, occurrence)` key.
        """
        check_nick(nick)
        unit_idx, unit = _resolve_unit(self, unit_key=unit_key)
        new_units = [
            *self.units[:unit_idx],
            replace(unit, nick=nick),
            *self.units[unit_idx + 1 :],
        ]
        return replace(self, units=new_units)

    def nick_model(
        self,
        unit_key: tuple[t.UnitName, int],
        *,
        model_key: tuple[t.ModelName, int],
        nick: str | None,
    ) -> Self:
        """Return a new ArmyList with one model slot's Nick set."""
        # Checked before resolving, so a bad nick and a bad key raise the same
        # way here as they do in `nick_unit`.
        check_nick(nick)
        unit_idx, unit = _resolve_unit(self, unit_key=unit_key)
        new_unit = unit.nick_model(model_key=model_key, nick=nick)
        new_units = [*self.units[:unit_idx], new_unit, *self.units[unit_idx + 1 :]]
        return replace(self, units=new_units)

    def duplicate_unit(
        self,
        unit_key: tuple[t.UnitName, int],
        *,
        nick: str | None = None,
    ) -> Self:
        """Add a copy of an existing unit to the army list.

        The copy is un-nicked at unit *and* model level — a Nick names one
        instance, so it does not travel with a duplicate. Pass `nick=` to name
        the copy in the same call.
        """
        check_nick(nick)
        _, unit = _resolve_unit(self, unit_key=unit_key)
        new_unit = ArmyUnit(
            name=unit.name,
            config=unit.config,
            models=[replace(model, nick=None) for model in unit.models],
            nick=nick,
        )
        return replace(self, units=[*self.units, new_unit])

    def delete_unit(
        self,
        unit_key: tuple[t.UnitName, int],
    ) -> Self:
        """Remove a unit from the army list."""
        unit_idx, _ = _resolve_unit(self, unit_key=unit_key)
        new_units = [*self.units[:unit_idx], *self.units[unit_idx + 1 :]]
        return replace(self, units=new_units)

    def resolve(self, race_config: RaceConfig) -> "Army":
        """Return a fully resolved Army with all equipment configs populated.

        After resolve(), no race_config is needed for any computation on the
        result. Imports of Army, Model, Unit are done locally to avoid a
        circular import.
        """
        from spf.armies.army import Army  # noqa: PLC0415
        from spf.armies.model import Model  # noqa: PLC0415
        from spf.armies.unit import Unit  # noqa: PLC0415

        units = [
            Unit(
                name=army_unit.name,
                config=army_unit.config,
                models=[
                    Model(
                        name=army_model.name,
                        config=army_model.config,
                        default_equipment=[
                            race_config.equipment[eq]
                            for eq in army_model.config.equipment
                        ],
                        upgrade_equipment=[
                            race_config.equipment[eq] for eq in army_model.upgrades
                        ],
                        nick=army_model.nick,
                    )
                    for army_model in army_unit.models
                ],
                nick=army_unit.nick,
            )
            for army_unit in self.units
        ]
        return Army(
            race=self.race,
            nick=self.nick,
            units=units,
            spawn_names=race_config.spawn_names,
        )


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _resolve_unit(
    army: ArmyList, *, unit_key: tuple[t.UnitName, int]
) -> tuple[int, ArmyUnit]:
    """Return (index, ArmyUnit) for the given (name, occurrence_index) key."""
    name, occurrence = unit_key
    count = 0
    for i, unit in enumerate(army.units):
        if unit.name == name:
            if count == occurrence:
                return i, unit
            count += 1
    msg = f"Unit '{unit_key}' not found in army"
    raise KeyError(msg)


def _resolve_model(
    unit: ArmyUnit, *, model_key: tuple[t.ModelName, int]
) -> tuple[int, ArmyModel]:
    """Return (index, ArmyModel) for the given (name, occurrence_index) key."""
    name, occurrence = model_key
    count = 0
    for i, model in enumerate(unit.models):
        if model.name == name:
            if count == occurrence:
                return i, model
            count += 1
    msg = f"Model '{model_key}' not found in unit '{unit.name}'"
    raise KeyError(msg)


def _make_default_army_model(
    model_name: t.ModelName, *, race_config: RaceConfig
) -> ArmyModel:
    return ArmyModel(
        name=model_name,
        config=race_config.models[model_name],
        upgrades=[],
    )


def _make_default_army_unit(
    unit_name: t.UnitName, *, nick: str | None = None, race_config: RaceConfig
) -> ArmyUnit:
    unit_config = race_config.units[unit_name]
    models = [
        _make_default_army_model(model_name, race_config=race_config)
        for model_name in unit_config.models
    ]
    return ArmyUnit(name=unit_name, config=unit_config, models=models, nick=nick)


def nick_error(nick: object) -> str | None:
    """Why this Nick is invalid, or `None` if it is fine.

    The single authority on what makes a Nick valid. `check_nick` raises what this
    returns; the load path folds it into its error list instead. A new rule added
    here therefore reaches both callers, and phrases itself once.

    Takes `object` because the load path checks raw JSON values against the same
    rule the builder API enforces. An absent Nick (`None`) means "no Nick" and is
    always fine.
    """
    if nick is not None and not str(nick).strip():
        return "Nick cannot be empty or whitespace-only"
    return None


def check_nick(nick: str | None) -> None:
    """Raise `ValueError` if the Nick is invalid. `None` means "no Nick" and is fine."""
    if msg := nick_error(nick):
        raise ValueError(msg)


def _remaining_slots(
    model: ArmyModel, *, race_config: RaceConfig
) -> dict[t.EquipmentHolder, int]:
    """Compute remaining holder slots after accounting for all upgrade equipment.

    Default equipment is never counted, and must stay that way: an upgrade is
    legal iff the *upgrades alone* fit the limits. Counting defaults here would
    retroactively invalidate saved armies. Defaults instead yield their holders
    to upgrades after the fact, in `Model.equipment` — see ADR-0020.
    """
    slots = holders.capacity(model.config)
    for equip_key in model.upgrades:
        for holder, count in holders.claims(race_config.equipment[equip_key]).items():
            if holder in slots:
                slots[holder] -= count
    return slots


def _satisfies_requirement(
    req: t.Requirement,
    *,
    model: ArmyModel,
    remaining_slots: dict[t.EquipmentHolder, int],
) -> bool:
    if req.key == "type":
        return req.value in model.config.type
    available = remaining_slots.get(req.key, 0)
    return isinstance(req.value, int) and available >= req.value


def _unsatisfied_groups(
    requires: list[list[t.Requirement]],
    *,
    model: ArmyModel,
    race_config: RaceConfig,
) -> list[list[t.Requirement]]:
    """Return OR-groups from requires that are not satisfied by model.

    An empty list means the model satisfies all requirement groups.
    """
    remaining = _remaining_slots(model, race_config=race_config)
    return [
        group
        for group in requires
        if not any(
            _satisfies_requirement(req, model=model, remaining_slots=remaining)
            for req in group
        )
    ]


def _satisfies_requires(
    requires: list[list[t.Requirement]],
    *,
    model: ArmyModel,
    race_config: RaceConfig,
) -> bool:
    """Evaluate CNF requires: every outer group must have ≥1 satisfied inner req."""
    return not _unsatisfied_groups(requires, model=model, race_config=race_config)


def _format_failed_group(
    group: list[t.Requirement],
    *,
    remaining_slots: dict[t.EquipmentHolder, int],
) -> str:
    """Format a failing OR-group as a human-readable constraint description."""
    parts: list[str] = []
    for req in group:
        if req.key == "type":
            parts.append(f"type:{req.value}")
        else:
            available = remaining_slots.get(req.key, 0)
            parts.append(f"{req.key}:{req.value} (have {available})")
    return "needs " + " or ".join(parts)


def available_models(
    army: ArmyList,
    *,
    unit_key: tuple[t.UnitName, int],
    model_key: tuple[t.ModelName, int],
    race_config: RaceConfig,
) -> list[t.ModelName]:
    """Return army models whose replaces field equals the given model's name."""
    _, unit = _resolve_unit(army, unit_key=unit_key)
    _, model = _resolve_model(unit, model_key=model_key)
    return [
        model_name
        for model_name, cfg in race_config.models.items()
        if cfg.replaces is not None and model.name == cfg.replaces
    ]


def available_equipment(
    army: ArmyList,
    *,
    unit_key: tuple[t.UnitName, int],
    model_key: tuple[t.ModelName, int],
    race_config: RaceConfig,
) -> list[t.EquipmentName]:
    """Return equipment upgrades valid for the given model.

    Valid means: has a cost, is not a Unit Fixture, and satisfies the model's
    requires constraints. A Fixture is bought for the Unit rather than for a
    Model (ADR 0026), so it belongs on `available_fixtures()`'s menu instead —
    offering it here would price one Model's choice against the Unit's.
    """
    _, unit = _resolve_unit(army, unit_key=unit_key)
    _, model = _resolve_model(unit, model_key=model_key)
    return [
        equipment_name
        for equipment_name, cfg in race_config.equipment.items()
        if cfg.cost is not None
        and not cfg.upgrade_all
        and _satisfies_requires(cfg.requires, model=model, race_config=race_config)
    ]


def available_fixtures(
    army: ArmyList,
    *,
    unit_key: tuple[t.UnitName, int],
    race_config: RaceConfig,
) -> list[t.EquipmentName]:
    """Return the Unit Fixtures the given unit may buy.

    One Model able to carry it is enough, because that is what a purchase
    needs to reach — a Fixture requiring `type:Tinkerer` is on offer to a Unit
    with a Tinkerer in it, however few of its Models that is.
    """
    _, unit = _resolve_unit(army, unit_key=unit_key)
    return [
        equipment_name
        for equipment_name, cfg in race_config.equipment.items()
        if cfg.cost is not None
        and cfg.upgrade_all
        and any(
            _satisfies_requires(cfg.requires, model=model, race_config=race_config)
            for model in unit.models
        )
    ]


@dataclass(frozen=True)
class ArmyViolation:
    """One thing an Army asks its Race for that the Race does not offer.

    Referential legality against the catalogue, never game balance — an Army's
    Points are the designer's business (ADR 0036). Carries the location and the
    prose separately so `spf lint armies` can put them in its own columns while
    `str()` still reads as the sentence `spf army show` prints.
    """

    location: str
    """Dotted path into the Army's JSON, e.g. `units.0.models.2`."""

    context: str
    """The holder the message is about, e.g. `Unit 'squad', model 'archer'`."""

    message: str

    def __str__(self) -> str:
        """Render the violation as one prose sentence."""
        return f"{self.context}: {self.message}"


def validate_army(army: ArmyList, *, race_config: RaceConfig) -> list[str]:
    """Return all rule violations in the army. Empty list means the army is valid."""
    return [
        str(violation) for violation in army_violations(army, race_config=race_config)
    ]


def army_violations(army: ArmyList, *, race_config: RaceConfig) -> list[ArmyViolation]:
    """Return every referential violation in `army`, located within its JSON."""
    errors: list[ArmyViolation] = []
    for unit_index, unit in enumerate(army.units):
        for i, team_model in enumerate(unit.models):
            location = f"units.{unit_index}.models.{i}"
            default_model_name = unit.config.models[i]
            # Validate model replacement
            if default_model_name not in {team_model.name, team_model.config.replaces}:
                errors.append(
                    ArmyViolation(
                        location=location,
                        context=f"Unit '{unit.name}'",
                        message=(
                            f"model '{team_model.name}' cannot replace "
                            f"'{default_model_name}' (not in its replaces list)"
                        ),
                    )
                )
            # Validate equipment upgrades sequentially: check each upgrade against
            # a partial model containing only the *prior* upgrades. This mirrors the
            # build-time upgrade() semantics and prevents an upgrade from being counted
            # against its own slot requirement.
            for j, equip_key in enumerate(team_model.upgrades):
                equip = race_config.equipment[equip_key]
                context = f"Unit '{unit.name}', model '{team_model.name}'"
                if equip.cost is None:
                    errors.append(
                        ArmyViolation(
                            location=location,
                            context=context,
                            message=(
                                f"equipment '{equip_key}' has no cost"
                                " and cannot be used as upgrade"
                            ),
                        )
                    )
                else:
                    partial_model = ArmyModel(
                        name=team_model.name,
                        config=team_model.config,
                        upgrades=team_model.upgrades[:j],
                        nick=team_model.nick,
                    )
                    failed = _unsatisfied_groups(
                        equip.requires, model=partial_model, race_config=race_config
                    )
                    if failed:
                        remaining = _remaining_slots(
                            partial_model, race_config=race_config
                        )
                        detail = "; ".join(
                            _format_failed_group(g, remaining_slots=remaining)
                            for g in failed
                        )
                        errors.append(
                            ArmyViolation(
                                location=location,
                                context=context,
                                message=(
                                    f"equipment '{equip_key}'"
                                    f" requires not satisfied: {detail}"
                                ),
                            )
                        )
    return errors
