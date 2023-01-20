import gluestick as gs
import pandas as pd
import numpy as np

import os
import json
import datetime

from ast import literal_eval

from utils.auth import OptiplyAuthenticator
from utils.tools import (
    snapshot_records,
    get_snapshot,
    delete_from_snapshot,
)

# standard directory for hotglue
ROOT_DIR = os.environ.get("ROOT_DIR", ".")
INPUT_DIR = f"{ROOT_DIR}/sync-output"
OUTPUT_DIR = f"{ROOT_DIR}/etl-output"
SNAPSHOT_DIR = f"{ROOT_DIR}/snapshots"

# Read input data
input_data = gs.read_csv_folder(INPUT_DIR)

# Read Webhook Output to handle deletions

state_path = "./state.json"

products_snapshot = get_snapshot("products", SNAPSHOT_DIR)

if os.path.exists(state_path):
    with open(state_path) as f:
        state_json = json.load(f)  # default as False (only get the)

    # Checking empty state and Webhooks
    # State empty -> None
    if state_json == {}:
        state_json = None

    # State with more than one key -> None (This means that the webhook is handling a creation/update/restore)
    # We need to handle this and set the state to None if there's data in sync-output
    if state_json is not None:

        # len(state_json.keys()) > 2 catches any creation/update but we need to filter the restore
        # of a trashed product that gives the same state as a creation but in with no data for update
        # in sync-output

        if state_json is not None and len(state_json.keys()) > 2:
            state_json = {"id": state_json.get("id"), "restore": True}

else:
    state_json = None

# Get tenant config
config_path = f"{SNAPSHOT_DIR}/tenant-config.json"

if os.path.exists(config_path):
    with open(config_path) as f:
        config = json.load(f)
else:
    raise Exception("No 'tenant-config.json' provided.")

api_creds = config["apiCredentials"]

auth = OptiplyAuthenticator(api_creds, config_path, OUTPUT_DIR)

# Get config
config_path = f"./config.json"

#commenting this out, pending to confirm if Optiply wants this

# if os.path.exists(config_path):
#     with open(config_path) as f:
#         configjs = json.load(f)
#     pullAllOrders = configjs.get(
#         "pullAllOrders", False
#     )  # Only completed orders? No as default
#     pull_suppliers = configjs.get(
#         "pull_suppliers", False
#     )  # Pull suppliers and supplier_products? No as default
#     half_stock = configjs.get(
#         "half_stock", False
#     )  # Divide the stock by 2? No as default
# else:
#     pullAllOrders = False
#     pull_suppliers = True
#     half_stock = True

# Importing products information

products = input_data.get("products")
vendors = None
if products is not None:
    # Keeping only relevant columns
    products = products[["modified", "name", "id", "suppliers", "sku", "price_store", "amount_available", "ean"]]

    # Getting only existing vendors
    vendors = products[~products["suppliers"].isna()][["name"]]

    # Exploding nested rows
    products = products[
        [
            "modified",
            "name",
            "id",
            "suppliers",
            "sku",
            "price_store",
            "amount_available",
            "ean"
        ]
    ]
    products = products.rename(
        columns={
            "name": "name",
            "sku": "skuCode",
            "price_store": "price",
            "id": "articleCode",
            "amount_available": "stockLevel",
            "ean": "eanCode",
            "modified":"updated_at"
        }
    )
    products = products[
        [
            "name",
            "skuCode",
            "price",
            "articleCode",
            "stockLevel",
            "eanCode",
            "updated_at",
        ]
    ]


products_snapshot = get_snapshot("products", SNAPSHOT_DIR)
if products_snapshot is not None:
    products_snapshot["articleCode"] = products_snapshot["articleCode"].astype(str)

if products_snapshot is not None and products is not None:

    # mask to filter in/out the products present on the snapshot
    products["articleCode"] = products["articleCode"].astype(str)
    mask = products["articleCode"].isin(list(products_snapshot["articleCode"]))

    # Applying the Mask
    new_products = products[~mask]
    update_products = products[mask]

    del mask

    # If there are updatable products check the date modified
    # and filter it by it
    if not update_products.empty:
        products_snapshot["updated_at_old"] = pd.to_datetime(
            products_snapshot["updated_at"], utc=True
        )
        update_products["updated_at"] = pd.to_datetime(
            update_products["updated_at"], utc=True
        )

        update_products = update_products.merge(
            products_snapshot[["id", "updated_at_old", "optiply_id"]],
            how="left",
            on="articleCode",
        )
    else:
        # If no updateble products are given, then this should be none
        update_products = None
