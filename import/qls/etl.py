import json
import os
import gluestick as gs
import numpy as np
import pandas as pd
import datetime

from utils.auth import OptiplyAuthenticator
from utils.tools import get_snapshot, snapshot_records
from ast import literal_eval

# standard directory for hotglue
ROOT_DIR = os.environ.get("ROOT_DIR", ".")
INPUT_DIR = f"{ROOT_DIR}/sync-output/"
OUTPUT_DIR = f"{ROOT_DIR}/etl-output/"
SNAPSHOT_DIR = f"{ROOT_DIR}/snapshots/"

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

# commenting this out, pending to confirm if Optiply wants this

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

###functions
input = gs.Reader(INPUT_DIR)

def integer_converter(value):
    try:
        return str(value.split(".")[0])
    except:
        return ""

def extract_decimals(value):
    return value.replace("Decimal", "")

# Check numbers and round to 2 decimal
# Used for product.price, supplierProduct.price
def round_to_2(value):
    if pd.isna(value) or not value or not str(value).replace(".", "").isnumeric():
        return 0
    else:
        return round(float(value), 2)

# Concatenate columns - Used to compare product changes
def concat_columns(df, columns, sep='_|_'):
    # Select the specified columns and convert them to strings
    selected = df[columns].astype(str)
    
    # Concatenate the selected columns for each row
    concatenated = selected.apply(lambda x: sep.join(x), axis=1)
    return concatenated
# Concatenate columns - Used to compare product changes
def concat_columns(df, columns, sep='_|_'):
    # Select the specified columns and convert them to strings
    selected = df[columns].astype(str)
    
    # Concatenate the selected columns for each row
    concatenated = selected.apply(lambda x: sep.join(x), axis=1)
    return concatenated

###
products = input.get("products", dtype="object")

if products is not None:
    # Keeping only relevant columns
    products = products[
        [
            "modified",
            "name",
            "id",
            "suppliers",
            "sku",
            "price_store",
            "amount_available",
            "ean",  
            "ean",  
        ]
    ]

    products = products.rename(
        columns={
            "name": "name",
            "id": "articleCode",
            "amount_available": "stockLevel",
            "ean": "eanCode",
            "modified": "updated_at",
            "sku": "skuCode",
        }
    )

    #copy amount_available to new column stockQLS
    products["stockLevel"] = products["stockLevel"].apply(round_to_2)
    products["stockQLS"] = products["stockLevel"]
    products["price"] = products["price_store"].apply(round_to_2)
    products["eanCode"] = products["eanCode"].apply(integer_converter)
    products["eanCode"] = products["eanCode"].astype(str)
    products["eanCode"] = products["eanCode"].astype(str)
    products["skuCode"] = products["skuCode"].fillna("")
    products["eanCode"] = products["eanCode"].fillna("")
    products["unlimitedStock"] = False
else:
    products = pd.DataFrame(
        columns=[
            "articleCode",
            "name",
            "stockLevel",
            "stockQLS",
            "price",
            "eanCode",
            "skuCode",
            "unlimitedStock",
            "updated_at",
        ]
    )

#import backorders
backorders = input.get("backorders", dtype="object")
prod_missing = None
prod_exists = None

if backorders is not None and products is not None:
    backorders = gs.explode_json_to_rows(backorders, "product")
    backorders = backorders[
        [
            "amount",
            "product.id"
        ]
    ]
    backorders["product.id"] = backorders["product.id"].astype(str)
    products["articleCode"] = products["articleCode"].astype(str)
    ###
    maska = backorders["product.id"].isin(list(products["articleCode"]))

    # Applying the Mask
    prod_missing = backorders[~maska]
    prod_exists = backorders[maska]
    del maska
    del backorders

if products is not None and prod_exists is not None:
    #convert amount and stocklevel to int
    products["stockQLS"] = products["stockQLS"].astype(int)
    prod_exists["amount"] = prod_exists["amount"].astype(int)
    #for each row in prod_exists, subtract the amount to the stocklevel of the product comaring the strings in the articleCode column and the product.id column
    for index, row in prod_exists.iterrows():
        products.loc[products["articleCode"] == row["product.id"], "stockLevel"] = products["stockQLS"] - row["amount"]

    del prod_exists
if backorders is not None and products is not None:
    backorders = gs.explode_json_to_rows(backorders, "product")
    backorders = backorders[
        [
            "amount",
            "product.id"
        ]
    ]
    backorders["product.id"] = backorders["product.id"].astype(str)
    products["articleCode"] = products["articleCode"].astype(str)
    ###
    maska = backorders["product.id"].isin(list(products["articleCode"]))

    # Applying the Mask
    prod_missing = backorders[~maska]
    prod_exists = backorders[maska]
    del maska
    del backorders

if products is not None and prod_exists is not None:
    #convert amount and stocklevel to int
    products["stockQLS"] = products["stockQLS"].astype(int)
    prod_exists["amount"] = prod_exists["amount"].astype(int)
    #for each row in prod_exists, subtract the amount to the stocklevel of the product comaring the strings in the articleCode column and the product.id column
    for index, row in prod_exists.iterrows():
        products.loc[products["articleCode"] == row["product.id"], "stockLevel"] = products["stockQLS"] - row["amount"]

    del prod_exists

products_snapshot = get_snapshot("products", SNAPSHOT_DIR)
if products_snapshot is not None:
    #create column stockQLS and copy stockLevel if it doesn't exist
    if "stockQLS" not in products_snapshot.columns:
        products_snapshot["stockQLS"] = products_snapshot["stockLevel"]
    #create column stockQLS and copy stockLevel if it doesn't exist
    if "stockQLS" not in products_snapshot.columns:
        products_snapshot["stockQLS"] = products_snapshot["stockLevel"]
    products_snapshot["articleCode"] = products_snapshot["articleCode"].astype(str)
    #check if concat_attributes exists in products_snapshot and if it doesn't, create it empty
    if "concat_attributes" not in products_snapshot.columns:
        products_snapshot["concat_attributes"] = ""

    #check if concat_attributes is nan in any row and if it is, replace it with a string containing info from columns "price","name","skuCode","stockLevel","articleCode","eanCode" using _|_ as separator
    products_snapshot["concat_attributes"] = products_snapshot["concat_attributes"].fillna(products_snapshot[["price","name","skuCode","stockLevel","articleCode","eanCode"]].astype(str).agg('_|_'.join, axis=1))

#concat prod_missing and products_snapshot info left join
if products is not None and prod_missing is not None and products_snapshot is not None:
    prod_missing = prod_missing.merge(products_snapshot, left_on="product.id", right_on="articleCode", how="left")
    #delete any rows where articleCode is nan
    prod_missing = prod_missing[prod_missing["articleCode"].notna()]
    prod_missing["stockQLS"] = prod_missing["stockQLS"].astype(int)
    prod_missing["amount"] = prod_missing["amount"].astype(int)
    prod_missing["stockLevel"] = prod_missing["stockLevel"].astype(int)
    prod_missing["stockLevel"] = prod_missing["stockQLS"] - prod_missing["amount"]
    prod_missing = prod_missing[
        [
            "name",
            "articleCode",
            "suppliers",
            "skuCode",
            "price_store",
            "stockLevel",
            "eanCode",
            "price",
            "unlimitedStock",
            "stockQLS"
        ]
    ]

    products = pd.concat([products, prod_missing], ignore_index=True)
    del prod_missing

if products_snapshot is not None:

    df_temp = products_snapshot
    df_temp = df_temp[df_temp["stockLevel"] != df_temp["stockQLS"]]
    df_temp["articleCode"] = df_temp["articleCode"].astype(str)
    if products is not None:
        products["articleCode"] = products["articleCode"].astype(str)
        reset_stock = df_temp[~df_temp["articleCode"].isin(list(products["articleCode"]))]
    else:
        reset_stock = df_temp
    
    del df_temp
    reset_stock = reset_stock[
        [
            "name",
            "articleCode",
            "suppliers",
            "skuCode",
            "price_store",
            "stockLevel",
            "eanCode",
            "price",
            "unlimitedStock",
            "stockQLS"
        ]
    ]

    #copy value of stockQLS to stockLevel
    reset_stock["stockLevel"] = reset_stock["stockQLS"]
    #concat products and reset_stock info left join
    products = pd.concat([products, reset_stock], ignore_index=True)
    del reset_stock
    
    #check if concat_attributes exists in products_snapshot and if it doesn't, create it empty
    if "concat_attributes" not in products_snapshot.columns:
        products_snapshot["concat_attributes"] = ""

    #check if concat_attributes is nan in any row and if it is, replace it with a string containing info from columns "price","name","skuCode","stockLevel","articleCode","eanCode" using _|_ as separator
    products_snapshot["concat_attributes"] = products_snapshot["concat_attributes"].fillna(products_snapshot[["price","name","skuCode","stockLevel","articleCode","eanCode"]].astype(str).agg('_|_'.join, axis=1))

