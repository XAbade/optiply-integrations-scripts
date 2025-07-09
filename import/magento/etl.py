
from sys import displayhook
import time
import pandas as pd
import numpy as np
import gluestick as gs
import os
import json
import datetime
from ast import literal_eval
import re
import ast
import shutil


from utils.auth import OptiplyAuthenticator
from utils.tools import get_snapshot, snapshot_records, delete_from_snapshot

# standard directory for hotglue
ROOT_DIR = os.environ.get("ROOT_DIR", ".")
INPUT_DIR = f"{ROOT_DIR}/sync-output/"
OUTPUT_DIR = f"{ROOT_DIR}/etl-output/"
SNAPSHOT_DIR = f"{ROOT_DIR}/snapshots/"

# Read input data
input_data = gs.read_csv_folder(INPUT_DIR)

#--------------------------------------------------------------
#Optiply Url
optiply_base_url = os.environ.get('optiply_base_url', 'https://api.optiply.com/v1')
print("optiply_base_url: ", optiply_base_url)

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
# Get config
config_path = f"./config.json"
if os.path.exists(config_path):
    with open(config_path) as f:
        configjs = json.load(f)
    pullAllOrders = configjs.get(
        "pullAllOrders", False # Only completed orders? No as default
    )
    use_inventory_source_items = configjs.get(
        "use_inventory_source_items", False # Used for Magento Warehouse shops to get the stocks from endpoint: inventory/source-items
    )
    use_stock_statuses = configjs.get(
        "use_stock_statuses", True # Used for Magento Non-Warehouse shops to get the stocks from endpoint: stockItems/{productSku}
    )
    warehouse_ids = configjs.get(
        "warehouse_ids", None # It should be a list of wharehouse ids separated by comma, like: "warehouse_ids": "1,2,3"
    )
    use_salable_quantity = configjs.get(
        "use_salable_quantity", True
    )  # Magento has 2 types of quantities: quantity and salable_quantity(where the backorders are taken into account, so this stock is always less than the other quantity)
        # Use salable_quantity? True by default
else:
    pullAllOrders = False
    use_inventory_source_items= None
    use_stock_statuses = None
    warehouse_ids = None
    use_salable_quantity = True


print(f"Use Inventory Source Items: {use_inventory_source_items}")
print(f"Use Item Stock: {use_stock_statuses}")
print(f"Wharehouse IDs: {warehouse_ids}")

backup_path = os.path.join(SNAPSHOT_DIR, "config_magento_backup.json")
shutil.copy(config_path, backup_path)

#--------------------------------------------------------------
    
#state_path = "./state.json"
# Get tenant config
config_path = f"{SNAPSHOT_DIR}/tenant-config.json"
if os.path.exists(config_path):
    with open(config_path) as f:
        config = json.load(f)
else:
    raise Exception("No 'tenant-config.json' provided.")

api_creds = config["apiCredentials"]
auth = OptiplyAuthenticator(api_creds, config_path, OUTPUT_DIR)

#--------------------------------------------------------------

#if both use_inventory_source_items and use_stock_statuses are true, set use_stock_statuses to false
if use_inventory_source_items and use_stock_statuses:
    use_stock_statuses = bool(False)

    config_path = f"./config.json"
    with open(config_path) as f:
        config = json.load(f)

    config["use_stock_statuses"] = False

    with open(config_path, "w") as outfile:
        json.dump(config, outfile, indent=4)

#--------------------------------------------------------------


# FUNCTIONS
def round_to_2(value):
    if pd.isna(value) or not value or not str(value).replace(".", "").replace("-", "").isnumeric():
        return 0
    else:
        return round(float(value), 2)
    
def singleQuoteToDoubleQuote(singleQuoted):
    cList=list(singleQuoted)
    inDouble=False;
    inSingle=False;
    for i,c in enumerate(cList):
        if c=="'":
            if not inDouble:
                inSingle=not inSingle
                cList[i]='"'
        elif c=='"':
            inDouble=not inDouble
    doubleQuoted="".join(cList)    
    return doubleQuoted

