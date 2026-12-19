# Finance app trial: Firefly III vs Actual Budget vs Sure

Date: 2026-12-18. Status: ended early 2026-12-19, **Sure chosen** (free US bank
sync through Plaid's Trial plan, best investments view). Built as
`modules/system/sure.nix`; see "Outcome" below.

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

## Outcome (2026-12-19)

The owner picked Sure without running the full trial. `finance-trial.nix` is
gone; `modules/system/sure.nix` serves Sure at `finance.<domain>`:

- **Sign-in:** Sure's own OpenID Connect against Authentik (`sure-oidc`,
  confidential client, PKCE), so the mobile app and API keys work without
  forward auth. Local passwords are off except a super-admin break-glass.
  Caddy redirects `/registration` to the sign-in page (a fresh install sends
  visitors there, and the open form would let anyone make an account).
- **Verified email:** authentik's default email scope says
  `email_verified: False` and Sure refuses that; providers with
  `emailVerified = true` get the "Email (verified)" mapping instead.
- **Secrets:** generated once on the server (`/var/lib/sure/secrets`, in
  restic); Authentik gets the client secret from `/run/sure/authentik.env`.
  No sops, since the agent cannot edit the secrets file.
- **Backups:** `sure-db-dump` (pg_dump from the container) runs before both
  restic jobs; `/var/lib/sure` is backed up without the live Postgres directory.
- **Alerts:** the containers, `sure-prepare` and `sure-db-dump` on Telegram.
- `firefly.nix` stays (disabled): `secrets.nix` still reads its option.

Left over: the trial's `finance-firefly`, `finance-firefly-import`,
`finance-actual` and `finance-sure` DNS records (Cloudflare dashboard), and the
trial's data directories (`/var/lib/finance-trial`, `/var/lib/firefly-iii`,
`/var/lib/private/actual`).

- **Plaid:** keys in Sure's Settings → Providers (Production). OAuth banks
  (Chase) need `https://finance.<domain>/accounts` under Allowed redirect URIs
  in the Plaid dashboard (Sure sends `accounts_url`); without it Link fails
  with "We couldn't open Plaid right now" and the log says `INVALID_FIELD -
  OAuth redirect URI must be configured`. Webhooks reach `/webhooks/plaid`
  directly (no forward auth); nothing to configure.

Next: Hermes access (`finance_*` tools in sba-mcp through a Sure API key,
personal only), and Plaid once approved.