else:
    new_products = products
    update_products = None


## If the state id is in the new_products table, then discart it!

if (
    state_json is not None
    and new_products is not None
    and new_products["articleCode"].isin([state_json.get("articleCode")]).sum() > 0
):
    state_json = None

if new_products is not None:
    # Preparing the URL

    new_products_ = new_products.copy()
    new_products_ = new_products_.reset_index()
    url = f"https://api.optiply.com/v1/products?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    new_products_["optiply_id"] = None
    # Iterating produtcs
    try:
        for i, row in new_products_.iterrows():

            # preparing payload for products
            payload = json.dumps(
                {
                    "data": {
                        "type": "products",
                        "attributes": {
                            "price": row["price"],
                            "name": row["name"],
                            "skuCode": row["skuCode"],
                            "stockLevel": int(row["stockLevel"]),
                            "articleCode": row["articleCode"],
                            "eanCode": row["eanCode"],
                            "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                "%Y-%m-%dT%H:%M:%SZ"
                            ),
                        },
                    }
                }
            )

            # Request to create the product
            response = auth._request("POST", url=url, data=payload)

            # Keeping the data for the new products
            new_products_.loc[i, "optiply_id"] = str(response.json()["data"]["articleCode"])
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out products without 'optiply_id' (Non posted records)
        new_products_ = new_products_[~new_products_["optiply_id"].isna()]
        snapshot_records(new_products_, "products", SNAPSHOT_DIR, pk="remoteID")
        del new_products_
        products = get_snapshot("products", SNAPSHOT_DIR)

if update_products is not None:

    update_products = update_products[~update_products["optiply_id"].isna()]

    # Iterating produtcs
    for i, row in update_products.iterrows():

        # Preparing the URL
        url = f"https://api.optiply.com/v1/products/{int(row['optiply_id'])}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

        # preparing payload
        payload = json.dumps(
            {
                "data": {
                    "type": "products",
                    "attributes": {
                        "price": row["price"],
                        "name": row["name"],
                        "skuCode": row["skuCode"],
                        "stockLevel": int(row["stockLevel"]),
                        "articleCode": row["articleCode"],
                        "eanCode": row["eanCode"],
                        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                            "%Y-%m-%dT%H:%M:%SZ"
                        ),
                    },
                }
            }
        )

        # Send the updated product
        response = auth._request("PATCH", url=url, data=payload)

    # Appending product information on optiply_products table
    snapshot_records(update_products, "products", SNAPSHOT_DIR, pk="aricleCode")

    products = get_snapshot("products", SNAPSHOT_DIR)

products_snapshot = get_snapshot("products", SNAPSHOT_DIR)

# Importing orders information
orders = input_data.get("orders")


if orders is not None:

    orders = orders[
        [
            "created",
            "modified",
            "id",
            "cancelled",
        ]
    ]

    orders = orders.rename(
        columns={
            "id": "id",
            "modified":"updated_at",
            "created": "created_at"
        }
    )

    orders = orders[
        [
            "id",
            "updated_at",
            "created_at",
            "cancelled"
        ]
    ]


    # Handling Order Status
    cancelled_mask = ~orders["cancelled_at"].isna()

    orders = orders.fillna("")

# separating the orders in Update / Create

update_orders = None

snapshoted_orders = get_snapshot("orders", SNAPSHOT_DIR)

if snapshoted_orders is not None and orders is not None:
    snapshoted_orders["updated_at_old"] = pd.DataFrame(snapshoted_orders["updated_at"])

    # mask to filter in/out the orders present on the snapshot
    mask = orders["id"].isin(list(snapshoted_orders["id"]))

    # Applying the Mask
    new_orders = orders[~mask]
    update_orders = orders[mask]

    if not update_orders.empty:

        # merging with snapshotted orders
        update_orders = update_orders.merge(
            snapshoted_orders[["id", "updated_at_old"]], how="left", on="id"
        )

        # comparing date last modified
        update_orders = update_orders[
            update_orders["updated_at_old"] < update_orders["updated_at"]
        ]

        # merging the products with the new information
        update_orders = update_orders.merge(
            snapshoted_orders[["id", "optiply_id"]], how="left", on="id"
        )
    else:
        update_orders = None

