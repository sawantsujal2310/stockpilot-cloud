# Deploy StockPilot v1.5 to the public web (Render)

This package is configured for a **single shared StockPilot workspace** hosted on Render in Singapore. After deployment, Render provides a public HTTPS URL such as `https://stockpilot-shared-workspace.onrender.com`.

## Before you deploy: important behaviour

- Anyone with the URL **and the shared workspace password** can sign in. This build does not yet have separate user accounts or role-based permissions.
- All signed-in users share the same inventory, sales dataset, supplier dataset, purchase orders, receipts, monitoring history and audit log.
- Uploading inventory/sales/supplier files or resetting sample data changes the shared workspace for everyone. Coordinate imports with other users.
- Use only demo or non-sensitive data at this stage. Do not upload confidential customer, employee, supplier-contract or financial data until individual accounts, roles, stronger operational controls and a formal backup/recovery process are implemented.
- The service is configured for one instance because the SQLite database and in-process monitor are shared on a single persistent disk. Do not enable autoscaling or create a second instance.
- Scheduled monitoring runs inside the web-service process. It stops when Render restarts or redeploys the service. After deployment maintenance, sign in and start monitoring again.
- Purchase orders remain internal records. StockPilot does not email suppliers, transmit orders or make payments.

## Hosting choice and expected cost

This deployment uses **Render Web Service + 1 GB persistent disk**. Render documents that a service's filesystem is ephemeral by default, while persistent disks are available on paid web services. This matters because StockPilot stores purchase orders, stock balances, receipts, monitoring history and audit events in SQLite, and uploaded CSV datasets must survive restarts/redeploys.

The Blueprint selects Render's Starter web-service plan. Render's currently published pricing lists this compute at **US$7/month** and persistent SSD storage at **US$0.25/GB/month**. A 1 GB disk therefore makes the baseline approximately **US$7.25/month**, before taxes or any additional usage. Verify the current price in Render before confirming billing.

Singapore is selected as the available Render region closest to India among Render's listed regions. Render's documented regions include Singapore, Frankfurt and several US regions.

## Part A — Put the code in GitHub

1. Create a GitHub account if you do not already have one.
2. Create a **private** repository named `stockpilot-cloud`.
3. Extract `StockPilot_Cloud_Deployment_v1.5.zip` on your computer.
4. Open the extracted folder. It should contain `app.py`, `agents/`, `services/`, `data/`, `requirements.txt`, `render.yaml` and this guide.
5. Upload the **contents of this folder** to the root of the private GitHub repository. Do not upload `inventory_ai.db`, `.env`, or any real business dataset. The `.gitignore` excludes the database and shared-data folder.
6. Commit the files to the repository's `main` branch.

## Part B — Create the Render service

1. Create/sign in to a Render account at https://render.com/.
2. In the Render Dashboard, choose **New → Blueprint**.
3. Connect GitHub and select your private `stockpilot-cloud` repository.
4. Render detects the `render.yaml` Blueprint. Review the service settings before creating it:
   - Service: `stockpilot-shared-workspace`
   - Region: `Singapore`
   - Plan: `Starter`
   - Persistent disk: `1 GB`, mounted at `/var/data`
5. When prompted for `STOCKPILOT_ACCESS_PASSWORD`, enter a strong, unique password (prefer 16+ characters). Store it in a password manager and share it only with people you trust to edit the same workspace.
6. Confirm the paid plan and disk charges in the Render UI, then create/deploy the Blueprint.
7. Open the service's **Logs** tab. Wait until the deploy reports that it is live.
8. Open the `onrender.com` URL shown near the top of the Render service page. It should show the StockPilot sign-in screen. Enter the shared password.

## Part C — Restore your existing StockPilot database

Do this **before inviting other users**.

1. On your Windows computer, stop the local StockPilot app with `Ctrl+C` in its Command Prompt window. If asked `Terminate batch job (Y/N)?`, type `Y` and press Enter. This lets SQLite finish writing pending changes.
2. Find the local `inventory_ai.db` file beside the local `app.py` in your v1.5 `inventory_ai` folder.
3. Sign in to the hosted StockPilot URL.
4. Open **Data & Settings**.
5. Expand **Restore an existing StockPilot database (migration from your computer)**.
6. Select your local `inventory_ai.db`, tick the replacement confirmation, then click **Validate and restore database**.
7. StockPilot checks the SQLite integrity and required StockPilot tables, backs up the current hosted database, then restores the uploaded database.
8. After the app refreshes, verify the purchase-order list, goods receipt history, inventory balance, and monitoring history.

If your local database is not available, you can still use the hosted app with its sample database. Do not upload a text-editor copy of the SQLite file; select the original `.db` file through the file picker.

## Part D — First hosted checks

1. Open **Reorder & Purchase Orders** and verify the known PO records.
2. Open **Inventory** and verify P100/P108 stock balances.
3. Open **Autonomous Monitoring**. Monitoring is stopped after a fresh deploy; configure the interval and explicitly start it.
4. Keep automatic purchase-order drafts disabled until you have verified the live shared dataset and guardrails.
5. Share the public URL and workspace password with your intended testers.

## How to update later

When you push code changes to the connected GitHub branch, Render can automatically redeploy the service. The `/var/data` persistent disk retains the SQLite database and shared datasets. The service may be briefly unavailable during a disk-backed redeploy, and the in-process monitoring thread stops; start monitoring again after the deployment is live.

Before major upgrades, download/retain a copy of the current `inventory_ai.db` and verify it locally. Render documents daily persistent-disk snapshots, but keep an independent backup too.

## What this is / isn't

This gets StockPilot off `localhost` and onto a shareable HTTPS web address. It is a **single shared workspace protected by one shared password**, not an open anonymous demo and not yet a multi-company SaaS platform. Anyone with the shared password can make changes visible to all other users. Individual accounts, roles (viewer/operator/approver/admin), user-attributed audit events and multi-tenant data separation are planned for later hardening (the v1.8 milestone).

For larger teams or concurrent multi-instance scale, migrate from SQLite + a single persistent disk to a managed PostgreSQL database and move recurring monitoring into a separate worker/queue. Render notes that a persistent disk is attached to one service instance and prevents scaling that disk-backed service horizontally.
