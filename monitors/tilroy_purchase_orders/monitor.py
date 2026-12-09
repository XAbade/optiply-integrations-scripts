#!/usr/bin/env python3
"""Read-only monitor: Tilroy purchase orders vs Optiply buy orders and receipts.

Enumerates every Tilroy purchase order of the tenant, applies the import ETL's
shop scope (configured shops + distribution allocations), and checks:

- delivered POs: the Optiply buy order exists and is completed (status only);
- open/backorder/draft POs: line identity sets and counts, ordered quantity per
  buy order line, and delivered quantity versus the sum of Optiply receipt lines;
- cancelled POs: counted as exclusions, never compared.

The quantity rules mirror the tenant's ETL fork (`import/tilroy/etl.ipynb`,
buy order lines and item deliveries cells) without its integer rounding.

Credentials come from Hotglue (``HOTGLUE_API_KEY``) or from a fetched case
directory (``--case``); nothing is written anywhere but the optional report
file. Exit 0 = healthy, 1 = mismatches, 2 = incomplete/unknown/runner failure.
The plain-text report is printed to stdout, title first, so a cron runner can
post it as-is.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Optional

HOTGLUE_API = "https://api.hotglue.com"
HOTGLUE_ENVIRONMENTS = {
    "prod": "production.hotglue.optiply.nl",
    "dev": "dev.hotglue.optiply.nl",
}
IMPORT_FLOW = "p6BFCREDz"
OPTIPLY_API = "https://integrations.api.optiply.com/v1"
OPTIPLY_DASHBOARD = "https://dashboard.optiply.nl/api"
OPTIPLY_PAGE_LIMIT = 100  # the API rejects anything larger
# Up to this many missing-line SKUs, one filtered GET each beats listing every product (~20k = ~200 pages).
PRODUCT_LOOKUP_MAX = 200

OPEN_STATUSES = ("open", "backorder", "draft")
CLOSED_STATUSES = ("delivered",)
CANCELLED_STATUSES = ("cancelled",)
# Fork rule: a line keeps its ordered quantity in these statuses, 0 otherwise.
ORDERED_LINE_STATUSES = ("open", "backorder", "draft", "delivered")

EXIT_HEALTHY, EXIT_MISMATCH, EXIT_INCOMPLETE = 0, 1, 2
MAX_LISTED = 25
LOCAL_TZ = "Europe/Lisbon"  # second clock in the report header


class MonitorError(Exception):
    """Fatal condition: the report must say coverage is unknown."""


class Deadline:
    def __init__(self, seconds: float) -> None:
        self.end = time.monotonic() + seconds

    def remaining(self) -> float:
        return self.end - time.monotonic()

    def check(self, what: str) -> None:
        if self.remaining() <= 0:
            raise MonitorError(f"time budget exhausted during {what}")


def http_json(
    url: str,
    headers: dict[str, str],
    deadline: Deadline,
    data: Optional[bytes] = None,
    retries: int = 4,
) -> tuple[Any, dict[str, str]]:
    """GET (or POST when data is given) returning (json, headers); retries 429/5xx."""
    attempt = 0
    while True:
        deadline.check(f"request {urllib.parse.urlsplit(url).path}")
        request = urllib.request.Request(url, headers=headers, data=data, method="POST" if data else "GET")
        timeout = max(5.0, min(120.0, deadline.remaining()))
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.load(response), {k.lower(): v for k, v in response.headers.items()}
        except urllib.error.HTTPError as error:
            retryable = error.code == 429 or error.code >= 500
            if not retryable or attempt >= retries:
                raise
            wait = float(error.headers.get("Retry-After") or 0) or min(60.0, 5.0 * 2**attempt)
        except (urllib.error.URLError, TimeoutError, OSError):
            if attempt >= retries:
                raise
            wait = min(60.0, 5.0 * 2**attempt)
        attempt += 1
        time.sleep(min(wait, max(0.0, deadline.remaining())))


# --- credentials -----------------------------------------------------------


@dataclass
class Credentials:
    tilroy_api_url: str
    tilroy_headers: dict[str, str]
    shop_ids: set[str]  # Tilroy shop tilroyIds (distribution allocations)
    shop_numbers: set[int]  # Tilroy shop/warehouse numbers (PO header)
    optiply: dict[str, Any]  # apiCredentials block


def parse_csv_ids(value: Any) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in str(value).split(",") if part.strip()]


def build_credentials(tap_config: dict[str, Any], tenant_config: dict[str, Any], tenant: str, coupling: Optional[str]) -> Credentials:
    api = tenant_config.get("apiCredentials") or {}
    for key in ("access_token", "account_id", "couplingId"):
        if not api.get(key):
            raise MonitorError(f"tenant config apiCredentials lacks {key}")
    if str(api["account_id"]) != tenant:
        raise MonitorError(f"tenant config account_id {api['account_id']} is not tenant {tenant}")
    if coupling and str(api["couplingId"]) != coupling:
        raise MonitorError(f"tenant config couplingId {api['couplingId']} is not coupling {coupling}")
    for key in ("api_url", "tilroy_api_key", "x_api_key"):
        if not tap_config.get(key):
            raise MonitorError(f"tap config lacks {key}")
    shop_ids = set(parse_csv_ids(tap_config.get("shop_ids")))
    shop_numbers = {int(n) for n in parse_csv_ids(tap_config.get("shop_numbers"))}
    if not shop_ids and not shop_numbers:
        raise MonitorError("tap config has neither shop_ids nor shop_numbers; scope undefined")
    return Credentials(
        tilroy_api_url=str(tap_config["api_url"]).rstrip("/"),
        tilroy_headers={
            "Tilroy-Api-Key": tap_config["tilroy_api_key"],
            "x-api-key": tap_config["x_api_key"],
            "Accept": "application/json",
        },
        shop_ids=shop_ids,
        shop_numbers=shop_numbers,
        optiply=dict(api),
    )


def credentials_from_hotglue(tenant: str, flow: str, env: str, coupling: Optional[str], deadline: Deadline) -> Credentials:
    key = os.environ.get("HOTGLUE_API_KEY")
    if not key:
        raise MonitorError("HOTGLUE_API_KEY is not set and no --case given")
    env_id = HOTGLUE_ENVIRONMENTS[env]
    headers = {"x-api-key": key, "accept": "application/json"}
    sources, _ = http_json(f"{HOTGLUE_API}/{env_id}/{flow}/{tenant}/linkedSources?config=true", headers, deadline)
    tilroy = [s for s in (sources if isinstance(sources, list) else [sources]) if s.get("tap") == "tilroy"]
    if len(tilroy) != 1:
        raise MonitorError(f"expected one linked tilroy source for tenant {tenant}, found {len(tilroy)}")
    tenant_config, _ = http_json(f"{HOTGLUE_API}/tenant/{env_id}/{tenant}/config", headers, deadline)
    return build_credentials(tilroy[0].get("config") or {}, tenant_config, tenant, coupling)


def credentials_from_case(case_dir: str, tenant: str, coupling: Optional[str]) -> Credentials:
    job = os.path.join(case_dir, "Job")
    with open(os.path.join(job, "tilroy-config.json")) as handle:
        tap_config = json.load(handle)
    with open(os.path.join(job, "snapshots", "tenant-config.json")) as handle:
        tenant_config = json.load(handle)
    return build_credentials(tap_config, tenant_config, tenant, coupling)


# --- source: Tilroy ----------------------------------------------------------


@dataclass
class Enumeration:
    records: list[dict[str, Any]]
    pages: int
    expected_total: Optional[int]
    complete: bool
    note: str = ""


def fetch_tilroy_purchase_orders(creds: Credentials, page_size: int, max_pages: int, deadline: Deadline) -> Enumeration:
    """Walk every page of the unfiltered purchase-order search; complete only when the count matches."""
    url = f"{creds.tilroy_api_url}/purchaseapi/production/purchaseorders"
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    expected_total: Optional[int] = None
    page = 1
    while True:
        if page > max_pages:
            return Enumeration(records, page - 1, expected_total, False, f"stopped at max pages {max_pages}")
        body, headers = http_json(f"{url}?{urllib.parse.urlencode({'count': page_size, 'page': page})}", creds.tilroy_headers, deadline)
        if isinstance(body, dict) and "code" in body and "message" in body:
            raise MonitorError(f"Tilroy error on page {page}: {body.get('message')}")
        if not isinstance(body, list):
            raise MonitorError(f"Tilroy page {page} is not a list")
        try:
            page_count = int(headers.get("x-paging-pagecount", 1))
            item_count = headers.get("x-paging-itemcount")
            expected_total = int(item_count) if item_count is not None else expected_total
        except ValueError as error:
            raise MonitorError(f"unreadable Tilroy paging headers: {error}") from error
        for record in body:
            key = str(record.get("tilroyId"))
            if key in seen:
                raise MonitorError(f"Tilroy returned purchase order {key} twice; pagination unstable")
            seen.add(key)
            records.append(record)
        if page >= page_count or not body:
            break
        page += 1
    complete = expected_total is not None and len(records) == expected_total
    note = "" if complete else f"got {len(records)} records, header says {expected_total}"
    return Enumeration(records, page, expected_total, complete, note)


def fetch_tilroy_shops(creds: Credentials, deadline: Deadline) -> dict[str, int]:
    """tilroyId -> shop number, so both configured lists define one warehouse set."""
    body, _ = http_json(f"{creds.tilroy_api_url}/shopapi/production/shops", creds.tilroy_headers, deadline)
    if not isinstance(body, list):
        raise MonitorError("Tilroy shops response is not a list")
    mapping: dict[str, int] = {}
    for shop in body:
        try:
            mapping[str(int(shop["tilroyId"]))] = int(shop["number"])
        except (KeyError, TypeError, ValueError):
            continue
    return mapping


# --- target: Optiply ----------------------------------------------------------


class OptiplyClient:
    def __init__(self, creds: Credentials, deadline: Deadline) -> None:
        self.api = creds.optiply
        self.deadline = deadline
        self.account = str(self.api["account_id"])
        self.coupling = str(self.api["couplingId"])
        self.token = self.api["access_token"]
        self.refreshed = False

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.api+json"}

    def _refresh_token(self) -> None:
        """One password grant, kept in memory only (same grant the ETL performs)."""
        if self.refreshed:
            raise MonitorError("Optiply token rejected twice")
        self.refreshed = True
        for key in ("username", "password", "client_id", "client_secret"):
            if not self.api.get(key):
                raise MonitorError(f"Optiply token expired and apiCredentials lacks {key} for a refresh")
        basic = base64.b64encode(f"{self.api['client_id']}:{self.api['client_secret']}".encode()).decode()
        form = urllib.parse.urlencode({"username": self.api["username"], "password": self.api["password"]}).encode()
        body, _ = http_json(
            f"{OPTIPLY_DASHBOARD}/auth/oauth/token?grant_type=password",
            {"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"},
            self.deadline,
            data=form,
            retries=0,
        )
        self.token = body["access_token"]

    def get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        query = dict(params)
        query["accountId"] = self.account
        query["couplingId"] = self.coupling
        url = f"{OPTIPLY_API}{path}?{urllib.parse.urlencode(query)}"
        try:
            body, _ = http_json(url, self._headers(), self.deadline)
        except urllib.error.HTTPError as error:
            if error.code != 401:
                raise
            self._refresh_token()
            body, _ = http_json(url, self._headers(), self.deadline)
        return body

    def list_all(self, path: str, params: dict[str, Any], check: Callable[[dict[str, Any]], bool]) -> list[dict[str, Any]]:
        """Every record of a collection, by id order; fails when the count or a record disagrees.

        The API ignores unknown filters silently, so each record is checked against the filter.
        """
        records: list[dict[str, Any]] = []
        ids: set[str] = set()
        offset = 0
        total: Optional[int] = None
        while True:
            body = self.get(path, {**params, "page[limit]": OPTIPLY_PAGE_LIMIT, "page[offset]": offset, "sort": "id"})
            data = body.get("data") or []
            meta_total = (body.get("meta") or {}).get("totalResourceCount")
            if meta_total is not None:
                total = int(meta_total)
            for record in data:
                if not check(record):
                    raise MonitorError(f"{path} returned a record outside the requested filter {params}")
                if record["id"] in ids:
                    raise MonitorError(f"{path} returned record {record['id']} twice; pagination unstable")
                ids.add(record["id"])
                records.append(record)
            if len(data) < OPTIPLY_PAGE_LIMIT:
                break
            offset += OPTIPLY_PAGE_LIMIT
        if total is not None and len(records) != total:
            raise MonitorError(f"{path} listed {len(records)} records but the API counts {total}")
        return records


def product_known(optiply: OptiplyClient, sku: str, coupling: str) -> bool:
    """Whether `sku` is the remoteId of an Optiply product of this coupling, in one filtered GET."""
    body = optiply.get("/products", {"filter[remoteId]": sku, "fields[products]": "remoteIdMap", "page[limit]": OPTIPLY_PAGE_LIMIT})
    records = body.get("data") or []
    for record in records:
        # The API ignores unknown filters silently: a record without this remoteId means the filter was not applied.
        mapping = (record.get("attributes") or {}).get("remoteIdMap") or {}
        if not any(sku in [str(r) for r in ids or []] for ids in mapping.values()):
            raise MonitorError(f"/products ignored filter[remoteId]={sku}")
    return any(sku in remote_ids(r, coupling) for r in records)


def check_missing_skus(optiply: OptiplyClient, skus: set[str], coupling: str) -> dict[str, Any]:
    """Which missing-line SKUs are not Optiply products. Only explains missing lines, so a failure is reported, never raised."""
    try:
        if len(skus) <= PRODUCT_LOOKUP_MAX:
            known = {sku for sku in sorted(skus) if sku and product_known(optiply, sku, coupling)}
            result: dict[str, Any] = {"lookup": "per sku"}
        else:
            products = optiply.list_all("/products", {"fields[products]": "remoteIdMap"}, lambda r: "remoteIdMap" in (r.get("attributes") or {}))
            known = {rid for p in products for rid in remote_ids(p, coupling)}
            result = {"lookup": "all products", "count": len(products)}
    except (MonitorError, urllib.error.URLError, OSError) as error:
        return {"error": f"{type(error).__name__}: {error}"}
    result["unknown_skus"] = sorted(sku for sku in skus if sku not in known)
    return result


# --- comparison (pure) -------------------------------------------------------


def dec(value: Any) -> Optional[Decimal]:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def fmt(value: Optional[Decimal]) -> str:
    if value is None:
        return "?"
    text = format(value.normalize(), "f")
    return text


def remote_ids(record: dict[str, Any], coupling: str) -> list[str]:
    mapping = (record.get("attributes") or {}).get("remoteIdMap") or {}
    return [str(r) for r in (mapping.get(coupling) or [])]


@dataclass
class ExpectedLine:
    line_id: str
    status: str
    ordered: Decimal  # quantity the ETL puts on the buy order line
    receipt: Optional[Decimal]  # quantity the ETL puts on the receipt (None = no receipt expected)
    sku: str = ""  # Tilroy sku id, the product remoteId in Optiply


def scope_of_order(order: dict[str, Any], shop_numbers: set[int], shop_ids: set[str]) -> tuple[bool, str]:
    """Mirror of the ETL buy-order routing: warehouse in configured shops, allocation share for distributed orders."""
    warehouse = order.get("warehouse") or {}
    try:
        number = int(warehouse.get("number"))
    except (TypeError, ValueError):
        return False, "no warehouse number"
    if number not in shop_numbers:
        return False, f"for warehouse {number} (not a configured shop)"
    lines = order.get("lines") or []
    if not any(line.get("distributionProposal") for line in lines):
        return True, "warehouse"
    for line in lines:
        if str(line.get("status") or "").lower() == "cancelled":
            continue
        for allocation in line.get("distributionProposal") or []:
            share = dec(allocation.get("qty")) or Decimal(0)
            if share > 0 and str((allocation.get("shop") or {}).get("tilroyId")) in shop_ids:
                return True, "distribution share"
    return False, "distributed without share for configured shops"


def expected_lines(order: dict[str, Any], shop_ids: set[str]) -> tuple[dict[str, ExpectedLine], list[str]]:
    """Per-line quantities the ETL fork derives; returns (lines, problems)."""
    result: dict[str, ExpectedLine] = {}
    problems: list[str] = []
    for line in order.get("lines") or []:
        line_id = line.get("id")
        if not line_id:
            problems.append("line without id")
            continue
        line_id = str(line_id)
        status = str(line.get("status") or "").lower()
        qty = line.get("qty") or {}
        ordered = dec(qty.get("ordered"))
        delivered = dec(qty.get("delivered"))
        if ordered is None:
            problems.append(f"line {line_id} lacks qty.ordered")
            continue
        proposal = line.get("distributionProposal") or []
        allocated = bool(proposal)
        if allocated:
            shares = [dec(a.get("qty")) or Decimal(0) for a in proposal if str((a.get("shop") or {}).get("tilroyId")) in shop_ids]
            if not shares:
                continue  # the ETL drops lines with no share for these shops
            share = sum(shares, Decimal(0))
            expected_ordered = share if status in ORDERED_LINE_STATUSES else Decimal(0)
        else:
            expected_ordered = ordered if status in ORDERED_LINE_STATUSES else Decimal(0)
        # Fork rule: every line receives its delivered quantity, whatever its status;
        # a distributed line receives its share, capped by the delivered quantity.
        if delivered is None:
            problems.append(f"line {line_id} lacks qty.delivered")
            continue
        receipt: Optional[Decimal] = delivered
        if allocated:
            receipt = min(share, delivered) if share > 0 else None
        if line_id in result:
            problems.append(f"line id {line_id} repeated")
            continue
        sku = str((line.get("sku") or {}).get("tilroyId") or "")
        result[line_id] = ExpectedLine(line_id, status, expected_ordered, receipt, sku)
    return result, problems


# Issue categories, in the order the report lists them. Values: (heading, counts lines?)
ISSUE_KINDS = {
    "no_buy_order": ("Tilroy orders with no Optiply buy order", False),
    "not_completed": ("Delivered in Tilroy but not completed in Optiply", False),
    "missing_lines": ("Tilroy order lines missing in Optiply", True),
    "extra_lines": ("Optiply lines that are not in the Tilroy order", True),
    "ordered_qty": ("Ordered quantity differs", True),
    "received_qty": ("Received quantity differs from Optiply receipts", True),
    "unchecked": ("Could not be checked (ambiguous or incomplete data)", False),
}


@dataclass
class OrderResult:
    tilroy_id: str
    number: str
    status: str
    kind: str  # closed | open | cancelled | unsupported
    verdict: str = "ok"  # ok | mismatch | unknown
    buy_order_id: Optional[str] = None
    findings: list[str] = field(default_factory=list)  # line-level detail, kept in the JSON report
    issues: dict[str, int] = field(default_factory=dict)  # ISSUE_KINDS key -> affected lines (or 1)
    lines_source: int = 0
    lines_optiply: int = 0
    missing_skus: list[str] = field(default_factory=list)  # sku per missing line ("" when the line has none)
    missing_unknown_sku: int = 0  # missing lines whose sku is not an Optiply product

    def issue(self, kind: str, text: str, count: int = 1) -> None:
        self.findings.append(text)
        self.issues[kind] = self.issues.get(kind, 0) + count
        if kind == "unchecked":
            self.verdict = "unknown"
        elif self.verdict == "ok":
            self.verdict = "mismatch"


def check_closed(order: dict[str, Any], result: OrderResult, matches: list[dict[str, Any]]) -> None:
    if not matches:
        result.issue("no_buy_order", "no Optiply buy order")
        return
    if len(matches) > 1:
        result.issue("unchecked", f"{len(matches)} Optiply buy orders share this remoteId")
        return
    result.buy_order_id = str(matches[0]["id"])
    if not (matches[0].get("attributes") or {}).get("completed"):
        result.issue("not_completed", f"BO {result.buy_order_id} not completed")

def check_open(
    order: dict[str, Any],
    result: OrderResult,
    matches: list[dict[str, Any]],
    shop_ids: set[str],
    coupling: str,
    fetch_lines: Callable[[str], list[dict[str, Any]]],
    receipts_by_line: dict[str, list[Decimal]],
) -> None:
    expected, problems = expected_lines(order, shop_ids)
    result.lines_source = len(expected)
    if problems:
        for problem in problems[:5]:
            result.issue("unchecked", problem)
        return
    if not matches:
        result.issue("no_buy_order", "no Optiply buy order")
        return
    if len(matches) > 1:
        result.issue("unchecked", f"{len(matches)} Optiply buy orders share this remoteId")
        return
    buy_order = matches[0]
    result.buy_order_id = str(buy_order["id"])
    bols = fetch_lines(result.buy_order_id)
    result.lines_optiply = len(bols)
    by_remote: dict[str, list[dict[str, Any]]] = {}
    unmapped = 0
    for bol in bols:
        ids = remote_ids(bol, coupling)
        if not ids:
            unmapped += 1
        for rid in ids:
            by_remote.setdefault(rid, []).append(bol)
    if unmapped:
        result.issue("extra_lines", f"{unmapped} BOL(s) without remoteId for coupling {coupling}", unmapped)
    missing = sorted(set(expected) - set(by_remote))
    extra = sorted(set(by_remote) - set(expected))
    if len(bols) != len(expected) or missing or extra:
        result.findings.append(f"lines: Tilroy {len(expected)} vs Optiply {len(bols)}")
    if missing:
        result.issue("missing_lines", "missing in Optiply: " + ", ".join(missing[:5]) + (f" +{len(missing) - 5}" if len(missing) > 5 else ""), len(missing))
        result.missing_skus = [expected[line_id].sku for line_id in missing]
    if extra:
        result.issue("extra_lines", "extra in Optiply: " + ", ".join(extra[:5]) + (f" +{len(extra) - 5}" if len(extra) > 5 else ""), len(extra))
    ambiguous = [rid for rid, lst in by_remote.items() if len(lst) > 1]
    if ambiguous:
        result.issue("unchecked", f"{len(ambiguous)} line remoteId(s) map to several BOLs")
        return
    for line_id, exp in expected.items():
        bol = (by_remote.get(line_id) or [None])[0]
        if bol is None:
            continue
        quantity = dec((bol.get("attributes") or {}).get("quantity"))
        if quantity is None:
            result.issue("unchecked", f"BOL {bol['id']} has no quantity")
            continue
        if quantity != exp.ordered:
            result.issue("ordered_qty", f"ordered {line_id}: Tilroy {fmt(exp.ordered)} ({exp.status}) vs BOL {bol['id']} {fmt(quantity)}")
        received = sum(receipts_by_line.get(str(bol["id"]), []), Decimal(0))
        expected_receipt = exp.receipt if exp.receipt is not None else Decimal(0)
        if received != expected_receipt:
            result.issue("received_qty", f"delivered {line_id}: Tilroy {fmt(expected_receipt)} ({exp.status}) vs receipts {fmt(received)} on BOL {bol['id']}")


# --- orchestration -----------------------------------------------------------


def run(args: argparse.Namespace) -> dict[str, Any]:
    deadline = Deadline(args.time_budget)
    report: dict[str, Any] = {
        "title": args.title,
        "tenant": args.tenant,
        "coupling": args.coupling,
        "started": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "coverage": {},
        "counts": {},
        "exclusions": {},
        "orders": [],
    }
    creds = credentials_from_case(args.case, args.tenant, args.coupling) if args.case else credentials_from_hotglue(args.tenant, args.flow, args.env, args.coupling, deadline)
    coupling = str(creds.optiply["couplingId"])
    report["coupling"] = coupling

    shops = fetch_tilroy_shops(creds, deadline)
    unknown_shop_ids = sorted(s for s in creds.shop_ids if s not in shops)
    if unknown_shop_ids:
        raise MonitorError(f"configured shop_ids not found in Tilroy shops: {unknown_shop_ids}")
    shop_numbers = set(creds.shop_numbers) | {shops[s] for s in creds.shop_ids}
    report["coverage"]["configured_shops"] = {"shop_ids": len(creds.shop_ids), "warehouse_numbers": sorted(shop_numbers)}

    enumeration = fetch_tilroy_purchase_orders(creds, args.page_size, args.max_pages, deadline)
    report["coverage"]["source"] = {
        "records": len(enumeration.records),
        "expected": enumeration.expected_total,
        "pages": enumeration.pages,
        "page_size": args.page_size,
        "complete": enumeration.complete,
        "note": enumeration.note,
    }
    if not enumeration.complete:
        raise MonitorError(f"Tilroy enumeration incomplete: {enumeration.note}")

    optiply = OptiplyClient(creds, deadline)
    buy_orders = optiply.list_all("/buyOrders", {}, lambda r: str((r.get("attributes") or {}).get("accountId")) == optiply.account)
    bo_by_remote: dict[str, list[dict[str, Any]]] = {}
    for bo in buy_orders:
        for rid in remote_ids(bo, coupling):
            bo_by_remote.setdefault(rid, []).append(bo)
    receipts = optiply.list_all("/receiptLines", {}, lambda r: "buyOrderLineId" in (r.get("attributes") or {}))
    receipts_by_line: dict[str, list[Decimal]] = {}
    for receipt in receipts:
        attributes = receipt.get("attributes") or {}
        quantity = dec(attributes.get("quantity"))
        if quantity is None:
            raise MonitorError(f"receipt line {receipt.get('id')} has no quantity")
        receipts_by_line.setdefault(str(attributes["buyOrderLineId"]), []).append(quantity)
    report["coverage"]["optiply"] = {"buy_orders": len(buy_orders), "receipt_lines": len(receipts), "complete": True}

    def fetch_lines(buy_order_id: str) -> list[dict[str, Any]]:
        return optiply.list_all(
            "/buyOrderLines",
            {"filter[buyOrderId]": buy_order_id},
            lambda r: str((r.get("attributes") or {}).get("buyOrderId")) == buy_order_id,
        )

    exclusions: dict[str, int] = {}
    results: list[OrderResult] = []
    cancelled_with_bo = 0
    for order in enumeration.records:
        tilroy_id = str(order.get("tilroyId"))
        number = str(order.get("number") or "")
        status = str(order.get("status") or "").lower()
        in_scope, reason = scope_of_order(order, shop_numbers, creds.shop_ids)
        if not in_scope:
            exclusions[reason] = exclusions.get(reason, 0) + 1
            continue
        matches = bo_by_remote.get(tilroy_id, [])
        if status in CANCELLED_STATUSES:
            exclusions["cancelled in Tilroy"] = exclusions.get("cancelled in Tilroy", 0) + 1
            cancelled_with_bo += 1 if matches else 0
            continue
        deadline.check(f"order {number}")
        if status in CLOSED_STATUSES:
            result = OrderResult(tilroy_id, number, status, "closed")
            check_closed(order, result, matches)
        elif status in OPEN_STATUSES:
            result = OrderResult(tilroy_id, number, status, "open")
            check_open(order, result, matches, creds.shop_ids, coupling, fetch_lines, receipts_by_line)
        else:
            result = OrderResult(tilroy_id, number, status, "unsupported")
            result.issue("unchecked", f"unsupported status {status!r}")
        results.append(result)

    # Missing lines are usually lines whose sku is not an Optiply product (the ETL drops them);
    # say so when the check fits the time budget, without losing the order verdicts when it does not.
    missing_skus = {sku for r in results for sku in r.missing_skus}
    report["products"] = check_missing_skus(optiply, missing_skus, coupling) if missing_skus else None
    if report["products"] and "error" not in report["products"]:
        unknown = set(report["products"]["unknown_skus"])
        for r in results:
            r.missing_unknown_sku = sum(1 for sku in r.missing_skus if sku in unknown)

    counts = {"checked": len(results), "closed": 0, "open": 0, "ok": 0, "mismatch": 0, "unknown": 0}
    for result in results:
        if result.kind in ("closed", "open"):
            counts[result.kind] += 1
        counts[result.verdict] += 1
    report["counts"] = counts
    report["exclusions"] = exclusions
    report["cancelled_with_buy_order"] = cancelled_with_bo
    report["orders"] = [
        {
            "tilroyId": r.tilroy_id,
            "number": r.number,
            "status": r.status,
            "kind": r.kind,
            "verdict": r.verdict,
            "buyOrderId": r.buy_order_id,
            "linesSource": r.lines_source,
            "linesOptiply": r.lines_optiply,
            "findings": r.findings,
            "issues": r.issues,
            "missingUnknownSku": r.missing_unknown_sku,
        }
        for r in results
    ]
    report["finished"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    report["status"] = "incomplete" if counts["unknown"] else ("mismatch" if counts["mismatch"] else "healthy")
    return report


def _when(report: dict[str, Any]) -> str:
    stamp = report.get("finished") or report["started"]
    utc = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    text = utc.strftime("%Y-%m-%d %H:%M UTC")
    try:
        from zoneinfo import ZoneInfo

        text += f" ({utc.astimezone(ZoneInfo(LOCAL_TZ)).strftime('%H:%M')} {LOCAL_TZ.split('/')[-1]})"
    except Exception:  # no tz database on this host: UTC only
        pass
    return text


def _n(count: int, noun: str) -> str:
    return f"{count:,} {noun}" + ("" if count == 1 else "s")


def _rows(labels: list[str], per_row: int = 6) -> list[str]:
    """Quote-block rows that never split an item across Slack's wrapping."""
    return ["> " + " \u00b7 ".join(labels[i : i + per_row]) for i in range(0, len(labels), per_row)]


