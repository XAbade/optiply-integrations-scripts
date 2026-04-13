import os
import json
import pandas as pd
import gluestick as gs
import requests
from typing import Optional, Dict, Any, List
from datetime import datetime, timedelta, timezone
from abc import ABC, abstractmethod


# ============== Helper Functions ==============

def extract_remoteId(remoteId: dict) -> str:
    """Extract remote ID from remoteIdMap dictionary."""
    if remoteId == {} or pd.isna(remoteId):
        return ""
    elif isinstance(remoteId, str):
        # Already extracted
        return remoteId
    else:
        try:
            remoteId_key = list(remoteId.keys())[0]
            remoteId_value = remoteId[remoteId_key][0]
            return remoteId_value
        except:
            return ""


def get_next_working_day_dt(input_dt: datetime) -> datetime:
    """
    Moves a datetime object to the next working day if it's on a weekend,
    preserving the original time.
    """
    while input_dt.weekday() >= 5:  # 5=Saturday, 6=Sunday
        input_dt += timedelta(days=1)
    return input_dt


def set_delivery_date(raw_input) -> datetime:
    """
    Safely handles string, None, or datetime inputs and returns a valid
    working day as a full datetime object.
    """
    if raw_input is None:
        return get_next_working_day_dt(datetime.now(timezone.utc))
    elif isinstance(raw_input, str):
        start_dt = datetime.fromisoformat(raw_input.replace('Z', '+00:00'))
        return get_next_working_day_dt(start_dt)
    else:
        return get_next_working_day_dt(raw_input)


# ============== Base Exporter ==============

class BaseExporter(ABC):
    """Base class for all exporters with common functionality."""

    def __init__(self, config, auth, snapshot_dir: str, output_dir: str):
        self.config = config
        self.auth = auth
        self.SNAPSHOT_DIR = snapshot_dir
        self.OUTPUT_DIR = output_dir
        self.optiply_base_url = config.optiply_base_url

    def get_snapshot(self, stream: str, converters: dict = None) -> Optional[pd.DataFrame]:
        """Load a snapshot file."""
        path = self.config.get_snapshot_path(stream)
        if os.path.isfile(path):
            return pd.read_csv(path, converters=converters or {})
        return None

    def snapshot_records(self, stream_data: pd.DataFrame, stream: str, pk: str = "id", return_full: bool = False) -> Optional[pd.DataFrame]:
        """Save records to snapshot and return processed data."""
        if stream_data is None or stream_data.empty:
            return None

        path = self.config.get_snapshot_path(stream)
        return_data = None

        if os.path.isfile(path):
            snapshot = pd.read_csv(path, dtype="object")
            snapshot[pk] = snapshot[pk].astype(str)
        else:
            snapshot = None

        if snapshot is not None:
            stream_data[pk] = stream_data[pk].astype(str)
            stream_data = pd.concat([snapshot, stream_data])
            return_data = stream_data.drop_duplicates(pk, keep=False)
            stream_data = stream_data.drop_duplicates(pk, keep="last")
            stream_data.to_csv(path, index=False)
            if return_full:
                return stream_data
        else:
            stream_data.to_csv(path, index=False)
            return_data = stream_data

        return return_data

    @abstractmethod
    def run(self) -> bool:
        """Execute the export. Returns True if data was exported."""
        pass


# ============== Product Exporter ==============

class ProductExporter(BaseExporter):
    """Exports products from Optiply."""

    def run(self) -> bool:
        if not (self.config.export_buy_orders or self.config.export_production_orders or self.config.export_stock_transfers):
            print("Skipping products snapshot update, not needed for this Tenant!")
            return False

        print("Updating Products snapshot from Optiply...")
        products_snap = self.get_snapshot("export_optiply_products")

        if products_snap is not None and not products_snap.empty:
            last_check = pd.to_datetime(products_snap["updated_at"]).max().strftime("%Y-%m-%dT%H:%M:%SZ")
            url = f"{self.optiply_base_url}/products?page[limit]=100&filter[updatedAt][gt]={last_check}"
        else:
            url = f"{self.optiply_base_url}/products"

        data = self.auth.get_data(url)
        products = pd.DataFrame(data)

        if products is not None and not products.empty:
            products = gs.explode_json_to_cols(products, "attributes")
            product_columns = [c for c in products.columns if c in ["id", "attributes.name", "attributes.skuCode", "attributes.updatedAt", "attributes.remoteIdMap"]]
            products = products[product_columns]
            products = products.rename(columns=lambda x: x.replace('attributes.', ''))
            products = products.rename(columns={
                "skuCode": "sku",
                "updatedAt": "updated_at",
                "remoteIdMap": "product_remoteId",
            })

            if "product_remoteId" in products.columns:
                products["product_remoteId"] = products["product_remoteId"].fillna({})
                products["product_remoteId"] = products["product_remoteId"].apply(extract_remoteId)

            self.snapshot_records(products, "export_optiply_products", pk="id")

        del products, data, products_snap
        return True


# ============== Supplier Exporter ==============

class SupplierExporter(BaseExporter):
    """Exports suppliers from Optiply."""

    def run(self) -> bool:
        if not self.config.export_buy_orders:
            print("Skipping suppliers snapshot update, not needed for this Tenant!")
            return False

        print("Updating Suppliers snapshot from Optiply...")
        suppliers_snap = self.get_snapshot("export_optiply_suppliers")

        if suppliers_snap is not None and not suppliers_snap.empty:
            last_check = pd.to_datetime(suppliers_snap["updated_at"]).max().strftime("%Y-%m-%dT%H:%M:%SZ")
            url = f"{self.optiply_base_url}/suppliers?page[limit]=100&filter[updatedAt][gt]={last_check}"
        else:
            url = f"{self.optiply_base_url}/suppliers?page[limit]=100"

        data = self.auth.get_data(url)
        suppliers = pd.DataFrame(data)

        if suppliers is not None and not suppliers.empty:
            suppliers = gs.explode_json_to_cols(suppliers, "attributes")
            suppliers_cols = [c for c in suppliers.columns if c in ["id", "attributes.updatedAt", "attributes.name", "attributes.remoteIdMap"]]
            suppliers = suppliers[suppliers_cols]
            suppliers = suppliers.rename(columns=lambda x: x.replace('attributes.', ''))
            suppliers = suppliers.rename(columns={
                "updatedAt": "updated_at",
                "name": "supplier_name",
                "remoteIdMap": "supplier_remoteId"
            })

            if "supplier_remoteId" in suppliers.columns:
                suppliers["supplier_remoteId"] = suppliers["supplier_remoteId"].fillna({})
                suppliers["supplier_remoteId"] = suppliers["supplier_remoteId"].apply(extract_remoteId)

            self.snapshot_records(suppliers, "export_optiply_suppliers", pk="id")

        del suppliers, data, suppliers_snap
        return True


