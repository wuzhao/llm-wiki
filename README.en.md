# LLM Wiki

![Version](https://img.shields.io/badge/version-0.5.4-blue.svg) ![License](https://img.shields.io/badge/license-MIT-green.svg)

[简体中文](README.md) | **English**

For people who collect research material or maintain shared technical knowledge: use it inside AI agents such as Codex and Antigravity (capable of reading and writing local files, running tools, and accessing the network) to turn scattered sources into a searchable local Markdown wiki with traceable origins and preserved history.

Just give your agent material and questions in plain language. This is an Agent Skill providing organization rules and tools, not a standalone chat app.

## What it can do

Inspired by Andrej Karpathy's [LLM Wiki pattern](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f), this skill follows a compile-first, retrieve-as-needed approach: compile material into linked knowledge pages first, then answer questions from those pages and original evidence.

- Ingest and organize local text, web pages, and pasted notes with source metadata, capture times, and versions; preserve non-text attachments byte-for-byte in `raw/assets/` and link separately extracted text.
- Incrementally maintain summaries, entity pages, and concept pages; evaluate topics worth standalone pages on every ingestion and keep history, conflicts, and deferred candidates.
- Answer questions and explore knowledge gaps from wiki evidence, citing supporting pages and stating uncertainty explicitly.
- Check links, navigation index, evidence, and staleness; preview and apply safe repairs when authorized.

## How LLM Wiki works

Instead of feeding raw files to an AI repeatedly for one-off Q&A, LLM Wiki compiles material into a persistent, interlinked, source-traceable local knowledge base.

```text
[Sources: local text / web pages / attachments]
  │
  ▼
Save originals in raw/ (attachments in raw/assets/)
  │
  ▼
Agent reads, understands, and checks sources
  │
  ▼
Compile & update wiki/ (summaries, entities, concepts;
check topics worth dedicated pages)
  │
  ▼
Update navigation · Run read-only lint · Append log
  │
  ▼
[Persistent Knowledge Base]
  │
  ├──▶ Ask a question: search wiki/ & verify raw/
  │      └─▶ Answer with citations (archive on request)
  │
  └──▶ Explore topics: find links & knowledge gaps
         └─▶ Suggest next sources (save on request)
```

- **Skill (rules & templates)**: defines directory layout, compilation protocols, guardrails, and review standards.
- **Agent (reading & compilation)**: understands content, extracts entities and concepts, checks originals, and writes cited answers.
- **Scripts (deterministic tools)**: save originals and snapshots, run search and impact analysis, and perform structural checks and safe repairs.

Queries and exploration are read-only by default; they write to the wiki only when you explicitly ask to save or archive.

## Installation and upgrades

The runtime supports macOS / Linux and requires Python 3.10+ with PyYAML from [requirements.txt](requirements.txt). Install dependencies and run tools with the same verified interpreter (see [Preflight](references/preflight.md)). The installation prompt below includes this setup, so no manual commands are needed first.

Prefer a workspace-level installation that keeps the skill separate from the knowledge base, such as `skills/llm-wiki/` for rules, templates, and tools and `my-wiki/` for your content. Send your agent:

```text
Install llm-wiki in this workspace:
https://github.com/wuzhao/llm-wiki

Read the repository instructions and SKILL.md. Use this agent's workspace
skill directory if supported; otherwise put the complete project at
skills/llm-wiki and provide an explicit loading instruction.
Keep the skill separate from the knowledge base and preserve existing installations.
Prepare Python 3.10+ and the dependencies in requirements.txt, verify the tools,
and report the installation path, verification results, and how to load it later.
```

Automatic discovery depends on the agent; existing installations elsewhere can also be loaded explicitly. In a new session, provide the actual skill and wiki paths.

### Upgrades and format compatibility

- **Upgrade prompt**: immediately after replacing an installation (including first use after manual replacement), ask your agent: "Upgrade llm-wiki and run incremental checks on my-wiki/."
- **Read-only diagnostics and reuse**: runs local read-only checks first, reporting pending actions, reused reviews, and invalidation reasons before reviewing affected claims; missing, corrupt, or widely invalidated records require an explanation and workload estimate first, and persisting progress needs explicit authorization (restore a complete install before proceeding after a mixed install or downgrade).
- **Independent format versions**: new wikis default to OKF 0.3, while existing wikis declaring 0.2 or no format stay on 0.2; installation, upgrades, and safe repairs never force format conversions or bulk-rewrite historical originals or generation versions.
- **Details**: see [Upgrade and recovery](references/upgrade-policy.md), [Incremental upgrade checks](references/review-workflow.md#升级增量检查), [Optional OKF adaptation](references/upgrade-policy.md#可选-okf-格式适配), and [CHANGELOG.md](CHANGELOG.md).

## Quick start

Once installed, send these prompts to your agent one step at a time, substituting your preferred directory or wiki name.

If you already have a wiki, skip initialization and start with a read-only check:

```text
Load this workspace's llm-wiki installation and open /actual/path/my-wiki/.
Check it read-only and tell me whether it is ready to use and whether
any upgrade actions are pending. Do not initialize it again or change content.
```

Once the target is confirmed, ask a question directly or continue with the example below.

### Step 1: Initialize

```text
Use this workspace's llm-wiki installation to initialize a separate
knowledge base at my-wiki/. Validate it and report its actual location.
```

> ⚠️ Note: The target may be an empty directory or a new directory that does not yet exist, as long as its parent exists. It must sit outside the skill directory and cannot be a symlink. Open an existing wiki directly instead of re-initializing.

You should see the resolved wiki path, created directories such as `raw/` and `wiki/`, and validation results.

### Step 2: Ingest your first source

```text
Save this note in my-wiki/ and write a summary. If a topic deserves
its own knowledge page, create one. Report where the results were
saved and whether validation passed.
Title: When caching is appropriate
Text: Caching reuses earlier computation, but needs clear hit conditions
and an invalidation strategy.
```

You should see paths to the original and its summary, plus topic check and validation results; short notes may need only a summary rather than a new concept page. You can also pass a local text file, web URL, or attachment (attachments are saved byte-for-byte first, then text is extracted per agent capability without fabricating missing content).

### Step 3: Ask your first question

```text
Based on my-wiki/, explain when caching is appropriate.
Cite the supporting pages, distinguish disagreements between sources,
and identify gaps where evidence is insufficient.
```

The note supports clear hit conditions and an invalidation strategy, but does not tell whether a specific workload justifies caching; the answer cites wiki pages and notes that gap. Queries are read-only by default; add "Archive the answer in the wiki" to save it.

## Everyday use

### Update material that has changed

```text
Update the source "When caching is appropriate" in my-wiki/;
first verify its existing source identity.
New text: Caching reuses earlier computation; alongside hit conditions
and an invalidation strategy, assess maintenance costs.
Update affected pages, preserve history and conflicts, finish incomplete
steps, and list anything awaiting review.
```

Same-location files and URLs continue automatically. For moved files, changed URLs, pasted text, or revised attachments, name the existing source so the agent verifies identity first; matching titles do not prove identity, and unchanged complete sources reuse existing pages (see [Ingestion policy](references/ingest-policy.md)).

### Organize growing collections or find research directions

```text
Review the existing summaries in my-wiki/ for useful entities and concepts.
Create or update pages when justified; retain deferred topics and reasons
when evidence is insufficient.
```

Synthesis turns reusable insights from summaries into entity or concept pages; the first pass scans historical summaries, while later passes review changes and deferred candidates incrementally (explicit requests can still scan the full corpus).

```text
Explore the caching material in my-wiki/ and identify unanswered questions,
missing evidence, and directions for further research.
```

Exploration is read-only by default; add "Save the exploration results" to write them to disk.

### Find problems before applying repairs

```text
Check the health of my-wiki/ and report findings, claims awaiting review,
and proposed actions.
```

```text
Preview the safe repairs from that report without changing files.
List the exact targets and findings that still require judgment.
```

```text
Apply the previewed safe repairs, recheck, and list remaining findings.
```

- **Read-only checks and safe repairs**: checks report findings by default, and display filters never alter scan scope, repair scope, or exit status; preview (`lint --fix --dry-run`) before applying deterministic fixes (`lint --fix`).
- **Reused reviews**: verified review records are reused automatically, while raw findings and pending claims are counted separately.
- **Human confirmation boundary**: the agent may verify direct statements and propose support for derived or approximate values, while those two categories require individual confirmation by the designated human reviewer (tools neither authenticate reviewers nor certify factual truth).
- **Details**: see [Lint policy](references/lint-policy.md) and [Review workflow](references/review-workflow.md).

### Check impact before removing content

```text
Analyze the impact of deleting specified pages from my-wiki/.
List exact paths and incoming references; do not delete anything yet.
```

Review the impact report before authorizing exact targets. Deletion, renaming, and bulk link edits require impact review first, and newly added targets need fresh authorization.

### Workflows and helper tools

In everyday use, just describe your goal in plain language; those goals map to the eight core workflows below (archiving, repair previews, and safe repairs are options within them):

| Task | Name | Purpose |
| ---- | ---- | ------- |
| Initialize | `init` | Create a wiki in an empty or new directory |
| Ingest and update | `ingest` | Capture sources, continue version history, and complete compilation |
| Synthesize | `synthesize` | Maintain entities, concepts, and candidates from existing summaries |
| Query | `query` | Answer with citations; archive on request |
| Explore | `explore` | Discover gaps and connections; save on request |
| Check and repair | `lint` | Report read-only; explicitly preview or apply safe repairs |
| Check upgrades | `upgrade` | Check pending upgrade actions and affected claims |
| Clean up | `cleanup` | Delete authorized targets and clean up references |

Two common read-only helper tools are `search` (full-text search and the dynamic catalog) and `impact` (impact analysis). When you want to run commands manually, ask your agent to provide exact commands using your local installation path and verified Python interpreter.

## Storage and backups

The wiki persists outside chat sessions as Markdown pages with YAML metadata at the top, readable in any plain-text editor.

| Location | Contents |
| -------- | -------- |
| `AGENTS.md` | Operating rules for this wiki, separate from this repository's development rules |
| `raw/` | Original source records containing text, origin, capture time, and version |
| `raw/assets/` | Original web response snapshots and byte-for-byte attachments; not parsed or repaired as source records |
| `wiki/` | Summaries, entities, concepts, analyses, hubs, index, overview, and monthly logs |
| `.llm-wiki/` | Upgrade receipts, recorded decisions, and local source authorization state |

The dynamic catalog is generated from current pages for browsing, while the index keeps handwritten notes and the overview summarizes coverage.

- **Full backups and external review storage**: back up the complete wiki directory (including `.llm-wiki/`, attachments, and logs; logs summarize changes and do not replace file history). Evidence reviews default to a separate `.llm-wiki-reviews/` directory outside the wiki (partitioned by resolved absolute path), so copying the wiki folder alone will not include them.
- **Relocation and path changes**: moving a wiki to a new path may prevent automatic discovery of old review records. Back up external local source files and old review records together, validate them read-only to confirm ownership, and explicitly import valid items; missing records do not mean all reviews are invalid (see [Review storage and import](references/review-workflow.md#升级增量检查)).
- **OKF 0.3 package boundaries**: `wiki/` is the package root, so ordinary links cannot reach `raw/`; referencing `raw/` originals requires per-page, per-source explicit authorization via stable source URIs stored in `.llm-wiki/`.
- **Authorization expiry and renewal**: manual edits or `lint --fix` body-link repairs expire affected authorizations, requiring diff review and per-source renewal (authorization is separate from evidence review); see [OKF profile](references/okf-frontmatter.md), [Local source associations](references/upgrade-policy.md#本地来源关联), and [Lint policy](references/lint-policy.md).

## Limits and boundaries

- **Language and schema fields**: prose can be written in Chinese, English, or other languages, provided schema-required section headings, index categories, and frontmatter conventions are preserved; current policies and templates are mainly in Chinese.
- **Extraction and non-text attachments**: web capture preserves code, links, and simple tables while keeping complex tables as HTML; it does not execute JavaScript, auto-download page images, or parse PDFs and other binary attachments built-in. Non-text attachments stay byte-for-byte in `raw/assets/` and can link to separately extracted text, with gaps reported when extraction fails.
- **Read-only originals and historical captures**: existing original bodies in `raw/` are read-only, and entire historical captures are read-only; `lint --fix` may fill only determinable missing titles or types on the latest capture. Structural and integrity checks cover historical captures, while current-content and local source-change checks target the latest capture; missing external sources warn by default, whereas corrupt stored snapshots block checks.
- **Evidence coverage and human confirmation**: passing structural checks or matching numbers in originals cannot substitute for factual verification. Report unreadable material, never present partial reads as whole-wiki conclusions, note that expired authorizations can leave impact analysis incomplete, and obtain designated human reviewer confirmation where required.
- **Writes, repairs, and failure reporting**: checks report findings by default and safe repairs handle deterministic issues only; multi-file writes are not atomic, failed runs do not auto-rollback completed writes, and logging failures must be reported honestly. Recheck references, navigation, and authorizations after manual edits, and back up before cleanup.
- **Execution model and isolation**: tasks run only on user request with no built-in background monitoring; web updates require re-ingestion while local source changes can be detected by checks. Separate directories do not provide permission isolation, and how remote models handle read content depends on your agent and model provider settings.

## Related documentation

| Entry point | Purpose |
| ----------- | ------- |
| [SKILL.md](SKILL.md) | Core guardrails and task routing |
| [Policy index](references/README.md) | Detailed rules for ingestion, query, synthesis, and checks |
| [Schema guide](references/schema.md) | Directory conventions, field constraints, and thresholds |
| [OKF profile](references/okf-frontmatter.md) | Format versions, frontmatter profiles, and link boundaries |
| [Upgrade and recovery](references/upgrade-policy.md), [Review workflow](references/review-workflow.md) | Upgrades, source authorization, and evidence reviews |
| [CHANGELOG.md](CHANGELOG.md) | Version history |
| [templates/](templates/) | Page templates |
| [Development and release checks](docs/release-checks.md) | Release checks and local packaging/distribution guide |
| [Golden Sample](references/golden-sample.md) | Minimum regression scenarios |
| [AGENTS.md](AGENTS.md) | Repository development and formatting rules |

Reproducible issues and focused pull requests are welcome. Follow `AGENTS.md` for consistency checks and regressions when modifying this project.

## License

This project is licensed under the [MIT License](LICENSE). This license applies to this project and does not automatically apply to user knowledge bases or third-party material.
