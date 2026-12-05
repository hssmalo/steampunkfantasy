"""Tests for the Army Reference product: build_reference() and the CLI."""

import re
from dataclasses import fields
from pathlib import Path

import pytest

from spf.armies import io
from spf.armies.army import Army
from spf.armies.model import Model
from spf.armies.unit import Unit
from spf.frontends.cli.render import ARMY_RULES, RenderOpts, render_army_rules
from spf.prose import LinkedText, Span, linked_prose
from spf.render import render, rules_reference
from spf.render.army_rules import UnitEntry, build_reference
from spf.render.art import art_src
from spf.render.formats import get_format
from spf.render.images import no_image
from spf.render.specials import SpecialLine
from spf.schemas.race import (
    AssaultConfig,
    EquipmentAssaultConfig,
    EquipmentConfig,
    ModelConfig,
    OrdersConfig,
    RaceConfig,
    ShakenConfig,
    Stacker,
    UnitConfig,
    UnitStatModifierConfig,
)
from spf.schemas.race import (
    EquipmentRangeConfig as RangeConfig,
)
from spf.schemas.special import SpecialInstance, Specials
from spf.schemas.type_aliases import ModelType
from tests.conftest import (
    COUNTDOWN,
    InstallRegistry,
    spawning_race,
    summoning_registry,
    synthetic_army,
    synthetic_equipment,
    synthetic_race,
    synthetic_registry,
    synthetic_unit,
)
from tests.render.conftest import ART, FakeLookup

_ASSAULT = AssaultConfig(
    strength=[1, 0, 0, 0],
    strength_die="4+",
    deflection=[1, 0, 0, 0],
    deflection_die="4+",
    damage="d4",
    ap=0,
)


def _model(  # noqa: PLR0913  test fixture covers every ModelConfig field under test
    *,
    name: str = "Soldier",
    equipment: list[EquipmentConfig] | None = None,
    assault: AssaultConfig = _ASSAULT,
    model_specials: Specials | None = None,
    nick: str | None = None,
    types: list[ModelType] | None = None,
    note: str = "",
) -> Model:
    config = ModelConfig(
        race="elf",
        name=name,
        equipment_limit=[],
        equipment=[],
        type=types or ["Infantry"],
        assault=assault,
        cost=None,
        specials=model_specials or {},
        note=note,
    )
    return Model(
        name=name,
        config=config,
        default_equipment=[],
        upgrade_equipment=equipment or [],
        nick=nick,
    )


def _unit(  # noqa: PLR0913  test fixture covers every UnitConfig field under test
    *,
    models: list[Model] | None = None,
    name: str = "Squad",
    size: str = "Small",
    shaken: ShakenConfig | None = None,
    armor: list[int] | None = None,
    unit_specials: Specials | None = None,
    nick: str | None = None,
    note: str = "",
) -> Unit:
    resolved_models = models or [_model()]
    config = UnitConfig(
        race="elf",
        name=name,
        models=[m.name for m in resolved_models],
        size=size,
        shaken=shaken
        or ShakenConfig(
            speed="slow", movement_order=["-", "-", "flee"], fire_order="No weapons"
        ),
        orders=OrdersConfig(),
        armor=armor,
        specials=unit_specials or {},
        note=note,
        damage_tables={
            "Regular": {
                "rows": ["1: Fine", "2: Dead"],
                "notes": ["Stay calm"],
            }
        },
    )
    return Unit(name=name, config=config, models=resolved_models, nick=nick)


def _army(*units: Unit, nick: str = "Test", race: str = "elf") -> Army:
    return Army(race=race, nick=nick, units=list(units))  # ty: ignore[invalid-argument-type]


# --- build_reference: basic Unit/Model shape --------------------------------