# ============== Product Composition Exporter ==============

class ProductCompositionExporter(BaseExporter):
    """Exports product compositions from Optiply (for ZohoInventory)."""

    def run(self) -> bool:
        if not self.config.export_production_parts:
            print("Skipping product compositions snapshot update, not needed for this Tenant!")
            return False

        print("Updating product compositions snapshot from Optiply...")
        product_compositions_snap = self.get_snapshot("export_optiply_product_compositions")

        if product_compositions_snap is not None and not product_compositions_snap.empty:
            last_check = pd.to_datetime(product_compositions_snap["updated_at"]).max().strftime("%Y-%m-%dT%H:%M:%SZ")
            url = f"{self.optiply_base_url}/productCompositions?page[limit]=100&filter[updatedAt][gt]={last_check}"
        else:
            url = f"{self.optiply_base_url}/productCompositions?page[limit]=100"

        del product_compositions_snap

        data = self.auth.get_data(url)
        product_compositions = pd.DataFrame(data)
        del data

        if product_compositions is not None and not product_compositions.empty:
            product_compositions = gs.explode_json_to_cols(product_compositions, "attributes")
            product_compositions_cols = [c for c in product_compositions.columns if c in ["id", "attributes.uuid", "attributes.updatedAt", "attributes.composedProductId", "attributes.composedProductUuid", "attributes.partProductUuid", "attributes.partProductId", "attributes.partQuantity"]]
            product_compositions = product_compositions[product_compositions_cols]
            product_compositions = product_compositions.rename(columns=lambda x: x.replace('attributes.', ''))
            product_compositions = product_compositions.rename(columns={
                "updatedAt": "updated_at",
                "composedProductId": "composed_product_id",
                "composedProductUuid": "composed_product_uuid",
                "partProductId": "part_product_id",
                "partProductUuid": "part_product_uuid",
                "partQuantity": "part_quantity"
            })

            self.snapshot_records(product_compositions, "export_optiply_product_compositions", pk="uuid")

        del product_compositions
        return True


# ============== Receipt Line Exporter ==============

