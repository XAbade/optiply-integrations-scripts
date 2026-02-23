"""
Standard Export Implementations
==============================

EASY TO ADD NEW EXPORTS:
1. Copy a similar exporter class
2. Override the properties (snapshot_name, stream_name, endpoint_path)
3. Override hooks methods for custom logic
4. Add to EXPORTER_REGISTRY

No need to touch the framework!
"""

import os
import pandas as pd
from typing import Optional
from utils.framework import ExportFramework, StandardExporter, ExportHooks
from utils.exporters import extract_remoteId, set_delivery_date


# =============================================================================
# HOOKS - Just override methods you need
# =============================================================================

class ProductHooks(ExportHooks):
    """Hooks for product export."""

    def select_columns(self, df: pd.DataFrame) -> pd.DataFrame:
        cols = [c for c in df.columns if c in ["id", "attributes.name", "attributes.skuCode",
                                                   "attributes.updatedAt", "attributes.remoteIdMap"]]
        df = df[cols].rename(columns=lambda x: x.replace('attributes.', ''))
        df = df.rename(columns={"skuCode": "sku", "updatedAt": "updated_at", "remoteIdMap": "product_remoteId"})

        if "product_remoteId" in df.columns:
            df["product_remoteId"] = df["product_remoteId"].fillna({}).apply(extract_remoteId)
        return df


class SupplierHooks(ExportHooks):
    """Hooks for supplier export."""

    def select_columns(self, df: pd.DataFrame) -> pd.DataFrame:
        cols = [c for c in df.columns if c in ["id", "attributes.updatedAt", "attributes.name", "attributes.remoteIdMap"]]
        df = df[cols].rename(columns=lambda x: x.replace('attributes.', ''))
        df = df.rename(columns={"updatedAt": "updated_at", "name": "supplier_name", "remoteIdMap": "supplier_remoteId"})

        if "supplier_remoteId" in df.columns:
            df["supplier_remoteId"] = df["supplier_remoteId"].fillna({}).apply(extract_remoteId)
        return df


class ReceiptLineHooks(ExportHooks):
    """Hooks for receipt line (item delivery) export."""

    def __init__(self, config):
        self.config = config

    def preprocess_raw(self, df: pd.DataFrame) -> pd.DataFrame:
        return df[["id", "attributes.occurred", "attributes.buyOrderLineId", "attributes.quantity"]] \
            .rename(columns={
                "id": "receipt_id",
                "attributes.occurred": "occurred",
                "attributes.buyOrderLineId": "buyOrderLineId",
                "attributes.quantity": "quantity"
            })

    def enrich_data(self, df: pd.DataFrame) -> pd.DataFrame:
        # This is complex - fetch product data for each receipt
        # For now, skip - would need framework support for nested fetches
        return df


class BuyOrderHooks(ExportHooks):
    """Hooks for buy order export."""

    def __init__(self, config, snapshot_dir):
        self.config = config
        self.snapshot_dir = snapshot_dir

    def select_columns(self, df: pd.DataFrame) -> pd.DataFrame:
        cols = ["id", "attributes.placed", "attributes.updatedAt", "attributes.createdAt",
                "attributes.remoteIdMap", "attributes.supplierId", "attributes.expectedDeliveryDate"]
        cols = [c for c in cols if c in df.columns]
        df = df[cols].rename(columns=lambda x: x.replace('attributes.', ''))
        df = df.rename(columns={
            "updatedAt": "updated_at", "createdAt": "created_at",
            "remoteIdMap": "remoteId", "expectedDeliveryDate": "delivery_date"
        })
        return df

    def filter_records(self, df: pd.DataFrame) -> pd.DataFrame:
        if "remoteId" in df.columns:
            df["remoteId"] = df["remoteId"].fillna({}).apply(extract_remoteId)
            if self.config.ignore_remoteIds:
                df["remoteId"] = ""
            df = df[df["remoteId"].str.len() == 0].drop(columns=["remoteId"])
        return df

    def enrich_data(self, df: pd.DataFrame) -> pd.DataFrame:
        # Merge suppliers
        suppliers = self._get_snapshot("export_optiply_suppliers")
        if suppliers is not None:
            suppliers["id"] = suppliers["id"].astype("int64")
            df = df.merge(suppliers, how="left", left_on="supplierId", right_on="id", suffixes=["", "_supplier"])

        # Apply delivery date
        df["placed"] = pd.to_datetime(df["placed"])
        df["delivery_date"] = df["delivery_date"].apply(set_delivery_date)
        return df

    def _get_snapshot(self, stream: str) -> Optional[pd.DataFrame]:
        path = f"{self.snapshot_dir}/{stream}.snapshot.csv"
        if os.path.isfile(path):
            return pd.read_csv(path)
        return None


