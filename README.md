# Talent Market Scout

See [WRITEUP.md](WRITEUP.md) for the architecture, human-in-the-loop design, failure modes and next steps.

A LangGraph + LangChain agent that turns a hiring request such as "Data Analyst, Bangalore" into a
short market brief built from real job postings on Adzuna.

- If the request is vague, it pauses and asks up to 3 questions, for at most 2 rounds. After that it stops only if
  there is still no role or the country is unsupported; otherwise it carries on and notes the assumption.
- Before any search it pauses so you can approve the job titles. In live mode you can also edit them.
- Gemini calls a search tool and Python runs every approved title, then removes duplicates and irrelevant
  titles.
- If too few are left, it searches related titles, at most twice.
- It reports demand, salary and skills, and writes the brief as Markdown and JSON.

**Python computes every number, confidence tag and outlook label. The model reads text and writes
sentences.** Numbers in the model's sentences are checked against the computed figures.

## Data source

All postings, salaries and counts in the briefs come from the [Adzuna](https://www.adzuna.com) API.
Adzuna is credited as the source: every brief carries the line "Data source: Adzuna
(https://www.adzuna.com). Jobs by Adzuna.", and the web page shows "Jobs by Adzuna" under the results and
in the sidebar, linked to Adzuna's site for the country (adzuna.in, adzuna.com or adzuna.co.uk).

The raw Adzuna responses are **not** published in this repository. The two folders that hold them,
`tests/fixtures/*.json` and `local_fixtures/`, are git-ignored.

## The graph

```mermaid
graph TD
    start([start]) --> parse_request
    parse_request -. clear .-> plan_search
    parse_request -. vague .-> clarify
    parse_request -. model down .-> stop([end])
    clarify["clarify (pauses for the user)"] --> merge_answers
    merge_answers -. still vague, rounds left .-> clarify
    merge_answers -. clear, or 2 rounds used .-> plan_search
    merge_answers -. cannot continue .-> stop
    plan_search --> approve_plan
    approve_plan["approve_plan (pauses for the user)"] --> fetch_postings
    fetch_postings -. "bad Adzuna keys, or no saved data in replay" .-> stop
    fetch_postings -.-> process_postings
    process_postings -. too few, retry allowed .-> broaden_search
    broaden_search --> fetch_postings
    process_postings -.-> analyse_market
    analyse_market --> write_brief
    write_brief --> export
    export --> stop
```

Both pauses use `interrupt()` and `Command(resume=...)` with a `MemorySaver` checkpointer. The same
`thread_id` must be used to resume. The checkpoint lives in memory, so it is lost if the program exits.
Each pause says which it is (`"type": "clarify"` or `"approve_plan"`).

**Approving the search titles.** `approve_plan` comes after `plan_search` and before any Adzuna call.

- **Live mode:** reply `ok` (or nothing) to keep the titles, or give new ones. Python cleans them: no
  blanks or duplicates, the role stays first, at most 3, at most 60 characters each, with at least one
  English letter or digit. If nothing usable is left, the planned titles are kept. After an edit the
  title filter uses only the approved titles.
- **Saved (replay) mode:** you can only approve. Python ignores any other reply.
- Titles added by the retry search are **not** sent for approval. The brief's run notes say so.
- `run_fixtures.py` and `make_samples.py` approve automatically.

## State

Every node reads this shared state and returns only the fields it changes. Fields marked **append**
use an `operator.add` reducer, so a retry adds to the list instead of replacing it.

| Group | Fields |
|---|---|
| Request | `user_query`, `role`, `location`, `country`, `currency`, `seniority`, `remote` |
| Clarify | `is_clear`, `questions`, `answers`, `clarify_rounds` |
| Stop | `stop_reason` (set when the run cannot continue) |
| Plan | `search_titles`, `title_keywords`, `target_count` |
| Postings | `raw_postings` (append), `searches` (append), `postings`, `data_quality` |
| Retry | `tried_titles`, `retry_count` |
| Analysis | `demand`, `salary`, `skills` |
| Output | `brief`, `markdown` |
| Notes | `run_notes` (append), `errors` (append) |

## Setup

Built and tested with **Python 3.14.11** on Windows. Other versions have not been tried.

```powershell
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env          # macOS/Linux: cp
```

Fill in the keys in `.env`. **Replay mode (the default) needs only `GOOGLE_API_KEY`.** The two Adzuna
keys are needed only for live mode.

| Key | Where to get it |
|---|---|
| `ADZUNA_APP_ID` | developer.adzuna.com |
| `ADZUNA_APP_KEY` | developer.adzuna.com |
| `GOOGLE_API_KEY` | aistudio.google.com/apikey |

`.env` is git-ignored. Never commit it. `LIVE_ACCESS_CODE`, also in `.env.example`, is for the web page
only and is explained under [Web page](#web-page).

The model is `gemini-3.1-flash-lite`, with `gemini-3.5-flash` as fallback, both at temperature 0.
`LLM_MODEL` and `LLM_FALLBACK_MODEL` override them. All model setup is in `scout/llm.py`.

## Run

```powershell
python run_fixtures.py                        # two briefs from tests/fixtures/ if present, never calls Adzuna
python main.py "Data Analyst, Bangalore"      # replay mode unless ADZUNA_MODE=live
python main.py "Engineer, Texas"              # asks questions, then asks you to approve the titles
```

Briefs are saved in `output/`.

### Replay and live mode

**Replay** (the default) never contacts Adzuna. It reads saved responses from `tests/fixtures/` and then
`local_fixtures/`. Both are git-ignored, so **a fresh clone has no saved data**. Replay can only run
searches that have a saved response. A search without one is reported; if none of the planned searches
has one, the run stops and says what can run.

Gemini is still needed. Without `GOOGLE_API_KEY`, `main.py` and the page stop with a message saying the
language model is unavailable. In replay mode every Gemini reply is cached in `raw_cache/llm/`, so a
repeated run gives the same result without asking again. Delete that folder to ask the model again.
Live mode never uses this cache.

**On a fresh clone** there is nothing to replay: the page shows no example buttons and says that no saved
responses are present, and `run_fixtures.py` prints the same reason for each search. To get briefs, add
your own Adzuna keys and use live mode. Every live response is saved in `raw_cache/`. The tests run
without any saved data, and `samples/` shows the two finished briefs.

**Live** mode calls Adzuna:

```powershell
$env:ADZUNA_MODE = "live"          # macOS/Linux: export ADZUNA_MODE=live
python main.py "Data Analyst, Bangalore"
Remove-Item Env:ADZUNA_MODE        # back to replay
```

In live mode every response is cached in `raw_cache/`, and a cached request costs no call.
Search plans are cached in `raw_cache/plans/`, so the same request searches the same titles.
Delete that folder to plan again.

The web page also has a live mode switch, which can be locked with an access code (see
[Web page](#web-page)). The access code does not apply to `main.py` or the other scripts.

### Call limits

The account used for this project has only 25 Adzuna calls, so Python enforces two limits in
`scout/adzuna.py`:

- `RUN_LIMIT = 6` calls in one run.
- `DEV_HARD_STOP = 17` calls in total, counted in `.adzuna_calls.json`. This keeps 8 in reserve.

**To use the reserve** for a live demonstration, set `DEV_HARD_STOP = 25` (the account limit) in
`scout/adzuna.py`. The counter is local: a fresh clone starts at zero and does not know what the
account has already used.

**Why at most 2 retries:** a timeout, HTTP 429 or 5xx is retried twice (waiting 1, then 2 seconds).
Every attempt counts as a call. With 3 attempts, one failing search costs at most half of a run's 6
calls, so another search can still succeed. A 401 or 403 is never retried.

## Failure handling

| Failure | Behaviour |
|---|---|
| Timeout, 429, 5xx | 2 retries, then recorded; the run continues with what it has |
| 401, 403 or missing Adzuna keys | the run stops with a configuration error |
| Other Adzuna errors | recorded and shown in the brief's warnings |
| Model down while reading the request or answers | the run stops with a clear message |
| Model down later | a limited brief: searches the role only, marks skills unavailable, uses Python's wording |
| One analysis section fails | the other sections still appear; the brief says which is unavailable |
| Unsupported country or no role after 2 rounds | the run stops and says why |
| Replay: none of the planned searches has saved data | the run stops and names the searches that can run |

## Confidence tags

These are **my own heuristics**, not a statistical guarantee.

| Tag | Rule |
|---|---|
| High | 30 or more postings behind it, covering at least half the sample |
| Medium | 10 to 29 postings, or less than half the sample, or anything read from the cut-off descriptions |
| Low | fewer than 10 postings, or any claim about change over time |

30 is a common minimum for a fairly stable median. Below 10, one posting moves a percentage by more
than 10 points. A salary figure drops one level if one employer supplies more than half of the
salaries, and the brief then also shows the median without that employer. Skills are reported as
"limited", with no top-skill list, if under a quarter of postings name any skill or the top skill
appears only once.

## Hiring outlook

Also **my own heuristics**, with cut-offs chosen after looking at only two searches.

| Label | Meaning | Rule, applied in this order |
|---|---|---|
| Competitive | cannot judge | fewer than 10 postings retrieved, or no total from Adzuna |
| Hard to fill | very heavy, recent demand | 10,000+ total matches, 60%+ from the last 30 days, and many employers |
| Favourable | little hiring activity | (under 200 total matches or under 30% recent) and few employers |
| Competitive | employers after the same profile | everything else |

"Few employers" means fewer than 15 distinct employers retrieved, or the top 3 holding 70% or more.
Pay level and rare skills are **not** used: there is no benchmark for "usual" pay, and the
descriptions are too short to judge rarity.

## Samples

| Folder | Request | What it shows |
|---|---|---|
| `samples/clear_request/` | Data Analyst, Bangalore | no questions; the title approval |
| `samples/ambiguous_request/` | Engineer, Texas, answered "Software Engineer" and "Austin" | both pauses: questions, then title approval |

Each holds `brief.md`, `brief.json` (with the posting IDs behind the numbers) and `run.md`
(questions, answers, title approval, planned titles, live calls spent). They were made from live responses on
12 December 2026 (2 and 3 calls), then rebuilt from those saved responses after filter fixes and again when the title approval was added.
Those responses are not in the repository, so the samples cannot be rebuilt from a clone.

`python make_samples.py` rehearses both runs in replay and saves them in `output/rehearsal/`. It answers
"Software Engineer" and "Austin". On a fresh clone both runs stop with "no saved data".
In live mode it writes to `samples/` and **spends calls** for anything not cached.

## Web page

```powershell
streamlit run app.py
```

It opens at http://localhost:8501. Type a request (or click an example), answer any questions, approve the search titles, then read the
brief and download it as JSON or Markdown. The sidebar shows the mode, the Adzuna calls used and the supported
countries.

The example buttons, the sentence under them and the suggested answers are read from the saved files that
are present. With no saved files (a fresh clone), there are no example buttons and replay mode cannot run
a search.

In replay mode:

- A request with no saved search is refused at once, without running the agent.
- When a saved request pauses with questions, a suggested answer appears under each box. It comes from a
  saved search plan whose searches are all saved, or otherwise from the request's own saved search.
  Clicking it only fills the box; you still press Submit. Any other answer is refused before the agent
  resumes.

"New search" clears the page. Live mode shows no suggestions and accepts any request.

At the title approval, live mode shows an edit box (one title per line) and an **Approve** button. Replay
mode shows the titles and the button only.

### Live switch and access code

The sidebar has a live mode switch. It starts in the mode set by `ADZUNA_MODE` and applies only to
your own browser session. In live mode every run can spend calls.

- **`LIVE_ACCESS_CODE` not set:** the switch works without a code, and the sidebar says that live mode
  is open.
- **`LIVE_ACCESS_CODE` set** (environment, `.env` or Streamlit secrets): the page starts in replay and
  the switch is disabled until the code is entered.

**Set the code before putting the page anywhere others can reach it**, and make it long: the page does
not limit how often a code can be tried. `.streamlit/config.toml` limits the page to this computer. It
is meant for one person at a time: the per-run call counter is shared by all open tabs.

## Tests

```powershell
python -m pytest
```

The tests fake the model, block the network and use made-up postings, so they spend no Adzuna calls and
need no keys.

On a fresh clone two tests are skipped, because they need saved Adzuna responses that are not in the
repository: `test_suggested_answers_give_the_full_saved_result` (needs `local_fixtures/`) and
`test_fresh_clone_only_offers_what_works` (needs `tests/fixtures/`).

## Project layout

| File | What it holds |
|---|---|
| `app.py` | the web page |
| `main.py` | the terminal runner |
| `scout/graph.py`, `routing.py`, `state.py` | the graph, the routers, the shared state |
| `scout/nodes.py`, `schemas.py` | parse, clarify, merge and plan; Pydantic models |
| `scout/tools.py`, `adzuna.py`, `fetch.py` | the search tool, the Adzuna client, the fetch node |
| `scout/processing.py`, `broaden.py` | cleaning and filtering; the retry search |
| `scout/analysis.py`, `brief.py`, `report.py` | numbers; the brief; Markdown and JSON export |
| `scout/llm.py`, `plan_cache.py` | model setup; saved search plans |
| `scout/approve.py` | the title approval pause and the cleaning of an edited list |
| `scout/mode.py` | whether this run is live or replay |
| `scout/replay.py` | what replay can run with the saved files, and the suggested answers |
| `run_fixtures.py`, `make_samples.py` | briefs from the saved responses; the two samples |
| `tests/`, `samples/` | tests; the two sample briefs |

## Known limitations

**Data**
- One source (Adzuna), and only one page of up to 50 results per title.
- Descriptions are **cut at 500 characters**, so skills are often incomplete or limited.
- Adzuna gives **no salary period**; salaries are assumed to be annual.
- **Predicted salaries are excluded**, so often fewer than half of postings have a usable salary.
- Results are not sorted by date. They are the ones Adzuna returned first, so "posted in the last
  7 days" describes the sample, not the market.
- Some postings are **adverts** rather than jobs, for example "We're Hiring Engineers at ZipRecruiter!".

**Processing**
- The last duplicate rule (same company, title, location and description) is a heuristic.
- The title filter is by words. It drops some relevant titles ("UI Engineer" for "Software
  Engineer") and keeps some loose ones ("Data Scientist, Product Analytics" for "Data Analyst").
- Whether a request is vague is mostly the model's judgement. Python only forces a question for a
  missing role or location and the bare words engineer, developer, analyst and manager.
- A second round of questions can repeat one you have already answered.

**Output**
- The number check compares **digits only**. It cannot catch a number written in words, or a correct
  number described wrongly.
- The hiring outlook is a **rule of thumb**. Postings show advertised demand, not how many candidates
  exist or how long hiring takes.
- **Supported countries: in, us, gb.** Only `in` and `us` have been run with real data.