class ReceiptLineExporter(BaseExporter):
    """Exports receipt lines (item deliveries) from Optiply to remote systems."""

    def run(self) -> bool:
        if not self.config.export_stock and not self.config.export_deliveries:
            print("Skipping itemDeliveries, not needed for this Tenant!")
            return False

        print("Checking receiptLines...")
        snap_receiptLines = self.get_snapshot("receipt_export")

        if snap_receiptLines is not None and not snap_receiptLines.empty:
            the_ID = snap_receiptLines["id"].max()
            url_new = f"{self.optiply_base_url}/receiptLines?filter[id][gt]={the_ID}&page[limit]=100&filter[createdFromPublicApi]=false&sort=id"
        else:
            url_new = f"{self.optiply_base_url}/receiptLines?filter[createdFromPublicApi]=false"

        data_new = self.auth.get_data(url_new)
        new_receiptLines = pd.DataFrame(data_new)

        if new_receiptLines is not None and new_receiptLines.empty:
            new_receiptLines = None

        # Handle resend deliveries
        if self.config.send_deliveryIds is not None:
            url_resend = f"{self.optiply_base_url}/receiptLines?filter[id]=[{self.config.send_deliveryIds}]"
            data_resend = self.auth.get_data(url_resend)
            resend_receiptLines = pd.DataFrame(data_resend)
            del data_resend
        else:
            resend_receiptLines = None

        if resend_receiptLines is not None and resend_receiptLines.empty:
            resend_receiptLines = None

        # Combine new and resend
        if new_receiptLines is not None or resend_receiptLines is not None:
            receiptLines = pd.concat([new_receiptLines, resend_receiptLines])
        else:
            receiptLines = None

        if receiptLines is not None and not receiptLines.empty:
            receiptLines["id"] = receiptLines["id"].astype(int)
            receiptLines = receiptLines.drop_duplicates(subset=["id"])
            self.snapshot_records(receiptLines[["id"]], "receipt_export", pk="id")
        else:
            print("LOGGING: [ReceiptLines] No new data was fetched in this run")
            receiptLines = None

        if receiptLines is not None:
            receiptLines = gs.explode_json_to_cols(receiptLines, "attributes")

            if not receiptLines.empty:
                receiptLines = receiptLines[["id", "attributes.occurred", "attributes.buyOrderLineId", "attributes.quantity"]]
                receiptLines = receiptLines.rename(columns={
                    "id": "receipt_id",
                    "attributes.occurred": "occurred",
                    "attributes.buyOrderLineId": "buyOrderLineId",
                    "attributes.quantity": "quantity"
                })

        # Get product ID associated with receipt line
        if receiptLines is not None:
            for i, row in receiptLines.iterrows():
                url = f"{self.optiply_base_url}/receiptLines/{row['receipt_id']}/buyOrderLine"
                response = self.auth._request("GET", url=url)
                if response.status_code == 200:
                    resp = response.json()
                    receiptLines.loc[receiptLines['receipt_id'] == row['receipt_id'], "productId"] = int(resp["data"]["attributes"]["productId"])
                else:
                    raise Exception(response.text)

            receiptLines["productId"] = receiptLines["productId"].astype(int)

        # Get product data for matching
        if receiptLines is not None:
            url = f"{self.optiply_base_url}/products"
            data = self.auth.get_data(url=url)
            products = pd.DataFrame(data)
            products["id"] = products["id"].astype(int)
            products = gs.explode_json_to_cols(products, "attributes")
            product_columns = [c for c in products.columns if c in ["id", "attributes.name", "attributes.skuCode", "attributes.updatedAt", "attributes.remoteIdMap", "attributes.articleCode"]]
            products = products[product_columns]

            if 'attributes.remoteIdMap' in products.columns:
                products["attributes.remoteIdMap"] = products["attributes.remoteIdMap"].astype(str).str.extract(r"\[(.*?)\]", expand=False)

            if not receiptLines.empty:
                products = products.rename(columns={"id": "productId"})
                receiptLines = receiptLines.merge(products, on="productId", how="left")

        if receiptLines is not None:
            data = []
            if self.config.export_stock and not self.config.export_deliveries:
                receiptLines = self._process_stock_export(receiptLines)
            elif self.config.export_deliveries and not self.config.export_stock:
                receiptLines = self._process_delivery_export(receiptLines)

        return True

    def _process_stock_export(self, receiptLines: pd.DataFrame) -> Optional[pd.DataFrame]:
        """Process receipt lines for stock updates (Shopify/WooCommerce)."""
        target = self.config.target

        if target.startswith("woocommerce"):
            receiptLines = receiptLines[["attributes.name", "attributes.skuCode", "quantity", "attributes.articleCode"]]
            receiptLines["quantity"] = receiptLines["quantity"].astype(float).astype(int)
            receiptLines = receiptLines.groupby(["attributes.articleCode", "attributes.name", "attributes.skuCode"]).sum().reset_index()
        elif target.startswith("shopify"):
            receiptLines = receiptLines[["attributes.name", "attributes.skuCode", "quantity", "attributes.remoteIdMap"]]
            receiptLines["quantity"] = receiptLines["quantity"].astype(float).astype(int)
            receiptLines = receiptLines.groupby(["attributes.remoteIdMap", "attributes.name", "attributes.skuCode"]).sum().reset_index()
        else:
            return None

        data = []
        for i, row in receiptLines.iterrows():
            record = {
                "product_name": row["attributes.name"],
                "sku": row["attributes.skuCode"],
                "quantity": row["quantity"],
                "operation": "add",
            }

            if target.startswith("woocommerce"):
                record["id"] = row["attributes.articleCode"]
            elif target.startswith("shopify") or target.startswith("lightspeed"):
                record["variant_id"] = row["attributes.remoteIdMap"]

            data.append(record)

        payload = pd.DataFrame(data)
        if payload is not None and not payload.empty:
            payload.to_csv(f"{self.OUTPUT_DIR}/UpdateInventory.snapshot.csv", index=False)
            gs.to_singer(payload, "UpdateInventory", self.OUTPUT_DIR)

        return payload

    def _process_delivery_export(self, receiptLines: pd.DataFrame) -> pd.DataFrame:
        """Process receipt lines for delivery export (BigQuery)."""
        data = []
        for i, row in receiptLines.iterrows():
            data.append({
                "id": row["receipt_id"],
                "occurred": row["occurred"],
                "buyOrderLineId": row["buyOrderLineId"],
                "product_remoteId": row["attributes.remoteIdMap"],
                "product_sku": row["attributes.sku"],
                "quantity": row["quantity"]
            })

        receiptLines = pd.DataFrame(data)
        receiptLines = receiptLines[["id", "occurred", "buyOrderLineId", "product_remoteId", "product_sku", "quantity"]]
        print("QUERY - sending data to table...")
        gs.to_singer(receiptLines, "ReceiptLines", self.OUTPUT_DIR)
        return receiptLines


# ============== Buy Order Exporter ==============