def correctSingleQuoteJSON(s):
    rstr = ""
    escaped = False
    for c in s:
        if c == "'" and not escaped:
            c = '"' # replace single with double quote
        elif c == "'" and escaped:
            rstr = rstr[:-1] # remove escape character before single quotes
        elif c == '"':
            c = '\\' + c # escape existing double quotes
        escaped = (c == "\\") # check for an escape character
        rstr += c # append the correct json
    return rstr

#--------------------------------------------------------------

new_products = None
update_products = None
new_orders = None
delete_orders = None
stock = None
source_items = None
missing_source_items = None

# Importing products
products = input_data.get("products")
products_snapshot = get_snapshot("products", SNAPSHOT_DIR)
# Do a distinct to all dataframes to avoid duplicated rows
if products_snapshot is not None:
      products_snapshot = products_snapshot.sort_values("updated_at", ascending=False)
      products_snapshot = products_snapshot.drop_duplicates(subset=["articleCode"], keep="first")
      products_snapshot = products_snapshot.reset_index(drop=True)

if products is not None:
    products = products.sort_values("updated_at", ascending=False)
    products = products[products["name"].notna()] # Keep only products where name is not NaN, null or empty
    products = products.drop_duplicates(subset=["id"], keep="first")
    products = products.reset_index(drop=True)


if products is not None:
    # Keeping only relevant columns
    products = products[["name", "sku", "id", "price", "status", "updated_at", "type_id", "created_at"]]
    #rename product columns
    products = products.rename(
        columns={
            "name": "name",
            "sku": "skuCode",
            "price": "price",
            "id": "articleCode",
            "type_id": "type_id",
            "created_at": "createdAtRemote"
        }
    )
    #aply round_to_2 function to price column
    products["price"] = products["price"].apply(round_to_2)
    products["status"] = (
        products["status"].apply(str)
        .str.contains("1")
        .map({True: "enabled", False: "disabled"})
    )
    
    for index, row in products.iterrows():
        try:
            converted_date = pd.to_datetime(row['createdAtRemote']).strftime("%Y-%m-%dT%H:%M:%SZ")
            products.at[index, 'createdAtRemote'] = converted_date
        except pd.errors.OutOfBoundsDatetime:
            # Handle out-of-bounds datetime values by setting the date to an empty string
            products.at[index, 'createdAtRemote'] = ""


# Stock for Magento Non-Warehouse shops
stock = input_data.get("product_stock_statuses")
if use_stock_statuses:
    if stock is not None:
        # keep only rows from stock where product_id is not null and not empty
        stock = stock[stock["product_id"].notnull()]
        stock = stock[stock["product_id"] != ""]

        if len(stock) > 0:
            # keep only columns qty and stock_item
            stock = stock[["qty", "stock_item"]]
            # explode stock_item to columns
            stock = gs.explode_json_to_cols(stock,'stock_item')
            # keep only columns quantity, item_id, product_id and qty
            stock = stock[["qty", "stock_item.item_id", "stock_item.product_id", "stock_item.qty", "stock_item.manage_stock"]]
            # rename columns: stock_item.item_id to item_id, stock_item.product_id to product_id and stock_item.qty to salable_quantity
            stock = stock.rename(
                columns={
                    "qty": "quantity",
                    "stock_item.item_id": "item_id",
                    "stock_item.product_id": "product_id",
                    "stock_item.qty": "salable_quantity",
                    "stock_item.manage_stock": "manage_stock"
                    }
            )

            # if use_salable_quantity is True, then we will map the new qty column using the salable_quantity, else we will map the new qty column using the quantity
            if use_salable_quantity:
                stock["qty"] = stock["salable_quantity"]
            else:
                stock["qty"] = stock["quantity"]
        else:
            stock = None

        if stock is not None:
            # Keeping only relevant columns
            stock = stock[["product_id", "qty", "manage_stock"]]
            #rename columns
            stock = stock.rename(    
                columns={
                    "qty": "qty",
                    "product_id": "articleCode",
                    "manage_stock": "UnlimitedStock"
                }
            )
            stock["UnlimitedStock"] = stock["UnlimitedStock"].apply(lambda x: "FALSE" if x else "TRUE")
            stock["UnlimitedStock"] = stock["UnlimitedStock"].apply(lambda x: x.lower())

            if products is not None:
                products =  products.merge(stock)
    else:
        products = None

