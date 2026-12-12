# Talent Market Scout Agent: write-up

## Architecture
Talent Market Scout is a LangGraph agent (Python, Gemini, Adzuna Jobs API). It takes a hiring request such as "Data Analyst, Bangalore", fetches real job postings, and writes a market brief in JSON and Markdown.

Flow: understand the request, ask questions if it is ambiguous, plan job-title searches, let the user approve them, fetch postings, clean and filter them, broaden the search (at most twice) if there are too few, analyse demand, salary, employers and skills, then write the brief.

**AI and Python split.** Gemini handles language: reading the request, suggesting title variations, extracting skills, wording the insights. Python handles everything that must be consistent: API calls, search and call limits, de-duplication, counts, median and middle-50% salary, skill counts (once per posting). The `search_jobs` tool is bound to the model, but Python decides when it runs and enforces the limits. A check confirms that numbers in the written insights match the calculated ones. Each insight gets a High, Medium or Low confidence label from fixed rules on sample size and data coverage. The Favourable / Competitive / Hard to fill outlook is a Python rule of thumb, not a prediction.

## Human-in-the-loop
If a request is too broad ("Engineer, Texas"), the graph pauses with `interrupt()` and asks 1 to 3 questions. The answers resume the same run with `Command(resume=...)` on the same `thread_id`, with a `MemorySaver` checkpointer holding the state. After two rounds it stops with an explanation only if there is still no role, or the country is unsupported or unknown; otherwise it carries on and records the assumption in the brief. In my sample I answered "Software Engineer" and "Austin". 

A second pause, `approve_plan`, comes before any Adzuna call: the user sees the planned job titles and approves them. In live mode they can edit the list, and Python cleans it (the role stays first, at most 3 titles) and searches every approved title. In saved mode the titles can only be approved. Titles added later by the retry search are not re-approved, and the brief says so. The Streamlit page shows both pauses.

## Failure modes
- **API limits:** the free Adzuna account has 25 test calls. I use a local cache, a persistent call counter with a hard stop, at most 6 calls per run, retries only for 429, 5xx and timeouts, and a saved-examples mode. Live search can be locked behind an access code.
- **Model unavailable:** a clear message, not a crash, and a fallback model.
- **Too few postings:** two broadening attempts, then a brief that says so, with lower confidence.
- **Messy data:** duplicates are removed by job ID, URL, then company + title + location + description (this can merge two real openings). Title filtering is conservative and can drop valid titles.
- **Adzuna limits:** descriptions are cut at 500 characters, so skill confidence is capped at Medium. There is no salary period, so salaries are treated as annual and the brief says so. Predicted salaries are excluded. Results are not sorted by date, so "recent" describes the retrieved sample, not the whole market. One employer can dominate the salary data; the brief warns about this.
- The outlook measures advertised demand, not candidate supply or time to hire.

## What's next
Sort by posting date, run searches in parallel, use a persistent checkpointer, remember user preferences, and support more countries with better salary-period detection.

## Samples
| Scenario | Input | Result |
|---|---|---|
| Clear | Data Analyst, Bangalore | 58 postings, 53 employers, median INR 900,000 |
| Ambiguous | Engineer, Texas | 2 questions asked; 128 postings |

The saved Adzuna responses behind these samples are not in the repo, so a fresh clone cannot replay them; live mode needs your own Adzuna keys.

## Data source
All postings, salaries and counts come from the Adzuna API. Adzuna is credited as the source in every brief and on the web page. [Jobs by Adzuna](https://www.adzuna.com).