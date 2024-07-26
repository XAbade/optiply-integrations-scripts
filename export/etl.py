import gluestick as gs
import pandas as pd
from numpy import nan as npnan
import os
import backoff
import requests
import json
from datetime import datetime, timedelta
from utils.auth import OptiplyAuthenticator
from utils.tools import snapshot_records, get_snaphot

# standard directory for hotglue
ROOT_DIR = os.environ.get("ROOT_DIR", ".")
INPUT_DIR = f"{ROOT_DIR}/sync-output"
OUTPUT_DIR = f"{ROOT_DIR}/etl-output"
SNAPSHOT_DIR = f"{ROOT_DIR}/snapshots"
ENV_ID = os.environ.get("ENV_ID", "dev.hotglue.optiply.nl")
TENANT_ID = os.environ.get('USER_ID', os.environ.get('TENANT', 'test-user'))

@backoff.on_exception(backoff.expo,requests.exceptions.RequestException,max_tries=5,factor=2)
def _request(url,headers):
    response = requests.get(url=url, headers=headers)
    response.raise_for_status()
    data = response.json()
    return data

# Get tenant config
config_path = f"{SNAPSHOT_DIR}/tenant-config.json"

if os.path.exists(config_path):
    with open(config_path) as f:
        config = json.load(f)
else:
    raise Exception("No 'tenant-config.json' provided.")

api_creds = config["apiCredentials"]
auth = OptiplyAuthenticator(api_creds, config_path)


# Get it from the linked targets
api_key = os.environ.get("API_KEY", "4JKWUk1pplawD9glfloRC9x2l8oF8sU18FPUNdjJ") # x-api-key
flow_id = "nfeL_OU1k"
url = f'https://client-api.hotglue.xyz/{ENV_ID}/{flow_id}/{TENANT_ID}/linkedTargets?config=true'
print(f"DEBUG: url to GET Target info is {url}")
headers={"Content-Type": "application/json", "x-api-key": api_key}

data = _request(url,headers)
print(f"DEBUG: Target config info is {data}")
target = data[0]['target']
print(f"DEBUG: Target is {target}")


# define Export defaults according to Tap
# Taps to where we export buyOrders:
default_export_buy_orders = (
    target.startswith("exact")
    or target.startswith("montapacking")
    or target.startswith("qls")
    or target.startswith("zohobooks")
    or target.startswith("zoho-inventory")
    or target.startswith("odoo")
    or target.startswith("bigquery")
    or target.startswith("logic4")
    )

# Taps to where we export stock updates: (checks if StartsWith because sometimes there are new versions like shopify-v2 or woocommerce-v2)
default_export_stock = (
    target.startswith("shopify")
    or target.startswith("woocommerce")
    )

# Taps to where we export receipts:
default_export_deliveries = (
    target.startswith("bigquery")
    )

# Taps to where we sent a query to a table: (checks if StartsWith because sometimes there are new versions like bigquery)
default_query_based = (
    target.startswith("bigquery")
    )

print(f"{target} default_export_buy_orders: {default_export_buy_orders} | {target} default_export_stock: {default_export_stock} | {target} default_query_based: {default_query_based} | {target} default_export_deliveries: {default_export_deliveries}")


# Check if a tenant has a custom config for any of those flags
response_data = data[0]
config = response_data.get("config", {})
export_buy_orders = config.get("export_buy_orders", default_export_buy_orders)
export_stock = config.get("export_stock", default_export_stock)
export_deliveries = config.get("export_deliveries", default_export_deliveries)
query_based = config.get("query_based", default_query_based)

print(f"{TENANT_ID} export_buy_orders: {export_buy_orders} | {TENANT_ID} export_stock: {export_stock} | {TENANT_ID} query_based: {query_based} | {TENANT_ID} export_deliveries: {export_deliveries}")


# MONTAPACKING - Check for second_flavor flag for Montapacking
second_flavor = False
multi_shop = False
if target == "montapacking":
    second_flavor = config.get("second_flavor", False)
    # Tenant 1127 and 1127_1 - 2 tenants and Monta shops linked to the same Optiply Shop, so we need to make sure we send the buyOrders only to the correct tenant
    multi_shop = config.get("multi_shop", False)
print(f"DEBUG: second_flavor is {second_flavor}")