else:
    new_orders = orders

if (
    state_json is not None
    and new_orders is not None
    and new_orders["id"].isin([state_json.get("id")]).sum() > 0
):
    state_json = None

if new_orders is not None:

    # Get only completed as default (pullAllOrders == True)
    new_orders = new_orders[new_orders["status"] != "cancelled"]

    new_orders = new_orders.reset_index()

    new_orders["optiply_id"] = None

    url = f"https://api.optiply.com/v1/sellOrders?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"
    try:
        for i, row in new_orders.iterrows():

            payload = json.dumps(
                {
                    "data": {
                        "type": "sellOrders",
                        "attributes": {
                            "id": row["id"],
                            "created_at": row["created_at"],
                            "cancelled": row["cancelled"],
                            "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                "%Y-%m-%dT%H:%M:%SZ"
                            ),
                        },
                    }
                }
            )
            response = auth._request("POST", url=url, data=payload)

            # Update the snapshot
            new_orders.loc[i, "optiply_id"] = str(response.json()["data"]["id"])
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        new_orders = new_orders[~new_orders["optiply_id"].isna()]
        # Snapshotting orders
        orders = snapshot_records(new_orders, "orders", SNAPSHOT_DIR, pk="id")

if update_orders is not None:
    # Get only completed as default (pullAllOrders == True)
    update_orders = update_orders[update_orders["status"] != "cancelled"]
    update_orders = update_orders[~update_orders["optiply_id"].isna()]

    update_orders = update_orders.reset_index()

    for i, row in update_orders.iterrows():
        url = f"https://api.optiply.com/v1/sellOrders/{int(row['optiply_id'])}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

# Snapshotting orders
orders = snapshot_records(update_orders, "orders", SNAPSHOT_DIR, pk="id")

if update_orders is not None:

    update_orders = update_orders[update_orders["status"] == "cancelled"]
    update_orders = update_orders[~update_orders["optiply_id"].isna()]

    for i, row in update_orders.iterrows():
        url = f"https://api.optiply.com/v1/sellOrders/{int(row['optiply_id'])}?accountId={api_creds['account_id']}"
        # Send the cancelled order to API
        response = auth._request("DELETE", url=url)

orders_snapshot = get_snapshot("orders", SNAPSHOT_DIR)

if state_json is not None and orders_snapshot is not None:

    orders_snapshot = orders_snapshot[~orders_snapshot["id"].isna()]
    orders_snapshot["id"] = orders_snapshot["id"].astype("int64")
    orders_snapshot = orders_snapshot[~orders_snapshot["optiply_id"].isna()]

    # Gets the deleted order if from the state
    order_id = state_json.get("id")

    # list the delted orders
    delete_orders = orders_snapshot[orders_snapshot["id"].isin([order_id])]

    # removing new orders from the deletion
    if new_orders is not None:
        delete_orders = delete_orders[~delete_orders["id"].isin(list(new_orders["id"]))]

    if not delete_orders.empty:
        for i, row in delete_orders.iterrows():
            # Preparing the URL
            url = f"https://api.optiply.com/v1/sellOrders/{int(row['optiply_id'])}?accountId={api_creds['account_id']}"
            # Send the deleted order to API
            response = auth._request("DELETE", url=url)

        # If the id was matched in the products table, then the state will be None, so
        # it does not tries to delete an order with the same id
        # Not the best way to handle this.
        # If the Id exists for both we're assuming that the product should always be deleted.
        state_json = None


receipt_lines = input_data.get("receipt_lines")
if receipt_lines is not None:
    # Keeping only relevant columns
    receipt_lines = receipt_lines[["created", "purchase_order_id"]]

    receipt_lines = receipt_lines.rename(
        columns={
            "created": "occurred",
            "purchase_order_id": "buyOrderLineId",
        }
    )
    receipt_lines = receipt_lines[
        [
            "occurred",
            "buyOrderLineId",
        ]
    ]


receipt_lines_snapshot = get_snapshot("receipt_lines", SNAPSHOT_DIR)
if receipt_lines_snapshot is not None:
    receipt_lines_snapshot["buyOrderLineId"] = receipt_lines_snapshot["buyOrderLineId"].astype(str)

