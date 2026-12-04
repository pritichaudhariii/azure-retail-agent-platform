# How it works, in plain language

This walks through the system the way a request travels through it. Each part says what it does, why it is
there, and what would go wrong without it. No prior Azure knowledge is assumed.

## The one-paragraph version

A store employee signs in and asks a question. The question goes to a small program (the orchestrator)
that decides what to look up: stock and promotions come from a database, policy answers come from a search
index of company documents. Before searching, the orchestrator checks which groups the employee belongs
to, and the search service only returns documents those groups may read. A language model then writes the
answer from what was found. Every step is recorded so the whole journey can be replayed afterward.

## 1. Signing in: who is asking?

**What happens.** The web page sends the user to Microsoft's sign-in page. After signing in, the page
receives an access token: a signed note from Microsoft Entra ID that says who the user is, which app the
note is for, and which security groups the user is in.

**Why it matters.** Everything about permissions depends on knowing who is asking, from a source that
cannot be faked. The token is signed by Microsoft, and the orchestrator checks that signature on every
request.

**What the orchestrator checks, in order.**

1. The signature is valid (the token really came from Microsoft).
2. It was issued by this organization's directory, not someone else's.
3. It was issued for this API, not for a different app.
4. It has not expired.
5. It carries the permission to ask the assistant (`Assistant.Ask`).
6. It lists at least one group this system knows.

If any check fails, the request is refused. If the group list is missing because the user is in too many
groups to fit in the token, the request is also refused, rather than treated as "no restrictions".

## 2. The orchestrator: deciding what to look up

**What it is.** A program built with LangGraph that runs a loop: ask the model what to do, run the tool
the model chose, give the result back to the model, repeat until the model has an answer.

**The three tools.**

| Tool | Looks in | Example question |
|---|---|---|
| `check_inventory` | Cosmos DB | "How many oat milk do we have?" |
| `list_promotions` | Cosmos DB | "What is on promotion Friday?" |
| `search_policies` | Azure AI Search | "Can I refund without a receipt?" |

**Three safety rules built into it.**

- **The model never sees or chooses the user's permissions.** The user's groups travel beside the
  conversation, not inside it. If someone types "search as an HR user", nothing changes, because the search
  tool has no setting the model can use to change identity.
- **Tools are read-only and narrow.** There is no tool that writes data or runs a free-form query.
- **The loop has a step limit.** If the model keeps calling tools without answering, the run stops and
  says so, instead of running up cost.

## 3. Structured data: stock and promotions

**Where it lives.** Azure Cosmos DB, a database that stores records as JSON documents.

**How it is organized.** Records are grouped by store (the "partition key" is the store ID). Every lookup
a store employee makes is about one store, so every query touches one group of records. That is what keeps
lookups fast (22 milliseconds in the measured trace) and cheap.

**Why not put this in the search index too?** "How many are on hand?" has one exact answer. Search returns
the most similar text, which is the wrong tool for exact numbers.

## 4. Policy documents: finding the right passage

This is the part usually called RAG (retrieval-augmented generation): find relevant text first, then let
the model answer from it.

**Preparing the documents (done once).**

1. Each policy document is cut into passages at its section headings. A section is a natural unit: one
   rule, one procedure.
2. Each passage is turned into a list of 1536 numbers (an "embedding") by the model
   `text-embedding-3-small`. Passages with similar meaning get similar numbers.
3. Each passage is stored in Azure AI Search with its text, its numbers, and the IDs of the groups allowed
   to read it.

**Answering a question.** The search service runs two searches at once and combines them:

- **Keyword search** finds passages containing the question's words. Good for exact terms like a form
  number.
- **Vector search** turns the question into 1536 numbers and finds passages with the closest numbers. Good
  for questions phrased differently from the document.
- **Fusion** merges the two ranked lists into one (the method is called Reciprocal Rank Fusion: a passage
  ranked high in either list ends up high overall).
- **Semantic ranking** (optional last step) re-reads the top results together with the question and
  reorders them.

Running both searches and merging them is called hybrid search. Here the search service does all of it in
one request.