# Stock for Magento Warehouse shops
source_items  = input_data.get("source_items")
if use_inventory_source_items and source_items is not None:
    source_items = source_items.rename(columns={"sku": "skuCode","quantity": "qty"})

    if warehouse_ids is not None:
        warehouse_ids = warehouse_ids.split(",")
        #remove spaces from warehouse_ids items in the beginning and end of the string
        warehouse_ids = [x.strip(' ') for x in warehouse_ids]
    else:
        warehouse_ids = None
    
    print(f"Wharehouse IDs: {warehouse_ids}")

    if warehouse_ids is not None and "all" not in warehouse_ids:
        source_items = source_items[source_items["source_code"].isin(warehouse_ids)]

    source_items = source_items.groupby(['skuCode']).agg({'qty': 'sum'}).reset_index()
    source_items = source_items.dropna(subset = ['qty'])
    source_items = source_items[source_items["qty"] != '']
    source_items["UnlimitedStock"] = "false"


    if products is not None:
        mask = source_items["skuCode"].isin(list(products["skuCode"]))
        missing_source_items = source_items[~mask]
        exist_source_items = source_items[mask]
        del mask
        del source_items

        products =  products.merge(exist_source_items)
        products["UnlimitedStock"] = products["UnlimitedStock"].apply(lambda x: x.lower())
        del exist_source_items

    else:
        missing_source_items = source_items
        del source_items


    if missing_source_items is not None and products_snapshot is not None:
        missing_source_items = missing_source_items.drop(columns=["UnlimitedStock"])
        #delete lines where skuCode not in products_snapshot
        missing_source_items = missing_source_items[missing_source_items["skuCode"].isin(products_snapshot["skuCode"])]
        #get name, articleCode, price, status, optiply_id from products_snapshot to missing_source_items using skuCode as key
        missing_source_items = missing_source_items.merge(products_snapshot[["skuCode", "name", "articleCode", "price", "status","UnlimitedStock", "updated_at", "createdAtRemote"]], how = 'left', on = 'skuCode')

if not use_stock_statuses and not use_inventory_source_items:
    products = None

#if type_id does not equal to simple set qty to 0 and unlimited stock to true
if products is not None:
    products.loc[products["type_id"] != "simple", "qty"] = 0
    products.loc[products["type_id"] != "simple", "UnlimitedStock"] = "true"
    products = products.dropna(subset = ['qty'])
    products = products.drop(columns=["type_id"])

if products_snapshot is not None and products is not None:
    products_snapshot["articleCode"] = products_snapshot["articleCode"].astype(str)
    products["articleCode"] = products["articleCode"].astype(str)
    mask = products["articleCode"].isin(list(products_snapshot["articleCode"]))
    products["qty"] = products["qty"].apply(round_to_2)
    products["qty"] = products["qty"].astype(int)
    new_products = products[~mask]
    update_products = products[mask]
    del mask
else:
    new_products = products
    update_products = None

# POST only product where status is enabled, we don't need to post disabled products
if new_products is not None:
    # keep only rows where name is not null and not empty
    new_products = new_products[new_products["name"].notnull()]
    new_products = new_products[new_products["name"].notna()]
    new_products = new_products[new_products["name"] != ""]
    new_products = new_products[new_products["name"] != "nan"]
    new_products = new_products[new_products["name"] != "NaN"]

    new_products = new_products[new_products["status"] == "enabled"]
    new_products["price2"] = new_products["price"].round(2).apply(lambda x: '{:.2f}'.format(x)) #transform price_x to 2 decimal places
    new_products["mergedinfo"] = new_products["price2"].astype(str) + "_|_" + new_products["name"].astype(str) + "_|_" + new_products["skuCode"].astype(str) + "_|_" + new_products["qty"].astype(str) + "_|_" + new_products["UnlimitedStock"].astype(str) + "_|_" + new_products["status"].astype(str) + "_|_" + new_products["createdAtRemote"].astype(str)
    new_products = new_products.drop('price2', axis=1)

