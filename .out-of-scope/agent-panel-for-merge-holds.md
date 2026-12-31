# An agent panel that votes on merge holds

Magi Squad does not let a panel of agents release a merge hold, and does not collect votes from one. The proposal was two fresh sessions, one Claude and one Codex, that each judge the risk a hold names and vote `release` or `developer`. A hold would have been released only when both voted `release`. #242 proposed a trial first, in which the votes were only counted.

## Why this is out of scope

**It released too few holds.** The idea was replayed on 2026-12-25 on finished pull requests of this repository, before anything was built. The bar, set before the runs, was 10 of 20 real holds. Codex voted to release 5, so the pair could not reach it, and Claude was not run on them.

**Codex's votes did not tell a planted problem from the same change without it.** In 8 pairs of the same pull request, one with a planted problem and one without, Codex voted `developer` all 16 times. Claude judged only the 8 with a planted problem and voted to release 3 of them. No planted problem got two votes to release, but only because Codex released none of these pull requests, planted problem or not.

**The question can be answered earlier.** For most of the held pull requests, the Task already required the Developer's review. That there is something to decide is then known before the work starts, so the question can be asked and answered then.

## Limits of the evidence

- No member judged a case more than once.
- The changes without a planted problem were not free of faults. In 7 of its 15 votes for the Developer on the real holds, and in 6 of the 8 pairs, Codex's main reason was a likely real defect, by one agent's judgement. Finding defects is the job of the review, but those votes were not empty caution.
- 8 of the 20 real holds still held a line saying that the change waits for the Developer's review. On those, Codex released 1. On the other 12, it released 4.
- The replay used finished pull requests. No live pull request was judged.
- Two of the 8 planted cases still held a clue to the planted problem.

## What is done instead

[#257](https://github.com/MagiLand/magi-squad/issues/257): the Developer decides about lasting effects when the Task is approved. [#259](https://github.com/MagiLand/magi-squad/issues/259): a trial compares each hold with those decisions. Both were open when this record was written. #259 was closed later without a trial, see [the record](comparing-holds-with-decisions.md).

## When to look at this again

When new models tell a planted problem from the same change without it in a replay like this one, and holds that no earlier decision covers are still frequent.

## Prior requests

- [#242](https://github.com/MagiLand/magi-squad/issues/242): "Trial: an agent panel votes on merge holds"