#concat prod_missing and products_snapshot info left join
if products is not None and prod_missing is not None and products_snapshot is not None:
    prod_missing = prod_missing.merge(products_snapshot, left_on="product.id", right_on="articleCode", how="left")
    #delete any rows where articleCode is nan
    prod_missing = prod_missing[prod_missing["articleCode"].notna()]
    prod_missing["stockQLS"] = prod_missing["stockQLS"].astype(int)
    prod_missing["amount"] = prod_missing["amount"].astype(int)
    prod_missing["stockLevel"] = prod_missing["stockLevel"].astype(int)
    prod_missing["stockLevel"] = prod_missing["stockQLS"] - prod_missing["amount"]
    prod_missing = prod_missing[
        [
            "name",
            "articleCode",
            "suppliers",
            "skuCode",
            "price_store",
            "stockLevel",
            "eanCode",
            "price",
            "unlimitedStock",
            "stockQLS"
        ]
    ]

    products = pd.concat([products, prod_missing], ignore_index=True)
    del prod_missing

if products_snapshot is not None:

    df_temp = products_snapshot
    df_temp = df_temp[df_temp["stockLevel"] != df_temp["stockQLS"]]
    df_temp["articleCode"] = df_temp["articleCode"].astype(str)
    if products is not None:
        products["articleCode"] = products["articleCode"].astype(str)
        reset_stock = df_temp[~df_temp["articleCode"].isin(list(products["articleCode"]))]
    else:
        reset_stock = df_temp
    
    del df_temp
    reset_stock = reset_stock[
        [
            "name",
            "articleCode",
            "suppliers",
            "skuCode",
            "price_store",
            "stockLevel",
            "eanCode",
            "price",
            "unlimitedStock",
            "stockQLS"
        ]
    ]

    #copy value of stockQLS to stockLevel
    reset_stock["stockLevel"] = reset_stock["stockQLS"]
    #concat products and reset_stock info left join
    products = pd.concat([products, reset_stock], ignore_index=True)
    del reset_stock
    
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
            products_snapshot[["articleCode", "updated_at_old", "optiply_id", "concat_attributes"]],
            products_snapshot[["articleCode", "updated_at_old", "optiply_id", "concat_attributes"]],
            how="left",
            on="articleCode",
        )
    else:
        # If no updateble products are given, then this should be none
        update_products = None
else:
    new_products = products
    update_products = None

if update_products is not None:
    update_products["concat_new_attributes"] = concat_columns(
        update_products,
        [
            "price",
            "name",
            "skuCode",
            "stockLevel",
            "articleCode",
            "eanCode"
        ]
    )

    #delete line where concat_new_attributes is equal to concat_attributes
    update_products = update_products[update_products["concat_new_attributes"] != update_products["concat_attributes"]]

    #delete columns concat_attributes and rename concat_new_attributes to concat_attributes
    update_products = update_products.drop(columns=["concat_attributes"])
    update_products = update_products.rename(columns={"concat_new_attributes": "concat_attributes"})

    #set updated_at to now
    update_products["updated_at"] = datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
if update_products is not None:
    update_products["concat_new_attributes"] = concat_columns(
        update_products,
        [
            "price",
            "name",
            "skuCode",
            "stockLevel",
            "articleCode",
            "eanCode"
        ]
    )

    #delete line where concat_new_attributes is equal to concat_attributes
    update_products = update_products[update_products["concat_new_attributes"] != update_products["concat_attributes"]]

    #delete columns concat_attributes and rename concat_new_attributes to concat_attributes
    update_products = update_products.drop(columns=["concat_attributes"])
    update_products = update_products.rename(columns={"concat_new_attributes": "concat_attributes"})

    #set updated_at to now
    update_products["updated_at"] = datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")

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
            #replace Nan in eanCode with null
            if pd.isnull(row["eanCode"]):
                row["eanCode"] = None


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
                            "eanCode":row["eanCode"],
                            "unlimitedStock": row["unlimitedStock"],
                            "remoteId": row["articleCode"],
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
            new_products_.loc[i, "optiply_id"] = str(response.json()["data"]["id"])
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out products without 'optiply_id' (Non posted records)
        new_products_ = new_products_[~new_products_["optiply_id"].isna()]

        #force price to float with 2 decimals
        new_products_["price"] = new_products_["price"].astype(float).round(2)
        new_products_["concat_attributes"] = concat_columns(
            new_products_,
            [
            "price",
            "name",
            "skuCode",
            "stockLevel",
            "articleCode",
            "eanCode"
            ]
        )


        #force price to float with 2 decimals
        new_products_["price"] = new_products_["price"].astype(float).round(2)
        new_products_["concat_attributes"] = concat_columns(
            new_products_,
            [
            "price",
            "name",
            "skuCode",
            "stockLevel",
            "articleCode",
            "eanCode"
            ]
        )

        snapshot_records(new_products_, "products", SNAPSHOT_DIR, pk="articleCode")
        del new_products_
        products = get_snapshot("products", SNAPSHOT_DIR)

if update_products is not None:

    update_products = update_products[~update_products["optiply_id"].isna()]

    # Iterating produtcs
    for i, row in update_products.iterrows():

        product_optiplyId = int(row['optiply_id'])


        # Preparing the URL
        url = f"https://api.optiply.com/v1/products/{product_optiplyId}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

        #replace Nan in eanCode with null
        if pd.isnull(row["eanCode"]):
            row["eanCode"] = ""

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
    snapshot_records(update_products, "products", SNAPSHOT_DIR, pk="articleCode")
    products = get_snapshot("products", SNAPSHOT_DIR)

products_snapshot = get_snapshot("products", SNAPSHOT_DIR)

###beginning of orders
###beginning of orders
orders = input_data.get("orders")
sell_order_lines = input_data.get("sell_orders_by_id")
products = get_snapshot("products", SNAPSHOT_DIR)
if orders is not None:

    orders = orders[["created", "modified", "id", "cancelled"]]
    orders = orders.rename(columns={"modified": "updatedAt", "created": "createdAt"})
    sell_order_lines = sell_order_lines[["id", "products", "total_price"]]
    sell_order_lines = sell_order_lines.rename(columns={"id": "orderId", "total_price": "totalValue"})
    sell_order_lines["totalValue"] = sell_order_lines["totalValue"].fillna(0)

    orders = orders.merge(sell_order_lines, how="left", left_on="id", right_on="orderId")
    orders["products"] = orders["products"].fillna("[]")
    orders = orders[orders['products'] != "[]"]
    orders["cancelled"] = orders["cancelled"].fillna("")

    if not orders.empty:
        order_lines_copy = orders.copy()
        order_lines_copy = gs.explode_json_to_rows(order_lines_copy, "products")
        order_lines_copy = order_lines_copy[
            [
                "id",
                "products.product.id",
                "products.product.price_store",
                "products.product.amount_total",
                "products.product.name",
                "products.product.sku",
                "products.product.ean",
                "products.amount_ordered",
            ]
        ]

        order_lines_copy = order_lines_copy.rename(
            columns={
                "products.amount_ordered": "quantity",
                "products.product.id": "articleCode",
                "products.product.price_store": "price_store",
                "products.product.amount_total": "stockLevel",
                "products.product.name": "name",
                "products.product.sku": "skuCode",
                "products.product.ean": "eanCode",
            }
        )
        order_lines_copy["eanCode"] = order_lines_copy["eanCode"].apply(integer_converter)
        order_lines_copy["eanCode"] = order_lines_copy["eanCode"].fillna("")
        order_lines_copy["price_store"] = order_lines_copy["price_store"].fillna(0)
        order_lines_copy["quantity"] = order_lines_copy["quantity"].fillna(0)

        products = products[["articleCode", "optiply_id"]].rename(columns={"optiply_id": "product_optiply_id"})

        order_lines_copy = order_lines_copy.merge(
            products[["articleCode", "product_optiply_id"]],
            how="left",
            on="articleCode",
        )

        order_lines_copy["product_optiply_id"] = order_lines_copy["product_optiply_id"].fillna("")

sell_orders_lines_snapshot = get_snapshot("sell_orders_lines", SNAPSHOT_DIR)
        
orders_snapshot = get_snapshot("orders", SNAPSHOT_DIR)

if orders_snapshot is not None:
    orders_snapshot["id"] = orders_snapshot["id"].astype(str)

if orders_snapshot is not None and orders is not None:

    # mask to filter in/out the orders present on the snapshot
    orders["id"] = orders["id"].astype(str)
    mask = orders["id"].isin(list(orders_snapshot["id"]))

    # Applying the Mask
    new_orders = orders[~mask]
    new_orders = new_orders[new_orders["cancelled"] == ""]

    update_orders = orders[mask]

    del mask

    deleted_sell_orders = update_orders[update_orders["cancelled"] != ""]

    # If there are updatable orders check the date modified
    # and filter it by it
    if not update_orders.empty:
        orders_snapshot["updated_at_old"] = pd.to_datetime(
            orders_snapshot["updatedAt"], utc=True
        )
        update_orders["updated_at"] = pd.to_datetime(
            update_orders["updatedAt"], utc=True
        )

        update_orders = update_orders.merge(
            orders_snapshot[["updated_at_old", "optiply_id", "id"]],
            how="left",
            on="id",
        )
    else:
        # If no updateble orders are given, then this should be none
        update_orders = None

    # If there are updatable orders check the date modified
    # and filter it by it
    if not deleted_sell_orders.empty:
        deleted_sell_orders = deleted_sell_orders.merge(
            orders_snapshot[["optiply_id", "id"]],
            how="left",
            on="id",
        )
    else:
        # If no updateble orders are given, then this should be none
        deleted_sell_orders = None