def render(report: dict[str, Any]) -> str:
    """Slack text (Markdown, converted by the runner): bold verdict, coverage bullets, problems grouped by type."""
    lines = [f"**{report['title']}**"]
    status = report.get("status", "failed")
    if status == "failed":
        lines.append(f"\u274c **Monitor failed - coverage unknown** \u00b7 {_when(report)}")
        lines.append(f"> `{report.get('error')}`")
        source = (report.get("coverage") or {}).get("source")
        if source:
            lines.append(f"{source['records']} of {source['expected']} Tilroy purchase orders were read before the failure.")
        return "\n".join(lines)
    counts = report["counts"]
    checked = counts["checked"]
    problems = counts["mismatch"] + counts["unknown"]
    if status == "healthy":
        lines.append(f"\u2705 **All {checked} purchase orders in sync** \u00b7 {_when(report)}")
    elif status == "mismatch":
        lines.append(f"\u26a0\ufe0f **{problems} of {checked} purchase orders out of sync** \u00b7 {_when(report)}")
    else:
        lines.append(f"\u2753 **{counts['unknown']} of {checked} purchase orders could not be checked**, {counts['mismatch']} out of sync \u00b7 {_when(report)}")
    source = report["coverage"]["source"]
    optiply = report["coverage"]["optiply"]
    closed_bad = sum(1 for o in report["orders"] if o["kind"] == "closed" and o["verdict"] != "ok")
    open_bad = sum(1 for o in report["orders"] if o["kind"] == "open" and o["verdict"] != "ok")
    lines.append("")
    lines.append("**Coverage**")
    lines.append(
        f"\u2022 Read everything: {_n(source['records'], 'Tilroy purchase order')} ({_n(source['pages'], 'page')}), "
        f"{_n(optiply['buy_orders'], 'Optiply buy order')}, {_n(optiply['receipt_lines'], 'receipt line')}"
    )
    skipped = [f"{n} {reason}" for reason, n in sorted(report["exclusions"].items())]
    if skipped:
        lines.append("\u2022 Not compared: " + ", ".join(skipped))
    lines.append(f"\u2022 Delivered orders: {counts['closed']} \u2192 {counts['closed'] - closed_bad} completed in Optiply \u2705" + (f", {closed_bad} not \u274c" if closed_bad else ""))
    lines.append(f"\u2022 Open orders: {counts['open']} \u2192 {counts['open'] - open_bad} in sync \u2705" + (f", {open_bad} not \u274c" if open_bad else ""))
    by_kind: dict[str, list[dict[str, Any]]] = {}
    for order in report["orders"]:
        for kind in order.get("issues") or {}:
            by_kind.setdefault(kind, []).append(order)
    if by_kind:
        lines.append("")
        lines.append("**What is wrong**")
    for kind, (heading, per_line) in ISSUE_KINDS.items():
        orders = by_kind.get(kind)
        if not orders:
            continue
        orders = sorted(orders, key=lambda o: (-o["issues"][kind], o["number"]))
        total = sum(o["issues"][kind] for o in orders)
        head = f"\u2022 **{heading}** \u2014 {_n(len(orders), 'order')}" + (f", {_n(total, 'line')}" if per_line else "")
        products = report.get("products")
        if kind == "missing_lines" and products and "error" in products:
            head += f"; could not check whether their SKUs are Optiply products (`{products['error']}`)"
        elif kind == "missing_lines" and products:
            unknown = sum(o.get("missingUnknownSku", 0) for o in orders)
            head += f"; {'all' if unknown == total else unknown} of them reference SKUs that are not Optiply products ({_n(len(products['unknown_skus']), 'SKU')})"
        lines.append(head)
        labels = []
        for o in orders[:MAX_LISTED]:
            label = f"`{o['number'] or o['tilroyId']}`"
            if per_line and o["linesSource"]:
                label += f" {o['issues'][kind]}/{o['linesSource']}"
            elif kind == "unchecked":
                label += f" {o['findings'][0]}"
            labels.append(label)
        if len(orders) > MAX_LISTED:
            labels.append(f"_+{len(orders) - MAX_LISTED} more_")
        lines.extend(_rows(labels))
    if by_kind:
        lines.append("_n/m = affected lines / order lines. Line ids, buy order line ids and quantities are in the retained JSON report._")
    return "\n".join(lines)


