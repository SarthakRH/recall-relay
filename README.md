# Recall Relay

**A review workspace for consumer-product recalls.** Import a stock list, compare it with a U.S. Consumer Product Safety Commission (CPSC) notice, and record the evidence behind the team's next action.

A store might have three heaters under the same product name but know the model number for only one. Recall Relay keeps those differences visible. It shows where each identifier came from, flags gaps and conflicts, and gives operators and reviewers one case record to work from.

![Animated walkthrough of the review queue, case workspace, and identifier comparison](docs/media/review-walkthrough.gif)

The walkthrough uses a public notice for Govee and GoveeLife space heaters and a synthetic inventory batch. The app runs locally as a portfolio demo. The sign-in and review screens use a brief radar sweep that respects the browser's reduced-motion setting.

## Screenshots

| Review queue | Case workspace |
| --- | --- |
| [![Review queue with exact, ambiguous, and conflicting matches](docs/media/review-queue.png)](docs/media/review-queue.png) | [![Case workspace with the recommended next step and notice summary](docs/media/case-review.png)](docs/media/case-review.png) |
| **Identifier comparison** | **Sign-in** |
| [![Stock identifiers shown beside the official recall source](docs/media/source-comparison.png)](docs/media/source-comparison.png) | [![Recall Relay sign-in screen](docs/media/sign-in.png)](docs/media/sign-in.png) |

## How a case moves through the app

1. **Import stock.** Map a CSV to inventory fields, inspect the preview, and confirm which rows to commit. The sample batch includes a duplicate so you can see how the preview handles it.
2. **Screen against notices.** Compare stock with identifiers from saved notice revisions. Results distinguish an exact match, a partial match, conflicting identifiers, and missing identifiers.
3. **Investigate.** Open a case, compare the stock values with the source text, and follow the official notice link. Operators can record a label observation or attach photo evidence. Reviewers can request specific missing information.
4. **Record the decision.** A reviewer can approve or reject an internal hold proposal. The operator records the physical acknowledgement separately. The case timeline retains the evidence, proposal, decision and acknowledgement.

The optional case assistant produces evidence-linked assessments and drafts for review. A draft can prefill a form. A person still submits the action and a reviewer decides on the hold. The sample workflow runs with AI and scheduled feed retrieval disabled.

## Architecture

```mermaid
flowchart LR
    UI["React review workspace"] --> API["Django REST API"]
    API --> DB[("PostgreSQL")]
    DB --> Worker["Background worker"]
    Worker --> DB
    Worker --> Storage["Private evidence storage"]
    Worker -. "Opt-in retrieval" .-> CPSC["CPSC recall feed"]
    Worker -. "Opt-in case assistant" .-> Model["OpenRouter"]
```

- **React and TypeScript** render the queue, import wizard, case evidence, and review controls.
- **Django REST Framework** serves the API with session authentication, CSRF checks, workspace membership, and role checks for case actions.
- **PostgreSQL** stores inventory and notice revisions, case records, jobs, and an append-only audit ledger.
- **Background workers** process CSV commits and photo uploads. They also handle configured feed refresh, re-screening, and assistant runs.
- **Evidence storage** supports local files for the demo and S3-compatible storage through configuration.

## Run locally

Install Git, Python 3.12, Node.js 24, and Docker with the Compose plugin. The commands below use PowerShell from the repository root.

```powershell
Copy-Item .env.example .env
```

Edit `.env` and set `DJANGO_SECRET_KEY`, `DB_PASSWORD`, and `DB_BOOTSTRAP_PASSWORD` to three distinct random values. Keep the optional AI and feed settings off for the demo.

```powershell
py -3.12 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install --require-hashes -r backend/requirements-dev.txt
docker compose up -d --wait db
& $python backend/manage.py migrate
& $python backend/manage.py loaddata demo_tenants
& $python backend/manage.py load_cpsc_fixture
& $python backend/manage.py changepassword north.operator@demo.test
& $python backend/manage.py runserver 127.0.0.1:8000
```

Start the worker in a second terminal from the same repository root.

```powershell
.\.venv\Scripts\python.exe backend/manage.py worker --concurrency 1 --no-scheduler
```

Start the UI in a third terminal.

```powershell
cd frontend
npm.cmd ci
npm.cmd run dev
```

Open **http://127.0.0.1:5173** and sign in with `north.operator@demo.test` and the password you just set. Leave the two-factor code empty for this demo account. The API liveness endpoint is `/api/v1/health/live`.

### Try the heater case

1. Choose **Import stock** and select [the synthetic heater CSV](evaluation/fixtures/synthetic/syn-heater-batch-001.csv).
2. Map `external_id` to `internal_sku`, `brand` to `brand_on_record`, `model` to `label_model`, and `alternate_model` to `supplier_invoice_model`. Map `product_name`, `quantity`, and `location` to their corresponding fields.
3. Review the flagged duplicate and confirm import of the valid rows. Go to **Review queue**, select **Check stock against recalls**, and run screening.
4. Open the case for stock ID `0004170`. Open **Comparison**, inspect the model match and official notice, and add a synthetic label observation under **Evidence**.
5. To try the reviewer role, set a local password for `north.reviewer@demo.test` and sign in separately. Choose **Demo North Heaters (SYNTHETIC)** and follow the account's security prompts for privileged actions.

The fixture loads a saved notice with a checked SHA-256 hash. See [the evaluation notes](evaluation/README.md) for the expected outcome for each row and the limits of the development suite.

## Checks

Run the backend checks with the local PostgreSQL service running and the development requirements installed.

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests
.\.venv\Scripts\python.exe backend/manage.py makemigrations --check --dry-run

cd frontend
npm.cmd run lint
npm.cmd run test -- --run
npm.cmd run build
```

For the rule matcher, run `python backend/manage.py evaluate_agent --suite development` from the repository root with the virtual environment active. Its fixtures exercise one recall family and are intended for regression checks.

## Reference

| Document | What it covers |
| --- | --- |
| [OpenAPI specification](docs/openapi.yaml) | Authentication, inventory, cases, evidence, and assistant endpoints |
| [Technical design](PROJECT_MASTER_GUIDE.md) | Data model, workflow invariants, and design decisions |
| [Local packaging](docs/runbooks/local-packaging.md) | Container builds and smoke checks |
| [Local recovery](docs/runbooks/local-recovery.md) | PostgreSQL and evidence storage backup and restore |