def test_build_reference_basic_unit_and_model_fields() -> None:
    unit = _unit(
        armor=[10, 8, 6, 4],
        unit_specials={"evasion": [SpecialInstance(args={"N": 4})]},
    )

    reference = build_reference(_army(unit, nick="The Iron Claws"), stem="test")

    assert reference.stem == "test"
    assert reference.nick == "The Iron Claws"
    assert reference.race == "elf"
    (unit_entry,) = reference.units
    assert unit_entry.name == "Squad"
    assert unit_entry.count == 1
    assert unit_entry.size == "Small"
    assert unit_entry.model_summary == ["1x Soldier"]
    assert unit_entry.types == ["Infantry"]
    assert unit_entry.armor == [10, 8, 6, 4]
    assert unit_entry.points == unit.cost().to_points()
    assert unit_entry.shaken_speed == "slow"
    assert unit_entry.shaken_movement == ["-", "-", "flee"]
    assert unit_entry.shaken_fire == "No weapons"
    assert unit_entry.specials == [
        SpecialLine("Evasion", LinkedText((Span("[4+]"),)), "rule-special-evasion")
    ]
    assert unit_entry.damage_tables == [
        (
            "Regular",
            [("1", linked_prose("Fine")), ("2", linked_prose("Dead"))],
            [linked_prose("Stay calm")],
        ),
    ]
    (model_entry,) = unit_entry.models
    assert model_entry.name == "Soldier"
    assert model_entry.equipment_summary == []


def _equip(
    *,
    name: str = "Rifle",
    range_config: RangeConfig | None = None,
    unit_stats: UnitStatModifierConfig | None = None,
    note: str = "",
) -> EquipmentConfig:
    return EquipmentConfig(
        race="elf",
        name=name,
        requires=[],
        range=range_config,
        unit=unit_stats,
        note=note,
    )


def test_build_reference_equipment_summary_counts_rangeless_equipment() -> None:
    rifle = _equip(name="Rifle")
    grenade = _equip(name="Grenade")
    unit = _unit(models=[_model(equipment=[rifle, rifle, grenade])])

    reference = build_reference(_army(unit), stem="test")

    (unit_entry,) = reference.units
    (model_entry,) = unit_entry.models
    assert model_entry.equipment_summary == ["2x Rifle", "1x Grenade"]
    assert model_entry.equipment == []


def test_build_reference_ranged_equipment_gets_sub_entry() -> None:
    musket = _equip(
        name="Clockwork Musket",
        range_config=RangeConfig(
            range=24,
            angle=[True, False, False, False],
            damage="d6",
            ap=2,
            specials={"sniper": [SpecialInstance(text="Choose the model")]},
        ),
    )
    unit = _unit(models=[_model(equipment=[musket])])

    reference = build_reference(_army(unit), stem="test")

    (unit_entry,) = reference.units
    (model_entry,) = unit_entry.models
    assert model_entry.equipment_summary == ["1x Clockwork Musket"]
    (equip_entry,) = model_entry.equipment
    assert equip_entry.name == "Clockwork Musket"
    assert equip_entry.range == 24
    assert equip_entry.angle == [True, False, False, False]
    assert equip_entry.damage == "d6"
    assert equip_entry.ap == 2
    assert equip_entry.specials == [
        SpecialLine(
            "Sniper", LinkedText((Span("Choose the model"),)), "rule-special-sniper"
        )
    ]


def test_build_reference_rangeless_equipment_gets_no_sub_entry() -> None:
    rifle = _equip(name="Rifle")
    unit = _unit(models=[_model(equipment=[rifle])])

    reference = build_reference(_army(unit), stem="test")

    (unit_entry,) = reference.units
    (model_entry,) = unit_entry.models
    assert model_entry.equipment == []


def test_build_reference_dedups_identical_ranged_equipment_within_a_model() -> None:
    range_config = RangeConfig(
        range=24, angle=[True, False, False, False], damage="d6", ap=2
    )
    musket_a = _equip(name="Musket", range_config=range_config)
    musket_b = _equip(name="Musket", range_config=range_config)
    unit = _unit(models=[_model(equipment=[musket_a, musket_b])])

    reference = build_reference(_army(unit), stem="test")

    (unit_entry,) = reference.units
    (model_entry,) = unit_entry.models
    assert model_entry.equipment_summary == ["2x Musket"]
    (equip_entry,) = model_entry.equipment
    assert equip_entry.name == "Musket"


# --- build_reference: dedup identical Models within a Unit ------------------


