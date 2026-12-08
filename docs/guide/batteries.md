# Batteries, plans and perks

> **Status: Shipped.** Batteries are spent; **no money is charged**: there is no payment provider, and the product shows Batteries, never money amounts. Prices are **beta placeholders**, not calibrated to real costs. Plans are assigned by Qaulium AI staff.

Batteries measure compute. Every number you see — the cells in the top bar,
the drain of a run, the usage page — is read from one append-only **ledger**
on the server. Nothing stores a balance on the side.

Every account has Batteries. Your balance, plan and next recharge are on the **Batteries** page (account menu).

## Your battery

The top bar shows the active workspace's battery as cells: one per battery,
the last one filled to what is left of it (3.4 batteries = 3 full cells and
one at 40%). Above five batteries the count is written next to the cells.
Hover for the exact value and the date of the next recharge; ↻ counts down to
it. The cells pulse when the battery is low (under 20% of the monthly
recharge) and a dot appears when a spending alert fired.

Click it for the **Batteries** page: the charge, next recharge, use this month,
stored results; a chart of recharges and drains per day for 30 days (two
panels, each on its own scale, with a table view); drains by backend, by stage
kind and by project; the workflows that drained most, with their cache hit
rate and hints computed from your runs; what a battery buys; gifts, boosts,
budgets; and the ledger itself.

## What drains a battery

| work | drain |
|---|---|
| A simulator stage | its wall time on the worker × `rates.simulator_second` (0.01/s: 100 s per battery) |
| A classical hand-off stage | the same rate, for its (tiny) time |
| A real-QPU stage | the vendor's list price for the QPU seconds (or shots, tasks) used, plus the platform fee, converted into Batteries |
| Stored results over the plan's quota | `rates.storage_gb_month`, at each billing day |
| A run served from cache | **0** — and the ledger records the zero |

A run drains stage by stage as each finishes; the Run view shows it live and
the final amount comes from the ledger. A stage that fails is not charged. A
run in progress is never stopped for lack of charge — the next one is refused.

Before you run, the preview shows the expected drain: `~` from the median
runtime of earlier runs of the same circuit, exact for per-shot QPU prices,
`0` when the run would be served from cache, and `—` when nothing is known yet.

QPU prices are not guessed. Studio records the vendor's list
price with its source and the date it was read (IBM: per QPU second, read
2026-11-02), converts it into Batteries and adds a platform fee. A vendor
without a price is refused (`qpu_unpriced`) rather than charged a made-up
amount. The result is a number of Batteries: **no money is charged** by
Qaulium AI. With your organization's own IBM key the jobs run on your IBM
account, so IBM's terms for that account apply ([Hardware runs](/guide/hardware)).
IBM's local fake devices are simulators and drain as simulator time.

Estimate a month before you start:

<BatteryCalculator />

## Plans and perks

The plans are Free, Pro and Team. A plan sets
the monthly recharge, how much unused charge rolls over, included storage,
and perks the server enforces:

| perk | enforced where |
|---|---|
| simulator qubits | before the run (known widths) and when a stage compiles (hybrid stages) |
| runs at once | when a run is queued |
| private library items | when an item is saved or made private |
| real-QPU backends | when a run is queued |
| run history length | history lists, and opening, re-running or diffing older runs |
| members per workspace | when a member is added |
| priority queue | workers take priority runs first |
| cosmetics | profile badge, animated ring, canvas themes, node colour, share-link accent |

A refusal says which plan unlocks the perk; **Plans and perks** (account menu,
or the Batteries page) shows every plan side by side with live previews of the
cosmetic perks on your own name and canvas, and lets you switch on the ones
your plan includes.

There are no payments: no money is charged, and **Top up** on the Batteries page only says that payments are not enabled. On a hosted Studio, staff assign plans and grant
batteries in **Qaulium Admin** (a separate application with its own sign-in,
roles, two-person approval for large changes, and an audit log). To change your
plan, contact support. Assigning a plan starts a new billing month with that
plan's recharge.

## Billing months

Each workspace's month starts on its anchor day (when it was created, or last
given a plan). At the start of a month, once: stored results over quota are
charged, charge above the rollover cap is removed, and the plan's recharge is
added. It happens the first time the workspace is used that month and from a
background loop (every 5 minutes), so the countdown is real.

## Spend controls

- **Empty battery:** new runs are refused (cache hits still work).
- **Budgets:** an org admin can set a monthly budget for the workspace or for
  a member; runs stop when it is used up.
- **Alerts** at 50, 80 and 100% of the month's charge (or budget).
- **QPU confirmation:** a QPU run that drains at least `confirm_qpu_above`
  batteries asks first, showing the exact drain; the server runs it only if
  the confirmed amount matches.
- **Ask before costly runs:** your own threshold, on the Batteries page. Any
  run (simulator or QPU) estimated to drain at least that many batteries stops
  at the cost check and asks you to confirm. Leave it empty to be asked only
  for QPU runs.

## Gifts and boosts

Both are ledger transfers, so they show on both sides.

- **Gift** batteries to a person (by email; their personal workspace receives
  them) or to a class or team workspace you belong to. The receiver sees a
  gift card once.
- **Boost** a team workspace with batteries from another workspace. Batteries
  given in the last 30 days set its boost level (10 / 50 / 200 batteries), and
  each level adds perks for everyone in it: more runs at once, longer history,
  the priority queue. The Batteries page lists the contributors.

Only an admin of a workspace can give its batteries.
