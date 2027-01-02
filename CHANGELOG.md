# Changelog

## 0.5.5

- Separate lint checks, link repairs and planning from the CLI. Reuse the same planner for upgrade diagnostics.
- Remove circular imports from metadata parsing, storage, grants and upgrade protection.
- Preserve compatible review records and HTML acknowledgements. Report missing HTML snapshot paths as missing material.
- Diagnose missing installation scripts before startup and unreadable dependencies before writes. Flag incomplete HTML captures in lint and withhold confirmation fingerprints on extraction failures.
- Consolidate migration, relocation and recovery instructions in the [upgrade policy](references/upgrade-policy.md).
- Verified repeat upgrades and subsequent writes from 13 archived releases. Replayed local HTTP ingestion, pasted text, conflicting evidence, deferred concepts and alias reuse on macOS.

## 0.5.4

- Preserve compatible reviews across diagnostic changes and check the full source access and upgrade code at release time.
- Read legacy state without rewriting it, version new receipts and grant entries, and omit installation paths from new receipts.
- Detect sync conflicts, avoid choosing divergent snapshots by local modification time and handle equivalent Unicode paths on macOS.
- Verified read-only checks, repeat upgrades and subsequent writes with 12 archived CLIs from 0.2.8 through 0.5.3. Replayed local HTTP and pasted sources, alias reuse, deferred topics and conflicting claims on macOS.

## 0.5.3

- Preserve compatible reviews across upgrades, support explicit rebinding after moves and identify whole-file records that need migration.
- Unify HTML extraction and dependency checks, scope acknowledgements to verified snapshots and protect affected writes.
- Serialize local state updates, isolate upgrade checkpoints, validate backups and report installation mismatches.

## 0.5.2

- Bound source-map, directory-entry and path-resolution caches to one read-only inventory.
- Repair unambiguous OKF 0.3 navigation links with omitted directories and report local grant expiry.
- Validate native-format legacy review reuse against real archived CLIs; changed claims, source text and grants still invalidate records.
- Compute review dependency fingerprints only for findings that contain review candidates.
- Add alternating maintenance benchmarks and cache count / invalidation regression tests.

## 0.5.1

- Restore Python 3.10 and 3.11 parsing of the review-saving CLI.
- Normalize release checks across Python versions while preserving evidence fingerprints.
- Run the full CI matrix with Git history and use Python 3.13 for archived tools.

## 0.5.0

- Browse filtered page headers with `--catalog` and page through hand-written navigation with `--index-notes`.
- Rank titles, aliases, headings and descriptive fields above incidental mentions. Use `--all-metadata` for the previous search behavior.
- Follow exact retired names to current OKF 0.3 pages and report broken replacement chains.
- Add repeatable bilingual retrieval probes. Existing libraries and evidence reviews require no conversion.

## 0.4.0

- Default new bundles to OKF 0.3 while preserving declared and undeclared legacy 0.2 workflows.
- Add isolated YAML 1.2 Core parsing, bundle-contained standard paths and explicit local evidence grants.
- Preserve index metadata and extensions; add lifecycle, freshness and effective verification signals independently of evidence reviews.
- Add read-only adaptation checks and real 0.3.4 / 0.3.3 review reuse regression, scoped to legacy 0.2 bundles.
- Track local grants per source, report expired bindings and support explicit renewal.
- Normalize single-item verification and source records, validate actors and exclude operation logs from search.
- Keep installation integrity separate from optional content format migration.

## 0.3.4

- Add per-library upgrade receipts, resumable authorized application and receipt recovery.
- Add scoped append-only decisions and selective write protection.
- Separate installation integrity, cumulative migrations and reviewed release signals; keep compatible releases free of artificial migration entries.
- Consolidate upgrade guidance into [upgrade policy](references/upgrade-policy.md).

## 0.3.3

- Persist completed evidence reviews outside the knowledge base and reuse valid records across upgrades.

## 0.3.2

- Improve HTML table and link extraction, ingestion and search reliability.

## 0.3.1

- Limit content linting to latest snapshots while retaining historical integrity checks.
