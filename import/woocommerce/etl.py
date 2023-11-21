import gluestick as gs
import pandas as pd
import os
# import requests
import json
from utils.auth import OptiplyAuthenticator
from utils.tools import (
    snapshot_records,
    get_snapshot,
    delete_from_snapshot,
)
import datetime
from ast import literal_eval

# standard directory for hotglue
ROOT_DIR = os.environ.get("ROOT_DIR", ".")
INPUT_DIR = f"{ROOT_DIR}/sync-output"
OUTPUT_DIR = f"{ROOT_DIR}/etl-output"
SNAPSHOT_DIR = f"{ROOT_DIR}/snapshots"

# Read input data
input_data = gs.read_csv_folder(
    INPUT_DIR,
    converters={
        "products": {"sku": str, "id": str},
        "product_variance": {"sku": str, "id": str},
    },
)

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
    )  # default as False (only get the completed ones)
else:
    pullAllOrders = False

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

# FUNCTIONS
# Products Variants: Function to get option_values
def parse_option_values(x):
    try:
        return literal_eval(x)
    except:
        return []


## Mapping products
# Mapping the products from WooCommerce to send them to the Optiply's fields.

# Importing products information
products = input_data.get("products")
variants = input_data.get("product_variance")

if products is not None:
    # Remove duplicates
    products = products.drop_duplicates("id", keep="first")

if variants is not None:
    # Remove duplicates, keep first
    variants = variants.drop_duplicates("id", keep="first")

# Mapping caracteristics from WooCommerce to Optiply's
if products is not None and not products.empty:
    # Keeping only relevant columns
    products = products[
        [
            "name",
            "sku",
            "id",
            "price",
            "virtual",
            "downloadable",
            "manage_stock",
            "type",
            "variations",
            "stock_quantity",
            "status",
            "date_modified_gmt",
        ]
    ]

    # Separating products with variant from those without variants
    mask = products["type"] == "variable"

    products_with_variants = products[mask]
    products = products[~mask].drop(columns=["variations"])

    if variants is not None and not variants.empty:
        variants = variants[
            [
                "sku",
                "id",
                "price",
                "virtual",
                "downloadable",
                "manage_stock",
                "stock_quantity",
                "status",
                "date_modified_gmt",
                "attributes",
            ]
        ]

        products_with_variants = products_with_variants[["name", "variations"]]

        products_with_variants["variations"] = products_with_variants["variations"].apply(literal_eval)
        products_with_variants = products_with_variants.explode("variations").rename(
            columns={"variations": "id"}
        )
        products_with_variants["id"] = products_with_variants["id"].astype(str)

        variants = variants.merge(products_with_variants, how="left", on="id")
        #variants = gs.explode_json_to_rows(variants, "attributes")

        # Setting the correct finalName
        # Get option_values and concatenate label to finalName
        variants['attributes'] = variants['attributes'].apply(parse_option_values)
        variants['concatVarName'] = variants['attributes'].apply(lambda x: ' '.join([i['option'] for i in x]))

        variants = variants.drop_duplicates("id", keep="last")

        #if "attributes.option" in variants:
        #    variants["name"] = (variants["name"].fillna("") + " " + variants["attributes.option"].fillna("")).str.strip()

        # If concatVarName is not empty, add it to variants['name']
        if variants['concatVarName'].notnull().any():
            variants['name'] = variants['name'] + ' ' + variants['concatVarName']

        variants["sku"] = variants["sku"].astype(str)

        variants = variants[
            [
                "name",
                "sku",
                "id",
                "price",
                "virtual",
                "downloadable",
                "manage_stock",
                "stock_quantity",
                "status",
                "date_modified_gmt",
            ]
        ]

    products = products[
        [
            "name",
            "sku",
            "id",
            "price",
            "virtual",
            "downloadable",
            "manage_stock",
            "stock_quantity",
            "status",
            "date_modified_gmt",
        ]
    ]

    if variants is not None:
        products = pd.concat([products, variants])

    # Renaming the columns
    products = products.rename(
        columns={
            "name": "name",
            "sku": "skuCode",
            "id": "articleCode",
            "stock_quantity": "stockLevel",
        }
    )

    # Implementing 'unlimitedStock' logic
    products["unlimitedStock"] = ~(
        (products["virtual"] == False)
        & (products["downloadable"] == False)
        & (products["manage_stock"] == True)
    )

    # Dropping irrelevant columns
    products = products.drop(columns=["virtual", "downloadable", "manage_stock"])

    # Setting 'notBeingBought' to False
    # products["notBeingBought"] = False

    # Setting 'status' as enable or disable
    products["status"] = (products["status"] == "publish").map(
        {True: "enabled", False: "disabled"}
    )

    # Filling nan tock level with 0
    products["stockLevel"] = products["stockLevel"].fillna(0)
    products["price"] = products["price"].fillna(0.0)

    # Changing the datetime from string to pd.datetime type
    products["date_modified_gmt"] = pd.to_datetime(products["date_modified_gmt"], utc=True, format='ISO8601')

    # ensuring stockLevel is int
    products["stockLevel"] = products["stockLevel"].astype("int64")

    # Filling the rest with ''
    products = products.fillna("")