class BuyOrderExporter(BaseExporter):
    """Exports buy orders from Optiply to remote systems."""

    def run(self) -> bool:
        if not self.config.export_buy_orders or self.config.export_stock_transfers:
            print("Skipping buyOrders, not needed for this Tenant!")
            return False

        print("Checking buyOrders...")

        # Get new buy orders
        buy_orders_snap = self.get_snapshot("export_optiply_buy_orders")

        if buy_orders_snap is not None and not buy_orders_snap.empty:
            last_check = pd.to_datetime(buy_orders_snap["created_at"]).max().strftime("%Y-%m-%dT%H:%M:%SZ")
            url_new = f"{self.optiply_base_url}/buyOrders?filter[completed]=null&page[limit]=100&filter[createdFromPublicApi]=false&filter[assembly]=false&filter[createdAt][gt]={last_check}"
        else:
            url_new = f"{self.optiply_base_url}/buyOrders?filter[completed]=null&page[limit]=100&filter[createdFromPublicApi]=false&filter[assembly]=false"

        if not self.config.buyOrders_createdFromPublicApi:
            url_new = url_new.replace("&filter[createdFromPublicApi]=false", "")

        data_new = self.auth.get_data(url_new)
        new_buyOrders = pd.DataFrame(data_new)

        if new_buyOrders is not None and new_buyOrders.empty:
            new_buyOrders = None

        # Handle resend
        if self.config.send_buyOrderIds is not None:
            url_resend = f"{self.optiply_base_url}/buyOrders?filter[completed]=null&filter[createdFromPublicApi]=false&filter[assembly]=false&filter[id]=[{self.config.send_buyOrderIds}]"
            data_resend = self.auth.get_data(url_resend)
            resend_buyOrders = pd.DataFrame(data_resend)
        else:
            resend_buyOrders = None

        if resend_buyOrders is not None and resend_buyOrders.empty:
            resend_buyOrders = None

        if new_buyOrders is not None or resend_buyOrders is not None:
            buyOrders = pd.concat([resend_buyOrders, new_buyOrders])
        else:
            buyOrders = None

        print(f"Final buyOrders to check buyOrderLines and send: {buyOrders}")

        if buyOrders is not None and not buyOrders.empty:
            buyOrders["id"] = buyOrders["id"].astype(int)
            buyOrders = buyOrders.drop_duplicates(subset=["id"])
            buyOrders = gs.explode_json_to_cols(buyOrders, "attributes")

            filter_cols = ["id", "attributes.placed", "attributes.updatedAt", "attributes.createdAt", "attributes.remoteIdMap", "attributes.supplierId", "attributes.expectedDeliveryDate"]
            filter_cols = [col for col in filter_cols if col in buyOrders.columns]
            buyOrders = buyOrders[filter_cols]
            buyOrders = buyOrders.rename(columns=lambda x: x.replace('attributes.', ''))
            buyOrders = buyOrders.rename(columns={
                "updatedAt": "updated_at",
                "createdAt": "created_at",
                "remoteIdMap": "remoteId",
                "expectedDeliveryDate": "delivery_date"
            })

            if "remoteId" in buyOrders.columns:
                buyOrders["remoteId"] = buyOrders["remoteId"].fillna({})
                buyOrders["remoteId"] = buyOrders["remoteId"].apply(extract_remoteId)

                if self.config.ignore_remoteIds:
                    buyOrders["remoteId"] = ""

                buyOrders = buyOrders[buyOrders["remoteId"].str.len() == 0]
                buyOrders = buyOrders.drop(columns=["remoteId"])

            self.snapshot_records(buyOrders[["id", "supplierId", "updated_at", "created_at"]], "export_optiply_buy_orders", pk="id")
        else:
            print("LOGGING: [BuyOrders] No new data was fetched in this run")
            buyOrders = None

        # Get suppliers information
        if buyOrders is not None and not buyOrders.empty:
            buyOrders = self._merge_suppliers(buyOrders)

        # Get buy order lines
        if buyOrders is not None and not buyOrders.empty:
            bo_lines = self._fetch_buy_order_lines(buyOrders)
            if bo_lines is not None and not bo_lines.empty:
                buyOrders = self._process_buy_order_lines(buyOrders, bo_lines)

        # Transform and output
        if buyOrders is not None and not buyOrders.empty:
            buyOrders = self._transform_buy_orders(buyOrders)
            self._write_singer(buyOrders)

        return True

    def _merge_suppliers(self, buyOrders: pd.DataFrame) -> pd.DataFrame:
        """Merge supplier information with buy orders."""
        suppliers_snap = self.get_snapshot("export_optiply_suppliers")

        if self.config.sync_buy_orders:
            suppliers_monta = self.get_snapshot("suppliers_monta", converters={"remoteId": str})
            suppliers_monta = suppliers_monta.rename(columns={"remoteId": "Code", "optiply_id": "supplier_id"})
        else:
            suppliers_monta = self.get_snapshot("suppliers_monta", converters={"Code": str})

        suppliers_snap["id"] = suppliers_snap["id"].astype("int64")

        buyOrders = buyOrders.merge(suppliers_snap, how="left", left_on="supplierId", right_on="id", suffixes=["", "_supplier"])

        if self.config.second_flavor:
            if self.config.multi_shop:
                buyOrders = buyOrders.merge(suppliers_monta, how="inner", left_on="supplierId", right_on="supplier_id")
            else:
                buyOrders = buyOrders.merge(suppliers_monta, how="left", left_on="supplierId", right_on="supplier_id")

        buyOrders["placed"] = pd.to_datetime(buyOrders["placed"])
        buyOrders["delivery_date"] = buyOrders["delivery_date"].apply(set_delivery_date)

        # Merge with import buy orders for warehouse
        import_buyOrders_snap = self.get_snapshot("buy_orders")
        if import_buyOrders_snap is not None and not import_buyOrders_snap.empty and "Warehouse" in import_buyOrders_snap.columns:
            buyOrders = buyOrders.merge(import_buyOrders_snap, how="left", left_on="id", right_on="optiply_id")

        if buyOrders is not None and len(buyOrders) == 0:
            buyOrders = None

        return buyOrders

    def _fetch_buy_order_lines(self, buyOrders: pd.DataFrame) -> Optional[pd.DataFrame]:
        """Fetch buy order lines for all buy orders."""
        supplier_products_snap = self.get_snapshot("supplier_products")
        bo_lines = None

        for _, bo_row in buyOrders.iterrows():
            order_supplier_products = None
            if supplier_products_snap is not None and "lot_size" in supplier_products_snap.columns:
                order_supplier_products = supplier_products_snap[supplier_products_snap["supplier_optiply_id"] == bo_row["supplierId"]][["lot_size", "ID_product"]]

            bo_id = bo_row["id"]
            url_bo_lines = f"{self.optiply_base_url}/buyOrderLines?filter[buyOrderId]={bo_id}"
            data = self.auth.get_data(url_bo_lines)
            bo_lines_data = pd.DataFrame(data)

            if bo_lines_data.empty:
                print(f"No buyOrderLines found for buyOrderId = {bo_id}")
                continue

            bo_lines_data = bo_lines_data[["id", "attributes"]]
            bo_lines_data = pd.concat([bo_lines_data.drop(['attributes'], axis=1), bo_lines_data['attributes'].apply(pd.Series)], axis=1)
            bo_lines_data = bo_lines_data[["buyOrderId", "id", "productId", "quantity", "subtotalValue"]]
            bo_lines = pd.concat([bo_lines, bo_lines_data], ignore_index=True)

        return bo_lines

    def _process_buy_order_lines(self, buyOrders: pd.DataFrame, bo_lines: pd.DataFrame) -> pd.DataFrame:
        """Process buy order lines with product information."""
        bo_lines = bo_lines.rename(columns={"id": "line_id", "subtotalValue": "sub_total_price"})

        products_snapshot = self.get_snapshot("export_optiply_products")
        products_snapshot = products_snapshot.rename(columns={"id": "productId"})

        bo_lines = bo_lines.merge(products_snapshot, how="left", on="productId")

        # Merge with supplier products if available
        supplier_products_snap = self.get_snapshot("supplier_products")
        if supplier_products_snap is not None and "ID_product" in supplier_products_snap.columns:
            order_supplier_products = supplier_products_snap[["lot_size", "ID_product"]]
            bo_lines = bo_lines.merge(order_supplier_products, how="left", left_on="product_remoteId", right_on="ID_product")

        # Fill missing products
        bo_lines = self._fill_products(bo_lines)
        bo_lines = bo_lines[~bo_lines["sku"].isna()]

        # Apply lot size logic
        if not self.config.use_lot:
            bo_lines["lot_size"] = 1
        elif self.config.useLOT_PurchaseLotSize:
            bo_lines["lot_size"] = 1

        bo_lines = bo_lines.sort_values(by="sku")

        return self._filter_bo_lines(bo_lines, buyOrders)

    def _fill_products(self, bo_lines: pd.DataFrame) -> pd.DataFrame:
        """Fill in missing product SKU information."""
        mask = bo_lines["sku"].isna()
        df_ok = bo_lines[~mask]
        df_nok = bo_lines[mask]

        for i, row in df_nok.iterrows():
            response = self.auth._request("GET", url=f"{self.optiply_base_url}/products?page[limit]=100&filter[id]={row['productId']}")
            data = response.json()["data"]
            if data:
                product_sku = data[0]["attributes"]["skuCode"]
            else:
                print(f"DEBUG: No product data found for product_id [{row['productId']}]\nSkipping BuyOrderLine...")
                product_sku = None
            df_nok.loc[i, "sku"] = product_sku

        return pd.concat([df_ok, df_nok])

    def _filter_bo_lines(self, bo_lines: pd.DataFrame, buyOrders: pd.DataFrame) -> pd.DataFrame:
        """Filter buy order lines based on target requirements."""
        target = self.config.target

        if self.config.query_based:
            bo_lines = bo_lines.rename(columns={"sku": "product_sku"})
            filter_cols = ["line_id", "product_remoteId", "product_sku", "quantity", "buyOrderId"]
        elif self.config.map_batch:
            bo_lines["batch"] = bo_lines["buyOrderId"]
            filter_cols = ["sku", "line_id", "remoteId", "product_remoteId", "quantity", "lot_size", "batch", "buyOrderId"]
        elif self.config.export_BOLine_price:
            filter_cols = ["sku", "line_id", "remoteId", "product_remoteId", "quantity", "lot_size", "sub_total_price", "buyOrderId"]
        elif target.startswith("easyecom") or target.startswith("netsuite"):
            bo_lines["sub_total_price"] = pd.to_numeric(bo_lines["sub_total_price"], errors='coerce')
            bo_lines["unit_price"] = (bo_lines["sub_total_price"] / bo_lines["quantity"]).round(2)

            if self.config.send_tax_rate:
                filter_cols = ["sku", "line_id", "product_remoteId", "quantity", "lot_size", "unit_price", "tax_rate", "buyOrderId"]
                products_snapshot = self.get_snapshot("products")
                products_snapshot = products_snapshot.rename(columns={"remoteId": "product_remoteId"})
                bo_lines = bo_lines.merge(products_snapshot[["product_remoteId", "tax_rate"]], on="product_remoteId", how="left")
                bo_lines["unit_price"] = bo_lines["unit_price"] * (1 + bo_lines["tax_rate"])
                bo_lines["unit_price"] = bo_lines["unit_price"].round(2)
            elif target.startswith("easyecom"):
                filter_cols = ["sku", "line_id", "product_remoteId", "quantity", "lot_size", "unit_price", "buyOrderId"]
            else:
                filter_cols = ["sku", "product_remoteId", "quantity", "unit_price", "batch", "buyOrderId"]
        else:
            filter_cols = ["sku", "line_id", "product_remoteId", "quantity", "lot_size", "buyOrderId"]

        filter_cols = [col for col in filter_cols if col in bo_lines.columns]
        bo_lines = bo_lines[filter_cols]

        if "sub_total_price" in bo_lines.columns:
            bo_lines["sub_total_price"] = bo_lines["sub_total_price"].astype(float).round(2)

        if target.startswith("odoo"):
            bo_lines["product_remoteId"] = bo_lines["product_remoteId"].astype(float).astype(int)

        return self._group_lines(bo_lines, buyOrders)

    def _group_lines(self, bo_lines: pd.DataFrame, buyOrders: pd.DataFrame) -> pd.DataFrame:
        """Group lines by buy order."""
        target = self.config.target

        if target.startswith("netsuite"):
            bo_lines = bo_lines.rename(columns={"product_remoteId": "itemId", "unit_price": "unitPrice"})
            bo_lines["itemId"] = bo_lines["itemId"].astype(str)
            buyOrders["id"] = buyOrders["id"].astype(int).astype(str)
            bo_lines["batch"] = bo_lines["batch"].astype(int).astype(str)

            if self.config.send_locationId is not None:
                bo_lines["locationId"] = self.config.send_locationId
                bo_lines["locationId"] = bo_lines["locationId"].astype(str)

            buyOrders["lines"] = buyOrders["id"].apply(lambda po: bo_lines[bo_lines["batch"] == po].to_dict(orient="records"))
        else:
            lines_grouped = bo_lines.groupby('buyOrderId').apply(lambda x: x.drop('buyOrderId', axis=1).to_dict('records')).rename('lines')
            buyOrders = buyOrders.merge(lines_grouped, left_on='id', right_index=True, how='left')
            buyOrders['lines'] = buyOrders['lines'].apply(lambda d: d if isinstance(d, list) else [])
            buyOrders['lines'] = buyOrders['lines'].apply(json.dumps)

        return buyOrders

    def _transform_buy_orders(self, buyOrders: pd.DataFrame) -> pd.DataFrame:
        """Transform buy orders to target format."""
        target = self.config.target

        if buyOrders is not None and not buyOrders.empty and not self.config.second_flavor:
            if not self.config.query_based:
                buyOrders["externalid"] = buyOrders["id"]
                filter_cols = ["id", "placed", "delivery_date", "lines", "supplierId", "remoteId", "supplier_name", "Warehouse", "supplier_remoteId", "externalid"]
                filter_cols = [col for col in filter_cols if col in buyOrders.columns]
                buyOrders = buyOrders[filter_cols]

                if target.startswith("netsuite"):
                    buyOrders = buyOrders.rename(columns={
                        "id": "purchaseOrderNumber",
                        "placed": "issueDate",
                        "supplier_remoteId": "vendorId",
                        "delivery_date": "dueDate",
                        "lines": "lineItems",
                    })
                    buyOrders["purchaseOrderNumber"] = buyOrders["purchaseOrderNumber"].astype(str)
                    buyOrders["vendorId"] = buyOrders["vendorId"].astype(str)
                    buyOrders = buyOrders.drop(columns=["supplierId", "remoteId", "supplier_name"])
                    buyOrders["description"] = buyOrders["externalid"].astype(str)
                    buyOrders = buyOrders.rename(columns={"externalid": "externalId"})
                else:
                    buyOrders = buyOrders.rename(columns={
                        "id": "id",
                        "supplierId": "customer_id",
                        "placed": "transaction_date",
                        "delivery_date": "created_at",
                        "lines": "line_items",
                    })

                if target.startswith("logic4"):
                    buyOrders["remarks"] = "OP-" + buyOrders["id"].astype(str)

                if target.startswith("odoo"):
                    buyOrders = buyOrders.rename(columns={"id": "origin"})
            else:
                filter_cols = ["id", "placed", "delivery_date", "lines", "supplier_remoteId", "supplier_name", "syncedDate"]
                filter_cols = [col for col in filter_cols if col in buyOrders.columns]
                buyOrders = buyOrders[filter_cols]

                if str(self.config.tenant_id) == "1114":
                    buyOrders["supplier_remoteId"] = buyOrders["supplier_remoteId"].astype(float).astype(int)

                buyOrders = buyOrders.rename(columns={"lines": "line_items"})

            # Add payment terms
            if self.config.export_buyOrder_payment_terms:
                suppliers_snapshot = self.get_snapshot("suppliers")
                suppliers_snapshot = suppliers_snapshot.rename(columns={"optiply_id": "customer_id"})
                buyOrders["customer_id"] = buyOrders["customer_id"].astype(float).astype(int)
                suppliers_snapshot["customer_id"] = suppliers_snapshot["customer_id"].astype(float).astype(int)
                buyOrders = buyOrders.merge(suppliers_snapshot[["customer_id", "paymentTerms"]], on="customer_id", how="left")
                buyOrders = buyOrders.rename(columns={"paymentTerms": "payment_terms"})
                buyOrders["payment_terms"] = buyOrders["payment_terms"].astype("Int64")

        elif buyOrders is not None and not buyOrders.empty and self.config.second_flavor:
            buyOrders = buyOrders[["id", "placed", "delivery_date", "lines", "Code"]]
            buyOrders["externalid"] = buyOrders["id"]
            buyOrders = buyOrders.rename(columns={
                "id": "id",
                "Code": "customer_id",
                "placed": "transaction_date",
                "delivery_date": "created_at",
                "lines": "line_items",
            })

        return buyOrders

    def _write_singer(self, buyOrders: pd.DataFrame):
        """Write buy orders to singer format."""
        target = self.config.target

        if target.startswith("netsuite"):
            print("Creating singer file for netsuite to purchaseOrders...")
            gs.to_singer(buyOrders, "purchaseOrders", self.OUTPUT_DIR, allow_objects=True)
        elif buyOrders is not None and not buyOrders.empty and not self.config.second_flavor:
            print("Creating singer file to buyOrders...")
            gs.to_singer(buyOrders, "BuyOrders", self.OUTPUT_DIR)
        elif buyOrders is not None and not buyOrders.empty and self.config.second_flavor:
            print("QUERY - Creating singer file...")
            gs.to_singer(buyOrders, "BuyOrders", self.OUTPUT_DIR)


