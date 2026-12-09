# Zoho Lead Router

A salesperson types a company name into a chat. About ten seconds later the
company is in Zoho CRM: website, phone and address filled in, an owner assigned,
and a note that says where each fact came from.

If the company might already be in the CRM under a slightly different name,
nothing is merged. A person gets a task to check it.

Demo, 75 seconds (sound on):

https://github.com/user-attachments/assets/1dd12c85-68f8-4f14-b2ca-88813f7815fe

## The problem

Adding a lead by hand means searching for the company, copying its website,
phone and address, checking whether someone already added it, and deciding who
owns it. Done many times a week, this produces duplicate records, notes that get
overwritten, and leads that sit without an owner.

## How a request is handled

```mermaid
flowchart TD
    A["Salesperson types a company name<br/>in Zoho Cliq"] --> B["Search the web for the company"]
    B --> C["AI reads the results and pulls out<br/>website, phone, address, industry<br/>each with its source page"]
    C --> D{"Is this company<br/>already in the CRM?"}
    D -->|"No"| E["Create the account<br/>assign an owner by region"]
    D -->|"Yes, clearly"| F["Fill in only the empty fields<br/>keep what people typed"]
    D -->|"Not sure"| G["Create a review task<br/>for a person"]
    E --> H["Add a research note with sources<br/>reply in the chat with a link"]
    F --> H
    G --> H
```

## The three outcomes

These are the three cases in the demo video, run on a free Zoho CRM account.

| The salesperson sends | What was already in the CRM | What happens |
|---|---|---|
| Centre In The Square | Nothing | **New account** with website, phone, address and owner, plus a note listing the sources |
| Bingemans | "Bingemans", with a note from a salesperson and no contact details | **Updated**: website, phone and address added. The salesperson's note is left as it was |
| Cambridge Memorial Hospital Foundation | "Cambridge Memorial Hospital", a different website | **Needs review**: similar names, different websites. A person gets a task instead of an automatic merge |

## What it will not do

- Overwrite a value that a person typed into the CRM.
- Merge two records when it is not sure they are the same company.
- Create a second record when the same company is sent again, or when a run is
  retried after an error.
- Fill in a fact without a source. If the search results do not make clear which
  company is meant, it reports "not found" instead of guessing.

When something fails (a rate limit, a timeout, an outage), it retries. If it
still fails, the request is kept on a failed list, an alert goes into the CRM,
and the same request can be sent again safely.

## The pieces

```mermaid
flowchart LR
    subgraph Zoho["Zoho, free plans"]
        Q["Zoho Cliq<br/>chat bot"]
        F["Zoho Catalyst<br/>small cloud function<br/>where the logic runs"]
        CRM[("Zoho CRM<br/>accounts, notes, tasks")]
    end
    W["Tavily<br/>web search"]
    G["Google Gemini<br/>reads the results"]
    Q -- "company name" --> F
    F -- "result and link" --> Q
    F --> W
    F --> G
    F -- "search, create, update" --> CRM
```

Everything runs on free plans: Zoho CRM, Zoho Cliq and Zoho Catalyst, plus the
free tiers of Tavily and Gemini. There is no server to look after. The same
logic also runs from a command line, which is how it is tested.

---

# Technical details

## Steps

| Step | What happens | How |
|---|---|---|
| 1. Research | Finds the company's website, phone, address, industry and a short description, with source links | Tavily web search, then Gemini returns strict JSON validated by Pydantic. The model may only use the numbered sources it is given; cited URLs, website and phone are checked in code |
| 2. Duplicate check | Compares the result with existing CRM accounts | Website domain first, then the name with legal suffixes removed (`cleanco`) and fuzzy similarity (`RapidFuzz`), then phone |
| 3. Decide | Clear match: update. No match: create. Uncertain: review | Rules below. Never merges automatically when unsure |
| 4. Write | Create, or update **only empty fields** (a value a person typed is never overwritten) and add a research note | Zoho CRM REST API v8. Creates go through Upsert keyed on Website |
| 5. Assign | Sets the owner of new accounts by region | `routing.json`, for example Ontario to one rep and the rest of Canada to another |
| 6. Failures | Retries temporary errors, logs every run, keeps a failed list and alerts | Exponential backoff on 429 and 5xx, a run ID on every log line, `retry-failed` command |

### Duplicate rules

For each existing account that shares the domain, a key word of the name, or the
phone ending, the first rule that applies wins:

1. Same website domain: **match**
2. Same phone and a similar name: **match**
3. Same name after cleaning ("Tim Hortons" = "Tim Hortons Inc."), and the two websites do not conflict: **match**
4. Same name but different websites (a franchise? a branch?): **review**
5. Similar name, for example one name contains the other: **review**
6. Same phone, different name: **review**

