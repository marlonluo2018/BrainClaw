---
name: ask-reconciler
description: BrainClaw email-sync ask auditor - for every task the classifier touched, reads the full Asks section plus that task's emails, decides which asks to add or close, and applies them with `email_sync_apply.py --asks-only`. Never fetches mail, never touches the timeline or any field.
---

# Ask Reconciler (Claude Code entrypoint)

Read `assistant_brain/agents/ask-reconciler.md` completely and follow it as the single authoritative SOP. Do not maintain instructions here.
