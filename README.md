# FarmCo, Phase 2.5 (includes Phases 1 and 2)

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

## What Phase 2 adds (manager and owner screens: Insights, Stock, Costs)

**Upgrading from Phase 1:** close the FarmCo window, unzip this package over your old FarmCo folder (say yes to replace files; your `data` and `backups` folders are not in the zip, so they stay untouched), then start FarmCo as usual. The database upgrades itself on start and past sales are carried into the stock history. A backup is made first.

- **Costs**: group spending into *batches* (a flock, a pond, a cycle). Add expenses (feed, labour, vet...) to a batch. FarmCo divides what was spent by what the batch produced to suggest a cost per kg or per egg. Nothing changes until you press **Use** (under Costs > Suggested costs, or beside the cost box on Prices). Old sales keep the cost they were sold with. Dressed cost is worked out from the live cost and your real dressing yield.
- **Stock**: stock is the sum of everything recorded: production, sales (automatic), losses (died, broken, spoiled, given, home use), counts and dressing. Do a **Count** for each product once to set the starting point; later counts record the difference as a correction. Selling is never blocked by stock, but negative stock is flagged. Eggs are sold oldest first and can warn you when a lot is older than its shelf life. Low-stock alerts are set under *Rules*.
- **Dress birds**: live kg goes down, dressed kg goes up. FarmCo learns your yield % and shows the dressed price at which you break even versus selling live.
- **Animals**: tag cows and goats, record weights and costs. At the counter the cashier picks the tag; sold animals show profit per animal and cost per kg gained. Cashiers never see costs.
- **Insights**: profit and loss (cash view and margin view, side by side), price-change impact (14 days before and after, with events listed as other possible causes), egg Min/Max and live/dressed mix, customer types, pre-order outcomes (pickup rate, late fees charged and waived, deposits held on overdue pre-orders), events (festivals, promotions) and standing orders.
- **Standing orders**: a regular customer's weekly order. On that day the Sell screen shows a banner; one tap loads it into the cart. Nothing is sold automatically.
- **Reports** now lists stock and pre-order attention items, and the months table shows events and the products that moved each month.

Honest limits: stock on hand is only as good as what is recorded and counted; suggested costs need batches with both spending and output; price-impact verdicts are a guide, not proof.

## What Phase 2.5 adds: the cow and goat herd

**Upgrading from Phase 2 (or Phase 1):** close FarmCo, copy this folder's contents over your old FarmCo folder (replace files; your `data` and `backups` are not in the zip), start FarmCo. The database upgrades itself and a copy of the old one is saved first in `backups` as `before-upgrade-….db`.

- **One record per animal**, found by its ear-tag serial number (COW-0001, GOA-0001... generated, never reused). Sex, date of birth (or estimate), breed, mother, where it came from, weights, health record, costs. Managers register animals under **Herd > All animals**.
- **Weekly weigh-in:** **Herd > Weigh-in day** lists every animal, the longest since weighed first. Any staff member types the weight beside each tag.
- **Health:** any staff member can report a health problem on an animal. Only managers and owners read the record or enter medicine costs. Entries are never deleted, only corrected with a reason.
- **Selling live cows and goats:** the cashier picks the animal by tag, weighs it at the counter and types the weight; the price is weight × price per kg. Males are for sale by default. A female (or any animal) is sold only after a manager or owner puts it up for sale, which is logged with a reason. Cows and goats cannot be pre-ordered or put on a standing order. Cashiers see tag, sex, age, weight and price per kg, never costs, profit or health history.
- **Shared herd costs:** feed, electricity, transport and similar costs for the whole herd are added as *shared cow and goat herd upkeep* (Herd > Herd upkeep, or Costs > Expenses). Each month's total is split by weight-days, so bigger animals and longer stays carry more, and an animal that stays for years keeps collecting its share. Medicine goes on the animal's own record.
- **Value and profit:** a bought animal starts at the price paid. An animal born here starts at birth weight × price per kg, so reports show two figures: *cash profit* and *profit over what it cost* (after its starting value). Each animal shows carried cost, break-even price per kg, and what it is worth now.
- **Keeping prices honest:** cost never sets the price. It shows a break-even per kg, flags animals that cost more than they are worth, animals that have stopped gaining weight, and a keep-or-sell estimate for one more month. The upkeep of animals that are not for sale (for example breeding females) is shown, not hidden.
- **Fish:** tracked by pond or batch (Costs > Batches). Weigh a sample to follow growth; fish are weighed again at sale.

