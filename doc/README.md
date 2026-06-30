# Kairos Document Template

This folder is a structural skeleton stripped from the Metis doc set. Every product-specific decision has been removed; only headers, table schemas, and metadata labels remain.

## Suggested fill-in order (by role)

| Step | Document(s) | Role skill to invoke |
|---|---|---|
| 1 | `5.PR_FAQ.md` — define what and why | `pm-agent-amazon` |
| 2 | `6.PRD_CONCISE.md` → `8.PRD_DETAILED.md` — scope and requirements | `pm-agent-amazon` |
| 3 | `9.UID.md` — screens and interactions | `design-agent-apple` |
| 4 | `10.TRD_CONCISE.md` → `11.TRD_DETAILED.md` — technical requirements | `solutions-architect-amazon` |
| 5 | `13.DATA_ARCHITECTURE.md` — data model and metric definitions | `data-architect-databricks` |
| 6 | `14.SOFTWARE_ARCHITECTURE.md` — component decomposition and APIs | `software-architect-amazon` |
| 7 | `15.DATA_IMPLEMENTATION_PLAN.md` — transformations and semantic layer | `analytics-engineer-dbt` |
| 8 | `16.SOFTWARE_IMPLEMENTATION_PLAN.md` — feature implementation | `senior-software-engineer-amazon` |
| 9 | `12.PROGRAM_PLAN.md` — delivery plan and critical path | `tpm-agent-amazon` |
| 10 | Phase specs (`17`–`24`) — build and test | `senior-software-engineer-amazon`, `qa-automation-gitlab` |
| 11 | `25.CS_Runbook.md`, `26.Launch.md`, `27.Marketing.md`, `28.CS.md` — GTM and operations | `marketing-ops-manager-google`, `forward-deployed-engineer-palantir` |
| 12 | `30.HUMAN_SIGNOFF.md` — final approval | Product owner |

## Reminders

- **Do not copy Metis-specific decisions.** If an answer you write for Kairos happens to match what Metis chose, double-check — it's probably a coincidence, not a shortcut.
- **`2.TOOLSTACK.md`** is a family-wide guardrail (aiNarada). Copy as-is unless you're deliberately diverging the stack.
- **`7.DESIGN_MOCK.html`** and **`31.PROJECT_MANAGEMENT.html`** are stubs — rebuild from Kairos's own UID, don't adapt the Metis versions.
- **`4.SYNTHETIC_DEFAULT_DATA.csv`** is a header-only placeholder — populate with Kairos's own sample data.