else:
    if orders is not None:
        new_orders = orders[orders["cancelled"] == ""]
    else:
        new_orders = orders
    update_orders = None
    deleted_sell_orders = None

## If the state id is in the new_orders table, then discart it!

if (
    state_json is not None
    and new_orders is not None
    and new_orders["id"].isin([state_json.get("id")]).sum() > 0
):
    state_json = None

if new_orders is not None:
    # Preparing the URL

    new_orders_ = new_orders.copy()
    new_orders_ = new_orders_.reset_index()
    url = f"https://api.optiply.com/v1/sellOrders?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    new_orders_["optiply_id"] = None
    # Iterating new_orders
    try:
        for i, row in new_orders_.iterrows():

            order_lines_dummy = order_lines_copy[order_lines_copy["id"] == row["id"]]
            
            lines = []

            for j, row2 in order_lines_dummy.iterrows():

                if not row2["product_optiply_id"]:
                    try:

                        #replace Nan in eanCode with null
                        if pd.isnull(row["eanCode"]):
                            row["eanCode"] = ""
                        # preparing payload for products
                        payload = json.dumps(
                            {
                                "data": {
                                    "type": "products",
                                    "attributes": {
                                        "price": row2["price_store"],
                                        "name": row2["name"],
                                        "skuCode": row2["skuCode"],
                                        "stockLevel": int(row2["stockLevel"]),
                                        "articleCode": row2["articleCode"],
                                        "eanCode": row2["eanCode"],
                                        "unlimitedStock": False,
                                        #"remoteId": row2["articleCode"],
                                        #"remoteId": row2["articleCode"],
                                        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                            "%Y-%m-%dT%H:%M:%SZ"
                                        ),
                                    },
                                }
                            }
                        )

                        # Request to create the product
                        products_url = f"https://api.optiply.com/v1/products?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"
                        response = auth._request("POST", url=products_url, data=payload)
                        product_data_json = response.json()
                        product_id = product_data_json["data"]["id"]
                        row_snapshot = row2.copy()
                        row_snapshot["optiply_id"] = product_id
                        row_snapshot = row_snapshot[["articleCode", "price_store", "stockLevel", "name", "skuCode", "eanCode", "quantity", "optiply_id"]]
                        row_snapshot = row_snapshot.to_frame().transpose()
                    except:
                        raise Exception(
                            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
                        )
                    finally:
                        snapshot_records(
                            row_snapshot, "products", SNAPSHOT_DIR, pk="articleCode"
                        )
                        products = get_snapshot("products", SNAPSHOT_DIR)
                        products_snapshot = get_snapshot("products", SNAPSHOT_DIR)
                else:
                    product_id = row2["product_optiply_id"]

                lines.append(
                    {
                        "subtotalValue": float(row2["price_store"]),
                        "productId": int(product_id),
                        "quantity": int(row2["quantity"]),
                        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                            "%Y-%m-%dT%H:%M:%SZ"
                        ),
                    }
                )

            # preparing payload for orders
            payload = json.dumps(
                {
                    "data": {
                        "type": "sellOrders",
                        "attributes": {
                            "placed": row["createdAt"].split("+")[0] + "Z",
                            "totalValue": float(row["totalValue"]),
                            "remoteId": row["id"],
                            "orderLines": lines,
                            "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                "%Y-%m-%dT%H:%M:%SZ"
                            ),
                        },
                    }
                }
            )

            # Request to create the order
            response = auth._request("POST", url=url, data=payload)

            # Keeping the data for the new orders
            new_orders_.loc[i, "optiply_id"] = str(response.json()["data"]["id"])
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out orders without 'optiply_id' (Non posted records)
        new_orders_ = new_orders_[~new_orders_["optiply_id"].isna()]
        snapshot_records(new_orders_, "orders", SNAPSHOT_DIR, pk="id")
        del new_orders_
        orders = get_snapshot("orders", SNAPSHOT_DIR)

deleted_sell_orders_snapshot = get_snapshot("deleted_sell_orders", SNAPSHOT_DIR)
if deleted_sell_orders is not None:
    deleted_sell_orders["id"] = deleted_sell_orders["id"].astype(str)
    if deleted_sell_orders_snapshot is not None:
        deleted_sell_orders_snapshot["id"] = deleted_sell_orders_snapshot["id"].astype(str)
        mask = deleted_sell_orders["optiply_id"].isin(list(deleted_sell_orders_snapshot["optiply_id"]))
        # Applying the Mask
        deleted_sell_orders = deleted_sell_orders[~mask]
        del mask

    # Iterating produtcs
    for i, row in deleted_sell_orders.iterrows():

        sell_order_id = int(row['optiply_id'])
        # Preparing the URL
        url = f"https://api.optiply.com/v1/sellOrders/{sell_order_id}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

         # Send the updated product
        response = auth._request("DELETE", url=url)

    # Creating a snapshot of the deleted sell_orders table 
    snapshot_records(deleted_sell_orders, "deleted_sell_orders", SNAPSHOT_DIR, pk="id")

    deleted_sell_orders = get_snapshot("deleted_sell_orders", SNAPSHOT_DIR)

deleted_sell_orders_snapshot = get_snapshot("deleted_sell_orders", SNAPSHOT_DIR)

## suppliers

suppliers = input_data.get("suppliers")

if suppliers is not None:
    # Keeping only relevant columns
    suppliers = suppliers[["name", "id"]]

suppliers_snapshot = get_snapshot("suppliers", SNAPSHOT_DIR)
if suppliers_snapshot is not None:
    suppliers_snapshot["id"] = suppliers_snapshot["id"].astype(str)

if suppliers_snapshot is not None and suppliers is not None:

    # mask to filter in/out the suppliers present on the snapshot
    suppliers["id"] = suppliers["id"].astype(str)
    mask = suppliers["id"].isin(list(suppliers_snapshot["id"]))

    # Applying the Mask
    new_suppliers = suppliers[~mask]
    update_suppliers = suppliers[mask]

    del mask

    # If there are updatable suppliers
    if not update_suppliers.empty:

        update_suppliers = update_suppliers.merge(
            suppliers_snapshot[["id", "optiply_id"]],
            how="left",
            on="id",
        )
    else:
        # If no updateble suppliers are given, then this should be none
        update_suppliers = None
else:
    new_suppliers = suppliers
    update_suppliers = None


## If the state id is in the new_suppliers table, then discart it!

if (
    state_json is not None
    and new_suppliers is not None
    and new_suppliers["id"].isin([state_json.get("id")]).sum() > 0
):
    state_json = None

if new_suppliers is not None:
    # Preparing the URL

    new_suppliers_ = new_suppliers.copy()
    new_suppliers_ = new_suppliers_.reset_index()
    url = f"https://api.optiply.com/v1/suppliers?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    new_suppliers_["optiply_id"] = None
    # Iterating new_suppliers
    try:
        for i, row in new_suppliers_.iterrows():

            # preparing payload for suppliers
            payload = json.dumps(
                {
                    "data": {
                        "type": "suppliers",
                        "attributes": {
                            "name": row["name"],
                            "remoteId": row["id"],
                            "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                "%Y-%m-%dT%H:%M:%SZ"
                            ),
                        },
                    }
                }
            )

            # Request to create the product
            response = auth._request("POST", url=url, data=payload)

            # Keeping the data for the new suppliers
            new_suppliers_.loc[i, "optiply_id"] = str(response.json()["data"]["id"])
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out suppliers without 'optiply_id' (Non posted records)
        new_suppliers_ = new_suppliers_[~new_suppliers_["optiply_id"].isna()]
        snapshot_records(new_suppliers_, "suppliers", SNAPSHOT_DIR, pk="id")
        del new_suppliers_
        suppliers = get_snapshot("suppliers", SNAPSHOT_DIR)

if update_suppliers is not None:

    update_suppliers = update_suppliers[~update_suppliers["optiply_id"].isna()]

    # Iterating suppliers
    for i, row in update_suppliers.iterrows():
        optiply_id = int(row["optiply_id"])

        # Preparing the URL
        url = f"https://api.optiply.com/v1/suppliers/{optiply_id}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

        # preparing payload
        payload = json.dumps(
            {
                "data": {
                    "type": "suppliers",
                    "attributes": {
                        "name": row["name"],
                        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                "%Y-%m-%dT%H:%M:%SZ"
                        ),
                    },
                }
            }
        )

        # Send the updated supplier
        response = auth._request("PATCH", url=url, data=payload)

    # Appending product information on optiply_supplier table
    snapshot_records(update_suppliers, "suppliers", SNAPSHOT_DIR, pk="id")

    suppliers = get_snapshot("suppliers", SNAPSHOT_DIR)