def exit_code(report: dict[str, Any]) -> int:
    return {"healthy": EXIT_HEALTHY, "mismatch": EXIT_MISMATCH}.get(report.get("status", "failed"), EXIT_INCOMPLETE)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tenant", required=True, help="Hotglue tenant = Optiply account id")
    parser.add_argument("--coupling", help="expected Optiply coupling id (checked against the tenant config)")
    parser.add_argument("--title", default="Tilroy purchase-order monitor", help="first line of the report")
    parser.add_argument("--case", help="fetched Hotglue case directory to take credentials from instead of the Hotglue API")
    parser.add_argument("--env", default="prod", choices=sorted(HOTGLUE_ENVIRONMENTS))
    parser.add_argument("--flow", default=IMPORT_FLOW)
    parser.add_argument("--page-size", type=int, default=100)
    parser.add_argument("--max-pages", type=int, default=1000)
    # Stays under the 1800 s Morph gives an on-demand run (config/integration-monitors.json timeout_seconds).
    parser.add_argument("--time-budget", type=float, default=1700.0, help="seconds for the whole run")
    parser.add_argument("--json-out", help="write the full report (JSON) to this path")
    args = parser.parse_args(argv)

    try:
        report = run(args)
    except Exception as error:  # the runner must still get a report line
        report = {"title": args.title, "tenant": args.tenant, "started": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "status": "failed", "error": f"{type(error).__name__}: {error}"}
    if args.json_out:
        with open(args.json_out, "w") as handle:
            json.dump(report, handle, indent=1)
    print(render(report))
    return exit_code(report)


if __name__ == "__main__":
    sys.exit(main())