#### Separating New and Updateble products

# Getting products snapshot
products_snapshot = get_snapshot("products", SNAPSHOT_DIR)

# if there are snapshotted products will check for updates
# and sort them into update_products and new_products

if products_snapshot is not None and products is not None:
    # Ensuring type
    products_snapshot["articleCode"] = products_snapshot["articleCode"].astype(str)
    # products['articleCode'] = products['articleCode'].astype(str)

    # mask to filter in/out the products present on the snapshots
    mask = products["articleCode"].isin(list(products_snapshot["articleCode"].astype(str)))

    # Applying the Mask
    # new products are not in the snapshot
    new_products = products[~mask].fillna("")

    # Update candidates are in the snapshot
    update_products = products[mask].fillna("")

    # If there are updatable products check the date modified
    # and filter it
    if not update_products.empty:
        # the old date is from the snapshots
        products_snapshot["date_modified_gmt_old"] = pd.to_datetime(products_snapshot["date_modified_gmt"], utc=True, format='ISO8601')
        # the new date
        update_products["date_modified_gmt"] = pd.to_datetime(update_products["date_modified_gmt"], utc=True, format='ISO8601')

        # merge products with snapshot (to get the date_old and optiply_id)
        update_products = update_products.merge(
            products_snapshot[["articleCode", "date_modified_gmt_old", "optiply_id"]],
            how="left",
            on="articleCode",
        )

        # Filter by date
        # TODO: Uncomment this line
        # update_products = update_products[
        #     update_products["date_modified_gmt"]
        #     > update_products["date_modified_gmt_old"]
        # ]

        # drop the old column
        update_products = update_products.drop(columns="date_modified_gmt_old")

    else:
        # If no updateble products are given, then this should be none
        update_products = None
else:
    # if there's no snapshots, all products in the sync output are new.
    new_products = products
    # and the update_products are none
    update_products = None

if (state_json is not None and new_products is not None and new_products["articleCode"].astype("int64").isin([state_json.get("id")]).sum() > 0):
    state_json = None

### Posting New Products

# NEW PRODUCTS: We don't want to try to POST disabled Products, remove them from new_products
if new_products is not None:
    new_products = new_products[new_products["status"] != "disabled"]