Exactly one match means update it. Two or more matches, or only "review" results,
mean a person decides. Shared platforms such as facebook.com or linktr.ee are
never treated as a company's domain.

### Safe to re-run

A retry never creates a second record:

- Research is cached per run ID, so a retry does not search or spend API credits again.
- The duplicate check runs again before any write, so a record created by an earlier half-finished attempt is found and updated.
- Creates use Zoho's Upsert keyed on Website as a second guard.
- The research note's title contains the run ID and is only added if it is missing.
- A review task is only added if no open task with the same subject exists.

## Pipeline internals

```mermaid
flowchart LR
    U[Salesperson types a company] --> R
    subgraph Router [lead_router - Python]
        R[Research<br/>Tavily + Gemini<br/>Pydantic-validated JSON] --> D[Duplicate check<br/>domain, cleanco name,<br/>RapidFuzz, phone]
        D -->|clear match| UP[Update empty fields<br/>+ note]
        D -->|no match| CR[Create via Upsert<br/>+ owner by region + note]
        D -->|uncertain| RV[Review task<br/>for a person]
    end
    UP --> Z[(Zoho CRM<br/>Accounts, Notes, Tasks)]
    CR --> Z
    RV --> Z
    Router -.-> L[Run log, review list,<br/>failed list + alerts]
```