def test_build_reference_collapses_identical_models_within_a_unit() -> None:
    elite = _model(name="Elite Infantry", types=["Infantry", "Elite"])
    grunt = _model(name="Infantry")
    unit = _unit(models=[elite, grunt, grunt, elite])

    reference = build_reference(_army(unit), stem="test")

    (unit_entry,) = reference.units
    assert unit_entry.model_summary == ["2x Elite Infantry", "2x Infantry"]
    assert unit_entry.types == ["Infantry"]
    assert [m.name for m in unit_entry.models] == ["Elite Infantry", "Infantry"]


def test_build_reference_types_is_empty_when_models_share_nothing() -> None:
    walker = _model(name="Trooper", types=["Bio", "Infantry", "Walking"])
    wagon = _model(name="Wagon", types=["Vehicle", "Mechanical", "Tracked"])

    reference = build_reference(_army(_unit(models=[walker, wagon])), stem="test")

    (unit_entry,) = reference.units
    assert unit_entry.types == []


def test_build_reference_keeps_distinct_model_upgrades_separate() -> None:
    plain = _model(name="Soldier")
    upgraded = _model(name="Soldier", equipment=[_equip(name="Rifle")])
    unit = _unit(models=[plain, upgraded])

    reference = build_reference(_army(unit), stem="test")

    (unit_entry,) = reference.units
    assert len(unit_entry.models) == 2


# --- build_reference: dedup identical Units, points -------------------------


def test_build_reference_collapses_identical_units_with_count() -> None:
    unit_a = _unit(name="Infantry")
    unit_b = _unit(name="Infantry")

    reference = build_reference(_army(unit_a, unit_b), stem="test")

    assert len(reference.units) == 1
    (unit_entry,) = reference.units
    assert unit_entry.count == 2
    assert unit_entry.points == unit_a.cost().to_points()


def test_build_reference_keeps_distinct_units_separate() -> None:
    unit_a = _unit(name="Infantry", size="small")
    unit_b = _unit(name="Archer", size="small")

    reference = build_reference(_army(unit_a, unit_b), stem="test")

    assert len(reference.units) == 2
    assert all(u.count == 1 for u in reference.units)


def test_build_reference_army_points_counts_duplicate_units() -> None:
    unit_a = _unit(name="Infantry")
    unit_b = _unit(name="Infantry")

    reference = build_reference(_army(unit_a, unit_b, nick="Test"), stem="test")

    assert reference.points == unit_a.cost().to_points() + unit_b.cost().to_points()


# --- build_reference: Nicks in the entry names and the collapse key ---------


def test_build_reference_unit_nick_replaces_the_catalogue_name() -> None:
    unit = _unit(name="Infantry", nick="Da Lads")

    reference = build_reference(_army(unit), stem="test")

    (unit_entry,) = reference.units
    # A Nick replaces the catalogue name outright — no parenthetical.
    assert unit_entry.name == "Da Lads"


def test_build_reference_model_nick_replaces_the_catalogue_name() -> None:
    unit = _unit(models=[_model(name="Infantry", nick="Grubnak")])

    reference = build_reference(_army(unit), stem="test")

    (unit_entry,) = reference.units
    assert unit_entry.model_summary == ["1x Grubnak"]
    assert [m.name for m in unit_entry.models] == ["Grubnak"]


def test_build_reference_unit_image_still_addressed_by_toml_key() -> None:
    lookup = FakeLookup(ART)

    build_reference(
        _army(_unit(name="infantry", nick="Da Lads")), stem="test", image_for=lookup
    )

    # Nicking never changes how an Asset is addressed.
    assert ("elf", "infantry") in lookup.calls


def test_build_reference_un_nicked_units_still_collapse() -> None:
    units = [_unit(name="Infantry") for _ in range(3)]

    reference = build_reference(_army(*units), stem="test")

    (unit_entry,) = reference.units
    assert unit_entry.count == 3


def test_build_reference_differently_nicked_units_do_not_collapse() -> None:
    units = [_unit(name="Infantry", nick=nick) for nick in ("A", "B", "C")]

    reference = build_reference(_army(*units), stem="test")

    assert [u.name for u in reference.units] == ["A", "B", "C"]
    assert all(u.count == 1 for u in reference.units)


def test_build_reference_same_nicked_units_collapse() -> None:
    units = [_unit(name="Infantry", nick="Boyz") for _ in range(2)]

    reference = build_reference(_army(*units), stem="test")

    (unit_entry,) = reference.units
    assert unit_entry.name == "Boyz"
    assert unit_entry.count == 2