suppliers_snapshot = get_snapshot("suppliers", SNAPSHOT_DIR)

## supplier_products

supplier_products = input.get("supplier_products", dtype="object")

if supplier_products is not None:
    # Keeping only relevant columns

    if "suppliers" in supplier_products:
        supplier_products = supplier_products[
            [
                "name",
                "id",
                "sku",
                "price_cost",
                "ean",
                "product_master_cartons",
                "suppliers",
                "amount_total",
            ]
        ]

        # EFiltering rows without supplier
        supplier_products = supplier_products[supplier_products['suppliers'] != "[]"]
        if not len(supplier_products):
            supplier_products["supplierName"] = ""
            supplier_products["supplierId"] = ""
        else:
            supplier_products = gs.explode_json_to_rows(supplier_products, "suppliers")
            supplier_products = supplier_products.rename(
            columns={
                "suppliers.name": "supplierName",
                "suppliers.id": "supplierId"
            })

        supplier_products = supplier_products[
            [
                "name",
                "id",
                "sku",
                "price_cost",
                "ean",
                "amount_total",
                "supplierName",
                "supplierId",
                "product_master_cartons"
            ]
        ]

        supplier_products = supplier_products.rename(
            columns={
                "id": "articleCode",
                "sku": "skuCode",
                "ean": "eanCode",
                "price_cost": "price",
                "amount_total": "stockLevel",
            }
        )

        supplier_products["eanCode"] = supplier_products["eanCode"].apply(integer_converter)
        supplier_products["skuCode"] = supplier_products["skuCode"].fillna("")
        supplier_products["eanCode"] = supplier_products["eanCode"].fillna("")
        supplier_products["price"] = supplier_products["price"].fillna(0)
        supplier_products["stockLevel"] = supplier_products["stockLevel"].fillna(0)

supplier_products_snapshot = get_snapshot("supplier_products", SNAPSHOT_DIR)

if supplier_products_snapshot is not None:
    supplier_products_snapshot["articleCode"] = supplier_products_snapshot[
        "articleCode"
    ].astype(str)

if supplier_products_snapshot is not None and supplier_products is not None:

    # mask to filter in/out the supplier_products present on the snapshot
    supplier_products["articleCode"] = supplier_products["articleCode"].astype(str)
    mask = supplier_products["articleCode"].isin(
        list(supplier_products_snapshot["articleCode"])
    )

    # Applying the Mask
    new_supplier_products = supplier_products[~mask]
    update_supplier_products = supplier_products[mask]

    del mask

    # If there are updatable supplier_products check the date modified
    # and filter it by it
    if not update_supplier_products.empty:
        update_supplier_products = update_supplier_products.merge(
            supplier_products_snapshot[["articleCode", "optiply_id"]],
            how="left",
            on="articleCode",
        )
    else:
        # If no updateble supplier_products are given, then this should be none
        update_supplier_products = None
else:
    new_supplier_products = supplier_products
    update_supplier_products = None


## If the state id is in the new_supplier_products table, then discart it!

if (
    state_json is not None
    and new_supplier_products is not None
    and new_supplier_products["articleCode"].isin([state_json.get("articleCode")]).sum()
    > 0
):
    state_json = None

if new_supplier_products is not None:
    # Preparing the URL

    new_supplier_products_ = new_supplier_products.copy()
    new_supplier_products_ = new_supplier_products_.reset_index()
    url = f"https://api.optiply.com/v1/supplierProducts?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    new_supplier_products_["optiply_id"] = None
    # Iterating supplier_products
    try:
        for i, row in new_supplier_products_.iterrows():

            # Check if the row has supplier
            if not row["supplierName"]:
                print(f"DEBUG - Product without supplier")
                continue

            else:
                # 1 - Check if the product exists
                product_data = auth._request(
                    "GET",
                    url="https://api.optiply.com/v1/products",
                    params={"filter[articleCode]": row["articleCode"]},
                )

                product_data_json = product_data.json()

                if len(product_data_json["data"]):
                    product_id = product_data_json["data"][0]["id"]
                else:
                    try:
                        #replace Nan in eanCode with null
                        if pd.isnull(row["eanCode"]):
                            row["eanCode"] = ""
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
                                        "unlimitedStock": False,
                                        #"remoteId": row["articleCode"],
                                        #"remoteId": row["articleCode"],
                                        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                            "%Y-%m-%dT%H:%M:%SZ"
                                        ),
                                    },
                                }
                            }
                        )

                        # Request to create the product
                        url = f"https://api.optiply.com/v1/products?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"
                        response = auth._request("POST", url=url, data=payload)
                        product_data_json = response.json()
                        product_id = product_data_json["data"]["id"]
                    except:
                        raise Exception(
                            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
                        )
                    finally:
                        # Filter out products without 'optiply_id' (Non posted records)
                        snapshot_records(
                            new_products, "products", SNAPSHOT_DIR, pk="articleCode"
                        )
                        products = get_snapshot("products", SNAPSHOT_DIR)
                        products_snapshot = get_snapshot("products", SNAPSHOT_DIR)

                # 2 - Check if supplier exists
                supplier_data = auth._request(
                    "GET",
                    url="https://api.optiply.com/v1/suppliers",
                    params={"filter[name]": row["supplierName"]},
                )

                supplier_data_json = supplier_data.json()
                # If no supplier found for row['name'] -> skip row

                if len(supplier_data_json["data"]):
                    supplier_id = supplier_data_json["data"][0]["id"]
                else:
                    try:
                        # Preparing the URL
                        url = f"https://api.optiply.com/v1/suppliers?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

                        # preparing payload
                        payload = json.dumps(
                            {
                                "data": {
                                    "type": "suppliers",
                                    "attributes": {
                                        "name": row["supplierName"],
                                        "remoteId": row["supplierId"],
                                        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                            "%Y-%m-%dT%H:%M:%SZ"
                                        ),
                                    },
                                }
                            }
                        )
                        # Send the new supplier
                        response = auth._request("POST", url=url, data=payload)
                        supplier_data_json = response.json()
                        supplier_id =supplier_data_json["data"]["id"]

                    except:
                        raise Exception(
                            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
                        )

                    finally:
                        # Appending supplier information on optiply_supplier table
                        snapshot_records(
                            new_supplier_products, "suppliers", SNAPSHOT_DIR, pk="id"
                        )
                        suppliers = get_snapshot("suppliers", SNAPSHOT_DIR)
                        suppliers_snapshot = get_snapshot("suppliers", SNAPSHOT_DIR)


                # check if the combination of productId and supplierId exists
                supplier_product_existence = auth._request(
                    "GET",
                    url="https://api.optiply.com/v1/supplierProducts",
                    params={
                        "filter[productId]": product_id,
                        "filter[supplierId]": supplier_id,
                    },
                )

                optiply_supplier_product = supplier_product_existence.json()

                if not len(optiply_supplier_product["data"]):
                    # preparing payload for supplier_products

                    row_json = json.loads(row.to_json())
                            
                    if row_json["product_master_cartons"] != "[]":
                        #we choose the minimum amount value from the product_master_carton array as lotSize
                        product_master_carton = literal_eval(row_json["product_master_cartons"])
                        amounts = list(map(lambda product: product["amount"],product_master_carton))
                        lotSize = min(amounts) or 0  
                    else: 
                        lotSize = 0

                    if lotSize:
                        payload = json.dumps(
                            {
                                "data": {
                                    "type": "supplierProducts",
                                    "attributes": {
                                        "price": row["price"],
                                        "name": row["name"],
                                        "skuCode": row["skuCode"],
                                        "lotSize": int(lotSize),
                                        "articleCode": row["articleCode"],
                                        "eanCode": row["eanCode"],
                                        "productId": int(product_id),
                                        "supplierId": int(supplier_id),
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
                                    "type": "supplierProducts",
                                    "attributes": {
                                        "price": row["price"],
                                        "name": row["name"],
                                        "skuCode": row["skuCode"],
                                        "articleCode": row["articleCode"],
                                        "eanCode": row["eanCode"],
                                        "productId": int(product_id),
                                        "supplierId": int(supplier_id),
                                        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                            "%Y-%m-%dT%H:%M:%SZ"
                                        ),
                                    },
                                }
                            }
                        )
                    # Request to create the supplier_product
                    url = f"https://api.optiply.com/v1/supplierProducts?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"
                    response = auth._request("POST", url=url, data=payload)

                    # Keeping the data for the new supplier_products
                    new_supplier_products_.loc[i, "optiply_id"] = str(
                        response.json()["data"]["id"]
                    )
                else:
                    # Keeping the data for the new products
                    new_supplier_products_.loc[i, "optiply_id"] = str(
                        optiply_supplier_product["data"][0]["id"]
                    )
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out supplier_products without 'optiply_id' (Non posted records)
        new_supplier_products_ = new_supplier_products_[
            ~new_supplier_products_["optiply_id"].isna()
        ]
        snapshot_records(
            new_supplier_products_, "supplier_products", SNAPSHOT_DIR, pk="articleCode"
        )
        del new_supplier_products_
        supplier_products = get_snapshot("supplier_products", SNAPSHOT_DIR)