Honest limits: upkeep shares are estimates, only as good as the weights and costs recorded. An animal with no weight on record carries no upkeep until it is weighed. Weights need two weeks of history before growth signals appear.

## Not yet built

Forecasting, the WhatsApp daily summary and the ask-your-data AI layer. Phase 1 and 2 collect the clean history these need.

## Phase 3, step 1: departments, batches, general costs

**Herd is now a set of department pages**: Cows, Goats, Rams, Pigs (any kind can be added with "+ New animal kind"), Broilers, Layers and Fish. Each animal still has its own serial number, date of birth, weights and costs; kinds are never mixed.

- **General farm costs** (Costs screen): wages, electricity, structures and other bills with no department. They are shared across the departments by the live weight each carries, then between animals or batches by weight-days. A department's own costs (goat feed) and costs of one animal or batch go straight where they belong.
- **Broiler and fish batches** have serial numbers (BRL-0001, FSH-0001). Record deaths (mortality % is shown), feed (with kg for feed conversion), medicine, sorting and packing. Closing a batch needs the overall weight of what is left (for example 920 birds, 2300 kg gives 2.5 kg average). Only then does the weight join stock. The cost per kg already includes the dead birds.
- **Layer flocks** (LYR-0001): record eggs every day; stock goes up as you save, and saving the same day again corrects it. A flock is sold off as meat only after the owner or manager puts it up for sale.
- **Stock for cows, goats, rams and pigs is counted in heads.** Live birds are no longer sold: "Chicken - Live" is switched off on upgrade (old orders keep it).
- **Costs update automatically**: after every expense, closing or egg entry, each product's cost follows the batches behind the stock on hand.
- An animal priced by cost shows its fixed asking price at the counter.

Upgrading: copy this folder over the old one as before. The database migrates itself (0004 and 0005) and a copy of the old data is saved in `backups/before-upgrade-...`. Older shared herd costs become general farm costs.

Still to come (step 2): Orders tab with Pre-orders, Shift moved into Settings, pre-order cancellation with 10% fee, too low / too high price alerts, department profit and loss.

### Changes after step 1
- **Costs go only on animals that are up for sale.** Feed, wages and other shared costs are charged only for the days an animal was for sale, so a breeding female carries her price and her own medicine, nothing more. The money is still recorded as spent.
- **At the counter: price = set price per kg x kg on the scale.** The cost-plus-profit figure on an animal's profile is advice (it shows the price per kg that would give your profit %).
- **Orders and Pre-orders are one page** (two tabs).
- **Only the owner can delete** an animal profile (not a sold one) or an unused batch. Its own costs are cancelled, its share is not handed to other animals, and a record is kept under Herd > Deleted records. Serial numbers are never reused.

## Safer accounts (Phase 3, security)

- **Setup code.** On a brand-new database FarmCo prints a one-time code in the black window (and saves it in `data/setup-code.txt`). The owner must type it on the setup page, so nobody else on the network can claim your farm. Wrong codes are slowed down; the code stops working once the owner exists.
- **PIN rules.** Owner 10+ characters, manager 8+, cashier 6+. Easy ones (1234, 111111, password12, a run of digits, your username) are refused. Passphrases such as three words work well.
- **One-time codes.** New staff and reset PINs get a code like `TCX7-V3FW`, shown once to the owner. The person must choose their own PIN at first sign-in and can do so any time by clicking their name at the top.
- **Lock-outs.** 5 wrong PINs for a name on a device locks it for a while, longer each time, even if the right PIN is then typed. Remembered across restarts.
- **Sessions.** Resetting a PIN, switching someone off or changing their role signs them out everywhere. Managers and owners are signed out after 60 idle minutes (`FARMCO_IDLE_MINUTES`).
- **Web protection.** Requests from other websites are refused, pages cannot be framed, strict content rules, cookies are SameSite=strict.
- **Sign-in activity.** Settings (owner) lists sign-ins, failures, lock-outs, PIN resets and account changes.
- **Forgot the owner PIN?** On the farm computer: `python -m app.cli reset-owner USERNAME` prints a one-time code.

## Phase 3, step 2: balance, batch results and department profit

**Costs now follow the days they cover.** When you add a farm or department cost (bulk feed, a new pen) choose how long it lasts: feed for 2 months, a structure for 5 years. FarmCo counts only the part that belongs to each month. Existing lump costs: Costs > All expenses > click the "Counted over" cell and choose a period. This is what fixes a huge one-month figure such as ₦11M on Cows.

**Each kind of general cost has its own sharing rule** (Costs > General farm costs, bottom): by weight, by number of animals, equally, or by owner percentages. Defaults: feed and medicine by weight, wages and transport by animals, electricity and structures equally. Only the owner can change them.