# ============== Production Order Exporter ==============

class ProductionOrderExporter(BaseExporter):
    """Exports production orders from Optiply to remote systems."""

    def run(self) -> bool:
        if not self.config.export_production_orders:
            print("Skipping productionOrders, not needed for this Tenant!")
            return False

        print("Checking productionOrders...")

        production_orders_snap = self.get_snapshot("export_optiply_production_orders")

        if production_orders_snap is not None and not production_orders_snap.empty:
            last_check = pd.to_datetime(production_orders_snap["created_at"]).max().strftime("%Y-%m-%dT%H:%M:%SZ")
            url_new = f"{self.optiply_base_url}/buyOrders?filter[completed]=null&page[limit]=100&filter[createdFromPublicApi]=false&filter[assembly]=true&filter[createdAt][gt]={last_check}"
        else:
            url_new = f"{self.optiply_base_url}/buyOrders?filter[completed]=null&page[limit]=100&filter[createdFromPublicApi]=false&filter[assembly]=true"

        data_new = self.auth.get_data(url_new)
        productionOrders = pd.DataFrame(data_new)
        del data_new

        if productionOrders is not None and productionOrders.empty:
            productionOrders = None

        if productionOrders is not None and not productionOrders.empty:
            productionOrders["id"] = productionOrders["id"].astype(int)
            productionOrders = productionOrders.drop_duplicates(subset=["id"])
            productionOrders = gs.explode_json_to_cols(productionOrders, "attributes")

            filter_cols = ["id", "attributes.createdAt", "attributes.placed"]
            filter_cols = [col for col in filter_cols if col in productionOrders.columns]
            productionOrders = productionOrders[filter_cols]

            productionOrders = productionOrders.rename(columns={
                "id": "production_order_id",
                "attributes.createdAt": "created_at",
                "attributes.placed": "placed"
            })
        else:
            print("LOGGING: [ProductionOrders] No new data was fetched in this run")
            productionOrders = None

        if productionOrders is not None and not productionOrders.empty:
            productionOrders["placed"] = pd.to_datetime(productionOrders["placed"])

        production_order_lines = self._fetch_production_order_lines(productionOrders)

        # Add composition parts if needed
        if self.config.export_production_parts and production_order_lines is not None and not production_order_lines.empty:
            production_order_lines = self._add_composition_parts(production_order_lines)

        # Handle resend
        if self.config.send_productionOrderIds is not None:
            print("Resend production orders not fully implemented yet...")

        # Combine and process
        if productionOrders is not None and production_order_lines is not None:
            production_order_lines = production_order_lines.merge(productionOrders, how="left", on="production_order_id")
            production_order_lines["delivery_date"] = production_order_lines["delivery_date"].apply(set_delivery_date).astype(str)
            production_order_lines["placed"] = pd.to_datetime(production_order_lines["placed"])

        # Send notification
        if production_order_lines is not None and not production_order_lines.empty:
            from utils.tools import send_slack_notification
            send_slack_notification(
                tenant_id=self.config.tenant_id,
                entity_name="Production Orders",
                number_of_records=len(production_order_lines)
            )

        # Write output
        if production_order_lines is not None and not production_order_lines.empty:
            self.snapshot_records(
                production_order_lines[["id", "production_order_id", "created_at"]],
                "export_optiply_production_orders",
                pk="id"
            )

            production_order_lines["externalid"] = production_order_lines["id"]
            production_order_lines = production_order_lines.drop(columns=["production_order_id", "created_at"])
            production_order_lines = production_order_lines.rename(columns={"placed": "transaction_date"})

            gs.to_singer(production_order_lines, self.config.production_order_sink, self.OUTPUT_DIR)

        return True

    def _fetch_production_order_lines(self, productionOrders: pd.DataFrame) -> Optional[pd.DataFrame]:
        """Fetch production order lines."""
        if productionOrders is None or productionOrders.empty:
            return None

        production_order_lines = pd.DataFrame()

        for _, po_row in productionOrders.iterrows():
            po_id = po_row["production_order_id"]
            url_po_lines = f"{self.optiply_base_url}/buyOrderLines?filter[buyOrderId]={po_id}"
            data = self.auth.get_data(url_po_lines)
            po_lines = pd.DataFrame(data)

            if not po_lines.empty:
                po_lines = gs.explode_json_to_cols(po_lines, "attributes")

                filter_cols = ["id", "attributes.quantity", "attributes.productId", "attributes.remoteIdMap", "attributes.buyOrderId", "attributes.expectedDeliveryDate"]
                filter_cols = [col for col in filter_cols if col in po_lines.columns]
                po_lines = po_lines[filter_cols]
                po_lines = po_lines.rename(columns=lambda x: x.replace('attributes.', ''))
                po_lines = po_lines.rename(columns={
                    "id": "id",
                    "quantity": "plannedQuantity",
                    "remoteIdMap": "remoteId",
                    "buyOrderId": "production_order_id",
                    "expectedDeliveryDate": "delivery_date"
                })

                if "remoteId" in po_lines.columns:
                    po_lines["remoteId"] = po_lines["remoteId"].fillna({})
                    po_lines["remoteId"] = po_lines["remoteId"].apply(extract_remoteId)
                    po_lines = po_lines[po_lines["remoteId"].str.len() == 0]

                products_snapshot = self.get_snapshot("export_optiply_products")
                products_snapshot = products_snapshot.rename(columns={"id": "productId"})
                po_lines = po_lines.merge(products_snapshot, how="left", on="productId")

                filter_cols = ["id", "production_order_id", "product_remoteId", "plannedQuantity", "delivery_date", "productId", "name"]
                filter_cols = [col for col in filter_cols if col in po_lines.columns]
                po_lines = po_lines[filter_cols]

                production_order_lines = pd.concat([production_order_lines, po_lines])

        del po_lines

        if production_order_lines.empty:
            return None
        return production_order_lines

    def _add_composition_parts(self, production_order_lines: pd.DataFrame) -> pd.DataFrame:
        """Add composition parts to production order lines."""
        product_compositions_snap = self.get_snapshot("export_optiply_product_compositions")
        products_snap = self.get_snapshot("export_optiply_products")

        if product_compositions_snap is None or product_compositions_snap.empty or products_snap is None or products_snap.empty:
            print("Required snapshots not found for processing production parts")
            return production_order_lines

        print("Processing production parts...")

        production_order_lines['productId'] = production_order_lines['productId'].astype(str)
        product_compositions_snap['composed_product_id'] = product_compositions_snap['composed_product_id'].astype(str)
        products_snap['id'] = products_snap['id'].astype(str)

        production_order_lines = production_order_lines.merge(
            product_compositions_snap[['composed_product_id', 'part_product_id', 'part_quantity']],
            how='left',
            left_on='productId',
            right_on='composed_product_id'
        )

        production_order_lines['part_product_id'] = production_order_lines['part_product_id'].astype(str)
        products_snap = products_snap.rename(columns={
            "id": "part_product_id",
            "product_remoteId": "part_product_remote_id",
            "name": "part_product_name"
        })
        production_order_lines = production_order_lines.merge(
            products_snap[['part_product_id', 'part_product_remote_id', 'part_product_name']],
            how='left',
            left_on='part_product_id',
            right_on='part_product_id',
            suffixes=('', '_part')
        )

        final_parts = []
        grouped = production_order_lines.sort_values('id').groupby(['id', 'product_remoteId', 'name', 'plannedQuantity', 'production_order_id', 'delivery_date'])
        for (buy_order_line_id, composed_product_remote_id, composed_product_name, planned_quantity, production_order_id, delivery_date), group in grouped:
            line_items = [
                {
                    'part_product_remoteId': row['part_product_remote_id'],
                    'part_product_name': row['part_product_name'],
                    'part_quantity': row['part_quantity']
                }
                for _, row in group.iterrows()
            ]

            final_parts.append({
                'id': buy_order_line_id,
                'product_remoteId': composed_product_remote_id,
                'production_order_id': production_order_id,
                'product_name': composed_product_name,
                'quantity': planned_quantity,
                'delivery_date': delivery_date,
                'line_items': line_items
            })

        production_order_lines = pd.DataFrame(final_parts)
        print(f"Processed production parts: {len(production_order_lines)} parts found")

        return production_order_lines