# Sending new products
if new_products is not None:

    # Preparing the URL
    url = f"https://api.optiply.com/v1/products?accountId={api_creds['account_id']}"

    # reseting index
    new_products = new_products.reset_index()
    new_products["optiply_id"] = None

    # Iterating produtcs
    try:
        for i, row in new_products.iterrows():
            
            price = str(row['price']).replace('-','0')
            # preparing payload
            payload = json.dumps(
                {
                    "data": {
                        "type": "products",
                        "attributes": {
                            # "notBeingBought": row["notBeingBought"],
                            "price": price,
                            "name": row["name"],
                            "skuCode": row["skuCode"] if row["skuCode"] else "",
                            "stockLevel": row["stockLevel"],
                            "unlimitedStock": row["unlimitedStock"],
                            "status": row["status"],
                            "articleCode": row["articleCode"],
                            "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                        },
                    }
                }
            )

            # # Preparing Auth Headers
            # headers = {
            #             'Content-Type': 'application/vnd.api+json',
            #             'Authorization': f'Bearer {auth.access_token()}'
            #           }
            print(f"POST {url} payload: [{payload}]")
            response = auth._request("POST", url=url, data=payload)
            if response.status_code in [200, 201]:
                print(f"POST SUCCESSFUL")
                print(f"STATUS CODE {response.status_code}")
                # Keeping the optiply_id for the new products to save
                new_products.loc[i, "optiply_id"] = str(response.json()["data"]["id"])
            else:
                print(f"STATUS CODE {response.status_code}")
                raise Exception(response.text)

    except:
        raise Exception(f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS")
    finally:
        # Filter out products without 'optiply_id' (Non posted records)
        new_products = new_products[~new_products["optiply_id"].isna()]
        products_snapshot = snapshot_records(new_products, "products", SNAPSHOT_DIR, pk="articleCode")

#--------------------------------------------------------------

products_snapshot = get_snapshot("products", SNAPSHOT_DIR)
# PRODUCT DEELETIONS
if sync_product_deletions and products is not None and products_snapshot is not None and not products_snapshot.empty:
    print("Syncing product deletions...")

    # keep only status=enabled products from products_snapshot
    products_snapshot = products_snapshot[products_snapshot["status"] == "enabled"]

    # create deleted_products dataframe with products that are in the snap_products but not in the products
    products["articleCode"] = products["articleCode"].astype("int64")
    products_snapshot["articleCode"] = products_snapshot["articleCode"].astype("int64")
    deleted_products = products_snapshot[~products_snapshot['articleCode'].isin(products['articleCode'])]
    if len(deleted_products) == 0:
        deleted_products = None

    if deleted_products is not None:
        deleted_products['status'] = 'disabled'
        deleted_products['unlimitedStock'] = deleted_products['unlimitedStock'].fillna(False)

        #deleted_products["mergedinfo"] = deleted_products["price"].astype(str) + "_|_" + deleted_products["name"].astype(str) + "_|_" + deleted_products["skuCode"].astype(str) + "_|_" + deleted_products["qty"].astype(str) + "_|_" + deleted_products["UnlimitedStock"].astype(str) + "_|_" + deleted_products["status"].astype(str)

        if update_products is not None:
            # Concatenate products and deleted_products
            update_products = pd.concat([update_products,deleted_products],ignore_index=True)
        else:
            update_products = deleted_products

    del deleted_products
    
#--------------------------------------------------------------

### Updating Products
if update_products is not None:
    # check if there're optiply_ids available
    update_products = update_products[~update_products["optiply_id"].isna()]
    # Fill the price with 0.0 if it's NaN
    update_products["price"] = update_products["price"].fillna(0.0)
    update_products["skuCode"] = update_products["skuCode"].fillna("")

    # Iterating over products in the update_products DataFrame
    for i, row in update_products.iterrows():

        # Preparing the URL
        url = f"https://api.optiply.com/v1/products/{int(row['optiply_id'])}?accountId={api_creds['account_id']}"
        price = str(row['price']).replace('-', '0')

        # Conditionally constructing the payload based on the status
        if row['status'] == 'disabled':
            payload = json.dumps(
                {
                    "data": {
                        "type": "products",
                        "attributes": {
                            "status": row["status"],
                            "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                "%Y-%m-%dT%H:%M:%SZ"
                            ),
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
                            "price": price,
                            "name": row["name"],
                            "skuCode": row["skuCode"] if row["skuCode"] else "",
                            "stockLevel": row["stockLevel"],
                            "unlimitedStock": row["unlimitedStock"],
                            "status": row["status"],
                            "articleCode": row["articleCode"],
                            "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                "%Y-%m-%dT%H:%M:%SZ"
                            ),
                        },
                    }
                }
            )

        print(f"PATCH {url} payload: [{payload}]")
        response = auth._request("PATCH", url=url, data=payload)

        if response.status_code in [200, 201]:
            print(f"PATCH SUCCESSFUL")
            print(f"STATUS CODE {response.status_code}")
            pass
        else:
            print(f"STATUS CODE {response.status_code}")
            raise Exception(response.text)