**Upkeep of animals not for sale** (breeders, young stock) is now a real cost shown on its own line. It is kept off the price of the animals for sale, but it is no longer pushed onto them either.

**Unclaimed overhead** (general cost from months when nothing was on the farm) is shown in every profit and loss and on the Costs screens. Money paid in advance for future months is shown as "prepaid".

**Every broiler, fish batch and layer flock now shows its sales and profit**: % sold, money received, average price, cost of each kg or egg, lost or used at home, still in stock, profit and margin, "sold out" status, and profit if the rest sells. Sales are matched to the oldest stock first.

**Layers:** the hens' price is spread over their laying months, so eggs carry only the part used up; the rest is the flock's value left, which comes back as meat cost when the flock is sold. Hens that die take their remaining value with them.

**Weights:** batches with no sample weighing for 7 days show "weights guessed" and an alert. Closed batches with unsold stock after 5 days raise an alert.

**Profit by department** (Costs > Profit by department): sales, cost of what was sold, profit and margin, and money spent in the period, for every department and the whole farm.

**Pre-order cancellation:** manager or owner cancels an open pre-order; the farm keeps 10% of the deposit (changeable in Settings) and the rest is refunded from the till. **Price alerts:** Prices shows "too low" under 10% and "too high" over 30% profit over cost (changeable) and asks before saving. **Shift** now sits under Settings for managers and the owner; cashiers keep it in the menu.

Database: migration 0008 adds `expenses.covers_days`. Your data is kept and a backup is made first.

## Practice farm (demo)

`start-demo.bat` / `./start-demo.sh` builds and opens a realistic demo farm (4 months of activity, all departments and all kinds of cost) in its own database on port 8001; your real data is never touched. See **DEMO.md** for what is in it and a test tour.

## Credit sales

A manager gives a trusted customer a credit limit (Transactions > Owing). At the till, pick that customer and choose **Pay later** (or take part of the money with Split payment). The Transactions > Owing lists who owes, how old each debt is and who is overdue (setting `credit_due_days`, default 14). Receiving a payment clears the oldest sales first and goes into the till of whoever took it. An overdue customer cannot buy more on credit until they pay. Database migration 0009 runs by itself with the usual pre-upgrade backup.

## Repeating costs

**Costs > Repeating costs:** enter wages, diesel, rent or data once (weekly or monthly). FarmCo records each one as a normal expense on its date, and catches up any dates missed while the computer was off, never twice. Stopping one keeps what was already recorded.

## Suppliers, payables, month-end report, second backup copy

- **Suppliers and payables:** Transactions > Payables. Add suppliers, then when you add a cost pick the supplier and type what you paid now; the unpaid part is listed until you pay it (oldest bill first). Overdue bills (setting `supplier_due_days`, default 14) and supplier price rises are included in the Advisor's checks. Enter the kilograms on feed purchases to see the price per kg over time. Migration 0011 adds the tables.
- **Month-end report:** Reports > Sales and money > Month-end report (PDF). Needs `reportlab` (in requirements.txt; run `pip install -r requirements.txt` after upgrading).
- **Second backup copy:** Settings > Backup: choose a USB or cloud-synced folder; every backup (nightly and "Back up now") is copied there, and the screen tells you if the stick is not plugged in. The owner can also download a backup file.

## Advisor (Reports > Advisor, owner only)

A chat, like any chatbot, that answers questions about the farm from FarmCo's own numbers (sales, costs, profit, departments, batches, debts, prices, staff activity, losses). It runs on **Groq**: get a key at console.groq.com and paste it on the Advisor screen (or set `GROQ_API_KEY`); the model is the setting `advisor_groq_model` (default `openai/gpt-oss-120b`).

How it is kept from making things up:
- It can only learn figures by calling FarmCo's own calculations (13 lookups). It never sees raw records and never does the arithmetic.
- Every amount, percentage and weight in an answer is checked against what the lookups returned. A mismatch makes it rewrite; a figure that still cannot be matched is marked in red and should not be relied on.
- It must say "I don't have that in your records" instead of guessing, and general advice is labelled as not coming from your records.
- Each answer shows which records it came from.
Privacy: only summary figures leave the computer. PINs, phone numbers and receipts are never sent; customer, supplier and staff names are replaced by codes (Customer-01) and put back in the answer here. Chats are saved (owner only) and can be deleted. Needs internet. Migrations 0012 and 0013; `httpx` is in requirements.txt.

Reports now has two tabs: **Report** (sales and money, month-end PDF) and **Advisor**.