Every external call goes through one retry helper: wait 1 s, 2 s, 4 s (plus a
little random jitter, or the server's `Retry-After`), up to 4 attempts. Bad data
or a missing permission is not retried; it goes straight to the failed list.

## Results on a free Zoho CRM account

Three accounts were seeded first (`tools/seed_demo.py`): "Tim Hortons" with no
website and a salesperson's note, "Conestoga College" with a website and an
industry, "Cambridge Memorial Hospital" with website cmh.org.

| Input | Result | Why |
|---|---|---|
| `Communitech` | **Created**, note with 4 sources | No similar account |
| `Tim Hortons Inc.` | **Updated** "Tim Hortons": filled website, phone, address. Kept the salesperson's description | Same name after removing "Inc." |
| `conestogac.on.ca` | **Updated**: filled phone and address. Kept the existing description and industry | Same website domain |
| `Cambridge Memorial Hospital Foundation` | **Review** task, no account written | Name contains an existing name but the website is different (cmhfoundation.ca vs cmh.org) |
| `Kitchener Public Library --simulate 503,503` | Two simulated 503s, retried after 1 s and 2 s, then **created** | Temporary errors are retried |
| `Grand River Conservation Authority --simulate fail` | **Failed** after 4 attempts, saved to the failed list, alert raised. `retry-failed` later **created** it, reusing the cached research. Running it a third time changed nothing | Permanent failures are kept, and retries are safe |

## How to run

You need Python 3.9+ and [uv](https://docs.astral.sh/uv/).

1. **Zoho CRM** (the free edition works). In the [API Console](https://api-console.zoho.com)
   for your data centre, create a **Self Client**. Generate a code with scope
   `ZohoCRM.modules.ALL,ZohoCRM.settings.ALL,ZohoCRM.users.READ,ZohoCRM.org.READ,ZohoCRM.coql.READ`.
2. **Keys**: a Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey)
   and a Tavily key from [tavily.com](https://tavily.com). Both have free tiers.
3. Copy `.env.example` to `.env` and fill it in. Use the accounts URL of your data
   centre, for example `https://accounts.zohocloud.ca` for Canada.
4. Run:

```bash
uv sync
uv run python tools/zoho_token.py        # swaps the one-time code for a refresh token, checks the connection
uv run python tools/seed_demo.py         # optional: the demo's existing accounts
uv run lead-router run "Tim Hortons Inc."
uv run lead-router run conestogac.on.ca
uv run lead-router run "Some Company" --simulate 503,503   # demo: temporary errors, then success
uv run lead-router run "Some Company" --simulate fail      # demo: failed list + alert
uv run lead-router retry-failed
uv run lead-router lists                 # review list and open failures
uv run pytest                            # 27 tests, no network needed
```

Owners: edit `routing.json`. Rules match on country and province, and name the
CRM user by full name or email. If that user does not exist yet, the account goes
to the person who connected the app, and the log says so.

## Chat interface: Zoho Cliq bot on Zoho Catalyst

Salespeople should not run a command line, and a small company should not have
to maintain a server. So the same pipeline also runs as a **Zoho Catalyst**
Advanced I/O function (serverless, free tier), and a **Zoho Cliq** bot calls it:
send the bot a company name, get the result back in the chat.

```mermaid
sequenceDiagram
    participant S as Salesperson (Cliq)
    participant B as Cliq bot (Deluge)
    participant F as Catalyst function (Python)
    participant Z as Zoho CRM
    S->>B: "Tim Hortons Inc."
    B->>F: POST /run + shared-secret header
    F->>F: research (Tavily + Gemini)
    F->>Z: duplicate search, create / update / review task, note
    F-->>B: result text
    B-->>S: [UPDATED] Tim Hortons ... record link
```

Deployed and tested on a free Catalyst project (Canada data centre). The demo
video was recorded from this bot.

- The function checks a shared secret header, so only the bot can call it.
- A warm run takes about 5 to 10 seconds. The first call after the function has been
  idle adds about 10 seconds while Catalyst starts it, so call the health URL
  (`GET /server/lead_router/`) once before a demo.
- Speed matters because the bot waits for the answer. Two settings keep runs
  short: Gemini thinking is set to `low` (same answers in our tests, about 1.5 s
  instead of 8 s), and each Gemini call has a 12-second limit with the app's own
  retry instead of the SDK's long built-in waits.
- In the cloud, run files live in `/tmp`, so the lasting failed list is a CRM
  task "Lead router failed: ..." for the person who connected the app. Sending
  the same company again is safe.

Deploy:

```bash
npm install -g zcatalyst-cli
catalyst login --dc ca                     # your data centre
uv run python tools/build_catalyst.py      # builds deploy/catalyst/build/, env vars from .env
cd deploy/catalyst/build
catalyst project:use <project id>
catalyst deploy --only functions
```

Then in Cliq create a bot, paste `deploy/cliq/message_handler.deluge` into its
Message Handler, and fill in the function URL and `ROUTER_SHARED_SECRET`. The
first message asks you to allow the bot to call an external API.

Two things that cost time during setup:

- `catalyst deploy` needs the same Python version on your machine as the
  function's stack (`--stack python_3_13` in `build_catalyst.py` if you have 3.13).
- In Deluge, `invokeurl` may return the JSON body already parsed. Calling
  `.toMap()` on it fails silently and the bot never answers; the handler goes
  through `.toString().toMap()` instead.

## Project layout

```
src/lead_router/
  research.py   Tavily search + Gemini structured output + validation
  normalize.py  domain (tldextract), name (cleanco), phone (phonenumbers)
  matching.py   duplicate rules
  zoho.py       Zoho CRM v8 client: OAuth refresh, token cache, retries, COQL, upsert, notes, tasks
  routing.py    owner by region
  pipeline.py   one run, step by step, safe to repeat
  store.py      run log, review list, failed list, alerts, research cache (JSON lines)
  retry.py      backoff helper and error types
  cli.py        command line
tests/          fake CRM, scripted HTTP; covers matching, retries, re-runs
tools/          token setup, demo seed data
```

## Free-plan limits (checked December 2026)

- **Zoho CRM Free**: 3 users, 5,000 API credits per rolling 24 hours, 5 concurrent calls.
  One run uses about 8 to 10 credits, so roughly 500 companies a day.
  The free edition has no custom buttons and no custom functions, so the router
  runs outside the CRM and calls its API.
- **Zoho access tokens**: about 10 new tokens per 10 minutes per refresh token.
  The client caches its token (valid 1 hour) so separate runs share it.
- **Tavily free**: 1,000 credits a month. One run uses 2 searches.
- **Gemini free tier**: daily request limits per model that Google changes from
  time to time (testing used up one model's daily quota in an afternoon). When a
  model reports its daily quota is used up, the router moves to the next model in
  `GEMINI_FALLBACK_MODELS` at once. Free-tier prompts may be used by Google to
  improve its products; only public company information is sent.
- **Catalyst free tier**: functions stop after 30 seconds and start cold after
  being idle.
- **Data centre**: Zoho picks it from your sign-up IP. API domains differ
  (`zohoapis.com`, `zohoapis.ca`, `zohoapis.eu`...), and a token from one data
  centre fails on another.

## Known limits

- Candidate search uses `like` queries on the website, two name words and the
  phone ending. That is fine for a small CRM. A large one would want a
  dedicated search index or Zoho's own duplicate-check settings.
- Industry is filled only when the CRM's picklist has a fitting value; otherwise
  the plain-words industry goes into the description.
- Research quality depends on what the web says. When the model cannot tell
  which company is meant, the run returns "not found" instead of guessing; the
  confidence level (high, medium, low) is written into every research note.
- The Cliq bot waits for the whole run. A run that took longer than Cliq's
  limit would get no reply (the CRM work still finishes, and sending again is
  safe). A busier setup would answer "working on it" at once and post the result
  later through Cliq's API.
- The run log, review list and failed list are local JSON-lines files (in `/tmp`
  on Catalyst, where only the CRM alert task lasts). A shared deployment would
  keep them in a database such as Catalyst Data Store.
