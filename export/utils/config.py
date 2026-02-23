import os
import json
import pandas as pd
from typing import Optional, Dict, Any, List
from datetime import datetime, timedelta, timezone


class ConfigManager:
    """Manages all configuration for the export ETL pipeline."""

    def __init__(self, snapshot_dir: str, root_dir: str = "."):
        self.SNAPSHOT_DIR = snapshot_dir
        self.ROOT_DIR = root_dir
        self.INPUT_DIR = f"{root_dir}/sync-output"
        self.OUTPUT_DIR = f"{root_dir}/etl-output"

        # Load tenant config
        config_path = f"{snapshot_dir}/tenant-config.json"
        if os.path.exists(config_path):
            with open(config_path) as f:
                self.config = json.load(f)
        else:
            raise Exception("No 'tenant-config.json' provided.")

        self.api_creds = self.config.get("apiCredentials", {})

        # Environment variables
        self.optiply_base_url = os.environ.get('optiply_base_url', 'https://api.optiply.com/v1')
        self.env_id = os.environ.get("ENV_ID", "dev.hotglue.optiply.nl")
        self.tenant_id = os.environ.get('USER_ID', os.environ.get('TENANT', 'test-user'))
        self.api_key = os.environ.get("API_KEY", "4JKWUk1pplawD9glfloRC9x2l8oF8sU18FPUNdjJ")

        # Target configuration
        self.target = self._get_target()
        self.flow_id = "nfeL_OU1k"

        # Export flags - set defaults based on target
        self._set_default_flags()
        self._apply_custom_config()

        # Job flags
        self._load_job_flags()

    def _get_target(self) -> str:
        """Get the target system from hotglue API."""
        import requests
        url = f'https://client-api.hotglue.xyz/{self.env_id}/{self.flow_id}/{self.tenant_id}/linkedTargets?config=true'
        headers = {"Content-Type": "application/json", "x-api-key": self.api_key}

        try:
            response = requests.get(url=url, headers=headers)
            response.raise_for_status()
            data = response.json()
            target = data[0]['target']
            self._raw_config = data[0].get("config", {})
            return target
        except Exception as e:
            print(f"Warning: Could not get target from API: {e}")
            self._raw_config = {}
            return "unknown"

    def _set_default_flags(self):
        """Set default export flags based on target system."""
        target = self.target

        # Taps to where we export buyOrders
        self.default_export_buy_orders = (
            target.startswith("exact")
            or target.startswith("montapacking")
            or target.startswith("qls")
            or target.startswith("zohobooks")
            or target.startswith("zoho-inventory")
            or target.startswith("odoo")
            or target.startswith("bigquery")
            or target.startswith("logic4")
            or target.startswith("easyecom")
            or target.startswith("netsuite")
            or target.startswith("mssql")
        )

        # Taps to where we export stock updates
        self.default_export_stock = (
            target.startswith("shopify")
            or target.startswith("woocommerce")
            or target.startswith("lightspeed")
        )

        # Taps to where we export receipts
        self.default_export_deliveries = (
            target.startswith("bigquery")
        )

        # Taps to where we sent a query to a table
        self.default_query_based = (
            target.startswith("bigquery")
            or target.startswith("mssql")
        )

        # Taps to where we export warehouse stocktransfers
        self.default_export_stock_transfers = (
            target.startswith("exact")
        )

    def _apply_custom_config(self):
        """Apply custom configuration from hotglue."""
        config = self._raw_config

        self.export_buy_orders = config.get("export_buy_orders", self.default_export_buy_orders)
        self.export_stock = config.get("export_stock", self.default_export_stock)
        self.export_deliveries = config.get("export_deliveries", self.default_export_deliveries)
        self.query_based = config.get("query_based", self.default_query_based)
        self.export_production_orders = config.get("export_production_orders", False)
        self.export_production_parts = config.get("export_production_parts", False)
        self.export_buyOrder_payment_terms = config.get("export_buyOrder_payment_terms", False)
        self.send_tax_rate = config.get("send_tax_rate", False)
        self.export_stock_transfers = config.get("export_stock_transfers", self.default_export_stock_transfers)

        # Stock transfer config
        self.stock_transfer_from = config.get("stock_transfer_from", None)
        self.stock_transfer_to = config.get("stock_transfer_to", None)
        self.send_locationId = config.get("send_locationId", None)

        # Target-specific flags
        if self.target.startswith("montapacking"):
            self.second_flavor = config.get("second_flavor", False)
            self.multi_shop = config.get("multi_shop", False)
            self.map_batch = config.get("map_batch", False)
            self.sync_buy_orders = config.get("sync_buy_orders", False)
        else:
            self.second_flavor = False
            self.multi_shop = False
            self.map_batch = False
            self.sync_buy_orders = False

        if self.target.startswith("exact"):
            self.buyOrders_createdFromPublicApi = config.get("buyOrders_createdFromPublicApi", True)
            self.use_lot = config.get("useLOT", True)
            self.ignore_remoteIds = config.get("ignore_remoteIds", False)
            self.export_BOLine_price = config.get("export_BOLine_price", False)
            self.useLOT_PurchaseLotSize = config.get("useLOT_PurchaseLotSize", False)
        else:
            self.buyOrders_createdFromPublicApi = True
            self.use_lot = True
            self.ignore_remoteIds = False
            self.export_BOLine_price = False
            self.useLOT_PurchaseLotSize = False

        if self.target.startswith("odoo"):
            self.export_BOLine_price = config.get("export_BOLine_price", False)
        else:
            self.export_BOLine_price = False

        # Production order sink
        if self.export_production_orders:
            if self.target.startswith("zoho-inventory"):
                self.production_order_sink = "AssemblyOrders"
            elif self.target.startswith("exact"):
                self.production_order_sink = "ShopOrders"
            else:
                self.production_order_sink = None
        else:
            self.production_order_sink = None

    def _load_job_flags(self):
        """Load job-specific flags from state.json."""
        job_state_path = os.path.join(self.ROOT_DIR, "state.json")
        if os.path.exists(job_state_path):
            with open(job_state_path) as f:
                job_state = json.load(f)
            self.send_buyOrderIds = job_state.get("send_buyOrderIds", None)
            self.send_deliveryIds = job_state.get("send_deliveryIds", None)
            self.send_productionOrderIds = job_state.get("send_productionOrderIds", None)
            self.send_stockTransfersIds = job_state.get("send_stockTransfersIds", None)
        else:
            self.send_buyOrderIds = None
            self.send_deliveryIds = None
            self.send_productionOrderIds = None
            self.send_stockTransfersIds = None

    def get_snapshot_path(self, stream: str) -> str:
        """Get full path to a snapshot file."""
        return f"{self.SNAPSHOT_DIR}/{stream}.snapshot.csv"

    def print_config_summary(self):
        """Print configuration summary for debugging."""
        target = self.target
        print(f"{target} default_export_buy_orders: {self.default_export_buy_orders} | "
              f"{target} default_export_stock: {self.default_export_stock} | "
              f"{target} default_query_based: {self.default_query_based} | "
              f"{target} default_export_deliveries: {self.default_export_deliveries}")

        print(f"{self.tenant_id} export_buy_orders: {self.export_buy_orders} | "
              f"export_stock: {self.export_stock} | query_based: {self.query_based} | "
              f"export_deliveries: {self.export_deliveries} | export_production_orders: {self.export_production_orders} | "
              f"send_tax_rate: {self.send_tax_rate} | export_stock_transfers: {self.export_stock_transfers}")
