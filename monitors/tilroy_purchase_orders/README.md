# Tilroy purchase-order monitor

Read-only daily check that the Tilroy purchase orders of a tenant are mirrored in Optiply (buy orders, buy order lines, receipt lines). First use: TwiceAsNice, Hotglue tenant / Optiply account 1384, coupling 1651.

## What it checks

1. Enumerates every Tilroy purchase order (`GET /purchaseapi/production/purchaseorders`, every page, count verified against `X-Paging-ItemCount`).
2. Applies the import ETL's scope: header warehouse in the configured shops (`shop_ids` ∪ `shop_numbers`, resolved through `/shopapi/production/shops`); a distributed order stays only when a non-cancelled line allocates a positive share to a configured shop. Everything else is listed under `Excluded:` with its reason.
3. Loads all Optiply buy orders and receipt lines of the account (`page[limit]=100`, count verified against `totalResourceCount`) and matches `tilroyId` / line `id` through `remoteIdMap[<coupling>]`.
4. Per order:
   - `cancelled`: counted as an exclusion, never compared.
   - `delivered`: the buy order must exist and be `completed`; no line comparison.
   - `open` / `backorder` / `draft`: line id sets and counts must match; each buy order line `quantity` must equal the ETL fork's ordered quantity (ordered for open/backorder/draft/delivered lines, 0 for cancelled lines, allocation share for distributed lines, decimals kept); the sum of receipt lines per buy order line must equal the line's `qty.delivered` whatever its status (the 1384 fork creates receipts for every line; share capped by delivered for distributed lines).
   - any other status, ambiguous mappings, missing fields: `unknown`.
5. When any line is missing in Optiply, reports how many missing lines reference a Tilroy SKU that is not an Optiply product — the usual reason the ETL drops a line. Up to 200 distinct SKUs are looked up one by one (`filter[remoteId]=<sku>`, every returned record checked, since the API ignores unknown filters); more SKUs list the account's products once (`fields[products]=remoteIdMap`, ~20k records, ~200 requests). This check only explains missing lines: when it fails or the time budget runs out, the report keeps every order verdict and says the SKU check was not done.

Exit codes: `0` healthy, `1` mismatches, `2` unknown/incomplete coverage or runner failure. The report is Slack-oriented Markdown (the Hermes runner converts it): bold title and verdict with UTC and Lisbon time, a Coverage block, then problems grouped by type with per-order `affected/total` line counts sorted by severity; the retained JSON keeps every line id and quantity. The failure path prints the title, `Monitor failed - coverage unknown` and the error.

## Run

```sh
python3 monitors/tilroy_purchase_orders/monitor.py \
  --tenant 1384 --coupling 1651 \
  --title 'Monitor Bos&Receipts Tilroy | TwiceAsNice-1384' \
  --json-out /path/outside/git/tilroy-1384-$(date -u +%Y%m%d).json
```

Standard library only (Python 3.9+). Credentials are read at run time from Hotglue with `HOTGLUE_API_KEY` in the environment: the linked tilroy source config (`api_url`, API keys, shop lists) and the tenant config (`apiCredentials`: token, account, coupling). When the stored Optiply token is rejected the script performs one password grant in memory, exactly as the ETL does, and stores nothing. `--case <dir>` takes the same two files from a `hotglue fetch` case instead (local dry runs). Nothing is written except `--json-out`.

Options: `--page-size` (default 100, the only page size Tilroy served in ~7 s per page for 1384), `--max-pages` (1000), `--time-budget` seconds (1700, under the 1800 s Morph gives an on-demand run), `--env prod|dev`, `--flow` (import flow `p6BFCREDz`).

Tests: `cd monitors/tilroy_purchase_orders && python3 -m unittest test_monitor`.

## Scheduling

The monitor runs on the Optiply agent host under Morph's Hermes cron (`no_agent` job: stdout is posted to the Slack channel). Target for 1384: `0 7 * * *` Europe/Lisbon, channel `C06HED9FXQS`, title `Monitor Bos&Receipts Tilroy | TwiceAsNice-1384`. Installing or changing that job is a Morph scheduler change and needs the operator's approval; the script itself never posts.

Hermes delivers stdout only for exit 0 and turns non-zero exits into a bounded error notification, so the job must not exec the monitor directly: `hermes-adapter.sh` runs it, retains `report.txt`/`.json`/`.err` under `MONITOR_OUT_DIR` (default `~/.local/share/optiply/monitors`, outside git), prints the full report and exits 0 whenever a report starting with the title was produced, and otherwise prints `<title> / FAILED - coverage unknown` and exits 1. Morph's maintained wrapper (`morph-v2/scripts/`) and the production-profile shim exec this adapter; `HOTGLUE_API_KEY` comes from the production morph profile's `.env`. Host checkout: `/Users/optiply/Dev/optiply/ETLs/optiply-scripts` (origin `gitlab.com/hotglue/optiply-scripts`, no automatic pull), so deployment is an approved update of that checkout to the reviewed revision. Known profile-wide settings to decide with the job: host timezone is Europe/Lisbon (cron hour is not UTC year-round) and `cron.wrap_response` prefixes a "Cronjob Response" line before the title.