new_products_ = None
if new_products is not None and not new_products.empty:
    new_products["createdAtRemote"] = new_products["createdAtRemote"].fillna("")
    # Preparing the URL
    new_products_ = new_products.copy()
    new_products_ = new_products_.reset_index()
    url = f"{optiply_base_url}/products?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"
    new_products_["optiply_id"] = None
    new_products_["optiply_uuid"] = None
    # Iterating produtcs
    try:
        for i, row in new_products_.iterrows():

            # preparing payload for products
            payload = json.dumps(
                {
                    "data": {
                        "type": "products",
                        "attributes": {
                            "name": row["name"],
                            "price": row["price"],
                            "skuCode": row["skuCode"],
                            "stockLevel": int(row["qty"]),
                            "unlimitedStock": row["UnlimitedStock"],
                            "status": row["status"],
                            "articleCode": row["articleCode"],
                            "createdAtRemote": row["createdAtRemote"],
                            #"remoteDataSyncedToDate": remotettt,
                            "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
                        },
                    }
                }
            )
            #if row["createdAtRemote"] empty pop it from payload
            if row["createdAtRemote"] == "":
                payload = json.loads(payload)
                payload["data"]["attributes"].pop("createdAtRemote")
                payload = json.dumps(payload) 
            # Request to create the product
            response = auth._request("POST", url=url, data=payload)
            # Keeping the data for the new products
            new_products_.loc[i, "optiply_id"] = str(response.json()["data"]["id"])
            new_products_.loc[i, "optiply_uuid"] = str(response.json()["data"]["attributes"]["uuid"])
            
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out products without 'optiply_id' (Non posted records)
        new_products_ = new_products_[(~new_products_["optiply_uuid"].isna())]
        snapshot_records(new_products_, "products", SNAPSHOT_DIR, pk="articleCode")
        del new_products_



# Update products
products_snapshot = get_snapshot("products", SNAPSHOT_DIR)


if missing_source_items is not None:
    if update_products is not None:
        update_products = pd.concat([update_products, missing_source_items], ignore_index=True)
        del missing_source_items
    else:
        update_products = missing_source_items
        del missing_source_items
        

if update_products is not None:
    #if createdAtRemote not in update_products, set it to empty string
    update_products["createdAtRemote"] = update_products["createdAtRemote"].fillna("")


    products_snapshot["articleCode"] = products_snapshot["articleCode"].astype(str)
    update_products["articleCode"] = update_products["articleCode"].astype(str)
    update_products = update_products.merge(
        products_snapshot[["articleCode", "optiply_id","mergedinfo"]],
        left_on="articleCode",
        right_on="articleCode",
        how="left"
        )

    update_products["qty"] = update_products["qty"].astype(int)
    update_products["UnlimitedStock"] = update_products["UnlimitedStock"].astype(str)
    update_products["UnlimitedStock"] = update_products["UnlimitedStock"].apply(lambda x: x.lower())
    update_products["price_x2"] = update_products["price"].round(2).apply(lambda x: '{:.2f}'.format(x)) #transform price to 2 decimal places

    update_products["newinfo"] = update_products["price_x2"].astype(str) + "_|_" + update_products["name"].astype(str) + "_|_" + update_products["skuCode"].astype(str) + "_|_" + update_products["qty"].astype(str) + "_|_" + update_products["UnlimitedStock"].astype(str) + "_|_" + update_products["status"].astype(str) + "_|_" + update_products["createdAtRemote"].astype(str)

    #compare oldinfo and newinfo columns and if they are the same, drop the row
    update_products = update_products[update_products["mergedinfo"] != update_products["newinfo"]]
    update_products = update_products.drop(columns=["mergedinfo", "price_x2"])
    update_products = update_products.rename(columns={"newinfo": "mergedinfo"})
    update_products["optiply_id"] = update_products["optiply_id"].astype(int)


