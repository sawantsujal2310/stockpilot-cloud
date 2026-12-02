# Deploy StockPilot to Streamlit Community Cloud (free showcase)

This package is configured for **Option A: a public showcase using synthetic sample data**. It does not require Render, Neon, a paid hosting plan, an API key, or a database service.

## Before deploying

- Confirm `app.py`, `requirements.txt`, the `agents/`, `services/`, `config/`, `models/`, `data/` and `tests/` folders are in the root of the GitHub repository.
- Keep `data/inventory.csv`, `data/sales.csv` and `data/suppliers.csv` in the repository. These are synthetic demo inputs.
- Do not upload `inventory_ai.db`, any other `.db`/`.sqlite` file, `.env`, passwords, API keys, backups, or real company data.
- `render.yaml` is not used by Streamlit Community Cloud. It may be removed from the repository to avoid confusion.

## Authorize the repository

1. Open <https://share.streamlit.io/> and sign in with GitHub.
2. For a private GitHub repository, open your Streamlit username menu → **Settings** → **Linked accounts**.
3. Under **Source control**, click **Connect here** and authorize Streamlit to access private repositories.
4. Confirm your GitHub account has admin access to the repository.

## Deploy

1. In your Streamlit workspace, click **Create app**.
2. Choose **Yup, I have an app**.
3. Repository: `stockpilot-cloud` (or the repository name you chose).
4. Branch: `main`.
5. Main file path: `app.py`.
6. Optional subdomain: `stockpilot-showcase` if available.
7. Click **Deploy**.

Streamlit Community Cloud reads dependencies from `requirements.txt` and builds the application.

## Make it shareable

After the app is deployed:

1. Open the app's management/settings menu in Streamlit Community Cloud.
2. Find the app visibility or sharing setting.
3. Open **App settings → Sharing** and set **Who can view this app** to **This app is public and searchable**.
4. Copy the `https://<your-app-name>.streamlit.app` link and test it in a private/incognito browser window.

A private source repository can require additional GitHub authorization. Check the app's effective visibility before distributing the link. Do not make the repository public solely to make the app public unless you are comfortable exposing all source files and bundled datasets.

## What persists and what does not

- Source code and synthetic source CSV files persist in GitHub.
- Every visitor receives the same read-only sample dataset at session start.
- Each visitor's stock movements, receipts, demo purchase orders, chat history and scan history are isolated to that Streamlit browser session using a temporary database.
- Temporary transactions are not guaranteed to survive a session ending, app sleep, restart or redeploy.
- Demo actions do not write changes back to GitHub.
- Background recurring monitoring is disabled in showcase mode. Use one-off scans from the Autonomous Monitoring page.

This is intentional: the target is a free, low-maintenance, shareable product demonstration, not a production shared inventory database.

## Safety

Do not enter real business records. Do not use this public showcase to approve or manage actual purchases. StockPilot does not connect to suppliers or make payments.