# Creating a snapshot of updated product records
products_snapshot = snapshot_records(
    update_products, "products", SNAPSHOT_DIR, pk="articleCode"
)
products_snapshot = get_snapshot("products", SNAPSHOT_DIR)

### Trashing Products
if state_json is not None and products_snapshot is not None:

    # Gets the disable product if from the state
    product_id = state_json.get("id", None)
    enable = state_json.get("restore", False)
    if product_id is None:
        state_json = None

    # Ensuring type of articleCode to match the int in state.json
    products_snapshot["articleCode"] = products_snapshot["articleCode"].astype(int)

    # list the disabled products
    # Since there is one product in optiply for each product variant in woocommerce
    # One delted product in woocommerce could result in multiple products in optiply
    delete_products = products_snapshot[
        products_snapshot["articleCode"].isin([product_id])
    ]

    # if the sku is NaN -> ""
    delete_products['skuCode'] = delete_products['skuCode'].fillna('')

    # if the list is not empty (there is a match in products)
    # then delete all the optiply products related to the one deleted
    if not delete_products.empty:

        if enable:
            delete_products["status"] = "enabled"
        else:
            delete_products["status"] = "disabled"

        for i, row in delete_products.iterrows():
            # Preparing the URL
            url = f"https://api.optiply.com/v1/products/{int(row['optiply_id'])}?accountId={api_creds['account_id']}"

            # # Preparing Auth Headers
            # headers = {
            # 'Content-Type': 'application/vnd.api+json',
            # 'Authorization': f'Bearer {auth.access_token()}'
            # }

            # preparing payload
            payload = json.dumps(
                {
                    "data": {
                        "type": "products",
                        "attributes": {
                            # "notBeingBought": row["notBeingBought"],
                            # "price": row["price"],
                            # "name": row["name"],
                            # "skuCode": row["skuCode"] if row["skuCode"] else "", # This piece was not working for some reason
                            # "stockLevel": row["stockLevel"],
                            # "unlimitedStock": row["unlimitedStock"],
                            "status": row["status"],
                            # "articleCode": row["articleCode"],
                            # "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                            #     "%Y-%m-%dT%H:%M:%SZ"
                            # ),
                        },
                    }
                }
            )

            print(f"PATCH {url} payload: [{payload}]")
            response = auth._request("PATCH", url=url, data=payload)

            if response.status_code in [200, 201, 204]:
                print(f"PATCH SUCCESSFUL")
                print(f"STATUS CODE {response.status_code}")
            else:
                print(f"STATUS CODE {response.status_code}")
                raise Exception(response.text)

        products_snapshot = snapshot_records(
            delete_products, "products", SNAPSHOT_DIR, pk="articleCode"
        )
        # If the id was matched in the products table, then the state will be None, so
        # it does not tries to delete an order with the same id
        # Not the best way to handle this.
        # If the Id exists for both we're assuming that the product should always be deleted.
        state_json = None

#--------------------------------------------------------------

## Mapping Orders
# Importing ordersr information
orders = input_data.get("orders")

# filter out empty line_items
if orders is not None:
    order_lines = orders[orders["line_items"] != "[]"]
else:
    order_lines = None

