"""Check that every Spawn a Race declares is spawned by something.

A Spawn is a Unit that enters play because some record spawns it, so one that
nothing names is the data contradicting itself (ADR 0038). Deleting or renaming
the last source would otherwise leave it behind silently, printed with an empty
Spawned by cell.
"""

from spf.registry import Registry
from spf.schemas.race import RaceConfig, holder_spawns


def orphan_spawns(race: RaceConfig, registry: Registry) -> list[str]:
    """Return the key of every Spawn no Special of the Race names, in order."""
    named = {
        spawn_key
        for spawn_keys in holder_spawns(race, registry).values()
        for spawn_key in spawn_keys
    }
    return [key for key in race.spawns if key not in named]
