# NutriGapLookup

Record a child's food intake and compare it with nutrition references. Clinicians select foods and amounts; AI agents choose assessment tools, while Python tools calculate nutrients.

![Architecture](assets/architecture/nutrigaplookup-architecture.png)

## Start the app

Use Python 3.12 and uv. From this folder:

```powershell
uv sync --frozen
Copy-Item .env.example .env
```

Enter your Nebius key in `.env`. For LangSmith tracing, add a key with workspace access; otherwise set `LANGSMITH_TRACING=false`. Then:

```powershell
uv run python app.py --host 127.0.0.1 --port 8502
```

Open http://127.0.0.1:8502/. Create a patient, enter foods and quantities, submit a day, then choose Compare nutrition. Add day creates additional dates without replacing earlier entries. New installations start with no saved patients. Environments and real API keys are not included.

## Project structure

| Folder | Purpose |
|---|---|
| web, controllers | Browser interface and local server |
| agents | Router, nutrition and report roles, with their prompts |
| tools/mcp, nutrition | Tool connection, source lookup and arithmetic |
| config, data/references | Population settings and nutrition references |
| data/sources | Required USDA archives and source manifests |
| data/golden | 300 real dietary inputs and separate expected answers |
| data/evaluations | Saved before/after results and judge evidence |
| evals, tests | Evaluation code and focused software checks |
| notebooks | Current results and optional reruns |
| docs, assets | Report, credits, demo script and diagram |

## Documentation

- [Project explanation and results](docs/SUBMISSION_REPORT.md)
- [Sources and reuse terms](docs/DATA_SOURCES.md)

## Evaluation

Open notebooks/01_golden_dataset_preparation.ipynb in VS Code, select the project Python environment and Run All. It displays the saved before-and-after results for all 300 cases. Live AI and judge calls are disabled by default; enabling them uses your account and may incur charges. The public notebook retains the current workflow; old experiments and raw-data preparation are omitted.

Application passes improved from 231/300 to 300/300 and judge passes from 229/300 to 300/300. Mean response time increased from 3.97 to 6.51 seconds. These results describe the saved dietary comparison task, not clinical accuracy or a guarantee for new cases. All 300 cases were used; the original split labels are historical and there is no untouched holdout.

Offline checks:

```powershell
uv run python -m unittest discover -s tests -q
uv run python -m evals.verify_frozen_gold
```

## Scope and privacy

Ages 4-18; usual-diet comparisons only. The app does not diagnose deficiency or predict recovery time. Special diets are outside scope. Missing source values may display as 0* but remain missing in calculations. Supplement and individualized energy assessments are incomplete. Longer diary histories and the simplified current screen need additional AI evaluation.

Patient records stay in data/private, which Git ignores. Names are removed from AI inputs; de-identified assessment content is sent to Nebius. Hosted traces redact patient content. This is a local demonstration, not an authenticated production medical-record service.

NHANES records are for statistical evaluation, not confirmed surgical patients. Do not attempt identification or linkage to identifiable records. USDA attribution and versions remain in source manifests. Private notes, credentials, environments, course materials and obsolete reports are excluded.

No open-source license has been selected for original project code. Public visibility alone does not grant unrestricted reuse. Third-party data and dependencies retain their own terms.