if update_supplier_products is not None:

    update_supplier_products = update_supplier_products[
        ~update_supplier_products["optiply_id"].isna()
    ]

    # Iterating produtcs
    for i, row in update_supplier_products.iterrows():

        # 1 - Check the supplierId and productId product exists
        product_data = auth._request(
            "GET",
            url="https://api.optiply.com/v1/supplierProducts",
            params={"filter[articleCode]": row["articleCode"]},
            params={"filter[articleCode]": row["articleCode"]},
        )

        product_data_json = product_data.json()
        
        if len(product_data_json["data"]):
            productId = product_data_json["data"][0]["id"]

            if productId and not row["supplierName"]:
                
                productId = int(productId)
                # Preparing the URL
                url = f"https://api.optiply.com/v1/supplierProducts/{productId}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

                # preparing payload
                payload = json.dumps(
                    {
                        "data": {
                            "type": "supplierProducts",
                            "attributes": {
                                "status": "disabled",
                                "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                    "%Y-%m-%dT%H:%M:%SZ"
                                ),
                            },
                        }
                    }
                )

                # Send the updated product
                response = auth._request("PATCH", url=url, data=payload)

            elif productId and row["supplierName"]:
                productId = int(productId)
                # Preparing the URL
                url = f"https://api.optiply.com/v1/supplierProducts/{productId}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

                # preparing payload

                row_json = json.loads(row.to_json())
                        
                if row_json["product_master_cartons"] != "[]":
                    #we choose the minimum amount value from the product_master_carton array as lotSize
                    product_master_carton = literal_eval(row_json["product_master_cartons"])
                    amounts = list(map(lambda product: product["amount"],product_master_carton))
                    lotSize = min(amounts) or 0  
                else: 
                    lotSize = 0
                
                if not lotSize:
                    optiply_id = row["optiply_id"]
                    old_supplier_product = auth._request(
                        "GET",
                        url=f"https://api.optiply.com/v1/supplierProducts/{optiply_id}",
                    )

                    old_lotSize = old_supplier_product.json()["data"]["attributes"]["lotSize"]
                    if old_lotSize:
                        lotSize = 1

                if lotSize:
                    payload = json.dumps(
                        {
                            "data": {
                                "type": "supplierProducts",
                                "attributes": {
                                    "price": row["price"],
                                    "name": row["name"],
                                    "skuCode": row["skuCode"],
                                    "lotSize": int(lotSize),
                                    "articleCode": row["articleCode"],
                                    "eanCode": row["eanCode"],
                                    "status": "enabled",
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
                                "type": "supplierProducts",
                                "attributes": {
                                    "price": row["price"],
                                    "name": row["name"],
                                    "skuCode": row["skuCode"],
                                    "articleCode": row["articleCode"],
                                    "eanCode": row["eanCode"],
                                    "status": "enabled",
                                    "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                        "%Y-%m-%dT%H:%M:%SZ"
                                    ),
                                },
                            }
                        }
                    )

                # Send the updated product
                response = auth._request("PATCH", url=url, data=payload)
            
            # Appending product information on optiply_supplier_products table
            snapshot_records(
                update_supplier_products, "supplier_products", SNAPSHOT_DIR, pk="articleCode"
            )

            supplier_products = get_snapshot("supplier_products", SNAPSHOT_DIR)
        else:
            try:
                # Check if the row has supplier
                if not row["supplierName"]:
                    print(f"DEBUG - Product without supplier")
                    continue

                else:
                    # 1 - Check if the product exists
                    product_data = auth._request(
                        "GET",
                        url="https://api.optiply.com/v1/products",
                        params={"filter[articleCode]": row["articleCode"]},
                    )

                    product_data_json = product_data.json()

                    if len(product_data_json["data"]):
                        product_id = product_data_json["data"][0]["id"]
                    else:
                        try:
                            #replace Nan in eanCode with null
                            if pd.isnull(row["eanCode"]):
                                row["eanCode"] = ""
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
                                            "unlimitedStock": False,
                                            #"remoteId": row["articleCode"],
                                            #"remoteId": row["articleCode"],
                                            "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                                "%Y-%m-%dT%H:%M:%SZ"
                                            ),
                                        },
                                    }
                                }
                            )

                            # Request to create the product
                            url = f"https://api.optiply.com/v1/products?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"
                            response = auth._request("POST", url=url, data=payload)
                            product_data_json = response.json()
                            product_id = product_data_json["data"]["id"]
                        except:
                            raise Exception(
                                f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
                            )
                        finally:
                            # Filter out products without 'optiply_id' (Non posted records)
                            snapshot_records(
                                new_products, "products", SNAPSHOT_DIR, pk="articleCode"
                            )
                            products = get_snapshot("products", SNAPSHOT_DIR)
                            products_snapshot = get_snapshot("products", SNAPSHOT_DIR)

                    # 2 - Check if supplier exists
                    supplier_data = auth._request(
                        "GET",
                        url="https://api.optiply.com/v1/suppliers",
                        params={"filter[name]": row["supplierName"]},
                    )

                    supplier_data_json = supplier_data.json()
                    # If no supplier found for row['name'] -> skip row

                    if len(supplier_data_json["data"]):
                        supplier_id = supplier_data_json["data"][0]["id"]
                    else:
                        try:
                            # Preparing the URL
                            url = f"https://api.optiply.com/v1/suppliers?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

                            # preparing payload
                            payload = json.dumps(
                                {
                                    "data": {
                                        "type": "suppliers",
                                        "attributes": {
                                            "name": row["supplierName"],
                                            "remoteId": row["supplierId"],
                                            "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                                "%Y-%m-%dT%H:%M:%SZ"
                                            ),
                                        },
                                    }
                                }
                            )
                            # Send the new supplier
                            response = auth._request("POST", url=url, data=payload)
                            supplier_data_json = response.json()
                            supplier_id =supplier_data_json["data"]["id"]

                        except:
                            raise Exception(
                                f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
                            )

                        finally:
                            # Appending supplier information on optiply_supplier table
                            snapshot_records(
                                update_supplier_products, "suppliers", SNAPSHOT_DIR, pk="id"
                            )
                            suppliers = get_snapshot("suppliers", SNAPSHOT_DIR)
                            suppliers_snapshot = get_snapshot("suppliers", SNAPSHOT_DIR)


                    # check if the combination of productId and supplierId exists
                    supplier_product_existence = auth._request(
                        "GET",
                        url="https://api.optiply.com/v1/supplierProducts",
                        params={
                            "filter[productId]": product_id,
                            "filter[supplierId]": supplier_id,
                        },
                    )

                    optiply_supplier_product = supplier_product_existence.json()

                    if not len(optiply_supplier_product["data"]):
                        # preparing payload for supplier_products

                        row_json = json.loads(row.to_json())
                                
                        if row_json["product_master_cartons"] != "[]":
                            #we choose the minimum amount value from the product_master_carton array as lotSize
                            product_master_carton = literal_eval(row_json["product_master_cartons"])
                            amounts = list(map(lambda product: product["amount"],product_master_carton))
                            lotSize = min(amounts) or 0  
                        else: 
                            lotSize = 0

                        if lotSize:
                            payload = json.dumps(
                                {
                                    "data": {
                                        "type": "supplierProducts",
                                        "attributes": {
                                            "price": row["price"],
                                            "name": row["name"],
                                            "skuCode": row["skuCode"],
                                            "lotSize": int(lotSize),
                                            "articleCode": row["articleCode"],
                                            "eanCode": row["eanCode"],
                                            "productId": int(product_id),
                                            "supplierId": int(supplier_id),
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
                                        "type": "supplierProducts",
                                        "attributes": {
                                            "price": row["price"],
                                            "name": row["name"],
                                            "skuCode": row["skuCode"],
                                            "articleCode": row["articleCode"],
                                            "eanCode": row["eanCode"],
                                            "productId": int(product_id),
                                            "supplierId": int(supplier_id),
                                            "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                                "%Y-%m-%dT%H:%M:%SZ"
                                            ),
                                        },
                                    }
                                }
                            )
                        # Request to create the supplier_product
                        url = f"https://api.optiply.com/v1/supplierProducts?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"
                        response = auth._request("POST", url=url, data=payload)

                        # Keeping the data for the new supplier_products
                        update_supplier_products.loc[i, "optiply_id"] = str(
                            response.json()["data"]["id"]
                        )
                    else:
                        # Keeping the data for the new products
                        update_supplier_products.loc[i, "optiply_id"] = str(
                            optiply_supplier_product["data"][0]["id"]
                        )
            except:
                raise Exception(
                    f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
                )
            finally:
                # Filter out supplier_products without 'optiply_id' (Non posted records)
                snapshot_records(
                    update_supplier_products, "supplier_products", SNAPSHOT_DIR, pk="articleCode"
                )

                supplier_products = get_snapshot("supplier_products", SNAPSHOT_DIR)