#--------------------------------------------------------------

#products_snapshot = get_snapshot("products", SNAPSHOT_DIR)
# PRODUCT DELETIONS
if sync_product_deletions and products is not None and products_snapshot is not None and not products_snapshot.empty:
    print("Syncing product deletions...")

    # keep only status=enabled products from products_snapshot
    products_snapshot_ = products_snapshot[products_snapshot["status"] == "enabled"]

    # create deleted_products dataframe with products that are in the snap_products but not in the products
    products["articleCode"] = products["articleCode"].astype("str")
    products_snapshot_["articleCode"] = products_snapshot_["articleCode"].astype("str")
    update_products["articleCode"] = update_products["articleCode"].astype("str")
    deleted_products = products_snapshot_[~products_snapshot_['articleCode'].isin(products['articleCode'])]
    if len(deleted_products) == 0:
        deleted_products = None

    if deleted_products is not None:
        deleted_products['status'] = 'disabled'


        #replace mergedinfo column with deleted to mark the ones disabled by this process
        deleted_products["mergedinfo"] = "deleted"

        if update_products is not None:
            # Concatenate products and deleted_products
            update_products = pd.concat([update_products,deleted_products],ignore_index=True)
        else:
            update_products = deleted_products

    del deleted_products
    del products_snapshot_
    
#--------------------------------------------------------------

if update_products is not None:
    update_products["createdAtRemote"] = update_products["createdAtRemote"].fillna("")
    update_products = update_products[~update_products["optiply_id"].isna()]
    if "optiply_uuid" not in update_products.columns:
        update_products["optiply_uuid"] = None
    # Iterating produtcs
    for i, row in update_products.iterrows():
        # Preparing the URL
        url = f"{optiply_base_url}/products/{int(row['optiply_id'])}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"
        # preparing payload
        payload = json.dumps(
            {
                "data": {
                    "type": "products",
                    "attributes": {
                        "price": row["price"],
                        "name": row["name"],
                        "skuCode": row["skuCode"],
                        "stockLevel": int(row["qty"]),
                        "unlimitedStock": row["UnlimitedStock"],
                        "status": row["status"],
                        "articleCode": row["articleCode"],
                        "createdAtRemote": row["createdAtRemote"],
                        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                    },
                }
            }
        )

        #if row["createdAtRemote"] empty pop it from payload
        if row["createdAtRemote"] == "":
            payload = json.loads(payload)
            payload["data"]["attributes"].pop("createdAtRemote")
            payload = json.dumps(payload)
        # Send the updated product
        response = auth._request("PATCH", url=url, data=payload)
        update_products.loc[i, "optiply_uuid"] = str(response.json()["data"]["attributes"]["uuid"])
        #drop row from products_snapshot that have the item_id of the row in update_products if answer is 200
    snapshot_records(update_products, "products", SNAPSHOT_DIR, pk="articleCode")
    products_snapshot = get_snapshot("products", SNAPSHOT_DIR)
    del update_products


# Importing orders information
orders = input_data.get("orders")
orders_snapshot = get_snapshot("orders", SNAPSHOT_DIR)