if order_lines is not None and not order_lines.empty:

    # Getting the order lines from orders
    order_lines = gs.explode_json_to_rows(
        order_lines[["id", "status", "line_items"]], "line_items"
    )

    # Selecting relevant columns
    order_lines = order_lines[
        [
            "id",
            "line_items.product_id",
            "line_items.variation_id",
            "line_items.quantity",
            "line_items.subtotal",
            "status",
        ]
    ]

    # Force types to str
    order_lines["line_items.product_id"] = (
        order_lines["line_items.product_id"].astype("Int64").astype(str)
    )
    order_lines["line_items.variation_id"] = (
        order_lines["line_items.variation_id"].astype("Int64").astype(str)
    )

    order_lines["article_id"] = order_lines.apply(lambda x: x['line_items.product_id'] if x['line_items.variation_id'] == '0' else x['line_items.variation_id'],axis=1)

    if products_snapshot is None:
        raise Exception("No Products / Snapshot Products Available")

    products_snapshot["articleCode"] = products_snapshot["articleCode"].astype(str)
    products_snapshot = products_snapshot[products_snapshot["status"] == "enabled"]

    order_lines = order_lines.merge(
        products_snapshot[["articleCode", "optiply_id"]],
        how="left",
        left_on="article_id",
        right_on="articleCode",
    )

    # Renaming the columns
    order_lines = order_lines.rename(
        columns={
            "optiply_id": "productId",
            "line_items.quantity": "quantity",
            "line_items.subtotal": "subtotalValue",
        }
    )

    # enforce types
    order_lines["productId"] = order_lines["productId"].astype("Int64").astype(str)
    order_lines = order_lines[order_lines["productId"] != "<NA>"]
    order_lines["quantity"] = order_lines["quantity"].astype(int)
    order_lines["subtotalValue"] = order_lines["subtotalValue"].astype(float)

    # Selecting relevant columns
    orders = orders[["id", "total", "date_created_gmt", "date_modified_gmt", "status"]]

    # Renaming columns
    orders = orders.rename(
        columns={
            "total": "totalValue",
            "date_created_gmt": "placed",
            "date_modified_gmt": "completed",
        }
    )
    orders["date_modified_gmt"] = pd.to_datetime(orders["completed"], utc=True, format='ISO8601')
    orders = orders.fillna("")

# separating the orders in Update / Create

update_orders = None

snapshoted_orders = get_snapshot("orders", SNAPSHOT_DIR)

if snapshoted_orders is not None and orders is not None:

    snapshoted_orders["date_modified_gmt_old"] = pd.to_datetime(
        snapshoted_orders["date_modified_gmt"], utc=True, format='ISO8601'
    )

    # Force both to be string for comparison
    snapshoted_orders["id"] = snapshoted_orders["id"].astype(str)
    orders["id"] = orders["id"].astype(str)

    # mask to filter in/out the orders present on the snapshot
    mask = orders["id"].isin(list(snapshoted_orders["id"]))

    # Applying the Mask
    new_orders = orders[~mask]
    update_orders = orders[mask]

    if not update_orders.empty:

        # merging with snapshotted orders
        update_orders = update_orders.merge(
            snapshoted_orders[["id", "date_modified_gmt_old"]],
            how="left",
            on="id"
        )

        # comparing date last modified
        update_orders = update_orders[update_orders["date_modified_gmt_old"] <= update_orders["date_modified_gmt"]]
        update_orders = update_orders.drop(columns="date_modified_gmt_old")

        # merging the products with the new information
        update_orders = update_orders.merge(
            snapshoted_orders[["id", "optiply_id"]],
            how="left",
            on="id"
        )

        # force id back to int
        update_orders["id"] = update_orders["id"].astype(int)
    else:
        update_orders = None

    # force id back to int
    new_orders["id"] = new_orders["id"].astype(int)
else:
    new_orders = orders