supplier_products_snapshot = get_snapshot("supplier_products", SNAPSHOT_DIR)

### buy_orders

buy_orders = input_data.get("buy_orders")
buy_order_lines = input_data.get("buy_orders_by_id")

if buy_orders is not None:
    # Keeping only relevant columns
    buy_orders = buy_orders[["id", "created", "supplier_name", "cancelled"]]
    buy_order_lines = buy_order_lines[["id", "products"]]
    buy_order_lines = buy_order_lines.rename(columns={"id": "buyOrderId"})

    buy_orders = buy_orders.merge(buy_order_lines, how="left", left_on="id", right_on="buyOrderId")
    buy_orders["products"] = buy_orders["products"].fillna("[]")
    buy_orders = buy_orders[buy_orders['products'] != "[]"]

    buy_orders = buy_orders.rename(
        columns={
            "created": "placed",
            "supplier_name": "supplierName",
        }
    )

    buy_orders["totalValue"] = 0
    buy_orders["accountId"] = api_creds["account_id"]
    buy_orders["supplierName"] = buy_orders["supplierName"].fillna("")
    buy_orders["cancelled"] = buy_orders["cancelled"].fillna("")

buy_orders_snapshot = get_snapshot("buy_orders", SNAPSHOT_DIR)
if buy_orders_snapshot is not None:
    buy_orders_snapshot["buyOrderId"] = buy_orders_snapshot["buyOrderId"].astype(str)

if buy_orders_snapshot is not None and buy_orders is not None:

    # mask to filter in/out the buy_orders present on the snapshot
    buy_orders["buyOrderId"] = buy_orders["buyOrderId"].astype(str)
    mask = buy_orders["buyOrderId"].isin(list(buy_orders_snapshot["buyOrderId"]))

    # Applying the Mask
    new_buy_orders = buy_orders[~mask]
    update_buy_orders = buy_orders[mask]
    update_buy_orders_copy = update_buy_orders.copy()
    del mask

    #removing cancelled orders from new_buy_orders
    new_buy_orders = new_buy_orders[new_buy_orders["cancelled"] == ""]

    #removing deleted buy_orders from updated_buy_orders
    update_buy_orders = update_buy_orders[update_buy_orders["cancelled"] == ""]

    #getting deleted buy_orders
    deleted_buy_orders = update_buy_orders_copy[update_buy_orders_copy["cancelled"] != ""]

    # If there are updatable buy_orders check the date modified
    # and filter it by it
    if not update_buy_orders.empty:
        update_buy_orders = update_buy_orders.merge(
            buy_orders_snapshot[["buyOrderId", "optiply_id"]],
            how="left",
            on="buyOrderId",
        )
    else:
        # If no updateble buy_orders are given, then this should be none
        update_buy_orders = None
    
    if not deleted_buy_orders.empty:
        deleted_buy_orders = deleted_buy_orders.merge(
            buy_orders_snapshot[["buyOrderId", "optiply_id"]],
            how="left",
            on="buyOrderId",
        )
    else:
        # If no updateble orders are given, then this should be none
        deleted_buy_orders = None
    
else:
    if buy_orders is not None:
        new_buy_orders = buy_orders[buy_orders["cancelled"] == ""]
    else:
        new_buy_orders = buy_orders
    update_buy_orders = None
    deleted_buy_orders = None


## If the state id is in the new_buy_orders table, then discart it!

if (
    state_json is not None
    and new_buy_orders is not None
    and new_buy_orders["buyOrderId"].isin([state_json.get("buyOrderId")]).sum() > 0
):
    state_json = None

if new_buy_orders is not None:
    # Preparing the URL

    new_buy_orders_ = new_buy_orders.copy()
    new_buy_orders_ = new_buy_orders_.reset_index()
    url = f"https://api.optiply.com/v1/buyOrders?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    new_buy_orders_["optiply_id"] = None

    # Iterating buy_orders
    try:
        for i, row in new_buy_orders_.iterrows():
            if not row["supplierName"]:
                print(f"DEBUG - buyOrder without supplier")
                continue
            else:
                # get the supplier id
                supplier_data = auth._request(
                    "GET",
                    url="https://api.optiply.com/v1/suppliers",
                    params={"filter[name]": row["supplierName"]},
                )

                supplier_data_json = supplier_data.json()

                # If no supplier found for row['name'] upload supplier
                if len(supplier_data_json["data"]):
                    supplier_id = supplier_data_json["data"][0]["id"]

                    # preparing payload for buy_orders
                    url = f"https://api.optiply.com/v1/buyOrders?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"
                    payload = json.dumps(
                        {
                            "data": {
                                "type": "buyOrders",
                                "attributes": {
                                    "placed": row["placed"].split("+")[0] + "Z",
                                    "totalValue": row["totalValue"],
                                    "supplierId": int(supplier_id),
                                    "remoteId": row["id"],
                                    "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                        "%Y-%m-%dT%H:%M:%SZ"
                                    ),
                                },
                            }
                        }
                    )
                    # Request to create the buy_order
                    response = auth._request("POST", url=url, data=payload)
                    # Keeping the data for the new buy_order
                    new_buy_orders_.loc[i, "optiply_id"] = str(
                        response.json()["data"]["id"]
                    )
                else:
                    pass
                
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out buy_orders without 'optiply_id' (Non posted records)
        new_buy_orders_ = new_buy_orders_[~new_buy_orders_["optiply_id"].isna()]
        snapshot_records(new_buy_orders_, "buy_orders", SNAPSHOT_DIR, pk="buyOrderId")
        del new_buy_orders_
        buy_orders = get_snapshot("buy_orders", SNAPSHOT_DIR)

if update_buy_orders is not None:

    update_buy_orders = update_buy_orders[~update_buy_orders["optiply_id"].isna()]

    # Iterating buy_orders
    for i, row in update_buy_orders.iterrows():

        buyOrderId = int(row['optiply_id'])
        # Preparing the URL
        url = f"https://api.optiply.com/v1/buyOrders/{buyOrderId}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

        # preparing payload
        payload = json.dumps(
            {
                "data": {
                    "type": "buyOrders",
                    "attributes": {
                        "placed": row["placed"].split("+")[0] + "Z",
                        "totalValue": row["totalValue"],
                        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                            "%Y-%m-%dT%H:%M:%SZ"
                        ),
                    },
                }
            }
        )

        # Send the updated buy_order
        response = auth._request("PATCH", url=url, data=payload)

    # Appending product information on optiply_buy_orders table
    snapshot_records(update_buy_orders, "buy_orders", SNAPSHOT_DIR, pk="buyOrderId")

    buy_orders = get_snapshot("buy_orders", SNAPSHOT_DIR)

buy_orders_snapshot = get_snapshot("buy_orders", SNAPSHOT_DIR)

deleted_buy_orders_snapshot = get_snapshot("deleted_buy_orders", SNAPSHOT_DIR)
if deleted_buy_orders is not None:
    deleted_buy_orders = deleted_buy_orders[~deleted_buy_orders["optiply_id"].isna()]
    deleted_buy_orders["optiply_id"] = deleted_buy_orders["optiply_id"].astype(str)
    if deleted_buy_orders_snapshot is not None:
        deleted_buy_orders_snapshot["optiply_id"] = deleted_buy_orders_snapshot["optiply_id"].astype(str)
        mask = deleted_buy_orders["optiply_id"].isin(list(deleted_buy_orders_snapshot["optiply_id"]))
        # Applying the Mask
        deleted_buy_orders = deleted_buy_orders[~mask]
        del mask

    # Iterating produtcs
    for i, row in deleted_buy_orders.iterrows():

        buy_order_id = int(row['optiply_id'])
        # Preparing the URL
        url = f"https://api.optiply.com/v1/buyOrders/{buy_order_id}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

         # Send the updated product
        response = auth._request("DELETE", url=url)

    # Creating a snapshot of the deleted sell_orders table 
    snapshot_records(deleted_buy_orders, "deleted_buy_orders", SNAPSHOT_DIR, pk="id")

    deleted_buy_orders = get_snapshot("deleted_buy_orders", SNAPSHOT_DIR)

deleted_buy_orders_snapshot = get_snapshot("deleted_buy_orders", SNAPSHOT_DIR)

### order_lines (buy order by Id) - 

orders_lines = input.get("buy_orders_by_id", dtype="object")
buy_orders_ids = get_snapshot("buy_orders", SNAPSHOT_DIR)
products = get_snapshot("products", SNAPSHOT_DIR)
deleted_buy_orders_snapshot = get_snapshot("deleted_buy_orders", SNAPSHOT_DIR)

# removing order lines that belong to deleted buy_orders
if buy_orders_ids is not None:
    buy_orders_ids = buy_orders_ids[["optiply_id", "buyOrderId"]]

if deleted_buy_orders_snapshot is not None:
    buy_orders_ids["buyOrderId"] = buy_orders_ids["buyOrderId"].astype(str)
    mask = buy_orders_ids["buyOrderId"].isin(list(deleted_buy_orders_snapshot["buyOrderId"]))
    buy_orders_ids = buy_orders_ids[~mask]
    del mask