#script to maintain only the columns created_at, entity_id, subtotal, updated_at, items from orders
if orders is not None:
    orders = orders[["created_at", "entity_id", "subtotal", "updated_at", "items", "state"]]

    #order order items by updated_at date column from oldest to newest
    orders = orders.sort_values(by=['updated_at'], ascending=True)
    #reset index of orders
    orders = orders.reset_index(drop=True)

    if orders_snapshot is None or orders_snapshot.empty:

        #define var to filter orders by date like today - 3 years
        three_years_ago = (datetime.datetime.now() - datetime.timedelta(days=1095)).strftime("%Y-%m-%d %H:%M:%S").split(".")[0]

        orders = orders[orders["created_at"] > three_years_ago]
    else:
        delete_orders = orders[orders["state"] == "canceled"]
       

    # If pullAllOrders is False, keep only "Completed" orders, otherwise keep everything except "Cancelled"
    if not pullAllOrders:
        orders = orders[orders["state"] == "complete"]
    else:
        orders = orders[orders["state"] != "canceled"]


    if delete_orders is not None:
        if orders_snapshot is not None:
                #add column optiply_id to delete_orders from orders_snapshot
                delete_orders = delete_orders.merge(orders_snapshot[["entity_id", "optiply_id"]], how = 'left', on = "entity_id")
                #delete lines from delete_orders that have no optiply_id if column optiply_id exists
                if "optiply_id" in delete_orders.columns:
                    delete_orders = delete_orders[~delete_orders["optiply_id"].isna()]
        for i, row in delete_orders.iterrows():
            # Preparing the URL
            url = f"{optiply_base_url}/sellOrders/{int(row['optiply_id'])}?accountId={api_creds['account_id']}"
            # Send the deleted order to API
            response = auth._request("DELETE", url=url)

            #if the answer is not 204, delete the order from the delete_orders dataframe
            if response.status_code != 204:
                delete_orders = delete_orders[delete_orders["entity_id"] != row["entity_id"]]

        #delete orders from orders_snapshot csv file that are in delete_orders
        orders_snapshot = orders_snapshot[~orders_snapshot["entity_id"].isin(delete_orders["entity_id"])]
        #delete delete_orders
        del delete_orders
        orders_snapshot.to_csv(f"{SNAPSHOT_DIR}/orders.snapshot.csv", index=False)

    if orders_snapshot is not None:
        orders_snapshot["entity_id"] = orders_snapshot["entity_id"].astype(str)
        # mask to filter in/out the orders present on the snapshot
        orders["entity_id"] = orders["entity_id"].astype(str)
        mask = orders["entity_id"].isin(list(orders_snapshot["entity_id"]))
        # Applying the Mask
        orders = orders[~mask]
        del mask

    #define orders_to_run as empty dataframe
    orders_to_run = pd.DataFrame()
    #create a copy of orders in orders_to_run
    orders_to_run = orders.copy()
    #delete all orders lines
    del orders 

    # Importing products snapshot
    products_snapshot = get_snapshot("products", SNAPSHOT_DIR)
    #delete from products_snapshot the rows that have no optiply_id if products_snapshot exists
    if products_snapshot is not None:
        products_snapshot = products_snapshot[~products_snapshot["optiply_id"].isna()]

    number_of_records = 1000 #variable with amount of lines to be moved to orders_to_run
    #create a cycle to  get chenks of 10 lines from orders, move them to orders_to_run, save a csv with orders_to_run and a growning number in the name, delete the lines from orders and repeat until orders is empty
    while len(orders_to_run) > 0:
        orders = None

        orders_snapshot = get_snapshot("orders", SNAPSHOT_DIR)
        orders = pd.concat([orders, orders_to_run.head(number_of_records)], ignore_index=True)
        orders_to_run = orders_to_run.drop(orders_to_run.index[0:number_of_records])

        if orders is not None:
            
            for i, row in orders.iterrows():
                
                df_items = row["items"].replace("\\xa0", " ")
                df_items1= singleQuoteToDoubleQuote(df_items)
                df_items2= correctSingleQuoteJSON(df_items)
                #convert json to a dataframe called df_items and if error occurs, skip the row
                try:
                    df_items = pd.read_json(df_items1)
                
                except:
                    try:
                        df_items = pd.read_json(df_items2)
                    except:
                        orders.at[i, 'items'] = []
                        continue
                
                #delete row if column product_id does not exist
                if "product_id" not in df_items.columns:
                    orders.at[i, 'items'] = []
                    continue

                if "qty_ordered" not in df_items.columns:
                    orders.at[i, 'items'] = []
                    continue

                if "base_row_total" not in df_items.columns:
                    orders.at[i, 'items'] = []
                    continue

                df_items = df_items[["base_row_total", "product_id", "qty_ordered"]]

                df_prods = products_snapshot[["articleCode" , "status", "optiply_id"]]
                df_prods = df_prods.rename(columns={"articleCode": "product_id"})

                #df_items["product_id"] = df_items["product_id"].astype('int', errors='ignore')
                #df_prods["product_id"] = df_prods["product_id"].astype(int)

                #changed to string to avoid errors in articlecodes/product_id with text
                df_items["product_id"] = df_items["product_id"].astype(str)
                df_prods["product_id"] = df_prods["product_id"].astype(str)

                df_items = df_items.merge(df_prods, how = 'left', on = 'product_id')
                df_items = df_items.dropna(subset = ['status'])
                df_items = df_items[["base_row_total", "product_id", "qty_ordered", "optiply_id"]]
                df_items = df_items.to_json(orient = 'records')

                #save df_items to row["items"]
                orders.at[i, 'items'] = df_items

        #delete orders with no items
        if orders is not None:
            orders["length"] = orders["items"].str.len()
            orders = orders[orders["length"] != 0]
            orders = orders.drop(columns = ["length"])

            #delete rows that do not contain string "optiply_id" in items
            orders = orders[orders["items"].str.contains("optiply_id")]

        #rename orders df to new_orders df
        new_orders = orders.copy()
        #delete orders 
        del orders

        #convert date to the format with T in the middle and Z at the end
        if new_orders is not None and len(new_orders) > 0:
            new_orders["created_at"] = new_orders["created_at"].str.replace(" ", "T") + "Z"
            new_orders["updated_at"] = new_orders["updated_at"].str.replace(" ", "T") + "Z"
            new_orders = new_orders.reset_index()
            new_orders["optiply_id"] = None
            new_orders["optiply_uuid"] = None
            url = f"{optiply_base_url}/sellOrders?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"
            try:
                for i, row in new_orders.iterrows():
                    #convert row[items] to string
                    row["items"] = str(row["items"])
                    #convert json in items to a dataframe called order_lines
                    order_lines = row["items"]
                    order_lines = order_lines.replace("'", '"')

                    order_lines = pd.read_json(order_lines)
                    order_lines = order_lines[["base_row_total", "product_id", "qty_ordered", "optiply_id"]]
                    order_lines = order_lines.rename(columns = {"base_row_total": "line_items.price", "qty_ordered": "line_items.quantity", "product_id": "product_id"})
                    order_lines["line_items.price"] = order_lines["line_items.price"].astype(float)
                    order_lines["line_items.quantity"] = order_lines["line_items.quantity"].astype(int)
                    order_lines["product_id"] = order_lines["product_id"].astype(int)
                    order_lines["optiply_id"] = order_lines["optiply_id"].astype(int)
                    order_lines = order_lines[["line_items.price", "line_items.quantity", "product_id", "optiply_id"]]
                    order_lines = order_lines.dropna(subset = ["optiply_id"])
                    order_lines = order_lines.reset_index()
                    order_lines = order_lines.drop(columns = ["index"])

                    # append order lines to the payload
                    if not order_lines.empty:
                        lines = []
                        for j, row2 in order_lines.iterrows():
                            lines.append(
                                {
                                    "quantity": row2["line_items.quantity"],
                                    "subtotalValue": row2["line_items.price"],
                                    "productId": int(row2["optiply_id"])
                                }
                            )
                        #convert row["subtotal"] to float with 2 decimals
                        row["subtotal"] = float("{:.2f}".format(row["subtotal"]))
                        payload = json.dumps(
                            {
                                "data": {
                                    "type": "sellOrders",
                                    "attributes": {
                                        "orderLines": lines,
                                        "remoteId": row["entity_id"],
                                        "completed": row["updated_at"],
                                        "placed": row["created_at"],
                                        "totalValue": row["subtotal"],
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
                    new_orders.loc[i, "optiply_uuid"] = str(response.json()["data"]["attributes"]["uuid"])
            except:
                raise Exception(
                    f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
                )
            finally:
                new_orders = new_orders[(~new_orders["optiply_uuid"].isna())]
                new_orders = new_orders[["entity_id", "created_at", "optiply_id","optiply_uuid"]]
                snapshot_records(new_orders, "orders", SNAPSHOT_DIR, pk="entity_id")
                del new_orders
     