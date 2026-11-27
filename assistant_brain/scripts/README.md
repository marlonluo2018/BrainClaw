# BrainClaw Scripts

This directory contains stable, reusable BrainClaw runtime and quality tooling only. The main repository uses an explicit `.gitignore` allowlist: scripts are private by default and become version-controlled only after they are reviewed for reuse, credentials, personal paths, employee/vendor contact lists, task-specific content, and test coverage.

The root `/adhoc/` directory remains Git-ignored and is the required location for disposable, one-off, migration, report, workbook, and task-delivery scripts.

## Allowlisted runtime and quality tooling

- `dashboard.py` - dashboard and operational views
- `email_sync.py` - orchestrates task-catalog extraction, evidence preparation, strict-noise filtering, Schema validation, and diagnostic rendering
- `email_sync_catalog.py` - extracts the structured active-task catalog and archived thread markers
- `email_sync_candidates.py` - prepares explicit candidate reasons without confidence scores or ownership decisions
- `email_sync_apply.py` - executes the published Draft 2020-12 plan Schema, validates cross-record invariants, and atomically applies classifier plans
- `email_sync_summary.py` - renders the deterministic email-sync summary skeleton (geo grouping, updated blocks, open asks, ignored table, stale tasks, audit) from `latest-applied.json`, leaving `{{placeholders}}` for the classifier's semantic content
- `followup.py` - stale-task and follow-up analysis
- `shared_config.py` - shared paths, parsing, and console setup
- `run_email_sync.py` - mandatory first executable step for every explicit full sync; fetches through the Outlook skill's public JSON contract, accepts verified empty results, and serializes concurrent fetches instead of failing (a second caller waits for the running one; a lock whose owner process is provably gone, or one idle past 5 minutes, is taken over); failures stop without fallback
- `screen_outgoing_body.py` - deterministic scanner for outgoing email bodies; flags EPD/Class/PO/task identifiers, internal-only link hosts, and deliberation wording for the EMAIL_REVIEW_RULEBOOK.md review
- `reply_source.py` - lists the reply-source candidates a task file already recorded (per ConversationID, newest first, with each side's latest message); powers the "which thread?" question before drafting and never replaces the live newest-message check inside `reply`
- `manage_ignore_candidates.py` - manage email-sync ignore state
- `update_task.py` - structured task-file updates
- `validate_processes.py` - process schema/index validation
- `validate_tasks.py` - Draft 2020-12 validation for active task-file structure and matching metadata
- `generate_prompts.py` - regenerate tool prompt copies
- `check_links.py` - Markdown link integrity gate
- `doctor.py` - local environment diagnostics
- `ooxml_workbook.py` - dependency-free, PII-free OOXML workbook helper

## Promotion policy

Named workbook, report, plan, roster, evidence, migration, and training-deliverable scripts belong in root `/adhoc/` and stay local by default. Do not add them to the allowlist merely because they are useful once: first remove embedded people data, private paths, customer/vendor details, and task-specific constants, then extract a reusable interface and add tests.

If a local script becomes critical, promote its generic implementation to an allowlisted module while keeping private inputs in ignored task/download files.