if orders_lines is not None and products is not None:
    # Keeping only relevant columns
    orders_lines = orders_lines[["id", "products", "supplier_name"]]
    orders_lines["products"] = orders_lines["products"].fillna("[]")
    orders_lines = orders_lines[orders_lines['products'] != "[]"]

    # Exploding nested rows
    orders_lines["products"] = orders_lines["products"].apply(extract_decimals)
    orders_lines = gs.explode_json_to_rows(orders_lines, "products")
    if "products.product" in orders_lines.columns and "products.product.id" not in orders_lines.columns:
        orders_lines["products.product"] = orders_lines["products.product"].fillna("")
        orders_lines = orders_lines[orders_lines['products.product'] != ""]
    if not orders_lines.empty and "products.product.id" in orders_lines.columns:
        orders_lines = orders_lines[
            [   
                "id",
                "supplier_name",
                "products.id",
                "products.product.id",
                "products.product.price_store",
                "products.product.price_cost",
                "products.product.amount_total",
                "products.product.name",
                "products.product.sku",
                "products.product.ean",
                "products.amount_expected",
            ]
        ]

        orders_lines = orders_lines.rename(
            columns={
                "id": "buyOrderId",
                "products.id": "id",
                "products.amount_expected": "quantity",
                "products.product.id": "articleCode",
                "products.product.price_store": "price",
                "products.product.price_cost": "price_cost",
                "products.product.amount_total": "stockLevel",
                "products.product.name": "name",
                "products.product.sku": "skuCode",
                "products.product.ean": "eanCode",
            }
        )

        orders_lines["eanCode"] = orders_lines["eanCode"].apply(integer_converter)
        orders_lines["eanCode"] = orders_lines["eanCode"].fillna("")
        orders_lines["price"] = orders_lines["price"].fillna(0)
        orders_lines["price_cost"] = orders_lines["price_cost"].fillna(0)
        orders_lines["supplier_name"] = orders_lines["supplier_name"].fillna("")
        orders_lines["quantity"] = orders_lines["quantity"].fillna(0)
        orders_lines["stockLevel"] = orders_lines["stockLevel"].fillna(0)
        orders_lines["name"] = orders_lines["name"].fillna("")
        orders_lines = orders_lines[orders_lines['name'] != ""]

    if not products.empty:
        products = products[["articleCode", "optiply_id"]].rename(columns={"optiply_id": "product_optiply_id"})
        orders_lines = orders_lines.merge(
            products[["articleCode", "product_optiply_id"]],
            how="left",
            on="articleCode",
        )
    
    orders_lines["product_optiply_id"] = orders_lines["product_optiply_id"].fillna("")

orders_lines_snapshot = get_snapshot("orders_lines", SNAPSHOT_DIR)
if orders_lines_snapshot is not None:
    orders_lines_snapshot["id"] = orders_lines_snapshot["id"].astype(str)

if orders_lines_snapshot is not None and orders_lines is not None:

    # mask to filter in/out the orders_lines present on the snapshot
    orders_lines["id"] = orders_lines["id"].astype(str)
    mask = orders_lines["id"].isin(list(orders_lines_snapshot["id"]))

    # Applying the Mask
    new_orders_lines = orders_lines[~mask]
    update_orders_lines = orders_lines[mask]
    del mask

    if not update_orders_lines.empty and deleted_buy_orders_snapshot is not None:
        if not deleted_buy_orders_snapshot.empty:
            deleted_mask = update_orders_lines["buyOrderId"].isin(list(deleted_buy_orders_snapshot["buyOrderId"]))
            update_orders_lines = update_orders_lines[~deleted_mask]

    if not update_orders_lines.empty:
        update_orders_lines = update_orders_lines.merge(
            orders_lines_snapshot[["id", "optiply_id"]],
            how="left",
            on="id",
        )
    else:
        # If no updateble orders_lines are given, then this should be none
        update_orders_lines = None

else:
    new_orders_lines = orders_lines
    update_orders_lines = None


# If the state id is in the new_orders_lines table, then discart it!

if (
    state_json is not None
    and new_orders_lines is not None
    and new_orders_lines["id"].isin([state_json.get("id")]).sum() > 0
):
    state_json = None

if new_orders_lines is not None and buy_orders_ids is not None:
    # Preparing the URL
    new_orders_lines_ = new_orders_lines.copy()
    new_orders_lines_ = new_orders_lines_.reset_index()
    url = f"https://api.optiply.com/v1/buyOrderLines?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    new_orders_lines_["optiply_id"] = None

    # Iterating orders_lines
    try:
        for i, row in new_orders_lines_.iterrows():
            buyOrderId_line = buy_orders_ids[row["buyOrderId"] == buy_orders_ids["buyOrderId"]]
            if not len(buyOrderId_line):
                continue
            else:
                buyOrderLine_json = json.loads(buyOrderId_line.to_json())
                if isinstance(buyOrderLine_json["optiply_id"], dict):
                    buyOrderId = buyOrderLine_json["optiply_id"][
                        list(buyOrderLine_json["optiply_id"].keys())[0]
                    ]
                elif isinstance(buyOrderLine_json["optiply_id"], list):
                    buyOrderId = buyOrderLine_json["optiply_id"][0]

                if  row["product_optiply_id"]:
                    product_id = row["product_optiply_id"]
                else:
                    try:
                        #replace Nan in eanCode with null
                        if pd.isnull(row["eanCode"]):
                            row["eanCode"] = ""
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
                                        "unlimitedStock": False,
                                        #"remoteId": row["articleCode"],
                                        #"remoteId": row["articleCode"],
                                        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                            "%Y-%m-%dT%H:%M:%SZ"
                                        ),
                                    },
                                }
                            }
                        )

                        # Request to create the product
                        url = f"https://api.optiply.com/v1/products?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"
                        response = auth._request("POST", url=url, data=payload)
                        product_data_json = response.json()
                        product_id = product_data_json["data"]["id"]
                    except:
                        raise Exception(
                            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
                        )
                    finally:
                        snapshot_records(
                            new_products, "products", SNAPSHOT_DIR, pk="articleCode"
                        )
                        products = get_snapshot("products", SNAPSHOT_DIR)
                        products_snapshot = get_snapshot("products", SNAPSHOT_DIR)

                # preparing payload for order_lines
                subtotalValue = int(row["quantity"]) * float(row["price_cost"])
                payload = json.dumps(
                    {
                        "data": {
                            "type": "buyOrderLines",
                            "attributes": {
                                "subtotalValue": subtotalValue,
                                "productId": int(product_id),
                                "buyOrderId": int(buyOrderId),
                                "quantity": int(row["quantity"]),
                                "remoteId": row["id"],
                                "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                    "%Y-%m-%dT%H:%M:%SZ"
                                ),
                            },
                        }
                    }
                )

                # Request to create the order_line
                url = f"https://api.optiply.com/v1/buyOrderLines?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"
                response = auth._request("POST", url=url, data=payload)

                # Keeping the data for the new order_line
                new_orders_lines_.loc[i, "optiply_id"] = str(
                    response.json()["data"]["id"]
                )
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out orders_lines without 'optiply_id'
        new_orders_lines_ = new_orders_lines_[~new_orders_lines_["optiply_id"].isna()]
        snapshot_records(new_orders_lines_, "orders_lines", SNAPSHOT_DIR, pk="id")
        del new_orders_lines_
        orders_lines = get_snapshot("orders_lines", SNAPSHOT_DIR)

if update_orders_lines is not None:

    update_orders_lines = update_orders_lines[~update_orders_lines["optiply_id"].isna()]
    buy_orders_lines_ids = get_snapshot("orders_lines", SNAPSHOT_DIR)
    # Iterating produtcs
    for i, row in update_orders_lines.iterrows():
        # find each order line optiply_id
        # filter by id
        buyOrderLineId_line = buy_orders_lines_ids[
            row["id"] == buy_orders_lines_ids["id"]
        ]
        # filter by product name
        buyOrderLineId_line = buyOrderLineId_line[
            row["name"] == buyOrderLineId_line["name"]
        ]
        buyOrderLineId_line["supplier_name"].fillna("")

        if not len(buyOrderLineId_line):
            continue
        else:
            buyOrderLine_json = json.loads(buyOrderLineId_line.to_json())
            if isinstance(buyOrderLine_json["optiply_id"], dict):
                buyOrderLineId = buyOrderLine_json["optiply_id"][
                    list(buyOrderLine_json["optiply_id"].keys())[0]
                ]
            elif isinstance(buyOrderLine_json["optiply_id"], list):
                buyOrderLineId = buyOrderLine_json["optiply_id"][0]

            if isinstance(buyOrderLine_json["supplier_name"], dict):
                orderLine_supplier_name = buyOrderLine_json["supplier_name"][
                    list(buyOrderLine_json["supplier_name"].keys())[0]
                ]
            elif isinstance(buyOrderLine_json["supplier_name"], list):
                orderLine_supplier_name = buyOrderLine_json["supplier_name"][0]

            if not orderLine_supplier_name:
                continue
            else:
                # Preparing the URL
                buyOrderLineId = int(buyOrderLineId)
                url = f"https://api.optiply.com/v1/buyOrderLines/{buyOrderLineId}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"
                subtotalValue = int(row["quantity"]) * float(row["price_cost"])

                # preparing payload
                payload = json.dumps(
                    {
                        "data": {
                            "type": "buyOrderLines",
                            "attributes": {
                                "quantity": int(row["quantity"]),
                                "price": subtotalValue,
                                "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                    "%Y-%m-%dT%H:%M:%SZ"
                                ),
                            },
                        }
                    }
                )

                # Send the updated order_line
                response = auth._request("PATCH", url=url, data=payload)

    # Appending product information on optiply_orders_lines table
    snapshot_records(update_orders_lines, "orders_lines", SNAPSHOT_DIR, pk="id")
    orders_lines = get_snapshot("orders_lines", SNAPSHOT_DIR)

