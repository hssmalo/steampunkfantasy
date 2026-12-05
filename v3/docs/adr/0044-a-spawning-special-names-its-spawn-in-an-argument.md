# A spawning Special names its Spawn in an argument, not its prose

A **Spawn** Special or **Not Yet Dead** Instance names the **Spawn** it spawns in
`args.spawn`, as the bare key of one of its Race's own `[spawns]`:

```toml
[[units.giant_snake_cavalry.specials.spawn]]
args.spawn = "tiny_snake"
text = "At start of battle, place a hidden tiny snake in the same hex."
```

The argument is required, and `text` holds only the placement prose. The rule
prints it through its **Signature**, `[{spawn}]`, by the Spawn's name rather
than its key: `Spawn: [Tiny Snake]. At start of battle, …`.

## Why not a prefix on the prose

A key written at the front of `text` (`tiny_snake: At start …`) is data that has
to be parsed back out of prose. It prints as the key, which is not a word a
player knows, and the reader and the validator have to agree where it ends. An
argument is already the place an Instance keeps its values (ADR 0024), and the
load gate already checks that a required one is present.

## Why a bare key, not a Ref

A Spawn is declared in a Race file, not in a registry under `rules/`, so it has
no `<namespace>.<id>` to point at, and two Races may use the same key for
different Spawns. The registry gate therefore checks only that the value is a
key, and the race schema checks that the key is one of that Race's `[spawns]`,
because that is where the Race's Spawns are visible.

## Why a variable type of its own

The variable is declared `{ type = "spawn" }`, not `"str"`. Code recognizes a
Spawn argument by how its rule declares it, not by the argument's name or by a
list of spawning Special ids. The load check, the Race Overview's **Spawned
by** index and the `orphan-spawn` lint all find Spawns the same way, and a new
rule that spawns needs only the declaration.

## Spawning Specials may use Variants

A Variant is shared prose, and shared prose can't carry a different key for
each Instance. With the key in an argument the prose no longer needs one, so a
spawning Special draws on its rule's Variants like any other Special
([ADR-0032](0032-a-variant-is-shared-instance-prose.md)). A `{spawn}` placeholder in
that prose prints the Spawn's name, without a link: the Signature on the same
line already links to it.

## Where the name links to

In the Race Overview, the name in the Signature links to the Spawn's row in the
Spawns table. That is a catalogue link, not a Rule Link, so it is kept under
`--no-rules` as well. The name's span carries the address `spawn.<key>`, which is
not a registry namespace, and only the Race Overview resolves it. The Army
Reference, the console rules view and `spf special show` have no Spawns table,
so they print the name without a link. An Army keeps its Race's Spawn names
when it is resolved, so the Army Reference still needs no `race_config`.

## Consequences

- Two Spawns of one Race that would print under the same name are a load error.
  A Spawn's optional `name` tells them apart, and the message says so.
- A Spawn that no Instance names is a lint finding (`orphan-spawn`). Nothing in
  the data contradicts itself more plainly than a Spawn that is never spawned
  ([ADR-0038](0038-prose-rules-fire-only-where-the-data-contradicts-itself.md)).