# EXACT - Check useLOT flag for Exact - this will be used to set the final lot_size used to calculate the final buyOrderLine.quantity
use_lot = True
if target == "exact":
    use_lot = config.get("useLOT", True)
print(f"DEBUG: useLOT flag is set to {use_lot}")


# FUNCTIONS---------------------------------------------------------------------
def extract_remoteId(remoteId):
    if remoteId == {}:
        return ""
    else:
        remoteId_key = list(remoteId.keys())[0]
        remoteId_value = remoteId[remoteId_key][0]
        return remoteId_value

# Get Product from Optiply because it is not in the snapshot
def fill_products(df: pd.DataFrame):

    mask = df["sku"].isna()

    df_ok = df[~mask]
    df_nok = df[mask]

    for i, row in df_nok.iterrows():

        # GETs the product data using product_id
        response = auth._request(
            "GET",
            url=f"https://api.optiply.com/v1/products?page[limit]=100&filter[id]={row['attributes.productId']}",
        )

        # Finding the SKU of the product
        data = response.json()["data"]

        if data:
            product_sku = data[0]["attributes"]["skuCode"]
        else:
            print(
                f"DEBUG: No product data found for product_id [{row['attributes.productId']}]\nSkipping BuyOrderLine..."
            )
            product_sku = None

        # Updates the dataframe's sku
        df_nok.loc[i, "sku"] = product_sku

    return pd.concat([df_ok, df_nok])

### Handle delivery_date ###
# Handle delivery_date - Function to set the next working day if the date is a weekend
def get_next_working_day(date):
    while date.weekday() >= 5:  # 5 and 6 correspond to Saturday and Sunday
        date += timedelta(days=1)
    return date

# Handle delivery_date - Define a function to set the delivery date
def set_delivery_date(date):
    if date is None or len(str(date)) < 8:
        #if delivery_date is empty, null or less than 8 characters >>> set it to now + 1 day
        converted_date = datetime.now() + timedelta(days=1)
        # if today+1 is a weekend, set it to the next working day
        converted_date = get_next_working_day(converted_date)
    else:
        converted_date = pd.to_datetime(date, errors='coerce')
        # if delivery_date is today, set it to now + 1 day
        if converted_date is not pd.NaT and converted_date.date() == datetime.now().date():
            converted_date = datetime.now() + timedelta(days=1)
            # if today+1 is a weekend, set it to the next working day
            converted_date = get_next_working_day(converted_date)

    return converted_date

# -------------------------------------------------------------------------------