def test_build_reference_nicked_model_splits_from_identical_squadmates() -> None:
    grunt = _model(name="Infantry")
    named = _model(name="Infantry", nick="Grubnak")
    unit = _unit(models=[named, grunt, grunt])

    reference = build_reference(_army(unit), stem="test")

    (unit_entry,) = reference.units
    assert unit_entry.model_summary == ["1x Grubnak", "2x Infantry"]
    assert [m.name for m in unit_entry.models] == ["Grubnak", "Infantry"]


# --- build_reference: resolved assault, not raw config ----------------------


def test_build_reference_model_assault_is_resolved_not_raw() -> None:
    stacking_rifle = _equip(name="Rifle")
    stacking_rifle = stacking_rifle.model_copy(
        update={
            "assault": EquipmentAssaultConfig(
                strength=Stacker(add=[1, 0, 0, 0]),
                damage=Stacker(replace="d8"),
                ap=Stacker(add=1),
                specials={"ork_reroll": [SpecialInstance(args={"N": 3})]},
            )
        }
    )
    model = _model(equipment=[stacking_rifle])
    unit = _unit(models=[model])

    reference = build_reference(_army(unit), stem="test")

    (unit_entry,) = reference.units
    (model_entry,) = unit_entry.models
    resolved = model.assault()
    assert model_entry.assault_strength == list(resolved.strength)
    assert model_entry.assault_strength == [2, 0, 0, 0]
    assert model_entry.assault_strength_die == resolved.strength_die
    assert model_entry.assault_damage == "d8"
    assert model_entry.assault_ap == 1
    assert model_entry.assault_specials == [
        SpecialLine("Ork Reroll", LinkedText((Span("[3]"),)), "rule-special-ork-reroll")
    ]


def test_the_reference_has_no_place_for_orders() -> None:
    # Orders are printed on the Order Cards, not in an Army Reference, so the
    # view model has nowhere to put them.
    assert "orders" not in {field.name for field in fields(UnitEntry)}


# --- CLI: render army-rules end-to-end (drives the real templates) ---------

DEMO_ARMY = "demo"


def test_render_army_rules_markdown_names_the_army_and_its_units(
    tmp_path: Path,
) -> None:
    # Expectations are read off the Army being rendered, so an edit to the
    # committed corpus moves both sides together (ADR 0033).
    army = io.load_army(DEMO_ARMY)
    out = tmp_path / "demo.md"
    render_army_rules(DEMO_ARMY, opts=RenderOpts(format="markdown", out=out))

    text = out.read_text(encoding="utf-8")
    assert army.nick in text
    assert army.race in text
    for unit in army.units:
        assert unit.display_name in text


def test_render_army_rules_missing_army_exits_nonzero(tmp_path: Path) -> None:
    out = tmp_path / "missing.md"
    with pytest.raises(SystemExit) as excinfo:
        render_army_rules("no-such-army", opts=RenderOpts(format="markdown", out=out))

    assert excinfo.value.code == 1
    assert not out.exists()


# --- build_reference: Image Assets on the view-model ------------------------


def test_build_reference_populates_images_from_the_injected_lookup() -> None:
    image = Path("/assets/goblin/images/art.png")
    lookup = FakeLookup(image)

    reference = build_reference(
        _army(_unit(name="Squad"), race="goblin"),
        stem="test",
        image_for=lookup,
    )

    assert reference.race_image == image
    assert [unit.image for unit in reference.units] == [image]


def test_build_reference_looks_images_up_by_toml_key_not_display_name() -> None:
    # The Target that addresses an Asset is the TOML key, which `Unit.name`
    # carries; `unit.config.name` is the display name shown in the document.
    lookup = FakeLookup(None)
    unit = _unit(name="Goblin Infantry")
    unit = Unit(name="goblin_infantry", config=unit.config, models=unit.models)

    build_reference(
        _army(unit, race="goblin"),
        stem="test",
        image_for=lookup,
    )

    assert lookup.calls == [("goblin", "goblin"), ("goblin", "goblin_infantry")]


