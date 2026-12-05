"""Tests for the rule that every Spawn a Race declares is spawned by something."""

from spf.lint import spawns
from spf.schemas.race import RaceConfig, SpawnConfig
from tests.conftest import (
    InstallRegistry,
    spawning_race,
    summoning_registry,
    synthetic_race,
    synthetic_unit,
)


def _unspawned() -> RaceConfig:
    """Build a Race declaring a Spawn of a Mob that no record spawns."""
    return synthetic_race(
        units={
            "squad": synthetic_unit(),
            "mob": synthetic_unit(name="Mob", cost=None),
        },
        spawns={"stray": SpawnConfig(unit="mob")},
    )


def test_a_spawn_something_spawns_is_not_reported(
    install_registry: InstallRegistry,
) -> None:
    registry = install_registry(summoning_registry())

    assert spawns.orphan_spawns(spawning_race(), registry) == []


def test_a_spawn_nothing_spawns_is_reported(
    install_registry: InstallRegistry,
) -> None:
    # Printed with an empty Spawned by cell, it would read as a Unit that never
    # enters play.
    registry = install_registry(summoning_registry())

    assert spawns.orphan_spawns(_unspawned(), registry) == ["stray"]