# ITEM DELIVERIES TO UPDATE STOCK ON REMOTE SYSTEMS--------------------------------
if export_stock:
    print("Checking receiptLines...")
    # Check if "UpdateInventory" stream will work
    # (there's a 'remoteIdMap' in the attributes of a product to be able to map the receiptlines to the products)
    response = auth._request("GET", url="https://api.optiply.com/v1/products", params={"page[limit]": 1})
    response = response.json()["data"]

    if len(response) > 0:
        response = response[0]["attributes"]
        sync_receiptlines = "remoteIdMap" in response.keys()
    else:
        sync_receiptlines = False

    # Products
    # Getting snapshots to filter only new receiptLines
    snap_receiptLines = get_snaphot("receipt_export", SNAPSHOT_DIR)
    print(f"DEBUG: Getting snapshot for receiptLines")
    if snap_receiptLines is not None and not snap_receiptLines.empty:
        # getting the last sent id
        the_ID = snap_receiptLines["id"].max()
        print(f"DEBUG: Getting receiptLines with id > {the_ID}")
        # Preparing url to filter the receiptLines by the ascending ID
        url = f"https://api.optiply.com/v1/receiptLines?filter[id][gt]={the_ID}&page[limit]=100&filter[createdFromPublicApi]=false&sort=id"
    else:
        # Preparing url for no previous receipt lines ID
        print(f"DEBUG: Getting all receiptLines")
        url = f"https://api.optiply.com/v1/receiptLines?filter[createdFromPublicApi]=false"

    if sync_receiptlines:
        # Fetching the Data
        data = auth.get_data(url=url)
        # Transforming it into a pd.DataFrame
        receiptLines = pd.DataFrame(data)
    else:
        print(
            "DEBUG: No 'attributes.remoteIdMap' was found on products, we're skipping 'UpdateInventory' stream because this is a required field for this stream."
        )
        receiptLines = pd.DataFrame()

    # if the ReceiptLines is not empty do the necessary changes and save the snapshot
    if not receiptLines.empty:
        # Ensure type int in id
        receiptLines["id"] = receiptLines["id"].astype(int)
        # Save snapshot
        print(f"DEBUG: Snapshotting receiptLines")
        snapshot_records(receiptLines[["id"]], "receipt_export", SNAPSHOT_DIR, pk="id")
    else:
        print("LOGGING: [ReceiptLines] No new data was fetched in this run")
        receiptLines = None

    if receiptLines is not None:
        # Exploding receipt lines on 'attributes'
        print("DEBUG: Exploding 'attributes' column")
        receiptLines = gs.explode_json_to_cols(receiptLines, "attributes")

        # Selecting only relevant fields
        if not receiptLines.empty:
            receiptLines = receiptLines[
                [
                    "id",
                    "attributes.occurred",
                    "attributes.resourceId",
                    "attributes.quantity"
                ]
            ]

            receiptLines = receiptLines.rename(
                columns={
                    "id": "receipt_id",
                    "attributes.occurred": "occurred",
                    "attributes.buyOrderLineId": "buyOrderLineId",
                    "attributes.quantity": "quantity"
                }
            )

    # Getting the Product_Id associated with the receitpLine
    if receiptLines is not None:
        # Preparing Auth Headers
        headers = {
            "Content-Type": "application/vnd.api+json",
            "Authorization": f"Bearer {auth.access_token()}",
        }

        data = []

        print("DEBUG: Getting product_id associated with receiptLines")
        for i, row in receiptLines.iterrows():

            url = f"https://api.optiply.com/v1/receiptLines/{row['receipt_id']}/buyOrderLine"

            # Getting the repsonse from the endpoint
            print(f"DEBUG: GET [receiptLines/{row['receipt_id']}/buyOrderLine]")
            response = auth._request("GET", url=url)

            if response.status_code == 200:
                # parsing the repsonse
                resp = response.json()
                receiptLines.loc[i, "productId"] = int(
                    resp["data"]["attributes"]["productId"]
                )
            else:
                raise Exception(response.text)

        # ensuring types
        receiptLines["productId"] = receiptLines["productId"].astype(int)

    # Gettign the data to match the product Id
    if receiptLines is not None:
        # Preparing endpoint
        url = "https://api.optiply.com/v1/products"

        data = auth.get_data(url=url)

        products = pd.DataFrame(data)
        products["id"] = products["id"].astype(int)

        # Exploding the products 'attributes' column
        products = gs.explode_json_to_cols(products, "attributes")

        # selecting only relevant columns
        product_columns = [c for c in products.columns if c in ["id", "attributes.name", "attributes.skuCode", "attributes.updatedAt", "attributes.remoteIdMap"]]
        products = products[product_columns]
        if 'attributes.remoteIdMap' in products.columns:
            products["attributes.remoteIdMap"] = (
                products["attributes.remoteIdMap"]
                .astype(str)
                .str.extract("\[(.*?)\]", expand=False)
            )

        # Merginng receipt lines with product information to build the payload
        if not receiptLines.empty:
            products = products.rename(
                columns={
                    "id": "productId"
                }
            )
            # Merginng receipt lines with product information to build the payload
            if not receiptLines.empty:
                receiptLines = receiptLines.merge(
                    products,
                    on="productId",
                    how="left"
                )

    if receiptLines is not None:
        # Building the payload
        data = []
        if export_stock and not export_deliveries:
            for i, row in receiptLines.iterrows():
                data += [
                    {
                        "product_name": row["attributes.name"],
                        "variant_id": row["attributes.remoteIdMap"],
                        "sku": row["attributes.skuCode"],
                        "quantity": row["attributes.quantity"],
                        "operation": "add",
                    }
                ]

            # Saving the payload as singer format
            payload = pd.DataFrame(data)

            # payload.to_csv(f"{OUTPUT_DIR}/UpdateInventory.csv",index=False)
            gs.to_singer(payload, "UpdateInventory", OUTPUT_DIR)

        elif export_deliveries and not export_stock:
            for i, row in receiptLines.iterrows():
                data += [
                    {
                        "id": row["receipt_id"],
                        "occurred": row["occurred"],
                        "buyOrderLineId": row["buyOrderLineId"],
                        "product_remoteId": row["attributes.remoteIdMap"],
                        "product_sku": row["attributes.sku"],
                        "quantity": row["attributes.quantity"]
                    }
                ]

            # Saving the payload as singer format
            receiptLines = pd.DataFrame(data)

        # Keeping only necessary columns
            receiptLines = receiptLines[
                [
                    "id",
                    "occurred",
                    "buyOrderLineId",
                    "product_remoteId",
                    "product_sku",
                    "quantity"
                ]
            ]

            print("QUERY - sending data to table...")
            gs.to_singer(receiptLines, "ReceiptLines", OUTPUT_DIR)

