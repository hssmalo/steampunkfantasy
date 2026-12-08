"""Resolved Army data structure — the fully self-contained top-level type."""

from dataclasses import dataclass, field

from spf.armies.unit import Unit
from spf.schemas import type_aliases as t


@dataclass(frozen=True)
class Army:
    """A player's fully resolved force.

    All equipment configs are embedded in Unit/Model descendants.
    No race_config is needed after construction.
    """

    race: t.RaceName
    nick: str
    units: list[Unit]
    spawn_names: dict[str, str] = field(default_factory=dict)
    """What each of the Race's Spawns is printed as, keyed by its key."""

    def cost(self) -> t.Cost:
        """Return the total cost of all units in this army."""
        return sum((unit.cost() for unit in self.units), t.Cost())