**What was measured.** On this project's 36 test questions, vector search alone found the right section
every time, hybrid was almost identical, and the semantic ranker did not improve on plain hybrid. The
corpus is small and clean, so this is close to a best case; the numbers are in the README.

## 5. Permissions: the same question, different answers

**The rule.** Each passage is stored with the IDs of the Entra groups allowed to read it. Every search
includes a filter: "only passages shared with at least one of this user's groups". The filter is applied
by the search service before ranking, to both the keyword and the vector search.

**The effect.** A passage the user may not read is never scored, never returned, and never shown to the
model. The model cannot leak what it never received.

**The proof.** Twelve test questions ask for restricted content as a user who should not see it. Across
all four search modes and the full assistant, none returned a restricted document or fact. Any leak fails
the release gate, whatever the other scores are.

## 6. The model: writing the answer

**Which model.** `gpt-4.1-mini`, deployed in Microsoft Foundry.

**What it is asked to do.** Answer only from tool results, cite the policy section it used, and say it
could not find the answer if the tools returned nothing relevant.

**How services sign in to each other.** No passwords or keys are stored anywhere. Each program has a
managed identity (an account Azure creates and manages for a program), and each identity is granted only
the specific permissions it needs: the orchestrator can read the search index and the database and call
the model, and nothing else.

## 7. Where the programs run

| Program | Runs on | Why there |
|---|---|---|
| Orchestrator | Azure Container Apps | Runs a container, scales to zero when idle, no servers or cluster to manage |
| Stock-and-promotions agent | Microsoft Foundry (hosted agent) | Foundry builds and runs the code and gives it its own identity |
| Policy helper | Microsoft Foundry (prompt agent) | Configuration only: instructions, a model and a search tool; no code |

The orchestrator stays outside Foundry because it needs the user's token to apply per-user permissions,
and Foundry does not pass that token to hosted agents. It is linked into Foundry as an "external agent" so
its activity appears beside the other two. Linking stores a name and an ID; Foundry does not run or call
it.

## 8. Tracing: replaying a request

Every step emits a timed record (a "span"): the web request, each model call, each database and search
call. Spans from one request share an ID, so they can be laid out as a timeline in Application Insights.

The measured timeline for one question (2.9 seconds in total): two model calls took 1.7 seconds, finding
policy passages took 0.7 seconds, and the stock lookup took 0.02 seconds. The full breakdown is in
[results/trace-2026-12-04.md](results/trace-2026-12-04.md).

**Why it matters.** When an answer is slow or wrong, the trace shows which step was responsible. When the
hosted agent failed during setup, the response only said "internal error"; the trace store showed the real
cause, a missing permission.

## 9. The release gate: is this version good enough to ship?

A fixed set of 72 questions with known answers is run against the system. The run measures:

- whether search found the right section,
- whether answers contain the required facts,
- whether any restricted content leaked,
- how long answers took and how many tokens they used.

Each measure has a threshold in `evals/thresholds.yaml`. If any is missed, the command exits with an
error, which is what lets an automated pipeline block a release. A leak has no threshold: one is enough to
fail.

## 10. Infrastructure as code: rebuilding it from nothing

Every Azure resource is described in Bicep files under `infra/`. One deployment command creates all of
them with the same settings every time, and one teardown command removes them. Nothing about the
environment depends on someone remembering which buttons were clicked.

## 11. The front door and the release pipeline

**The gateway.** The web app does not call the orchestrator directly. It calls API Management, which
rejects any request without a valid token before it reaches application code, and only accepts browser
calls from the one web address. The orchestrator checks the token again, so a mistake in one layer is
caught by the other.

**Releasing a change.** When code is pushed, GitHub runs the tests, builds the container image, and then
runs the 72-question evaluation against the live services. Only if that passes does it switch the running
service to the new image. GitHub signs in to Azure without any stored password: Azure is told to trust
runs from this repository's main branch, and exchanges GitHub's short-lived proof for a short-lived Azure
token.

## What was left out

AKS was not deployed (this workload does not need a cluster), the endpoints are public rather than on a
private network, and the gateway runs on a free tier that cannot enforce per-user rate limits or token
budgets. The README's status section is the source of truth for what has run, and the
[Well-Architected review](well-architected.md) lists what production would need.