if receipt_lines_snapshot is not None and receipt_lines is not None:

    # mask to filter in/out the products present on the snapshot
    receipt_lines["buyOrderLineId"] = receipt_lines["buyOrderLineId"].astype(str)
    mask = receipt_lines["buyOrderLineId"].isin(list(receipt_lines_snapshot["buyOrderLineId"]))

    # Applying the Mask
    new_receipt_lines = receipt_lines[~mask]
    update_receipt_lines = receipt_lines[mask]

    del mask

    # If there are updatable products check the date modified
    # and filter it by it
    if not update_receipt_lines.empty:
        receipt_lines_snapshot["updated_at_old"] = pd.to_datetime(
            receipt_lines_snapshot["updated_at"], utc=True
        )
        update_receipt_lines["updated_at"] = pd.to_datetime(
            update_receipt_lines["updated_at"], utc=True
        )

        update_receipt_lines = update_receipt_lines.merge(
            receipt_lines_snapshot[["id", "updated_at_old", "optiply_id"]],
            how="left",
            on="buyOrderLineId",
        )
    else:
        # If no updateble products are given, then this should be none
        update_receipt_lines = None
else:
    new_receipt_lines = products
    update_receipt_lines = None


## If the state id is in the new_products table, then discart it!

if (
    state_json is not None
    and new_receipt_lines is not None
    and new_receipt_lines["buyOrderLineId"].isin([state_json.get("buyOrderLineId")]).sum() > 0
):
    state_json = None

if new_receipt_lines is not None:
    # Preparing the URL

    new_receipt_lines_ = new_receipt_lines.copy()
    new_receipt_lines_ = new_receipt_lines_.reset_index()
    url = f"https://api.optiply.com/v1/products?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    new_receipt_lines_["optiply_id"] = None
    # Iterating produtcs
    try:
        for i, row in new_receipt_lines_.iterrows():

            # preparing payload for products
            payload = json.dumps(
                {
                    "data": {
                        "type": "receiptLines",
                        "attributes": {
                            "occurred": row["occurred"],
                            "buyOrderLineId": row["buyOrderLineId"]
                        },
                    }
                }
            )

            # Request to create the product
            response = auth._request("POST", url=url, data=payload)

            # Keeping the data for the new products
            new_receipt_lines_.loc[i, "optiply_id"] = str(response.json()["data"]["buyOrderLineId"])
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out products without 'optiply_id' (Non posted records)
        new_receipt_lines_ = new_receipt_lines_[~new_receipt_lines_["optiply_id"].isna()]
        snapshot_records(new_receipt_lines_, "products", SNAPSHOT_DIR, pk="buyOrderLineId")
        del new_receipt_lines_
        receipt_lines = get_snapshot("receipt_lines", SNAPSHOT_DIR)

if update_receipt_lines is not None:

    update_receipt_lines = update_receipt_lines[~update_receipt_lines["optiply_id"].isna()]

    # Iterating produtcs
    for i, row in update_receipt_lines.iterrows():

        # Preparing the URL
        url = f"https://api.optiply.com/v1/products/{int(row['optiply_id'])}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

        # preparing payload
        payload = json.dumps(
            {
                "data": {
                    "type": "receiptLines",
                        "attributes": {
                            "occurred": row["occurred"],
                            "buyOrderLineId": row["buyOrderLineId"]
                        },
                }
            }
        )

        # Send the updated product
        response = auth._request("PATCH", url=url, data=payload)

    # Appending product information on optiply_products table
    snapshot_records(receipt_lines, "products", SNAPSHOT_DIR, pk="buyOrderLineId")

    receipt_lines = get_snapshot("receipt_lines", SNAPSHOT_DIR)

receipt_lines_snapshot = get_snapshot("receipt_lines", SNAPSHOT_DIR)


receipt_lines_snapshot = get_snapshot("receipt_lines", SNAPSHOT_DIR)
if receipt_lines_snapshot is not None:
    receipt_lines_snapshot["buyOrderLineId"] = receipt_lines_snapshot["buyOrderLineId"].astype(str)

