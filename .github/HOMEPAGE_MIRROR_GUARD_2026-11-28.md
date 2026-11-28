# Homepage mirror regression — isolated candidate

2026-11-28. The public mirror commit baeb58837a reverted the owner-approved 1 800 ₽ express price and four OK links from 6cf916da78e. This branch restores only the approved homepage lines and adds a fail-closed preflight before any mirror file is copied. Open Graph, journal content, domain and queue unchanged.

This is deliberately NOT yet deployed. The guard blocks the whole mirror when its origin is stale; first rebuild and verify the journal origin against the corrected homepage, then enable this candidate with a reviewed deployment. The long-term fix is one authoritative homepage source and release-contract tests, not recurring manual edits. No credentials in this branch.

Verification: 4 exact OK group links, approved price, existing og:image preserved. Production build and mobile browser check still required.
