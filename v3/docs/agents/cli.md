# The `spf` CLI

The `spf` CLI reads race definitions from TOML files in `races/` and
validates/displays them. Use it to inspect units, models, and equipment.

> **Note:** Not all TOML files in `races/` are valid — some still use a legacy
> format. Run `uv run spf race list` to get the list of currently valid TOML
> files.

```console
uv run spf --help
uv run spf race show goblin  # Validates TOML file, here races/goblin.toml

# List all things (units, models, equipment)
uv run spf race things goblin

# See all details for a given unit, model, or equipment
uv run spf race show goblin units.goblin_infantry
uv run spf race show goblin models.goblin_infantry
uv run spf race show goblin equipment.goblin_bow
```

## Specials

One row per Special in the Registry, prefixed with a **UMAR** column — `U`nit,
`M`odel, `A`ssault, `R`ange — at four fixed positions, so a Special declaring
several Slots is marked in each. Rows are one logical line each, which makes the
output greppable.

```console
# Every Special: UMAR, identifier and signature, then the effect (or its todo)
uv run spf special list
uv run spf special list --slot range   # only Specials declaring `range`
uv run spf special list | grep poison

# One Special in full: the rule itself, then its Instances across every race
uv run spf special show ork_reroll
```

`spf special show` is the read-one-rule half of the pair: a labeled block with
the record's full text — effect, flavor, example, variables, places, see-also,
version overlays and any open `todo` — and, under an `Instances` heading, every
place a race actually uses it. A race holding no Instance of it is not listed.

`spf rules specials` is a different command for a different reader: it validates
the registry and dumps the raw records, and is the sibling of the six other
`spf rules <registry>` commands. `spf special list` is the reader-facing
overview. Keep them separate.

## Assets

Generating, refining, and promoting Assets. Candidates are addressed by
**Lineage** — a dotted 1-based index that both `--from` and `--pick` take.

```console
# What's left? One row per Target, with its Asset status and Candidate count.
# Omit the race to cover every validating race; --kind narrows to one kind.
uv run spf assets list goblin
uv run spf assets list goblin --candidates   # expand rows into Lineages

# Generate Candidates for a race, or one unit of it (--count, --seed)
# --env and --profile select the ComfyUI Environment and Profile
uv run spf assets image goblin
uv run spf assets image goblin goblin_infantry
uv run spf assets image goblin --env cloud --profile krea2
# -> candidates/goblin/images/goblin_infantry.{1,2,3}.png

# Cover several Targets at once. At most one selector may be given.
uv run spf assets image goblin --all       # the race and every unit
uv run spf assets image goblin --missing   # every Target with no Asset yet

# Refine one Candidate by applying a Correction to it. The Correction is the
# whole prompt, verbatim; results land under the derived name <NAME>.<LINEAGE>.
# --env and --profile also apply to refine (image only).
uv run spf assets refine goblin image goblin_infantry --from 2 \
    "make the hat brass instead of leather"
# -> candidates/goblin/images/goblin_infantry.2.{1,2,3}.png

# Refinements chain, because the result is itself a Candidate
uv run spf assets refine goblin image goblin_infantry --from 2.1 "..."
# -> ...goblin_infantry.2.1.{1,2,3}.png

# Promote exactly one Candidate into the committed store
uv run spf assets promote goblin image goblin_infantry --pick 2.1
# -> assets/goblin/images/goblin_infantry.png
```

Refinement needs a refine Workflow authored for the resolved Environment and
Profile (`--env` / `--profile`, or the config defaults); see
`workflows/README.md`. It is available only for kinds whose Service implements
it — currently image alone.

## Damage simulator

A Monte Carlo balancing aid: how a Damage table plays out on one Unit over time.
`--start` gives a starting state, and the run plays Agony Phases until
Continuing Damage ends; `--incoming` adds hits landing in each of the first
`--incoming-rounds` Rounds (default 5). `--help`
documents the grammar both take. What a run does, Round by Round, is explained
in [`docs/damage_simulator.md`](../damage_simulator.md).

```console
# One landed d6, a Bleed[4] and +2 Future Damage
uv run spf sim damage dwarf.dwarf_infantry --start "d6, bleed=4, future=2"

# A d6-2 lands in each of 6 Rounds, and the run stops after Round 6
uv run spf sim damage ogre.main_engine --incoming "d6-2" --incoming-rounds 6 --max-rounds 6

# Reproduce a report, or compare without resistance
uv run spf sim damage dwarf.dwarf_infantry --start d6 --seed 7 --no-resistance

# The same damage on every Unit of a Race, one line each
uv run spf sim damage-race ork --start "d6, bleed=4"

# The same damage on every Unit of an Army, each at its bought Loadout
uv run spf sim damage-army showcase/dwarf --start d6
```

The Unit's Damage tables print above the report, with the text the parser
skipped colored red. The parser behind it is best-effort. Its **Not simulated**
table lists every row or note text it could not follow, with how often a run reached it — read that
before trusting a figure.