else:
    print("Skipping itemDeliveries, not needed for this Tenant!")

# BUYORDERS ---------------------------------------------------------------------
## Getting BuyOrders from Optiply
        
if export_buy_orders:
    print("Checking buyOrders...")
    # Getting snapshots to filter only new BuyOrders
    buy_orders_snap = get_snaphot("export_optiply_buy_orders", SNAPSHOT_DIR)

    if buy_orders_snap is not None and not buy_orders_snap.empty:
        # getting the last updated_at value
        last_check = (pd.to_datetime(buy_orders_snap["updated_at"]).max().strftime("%Y-%m-%dT%H:%M:%SZ"))
        # Preparing url to filter the BuyOrders since the last updated_at registered
        url = f"https://api.optiply.com/v1/buyOrders?filter[completed]=null&page[limit]=100&filter[createdFromPublicApi]=false&filter[updatedAt][gt]={last_check}"
    else:
        # Preparing url for no previous receipt lines ID
        url = f"https://api.optiply.com/v1/buyOrders?filter[completed]=null&page[limit]=100&filter[createdFromPublicApi]=false"

    # getting the data
    data = auth.get_data(url)
    # print data
    print(f"RESPONSE buyOrders: {data}")

    # creating the DataFrame
    buyOrders = pd.DataFrame(data)

    # if the BuyOrders is not empty do the necessary changes and save the snapshot
    if not buyOrders.empty:

        # Ensure type int in id
        buyOrders["id"] = buyOrders["id"].astype(int)

        # Explode necessary columns
        buyOrders = gs.explode_json_to_cols(buyOrders, "attributes")
        buyOrders = gs.explode_json_to_cols(buyOrders, "relationships")
        buyOrders = gs.explode_json_to_cols(buyOrders, "relationships.buyOrderLines")
        buyOrders = gs.explode_json_to_cols(buyOrders, "relationships.buyOrderLines.links")

        filter_cols = [
            "id",
            "attributes.placed",
            "attributes.updatedAt",
            "attributes.remoteIdMap",
            "attributes.supplierId",  # Will merge with suppliers data
            "attributes.remoteDataSyncedToDate",
            "attributes.expectedDeliveryDate",
            "relationships.buyOrderLines.links.related",  # Necessary to get the order lines
        ]

        # Selecting only relevant columns
        filter_cols = [col for col in filter_cols if col in buyOrders.columns]
        buyOrders = buyOrders[filter_cols]

        buyOrders = buyOrders.rename(
            columns={
                "attributes.updatedAt": "updated_at",
                "attributes.placed": "placed",
                "attributes.supplierId": "supplierId",
                "attributes.remoteIdMap": "remoteId",
                "attributes.expectedDeliveryDate": "delivery_date",
            }
        )

        if "attributes.remoteDataSyncedToDate" in buyOrders.columns:
            buyOrders = buyOrders.rename(
            columns={
                "attributes.remoteDataSyncedToDate": "syncedDate"
            }
        )

        if "remoteId" in buyOrders.columns:
            buyOrders["remoteId"].fillna({})
            buyOrders["remoteId"] = buyOrders["remoteId"].apply(extract_remoteId)

            # Keep only the ones that have no remoteId, those are the only ones created in Optiply
            buyOrders = buyOrders[buyOrders["remoteId"].str.len() == 0]

        # Save snapshot
        print(f"SNAPSHOTING buyOrders: {buyOrders}")
        snapshot_records(
            buyOrders[["id", "supplierId","updated_at"]],
            "export_optiply_buy_orders",
            SNAPSHOT_DIR,
            pk="id",
        )
    else:
        print("LOGGING: [BuyOrders] No new data was fetched in this run")
        buyOrders = None

    # Getting suppliers to relate supplierId with deliveryTime in BuyOrderLines
    # and then save them to the snapshot for it to be used later.
    suppliers_snap = get_snaphot("export_optiply_suppliers", SNAPSHOT_DIR)

    if suppliers_snap is not None and not suppliers_snap.empty:
        last_check = (
            pd.to_datetime(suppliers_snap["updated_at"])
            .max()
            .strftime("%Y-%m-%dT%H:%M:%SZ")
        )
        url = f"https://api.optiply.com/v1/suppliers?page[limit]=100&filter[updatedAt][gt]={last_check}"
    else:
        url = "https://api.optiply.com/v1/suppliers"

    # Getting suppliers from Optiply using the datetime filter
    data = auth.get_data(url)
    suppliers = pd.DataFrame(data)

    # If the output is not empty, snapshot it.
    if not suppliers.empty:
        # Explode the attributes to get the updatedAt and the deliveryTime
        suppliers = gs.explode_json_to_cols(suppliers, "attributes")
        filter_cols =  [
            "id",
            "attributes.updatedAt",
            "attributes.name",
            "attributes.remoteIdMap"
        ]
        suppliers_cols = [col for col in filter_cols if col in suppliers.columns]
        suppliers = suppliers[suppliers_cols]

        # Rename the columns
        suppliers = suppliers.rename(
            columns={
                "attributes.updatedAt": "updated_at",
                "attributes.name": "supplier_name",
            }
        )
        #check if column exists for exact
        if "attributes.remoteIdMap" in suppliers.columns:
            suppliers = suppliers.rename(
            columns={
                "attributes.remoteIdMap": "supplier_remoteId",
            }
        )
        if "supplier_remoteId" in suppliers.columns:
            suppliers["supplier_remoteId"].fillna({})
            suppliers["supplier_remoteId"] = suppliers["supplier_remoteId"].apply(extract_remoteId)
        # Snapshot it
        snapshot_records(suppliers, "export_optiply_suppliers", SNAPSHOT_DIR, pk="id")

    # Delete products variable
    del suppliers, data, suppliers_snap

    # Getting suppliers information into buyOrders
    if buyOrders is not None and not buyOrders.empty:
        #get import buyOrders snapshot to get the warehouse uuid
        import_buyOrders_snap = get_snaphot("buy_orders", SNAPSHOT_DIR)

        # Keeping necessary columns
        suppliers_snap = get_snaphot("export_optiply_suppliers", SNAPSHOT_DIR)
        #suppliers_monta = get_snaphot("suppliers_monta", SNAPSHOT_DIR)
        suppliers_monta = get_snaphot("suppliers_monta", SNAPSHOT_DIR, converters ={"Code": str})

        # Ensuring type for merge and other operations.
        suppliers_snap["id"] = suppliers_snap["id"].astype("int64")

        # merging
        buyOrders = buyOrders.merge(
            suppliers_snap,
            how="left",
            left_on="supplierId",
            right_on="id",
            suffixes=["", "_supplier"],
        )
        # In case second flavor is true, merge with suppliers_monta
        if second_flavor:
            # keep only buyOrders from the suppliers existent in Import supplier.snapshot
            if multi_shop:
                buyOrders = buyOrders.merge(
                    suppliers_monta,
                    how="inner",
                    left_on="supplierId",
                    right_on="supplier_id"
                )
            else:
                buyOrders = buyOrders.merge(
                    suppliers_monta,
                    how="left",
                    left_on="supplierId",
                    right_on="supplier_id"
                )

        buyOrders["placed"] = pd.to_datetime(buyOrders["placed"])
        #buyOrders["delivery_date"] = pd.to_datetime(buyOrders["delivery_date"])
        # check if delivery_date is empty, null or less than 8 characters. If so, set it to now + 1 day
        buyOrders["delivery_date"] = buyOrders["delivery_date"].apply(set_delivery_date)

        if import_buyOrders_snap is not None and not import_buyOrders_snap.empty and "Warehouse" in import_buyOrders_snap.columns:
            buyOrders = buyOrders.merge(
                import_buyOrders_snap,
                how="left",
                left_on="id",
                right_on="optiply_id"
            )

        # check if buyOrders has content
        if buyOrders is not None and len(buyOrders) == 0:
            buyOrders = None

    # Getting products to relate productId with sku in BuyOrderLines
    # and then save them to the snapshot for it to be used later.
    products_snap = get_snaphot("export_optiply_products", SNAPSHOT_DIR)

    if products_snap is not None and not products_snap.empty:
        last_check = (pd.to_datetime(products_snap["updated_at"]).max().strftime("%Y-%m-%dT%H:%M:%SZ"))
        url = f"https://api.optiply.com/v1/products?page[limit]=100&filter[updatedAt][gt]={last_check}"
    else:
        url = "https://api.optiply.com/v1/products"

    # Getting products from Optiply using the datetime filter
    data = auth.get_data(url)
    products = pd.DataFrame(data)

    # If the output is not empty, snapshot it.
    if not products.empty:
        # Explode the attributes to get the updatedAt and the skuCode
        products = gs.explode_json_to_cols(products, "attributes")
        product_columns = [c for c in products.columns if c in ["id", "attributes.skuCode", "attributes.updatedAt", "attributes.remoteIdMap"]]
        products = products[product_columns]

        # Rename the columns
        products = products.rename(
            columns={
                "attributes.skuCode": "sku",
                "attributes.updatedAt": "updated_at",
                "attributes.remoteIdMap": "product_remoteId",
            }
        )

        if "product_remoteId" in products.columns:
            products["product_remoteId"].fillna({})
            products["product_remoteId"] = products["product_remoteId"].apply(extract_remoteId)

        # Snapshot it
        snapshot_records(products, "export_optiply_products", SNAPSHOT_DIR, pk="id")

    # Delete products variable
    del products, data, products_snap

    # Placing product information in the buyOrderLines DataFrame
    # Get products snapshot
    products_snap = get_snaphot("export_optiply_products", SNAPSHOT_DIR)
    supplier_products_snap = get_snaphot("supplier_products", SNAPSHOT_DIR)
    # Getting BuyOrderLines
    if buyOrders is not None and not buyOrders.empty:

        # Getting the buyOrderLines for each buyOrder
        for _, bo_row in buyOrders.iterrows():
            order_supplier_products = None
            # Generates a dataframe with products from the order supplier
            if supplier_products_snap is not None and "lot_size" in supplier_products_snap.columns:
                order_supplier_products = supplier_products_snap[
                    supplier_products_snap["supplier_optiply_id"] == bo_row["supplierId"]][["lot_size", "ID_product"]]
            # Getting data for suppliers
            data = auth.get_data(bo_row["relationships.buyOrderLines.links.related"])
            bo_lines = pd.DataFrame(data)

            if not bo_lines.empty:
                bo_lines = gs.explode_json_to_cols(bo_lines, "attributes")

                # Selecting only relevant columns
                filter_cols = [
                    "id",
                    "attributes.quantity",
                    "attributes.productId",
                    "attributes.remoteIdMap",
                ]

                filter_cols = [col for col in filter_cols if col in bo_lines.columns]
                bo_lines = bo_lines[filter_cols]
                bo_lines = bo_lines.rename(
                    columns={
                        "id": "line_id",
                        "attributes.quantity": "quantity",
                        "attributes.remoteIdMap": "remoteId",
                    }
                )

                if "remoteId" in bo_lines.columns:
                    bo_lines["remoteId"].fillna({})
                    bo_lines["remoteId"] = bo_lines["remoteId"].apply(extract_remoteId)

                # Merge with products table
                bo_lines = bo_lines.merge(
                    products_snap,
                    how="left",
                    left_on="attributes.productId",
                    right_on="id"
                )
                if order_supplier_products is not None:
                    if "ID_product" in order_supplier_products.columns:
                        # Merge with Supplier Products table
                        bo_lines = bo_lines.merge(
                            order_supplier_products,
                            how="left",
                            left_on="product_remoteId",
                            right_on="ID_product",
                        )

                # Filling up products that were not in the snapshots
                bo_lines = fill_products(bo_lines)

                # Filtering out deleted products
                bo_lines = bo_lines[~bo_lines["sku"].isna()]

                # EXACT - If useLOT=false, set lot_size=1 becase final quantity=quantity/lot_size
                if use_lot is False:
                    bo_lines["lot_size"] = 1

                # sort rows by sku ASCENDING
                bo_lines = bo_lines.sort_values(by="sku")

                # just keep the quantity and sku
                if query_based:
                    # rename product_remoteId to product_id
                    bo_lines = bo_lines.rename(columns={"sku": "product_sku"})
                    filter_cols = ["line_id", "product_remoteId", "product_sku", "quantity"]

                else:
                    filter_cols = ["sku", "line_id", "remoteId", "product_remoteId", "quantity", "lot_size"]

                filter_cols = [col for col in filter_cols if col in bo_lines.columns]
                bo_lines = bo_lines[filter_cols]
                # bo_lines = bo_lines.dropna('sku')

                buyOrders.loc[_, "lines"] = bo_lines.to_json(orient="records")

        buyOrders = buyOrders.drop(columns="relationships.buyOrderLines.links.related")

    if buyOrders is not None and not buyOrders.empty and second_flavor is False:
        if query_based is False:
            # Keeping only necessary columns
            filter_cols = [
                    "id",
                    "placed",
                    "delivery_date",
                    "lines",
                    "supplierId",
                    "remoteId",
                    "supplier_name",
                    "Warehouse",
                    "supplier_remoteId",
                    "syncedDate"
                ]
            filter_cols = [col for col in filter_cols if col in buyOrders.columns]
            buyOrders = buyOrders[filter_cols]

            if "id" in filter_cols:
                buyOrders["externalid"] = buyOrders["id"]

            # Transforming the information into unified schema. 
            buyOrders = buyOrders.rename(
                columns={
                    "id": "id",
                    "supplierId": "customer_id",
                    "placed": "transaction_date",
                    "delivery_date": "created_at",
                    "lines": "line_items",
                }
            )
            #add column externalId with optiply_ids
            buyOrders["externalid"] = buyOrders["id"]

            #if target is logic4 then add remarks column that is equal to "OP-" + id
            if target == "logic4":
                buyOrders["remarks"] = "OP-" + buyOrders["id"].astype(str)

        # -----------------BEGIN - QUERY BASED TARGETS-----------------
        else:
            # Keeping only necessary columns
            filter_cols = [
                    "id",
                    "placed",
                    "delivery_date",
                    "lines",
                    "supplier_remoteId",
                    "supplier_name",
                    #"Warehouse",
                    "syncedDate"
                ]
            filter_cols = [col for col in filter_cols if col in buyOrders.columns]
            buyOrders = buyOrders[filter_cols]

            buyOrders = buyOrders.rename(
                columns={
                    "lines": "line_items",
                }
            )

        """ COMMENTED because for now we prefer to have them failed in the target if this happens
        # keep only the buyOrders that have have supplier_remoteId and supplier_remoteId is not empty nor nan nor None nor null
        buyOrders = buyOrders[~buyOrders["supplier_remoteId"].isna()]
        buyOrders = buyOrders[~buyOrders["supplier_remoteId"].isnull()]
        buyOrders = buyOrders[~buyOrders["supplier_remoteId"].eq("None")]
        buyOrders = buyOrders[~buyOrders["supplier_remoteId"].eq("null")]
        buyOrders = buyOrders[~buyOrders["supplier_remoteId"].eq("")]
        buyOrders = buyOrders[~buyOrders["supplier_remoteId"].eq("nan")]
        """

        # Creating the singer file
        print("QUERY - Creating singer file...")
        gs.to_singer(buyOrders, "BuyOrders", OUTPUT_DIR)

    if buyOrders is not None and not buyOrders.empty and second_flavor is True:
        # Keeping only necessary columns
        buyOrders = buyOrders[["id", "placed", "delivery_date", "lines", "Code"]]

        # Transforming the information into unified schema.
        buyOrders = buyOrders.rename(
            columns={
                "id": "id",
                "Code": "customer_id",
                "placed": "transaction_date",
                "delivery_date": "created_at",
                "lines": "line_items",
            }
        )
        # Creating the singer file
        print("QUERY - Creating singer file...")
        gs.to_singer(buyOrders, "BuyOrders", OUTPUT_DIR)

else:
    print("Skipping buyOrders, not needed for this Tenant!")