def test_build_reference_leaves_images_none_when_there_is_no_art() -> None:
    reference = build_reference(
        _army(_unit()),
        stem="test",
        image_for=FakeLookup(None),
    )

    assert reference.race_image is None
    assert [unit.image for unit in reference.units] == [None]


# --- Templates: embedded Image Assets (drives the real templates) ----------


def test_army_rules_markdown_embeds_race_and_unit_images(tmp_path: Path) -> None:
    # Relative to the written document, not absolute: a root-absolute path
    # loses the share name when the file is opened across a UNC boundary,
    # such as `file://wsl.localhost/<distro>/...` (ADR 0017).
    art = tmp_path / "assets" / "art.png"
    reference = build_reference(
        _army(_unit(), race="goblin"), stem="test", image_for=FakeLookup(art)
    )

    out = render(
        ARMY_RULES,
        reference,
        fmt=get_format("markdown"),
        name="test",
        output_root=tmp_path,
    )

    text = out.read_text(encoding="utf-8")
    assert "![goblin](../assets/art.png)" in text
    assert "![Squad](../assets/art.png)" in text


def test_army_rules_markdown_embeds_site_urls_when_site_spelled(
    tmp_path: Path,
    site_base_url: str,  # noqa: ARG001
) -> None:
    # The Site publishes the art it references, so its HTML names a URL under
    # the site root rather than a path out of the deployed artifact (ADR 0040).
    art = tmp_path / "assets" / "goblin" / "images" / "art.png"
    reference = build_reference(
        _army(_unit(), race="goblin"), stem="test", image_for=FakeLookup(art)
    )

    out = render(
        ARMY_RULES,
        reference,
        fmt=get_format("markdown"),
        name="test",
        output_root=tmp_path,
        image_src=art_src,
    )

    text = out.read_text(encoding="utf-8")
    assert "![goblin](/site/art/goblin/art.png)" in text
    assert "![Squad](/site/art/goblin/art.png)" in text


def test_army_rules_markdown_emits_no_image_markup_without_art(
    tmp_path: Path,
) -> None:
    reference = build_reference(
        _army(_unit(), race="goblin"), stem="test", image_for=FakeLookup(None)
    )

    out = render(
        ARMY_RULES,
        reference,
        fmt=get_format("markdown"),
        name="test",
        output_root=tmp_path,
    )

    assert "![" not in out.read_text(encoding="utf-8")


def test_render_army_rules_no_images_omits_committed_art(tmp_path: Path) -> None:
    # The demo army's race has committed Unit art, so the default render does
    # embed images — `--no-images` is what removes them.
    with_art = tmp_path / "with-art.md"
    render_army_rules(DEMO_ARMY, opts=RenderOpts(format="markdown", out=with_art))
    assert "![" in with_art.read_text(encoding="utf-8")

    out = tmp_path / "no-art.md"
    render_army_rules(
        DEMO_ARMY, opts=RenderOpts(format="markdown", out=out, no_images=True)
    )

    assert "![" not in out.read_text(encoding="utf-8")


# --- Armor grants and notes: what a Special no longer carries ---------------


def test_unit_entry_armor_stacks_an_equipment_grant() -> None:
    shieldwall = _equip(
        name="ShieldWall",
        unit_stats=UnitStatModifierConfig(armor=Stacker(add=[5, 0, 0, 0])),
    )
    unit = _unit(armor=[3, 2, 1, 0], models=[_model(equipment=[shieldwall])])

    reference = build_reference(_army(unit), stem="test")

    (unit_entry,) = reference.units
    assert unit_entry.armor == [8, 2, 1, 0]


def test_unit_entry_armor_rejects_an_unusable_stacker() -> None:
    # Reachable only because the reference reads the stacked value: a data
    # error nothing consumes can never be caught.
    broken = _equip(
        name="ShieldWall",
        unit_stats=UnitStatModifierConfig(armor=Stacker(extend=[5, 0, 0, 0])),
    )
    unit = _unit(armor=[3, 2, 1, 0], models=[_model(equipment=[broken])])

    with pytest.raises(ValueError, match="cannot use 'extend' on unit armor"):
        build_reference(_army(unit), stem="test")


def test_unit_entry_carries_the_unit_note() -> None:
    unit = _unit(note="May not enter buildings")

    reference = build_reference(_army(unit), stem="test")

    (unit_entry,) = reference.units
    assert str(unit_entry.note) == "May not enter buildings"