"""
if update_orders is not None:

    # Get only completed as default (pullAllOrders == True)
    update_orders_ = update_orders[update_orders["status"] != "cancelled"]
    update_orders_ = update_orders_[~update_orders_["optiply_id"].isna()]
    update_orders_["optiply_id"] = update_orders_["optiply_id"].astype(int)

    if not pullAllOrders:
        update_orders_ = update_orders_[update_orders_["status"] == "completed"]

    for i, row in update_orders_.iterrows():

        url = f"https://api.optiply.com/v1/sellOrders/{int(row['optiply_id'])}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

        order_lines_dummy = order_lines[order_lines["id"] == row["id"]]

        if order_lines_dummy["productId"].isna().sum() == 0:
            # Checks if the order lines has valid product ids

            lines = []

            for j, row2 in order_lines_dummy.iterrows():

                lines.append(
                    {
                        "quantity": row2["quantity"],
                        "subtotalValue": float(row2["subtotalValue"]),
                        "productId": int(row2["productId"]),
                    }
                )

            # check if all products exist in this account
            products_list = [i['productId'] for i in lines]

            # Getting the products
            check_products = auth.get_data(url = f"https://api.optiply.com/v1/products",params={'filter[id]':products_list})

            # if there's one product missing for this SellOrder, don't patch it.
            if len(check_products) != len(products_list):
                lines = None

            if not lines:
                # Do not send empty orders
                continue

            payload = json.dumps(
                {
                    "data": {
                        "type": "sellOrders",
                        "id": int(row["optiply_id"]),
                        "attributes": {
                            "orderLines": lines,
                            "remoteId": row["id"],
                            "completed": row["completed"] + "Z",
                            "placed": row["placed"] + "Z",
                            "totalValue": row["totalValue"],
                            "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                "%Y-%m-%dT%H:%M:%SZ"
                            ),
                        },
                    }
                }
            )

        else:
            continue

        headers = {
            "Content-Type": "application/vnd.api+json",
            "Authorization": f"Bearer {auth.access_token()}",
        }
        print(f"PATCH {url} payload: [{payload}]")
        response = auth._request("PATCH", url=url, headers=headers, data=payload)

        if response.status_code in [200, 201, 204]:
            print(f"PATCH SUCCESSFUL")
            print(f"STATUS CODE {response.status_code}")
        elif response.status_code in [404]:
            print(f"DEBUG RESPONSE: {response.text}")
            print(f"DEBUG: Skipping PATCH")
        # elif response.status_code in [404]:
        #     print(
        #         f"PATCH UNSUCCESSFUL \n ORDER DOES NOT EXIST \n APPENDING TO NEW ORDER"
        #     )
        #     new_orders = pd.concat(
        #         [
        #             new_orders,
        #             update_orders_[update_orders_["id"] == row["id"]][
        #                 [
        #                     "id",
        #                     "totalValue",
        #                     "placed",
        #                     "completed",
        #                     "status",
        #                     "date_modified_gmt",
        #                 ]
        #             ],
        #         ]
        #     )
        #     print(f"STATUS CODE {response.status_code}")
        else:
            print(f"STATUS CODE {response.status_code}")
            print(f"Payload: {payload}")
            raise Exception(response.text)
    orders = snapshot_records(update_orders_, "orders", SNAPSHOT_DIR, pk="id")
"""
### Uploading Sell Orders

