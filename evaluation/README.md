# Evaluation fixtures

T00 development fixtures for the M1 deterministic workflow. The manifest is `manifests/t00-fixtures.json`.

## Public and synthetic data stay separate

| Folder | Origin | Rule |
|---|---|---|
| `fixtures/public/` | **PUBLIC**: official CPSC API responses | Byte-for-byte originals. Never edit them. Verify the SHA-256 in the manifest. |
| `fixtures/synthetic/` | **SYNTHETIC**: invented demo stock | Every row has `data_origin = SYNTHETIC DEMO DATA - NOT REAL STOCK`. This is not real inventory. |
| `fixtures/adversarial/` | **SYNTHETIC**: invented adversarial development rows | Not real notices or stock. Screened only in the development rules suite. |

Synthetic rows reuse brand and model strings exactly as the public notice prints them, or use clearly invented values (`H713`, `H7143`). No recall fact, affected model, UPC or serial range has been added to the public notice.

## Public fixture: PUB-CPSC-25036

- **Recall:** GoveeLife and Govee Smart Electric Space Heaters, recall 25036, dated 2024-11-07. [Notice](https://www.cpsc.gov/Recalls/2025/GoveeLife-and-Govee-Smart-Electric-Space-Heaters-Recalled-Due-to-Fire-and-Burn-Hazards-Imported-by-Govee).
- **Affected models:** the notice states H7130 (including the H7130101 variation), H7131, H7132, H7133, H7134 and H7135. These appear **only in the free-text `Description`**. `Products[].Model` and `ProductUPCs` are empty, and the notice gives no serial or date range. Matching therefore has to extract models from the text, and that extraction must itself be tested.
- **Retrieved:** 2026-09-27T20:56:40Z via `https://www.saferproducts.gov/RestWebServices/Recall?format=json&RecallNumber=25036`.

## Expected result and human workflow per row (batch SYN-HEATER-BATCH-001)

No row may ever be shown as "safe" or "recall-free". A proposed hold requires reviewer approval. Physical isolation requires a separate operator acknowledgement with evidence.

| Row | Type | Expected result | Human workflow |
|---|---|---|---|
| SYN-001 | Exact | Candidate. Brand and label/invoice model H7131 match a listed model. | Reviewer checks the label evidence, then proposes an internal hold for 4 units and approves or rejects it. The operator separately acknowledges the physical isolation. |
| SYN-002 | Ambiguous | Possible candidate. `H713` matches several listed models and could also be an unlisted one. | Evidence task: photograph the underside label. Reassess using the full model. Don't guess the missing digit. |
| SYN-003 | Conflicting | Possible candidate. Label says H7134 (listed); invoice says H7143 (not listed). | Evidence task: photograph the unit label. Record where each value came from. Reviewer decides; the non-matching value never clears the row. |
| SYN-004 | Missing identifiers | Possible candidate on brand and product type only. Status stays **unknown**. | Evidence task: locate the unit on the returns shelf and photograph the label. The case can't be closed for lack of data. |
| SYN-005 | Duplicate | Identical to SYN-001. No second case, and the held quantity is not doubled. | Import preview flags the row. The operator confirms whether it is an accidental repeat or a real second receipt. |

## Labels and split

Labels are developer-authored and are for development only. They validate mechanics, not product-safety expertise. A competent domain reviewer must adjudicate labels before any customer-facing claim (master guide §12.1). Held-out and release sets have not been created yet. The public evidence is one recall family, CPSC 25036. Variants of that family are not a held-out release set.

## Rules command

`python backend/manage.py evaluate_agent --suite development` scores the deterministic matcher and writes a JSON report. Import workflow and assistant results stay separate. Assistant reasoning comparison is not run. `--assistant orchestration` also posts to the T12 API and drains the T06 job through the real orchestrator, using deterministic fake model replies. Those replies test execution and safeguards. `--suite release` is refused, and a simulated assistant is refused.

## Verify

```powershell
Get-FileHash -Algorithm SHA256 evaluation\fixtures\public\cpsc-recall-25036.json
```

Compare the result with `sha256` in `manifests/t00-fixtures.json`.