# =============================================================================
# EXPORTERS - Define your exports here
# =============================================================================

class ProductExporter(StandardExporter):
    """Export products to external systems."""

    @property
    def snapshot_name(self) -> str:
        return "export_optiply_products"

    @property
    def stream_name(self) -> str:
        return "Products"

    @property
    def endpoint_path(self) -> str:
        return "/products"

    def is_enabled(self) -> bool:
        return self.fw.config.export_buy_orders or self.fw.config.export_production_orders or self.fw.config.export_stock_transfers

    def _save_snapshot(self, df: pd.DataFrame, pk: str = "id"):
        super()._save_snapshot(df, pk)


class SupplierExporter(StandardExporter):
    """Export suppliers to external systems."""

    @property
    def snapshot_name(self) -> str:
        return "export_optiply_suppliers"

    @property
    def stream_name(self) -> str:
        return "Suppliers"

    @property
    def endpoint_path(self) -> str:
        return "/suppliers"

    def is_enabled(self) -> bool:
        return self.fw.config.export_buy_orders


class BuyOrderExporter(StandardExporter):
    """Export buy orders to external systems."""

    @property
    def snapshot_name(self) -> str:
        return "export_optiply_buy_orders"

    @property
    def stream_name(self) -> str:
        return "BuyOrders"

    @property
    def endpoint_path(self) -> str:
        return "/buyOrders"

    def is_enabled(self) -> bool:
        return self.fw.config.export_buy_orders and not self.fw.config.export_stock_transfers

    def get_base_url(self) -> str:
        url = f"{self.api_endpoint}?filter[completed]=null&page[limit]=100&filter[createdFromPublicApi]=false&filter[assembly]=false"
        if not self.fw.config.buyOrders_createdFromPublicApi:
            url = url.replace("&filter[createdFromPublicApi]=false", "")
        return url

    def _get_resend_ids(self) -> Optional[str]:
        return self.fw.config.send_buyOrderIds


# =============================================================================
# REGISTRY - Add new exporters here!
# =============================================================================

# To add a new exporter:
# 1. Create hooks class (or reuse existing)
# 2. Create exporter class extending StandardExporter
# 3. Add to registry

EXPORTER_REGISTRY = {
    "products": ProductExporter,
    "suppliers": SupplierExporter,
    "buy_orders": BuyOrderExporter,
    # Add new exporters below:
    # "receipt_lines": ReceiptLineExporter,
    # "production_orders": ProductionOrderExporter,
    # "stock_transfers": StockTransferExporter,
}


def run_all_exporters(framework: ExportFramework):
    """Run all enabled exporters."""
    results = {}
    for name, exporter_class in EXPORTER_REGISTRY.items():
        try:
            # Create hooks instance
            if name == "products":
                hooks = ProductHooks()
            elif name == "suppliers":
                hooks = SupplierHooks()
            elif name == "buy_orders":
                hooks = BuyOrderHooks(framework.config, framework.SNAPSHOT_DIR)
            else:
                hooks = ExportHooks()

            exporter = exporter_class(framework, hooks)
            results[name] = exporter.run()
        except Exception as e:
            print(f"Error running {name}: {e}")
            results[name] = False
    return results
