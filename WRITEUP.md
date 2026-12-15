# From a hiring request to a market brief

The first question is whether the market is defined tightly enough to search. “Engineer, Texas” leaves two decisions open. “Civil engineer, statewide in Texas” resolves both. The location matters as much as the title because changing either one changes the salary comparison.

## Graph and state

`assess → plan → fetch → analyse → brief` is the direct path. An ambiguous request routes from `assess` to `clarify` and then back to `assess`. After analysis, fewer than 30 relevant ads sends the run back to `plan` with the previous queries and observed count. The third search ends the loop. Counting after relevance filtering prevents an unrelated but populous result page from ending the search early.

The state keeps the original request, resolved market, clarification exchange, query history, postings and readings keyed by source ID, retrieval notes, and final brief. The keys let overlapping searches share evidence. Gemini sees only newly fetched listings in each analysis batch.

## Why pause inside the graph?

The clarification node calls `interrupt()` with one to three questions. The CLI displays them and passes `Command(resume=answer)` on the same thread. The checkpointer restores the state, including earlier answers. Question generation happens in the preceding node because LangGraph re-enters the interrupted node on resume. Two unresolved answers end the run with an explanation. An in-memory saver suits a single CLI session.

## What gets delegated

Gemini resolves the request, selects arguments for a bound LangChain jobs tool, judges relevance, and extracts explicit skills in batches of 20. Python validates each returned ID, verifies skill wording against the snippet, and counts a normalised skill once per posting. It computes pay statistics across the combined sample. This prevents a small final batch from receiving the same weight as a full one. Pydantic defines one brief that both renderers consume.

## Where the brief can be wrong

A truncated ad can omit a mandatory skill or the period for a salary. That reduces coverage and can favour employers that write detailed listings. Recruiters can repost one vacancy under multiple IDs. The outlook estimates competition from recent ads and employer breadth. With fewer than five relevant ads or fewer than two named employers, the brief uses “Competitive” as a low-confidence planning assumption. Sparse listings alone cannot tell us whether hiring will be easy or difficult.

In the Texas run, six postings had comparable pay and every one came from Jobot. Computing their middle 50% is valid as a description of those ads. Recommending it as a statewide salary band would give one advertiser too much weight. The brief therefore requires two named employers before recommending a band.

With more time, the first addition would be an evaluation set of roles reviewed by a recruiter. Comparing relevance decisions, missed salary disclosures, and outlook labels against those judgments would show which heuristic actually merits changing.
