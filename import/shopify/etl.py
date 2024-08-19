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
INPUT_DIR = f"{ROOT_DIR}/sync-output/"
OUTPUT_DIR = f"{ROOT_DIR}/etl-output/"
SNAPSHOT_DIR = f"{ROOT_DIR}/snapshots/"

# Read input data
input_data = gs.read_csv_folder(INPUT_DIR)

#--------------------------------------------------------------

# check flags used for specific jobs
def read_json_file(filename):
    # read file
    with open(f"{filename}", 'r') as filetoread:
        data = filetoread.read()

    # parse file
    content = json.loads(data)

    return content

#ROOT_DIR = os.environ.get("ROOT_DIR", ".")
job_state_path = os.path.join(ROOT_DIR, "state.json")

if os.path.exists(job_state_path):
    job_state = read_json_file(job_state_path)
    # sync_product_deletions means that we are running a FULL Sync for Products and we want to delete all products in Optiply that are not in QLS anymore
    sync_product_deletions = job_state.get("sync_product_deletions", False)
    # patch_all_products means that we are running a FULL Sync for Products and we want to update all products in Optiply with the latest data from QLS - NOT IMPLEMENTED YET
    #patch_all_products = job_state.get("patch_all_products", False) - NOT IMPLEMENTED YET
else:
    sync_product_deletions = False

print(f"Sync product deletions: {sync_product_deletions}")

#--------------------------------------------------------------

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
if os.path.exists(config_path):
    with open(config_path) as f:
        configjs = json.load(f)
    pullAllOrders = configjs.get(
        "pullAllOrders", False
    )  # Only completed orders? No as default
    pull_suppliers = configjs.get(
        "pull_suppliers", False
    )  # Pull suppliers and supplier_products? No as default
    half_stock = configjs.get(
        "half_stock", False
    )  # Divide the stock by 2? No as default
else:
    pullAllOrders = False
    pull_suppliers = True
    half_stock = True


###TEMPORARY FIX ON SNAPSHOTS TO ADD CREATEDATREMOTE
products_snapshot = get_snapshot("products", SNAPSHOT_DIR)
# If the snapshot is not empty, then we need to add the createdAtRemote column
if products_snapshot is not None:
    #if column is not present in snapshot then add it empty
    if "createdAtRemote" not in products_snapshot.columns:
        products_snapshot["createdAtRemote"] = ""
        #save the snapshot
        snapshot_records(products_snapshot, "products", SNAPSHOT_DIR, pk="remoteID")
        products_snapshot = get_snapshot("products", SNAPSHOT_DIR)




# Importing products information
products = input_data.get("products")
vendors = None
if products is not None:
    # Keeping only relevant columns
    products = products[["status", "variants", "title", "id", "vendor", "created_at"]]

    # Getting only existing vendors
    vendors = products[~products["vendor"].isna()][["vendor"]]

    # Exploding nested rows
    # TODO: This line was used when Keyna was testing locally but it can have very bad side-effects
    # products["variants"] = products["variants"].str.replace("Decimal", "")
    products = gs.explode_json_to_rows(products, "variants")
    products = products[
        [
            "status",
            "title",
            "id",
            "vendor",
            "created_at",
            "variants.title",
            "variants.sku",
            "variants.price",
            "variants.inventory_management",
            "variants.inventory_quantity",
            "variants.inventory_item_id",
            "variants.id",
            "variants.barcode"
        ]
    ]
    products = products.rename(
        columns={
            "variants.title": "name",
            "variants.sku": "skuCode",
            "variants.price": "price",
            "id": "articleCode",
            "created_at": "createdAtRemote",
            "variants.inventory_management": "UnlimitedStock",
            "variants.inventory_quantity": "stockLevel",
            "variants.inventory_item_id": "inventory_item_id",
            "variants.id": "remoteID",
            "variants.barcode": "eanCode"
        }
    )
    products["eanCode"] = products["eanCode"].fillna("")
    products["name"] = products["name"].str.replace("Default Title", "")
    products["name"] = products["title"] + " " + products["name"]
    products = products.drop(columns="title")
    # True if null, False else
    products["UnlimitedStock"] = products["UnlimitedStock"].isna()

    if half_stock:
        products["stockLevel"] = products["stockLevel"] / 2
        products["stockLevel"] = products["stockLevel"].round()
        products["stockLevel"] = products["stockLevel"].astype("int64")
    else:
        products["stockLevel"] = products["stockLevel"]

    products["remoteID"] = products["remoteID"].astype(str)

    products["status"] = (
        products["status"]
        .str.contains("active")
        .map({True: "enabled", False: "disabled"})
    )

    # Convert createdAtRemote to the desired format
    for index, row in products.iterrows():
        try:
            converted_date = pd.to_datetime(row['createdAtRemote']).strftime("%Y-%m-%dT%H:%M:%SZ")
            products.at[index, 'createdAtRemote'] = converted_date
        except pd.errors.OutOfBoundsDatetime:
            # Handle out-of-bounds datetime values by setting the date to an empty string
            products.at[index, 'createdAtRemote'] = ""


    products = products[
        [
            "eanCode",
            "name",
            "status",
            "skuCode",
            "price",
            "articleCode",
            "createdAtRemote",
            "UnlimitedStock",
            "stockLevel",
            "remoteID",
            "inventory_item_id",
            "vendor",
        ]
    ]

    products = products[~products["inventory_item_id"].duplicated()]
    products["newinfo"] = products["price"].astype(str) + "_|_" + products["name"].astype(str) + "_|_" + products["skuCode"].astype(str) + "_|_" + products["stockLevel"].astype(str) + "_|_" + products["UnlimitedStock"].astype(str) + "_|_" + products["status"].astype(str) + "_|_" + products["createdAtRemote"].astype(str)

