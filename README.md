# FarmCo, Phase 1

A counter system for one farm shop. Cashiers enter sales and pre-orders, every record is stored with its date and time, and the manager and owner get sales reports.

## Setup on the shop computer (Windows)

1. Install **Python 3.11 or newer** from python.org. Tick **"Add python.exe to PATH"** in the installer.
2. Unzip this folder somewhere permanent, for example `C:\FarmCo`.
3. Double-click **`start.bat`**. The first start installs FarmCo (about a minute, internet needed once). A browser tab opens at `http://localhost:8000`.
4. First time only: the page asks you to set up the farm. Enter the farm name and the **owner's** name, username and PIN.
5. Go to **Prices** and set the price per kg for Chicken - Live, Chicken - Dressed, Cow, Goat and Catfish. Eggs are already set (Min ₦150 per egg, Max ₦200 per egg, so ₦4,500 and ₦6,000 a crate). Enter costs here too if you want profit reports.
6. Go to **Settings > Staff** and add the two cashiers and the manager.
7. Keep the black FarmCo window open while the shop is open. Closing it stops the system. Orders are saved the moment they are entered, so a power cut does not lose them.

macOS or Linux: run `./start.sh` instead.

**Receipts.** The receipt opens in a small window and prints to whatever printer the computer prints to. It is sized for an 80 mm thermal roll. In the print dialog, choose the receipt printer and set margins to "None" the first time.

**Backups.** FarmCo copies the database to the `backups` folder every night at 23:30 (if the computer is on) and keeps the last 30. Copy that folder to a flash drive or cloud drive every week. Settings > Backup shows the list and has "Back up now" and "Download everything as Excel".

**Restoring.** Close FarmCo, copy a file from `backups` over `data/farmco.db`, start FarmCo.

**Using a second device on the shop Wi-Fi.** Change `127.0.0.1` to `0.0.0.0` in `start.bat`, allow Python through the Windows firewall, then open `http://<shop-computer-ip>:8000` on the other device. Keep this on a trusted network only.

## What Phase 1 does

| Area | What it does |
|---|---|
| Sales | Cashier picks products, types kg or crates, takes cash, transfer or POS (or a split), prints a receipt. No credit sales: payments must equal the total. A double click never sells twice. |
| Products and prices | Chicken live and dressed have separate prices. Eggs Min and Max are priced per egg and sold by the full crate (30 eggs). Prices change only by manager or owner, each change is logged with who, when, old and new price, and a big change alerts the owner. Old orders keep the price they were sold at. |
| Pre-orders | Customer name and phone, pickup time, items, agreed deposit. **Pre-orders cannot be cancelled**, and the deposit receipt says so. Held for 24 hours after the pickup time, then **1% of the order total is added for each extra day**. At pickup the final weight sets the final price, the deposit is deducted and the balance is paid. A deposit is money held, not a sale, until collected. |
| Roles | Cashier: sells, takes pre-orders, sees only their own sales for today. Manager and owner: also costs, profit, prices, reports, voids, backup. Owner only: staff and shop rules. **Cashiers never receive cost or profit data from the server.** |
| Shifts | Each cashier has a shift. At handover they enter the cash counted, and FarmCo shows the difference from what the drawer should hold. |
| Voids | Orders are never deleted. A void needs a reason and a manager's or the owner's approval (a cashier enters the manager's username and PIN). Collected pre-order sales cannot be voided. |
| Reports | Sales, orders, average order, gross profit and margin; best sellers and slow movers ranked by money; sales by day, week or month; which months sold most and what made them stand out; busiest weekdays and hours; daily close with money received per method, per cashier and per shift. |
| Data | Nightly backup, Excel export of every order, item, pre-order, deposit and price change. |

## Rules you should know about

* **Late fee reading.** "1% added every day" is implemented as 1% of the estimated order total for each started day after the 24-hour hold, simple (not compounding). The hold counts from the **pickup time**. The manager or owner can waive the fee with a written reason. Change the hold hours and the percentage under Settings.
* **Deposits and cash.** A cash deposit counts as cash in the drawer of the cashier who took it.
* **Profit** uses the cost you enter per product. Sales made before a cost was entered show no profit, and reports say how much of the sales had a known cost.
* **Times** are stored in UTC and shown in Africa/Lagos time, so a sale at 00:30 counts on the right day.

## How the code is laid out (so later phases add to it, not rebuild it)

```
app/models.py        the whole database schema (Alembic migration in migrations/)
app/orders.py        sales, shifts, voids      app/preorders.py   pre-orders, deposits, late fee
app/pricing.py       prices, costs, settings   app/reports.py     all report numbers
app/api.py           HTTP routes and roles     app/backup.py      backup and Excel export
static/              the counter screens (plain JavaScript, no build step)
tests/               60-second automated test suite: python -m pytest
```

Design choices that keep Phase 2 and 3 from needing a rebuild:

* **Money is integer kobo and quantities are integer thousandths**, so totals never drift.
* **Every sale line stores a snapshot** of the product name, price and cost at that moment. History never changes when prices do.
* **Nothing is deleted.** Orders are voided with an audit row; products are switched off, not removed.
* **Variants** are separate products sharing a `family` (Chicken - Live, Chicken - Dressed), so a new variant such as Catfish - Smoked is just a new product, and reports can roll families up.
* **Migrations from day one.** Phase 2 tables (`expenses`, `batches`, `stock_movements`, `events`, animal tags) are new Alembic migrations: `alembic revision --autogenerate`. No existing table has to change.
* **Reports read the immutable order rows** with local-time grouping. When data grows, they can switch to pre-built daily summaries without changing the API.
* **`uuid` columns** on orders, pre-orders, deposits, products, customers and users are there for syncing the counter to a cloud copy later (offline-first counter, online dashboard and WhatsApp summary).
* **`alerts` table** already exists; Phase 3 anomaly alerts and low-stock alerts write to it.
* **Database:** SQLite on the shop computer is reliable for one shop and works offline. Set `DATABASE_URL` to PostgreSQL when you move to a server; the same migrations run.

## Run the tests

```
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
```

## Not in Phase 1 (by design)

Stock and loss tracking, expenses and batches, price change impact, forecasting, the WhatsApp daily summary and the ask-your-data AI layer. Phase 1 collects the clean sales history all of these need.