# ============== Stock Transfer Exporter ==============

class StockTransferExporter(BaseExporter):
    """Exports buy orders as stock transfers to warehouse systems."""

    def run(self) -> bool:
        if not self.config.export_stock_transfers or self.config.stock_transfer_from is None or self.config.stock_transfer_to is None:
            print("Skipping stockTransfer, not needed for this Tenant!")
            return False

        print("Checking stockTransfers...")

        stock_transfers_snap = self.get_snapshot("export_optiply_stock_transfers")

        if stock_transfers_snap is not None and not stock_transfers_snap.empty:
            last_check = pd.to_datetime(stock_transfers_snap["created_at"]).max().strftime("%Y-%m-%dT%H:%M:%SZ")
            url_new = f"{self.optiply_base_url}/buyOrders?filter[completed]=null&page[limit]=100&filter[createdFromPublicApi]=false&filter[assembly]=false&filter[createdAt][gt]={last_check}"
        else:
            url_new = f"{self.optiply_base_url}/buyOrders?filter[completed]=null&page[limit]=100&filter[createdFromPublicApi]=false&filter[assembly]=false"

        data_new = self.auth.get_data(url_new)
        new_stockTransfers = pd.DataFrame(data_new)

        if new_stockTransfers is not None and new_stockTransfers.empty:
            new_stockTransfers = None

        if self.config.send_stockTransfersIds is not None:
            url_resend = f"{self.optiply_base_url}/buyOrders?filter[completed]=null&filter[createdFromPublicApi]=false&filter[assembly]=false&filter[id]=[{self.config.send_stockTransfersIds}]"
            data_resend = self.auth.get_data(url_resend)
            resend_stockTransfers = pd.DataFrame(data_resend)
        else:
            resend_stockTransfers = None

        if resend_stockTransfers is not None and resend_stockTransfers.empty:
            resend_stockTransfers = None

        if new_stockTransfers is not None or resend_stockTransfers is not None:
            stockTransfers = pd.concat([resend_stockTransfers, new_stockTransfers])
        else:
            stockTransfers = None

        print(f"Final stockTransfers to check stockTransferLines and send: {stockTransfers}")

        if stockTransfers is not None and not stockTransfers.empty:
            stockTransfers["id"] = stockTransfers["id"].astype(int)
            stockTransfers = stockTransfers.drop_duplicates(subset=["id"])
            stockTransfers = gs.explode_json_to_cols(stockTransfers, "attributes")

            filter_cols = ["id", "attributes.placed", "attributes.updatedAt", "attributes.createdAt", "attributes.remoteIdMap", "attributes.remoteDataSyncedToDate", "attributes.expectedDeliveryDate"]
            filter_cols = [col for col in filter_cols if col in stockTransfers.columns]
            stockTransfers = stockTransfers[filter_cols]
            stockTransfers = stockTransfers.rename(columns=lambda x: x.replace('attributes.', ''))
            stockTransfers = stockTransfers.rename(columns={
                "updatedAt": "updated_at",
                "createdAt": "created_at",
                "remoteIdMap": "remoteId",
                "expectedDeliveryDate": "delivery_date",
                "remoteDataSyncedToDate": "syncedDate"
            })

            self.snapshot_records(stockTransfers[["id", "updated_at", "created_at"]], "export_optiply_stock_transfers", pk="id")
        else:
            print("LOGGING: [StockTransfers] No new data was fetched in this run")
            stockTransfers = None

        if stockTransfers is not None and not stockTransfers.empty:
            stockTransfers["placed"] = pd.to_datetime(stockTransfers["placed"])
            stockTransfers = self._fetch_transfer_lines(stockTransfers)

        if stockTransfers is not None and not stockTransfers.empty:
            stockTransfers = self._transform_transfers(stockTransfers)

        return True

    def _fetch_transfer_lines(self, stockTransfers: pd.DataFrame) -> pd.DataFrame:
        """Fetch buy order lines for stock transfers."""
        for _, bo_row in stockTransfers.iterrows():
            bo_id = bo_row["id"]
            url_bo_lines = f"{self.optiply_base_url}/buyOrderLines?filter[buyOrderId]={bo_id}"
            data = self.auth.get_data(url_bo_lines)
            bo_lines = pd.DataFrame(data)

            if not bo_lines.empty:
                bo_lines = gs.explode_json_to_cols(bo_lines, "attributes")

                filter_cols = ["attributes.quantity", "attributes.productId"]
                filter_cols = [col for col in filter_cols if col in bo_lines.columns]
                bo_lines = bo_lines[filter_cols]
                bo_lines = bo_lines.rename(columns=lambda x: x.replace('attributes.', ''))

                products_snapshot = self.get_snapshot("export_optiply_products")
                products_snapshot = products_snapshot.rename(columns={"id": "productId"})
                bo_lines = bo_lines.merge(products_snapshot, how="left", on="productId")

                bo_lines = self._fill_products(bo_lines)
                bo_lines = bo_lines.sort_values(by="sku")

                filter_cols = ["product_remoteId", "quantity"]
                filter_cols = [col for col in filter_cols if col in bo_lines.columns]
                bo_lines = bo_lines[filter_cols]

                stockTransfers.loc[_, "lines"] = bo_lines.to_json(orient="records")

        return stockTransfers

    def _fill_products(self, bo_lines: pd.DataFrame) -> pd.DataFrame:
        """Fill in missing product SKU information."""
        mask = bo_lines["sku"].isna()
        df_ok = bo_lines[~mask]
        df_nok = bo_lines[mask]

        for i, row in df_nok.iterrows():
            response = self.auth._request("GET", url=f"{self.optiply_base_url}/products?page[limit]=100&filter[id]={row['productId']}")
            data = response.json()["data"]
            if data:
                product_sku = data[0]["attributes"]["skuCode"]
            else:
                product_sku = None
            df_nok.loc[i, "sku"] = product_sku

        return pd.concat([df_ok, df_nok])

    def _transform_transfers(self, stockTransfers: pd.DataFrame) -> pd.DataFrame:
        """Transform stock transfers to target format."""
        stockTransfers["description"] = "OP-" + stockTransfers["id"].astype(str)
        filter_cols = ["description", "placed", "lines"]
        filter_cols = [col for col in filter_cols if col in stockTransfers.columns]
        stockTransfers = stockTransfers[filter_cols]

        stockTransfers["warehouse_from_id"] = self.config.stock_transfer_from
        stockTransfers["warehouse_to_id"] = self.config.stock_transfer_to

        stockTransfers = stockTransfers.rename(columns={
            "placed": "transaction_date",
            "lines": "line_items"
        })

        print("StockTransfer - Creating singer file...")
        gs.to_singer(stockTransfers, "WarehouseTransfers", self.OUTPUT_DIR)

        return stockTransfers