products_snapshot = get_snapshot("products", SNAPSHOT_DIR)

if products_snapshot is not None:
    #if merdgedinfo column is not present in snapshot then add it
    if "mergedinfo" not in products_snapshot.columns:
        products_snapshot["mergedinfo"] = products_snapshot["price"].astype(str) + "_|_" + products_snapshot["name"].astype(str) + "_|_" + products_snapshot["skuCode"].astype(str) + "_|_" + products_snapshot["stockLevel"].astype(str) + "_|_" + products_snapshot["UnlimitedStock"].astype(str) + "_|_" + products_snapshot["status"].astype(str) + "_|_" + products["createdAtRemote"].astype(str)
        #save the snapshot
        snapshot_records(products_snapshot, "products", SNAPSHOT_DIR, pk="remoteID")
        products_snapshot = get_snapshot("products", SNAPSHOT_DIR)
        

if products_snapshot is not None and products is not None:

    # mask to filter in/out the products present on the snapshot
    products["remoteID"] = products["remoteID"].astype(str)
    products_snapshot["remoteID"] = products_snapshot["remoteID"].astype(str)
    mask = products["remoteID"].isin(list(products_snapshot["remoteID"]))

    # Applying the Mask
    new_products = products[~mask]
    update_products = products[mask]

    del mask

    # If there are updatable products check the date modified
    # and filter it by it
    if not update_products.empty:
        # products_snapshot["updated_at_old"] = pd.to_datetime(
        #     products_snapshot["updated_at"], utc=True, format='ISO8601'
        # )
        # update_products["updated_at"] = pd.to_datetime(
        #     update_products["updated_at"], utc=True, format='ISO8601'
        #)

        update_products = update_products.merge(
            products_snapshot[["remoteID", "optiply_id", "mergedinfo"]],
            how="left",
            on="remoteID",
        )


        #delete lines where mergedinfo is same as newinfo
        update_products = update_products[update_products["mergedinfo"] != update_products["newinfo"]]
        #delete mergedinfo column
        update_products = update_products.drop(columns="mergedinfo")
        #rename newinfo to mergedinfo
        update_products = update_products.rename(columns={"newinfo": "mergedinfo"})


        # TODO: Uncomment this (currently treating all products as updated)
        # update_products = update_products[
        #     update_products["updated_at"] > update_products["updated_at_old"]
        # ]
    else:
        # If no updateble products are given, then this should be none
        update_products = None
else:
    new_products = products
    update_products = None


## If the state id is in the new_products table, then discart it!
if (state_json is not None and new_products is not None and new_products["articleCode"].isin([state_json.get("id")]).sum() > 0):
    state_json = None

# POST only product where status is enabled, we don't need to post disabled products
if new_products is not None:
    new_products = new_products.rename(columns={"newinfo": "mergedinfo"})
    new_products = new_products[new_products["status"] == "enabled"]

if new_products is not None and not new_products.empty:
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
                            "remoteId": row["remoteID"],
                            "unlimitedStock": row["UnlimitedStock"],
                            "status": row["status"],
                            "articleCode": row["articleCode"],
                            "eanCode": row["eanCode"],
                            "createdAtRemote": row["createdAtRemote"],
                            "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                        },
                    }
                }
            )

            # Request to create the product
            response = auth._request("POST", url=url, data=payload)

            # Keeping the data for the new products
            new_products_.loc[i, "optiply_id"] = str(response.json()["data"]["id"])
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out products without 'optiply_id' (Non posted records)
        new_products_ = new_products_[~new_products_["optiply_id"].isna()]
        snapshot_records(new_products_, "products", SNAPSHOT_DIR, pk="remoteID")
        del new_products_
        #products = get_snapshot("products", SNAPSHOT_DIR)

#--------------------------------------------------------------

products_snapshot = get_snapshot("products", SNAPSHOT_DIR)
# PRODUCT DEELETIONS
if sync_product_deletions and products is not None and products_snapshot is not None and not products_snapshot.empty:
    print("Syncing product deletions...")

    # keep only status=enabled products from products_snapshot
    products_snapshot = products_snapshot[products_snapshot["status"] == "enabled"]

    # create deleted_products dataframe with products that are in the snap_products but not in the products
    products["remoteID"] = products["remoteID"].astype(str)
    products_snapshot["remoteID"] = products_snapshot["remoteID"].astype(str)
    deleted_products = products_snapshot[~products_snapshot['remoteID'].isin(products['remoteID'])]
    if len(deleted_products) == 0:
        deleted_products = None

    if deleted_products is not None:
        deleted_products['status'] = 'disabled'
        deleted_products['mergedinfo'] = 'deleted'

        if update_products is not None:
            # Concatenate products and deleted_products
            update_products = pd.concat([update_products,deleted_products],ignore_index=True)
        else:
            update_products = deleted_products

    del deleted_products
    
