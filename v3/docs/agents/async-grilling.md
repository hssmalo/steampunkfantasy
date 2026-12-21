# Async grilling on a GitHub issue

An **async grilling** runs `/mattpocock-skills:grill-with-docs` with a GitHub
issue standing in for the chat. The agent posts each round of questions as
issue comments. The people who own the decisions (often the issue author, not
the person running the agent) answer them on the issue when they have time.
Each round can be a new session, so the issue itself holds the whole state:
nothing an agent needs to resume lives anywhere else.

**Run one only when the human asks for it.** By default a grilling is held in
the chat, with the human who started it, even when the grilling is about an
issue (`/grill-with-docs Issue 263`). Naming an issue only says what to grill
about, not where to ask the questions.

The grilling skill's rules all still apply: design tree, frontier, rounds,
recommendations worded so that "yes" accepts them, facts looked up by the agent
rather than asked for, and nothing implemented until the human confirms. This
doc covers only what changes when the conversation is an issue thread.

## Comment kinds

Every comment an agent posts starts with a heading that says what kind it is.
A resuming agent tells the kinds apart by these headings:

| Heading | Posted | Holds |
|---|---|---|
| `## 🔥 Grilling session: how this works` | once, before round 1 | how to answer, a pointer to this doc, and the **facts** gathered from the code |
| `### Round N · QM: <title>` | one per question | context, options and a `➡️` recommendation |
| `## Round N settled` | at the start of each later round | a table of each question in that round and its decision |
| `## ✅ Summary of shared understanding: please confirm` | once, when the frontier is empty | decisions, glossary changes, ADRs and an implementation outline |

Any other comment is from a person: answers or discussion.

**Question numbers never restart.** Round 2 continues from the last question of
round 1, so `Q7` means one question for the life of the issue.

**GitHub issue comments can't be threaded.** People answer in a new comment,
starting each answer with its number (`Q3: yes`, `Q4: B`, `Q11: A, because …`),
and one comment may answer many questions. "yes" accepts the recommendation, a
letter picks an option, and anything else is free text to interpret. A question
left unanswered stays open.

## Starting a session (round 1)

1. Load `/mattpocock-skills:grill-with-docs`, and read what `domain.md`
   requires (`GLOSSARY.md` and the ADRs for the area).
2. Read the issue (`gh issue view <n> --comments`) and gather the **facts** the
   questions will rest on: where the feature lives in the code, the data that
   exercises it, and where the glossary or ADRs contradict the code. Spend the
   legwork here. Every fact you find is a question nobody has to answer.
3. Post the **how-this-works** comment. It needs:
   - for people: the answer format above, and that "yes" accepts a
     recommendation;
   - for agents: "Follow `docs/agents/async-grilling.md`";
   - the facts from step 2, with file paths, so that later sessions start
     from them instead of re-deriving them.
4. Post the round, **one comment per question**, with
   `gh issue comment <n> --body-file <file>`. Write the bodies to the
   scratchpad first, because heredoc-quoted `--body` mangles backticks and
   tables. Before posting, check every count and name you quote against the
   code. To fix a posted comment, use
   `gh api --method PATCH repos/<owner>/<repo>/issues/comments/<id> -F body=@<file>`.
5. Stop. Tell the human the round is posted and wait.

## Resuming (every later round)

1. Load the skill and read the issue the same way. For the new answers only,
   filter on `createdAt` past your last comment and drop your own headings:
   `gh issue view <n> --json comments --jq '.comments[] | select(.createdAt > "<ts>") | select((.body | test("^(## |### Round)")) | not) | .body'`.
2. Match each answer to its question by number. When an answer goes against
   the recommendation or leaves something ambiguous, settle it in the
   `Round N settled` table by writing down the reading you chose, so a person
   can correct it.
3. Act on what is settled: update `GLOSSARY.md` the moment a term is resolved.
   Do it in the working tree, uncommitted, and ask the human where it should be
   committed. Do any side task an answer asks for (for example, file the split
   issue). Offer an ADR as its own question when domain-modeling's three
   conditions hold.
4. Recompute the frontier and post `## Round N settled`, then the next round's
   questions. Facts found while working out the new questions go into the
   question that needs them.
5. When the frontier is empty, post the **summary** instead and ask for a
   `Confirmed` reply. Implementation waits for that reply.

## After confirmation

The usual next step is an implementation plan in `.scratch/` (see
`workflow.md`) for another session to run. Writing the plan means reading the
code more closely than the grilling did, so it often turns up questions
nobody asked. Write each one into the plan as an open point with a
recommendation, and tell the human. Don't settle it silently. Leave the
uncommitted glossary edits as a patch in `.scratch/` that the plan tells the
implementing session to apply in its worktree.