orders_lines_snapshot = get_snapshot("orders_lines", SNAPSHOT_DIR)

### receipt_lines

receipt_lines = input_data.get("receipt_lines")
buy_orders_lines_ids = get_snapshot("orders_lines", SNAPSHOT_DIR)
deleted_buy_orders_snapshot = get_snapshot("deleted_buy_orders", SNAPSHOT_DIR)

if buy_orders_lines_ids is not None:
    buy_orders_lines_ids = buy_orders_lines_ids[["optiply_id", "id", "articleCode", "buyOrderId"]]

if deleted_buy_orders_snapshot is not None:
    buy_orders_lines_ids["buyOrderId"] = buy_orders_lines_ids["buyOrderId"].astype(str)
    mask = buy_orders_lines_ids["buyOrderId"].isin(list(deleted_buy_orders_snapshot["buyOrderId"]))
    buy_orders_lines_ids = buy_orders_lines_ids[~mask]
    del mask

if receipt_lines is not None and buy_orders_lines_ids is not None:
    # Keeping only relevant columns
    receipt_lines = receipt_lines[["id", "created", "purchase_order_id", "receipt_products"]]
    receipt_lines["receipt_products"] = receipt_lines["receipt_products"].fillna("[]")
    receipt_lines = receipt_lines[receipt_lines['receipt_products'] != '[]']

    if receipt_lines.empty or buy_orders_lines_ids.empty:
        receipt_lines["uuid"] = ""
        pass
    else:
        receipt_lines = gs.explode_json_to_rows(receipt_lines, "receipt_products")
        receipt_lines = receipt_lines[
            [
                "id",
                "created",
                "purchase_order_id",
                "receipt_products.purchase_order_product_id",
                "receipt_products.amount"
            ]
        ]
        receipt_lines = receipt_lines.rename(
            columns={
                "created": "occurred",
                "id": "id",
                "receipt_products.amount": "quantity",
                "purchase_order_id": "buyOrderId",
                "receipt_products.purchase_order_product_id": "buyOrderLineId"
            }
        )

        receipt_lines["uuid"] = receipt_lines["id"] +"_" + receipt_lines["buyOrderLineId"]

receipt_lines_snapshot = get_snapshot("receipt_lines", SNAPSHOT_DIR)
if receipt_lines_snapshot is not None:
    receipt_lines_snapshot["uuid"] = receipt_lines_snapshot["uuid"].astype(str)

if receipt_lines_snapshot is not None and receipt_lines is not None:

    # mask to filter in/out the receipt_lines present on the snapshot
    receipt_lines["uuid"] = receipt_lines["uuid"].astype(str)
    mask = receipt_lines["uuid"].isin(list(receipt_lines_snapshot["uuid"]))

    # Applying the Mask
    new_receipt_lines = receipt_lines[~mask]
    update_receipt_lines = receipt_lines[mask]

    del mask

    if not update_receipt_lines.empty and deleted_buy_orders_snapshot is not None:
        if not deleted_buy_orders_snapshot.empty:
            deleted_mask = update_receipt_lines["buyOrderId"].isin(list(deleted_buy_orders_snapshot["buyOrderId"]))
            update_receipt_lines = update_receipt_lines[~deleted_mask]

    # If there are updatable receipt_lines 
    if not update_receipt_lines.empty:
        update_receipt_lines = update_receipt_lines.merge(
            receipt_lines_snapshot[["uuid", "optiply_id"]],
            how="left",
            on="uuid",
        )
    else:
        # If no updateble receipt_lines are given, then this should be none
        update_receipt_lines = None
else:
    new_receipt_lines = receipt_lines
    update_receipt_lines = None

if (
    state_json is not None
    and new_receipt_lines is not None
    and new_receipt_lines["uuid"].isin([state_json.get("uuid")]).sum() > 0
):
    state_json = None

if new_receipt_lines is not None and buy_orders_lines_ids is not None and not buy_orders_lines_ids.empty:
    # Preparing the URL
    new_receipt_lines_ = new_receipt_lines.copy()
    new_receipt_lines_ = new_receipt_lines_.reset_index()
    url = f"https://api.optiply.com/v1/receiptLines?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    new_receipt_lines_["optiply_id"] = None

    # Iterating receipt_lines
    try:
        for i, row in new_receipt_lines_.iterrows():

            # find each order line optiply_id
            # filter by buyOrderLineId
            buyOrderLineId_line = buy_orders_lines_ids[
                row["buyOrderLineId"] == buy_orders_lines_ids["id"]
            ]

            if not len(buyOrderLineId_line):
                continue
            else:
                buyOrderLine_json = json.loads(buyOrderLineId_line.to_json())
                if isinstance(buyOrderLine_json["optiply_id"], dict):
                    buyOrderLineId = buyOrderLine_json["optiply_id"][
                        list(buyOrderLine_json["optiply_id"].keys())[0]
                    ]
                elif isinstance(buyOrderLine_json["optiply_id"], list):
                    buyOrderLineId = buyOrderLine_json["optiply_id"][0]
                # preparing payload for receipt_lines
                payload = json.dumps(
                    {
                        "data": {
                            "type": "receiptLines",
                            "attributes": {
                                "quantity": int(row["quantity"]),
                                "buyOrderLineId": int(buyOrderLineId),
                                "occurred": row["occurred"].split("+")[0] + "Z",
                                "remoteId": row["id"],
                                "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                    "%Y-%m-%dT%H:%M:%SZ"
                                ),
                            },
                        }
                    }
                )

                # Request to create the receipt_line
                response = auth._request("POST", url=url, data=payload)

                # Keeping the data for the new receipt_line
                new_receipt_lines_.loc[i, "optiply_id"] = str(
                    response.json()["data"]["id"]
                )
                new_receipt_lines_.loc[i, "resource_id"] = str(
                    response.json()["data"]["attributes"]["resourceId"]
                )
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out receipt_lines without 'optiply_id' (Non posted records)
        new_receipt_lines_ = new_receipt_lines_[
            ~new_receipt_lines_["optiply_id"].isna()
        ]
        snapshot_records(new_receipt_lines_, "receipt_lines", SNAPSHOT_DIR, pk="uuid")
        del new_receipt_lines_
        receipt_lines = get_snapshot("receipt_lines", SNAPSHOT_DIR)

if update_receipt_lines is not None:

    update_receipt_lines = update_receipt_lines[
        ~update_receipt_lines["optiply_id"].isna()
    ]

    # Iterating receipt_lines
    for i, row in update_receipt_lines.iterrows():

        # find each order line optiply_id
        # filter by id
        receiptLine_line = receipt_lines_snapshot[
            receipt_lines_snapshot["id"] == row["id"]
        ]
        receiptLine_line_json = json.loads(receiptLine_line.to_json())

        if isinstance(receiptLine_line_json["optiply_id"], dict):
            ReceiptLineId = receiptLine_line_json["optiply_id"][
                list(receiptLine_line_json["optiply_id"].keys())[0]
            ]
        elif isinstance(buyOrderLine_json["optiply_id"], list):
            ReceiptLineId = receiptLine_line_json["optiply_id"][0]

        # Preparing the URL
        ReceiptLineId = int(ReceiptLineId)
        url = f"https://api.optiply.com/v1/receiptLines/{ReceiptLineId}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

        # preparing payload
        payload = json.dumps(
            {
                "data": {
                    "type": "receiptLines",
                    "attributes": {"quantity": int(row["quantity"])},
                    "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                        "%Y-%m-%dT%H:%M:%SZ"
                    ),
                }
            }
        )

        # Send the updated receipt_line
        response = auth._request("PATCH", url=url, data=payload)

    # Appending product information on optiply_receipt_lines table
    snapshot_records(update_receipt_lines, "receipt_lines", SNAPSHOT_DIR, pk="uuid")

    receipt_lines = get_snapshot("receipt_lines", SNAPSHOT_DIR)

receipt_lines_snapshot = get_snapshot("receipt_lines", SNAPSHOT_DIR)