if receipt_lines_snapshot is not None and receipt_lines is not None:

    # mask to filter in/out the products present on the snapshot
    receipt_lines["buyOrderLineId"] = receipt_lines["buyOrderLineId"].astype(str)
    mask = receipt_lines["buyOrderLineId"].isin(list(receipt_lines_snapshot["buyOrderLineId"]))

    # Applying the Mask
    new_receipt_lines = receipt_lines[~mask]
    update_receipt_lines = receipt_lines[mask]

    del mask

    # If there are updatable products check the date modified
    # and filter it by it
    if not update_receipt_lines.empty:
        receipt_lines_snapshot["updated_at_old"] = pd.to_datetime(
            receipt_lines_snapshot["updated_at"], utc=True
        )
        update_receipt_lines["updated_at"] = pd.to_datetime(
            update_receipt_lines["updated_at"], utc=True
        )

        update_receipt_lines = update_receipt_lines.merge(
            receipt_lines_snapshot[["id", "updated_at_old", "optiply_id"]],
            how="left",
            on="buyOrderLineId",
        )
    else:
        # If no updateble products are given, then this should be none
        update_receipt_lines = None
else:
    new_receipt_lines = products
    update_receipt_lines = None


## If the state id is in the new_products table, then discart it!

if (
    state_json is not None
    and new_receipt_lines is not None
    and new_receipt_lines["buyOrderLineId"].isin([state_json.get("buyOrderLineId")]).sum() > 0
):
    state_json = None

if new_receipt_lines is not None:
    # Preparing the URL

    new_receipt_lines_ = new_receipt_lines.copy()
    new_receipt_lines_ = new_receipt_lines_.reset_index()
    url = f"https://api.optiply.com/v1/products?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    new_receipt_lines_["optiply_id"] = None
    # Iterating produtcs
    try:
        for i, row in new_receipt_lines_.iterrows():

            # preparing payload for products
            payload = json.dumps(
                {
                    "data": {
                        "type": "receiptLines",
                        "attributes": {
                            "occurred": row["occurred"],
                            "buyOrderLineId": row["buyOrderLineId"]
                        },
                    }
                }
            )

            # Request to create the product
            response = auth._request("POST", url=url, data=payload)

            # Keeping the data for the new products
            new_receipt_lines_.loc[i, "optiply_id"] = str(response.json()["data"]["buyOrderLineId"])
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out products without 'optiply_id' (Non posted records)
        new_receipt_lines_ = new_receipt_lines_[~new_receipt_lines_["optiply_id"].isna()]
        snapshot_records(new_receipt_lines_, "products", SNAPSHOT_DIR, pk="buyOrderLineId")
        del new_receipt_lines_
        receipt_lines = get_snapshot("receipt_lines", SNAPSHOT_DIR)

if update_receipt_lines is not None:

    update_receipt_lines = update_receipt_lines[~update_receipt_lines["optiply_id"].isna()]

    # Iterating produtcs
    for i, row in update_receipt_lines.iterrows():

        # Preparing the URL
        url = f"https://api.optiply.com/v1/products/{int(row['optiply_id'])}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

        # preparing payload
        payload = json.dumps(
            {
                "data": {
                    "type": "receiptLines",
                        "attributes": {
                            "occurred": row["occurred"],
                            "buyOrderLineId": row["buyOrderLineId"]
                        },
                }
            }
        )

        # Send the updated product
        response = auth._request("PATCH", url=url, data=payload)

    # Appending product information on optiply_products table
    snapshot_records(receipt_lines, "products", SNAPSHOT_DIR, pk="buyOrderLineId")

    receipt_lines = get_snapshot("receipt_lines", SNAPSHOT_DIR)

receipt_lines_snapshot = get_snapshot("receipt_lines", SNAPSHOT_DIR)


product_master_cartons = input_data.get("product_master_carton")
if product_master_cartons is not None:
    # Keeping only relevant columns
    product_master_cartons = product_master_cartons[["id", "ean", "amount", "product_id", "creator_user_id"]]

    product_master_cartons = product_master_carton.rename(
        columns={
            "id": "articleCode",
            "ean": "eanCode",
            "amount": "lotSize",
            "product_id": "productId",
            "creator_user_id": "supplierId",
        }
    )
    product_master_cartons = product_master_carton[
        [
            "articleCode",
            "eanCode",
            "lotSize",
            "productId",
            "supplierId"
        ]
    ]


product_master_cartons_snapshot = get_snapshot("product_master_cartons", SNAPSHOT_DIR)
if product_master_cartons_snapshot is not None:
    product_master_cartons_snapshot["articleCode"] = product_master_cartons_snapshot["articleCode"].astype(str)

