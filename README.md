# StockPilot v1.5 — Public Showcase Edition

StockPilot is a no-API-key inventory-management demonstrator built with Streamlit, pandas and explainable Python agents. This edition is designed for a **public, free Streamlit Community Cloud showcase** using synthetic sample data.

## What the public showcase does

- Loads the sample inventory, sales and supplier CSV files directly from this GitHub repository.
- Runs inventory inspection, reorder recommendations, demand forecasting, ABC analysis, EOQ and safety-stock calculations.
- Lets visitors explore specialist agents, supplier analysis, monitoring scans and purchase-order workflows.
- Allows visitors to create, approve/reject and progress sample purchase orders within their own browser session.
- Keeps each visitor's demo transactions in a separate temporary SQLite database under the host's temporary directory.
- Provides a **Reset my demo session** control to restore that visitor's sample stock and clear their temporary transactions.

## Important showcase limitations

This is a showcase, not a live multi-user business system:

1. The CSV files in `data/` are the read-only sample dataset stored in GitHub.
2. Each visitor gets a separate temporary database. Visitors do not see or modify one another's demo POs, receipts or stock movements.
3. Temporary transactions are not permanent. They may disappear when the browser session ends, the app sleeps, or Streamlit restarts/redeploys the app.
4. CSV/Excel uploads and shared dataset editing are disabled in public showcase mode.
5. Recurring background monitoring is disabled. Visitors can run one-off monitoring scans and optionally create sample PO drafts during that scan. Streamlit Community Cloud is not an always-on worker platform.
6. No supplier emails, external orders or payments are sent or made. Purchase-order actions are simulated internal records only.
7. Do not enter real business, customer, supplier, financial or confidential information.

GitHub stores the application source and synthetic CSV sample files. It is **not** used as a live transactional database. The temporary SQLite ledger is only for interactive demonstration during a browser session.

## Deploy to Streamlit Community Cloud

1. Push this project to a GitHub repository. The repository can remain private while connecting Community Cloud, but Community Cloud needs permission to access it.
2. Sign in at <https://share.streamlit.io/> using the GitHub account that owns the repository.
3. If the repository is private, open Streamlit Community Cloud **Settings → Linked accounts → Source control → Connect here** and authorize access to private repositories.
4. From the Streamlit workspace, click **Create app** → **Yup, I have an app**.
5. Select your repository, branch `main`, and main file path `app.py`.
6. Choose a memorable app subdomain, for example `stockpilot-showcase` if available.
7. Deploy. Streamlit installs the packages in `requirements.txt`.
8. Once deployed, check the app's sharing/visibility settings and set the app to **Public** so anyone with the link can view it. Keep the GitHub source repository private if you want to protect the source code; verify that Community Cloud offers public app visibility for the selected repository before sharing.

Official Streamlit guides:
- <https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy>
- <https://docs.streamlit.io/deploy/streamlit-community-cloud/get-started/connect-your-github-account>
- <https://docs.streamlit.io/deploy/streamlit-community-cloud/share-your-app>

## Repository layout

```text
stockpilot-cloud/
├── app.py
├── requirements.txt
├── .python-version
├── .gitignore
├── agents/
├── config/
├── data/
│   ├── inventory.csv
│   ├── sales.csv
│   └── suppliers.csv
├── models/
├── services/
└── tests/
```

## Run locally

This cloud showcase edition also runs locally in showcase mode by default:

```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS/Linux:
# source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

The application opens at `http://localhost:8501`.

## Test suite

```bash
python -m pytest -q
```

## About the agent engine

The current agents use deterministic, explainable Python logic and data tools. This version does not call Claude or any external generative-AI API. Forecast outputs, stockout estimates, ABC classification, EOQ and safety-stock calculations are decision-support estimates and should not be treated as purchasing guarantees.