def test_model_entry_carries_the_model_and_assault_notes() -> None:
    assault = AssaultConfig(
        strength=[1, 0, 0, 0],
        strength_die="4+",
        deflection=[1, 0, 0, 0],
        deflection_die="4+",
        damage="d4",
        ap=0,
        note="Fights on after losing a limb",
    )
    unit = _unit(models=[_model(note="Floats", assault=assault)])

    reference = build_reference(_army(unit), stem="test")

    (model_entry,) = reference.units[0].models
    assert str(model_entry.note) == "Floats"
    assert str(model_entry.assault_note) == "Fights on after losing a limb"


def test_model_entry_carries_the_note_of_a_rangeless_equipment() -> None:
    # An Equipment with no ranged profile gets no sub-entry of its own, so its
    # note is printed against the Model carrying it, labeled by Equipment.
    control = _equip(name="Remote Control", note="Grants no immunity")
    unit = _unit(models=[_model(equipment=[control, control])])

    reference = build_reference(_army(unit), stem="test")

    (model_entry,) = reference.units[0].models
    assert model_entry.equipment_notes == [
        ("Remote Control", linked_prose("Grants no immunity"))
    ]


def test_equipment_entry_carries_the_range_note() -> None:
    rifle = _equip(
        name="Ogre Rifle",
        range_config=RangeConfig(
            range=4,
            angle=[True, False, False, False],
            damage="d6",
            ap=1,
            note="Remember to track ammo.",
        ),
    )
    unit = _unit(models=[_model(equipment=[rifle])])

    reference = build_reference(_army(unit), stem="test")

    (equipment_entry,) = reference.units[0].models[0].equipment
    assert str(equipment_entry.note) == "Remember to track ammo."


# --- The Rules Reference in a standalone Army Reference (ADR 0029) ----------


def test_a_unit_line_links_into_the_rules_reference(tmp_path: Path) -> None:
    out = tmp_path / "demo.md"
    render_army_rules(DEMO_ARMY, opts=RenderOpts(format="markdown", out=out))

    text = out.read_text(encoding="utf-8")
    linked = re.findall(r"\*\*\[[^]]+\]\(#(rule-[^)]+)\)\*\*", text)
    assert linked
    # A link with no anchor to land on is worse than no link at all.
    for anchor in linked:
        assert f'<a id="{anchor}"></a>' in text


def test_cli_accepts_no_rules(tmp_path: Path) -> None:
    out = tmp_path / "demo.md"
    render_army_rules(
        DEMO_ARMY, opts=RenderOpts(format="markdown", out=out, no_rules=True)
    )

    text = out.read_text(encoding="utf-8")
    assert "Rules Reference" not in text
    assert "](#rule-" not in text


def test_an_army_with_no_specials_prints_no_empty_heading(tmp_path: Path) -> None:
    # An empty list is worse than none: the heading would promise entries the
    # document does not have.
    reference = build_reference(_army(_unit()), stem="bare", image_for=no_image)

    out = render(
        ARMY_RULES,
        reference,
        fmt=get_format("markdown"),
        name="bare",
        output_root=tmp_path,
    )

    assert reference.rules is not None
    assert reference.rules.entries == []
    assert "Rules Reference" not in out.read_text(encoding="utf-8")


# Armor granted by Equipment, a Holder `note`, and the `--no-rules` contract are
# properties of every Army, so they are built here rather than borrowed (ADR 0033).


def _synthetic_markdown(
    race: RaceConfig, tmp_path: Path, *, stem: str, rules: bool = True
) -> str:
    """Render a one-Unit Army of `race` as an Army Reference, and read it back."""
    army = synthetic_army(race).resolve(race)
    reference = build_reference(army, stem=stem, image_for=no_image, rules=rules)
    out = render(
        ARMY_RULES,
        reference,
        fmt=get_format("markdown"),
        name=stem,
        output_root=tmp_path,
    )
    return out.read_text(encoding="utf-8")