#--------------------------------------------------------------

if update_products is not None:
    update_products = update_products[~update_products["optiply_id"].isna()]
    update_products["eanCode"] = update_products["eanCode"].fillna("")
    update_products["skuCode"] = update_products["skuCode"].fillna("")

    # Iterating produtcs
    for i, row in update_products.iterrows():
        # Preparing the URL
        url = f"https://api.optiply.com/v1/products/{int(row['optiply_id'])}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

        # preparing payload
        # Conditionally constructing the payload based on the status
        if row['status'] == 'disabled':
            payload = json.dumps(
                {
                    "data": {
                        "type": "products",
                        "attributes": {
                            "status": row["status"],
                            "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
                        },
                    }
                }
            )
        else:
            payload = json.dumps(
                {
                    "data": {
                        "type": "products",
                        "attributes": {
                            "price": row["price"],
                            "name": row["name"],
                            "skuCode": row["skuCode"],
                            "stockLevel": int(row["stockLevel"]),
                            "unlimitedStock": row["UnlimitedStock"],
                            "status": row["status"],
                            #"remoteId": row["remoteID"],
                            "articleCode": row["articleCode"],
                            "eanCode": row["eanCode"],
                            "createdAtRemote": row["createdAtRemote"],
                            "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                        },
                    }
                }
            )

        # Send the updated product
        response = auth._request("PATCH", url=url, data=payload)

    # Appending product information on optiply_products table
    snapshot_records(update_products, "products", SNAPSHOT_DIR, pk="remoteID")

    products = get_snapshot("products", SNAPSHOT_DIR)

products_snapshot = get_snapshot("products", SNAPSHOT_DIR)
inventory_items_snap = get_snapshot("ii_suppliers", SNAPSHOT_DIR)

if (pull_suppliers and state_json is not None and products_snapshot is not None and inventory_items_snap is not None):
    # Gets the deleted product if from the state
    product_id = state_json.get("id", None)

    # Ensuring type of articleCode to match the int in state.json
    products_snapshot["articleCode"] = products_snapshot["articleCode"].astype("int64")

    # list the delted products
    delete_products = products_snapshot[products_snapshot["articleCode"].isin([product_id])]

    # Removing products that were created
    if new_products is not None:
        delete_products = delete_products[~delete_products["articleCode"].isin(list(new_products["articleCode"]))]

    delete_supplier_products = delete_products.merge(
        inventory_items_snap, how="left",
        left_on="remoteID",
        right_on="remoteID"
    )

    delete_supplier_products = delete_supplier_products[~delete_supplier_products["supplier_product_id"].isna()]
    delete_supplier_products["supplier_product_id"] = delete_supplier_products["supplier_product_id"].astype("int64")
else:
    delete_supplier_products = None
    delete_products = None

if state_json is not None and products_snapshot is not None:
    # if the list is not empty (there is a match in products)
    # then delete all the optiply products related to the one deleted
    if (
        pull_suppliers
        and delete_supplier_products is not None
        and not delete_supplier_products.empty
        and inventory_items_snap is not None
    ):
        for i, row in delete_supplier_products.iterrows():

            # Preparing the URL for Supplier Products
            url = f"https://api.optiply.com/v1/supplierProducts/{int(row['supplier_product_id'])}?accountId={api_creds['account_id']}"
            print(
                f"DEBUG: Deleting Supplier Product: id = {int(row['inventory_item_id'])}"
            )

            # Delete the supplier product
            response = auth._request("DELETE", url=url)
            if response.status_code == 404:
                continue


        # If the id was matched in the products table, then the state will be None, so
        # it does not tries to delete an order with the same id
        # Not the best way to handle this.
        # If the Id exists for both we're assuming that the product should always be deleted.
        state_json = None
        delete_from_snapshot(
            delete_supplier_products[["remoteID", "supplier_id", "supplier_product_id"]],
            "ii_suppliers",
            SNAPSHOT_DIR,
            pk=["remoteID", "supplier_id"],
        )
        delete_from_snapshot(delete_supplier_products, "inventory_items", SNAPSHOT_DIR, pk="remoteID")

    if delete_products is not None and not delete_products.empty:
        for i, row in delete_products.iterrows():
            # Preparing the URL for products
            url = f"https://api.optiply.com/v1/products/{int(row['optiply_id'])}?accountId={api_creds['account_id']}"

            print(f"DEBUG: Deleting Product: id = {int(row['optiply_id'])}")
            # Delete the product
            response = auth._request("DELETE", url=url)
        state_json = None
        delete_from_snapshot(delete_products, "products", SNAPSHOT_DIR, pk="remoteID")


# Importing ordersr information
orders = input_data.get("orders")
products_snapshot = get_snapshot("products", SNAPSHOT_DIR)


def filter_line_items(row):
    row = literal_eval(row)
    if not row:
        return np.nan
    output = []
    for r in row:
        columns = ["variant_id", "price", "quantity"]
        output.append({i: r.get(i) for i in columns})
    return output

if orders is not None:
    orders = orders[
        [
            "total_price",
            "processed_at",
            "closed_at",
            "updated_at",
            "id",
            "line_items",
            "fulfillment_status",
            "cancelled_at",
        ]
    ]

    # Rename column processed_at to created_at
    orders = orders.rename(columns={"processed_at": "created_at"})

    order_lines = orders[["id", "line_items"]]
    orders = orders[
        [
            "total_price",
            "created_at",
            "closed_at",
            "updated_at",
            "id",
            "fulfillment_status",
            "cancelled_at",
        ]
    ]

    order_lines = order_lines[order_lines["line_items"] != "[]"]
    order_lines["line_items"] = order_lines["line_items"].apply(filter_line_items)
    order_lines = order_lines.explode("line_items")
    order_lines = gs.explode_json_to_cols(order_lines, "line_items")
    order_lines = order_lines[~order_lines["line_items.variant_id"].isna()]

    if not order_lines.empty and products_snapshot is not None:
        # Filtering out the none type product_ids (This means that the product was deleted in shopify)
        order_lines["line_items.variant_id"] = (order_lines["line_items.variant_id"].astype("int64").astype(str))

        order_lines = order_lines[
            [
            "id",
            "line_items.variant_id",
            "line_items.quantity",
            "line_items.price"
            ]
        ]

        products_snapshot["remoteID"] = products_snapshot["remoteID"].astype(str)

        # Merging line items products with the already sent products
        order_lines = order_lines.merge(
            products_snapshot[["remoteID", "optiply_id"]],
            how="left",
            left_on="line_items.variant_id",
            right_on="remoteID",
        )
        # order_lines = order_lines[~order_lines['optiply_id'].isna()]

        # Filtering out empty orders
        orders = orders[orders["id"].isin(list(order_lines["id"]))]

    # Handling Order Status
    cancelled_mask = ~orders["cancelled_at"].isna()

    orders["status"] = "other"
    orders["status"][~orders["closed_at"].isna()] = "approved"
    orders["status"][cancelled_mask] = "cancelled"

    orders = orders[orders["status"] != "cancelled"]

    if not pullAllOrders:
        orders = orders[orders["status"] == "approved"]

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
            snapshoted_orders[["id", "updated_at_old"]], 
            how="left",
            on="id"
        )

        # comparing date last modified
        update_orders = update_orders[update_orders["updated_at_old"] < update_orders["updated_at"]]

        # merging the products with the new information
        update_orders = update_orders.merge(
            snapshoted_orders[["id", "optiply_id"]],
            how="left",
            on="id"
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
    if not pullAllOrders:
        new_orders = new_orders[new_orders["status"] == "approved"]
    new_orders = new_orders.reset_index()

    new_orders["optiply_id"] = None

    url = f"https://api.optiply.com/v1/sellOrders?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"
    try:
        for i, row in new_orders.iterrows():

            order_lines_dummy = order_lines[order_lines["id"] == row["id"]]
            if not order_lines_dummy.empty:
                # Checks if the order lines has valid product ids

                order_lines_dummy = order_lines_dummy[~order_lines_dummy["optiply_id"].isna()]

                lines = []

                for j, row2 in order_lines_dummy.iterrows():

                    lines.append(
                        {
                            "quantity": row2["line_items.quantity"],
                            "subtotalValue": row2["line_items.price"],
                            "productId": int(row2["optiply_id"]),
                        }
                    )

                payload = json.dumps(
                    {
                        "data": {
                            "type": "sellOrders",
                            "attributes": {
                                "orderLines": lines,
                                "remoteId": row["id"],
                                "completed": row["closed_at"],
                                "placed": row["created_at"],
                                "totalValue": row["total_price"],
                                "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                            },
                        }
                    }
                )

                # If there are no lines the order is not sent
            else:
                continue

            # Create the order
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

# if update_orders is not None:

#     # Get only completed as default (pullAllOrders == True)
#     update_orders = update_orders[update_orders["status"] != "cancelled"]
#     update_orders = update_orders[~update_orders["optiply_id"].isna()]

#     if not pullAllOrders:
#         update_orders = update_orders[update_orders["status"] == "completed"]

#     update_orders = update_orders.reset_index()

#     for i, row in update_orders.iterrows():

#         url = f"https://api.optiply.com/v1/sellOrders/{int(row['optiply_id'])}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

#         order_lines_dummy = order_lines[order_lines["id"] == row["id"]]
#         # Changed productId for optiply_id, it will work the same as in line 446
#         order_lines_dummy = order_lines_dummy[~order_lines_dummy["optiply_id"].isna()]

#         if not order_lines_dummy.empty:
#             # Checks if the order lines has valid product ids

#             lines = []

#             for j, row2 in order_lines_dummy.iterrows():

#                 lines.append(
#                     {
#                         "quantity": row2["line_items.quantity"],
#                         "subtotalValue": row2["line_items.price"],
#                         "productId": int(row2["optiply_id"]),
#                     }
#                 )

#             payload = json.dumps(
#                 {
#                     "data": {
#                         "type": "sellOrders",
#                         "attributes": {
#                             "orderLines": lines,
#                             "remoteId": row["id"],
#                             "completed": row["closed_at"],
#                             "placed": row["created_at"],
#                             "totalValue": row["total_price"],
#                             "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
#                                 "%Y-%m-%dT%H:%M:%SZ"
#                             ),
#                         },
#                     }
#                 }
#             )

#         else:
#             continue

#         # Update the order
#         response = auth._request("PATCH", url=url, data=payload)

#         # Update the snapshot
#         update_orders.loc[i, "optiply_id"] = str(response.json()["data"]["id"])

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

# Vendors' names comes from the Products table
vendors_snap = get_snapshot("vendors", SNAPSHOT_DIR)
if pull_suppliers and vendors is not None:

    vendors = pd.DataFrame(vendors["vendor"].unique()).rename(columns={0: "vendors"})
    vendors["supplier_id"] = None

    if vendors_snap is not None:
        vendors = vendors[~vendors["vendors"].isin(list(vendors_snap["vendors"]))]
        if vendors.empty:
            vendors = None


# Uploading Vendors

if pull_suppliers and vendors is not None:

    vendors = vendors.reset_index()
    try:
        for i, row in vendors.iterrows():

            url = f"https://api.optiply.com/v1/suppliers?accountId={api_creds['account_id']}"

            payload = json.dumps(
                {
                    "data": {
                        "type": "suppliers",
                        "attributes": {
                            "name": row["vendors"],
                            "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                        },
                    }
                }
            )

            # Create the vendor
            response = auth._request("POST", url=url, data=payload)

            # Update the snapshot
            vendors.loc[i, "supplier_id"] = str(response.json()["data"]["id"])
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        vendors = snapshot_records(vendors, "vendors", SNAPSHOT_DIR, pk="vendors")

# Updated products will update their related supplier products
inventory_items = input_data.get("inventory_items")
inventory_items_snap = get_snapshot("inventory_items", SNAPSHOT_DIR)
vendors = get_snapshot("vendors", SNAPSHOT_DIR)
products_snapshot = get_snapshot("products", SNAPSHOT_DIR)

if (
    pull_suppliers
    and products_snapshot is not None
    and inventory_items is not None
    and vendors is not None
):
    # print(f"DEBUG INVENTORY ITEMS COLUMNS {new_products.columns}")
    # Refactoring new_products table to be simital to update_inventory_items table
    products_snapshot = products_snapshot.merge(
        vendors[["vendors", "supplier_id"]],
        how="left",
        left_on="vendor",
        right_on="vendors",
    )
    products_snapshot["remoteID"] = products_snapshot["remoteID"].astype("int64")
    # products['remoteID'] = products['remoteID'].astype('int64')
    # products_snapshot = products_snapshot.merge(products[['remoteID','optiply_id']],how='left',on='remoteID')
    products_snapshot = products_snapshot[
        [
            "inventory_item_id",
            "name",
            "status",
            "skuCode",
            "eanCode",
            "supplier_id",
            "remoteID",
            "optiply_id",
        ]
    ]
    products_snapshot = products_snapshot.rename(
        columns={"inventory_item_id": "id", "skuCode": "sku"}
    )

    if inventory_items_snap is not None:
        if "optiply_id" in inventory_items_snap.columns:
            products_snapshot = products_snapshot[
                ~products_snapshot["optiply_id"].isin(inventory_items_snap["optiply_id"])
            ]
        else:
            products_snapshot = products_snapshot[
                ~products_snapshot["optiply_id"].isin(inventory_items_snap["supplier_product_id"])
            ]

    products_snapshot = products_snapshot.drop_duplicates("id")

    inventory_items = products_snapshot.merge(
        inventory_items[["id", "cost"]], how="right", on="id"
    )  # Here the id refers to
    # Filter out invetory items without the 'remoteID'
    inventory_items = inventory_items[~inventory_items['remoteID'].isna()]
    print(f"DEBUG INVENTORY ITEMS COLUMNS {inventory_items.columns}")

if (
    pull_suppliers
    and update_products is not None
    and inventory_items_snap is not None
    and vendors is not None
    and not update_products.empty
):
    # Refactoring update_products table to be simital to update_inventory_items table
    update_products = update_products.merge(
        vendors[["vendors", "supplier_id"]],
        how="left",
        left_on="vendor",
        right_on="vendors",
    )
    update_products = update_products[
        [
            "inventory_item_id",
            "name",
            "status",
            "skuCode",
            "optiply_id",
            "eanCode",
            "supplier_id",
            "remoteID",
        ]
    ]
    update_products = update_products.rename(
        columns={"inventory_item_id": "id", "skuCode": "sku"}
    )
    #update_products["updated_at_old"] = None

    ii = input_data.get("inventory_items")
    if ii is not None:
        update_products = update_products.merge(ii[["id", "cost"]], how="left", on="id")
        update_products["remoteID"] = update_products["remoteID"].astype("int64")
        inventory_items_snap["remoteID"] = inventory_items_snap["remoteID"].astype("int64")
        update_products = update_products.merge(
            inventory_items_snap[["remoteID", "supplier_product_id"]],
            how="left",
            on="remoteID",
        )
    else:
        # getting the 'supplier_product_id'
        update_products["remoteID"] = update_products["remoteID"].astype("int64")
        inventory_items_snap["remoteID"] = inventory_items_snap["remoteID"].astype("int64")
        update_products = update_products.merge(
            inventory_items_snap[["remoteID", "cost", "supplier_product_id"]],
            how="left",
            on="remoteID",
        )

    if inventory_items is not None and not inventory_items.empty:
        inventory_items = pd.concat([inventory_items, update_products])
    else:
        inventory_items = update_products

products = get_snapshot("products", SNAPSHOT_DIR, converters={"eanCode": str})
vendors = get_snapshot("vendors", SNAPSHOT_DIR)

if (
    pull_suppliers
    and inventory_items is not None
    and products is not None
    and vendors is not None
):

    inventory_items = inventory_items[["id", "cost", "sku", "remoteID"]]

    inventory_items["cost"] = inventory_items["cost"].fillna(0.0)
    inventory_items["sku"] = inventory_items["sku"].fillna(" ")
    # Ensuring types for merge
    inventory_items["remoteID"] = inventory_items["remoteID"].astype("int64")
    products["remoteID"] = products["remoteID"].astype("int64")

    # merging inventory items with products (optiply's) information
    # inventory_items = inventory_items.drop(columns=['optiply_id'])
    inventory_items = inventory_items.merge(
        products[
            [
                "name",
                "inventory_item_id",
                "optiply_id",
                "eanCode",
                "vendor",
                "status",
                "remoteID",
            ]
        ],
        how="left",
        on="remoteID",
    )

    #inventory_items["updated_at"] = pd.to_datetime(inventory_items["updated_at"], utc=True, format='ISO8601')
    #inventory_items["updated_at_ii"] = pd.to_datetime(inventory_items["updated_at_ii"], utc=True, format='ISO8601')

    #inventory_items["updated_at"] = inventory_items[["updated_at", "updated_at_ii"]].values.max(1)

    inventory_items["optiply_id"] = inventory_items["optiply_id"].astype("int64")

    inventory_items = inventory_items.merge(
        vendors,
        how="left",
        left_on="vendor",
        right_on="vendors"
    )

    inventory_items["eanCode"] = inventory_items["eanCode"].fillna("")
    inventory_items = inventory_items[
        [
            "id",
            "name",
            "cost",
            "sku",
            "supplier_id",
            "optiply_id",
            "eanCode",
            "status",
            "remoteID",
        ]
    ]
    inventory_items = inventory_items.fillna("")

# filtering out already sent inventory Items

inventory_items_snap = get_snapshot("inventory_items", SNAPSHOT_DIR)



if inventory_items_snap is not None and "mergedinfo" not in inventory_items_snap.columns:
    inventory_items_snap["mergedinfo"] = ""
    inventory_items_snap = snapshot_records(
                inventory_items_snap[
                    [
                        "id",
                        "cost",
                        "supplier_id",
                        "supplier_product_id",
                        "remoteID",
                        "mergedinfo"
                    ]
                ],
                "inventory_items",
                SNAPSHOT_DIR,
                pk="remoteID",
            )
    inventory_items_snap = get_snapshot("inventory_items", SNAPSHOT_DIR)

ii_suppliers = get_snapshot("ii_suppliers", SNAPSHOT_DIR)

if pull_suppliers and inventory_items_snap is not None and inventory_items is not None:

    inventory_items_snap["supplier_product_id"] = inventory_items_snap["supplier_product_id"].astype("int64")
    inventory_items_snap = inventory_items_snap[["supplier_id", "supplier_product_id", "remoteID","mergedinfo"]]

    # Inventory Items already sent
    mask = (~inventory_items["remoteID"].astype("int64").isin(list(inventory_items_snap["remoteID"].astype("int64"))))

    update_inventory_items = inventory_items[~mask].copy()

    new_inventory_items = inventory_items[mask].copy()

    if not update_inventory_items.empty and ii_suppliers is not None:
        # Creating mask for inventory items that changed vendors
        changed_items = update_inventory_items[["remoteID", "supplier_id"]].merge(
            inventory_items_snap[["remoteID", "supplier_id"]],
            how="left",
            on="remoteID",
            suffixes=["_new", "_old"],
        )
        changed_items["supplier_id_old"] = changed_items["supplier_id_old"].astype("int64")
        changed_items["supplier_id_new"] = changed_items["supplier_id_new"].astype("int64")
        changed_items["remoteID"] = changed_items["remoteID"].astype("int64")
        changed_items = changed_items[changed_items["supplier_id_new"] != changed_items["supplier_id_old"]]
        # Mask for inventory Items that changed vendors
        mask = update_inventory_items["remoteID"].isin(list(changed_items["remoteID"]))

        # Case 1: New Vendor for Product
        # When the supplier product never had this vendor
        # use the mask for changed items
        enable_product = update_inventory_items[mask]
        # make the update_inventory_items
        update_inventory_items = update_inventory_items[~mask]

        # ensuring types
        ii_suppliers["remoteID"] = ii_suppliers["remoteID"].astype("int64")
        ii_suppliers["supplier_id"] = ii_suppliers["supplier_id"].astype("int64")

        # Merge enable products with the ii_suppliers to see which ones were already sent (supplier_product_id != Nan)
        create_disable = enable_product.merge(
            ii_suppliers[["supplier_product_id", "supplier_id", "remoteID"]],
            how="left",
            on=["remoteID", "supplier_id"],
        )
        # mask for the items that were not sent (Create new)
        mask = create_disable["supplier_product_id"].isna()
        create_product = create_disable[mask]
        # Disable the old products that were created
        disable = create_product.merge(
            changed_items[["remoteID", "supplier_id_old"]], how="left", on="remoteID"
        )
        disable = (
            disable.drop(columns=["supplier_id", "supplier_product_id"])
            .rename(columns={"supplier_id_old": "supplier_id"})
            .merge(ii_suppliers[['supplier_product_id','supplier_id','remoteID']], how="left", on=["remoteID", "supplier_id"])
        )
        disable["status"] = "disabled"
        # Concatenate New Inventory item (with changed supplier id) in inventory_items (to be created)
        new_inventory_items = pd.concat(
            [
                new_inventory_items,
                create_product[
                    [
                        "id",
                        "name",
                        "cost",
                        "sku",
                        "supplier_id",
                        "eanCode",
                        "status",
                        "remoteID",
                        "optiply_id",
                    ]
                ],
            ]
        )
        # Concatenate update_inventory_items
        update_inventory_items = pd.concat([update_inventory_items, disable])

        # Case 2: Old Vendor for Item
        # When the supplier product alreadt had this vendor
        # The products whose vendors already existed must enable the previous and disable the current one
        disable_enable = create_disable[~mask].merge(
            changed_items[["remoteID", "supplier_id_old"]],
            how="left",
            on="remoteID"
        )

        enable = disable_enable.drop(
            columns=["supplier_id_old", "supplier_product_id"]
        ).merge(ii_suppliers[['supplier_product_id','supplier_id','remoteID']], how="left", on=["remoteID", "supplier_id"])
        enable["status"] = "enabled"

        disable = (
            disable_enable.drop(columns=["supplier_id", "supplier_product_id"])
            .rename(columns={"supplier_id_old": "supplier_id"})
            .merge(ii_suppliers[['supplier_product_id','supplier_id','remoteID']], how="left", on=["remoteID", "supplier_id"])
        )
        disable["status"] = "disabled"

        # create_product = create_disable[mask]
        mask = enable["supplier_product_id"].isna()
        enable = enable[~mask]

        update_inventory_items = pd.concat([update_inventory_items, enable, disable])

        # update_inventory_items = update_inventory_items[~mask]

        #inventory_items_snap["updated_at_old"] = pd.to_datetime(inventory_items_snap["updated_at"], utc=True, format='ISO8601')
        #update_inventory_items["updated_at"] = pd.to_datetime(update_inventory_items["updated_at"], utc=True, format='ISO8601')
        update_inventory_items["remoteID"] = update_inventory_items["remoteID"].astype(str)
        inventory_items_snap["remoteID"] = inventory_items_snap["remoteID"].astype(str)

        # merging with snapshotted orders
        update_inventory_items = update_inventory_items.merge(
            inventory_items_snap[["remoteID", "mergedinfo"]],
            how="left",
            on="remoteID",
        )

        # comparing date last modified
        #update_inventory_items = update_inventory_items[update_inventory_items["updated_at_old"] <= update_inventory_items["updated_at"]]
        # update_inventory_items['supplier_product_id'] = update_inventory_items['supplier_product_id'].astype('int64')

        update_inventory_items = update_inventory_items.drop(columns="supplier_product_id")
        ii_suppliers["remoteID"] = ii_suppliers["remoteID"].astype("int64")
        ii_suppliers["supplier_id"] = ii_suppliers["supplier_id"].astype("int64")

        update_inventory_items["remoteID"] = update_inventory_items["remoteID"].astype("int64")
        update_inventory_items["supplier_id"] = update_inventory_items["supplier_id"].astype("int64")

        update_inventory_items = update_inventory_items.merge(
            ii_suppliers[['supplier_product_id','supplier_id','remoteID']],
            how="left",
            on=["remoteID", "supplier_id"]
        )
    else:
        update_inventory_items = None
else:
    update_inventory_items = None
    if inventory_items is not None:
        new_inventory_items = inventory_items.copy()
    else:
        new_inventory_items = None



if update_inventory_items is not None and "newinfo" not in update_inventory_items.columns:
    update_inventory_items["newinfo"] = ""
    update_inventory_items["newinfo"] = update_inventory_items["name"].astype(str) + "_|_" + update_inventory_items["sku"].astype(str) + "_|_" + update_inventory_items["eanCode"].astype(str) + "_|_" + update_inventory_items["cost"].astype(str) + "_|_" + update_inventory_items["status"].astype(str)

if update_inventory_items is not None:
    #delete the lines from the update_inventory_items where the newinfo is the same as the mergedinfo
    update_inventory_items = update_inventory_items[update_inventory_items["newinfo"] != update_inventory_items["mergedinfo"]]
    update_inventory_items = update_inventory_items.drop(columns="mergedinfo")
    update_inventory_items = update_inventory_items.rename(columns={"newinfo": "mergedinfo"})

# Uploading Suppliers Products

if pull_suppliers and update_inventory_items is not None:
    update_inventory_items = update_inventory_items.reset_index()
    update_inventory_items = update_inventory_items.drop_duplicates(
        subset=["supplier_id", "optiply_id"]
    )

    # remove where supplier_product_id is NaN
    update_inventory_items = update_inventory_items[~update_inventory_items["supplier_product_id"].isna()]



    for i, row in update_inventory_items.iterrows():

        url = f"https://api.optiply.com/v1/supplierProducts/{int(row['supplier_product_id'])}?accountId={api_creds['account_id']}"

        payload = json.dumps(
            {
                "data": {
                    "type": "supplierProducts",
                    "attributes": {
                        "name": row["name"],
                        "skuCode": row["sku"],
                        "eanCode": row["eanCode"],
                        "price": row["cost"],
                        "status": row["status"],
                        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                    },
                }
            }
        )

        # Update the supplierProduct
        response = auth._request("PATCH", url=url, data=payload)

        # Update the snapshot
        update_inventory_items.loc[i, "supplier_product_id"] = str(
            response.json()["data"]["id"]
        )
    snapshot_records(
        update_inventory_items[["remoteID", "supplier_id", "supplier_product_id"]],
        "ii_suppliers",
        SNAPSHOT_DIR,
        pk=["remoteID", "supplier_id"],
    )
    inventory_items = snapshot_records(
        update_inventory_items[
            [
                "id",
                "cost",
                "supplier_id",
                "supplier_product_id",
                "remoteID",
                "mergedinfo"
            ]
        ],
        "inventory_items",
        SNAPSHOT_DIR,
        pk="remoteID",
    )


if new_inventory_items is not None and "mergedinfo" not in new_inventory_items.columns:
    #create it
    new_inventory_items["mergedinfo"] = ""
#         new_inventory_items["mergedinfo"] = new_inventory_items["name"].astype(str) + "_|_" + new_inventory_items["sku"].astype(str) + "_|_" + new_inventory_items["eanCode"].astype(str) + "_|_" + new_inventory_items["cost"].astype(str) + "_|_" + new_inventory_items["status"].astype(str)


# Uploading Suppliers Products
supplierProducts409 = []
if pull_suppliers and new_inventory_items is not None and not new_inventory_items.empty:

    new_inventory_items = new_inventory_items.reset_index()
    new_inventory_items = new_inventory_items.drop_duplicates(
        subset=["supplier_id", "optiply_id"]
    )

    new_inventory_items["supplier_product_id"] = None

    try:
        for i, row in new_inventory_items.iterrows():

            url = f"https://api.optiply.com/v1/supplierProducts?accountId={api_creds['account_id']}"

            payload = json.dumps(
                {
                    "data": {
                        "type": "supplierProducts",
                        "attributes": {
                            "name": row["name"],  # This one
                            "productId": row["optiply_id"],
                            "supplierId": row["supplier_id"],
                            "skuCode": row["sku"],
                            "eanCode": row["eanCode"],
                            "price": row["cost"],
                            "status": row["status"],
                            "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                        },
                    }
                }
            )

            # Create the supplierProduct
            response = auth._request("POST", url=url, data=payload)
            if response.status_code == 409:
                supplierProducts409.append(row)
                #remove the row from new_supplier_products_
                new_supplier_products_ = new_supplier_products_.drop(i)
                continue

            # Update the snapshot
            new_inventory_items.loc[i, "supplier_product_id"] = str(
                response.json()["data"]["id"]
            )
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        new_inventory_items = new_inventory_items[
            ~new_inventory_items["supplier_product_id"].isna()
        ]
        snapshot_records(
            new_inventory_items[["remoteID", "supplier_id", "supplier_product_id"]],
            "ii_suppliers",
            SNAPSHOT_DIR,
            pk=["remoteID", "supplier_id"],
        )
        new_inventory_items = snapshot_records(
            new_inventory_items[
                [
                    "id",
                    "cost",
                    "supplier_id",
                    "supplier_product_id",
                    "remoteID",
                    "mergedinfo"
                ]
            ],
            "inventory_items",
            SNAPSHOT_DIR,
            pk="remoteID",
        )

# handle 409 sps#
if supplierProducts409 is not None and len(supplierProducts409) > 0:
    supplierProducts409 = pd.DataFrame(supplierProducts409)
    # iterating supplierProducts409
    for i, row in supplierProducts409.iterrows():
        try:
            # Add 'productId' to the request parameters
            url = f"https://api.optiply.com/v1/supplierProducts?filter[supplierId]={row['supplier_id']}&filter[productId]={row['optiply_id']}"

            fetchedSupplierProduct = OptiplyAuthenticator.get_data(auth, url)
            
            #if found, populate row with optiply_id from fetchedSupplierProduct
            if fetchedSupplierProduct is not None and len(fetchedSupplierProduct) > 0:
                # Inside the loop
                supplierProducts409.loc[i, 'supplier_product_id'] = fetchedSupplierProduct[0]['id']
        except Exception as e:
            print(f"An error occurred while processing row {i}: {str(e)}")
        finally:          
            # Snapshot the updated supplierProducts409
            supplierProducts409 = supplierProducts409[
                ~supplierProducts409["supplier_product_id"].isna()
            ]      
            snapshot_records(
                    supplierProducts409[["remoteID", "supplier_id", "supplier_product_id"]],
                    "ii_suppliers",
                    SNAPSHOT_DIR,
                    pk=["remoteID", "supplier_id"],
                )
            snapshot_records(
                    supplierProducts409[
                        [
                            "id",
                            "cost",
                            "supplier_id",
                            "supplier_product_id",
                            "remoteID",
                            "mergedinfo"
                        ]
                    ],
                    "inventory_items",
                    SNAPSHOT_DIR,
                    pk="remoteID",
                )