if product_master_cartons_snapshot is not None and product_master_cartons is not None:

    # mask to filter in/out the products present on the snapshot
    product_master_cartons["articleCode"] = product_master_cartons["articleCode"].astype(str)
    mask = product_master_cartons["articleCode"].isin(list(product_master_cartons_snapshot["articleCode"]))

    # Applying the Mask
    new_product_master_cartons = product_master_cartons[~mask]
    update_product_master_cartons = product_master_cartons[mask]

    del mask

    # If there are updatable products check the date modified
    # and filter it by it
    if not update_product_master_cartons.empty:
        product_master_cartons_snapshot["updated_at_old"] = pd.to_datetime(
            product_master_cartons_snapshot["updated_at"], utc=True
        )
        update_product_master_cartons["updated_at"] = pd.to_datetime(
            update_product_master_cartons["updated_at"], utc=True
        )

        update_product_master_cartons = update_product_master_cartons.merge(
            product_master_cartons_snapshot[["id", "updated_at_old", "optiply_id"]],
            how="left",
            on="articleCode",
        )
    else:
        # If no updateble products are given, then this should be none
        update_product_master_cartons = None
else:
    new_product_master_cartons = products
    update_product_master_cartons = None


## If the state id is in the new_products table, then discart it!

if (
    state_json is not None
    and new_product_master_cartons is not None
    and new_product_master_cartons["articleCode"].isin([state_json.get("articleCode")]).sum() > 0
):
    state_json = None

if new_product_master_cartons is not None:
    # Preparing the URL

    new_product_master_cartons_ = new_product_master_cartons.copy()
    new_product_master_cartons_ = new_product_master_cartons_.reset_index()
    url = f"https://api.optiply.com/v1/products?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    new_product_master_cartons_["optiply_id"] = None
    # Iterating produtcs
    try:
        for i, row in new_product_master_cartons_.iterrows():

            # preparing payload for products
            payload = json.dumps(
                {
                    "data": {
                        "type": "supplierProducts",
                        "attributes": {
                            "articleCode": row["articleCode"],
                            "eanCode":row["articleCeanCodeode"],
                            "lotSize": row["lotSize"],
                            "productId": row["productId"],
                            "supplierId": row["supplierId"]
                        },
                    }
                }
            )

            # Request to create the product
            response = auth._request("POST", url=url, data=payload)

            # Keeping the data for the new products
            new_product_master_cartons_.loc[i, "optiply_id"] = str(response.json()["data"]["articleCode"])
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out products without 'optiply_id' (Non posted records)
        new_product_master_cartons_ = new_product_master_cartons_[~new_product_master_cartons_["optiply_id"].isna()]
        snapshot_records(new_product_master_cartons_, "product_master_cartons", SNAPSHOT_DIR, pk="articleCode")
        del new_product_master_cartons_
        product_master_cartons = get_snapshot("product_master_cartons", SNAPSHOT_DIR)

if update_product_master_cartons  is not None:

    update_product_master_cartons_  = update_product_master_cartons[~update_product_master_cartons_["optiply_id"].isna()]

    # Iterating produtcs
    for i, row in update_product_master_cartons.iterrows():

        # Preparing the URL
        url = f"https://api.optiply.com/v1/supplierProducts?accountId={api_creds['account_id']}"

        # preparing payload
        payload = json.dumps(
            {
                "data": {
                     "type": "supplierProducts",
                        "attributes": {
                            "articleCode": row["articleCode"],
                            "eanCode":row["articleCeanCodeode"],
                            "lotSize": row["lotSize"],
                            "productId": row["productId"],
                            "supplierId": row["supplierId"]
                        },
                }
            }
        )

        # Send the updated product
        response = auth._request("PATCH", url=url, data=payload)

    # Appending product information on optiply_products table
    snapshot_records(product_master_cartons, "products", SNAPSHOT_DIR, pk="buyOrderLineId")

    product_master_cartons = get_snapshot("product_master_cartons", SNAPSHOT_DIR)

product_master_cartons_snapshot = get_snapshot("product_master_cartons", SNAPSHOT_DIR)


