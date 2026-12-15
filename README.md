# Talent Market Scout

Turn a hiring request into a market brief backed by live Adzuna postings. The agent pauses when the role or market is ambiguous, resumes on the same run, and exports a Markdown brief and supporting JSON.

**Reviewer shortcuts:** [Open the live demo](https://talent-market-scout-eta.vercel.app) · [Run locally](#browser-demo) · [Architecture write-up](WRITEUP.md) · [Test results and screenshots](docs/TESTING.md)

| Recorded sample | What it demonstrates | Output |
| --- | --- | --- |
| Data Analyst, Bengaluru | A clear request goes directly to search | [Markdown](samples/clear/brief.md) · [JSON](samples/clear/brief.json) |
| Engineer, Texas | The graph asks for a discipline, then resumes with the answer | [Markdown](samples/ambiguous/brief.md) · [JSON](samples/ambiguous/brief.json) |

## Run locally

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), get a [Gemini key](https://aistudio.google.com/api-keys) and register an [Adzuna application](https://developer.adzuna.com/). From the repository root, run:

```sh
uv sync --locked --python 3.11
cp -n .env.example .env
```

Set the three credentials in `.env`. The default model is `gemini-3.1-flash-lite`. Commands below read that file for the lifetime of the process.

### Browser demo

```sh
uv run --locked --env-file .env python -m scout.web
```

Open <http://127.0.0.1:8765>. Start with **Engineer, Texas**, then answer **Civil engineer roles across Texas, statewide** to see the pause and resume. Try **Data Analyst, Bengaluru** for the direct path. The browser can download both brief formats. Restarting the server clears paused runs.

### Command line

```sh
uv run --locked --env-file .env python -m scout "Data Analyst, Bengaluru, India"
uv run --locked --env-file .env python -m scout "Engineer, Texas"
```

For the second example, answer with the discipline and geographic scope you want to study. Each run gets a fresh directory under `runs/`. The CLI prints the brief and writes `brief.md` and `brief.json`. Choose a new output directory for each run.


## Reading a brief

The reported volume is the number of relevant, distinct Adzuna IDs in the retrieved pages. Each JSON insight lists its supporting IDs. Look them up in `sources` for the listing link, employer, observed skill wording, and any salary calculation. The search date, queries, exclusions, and clarification exchange appear in the run notes or clarification history.

The target is 30 relevant postings. Each search reads one page of up to 50 results. A thin sample triggers up to two more searches for the same market. A failed first fetch exits with an error. A later failed fetch produces a partial brief from the available evidence. Isolated malformed listings are counted and skipped.

**Salary.** A provider-identified advertised salary counts toward disclosure. A comparable salary also needs an identifiable amount, currency and period in the listing text. Python takes the midpoint of each eligible range, then computes the median and inclusive quartiles over all midpoints. Hourly figures use 2,080 hours per year. Monthly figures use 12 months. Five comparable postings spanning at least two named employers are required for a proposed salary band. Unsupported formats and currencies reduce coverage.

**Confidence.** High requires 20 supporting ads, medium requires five. For the pay comparison, at least 50% or 20% of the sample must also have comparable pay, respectively. For recency, the coverage check uses dated ads. Lower support or coverage earns low confidence. These are reporting thresholds for the observed sample.

**Hiring outlook.** Each brief gives one label and a one-line reason. Apply these rules in order.

| Evidence | Outlook |
| --- | --- |
| Fewer than five relevant ads or fewer than two named employers | Competitive, flagged as a low-confidence planning assumption |
| At least ten named employers and 15 ads posted in the past seven days | Hard to fill |
| At least four named employers or five ads posted in the past seven days | Competitive |
| All other samples | Favourable |

These thresholds estimate demand. The feed supplies no applicant counts. When a search finds zero relevant ads, the reason states that explicitly and pay coverage is N/A.

## Verification

```sh
uv run --locked python -m unittest discover -s tests -v
```

Tests use local substitute model and tool responses while running the actual StateGraph, interrupt, resume command, checkpointer, and CLI renderer. Live runs require provider access. Provider limits, geographic coverage and posting contents can change.

## Known limitations

- An in-memory checkpoint supports interactive resume while the process is running. Closing the terminal ends the session.
- Each live run retrieves at most 150 raw results. Analysis can accept larger inputs and the tests exercise 201 postings. Search ranking and Adzuna coverage influence every finding.
- Descriptions are snippets. Relevant skills and salary units can be absent. The pay parser recognises a limited set of explicit formats. Different Adzuna IDs can still describe one vacancy.
- A posting indicates employer demand. It gives little direct evidence about the available talent pool or time to hire.

[Architecture and decisions](WRITEUP.md) · [Adzuna search documentation](https://developer.adzuna.com/docs/search)

## Hosting on Vercel

The Vercel endpoint uses the same LangGraph workflow as the local demo. Keep `GEMINI_API_KEY`, `ADZUNA_APP_ID`, and `ADZUNA_APP_KEY` in server-side Production environment variables. Enable the Vercel system environment variables and connect an Upstash Redis instance that supplies `UPSTASH_REDIS_REST_URL` and `UPSTASH_REDIS_REST_TOKEN` (the Vercel integration aliases `KV_REST_API_URL` and `KV_REST_API_TOKEN` also work).

Paused runs expire after 30 minutes. A clarification ticket is single-use. The hosted demo limits requests to 12 per client per hour and 60 total per 24-hour window, counting start and resume requests. If storage is unavailable the demo refuses new live requests rather than bypassing those limits. Local CLI and browser setup do not require Redis.