def test_the_rules_reference_prints_once_after_all_the_units(
    tmp_path: Path, install_registry: InstallRegistry
) -> None:
    install_registry(synthetic_registry(specials={"countdown": None}))
    race = synthetic_race(units={"squad": synthetic_unit(specials=COUNTDOWN)})

    text = _synthetic_markdown(race, tmp_path, stem="once")

    assert text.count(rules_reference.TITLE) == 1
    # One list per Army, and it comes after every Unit it serves (ADR 0029).
    assert text.index(rules_reference.TITLE) > text.rindex("Squad")


def test_no_rules_keeps_the_rules_reference_and_its_links_off_the_page(
    tmp_path: Path, install_registry: InstallRegistry
) -> None:
    # The opt-out's whole contract: with it, neither the list nor a link on a
    # Unit line reaches the page -- and without it, both do.
    install_registry(synthetic_registry(specials={"countdown": None}))
    race = synthetic_race(units={"squad": synthetic_unit(specials=COUNTDOWN)})

    with_rules = _synthetic_markdown(race, tmp_path, stem="rules")
    without_rules = _synthetic_markdown(race, tmp_path, stem="no-rules", rules=False)

    assert rules_reference.TITLE in with_rules
    assert "](#rule-special-countdown)" in with_rules
    assert "Rules Reference" not in without_rules
    assert "](#rule-" not in without_rules


def test_an_equipment_upgrade_raises_its_units_armor_and_prints_its_note() -> None:
    shieldwall = synthetic_equipment(
        name="Wheeled ShieldWall",
        upgrade_all=True,
        unit={"armor": {"add": [5, 0, 0, 0]}},
        note="Rolls with the Unit.",
    )
    race = synthetic_race(
        equipment={
            "knife": synthetic_equipment(name="Knife", cost=None, upgrade_all=None),
            "shieldwall": shieldwall,
        }
    )
    army_list = synthetic_army(race).equip_unit(
        ("squad", 0), equipment_name="shieldwall", race_config=race
    )

    reference = build_reference(
        army_list.resolve(race), stem="shieldwall", image_for=no_image
    )

    (unit_entry,) = reference.units
    # The Unit declares no armor of its own: every arc here is the grant.
    assert unit_entry.armor == [5, 0, 0, 0]
    (model_entry,) = unit_entry.models
    assert model_entry.equipment_notes == [
        ("Wheeled ShieldWall", linked_prose("Rolls with the Unit."))
    ]


def test_a_spawn_is_printed_by_its_name_without_a_link(
    install_registry: InstallRegistry,
) -> None:
    # An Army Reference has no Spawns section for the name to link to.
    install_registry(summoning_registry())
    race = spawning_race()

    reference = build_reference(synthetic_army(race).resolve(race), stem="test")

    (line,) = reference.units[0].specials
    assert str(line.text) == "[Stray Mob]. Nearby."
    assert all(span.anchor is None for span in line.text.spans)


_LINK = Span("it", ref="damage_type.poison", anchor="rule-damage-type-poison")


def _linked_army(install_registry: InstallRegistry) -> Army:
    """Field an Army with a Rule Link in a Unit's note and damage table."""
    install_registry()
    race = synthetic_race(
        units={
            "squad": synthetic_unit(
                note="See {it:damage_type.poison}.",
                damage_tables={
                    "Regular": {
                        "rows": ["1: {it:damage_type.poison}"],
                        "notes": ["{it:damage_type.poison}"],
                    }
                },
            )
        }
    )
    return synthetic_army(race).resolve(race)


def test_a_unit_note_carries_its_rule_link(install_registry: InstallRegistry) -> None:
    reference = build_reference(_linked_army(install_registry), stem="test")

    assert reference.units[0].note.spans == (Span("See "), _LINK, Span("."))


def test_a_damage_table_carries_its_rule_links(
    install_registry: InstallRegistry,
) -> None:
    reference = build_reference(_linked_army(install_registry), stem="test")

    ((_, rows, notes),) = reference.units[0].damage_tables
    assert rows[0][1].spans == (_LINK,)
    assert notes[0].spans == (_LINK,)


def test_no_rules_reference_leaves_a_rule_link_unanchored(
    install_registry: InstallRegistry,
) -> None:
    army = _linked_army(install_registry)

    reference = build_reference(army, stem="test", rules=False)

    assert reference.units[0].note.spans[1].anchor is None
    assert str(reference.units[0].note) == "See it."