product_master_cartons_snapshot = get_snapshot("receipt_lines", SNAPSHOT_DIR)
if product_master_cartons_snapshot is not None:
    product_master_cartons_snapshot["articleCode"] = product_master_cartons_snapshot["articleCode"].astype(str)

if product_master_cartons_snapshot is not None and product_master_cartons is not None:

    # mask to filter in/out the products present on the snapshot
    product_master_cartons["buyOrderLineId"] = product_master_cartons["buyOrderLineId"].astype(str)
    mask = product_master_cartons["buyOrderLineId"].isin(list(product_master_cartons_snapshot["buyOrderLineId"]))

    # Applying the Mask
    new_product_master_cartons = product_master_cartons[~mask]
    update_product_master_cartons = product_master_cartons[mask]

    del mask

    # If there are updatable products check the date modified
    # and filter it by it
    if not update_product_master_cartons.empty:
        product_master_cartons_snapshot["updated_at_old"] = pd.to_datetime(
            product_master_cartons_snapshot["updated_at"], utc=True
        )
        update_product_master_cartons["updated_at"] = pd.to_datetime(
            update_product_master_cartons["updated_at"], utc=True
        )

        update_product_master_cartons = update_product_master_cartons.merge(
           product_master_cartons_snapshot[["id", "updated_at_old", "optiply_id"]],
            how="left",
            on="articleCode",
        )
    else:
        # If no updateble products are given, then this should be none
        update_product_master_cartons = None
else:
    new_product_master_cartons = products
    update_product_master_cartons = None


## If the state id is in the new_products table, then discart it!

if (
    state_json is not None
    and new_product_master_cartons is not None
    and new_product_master_cartons["articleCode"].isin([state_json.get("articleCode")]).sum() > 0
):
    state_json = None

if new_product_master_cartons is not None:
    # Preparing the URL

    new_product_master_cartons_ = new_product_master_cartons.copy()
    new_product_master_cartons_ = new_product_master_cartons_.reset_index()
    url = f"https://api.optiply.com/v1/supplierProducts?accountId={api_creds['account_id']}"

    new_product_master_cartons_["optiply_id"] = None
    # Iterating produtcs
    try:
        for i, row in new_product_master_cartons_.iterrows():

            # preparing payload for products
            payload = json.dumps(
                {
                    "data": {
                        "type": "supplierProducts",
                        "attributes": {
                            "articleCode": row["articleCode"],
                            "eanCode":row["articleCeanCodeode"],
                            "lotSize": row["lotSize"],
                            "productId": row["productId"],
                            "supplierId": row["supplierId"]
                        },
                    }
                }
            )

            # Request to create the product
            response = auth._request("POST", url=url, data=payload)

            # Keeping the data for the new products
            new_product_master_cartons_.loc[i, "optiply_id"] = str(response.json()["data"]["articleCode"])
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out products without 'optiply_id' (Non posted records)
        new_product_master_cartons_ = new_product_master_cartons_[~new_product_master_cartons_["optiply_id"].isna()]
        snapshot_records(new_product_master_cartons_, "products", SNAPSHOT_DIR, pk="articleCode")
        del new_product_master_cartons_
        product_master_cartons = get_snapshot("product_master_cartons", SNAPSHOT_DIR)

if update_product_master_cartons is not None:

    update_product_master_cartons = update_product_master_cartons[~update_product_master_cartons["optiply_id"].isna()]

    # Iterating produtcs
    for i, row in update_product_master_cartons.iterrows():

        # Preparing the URL
        url = f"https://api.optiply.com/v1/supplierProducts?accountId={api_creds['account_id']}"

        # preparing payload
        payload = json.dumps(
            {
                "data": {
                    "type": "supplierProducts",
                        "attributes": {
                            "articleCode": row["articleCode"],
                            "eanCode":row["articleCeanCodeode"],
                            "lotSize": row["lotSize"],
                            "productId": row["productId"],
                            "supplierId": row["supplierId"]
                        },
                }
            }
        )

        # Send the updated product
        response = auth._request("PATCH", url=url, data=payload)

    # Appending product_master_cartons information on optiply_supplierProduct table
    snapshot_records(product_master_cartons, "product_master_cartons", SNAPSHOT_DIR, pk="articleCode")

    product_master_cartons = get_snapshot("product_master_cartons", SNAPSHOT_DIR)

product_master_cartons_snapshot = get_snapshot("product_master_cartons", SNAPSHOT_DIR)