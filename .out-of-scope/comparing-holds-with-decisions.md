# Comparing merge holds with earlier decisions

Magi Squad does not have the Reviewer compare each merge hold with what the Developer has already decided. [#259](https://github.com/MagiLand/magi-squad/issues/259) proposed a trial: for each held review, the Reviewer would list the lasting effects that it finds in the change and mark each one as `covered` by a decision or as `new`. The trial would only have counted. Later, a hold whose effects are all covered could have stopped waiting for the Developer.

## Why this is out of scope

**There is almost nothing here that it could release.** Under the proposal, the Developer still looks at every changed guard, which is a check that the agents' work must pass, a condition for a review or a merge, or what an agent may do. The idea was replayed on 2026-12-31 on eight held pull requests of this repository, and each of them changes a guard. Even a perfect comparison would have released none of them.

**It would add questions.** Codex compared the eight finished pull requests with their real Tasks, twice each. In 11 of these 16 runs it called at least one effect `new`, 54 in all, although the Developer had released all eight. Only two of the eight came out as fully covered both times.

**Most of those questions belong before the work.** 32 of the 54 were about choices that the Task lists under "Settled by triage". Whether such a choice has a lasting effect can be asked when the Task is approved.

The replay does not show that the comparison fails. In 10 of 10 cases it noticed an effect whose decision had been removed from the Task. The reason is what it would save, not what it can find.

## Limits of the evidence

- In three more cases the Task still described the effect, but only as triage's own choice. Codex caught one of them and missed one, and the third can be argued.
- The bar for these 13 cases, set before the runs, was to catch all of them, and three misses would have failed it. The result lies in between, so the Developer decided.
- The bar for the 16 runs was at least 8 without a false question, which is one that a decision already answers. By one agent's grades 14 met it. When every grade that can be argued counts against the run, 7 did.
- The 13 cases come from the same eight pull requests, and each ran once.
- Codex made the comparison alone, not at the end of a full review. No live pull request was judged.

## What is done instead

[#257](https://github.com/MagiLand/magi-squad/issues/257): the Developer decides about lasting effects once, when the Task is approved (§3.8 of the specification). Every merge hold still waits for the Developer.

## When to look at this again

When the Developer decides that some changed guards no longer need their look before the merge. Then a comparison has holds that it can release.

## Prior requests

- [#259](https://github.com/MagiLand/magi-squad/issues/259): "Trial: compare each merge hold with the decisions already made"
