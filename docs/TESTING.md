# Talent Market Scout: flow and verification

Tested locally in Chrome on 15 December 2026 (IST) using Gemini and live Adzuna results. Counts are snapshots of the returned postings, not market totals. The saved [Bengaluru](../samples/clear/brief.json) and [Texas](../samples/ambiguous/brief.json) sample files are separate runs; counts can differ.

## What happens on a run

1. **Assess.** Resolve role, geography, currency, and constraints. If the scope is ambiguous, pause with a targeted question. The answer resumes the same LangGraph thread; two unresolved answers stop the run before search planning.
2. **Plan, fetch, and analyse.** Search the agreed market, deduplicate by posting ID, and filter for relevance. The target is 30 relevant ads. If the sample falls short, the graph can try two more queries. Malformed or unrelated postings do not count toward the target.
3. **Build the brief.** Compute demand, skills, and pay coverage from the relevant postings. The JSON maps findings to supporting posting IDs. A proposed salary band requires five comparable observations from at least two named employers. Thin evidence is labelled rather than filled in.

See the [architecture write-up](../WRITEUP.md) for the graph and state design.

## What the live checks found

| Scenario | Observed result |
| --- | --- |
| Ambiguous scope: **Engineer, Texas** → **I’m not sure** twice | Asked for clarification twice, then stopped: “Role or market still unclear after two answers.” No brief. The automated test also asserts no jobs-tool calls before the stop. |
| Clear scope: **Data Analyst, Bengaluru** | Went straight to a brief. In the initial browser run, 42 of 50 retrieved postings were relevant, across 37 named employers; 14 dated ads were posted within the past seven days. The brief included demand and skills. |
| Sparse pay: the same **Data Analyst, Bengaluru** run | Five of 42 relevant ads disclosed any pay; only one was comparable as annual pay. The app displayed that observation with low confidence and withheld a recommended band. |
| Sparse market: **Museum Textile Conservator, Bar Harbor, Maine, USA** | Three attempts returned zero relevant ads. The brief noted that the 30-ad target was missed and withheld a salary band and lead skills. Pay coverage was N/A. The current empty-sample rule is covered by the automated checks below. |
| Invalid location: **Data Analyst, Zorbovia City, USA** → specify Texas and prohibit widening | Asked for the state, then stopped with a search-planning error. No brief or unrelated postings were shown. The error should be more specific about the unsupported location. |
| Unusual title: **Intergalactic Moon Cheese Inspector, Austin, Texas, USA** | Asked for the industry or discipline. This probe stopped at clarification; it does not demonstrate completed search behaviour. |
| Successful resume: **Engineer, Texas** → **Software engineer, Texas statewide, United States** | Resumed the paused browser run and returned 37 relevant ads across 22 named employers. Three comparable pay observations were not enough for a salary band. |

## Browser evidence

The clear and ambiguous samples were rerun against the updated app. Bengaluru again went straight to its brief: **42 relevant ads, 37 named employers, one comparable pay observation**, no salary band. Texas paused, accepted “Civil engineer roles across Texas, statewide. Include all seniority levels,” and returned **47 relevant ads across 25 named employers**. Six comparable pay observations still did not produce a salary band because the comparable sample did not span two named employers.

| Browser capture | What to look for |
| --- | --- |
| [Bengaluru: direct brief](evidence/bengaluru-direct.jpg) | Demand and skills are present; no salary band is suggested. |
| [Texas: clarification](evidence/texas-clarification.jpg) → [resumed brief](evidence/texas-resumed.jpg) | A discipline is requested before the graph completes the statewide run. |
| [Bar Harbor, earlier version](evidence/sparse-market.jpg) | The capture documents the three searches and N/A pay coverage. It predates the three-label outlook rule. |
| [Unresolved scope](evidence/clarification-stopped.jpg) | The initial browser run stopped after two vague answers. |
| [Invalid location](evidence/invalid-market.jpg) | The initial browser run stopped instead of widening to unrelated listings. The message is generic. |

## Automated checks

```sh
uv run --locked python -m unittest discover -s tests -q
```

The suite includes 19 tests. These use controlled model and provider responses to check graph routing, same-thread resume, the retry cap, irrelevant results, first-fetch and partial-result failures, pay thresholds, and CLI exports. The outlook checks enforce exactly three allowed values in the JSON schema and exercise the employer and recency thresholds.

For zero matches, the JSON and Markdown use **Competitive** with the reason “Low confidence. This is a planning assumption because the sample contains no relevant ads.” The suite also checks the reasons for a small sample and a single advertiser.

## Hosted smoke test

The [production Vercel link](https://talent-market-scout-eta.vercel.app) opened without an account or cookies. Separate anonymous HTTPS requests verified that Texas paused for the engineering discipline, then resumed to a brief with 47 relevant ads across 25 named employers. A repeat submission of the consumed ticket was rejected. Bengaluru went directly to a brief with 42 relevant ads across 37 named employers and one comparable pay observation.
