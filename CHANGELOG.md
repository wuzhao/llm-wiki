# Changelog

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
