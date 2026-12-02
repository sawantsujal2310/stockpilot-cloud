# StockPilot v1.5 — Local Agentic Inventory Management

StockPilot is a local, no-API-key inventory management prototype. It uses Python agents and deterministic decision logic for stock monitoring, demand forecasting, reorder recommendations, supplier analysis, autonomous purchase-order drafting and purchase-order lifecycle tracking.

**No Claude subscription, Anthropic API key, paid AI credits or cloud AI service is required.**

## What v1.5 adds

v1.5 adds a dedicated **Demand & Analytics** workspace while retaining the v1.4 purchase-order lifecycle and SQLite database schema.

- Compares 30-day moving-average, weighted moving-average, trend-adjusted and weekday-seasonal demand forecasts.
- Backtests eligible forecast candidates against the latest 14 days (or 7 days for shorter histories) and selects the lowest-WAPE candidate.
- Shows 7-, 30-, 60- and 90-day forecasts, recent demand trend, model MAE/WAPE/bias, a 90% planning range and an indicative probability of stockout during supplier lead time.
- Adds ABC classification based on trailing-90-day sales revenue.
- Adds estimated days of inventory, 90-day and annualized inventory turnover, a gross-margin-to-stock-value proxy, EOQ, optimized safety stock and optimized reorder-point estimates.
- Exposes editable planning assumptions: target service level (90/95/98%), fixed order cost per PO and annual holding-cost rate.
- Exports forecast, ABC/efficiency and reorder-economics data to CSV, plus a multi-sheet Excel management workbook.

These are local calculations. No Claude API, paid credits, external AI service or database migration is required for v1.5; the existing v1.4 `inventory_ai.db` can be reused directly.

The advanced forecast and EOQ/safety-stock outputs are decision-support analytics. The existing Reorder Agent and autonomous purchase-draft eligibility thresholds remain on the established v1.4 replenishment rules in this release; the v1.5 optimized quantities do not silently trigger or alter purchasing.

The v1.4 purchasing lifecycle remains available:

1. Create a purchase-order draft.
2. Human reviews and approves or rejects the draft.
3. For an approved PO, record that it was actually placed with the supplier (manual record only; the app does not send it).
4. Enter one or more goods receipts. Partial deliveries are supported.
5. Each receipt increases on-hand stock and decreases on-order stock in the persistent SQLite inventory balance ledger.
6. After the complete ordered quantity is received, close the PO.
7. Use completed PO delivery dates to calculate supplier on-time and actual lead-time metrics.

## Main capabilities

- Interactive inventory dashboard and product explorer.
- 25 sample products, sample sales history and six sample suppliers.
- Inventory Monitoring, Forecasting, Reorder, Supplier, Optimization and Central Decision agents.
- Model-compared advanced demand forecasting with recent holdout backtesting.
- Reorder recommendations and supplier risk scoring.
- Recurring local monitoring with configurable intervals.
- Optional autonomous purchase-order draft creation for urgent items, with configurable spending guardrails.
- Human approval/rejection queue.
- Purchase-order placement tracking, partial/full goods receipts and PO closure.
- Persistent stock/on-order balances, receipt history and audit log.
- Supplier actual-delivery metrics based on completed tracked POs.
- CSV and Excel uploads for inventory, sales and supplier data.

## Requirements

- Windows, macOS or Linux.
- Python 3.10 or later (Python 3.11 recommended; newer supported versions may work depending on package availability).
- Internet access for the first installation of Python dependencies only.

## Run on Windows

1. Extract the ZIP.
2. Open the extracted `inventory_ai` folder.
3. Double-click `run_windows.bat`.
4. On first run, the script creates `.venv` and installs the required packages.
5. Keep the black Command Prompt window open.
6. Open the local URL shown in the terminal, normally `http://localhost:8501`.

The app and its monitoring worker run locally. Closing the terminal or stopping Streamlit stops scheduled monitoring.

### Manual start (PowerShell)

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
streamlit run app.py
```

If PowerShell blocks activation:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

## Upgrade from v1.4 and preserve your records

**Do this before launching v1.5 for the first time.**

1. In the v1.4 Command Prompt window, press `Ctrl+C`. If Windows asks `Terminate batch job (Y/N)?`, type `Y` and press Enter.
2. Download and extract v1.5 into a **new folder**. Keep the v1.4 folder as a backup.
3. Open the old v1.4 `inventory_ai` folder and copy `inventory_ai.db` (the database file alongside `app.py`).
4. Open the new v1.5 `inventory_ai` folder and paste `inventory_ai.db` beside the new `app.py`.
5. If Windows asks to replace a file, replace only the new v1.5 database after making a backup of it. The v1.5 ZIP does not need to include a database file; if you already launched v1.5 once, close it before replacing its database.
6. Double-click the new v1.5 `run_windows.bat`.
7. Open `http://localhost:8501` and check **Reorder & Purchase Orders** for your previous PO records and **Autonomous Monitoring** for monitoring history.

