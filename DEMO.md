# FarmCo demo farm: what is in it and what to test

Start it with **start-demo.bat** (Windows) or **./start-demo.sh**. The first start builds the demo (about a minute) into `data/demo.db` on port **8001**.
Your real farm (`data/farmco.db`, port 8000) is never touched. To rebuild from scratch, delete `data/demo.db` and start again.

| Sign in | PIN |
|---|---|
| owner | Maize-Boss-2026 |
| manager | Hens-Eggs-Pass-26 |
| cashier | Till-Crate-4821 |
| cashier2 | Till-Basket-7305 |

The demo covers the last 120 days up to today, entered day by day through FarmCo's own rules.

## What is on the farm

| Department | What you will find |
|---|---|
| Cows | 5 bought (bulls, steers, a breeding cow, a heifer), 1 calf born on the farm, weighed every 2 weeks; 2 sold, 1 vet case each for mastitis and bloat |
| Goats | 10 bought plus 3 kids born on the farm; 3 sold, 1 died (with vet cost), breeding does held back from sale |
| Rams | 5 bought, 3 sold, 1 breeding ewe held back |
| Pigs | 6 weaners bought, 3 sold, 1 died, a sty roof paid for the pig department |
| Broilers | BRL-0001 and BRL-0002 sold (with deaths, weighings, feed, medicine, sorting and packing); BRL-0003 still growing with a stale weighing; 40 kg left unsold on purpose |
| Layers | LYR-0001 old flock sold off as meat after 45 days of eggs; LYR-0002 new flock laying daily, feed counted day by day, 3 hens died |
| Fish | FSH-0001 closed and almost sold out (mortality bursts); FSH-0002 newly stocked |

## Costs you can inspect (Costs screen)

- **General farm costs:** wages, electricity, borehole diesel, transport, pens (5 years), equipment (1 year), packaging, generator repair.
- **Department costs:** monthly feed for cows, goats, rams and pigs; vet visits; the pig sty roof.
- **Batch costs:** chicks, starter/grower/finisher feed with kilograms, vaccines, sorting, bags, pond treatment, pump.
- **One lump cost left unspread on purpose:** ₦900,000 bulk feed in the "All expenses" tab. Click its "Counted over" cell and spread it over 2 months, then watch the department costs change.
- Change a sharing rule as owner (bottom of General farm costs) and watch each department's share move.

## Credit sales (new)

Five trusted customers can buy now and pay later: Hotel Royale (limit ₦600,000), Mama Joy Catering (₦400,000), Bola's Kitchen (₦300,000), Iya Basira (₦200,000) and Kemi Bakery (₦150,000).
- **Transactions > Owing:** what is owed, how old it is, who is overdue, and a Receive payment button. Click a name for the full statement.
- **Bola's Kitchen** stopped paying, so it is overdue (flagged on Reports and blocked from more credit until it pays). Iya Basira pays in two parts.
- **At the till:** pick a credit customer, choose **Pay later** (or Split payment to take part now). A customer with no limit, or an overdue debt, is refused with the reason.
- **Insights > Profit and loss** shows how much customers still owe; the daily close shows money received on the day it came in, not the day of the sale.

## Today and repeating costs (new)

- **Today (manager and owner home screen):** vaccines due by flock age (tick Done), overdue debts, weighings, late pre-orders, regular orders due, pick-ups tomorrow and shifts left open. Demo: BRL-0003's Newcastle booster is 13 days late.
- **Costs > Repeating costs:** "Generator diesel" (weekly) and "Internet and phone data" (monthly) were entered once on day 12 and FarmCo recorded every date since. They show in All expenses as "(repeating)". Add your own with + Repeating cost.

## A quick tour

1. **Reports:** needs-attention list, best sellers, slow movers, month-by-month, busiest days and hours, today's close with two cashiers' shifts (one shift is left open on purpose).
2. **Herd > Broilers / Layers / Fish:** each batch shows sales and profit: percent sold, money received, margin, lost or used at home, stock still on hand.
3. **Costs > Profit by department:** sales, cost of what was sold, profit and margin for all seven departments.
4. **Orders > Pre-orders:** open (Kemi Bakery), overdue with a late fee (Mrs Ada Johnson), cancelled (Mr Ibrahim: 10% of the deposit kept), and collected ones, one late with the fee waived.
5. **Stock:** eggs by size, meat, fish and live animals in heads, with losses (broken, spoiled, gifts).
6. **Prices:** price changes in the log (goat +16% alerts the owner); try a price below cost+10% or above cost+30%.
7. **Settings (owner):** staff, sign-in activity, shift, shop rules, backup.
8. **Sell** as cashier: sell an animal by weighing it, sell eggs by the crate, take a deposit; the due standing orders (hotel eggs, restaurant chicken) are on the Sell screen.

Everything here is made-up practice data. Prices are in the range of Nigerian farm gate prices but are not advice.
