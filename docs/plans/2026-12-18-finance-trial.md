# Finance app trial: Firefly III vs Actual Budget vs Sure

Date: 2026-12-18. Status: trial deployed; decision due ~2027-01-02.

## Why a trial

The owner wants budgeting plus Hermes access, and leans to Sure for its bank
sync without a subscription. All three run side by side for two weeks on the
same data; one is kept, `modules/system/finance-trial.nix` is deleted and the
winner gets a proper module (Authentik login, restic, Telegram alerts, Hermes
tools in sba-mcp with work clients locked out).

## Accounts and how each app can get them

| Institution | Kind | Plaid (Sure) | SimpleFIN ($15/yr; Firefly, Actual, Sure) | CSV |
|---|---|---|---|---|
| Chase | checking, cards | yes; OAuth, app approval can take months | yes | yes |
| SoFi | checking/savings | yes | yes | yes |
| E*TRADE | brokerage | Investments product | yes | yes |
| Vanguard | brokerage/IRA | listed; Sure prefers SnapTrade for holdings | yes | yes |
| Empower | 401(k) | unreliable for some plans | varies | limited |
| WEX benefits | HSA/FSA | not found | not found | manual |

Plaid's free Trial plan (US teams created after 2026-04-15): 10 production
Items, enough for the six above. Firefly and Actual do not support Plaid.

## Setup

- Firefly III: `finance-firefly.<domain>`, signed in by Authentik
  (remote-user guard on `X-authentik-email`). CSV and SimpleFIN through
  `finance-firefly-import.<domain>` (needs a Firefly personal access token,
  made in Firefly under Options → Profile → OAuth).
- Actual Budget: `finance-actual.<domain>`, Authentik in front plus Actual's
  own server password (set on first visit). CSV/OFX/QFX import built in.
- Sure: `finance-sure.<domain>`, Authentik in front plus a Sure account
  (first visit). Plaid keys go in Settings → Providers.
- Keys are generated on the server (`/var/lib/finance-trial/secrets`), not in
  sops; trial data is not backed up.

## Scorecard (owner fills in, 1–5)

| | Firefly III | Actual | Sure |
|---|---|---|---|
| Loading 2–3 months of CSVs | | | |
| Categorizing a week of spending | | | |
| Monthly "where did it go" view | | | |
| Phone | | | |
| Investments / net worth | | | |
| Bank sync actually working | | | |

Hermes check (done by Claude before the decision): read last week's
transactions and add one test transaction through each app's API.

## After the decision

Delete the two losers' data (`/var/lib/firefly-iii`, `/var/lib/actual`,
`/var/lib/finance-trial`), remove this module and `firefly.nix` if unused,
write the winner's design doc.