v1.5 retains the v1.4 database structure. Existing purchase orders, approval statuses, audit records, monitoring runs, goods receipts and stock balances remain in the copied database. No database migration is required.

## Purchase-order lifecycle

The approval status and fulfilment status are separate fields.

### Approval status

- `PENDING_APPROVAL`: waiting for a human decision.
- `APPROVED`: approved internally.
- `REJECTED`: rejected internally.

### Fulfilment status

- `NOT_ORDERED`: internally approved, but no actual supplier order has been recorded.
- `ORDERED`: the user has recorded that the order was placed outside StockPilot.
- `PARTIALLY_RECEIVED`: one or more partial deliveries have been recorded, but quantity remains outstanding.
- `RECEIVED`: the full ordered quantity has been recorded as received.
- `CLOSED`: a fully received PO has been formally closed.

### Workflow

1. In **Reorder & Purchase Orders**, approve a pending PO.
2. Expand the PO under **Order placement and goods receipt**.
3. Enter the date the order was actually placed, the expected delivery date and an optional supplier reference. Select **Record order placed with supplier** only after you have actually placed it outside StockPilot.
4. When goods arrive, enter the received quantity, receipt date, unit cost, delivery reference and any condition/discrepancy notes. You can record multiple partial deliveries.
5. The app rejects receipts that exceed the outstanding quantity or are entered before the order is recorded as placed.
6. After the full quantity is received, select **Close completed PO**.

**Important:** These actions update internal records only. StockPilot does not send supplier emails, transmit purchase orders, call supplier APIs, make payments or independently verify physical deliveries. Only record quantities that were actually received and checked.

## Inventory balance persistence

Current stock and on-order quantities are saved in `inventory_ai.db` and overlaid on the active inventory dataset after app reruns/restarts. Recording an order as placed adds its quantity to on-order stock. Each goods receipt adds the received quantity to on-hand stock and subtracts it from on-order stock.

Uploading a new inventory file is treated as a fresh stock-count baseline: its `current_stock` and `on_order` columns replace the saved balances for the products in that import. Include accurate physical stock and outstanding on-order quantities in the file. The **Reset to sample data** button also resets the stock balances to the sample dataset while retaining purchase-order and audit history.

Sales and supplier uploads are session-based, as in earlier versions. If you need them after restarting the app, upload them again.

## Supplier delivery performance

The **Suppliers & Optimization** page continues to show the supplier dataset's original on-time rate and average lead time. Once a PO has been fully received and has both an actual order date and expected delivery date, StockPilot also shows recorded completed-order count, on-time/late count, recorded on-time rate and average actual lead time.

These metrics are based only on the completed, tracked purchase orders entered in StockPilot. They are not a supplier-integrated live feed.

## Autonomous replenishment guardrails

On **Autonomous Monitoring**, the optional automatic draft feature is disabled by default. When enabled, it can create internal drafts only for `URGENT REORDER` recommendations. Default limits are:

- Maximum value per draft: ₹10,000.
- Maximum total draft value per scan: ₹25,000.
- Maximum drafts per scan: 3.
- Maximum outstanding autonomous drafts: 3.
- Maximum outstanding autonomous draft value: ₹25,000.

It also caps quantities at maximum stock, blocks duplicate open POs, and applies a 7-day cooldown after a rejection. A PO remains an open commitment until it is closed or cancelled. A closed PO no longer blocks a future reorder recommendation.

## Data upload formats

Open **Data & Settings** to download templates or upload `.csv`, `.xlsx` or `.xls` files.

### Inventory file — required columns

`product_id, product_name, category, supplier_id, current_stock, min_stock, max_stock, safety_stock, unit_cost, selling_price, lead_time_days`

Optional: `on_order, reorder_point`.

### Sales file

`date, product_id, units_sold`

Use parseable dates and non-negative sales quantities. Multiple rows for the same product/date are summed for analysis.

### Suppliers file

`supplier_id, supplier_name, avg_lead_time_days, on_time_rate`

`on_time_rate` must be between 0 and 1 (for example, `0.94` means 94%).

## Testing

```powershell
pip install pytest
pytest -q
```

The v1.5 build was validated with **32 automated tests passing**, including legacy database migration, partial/full receipt, over-receipt rejection, stock balance persistence, supplier delivery metrics and replenishment after PO closure. Python modules compile successfully. The Streamlit browser UI was not launched in the build environment, so verify the interface on your computer after installation.

## Important limitations

- This is a local prototype, not a hosted 24/7 production service.
- No generative LLM is used. The local assistant uses programmed intent matching and deterministic rules; it will not understand every arbitrary question like a general-purpose chatbot.
- Forecast model selection is based on a short holdout backtest and is not a guarantee of future accuracy. The stockout probability and planning range use a simple normal approximation and should be treated as indicative. Weekday seasonality is only eligible when sufficient history exists.
- Supplier performance reflects only dates manually recorded in completed POs.
- Physical receipt correctness depends on the user entering accurate counts and references.
- Before real deployment, add authentication, role-based permissions, automated backups, durable dataset management, formal stock adjustment controls, ERP/POS integration, and external purchasing controls.