if new_orders is not None:

    # Get only completed as default (pullAllOrders == True)
    new_orders = new_orders[new_orders["status"] != "cancelled"]
    if not pullAllOrders:
        new_orders = new_orders[new_orders["status"] == "completed"]
    new_orders = new_orders.reset_index()

    new_orders["optiply_id"] = None

    url = f"https://api.optiply.com/v1/sellOrders?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    try:
        for i, row in new_orders.iterrows():

            order_lines_dummy = order_lines[order_lines["id"] == row["id"]]

            if not order_lines_dummy.empty:
                order_lines_dummy["productId"] = order_lines_dummy["productId"].astype("int64")
                # Checks if the order lines has valid product ids
                lines = []

                for j, row2 in order_lines_dummy.iterrows():
                    lines.append(
                        {
                            "quantity": row2["quantity"],
                            "subtotalValue": row2["subtotalValue"],
                            "productId": row2["productId"],
                        }
                    )

                payload = json.dumps(
                    {
                        "data": {
                            "type": "sellOrders",
                            "attributes": {
                                "orderLines": lines,
                                "remoteId": row["id"],
                                "completed": row["completed"] + "Z",
                                "placed": row["placed"] + "Z",
                                "totalValue": row["totalValue"],
                                "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                            },
                        }
                    }
                )
            else:
                # There are no lines, so we are not sending the order
                continue

            headers = {
                "Content-Type": "application/vnd.api+json",
                "Authorization": f"Bearer {auth.access_token()}",
            }

            print(f"POST {url} payload: [{payload}]")
            response = auth._request("POST", url=url, headers=headers, data=payload)

            if response.status_code in [200, 201]:
                print(f"POST SUCCESSFUL")
                print(f"STATUS CODE {response.status_code}")
                new_orders.loc[i, "optiply_id"] = str(response.json()["data"]["id"])
            else:
                print(f"STATUS CODE {response.status_code}")
                raise Exception(response.text)
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out orders without 'optiply_id' (Non posted records)
        new_orders = new_orders[~new_orders["optiply_id"].isna()]
        # Snapshotting orders
        orders = snapshot_records(new_orders, "orders", SNAPSHOT_DIR, pk="id")


### Define update_orders according to a list of "Cancelled" statuses
if update_orders is not None:
    # Set list of possible cancelled statuses
    cancelled_status = [
        "cancelled",
        "refunded",
        "failed"
    ]

    # Create cancelled_mask with orders where status is in cancelled_status list
    cancelled_mask = update_orders["status"].isin(cancelled_status)
    update_orders["status"][cancelled_mask] = "cancelled"

### Deleting Cancelled Orders
if update_orders is not None:

    update_orders_ = update_orders[update_orders["status"] == "cancelled"]
    update_orders_ = update_orders_[~update_orders_["optiply_id"].isna()]

    for i, row in update_orders_.iterrows():

        url = f"https://api.optiply.com/v1/sellOrders/{int(row['optiply_id'])}?accountId={api_creds['account_id']}"

        headers = {
            "Content-Type": "application/vnd.api+json",
            "Authorization": f"Bearer {auth.access_token()}",
        }

        print(f"DELETE {url}")
        response = auth._request("DELETE", url=url, headers=headers)

        if response.status_code in [200, 201, 204]:
            print(f"DELETE SUCCESSFUL")
            print(f"STATUS CODE {response.status_code}")
            # print(response.text)
        elif response.status_code in [404]:
            print(f"RESOURCE NOT FOUND")
            print(f"STATUS CODE {response.status_code}")
            print(response.text)
            print("Skipping Deletion")
        else:
            print(f"STATUS CODE {response.status_code}")
            raise Exception(response.text)
    update_orders_["optiply_id"] = None
    orders = delete_from_snapshot(update_orders_, "orders", SNAPSHOT_DIR, pk="id")

### Deleting Deleted Orders
orders_snapshot = get_snapshot("orders", SNAPSHOT_DIR)

if state_json is not None and orders_snapshot is not None:

    # removing any non numeric string from orders_snapshot['id']
    orders_snapshot = orders_snapshot[orders_snapshot["id"].astype(str).str.isnumeric()]

    orders_snapshot["id"] = orders_snapshot["id"].astype(int)
    orders_snapshot = orders_snapshot[~orders_snapshot["optiply_id"].isna()]

    # Gets the deleted order if from the state
    order_id = state_json.get("id")

    # list the delted orders
    delete_orders = orders_snapshot[orders_snapshot["id"].isin([order_id])]

    if not delete_orders.empty:
        for i, row in delete_orders.iterrows():
            # Preparing the URL
            url = f"https://api.optiply.com/v1/sellOrders/{int(row['optiply_id'])}?accountId={api_creds['account_id']}"

            # Preparing Auth Headers
            headers = {
                "Content-Type": "application/vnd.api+json",
                "Authorization": f"Bearer {auth.access_token()}",
            }

            print(f"DELETE {url}")
            response = auth._request("DELETE", url=url, headers=headers)
            if response.status_code in [200, 201, 204]:
                print(f"DELETE SUCCESSFUL")
                print(f"STATUS CODE {response.status_code}")
                # print(response.text)
            else:
                print(f"STATUS CODE {response.status_code}")
                raise Exception(response.text)
        orders = delete_from_snapshot(delete_orders, "orders", SNAPSHOT_DIR, pk="id")

        # If the id was matched in the products table, then the state will be None, so
        # it does not tries to delete an order with the same id
        # Not the best way to handle this.
        # If the Id exists for both we're assuming that the product should always be deleted.
        state_json = None

# # Raise an error if no product or order is foung
# if state_json is not None:
#     raise Exception("DELETION ERROR: No product or order found in the snapshot to delte.")
