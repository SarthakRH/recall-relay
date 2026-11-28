# ADR-0001: CPSC consumer-product scope with a provisional portable-heater category
Date: 2026-09-28
Status: proposed
Owner: Sarthak (user)

Context and explicit requirement: Version 1 covers one nonfood CPSC consumer-product category (master guide §1.1). The first deliverable is a local, deterministic M1 demo using a real public notice and clearly synthetic stock.

Options considered: portable electric space heaters (the guide's provisional default); a category selected by a participating reseller (none is available yet); food, medicine or vehicle workflows (excluded by §1.1).

Decision and scope: use portable electric space heaters as the provisional development category. The first public fixture is CPSC recall 25036 (Govee/GoveeLife smart electric space heaters). The first synthetic batch has five rows: exact, ambiguous, conflicting, missing identifiers and duplicate. The optional "unrelated" control row from build guide Stage A is **deferred** by user decision on 2026-09-28.

Evidence and source verification dates: the CPSC Recalls API returned HTTP 200 JSON on 2026-09-27T20:56:40Z. The SHA-256 is recorded in `evaluation/manifests/t00-fixtures.json`. No sustained feed or coverage test has been performed.

Expected cash cost and maintenance effort: $0. The API is public and unauthenticated.

Security, privacy and operational consequences: fixtures contain no private data. Notice text and URLs are treated as data, not instructions. Images are linked, not redistributed.

Assumptions and change triggers: the category is not commercially validated. A participating reseller in another category requires new fixtures and labels. The notice's models appear only in free text, not in structured fields.

Verification required: another reader can separate public data from synthetic data and explain why each row needs review (T00).

The fixture manifest and development checks are documented in [evaluation](../../evaluation/README.md).

Rollback or reversal path: supersede this ADR with a new category ADR and replace the fixtures. Keep these fixtures as history.

Supersedes / superseded by: none.
