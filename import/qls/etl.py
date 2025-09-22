import json
import os
import gluestick as gs
import numpy as np
import pandas as pd
import datetime

from utils.auth import OptiplyAuthenticator
from utils.tools import get_snapshot, snapshot_records, delete_from_snapshot
from ast import literal_eval

# standard directory for hotglue
ROOT_DIR = os.environ.get("ROOT_DIR", ".")
INPUT_DIR = f"{ROOT_DIR}/sync-output/"
OUTPUT_DIR = f"{ROOT_DIR}/etl-output/"
SNAPSHOT_DIR = f"{ROOT_DIR}/snapshots/"
PARENT_SNAPSHOT_DIR = f"{ROOT_DIR}/parent-snapshots/"

# if parent-snapshot folder exists, set is_subTenant to True
if os.path.exists(PARENT_SNAPSHOT_DIR):
    is_subTenant = True
else:
    is_subTenant = False
print(f"Is subTenant: {is_subTenant}")

# Read input data
input_data = gs.read_csv_folder(INPUT_DIR)

optiply_base_url = os.environ.get('optiply_base_url', 'https://api.optiply.com/v1')
print("optiply_base_url: ", optiply_base_url)
# Read Webhook Output to handle deletions
state_path = "./state.json"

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
    sync_lotsizes = configjs.get(
        "sync_lotsizes", False
    )  # Pull lotsize from mastercartons
    sync_lotsize_from_mastercartons = configjs.get(
        "sync_lotsize_from_mastercartons", True
    )  # Pull lotsize from mastercartons
    sync_sp_price = configjs.get(
        "sync_sp_price", True
    )  # Pull supplier_products Prices
    sync_sp_sku = configjs.get(
        "sync_sp_sku", True
    )  # sync products sku to supplier_products or just don't sync at all
    sync_prod_stock_only = configjs.get(
        "sync_prod_stock_only", False
    )  # sync products sku to supplier_products or just don't sync at all
    sync_supplier_products = configjs.get(
        "sync_supplier_products", True
    )  # sync supplier_products
    use_supplier_products = configjs.get(
        "use_supplier_products", True
    )  # use supplier_products to sync products
else:
    sync_lotsizes = False
    sync_lotsize_from_mastercartons = True
    sync_sp_price = True
    sync_sp_sku = True
    sync_prod_stock_only= False

print(f"Sync lotsizes from QLS: {sync_lotsizes}")
print(f"Sync lotsize from mastercartons: {sync_lotsize_from_mastercartons}")
print(f"Sync sp price: {sync_sp_price}")
print(f"Sync sp sku: {sync_sp_sku}")
print(f"Sync product stock only: {sync_prod_stock_only}")
print(f"Sync supplier products: {sync_supplier_products}")
#--------------------------------------------------------------
# Backup config
import shutil
backup_path = os.path.join(SNAPSHOT_DIR, "config_qls_backup.json")
shutil.copy(config_path, backup_path)
#--------------------------------------------------------------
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

# Verifies if `tenant-config.json` exists
if os.path.exists(config_path):
    with open(config_path) as f:
        config = json.load(f)
elif not (is_subTenant and sync_prod_stock_only):
    raise Exception("No 'tenant-config.json' provided.")

if not (is_subTenant and sync_prod_stock_only):
    # Get's the Optiply API credentials from `tenant-config.json`
    api_creds = config["apiCredentials"]

    # Instantiates the authenticator object
    auth = OptiplyAuthenticator(api_creds, config_path, OUTPUT_DIR)


# Importing products information
###functions
input = gs.Reader(INPUT_DIR)

def integer_converter(value):
    try:
        #convert value to str
        value = str(value)
        return str(value.split(".")[0])
    except:
        return value

def extract_decimals(value):
    return value.replace("Decimal", "")

# Check numbers and round to 2 decimal
# Used for product.price, supplierProduct.price
def round_to_2(value):
    if pd.isna(value) or not value or not str(value).replace(".", "").replace("-", "").isnumeric():
        return 0
    else:
        return round(float(value), 2)

# Concatenate columns - Used to compare product changes
def concat_columns(df, columns, sep='_|_'):
    # Select the specified columns and convert them to strings
    selected = df[columns].astype(str)
    
    # Concatenate the selected columns for each row
    concatenated = selected.agg(sep.join, axis=1)
    
    # Create a DataFrame with a single column
    concatenated_df = pd.DataFrame(concatenated, columns=['concat_attributes'])
    
    return concatenated_df

def try_convert_to_int(value):
    try:
        return str(int(float(value)))
    except (TypeError, ValueError):
        return str(value)
    

def check_price(preco):
    #if preco str, convert to float and round to 2 decimals
    if isinstance(preco, str):
        preco = round(float(preco), 2)
    if preco > 9999999.99:
        return 0
    else:
        return preco
    
def convert_to_bool(val):
    if isinstance(val, bool):
        return val
    elif isinstance(val, str):
        if val.lower() == 'true':
            return True
        elif val.lower() == 'false':
            return False
    return val

#-------------temp fix to reduce orders snapshot size----------------
orders_snapshot = get_snapshot("orders", SNAPSHOT_DIR)
if orders_snapshot is not None:
    if "products" in orders_snapshot.columns:
        orders_snapshot = orders_snapshot.drop(columns=["products"])
        #save orders_snapshot to csv
        snapshot_records(orders_snapshot, "orders", SNAPSHOT_DIR, pk="id")
del orders_snapshot

#--------------------------------------------------------------
# STOCK FROM QLS TO PARENT SNAPSHOT
if sync_prod_stock_only and is_subTenant:
    stocks_qls = input.get("products_stock", dtype="object")
    if stocks_qls is not None:
        stocks_qls = stocks_qls.drop_duplicates(subset=['id'], keep='last')
        stocks_qls["amount_available"] = pd.to_numeric(stocks_qls["amount_available"], errors='coerce')
        stocks_qls["amount_backorder"] = pd.to_numeric(stocks_qls["amount_backorder"], errors='coerce')
        stocks_qls["amount_internally_moving"] = pd.to_numeric(stocks_qls["amount_internally_moving"], errors='coerce')
        # set minimum amount_internally_moving to 0, any negative value will be set to 0
        stocks_qls["amount_internally_moving"] = stocks_qls["amount_internally_moving"].clip(lower=0)
        stocks_qls["amount_backorder"] = stocks_qls["amount_backorder"].clip(lower=0)
        stocks_qls["stockLevel"] = stocks_qls["amount_available"] - stocks_qls["amount_backorder"] + stocks_qls["amount_internally_moving"]
        stocks_qls = stocks_qls[["sku", "stockLevel"]]
        stocks_qls["stockLevel"] = stocks_qls["stockLevel"].apply(try_convert_to_int)

    if stocks_qls is not None:
        # print message to log
        print("DEBUG - stocks_qls.snapshot loaded to parent-snapshots folder")
        #stocks_qls.to_csv(f"{PARENT_SNAPSHOT_DIR}/stocks_qls.snapshot.csv", index=False)
        snapshot_records(stocks_qls, "stocks_qls", SNAPSHOT_DIR, pk="sku")
        del stocks_qls

        #copy stocks_qls to parent-snapshots folder
        stocks_qls_snapshot = get_snapshot("stocks_qls", SNAPSHOT_DIR)
        stocks_qls_snapshot.to_csv(f"{PARENT_SNAPSHOT_DIR}/stocks_qls.snapshot.csv", index=False)
        del stocks_qls_snapshot

#--------------------------------------------------------------


###
products = input.get("products", dtype="object")

#drop duplicates on products by id
if products is not None:
    products = products.drop_duplicates(subset=['id'], keep='last')

    # remove rows where ean codis null or empty
    products = products[products["ean"].notna()]
    products = products[products["ean"] != ""]
    if len(products) == 0:
        products = None

#--------------------------------------------------------------
# PRODUCT DELETIONS
deleted_products = None
if sync_product_deletions and products is not None:
    print("Syncing product deletions...")

    deleted_products = get_snapshot("products", SNAPSHOT_DIR)

    if deleted_products is not None:
        deleted_products["articleCode"] = deleted_products["articleCode"].astype(str)
        products["id"] = products["id"].astype("str")
        deleted_products = deleted_products[~deleted_products['articleCode'].isin(products['id'])]

        # stock_prods = None
        # stock_prods=input.get("products_stock", dtype="object")
        # if stock_prods is not None:
        #     stock_prods["id"] = stock_prods["id"].astype("str")
        #     deleted_products = deleted_products[~deleted_products['articleCode'].isin(stock_prods['id'])]
        #     del stock_prods

    if len(deleted_products) == 0:
        deleted_products = None

    if deleted_products is not None:
        deleted_products['status'] = 'disabled'
        #replace concat_attributes column with deleted to mark the ones disabled by this process
        deleted_products["concat_attributes"] = "deleted"
# PRODUCT DELETIONS
#--------------------------------------------------------------

products_stock = input.get("products_stock", dtype="object")
#drop duplicates on products_stock by id
if products_stock is not None and not sync_prod_stock_only:
    products_stock = products_stock.drop_duplicates(subset=['id'], keep='last')
    products_stock["amount_available"] = products_stock["amount_available"].apply(round_to_2)
    products_stock["amount_backorder"] = products_stock["amount_backorder"].apply(round_to_2)
    products_stock["amount_internally_moving"] = products_stock["amount_internally_moving"].apply(round_to_2)

    products_stock["amount_available"] = pd.to_numeric(products_stock["amount_available"], errors='coerce')
    products_stock["amount_backorder"] = pd.to_numeric(products_stock["amount_backorder"], errors='coerce')
    products_stock["amount_internally_moving"] = pd.to_numeric(products_stock["amount_internally_moving"], errors='coerce')
    # set minimum amount_internally_moving to 0, any negative value will be set to 0
    products_stock["amount_internally_moving"] = products_stock["amount_internally_moving"].clip(lower=0)
    products_stock["amount_backorder"] = products_stock["amount_backorder"].clip(lower=0)
    products_stock["stockLevel"] = products_stock["amount_available"] - products_stock["amount_backorder"] + products_stock["amount_internally_moving"]
    products_stock = products_stock[["id", "stockLevel"]]
    products_stock["stockLevel"] = products_stock["stockLevel"].apply(try_convert_to_int)
    products_stock = products_stock.rename(columns={"id": "articleCode"})

if products is not None:
    # Keeping only relevant columns
    products = products[
        [
            "name",
            "id",
            "suppliers",
            "sku",
            "price_store",
            "price_cost",
            "ean",
            "created"  
        ]
    ]

    products = products.rename(
        columns={
            "name": "name",
            "id": "articleCode",
            "ean": "eanCode",
            "sku": "skuCode",
            "created": "createdAtRemote"
        }
    )

    for index, row in products.iterrows():
        try:
            converted_date = pd.to_datetime(row['createdAtRemote']).strftime("%Y-%m-%dT%H:%M:%SZ")
            products.at[index, 'createdAtRemote'] = converted_date
        except pd.errors.OutOfBoundsDatetime:
            # Handle out-of-bounds datetime values by setting the date to an empty string
            products.at[index, 'createdAtRemote'] = ""

products_no_stock = None
if products is not None and products_stock is not None:
    products = products.merge(
        products_stock,
        how="left",
        left_on="articleCode",
        right_on="articleCode",
    )
    products_stock = products_stock[~products_stock["articleCode"].isin(products["articleCode"])]
    products_no_stock = products[products["stockLevel"].isna()]
    products = products[products["stockLevel"].notna()]

elif products is not None:
    #add stockLevel column to products as nan
    products["stockLevel"] = np.nan
    #separate products with stockLevel nan to another dataframe
    #exists in prods, not in stock
    products_no_stock = products[products["stockLevel"].isna()]
    #drop lines with stockLevel nan
    products = products[products["stockLevel"].notna()]

if products_no_stock is not None and not products_no_stock.empty:
    #drop strockLevel column from products_no_stock
    products_no_stock = products_no_stock.drop(columns=["stockLevel"])
    get_stock_from_snaphot = get_snapshot("products", SNAPSHOT_DIR)
    #Copy stocklevel from get_stock_from_snaphot to products_no_stock
    if get_stock_from_snaphot is not None:
        #set stockLevel to int
        get_stock_from_snaphot["stockLevel"] = get_stock_from_snaphot["stockLevel"].apply(try_convert_to_int)
        get_stock_from_snaphot = get_stock_from_snaphot[["articleCode", "stockLevel"]]
        products_no_stock = products_no_stock.merge(
            get_stock_from_snaphot,
            how="left",
            left_on="articleCode",
            right_on="articleCode",
        )

        products_no_stock["stockLevel"] = products_no_stock["stockLevel"].fillna(0)
    else:
        #exists in prod, missing in stock and snapshot
        products_no_stock["stockLevel"] = products_no_stock["stockLevel"].fillna(0)
            

    products = pd.concat([products, products_no_stock], ignore_index=True)
    del products_no_stock
        

if products is not None:

    #drop lines with no name
    products = products[products["name"].notna()]
    #if name starts with \n or \t , replace that wit nothing
    products["name"] = products["name"].str.replace(r"^\s+", "", regex=True)

    supplier_products_bundle = input.get("supplier_products", dtype="object")
    #drop duplicates on supplier_products by id
    if supplier_products_bundle is not None:
        supplier_products_bundle = supplier_products_bundle.drop_duplicates(subset=['id'], keep='last')
    
    #keep only id and bundle_products columns from supplier_products
    if supplier_products_bundle is not None:
        supplier_products_bundle = supplier_products_bundle[["id", "bundle_products"]]
        #if bundle_products is [] false, else true
        supplier_products_bundle["bundle_products"] = supplier_products_bundle["bundle_products"].apply(lambda x: False if x == "[]" else True)

    #add bundle_products from supplier_products to products
    if supplier_products_bundle is not None and products is not None:
        products = products.merge(
            supplier_products_bundle,
            how="left",
            left_on="articleCode",
            right_on="id",
        )
        #rename bundle_products to assembled
        products = products.rename(columns={"bundle_products": "assembled"})
    
stock_variation = get_snapshot("products", SNAPSHOT_DIR)
if stock_variation is not None:
    stock_variation = stock_variation.drop(columns=["optiply_id", "concat_attributes"])

if stock_variation is not None and not stock_variation.empty and products_stock is not None and not products_stock.empty:
    #keep only lines where status is enabled
    stock_variation = stock_variation[stock_variation["status"] == "enabled"]
    if not stock_variation.empty:
        #if productstock is not empty
        if not products_stock.empty:
            stock_variation = stock_variation.merge(
                products_stock[["articleCode", "stockLevel"]],
                how="inner",
                on="articleCode",
                suffixes=("", "_new"))
            #force stockLevel to be int
            #drop lines where stockLevel is null
            stock_variation = stock_variation[stock_variation["stockLevel"].notna()]
            stock_variation = stock_variation[stock_variation["stockLevel_new"].notna()]
            stock_variation["stockLevel"] = stock_variation["stockLevel"].apply(try_convert_to_int)
            stock_variation["stockLevel_new"] = stock_variation["stockLevel_new"].astype(int)
            #delete lines where stockLevel is equal to stockLevel_new
            stock_variation = stock_variation[stock_variation["stockLevel"] != stock_variation["stockLevel_new"]]
            #drop columns stockLevel and rename stockLevel_new to stockLevel
            stock_variation = stock_variation.drop(columns=["stockLevel"])
            stock_variation = stock_variation.rename(columns={"stockLevel_new": "stockLevel"})
            stock_variation = stock_variation[["name", "articleCode", "suppliers", "skuCode", "price_store", "price_cost", "eanCode", "assembled", "stockLevel", "createdAtRemote"]]
            #copy articleCode to id
            stock_variation["id"] = stock_variation["articleCode"]
else:
    stock_variation=None

del products_stock
if products is not None and stock_variation is not None:
    products = pd.concat([products, stock_variation], ignore_index=True)
    del stock_variation 

if products is not None:
    products["stockLevel"] = products["stockLevel"].apply(round_to_2)
    products["price"] = products["price_store"].apply(round_to_2)
    products["price_cost"] = products["price_cost"].apply(round_to_2)
    products["eanCode"] = products["eanCode"].astype(str)
    products["eanCode"] = products["eanCode"].apply(integer_converter)
    products["skuCode"] = products["skuCode"].fillna("")
    products["eanCode"] = products["eanCode"].fillna("")
    products["unlimitedStock"] = False
    products["status"] = "enabled"
    products["assembled"] = products["assembled"].apply(convert_to_bool)
else:
    products = pd.DataFrame(
        columns=[
            "articleCode",
            "name",
            "stockLevel",
            "price",
            "eanCode",
            "skuCode",
            "unlimitedStock",
            "status",
            "assembled",
            "createdAtRemote"
        ]
    )


products_snapshot = get_snapshot("products", SNAPSHOT_DIR)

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

        update_products = update_products.merge(
            products_snapshot[["articleCode", "optiply_id", "concat_attributes"]],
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
            "eanCode",
            "assembled",
            "status",
            "createdAtRemote"
        ]
    )

    #delete line where concat_new_attributes is equal to concat_attributes
    update_products = update_products[update_products["concat_new_attributes"] != update_products["concat_attributes"]]

    #delete columns concat_attributes and rename concat_new_attributes to concat_attributes
    update_products = update_products.drop(columns=["concat_attributes"])
    update_products = update_products.rename(columns={"concat_new_attributes": "concat_attributes"})

## If the state id is in the new_products table, then discart it!

if (
    state_json is not None
    and new_products is not None
    and new_products["articleCode"].isin([state_json.get("articleCode")]).sum() > 0
):
    state_json = None


if new_products is not None and not new_products.empty:
    new_products["price"] = new_products["price"].apply(check_price)
    
    # Preparing the URL
    new_products_ = new_products.copy()
    del new_products
    new_products_ = new_products_.reset_index(drop=True)
    url = f"{optiply_base_url}/products?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    new_products_["optiply_id"] = None
    new_products_["optiply_uuid"] = None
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
                            "stockLevel": int(float(row["stockLevel"])),
                            "articleCode": row["articleCode"],
                            "eanCode":row["eanCode"],
                            "unlimitedStock": row["unlimitedStock"],
                            "remoteId": row["articleCode"],
                            "assembled": row["assembled"],
                            "createdAtRemote": row["createdAtRemote"],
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
            new_products_.loc[i, "optiply_uuid"] = str(response.json()["data"]["attributes"]["uuid"])
            
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out products without 'optiply_id' (Non posted records)
        new_products_ = new_products_[~new_products_["optiply_uuid"].isna()]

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
            "eanCode",
            "assembled",
            "status",
            "createdAtRemote"
            ]
        )

        snapshot_records(new_products_, "products", SNAPSHOT_DIR, pk="articleCode")
        del new_products_
        
if update_products is not None or deleted_products is not None:
    # Concatenate products and deleted_products
    update_products = pd.concat([update_products,deleted_products],ignore_index=True)
    del deleted_products

#--------------------------------------------------------------
#if update_products not none replace NaN values with empty string
if update_products is not None:
    update_products=update_products.fillna("")

update_products_404=[]
if update_products is not None:
    update_products_404 = pd.DataFrame(columns=update_products.columns)
    update_products["price"] = update_products["price"].apply(check_price)
    #set optiply_id to int
    update_products["optiply_id"] = update_products["optiply_id"].apply(try_convert_to_int)
    if "optiply_uuid" in update_products.columns:
        update_products["optiply_uuid"] = None

    try:
        # Iterating produtcs
        for i, row in update_products.iterrows():
            product_optiplyId = row['optiply_id']
            # Preparing the URL
            url = f"{optiply_base_url}/products/{product_optiplyId}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"
            #replace Nan in eanCode with null
            if pd.isnull(row["eanCode"]):
                row["eanCode"] = ""
            # preparing payload
            pre_payload = {
                            "data": {
                                "type": "products",
                                "attributes": {
                                    "price": row["price"],
                                    "name": row["name"],
                                    "skuCode": row["skuCode"],
                                    "stockLevel": int(float(row["stockLevel"])),
                                    "articleCode": row["articleCode"],
                                    "eanCode": row["eanCode"],
                                    "status": row["status"],
                                    "assembled": row["assembled"],
                                    "createdAtRemote": row["createdAtRemote"],
                                    "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                        "%Y-%m-%dT%H:%M:%SZ"
                                    ),
                                },
                            }
                        }
            if row["assembled"] == "":
                pre_payload["data"]["attributes"].pop("assembled", None)
            # set final payload as JSON
            payload = json.dumps(pre_payload)
            # Send the updated product
            response = auth._request("PATCH", url=url, data=payload)
            update_products.loc[i, "optiply_uuid"] = str(response.json()["data"]["attributes"]["uuid"])
            update_products.loc[i, "response_code"] = response.status_code
            if response.status_code == 404:
                #add line i to update_products_404
                update_products_404 = update_products_404.append(row, ignore_index=True)
                update_products = update_products.drop(i)
                continue
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        if "response_code" in update_products.columns:
            # keep only records where response code is 200 and drop unnecessary columns
            update_products = update_products[update_products["response_code"] == 200]
            # drop columns response_code
            update_products = update_products.drop(columns=["response_code"])
        # Appending product information on optiply_products table
        snapshot_records(update_products, "products", SNAPSHOT_DIR, pk="articleCode")
        del update_products
        products = get_snapshot("products", SNAPSHOT_DIR)

if update_products_404 is not None and len(update_products_404) > 0:
    delete_from_snapshot(update_products_404, "products", SNAPSHOT_DIR, pk="optiply_id")
products_snapshot = get_snapshot("products", SNAPSHOT_DIR)


###SELL ORDERS início
orders = input_data.get("sell_orders_v2")
products = get_snapshot("products", SNAPSHOT_DIR)
# Se houver dados
if orders is not None and not orders.empty:
    # Deduplicar
    orders = orders.drop_duplicates(subset=['id'], keep='last')
    # Selecionar colunas e renomear
    orders = orders[["created", "id", "cancelled", "fulfillment_order_products", "total_price"]].copy()
    orders = orders.rename(columns={
        "created": "createdAt",
        "total_price": "totalValue"
    })
    # Preencher valores nulos
    orders["totalValue"] = orders["totalValue"].fillna(0)
    orders["fulfillment_order_products"] = orders["fulfillment_order_products"].fillna("[]")
    orders["cancelled"] = orders["cancelled"].fillna("")
    # Filtrar pedidos com produtos
    orders = orders[orders["fulfillment_order_products"] != "[]"]
    # Criar cópia para trabalhar produtos
    order_lines_copy = orders.copy()
    # Corrigir escapes
    order_lines_copy["fulfillment_order_products"] = order_lines_copy["fulfillment_order_products"].astype(str).str.replace(
        r"\\\\", r"\\", regex=True
    )

    # Extrair lista de produtos
    def extract_data(json_str):
        try:
            parsed = eval(json_str) if isinstance(json_str, str) else json_str
            return parsed.get("data", [])
        except Exception:
            return []

    order_lines_copy["product_rows"] = order_lines_copy["fulfillment_order_products"].apply(extract_data)
    # explode produtos em linhas
    order_lines_copy = order_lines_copy.explode("product_rows")
    # Expandir apenas os campos necessários
    product_fields = pd.json_normalize(order_lines_copy["product_rows"])[[
        "product_id", "price_per_unit", "amount_ordered", "name",
        "shop_integration_reference", "hs_code", "amount_reserved"
    ]].rename(columns={
        "product_id": "articleCode",
        "price_per_unit": "price_store",
        "amount_ordered": "quantity",
        "name": "name",
        "shop_integration_reference": "skuCode",
        "hs_code": "eanCode",
        "amount_reserved": "stockLevel"
    })

    order_lines_copy = pd.concat([
        order_lines_copy[["id"]].reset_index(drop=True),
        product_fields.reset_index(drop=True)
    ], axis=1)
    # Tratar nulos
    order_lines_copy["eanCode"] = order_lines_copy["eanCode"].fillna("")
    order_lines_copy["price_store"] = order_lines_copy["price_store"].fillna(0)
    order_lines_copy["quantity"] = order_lines_copy["quantity"].fillna(0)
    #calcular subtotalValue
    order_lines_copy["subtotalValue"] = order_lines_copy["price_store"] * order_lines_copy["quantity"]
    # Juntar com snapshot
    products = products[["articleCode", "optiply_id"]].rename(
        columns={"optiply_id": "product_optiply_id"}
    )
    order_lines_copy = order_lines_copy.merge(products, how="left", on="articleCode")
    order_lines_copy["product_optiply_id"] = order_lines_copy["product_optiply_id"].fillna("")
    order_lines_copy = order_lines_copy[order_lines_copy["product_optiply_id"] != ""]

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
        update_orders = update_orders.merge(
            orders_snapshot[["optiply_id", "id"]],
            how="left",
            on="id",
        )
    else:
        # If no updateble orders are given, then this should be none
        update_orders = None

    # If there are updatable orders check the date modified and filter it by it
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
    new_orders_ = new_orders_.reset_index(drop=True)
    url = f"{optiply_base_url}/sellOrders?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"
    new_orders_["optiply_id"] = None
    new_orders_["optiply_uuid"] = None
    # Iterating new_orders
    try:
        for i, row in new_orders_.iterrows():
            order_lines_dummy = order_lines_copy[order_lines_copy["id"] == row["id"]]
            #set product_optiply_id to int
            order_lines_dummy["product_optiply_id"] = order_lines_dummy["product_optiply_id"].apply(try_convert_to_int)
            lines = []
            for j, row2 in order_lines_dummy.iterrows():
                if not row2["product_optiply_id"]:
                    #drop the row
                    order_lines_dummy = order_lines_dummy.drop(j)
                else:
                    product_id = row2["product_optiply_id"]
                lines.append(
                    {
                        "subtotalValue": round(float(row2["subtotalValue"]), 2),
                        "productId": product_id, 
                        "quantity": int(row2["quantity"]),
                        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                            "%Y-%m-%dT%H:%M:%SZ"
                        ),
                    }
                )

            # if len(lines) == 0 do not create the order - Xavier_15JUN2023
            if len(lines) == 0:
                continue
            # preparing payload for orders
            payload = json.dumps(
                {
                    "data": {
                        "type": "sellOrders",
                        "attributes": {
                            "placed": row["createdAt"].split("+")[0] + "Z",
                            "totalValue": sum(line["subtotalValue"] for line in lines),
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
            new_orders_.loc[i, "optiply_uuid"] = str(response.json()["data"]["attributes"]["uuid"])
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out orders without 'optiply_id' (Non posted records)
        new_orders_ = new_orders_[~new_orders_["optiply_uuid"].isna()]
        #drop products column
        new_orders_ = new_orders_.drop(columns=["fulfillment_order_products"])
        snapshot_records(new_orders_, "orders", SNAPSHOT_DIR, pk="id")
        del new_orders_
        orders = get_snapshot("orders", SNAPSHOT_DIR)

deleted_sell_orders_snapshot = get_snapshot("deleted_sell_orders", SNAPSHOT_DIR)
if deleted_sell_orders is not None:
    deleted_sell_orders["id"] = deleted_sell_orders["id"].astype(str)
    #remove  duplicated from deleted_sell_orders on id column
    deleted_sell_orders = deleted_sell_orders.drop_duplicates(subset=['id'], keep='last')
    if deleted_sell_orders_snapshot is not None:
        deleted_sell_orders_snapshot["id"] = deleted_sell_orders_snapshot["id"].astype(str)
        mask = deleted_sell_orders["optiply_id"].isin(list(deleted_sell_orders_snapshot["optiply_id"]))
        # Applying the Mask
        deleted_sell_orders = deleted_sell_orders[~mask]
        del mask
        #set optiply_id to int
        deleted_sell_orders["optiply_id"] = deleted_sell_orders["optiply_id"].apply(try_convert_to_int)

    # Iterating produtcs
    for i, row in deleted_sell_orders.iterrows():
        try:
            sell_order_id =row['optiply_id']
            # Preparing the URL
            url = f"{optiply_base_url}/sellOrders/{sell_order_id}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

            # Send the updated product
            response = auth._request("DELETE", url=url)

            if response.status_code == 404:
                print(f"Record is already deleted in Optiply, skipping this record.")
                continue
            
        except:
            raise Exception(
            f"ETL FAILED WHILE DELETING RECORDS -- SNAPSHOTTING DELETED RECORDS"
        )
        finally:
            # Creating a snapshot of the deleted sell_orders table 
            snapshot_records(deleted_sell_orders, "deleted_sell_orders", SNAPSHOT_DIR, pk="id")
    del deleted_sell_orders


## suppliers
suppliers = input_data.get("suppliers")

if suppliers is not None:
    # Keeping only relevant columns
    suppliers = suppliers[["name", "id"]]

suppliers_snapshot = get_snapshot("suppliers", SNAPSHOT_DIR)
if suppliers_snapshot is not None:
    suppliers_snapshot["id"] = suppliers_snapshot["id"].astype(str)
    #rename column name to name_snapshot
    suppliers_snapshot = suppliers_snapshot.rename(columns={"name": "name_snapshot"})

if suppliers_snapshot is not None and suppliers is not None:

    # mask to filter in/out the suppliers present on the snapshot
    suppliers["id"] = suppliers["id"].astype(str)
    mask = suppliers["id"].isin(list(suppliers_snapshot["id"]))

    # Applying the Mask
    new_suppliers = suppliers[~mask]
    update_suppliers = suppliers[mask]
    del suppliers

    del mask

    # If there are updatable suppliers
    if not update_suppliers.empty:

        update_suppliers = update_suppliers.merge(
            suppliers_snapshot[["id", "optiply_id", "name_snapshot"]],
            how="left",
            on="id",
        )
    else:
        # If no updateble suppliers are given, then this should be none
        update_suppliers = None
else:
    new_suppliers = suppliers
    update_suppliers = None
    del suppliers

#delete lines from update_suppliers if name is equal to name_snapshot
if update_suppliers is not None:
    update_suppliers = update_suppliers[update_suppliers["name"] != update_suppliers["name_snapshot"]]
    update_suppliers = update_suppliers.drop(columns=["name_snapshot"])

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
    del new_suppliers
    new_suppliers_ = new_suppliers_.reset_index(drop=True)
    url = f"{optiply_base_url}/suppliers?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    new_suppliers_["optiply_id"] = None
    new_suppliers_["optiply_uuid"] = None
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
            new_suppliers_.loc[i, "optiply_uuid"] = str(response.json()["data"]["attributes"]["uuid"])
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out suppliers without 'optiply_id' (Non posted records)
        new_suppliers_ = new_suppliers_[~new_suppliers_["optiply_uuid"].isna()]
        snapshot_records(new_suppliers_, "suppliers", SNAPSHOT_DIR, pk="id")
        del new_suppliers_
        suppliers = get_snapshot("suppliers", SNAPSHOT_DIR)

if update_suppliers is not None:
    #set optiply_id to int
    update_suppliers["optiply_id"] = update_suppliers["optiply_id"].apply(try_convert_to_int)

    # Iterating suppliers
    for i, row in update_suppliers.iterrows():
        optiply_id = row["optiply_id"]

        # Preparing the URL
        url = f"{optiply_base_url}/suppliers/{optiply_id}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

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
        update_suppliers.loc[i, "optiply_uuid"] = str(response.json()["data"]["attributes"]["uuid"])

    # Appending product information on optiply_supplier table
    snapshot_records(update_suppliers, "suppliers", SNAPSHOT_DIR, pk="id")
    del update_suppliers


suppliers_snapshot = get_snapshot("suppliers", SNAPSHOT_DIR)

## supplier_products

supplier_products = input.get("supplier_products", dtype="object") if use_supplier_products else None

#drop duplicates on supplier_products by id
if supplier_products is not None:
    supplier_products = supplier_products.drop_duplicates(subset=['id'], keep='last')
supplier_products_snapshot = get_snapshot("supplier_products", SNAPSHOT_DIR)
delete_supplier_products = None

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
                "order_unit"
            ]
        ]

        #copy lines with suppliers columns =[] to a new dataframe called delete_supplier_products
        delete_supplier_products = supplier_products[supplier_products['suppliers'] == "[]"]

        if delete_supplier_products is not None and supplier_products_snapshot is not None:
            delete_supplier_products = delete_supplier_products[
                [
                    "id"
                ]
            ]

            #delete_supplier_products = delete_supplier_products[delete_supplier_products["id"].isin(supplier_products_snapshot["articleCode"])]

            # Extrai o primeiro ID e compara diretamente sem criar nova coluna
            delete_supplier_products = delete_supplier_products[
                delete_supplier_products["id"].isin(supplier_products_snapshot["supprod_id"].str.split("_|_").str[0])]

            supplier_products_snapshot["articleCode"] = supplier_products_snapshot["articleCode"].astype(str)
            delete_supplier_products["id"] = delete_supplier_products["id"].astype(str)
            #delete_supplier_products = pd.merge(delete_supplier_products, supplier_products_snapshot[["articleCode", "supplierproduct_OP_id","supprod_id" ]], how="left", left_on="id", right_on="articleCode")
            delete_supplier_products = pd.merge(
                delete_supplier_products,
                supplier_products_snapshot[["articleCode", "supplierproduct_OP_id", "supprod_id"]]
                    .assign(supprod_id_clean = supplier_products_snapshot["supprod_id"].str.split("_|_").str[0]),
                how="left",
                left_on="id",
                right_on="supprod_id_clean"
            )


        else:
            delete_supplier_products = None

        # EFiltering rows without supplier
        supplier_products = supplier_products[supplier_products['suppliers'] != "[]"]

        if len(supplier_products):
            supplier_products = gs.explode_json_to_rows(supplier_products, "suppliers")
            supplier_products = supplier_products.rename(
            columns={
                "suppliers.name": "supplierName",
                "suppliers.id": "supplierId",
                "suppliers._joinData.supplier_code": "supplier_code"
            })
    
            supplier_products = supplier_products[
                [
                "name",
                "id",
                "sku",
                "ean",
                "supplierName",
                "supplierId",
                "product_master_cartons",
                "price_cost",
                "supplier_code",
                "order_unit"
                ]
            ]

            supplier_products = supplier_products.rename(
                columns={
                    "id": "articleCode",
                    "sku": "skuCode",
                    "ean": "eanCode",
                    "price_cost": "price"
                }
            )

            #reset index
            supplier_products = supplier_products.reset_index(drop=True)
            supplier_products["eanCode"] = supplier_products["eanCode"].apply(integer_converter)
            supplier_products["skuCode"] = supplier_products["skuCode"].fillna("")
            supplier_products["eanCode"] = supplier_products["eanCode"].fillna("")
            supplier_products["supplier_code"] = supplier_products["supplier_code"].fillna("")
            supplier_products["price"] = supplier_products["price"].fillna(0)


    if supplier_products is not None and not supplier_products.empty:

        if sync_lotsizes==True:
            if sync_lotsize_from_mastercartons==True:
                # Iterating supplier_products
                try:
                    for i, row in supplier_products.iterrows():
                        row_json = json.loads(row.to_json())
                        if row_json["product_master_cartons"] != "[]":
                            #we choose the minimum amount value from the product_master_carton array as lotSize
                            product_master_carton = literal_eval(row_json["product_master_cartons"])
                            amounts = list(map(lambda product: product["amount"],product_master_carton))
                            lotSize = min(amounts) or 1  
                        else: 
                            lotSize = 1
                            
                        supplier_products.at[i, 'lotSize'] = lotSize
                except:
                    print("Error while calculating lotSize from product_master_cartons")
                finally:
                    #delete column product_master_cartons
                    supplier_products = supplier_products.drop(columns=["product_master_cartons"])
                    supplier_products["lotSize"] = supplier_products["lotSize"].astype(int)
            elif sync_lotsize_from_mastercartons==False:
                supplier_products["lotSize"] = supplier_products["order_unit"]
            else:
                supplier_products["lotSize"] = 1
        else:
            supplier_products["lotSize"] = 1

        #create column called supprod_id with articleCode and supplierId separated by _|_ 
        supplier_products["supprod_id"] = supplier_products["articleCode"] + "_|_" + supplier_products["supplierId"]
    else:
        supplier_products = None
    #drop order_unit column
    if supplier_products is not None:
        supplier_products = supplier_products.drop(columns=["order_unit"])
        #fillna lotSize with 1
        supplier_products["lotSize"] = supplier_products["lotSize"].fillna(1)


if supplier_products_snapshot is not None and supplier_products is not None:
    # mask to filter in/out the supplier_products present on the snapshot
    mask = supplier_products["supprod_id"].isin(
        list(supplier_products_snapshot["supprod_id"])
    )
    #create a copy of supplier_products_snapshot
    supprod_for_delete = get_snapshot("supplier_products", SNAPSHOT_DIR)

    supplier_products = supplier_products.merge(
        products_snapshot[["articleCode", "optiply_id"]],
        how="inner",
        on="articleCode"
    )
    #rename optiply_id to product_OP_id
    supplier_products = supplier_products.rename(columns={"optiply_id": "product_OP_id"})
    

    #make sure optiply_id is int
    supplier_products["product_OP_id"] = supplier_products["product_OP_id"].apply(integer_converter)
    supprod_for_delete["product_OP_id"] = supprod_for_delete["product_OP_id"].apply(integer_converter)
    supprod_for_delete = supprod_for_delete[supprod_for_delete["product_OP_id"].isin(supplier_products["product_OP_id"])]
    supprod_for_delete = supprod_for_delete[~supprod_for_delete["supprod_id"].isin(supplier_products["supprod_id"])]
    #drop product_OP_id column from supplier_products
    supplier_products = supplier_products.drop(columns=["product_OP_id"])

    #keep only supplierproduct_OP_id, articleCode and supplier_OP_id columns from supprod_for_delete
    supprod_for_delete = supprod_for_delete[["supplierproduct_OP_id", "articleCode", "supprod_id"]]
    #create id column in supprod_for_delete wjth articleCode data
    supprod_for_delete["id"] = supprod_for_delete["articleCode"]
    #add supprod_for_delete to delete_supplier_products
    delete_supplier_products = pd.concat([delete_supplier_products,supprod_for_delete],ignore_index=True)
    #remove duplicates from delete_supplier_products using supplierproduct_OP_id column
    delete_supplier_products = delete_supplier_products.drop_duplicates(subset=["supplierproduct_OP_id"])
    del supprod_for_delete

    # Applying the Mask
    new_supplier_products = supplier_products[~mask]
    update_supplier_products = supplier_products[mask]
    del mask

    if not update_supplier_products.empty:
        update_supplier_products = update_supplier_products.merge(
            supplier_products_snapshot[["supprod_id", "concat_attributes", "supplierproduct_OP_id","product_OP_id", "supplier_OP_id"]],
            how="left",
            on="supprod_id",
        )
    else:
        # If no updateble supplier_products are given, then this should be none
        update_supplier_products = None
else:
    new_supplier_products = supplier_products
    update_supplier_products = None


if update_supplier_products is not None:

    if(sync_sp_price==False):
        update_supplier_products["price"] = 0
    if(sync_lotsizes==False):
        update_supplier_products["lotSize"] = 0

    update_supplier_products["price"] = update_supplier_products["price"].astype(str)
    update_supplier_products["lotSize"] = update_supplier_products["lotSize"].astype(str)
    update_supplier_products["new_concat_attributes"] = concat_columns(
        update_supplier_products,
        [
            "name",
            "skuCode",
            "price",
            "eanCode",
            "supplierName",
            "lotSize",
            "supplier_code"
        ]
    )

    #delete lines where concat_attributes equal to new_concat_attributes, delete concat_attributes and rename new_concat_attributes to concat_attributes
    update_supplier_products = update_supplier_products[update_supplier_products["concat_attributes"] != update_supplier_products["new_concat_attributes"]]
    update_supplier_products = update_supplier_products.drop(columns=["concat_attributes"])
    update_supplier_products = update_supplier_products.rename(columns={"new_concat_attributes": "concat_attributes"})


#get optiply_id from product_snapshot to new_supplier_products if both exist and not empty
if new_supplier_products is not None and products_snapshot is not None:
    new_supplier_products = new_supplier_products.merge(
        products_snapshot[["articleCode", "optiply_id"]],
        how="inner",
        on="articleCode"
    )
    del products_snapshot
    new_supplier_products = new_supplier_products.rename(columns={"optiply_id": "product_OP_id"})
    #merge with suppliers_snapshot to get optiply_id matching supplierId FROM supplier_products with id FROM suppliers_snapshot
    new_supplier_products = new_supplier_products.merge(
        suppliers_snapshot[["id", "optiply_id"]],
        how="inner",
        left_on="supplierId",
        right_on="id"
    )
    new_supplier_products = new_supplier_products.rename(columns={"optiply_id": "supplier_OP_id"})
    #delete column id
    new_supplier_products = new_supplier_products.drop(columns=["id"])

    #delete lines where supplier_OP_id or product_OP_id is null
    new_supplier_products = new_supplier_products[new_supplier_products["supplier_OP_id"].notnull()]
    new_supplier_products = new_supplier_products[new_supplier_products["product_OP_id"].notnull()]

#delete duplicate lines from new_supplier_products using supprod_id
if new_supplier_products is not None:
    new_supplier_products = new_supplier_products.drop_duplicates(subset=["supprod_id"])
    #convert column from str to number

    #apply check_price function to price column
    new_supplier_products["price"] = new_supplier_products["price"].apply(check_price)

#############Update Supplier_Products###########
if update_supplier_products is not None:

    #fill supplier_code with articleCode if empty
        #set supplier_code to be equal to articleCode if empty
    new_supplier_products["supplier_code"] = new_supplier_products["supplier_code"].apply(lambda x: x if x != "" else None)
    #new_supplier_products["supplier_code"] = new_supplier_products["supplier_code"].fillna(new_supplier_products["articleCode"])
    new_supplier_products["supplier_code"] = new_supplier_products["supplier_code"].fillna("")


    #drop articleCode column
    update_supplier_products = update_supplier_products.drop(columns=["articleCode"])
    #rename supplier_code column to articleCode
    update_supplier_products = update_supplier_products.rename(columns={"supplier_code": "articleCode"})
    #add collumn response to update_supplier_products
    update_supplier_products["response"] = None
    update_supplier_products = update_supplier_products[~update_supplier_products["supplierproduct_OP_id"].isna()]
    update_supplier_products["price"] = update_supplier_products["price"].apply(check_price)
    #force supplierproduct_OP_id to be int
    update_supplier_products["supplierproduct_OP_id"] = update_supplier_products["supplierproduct_OP_id"].apply(try_convert_to_int)
    if "supplierproduct_OP_uuid" in update_supplier_products.columns:
        update_supplier_products["supplierproduct_OP_uuid"] = None
    # Iterating update supplier produtcs
    try:
            
        for i, row in update_supplier_products.iterrows():
            # Preparing the URL
            url = f"{optiply_base_url}/supplierProducts/{row['supplierproduct_OP_id']}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"
            # preparing payload
            pre_payload = {
                    "data": {
                        "type": "supplierProducts",
                        "attributes": {
                            "price": row["price"],
                            "name": row["name"],
                            "skuCode": row["skuCode"],
                            "lotSize": int(row["lotSize"]),
                            "articleCode": row["articleCode"],
                            "eanCode": row["eanCode"],
                            "status": "enabled",
                            "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                "%Y-%m-%dT%H:%M:%SZ"
                            ),
                        },
                    }
                }
                    
            if not sync_lotsizes:
                pre_payload["data"]["attributes"].pop("lotSize", None)
            if not sync_sp_price:
                pre_payload["data"]["attributes"].pop("price", None)
            if not sync_sp_sku:
                pre_payload["data"]["attributes"].pop("skuCode", None)

            # set final payload as JSON
            payload = json.dumps(pre_payload)
            
            # Send the updated product
            response = auth._request("PATCH", url=url, data=payload)
            update_supplier_products.loc[i, "response"] = response.status_code
            update_supplier_products.loc[i, "supplierproduct_OP_uuid"] = str(response.json()["data"]["attributes"]["uuid"])

            if response.status_code == 404:
                continue

    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        create_supplier_products = update_supplier_products[update_supplier_products["response"] == 404]
        update_supplier_products = update_supplier_products[update_supplier_products["response"] == 200]
        #drop column response
        update_supplier_products = update_supplier_products.drop(columns=["response"])
        create_supplier_products = create_supplier_products.drop(columns=["response"])
        #delete the supplier_product from the snapshot
        delete_from_snapshot(create_supplier_products, "supplier_products", SNAPSHOT_DIR, pk="supprod_id")
        #append the row dataframe to the new_supplier_products dataframe
        new_supplier_products = pd.concat([new_supplier_products, create_supplier_products], ignore_index=True, sort=False)
        snapshot_records(update_supplier_products, "supplier_products", SNAPSHOT_DIR, pk="supprod_id")
    del update_supplier_products
    del create_supplier_products

supplierProducts409 = []
if new_supplier_products is not None and not new_supplier_products.empty:

    #set supplier_code to be equal to articleCode if empty
    new_supplier_products["supplier_code"] = new_supplier_products["supplier_code"].apply(lambda x: x if x != "" else None)
    #new_supplier_products["supplier_code"] = new_supplier_products["supplier_code"].fillna(new_supplier_products["articleCode"])
    new_supplier_products["supplier_code"] = new_supplier_products["supplier_code"].fillna("")


    #drop articleCode column
    new_supplier_products = new_supplier_products.drop(columns=["articleCode"])
    #rename supplier_code column to articleCode
    new_supplier_products = new_supplier_products.rename(columns={"supplier_code": "articleCode"})
    # Preparing the URL
    new_supplier_products_ = new_supplier_products.copy()
    del new_supplier_products
    new_supplier_products_ = new_supplier_products_.reset_index(drop=True)
    new_supplier_products_["supplierproduct_OP_id"] = None
    new_supplier_products_["supplierproduct_OP_uuid"] = None
    #set product_OP_id and supplier_OP_id to int
    new_supplier_products_["product_OP_id"] = new_supplier_products_["product_OP_id"].apply(try_convert_to_int)
    new_supplier_products_["supplier_OP_id"] = new_supplier_products_["supplier_OP_id"].apply(try_convert_to_int)
    # Iterating supplier_products
    try:
        for i, row in new_supplier_products_.iterrows():

            # Check if the row has supplier
            if not row["supplierName"]:
                print(f"DEBUG - Product without supplier")
                continue
            else:
                pre_payload = {
                        "data": {
                            "type": "supplierProducts",
                            "attributes": {
                                "price": row["price"],
                                "name": row["name"],
                                "skuCode": row["skuCode"],
                                "lotSize": row["lotSize"],
                                "articleCode": row["articleCode"],
                                "eanCode": row["eanCode"],
                                "productId": row["product_OP_id"],
                                "supplierId": row["supplier_OP_id"],
                                "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                                    "%Y-%m-%dT%H:%M:%SZ"
                                ),
                            },
                        }
                    }

                if not sync_lotsizes:
                    pre_payload["data"]["attributes"].pop("lotSize", None)
                if not sync_sp_price:
                    pre_payload["data"]["attributes"].pop("price", None)
                if not sync_sp_sku:
                    pre_payload["data"]["attributes"].pop("skuCode", None)

                # set final payload as JSON
                payload = json.dumps(pre_payload)

                # Request to create the supplier_product
                url = f"{optiply_base_url}/supplierProducts?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

                # Request to create the supplier product
                response = auth._request("POST", url=url, data=payload)
                if response.status_code == 409:
                    supplierProducts409.append(row)
                    continue

                # Keeping the data for the new supplier_products
                new_supplier_products_.loc[i, "supplierproduct_OP_id"] = str(
                    response.json()["data"]["id"]
                )
                new_supplier_products_.loc[i, "supplierproduct_OP_uuid"] = str(response.json()["data"]["attributes"]["uuid"])
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out supplier_products without 'supplierproduct_OP_id' (Non posted records)
        new_supplier_products_ = new_supplier_products_[
            ~new_supplier_products_["supplierproduct_OP_id"].isna()
        ]
    #concat concat_attributes in new_supplier_products_
        if(sync_sp_price==False):
            new_supplier_products_["price"] = 0
        if(sync_lotsizes==False):
            new_supplier_products_["lotSize"] = 0
        new_supplier_products_["concat_attributes"] = concat_columns(
            new_supplier_products_,
            [
                "name",
                "skuCode",
                "price",
                "eanCode",
                "supplierName",
                "lotSize",
                "articleCode"
            ]
        )
        snapshot_records(new_supplier_products_, "supplier_products", SNAPSHOT_DIR, pk="supprod_id")
        del new_supplier_products_


    # handle 409 sps#
    if supplierProducts409 is not None and len(supplierProducts409) > 0:
        supplierProducts409 = pd.DataFrame(supplierProducts409)
        # iterating supplierProducts409

        try:
            for i, row in supplierProducts409.iterrows():
                # Add 'productId' to the request parameters
                params = {"filter[supplierId]": row['supplier_OP_id'], "filter[productId]": row['product_OP_id']}
                url = f"{optiply_base_url}/supplierProducts?filter[supplierId]={row['supplier_OP_id']}&filter[productId]={row['product_OP_id']}"

                try:
                    fetchedSupplierProduct = OptiplyAuthenticator.get_data(auth, url)
                    
                    # If found, populate row with optiply_id from fetchedSupplierProduct
                    if fetchedSupplierProduct is not None:
                        supplierProducts409.loc[i, 'supplierproduct_OP_id'] = fetchedSupplierProduct[0]['id']
                        supplierProducts409.loc[i, 'supplierproduct_OP_uuid'] = fetchedSupplierProduct[0]['attributes']['uuid']
                except Exception as e:
                    print(f"An error occurred while processing row {i}: {str(e)}")
        finally:
            # Concatenate attributes in new_supplier_products_
            supplierProducts409["concat_attributes"] = concat_columns(
                supplierProducts409,
                [
                    "name",
                    "skuCode",
                    "price",
                    "eanCode",
                    "supplierName",
                    "lotSize",
                    "articleCode"
                ]
            )
            supplierProducts409 = supplierProducts409[~supplierProducts409["supplierproduct_OP_uuid"].isna()]
            snapshot_records(supplierProducts409, "supplier_products", SNAPSHOT_DIR, pk="supprod_id")
            del supplierProducts409


#############Delete Supplier_Products###########
#condition to avoid not defined error of delete_supplier_products
supplier_products_snapshot = get_snapshot("supplier_products", SNAPSHOT_DIR)

#drop lines where supplierproduct_OP_id is nan
if delete_supplier_products is not None:
    delete_supplier_products = delete_supplier_products[~delete_supplier_products["supplierproduct_OP_id"].isna()]

if delete_supplier_products is not None:
    delete_supplier_products = delete_supplier_products.drop(columns=["id"])
    #set supplierproduct_OP_id to int
    delete_supplier_products["supplierproduct_OP_id"] = delete_supplier_products["supplierproduct_OP_id"].apply(try_convert_to_int)

    try:
        for i, row in delete_supplier_products.iterrows():
            SPOptiplyId = row["supplierproduct_OP_id"]
            #Preparing the URL
            url = f"{optiply_base_url}/supplierProducts/{SPOptiplyId}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"
            response = auth._request("DELETE", url=url)

            if response.status_code == 404:
                continue
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        delete_from_snapshot(delete_supplier_products, "supplier_products", SNAPSHOT_DIR, pk="supprod_id")

    del delete_supplier_products


### buy_orders
buy_orders = input_data.get("buy_orders")
buy_order_lines = input_data.get("buy_orders_by_id")
buy_orders_v2 = input_data.get("buy_orders_v2")
buy_order_lines_v2 = input_data.get("buy_orders_by_id_v2")

if buy_orders is not None:
    # Keeping only relevant columns
    buy_orders = buy_orders[["id", "created", "supplier_name", "cancelled", "customer_reference", "status"]]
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


if buy_orders_v2 is not None:
    # Keeping only relevant columns
    buy_orders_v2 = buy_orders_v2[["id", "created", "cancelled", "customer_title", "status"]]
    buy_order_lines_v2 = buy_order_lines_v2[["id", "purchase_order_suppliers","purchase_order_products"]]
    #fillna  purchase_order_suppliers
    buy_order_lines_v2["purchase_order_suppliers"] = buy_order_lines_v2["purchase_order_suppliers"].fillna("[]")
    #drop lines where purchase_order_suppliers is []
    buy_order_lines_v2 = buy_order_lines_v2[buy_order_lines_v2['purchase_order_suppliers'] != "[]"]
    #if buy_order_lines_v2 is not empty, then explode purchase_order_suppliers
    if not buy_order_lines_v2.empty:
        buy_order_lines_v2 = gs.explode_json_to_rows(buy_order_lines_v2, "purchase_order_suppliers")
        buy_order_lines_v2 = buy_order_lines_v2[["id", "purchase_order_suppliers.supplier.name","purchase_order_products"]]
        buy_order_lines_v2 = buy_order_lines_v2.rename(
        columns={
            "id": "buyOrderId",
            "purchase_order_suppliers.supplier.name": "supplierName",
        }
        )

        buy_order_lines_v2["purchase_order_products"] = buy_order_lines_v2["purchase_order_products"].fillna("[]")
        buy_order_lines_v2 = buy_order_lines_v2[buy_order_lines_v2['purchase_order_products'] != "[]"]
        buy_orders_v2 = buy_orders_v2.merge(buy_order_lines_v2, how="left", left_on="id", right_on="buyOrderId")

        buy_orders_v2 = buy_orders_v2.rename(
            columns={
                "created": "placed",
                "customer_title": "customer_reference",
                "purchase_order_products": "products",
            }
        )

        buy_orders_v2["totalValue"] = 0
        buy_orders_v2["accountId"] = api_creds["account_id"]
        buy_orders_v2["supplierName"] = buy_orders_v2["supplierName"].fillna("")
        buy_orders_v2["cancelled"] = buy_orders_v2["cancelled"].fillna("")
    else:
        buy_orders_v2 = None
        buy_order_lines_v2 = None


#if buy_orders exists and buy_orders_v2 exists, then merge them, else if buy_orders_v2 exists, then buy_orders = buy_orders_v2
if buy_orders is not None and buy_orders_v2 is not None:
    buy_orders = pd.concat([buy_orders, buy_orders_v2], ignore_index=True)
elif buy_orders_v2 is not None:
    buy_orders = buy_orders_v2
    #drop buy_orders_v2
    del buy_orders_v2
#-----------------------------------------------------------------------


buy_orders_snapshot = get_snapshot("buy_orders", SNAPSHOT_DIR)
#if column status does not exist in buy_orders_snapshot, then add it, save the snapshot and load it again
if buy_orders_snapshot is not None and "status" not in buy_orders_snapshot.columns:
    buy_orders_snapshot["status"] = ""
    buy_orders_snapshot.to_csv(f"{SNAPSHOT_DIR}/buy_orders.snapshot.csv", index=False)
    buy_orders_snapshot = get_snapshot("buy_orders", SNAPSHOT_DIR)

# if customer_reference ends with .0, then convert to int
if buy_orders is not None:
    buy_orders["customer_reference"]  = buy_orders["customer_reference"].apply(try_convert_to_int)

# if buy_orders.customer_reference is in export_optiply_buy_orders.id, then add it to the buy_orders.snapshot.csv
export_buy_orders_snap = get_snapshot("export_optiply_buy_orders", SNAPSHOT_DIR)
deleted_buy_orders_snap = get_snapshot("deleted_buy_orders", SNAPSHOT_DIR)
op_buy_orders = None
if buy_orders is not None and export_buy_orders_snap is not None and not export_buy_orders_snap.empty:

    # sort by created ascending
    buy_orders_filtered = buy_orders.sort_values(by=['placed'], ascending=True)
    buy_orders_filtered["customer_reference"] = buy_orders_filtered["customer_reference"].astype(str)
    # remove duplicates by customer_reference keeping the first one
    buy_orders_filtered = buy_orders_filtered.drop_duplicates(subset=['customer_reference'], keep='first')
    export_buy_orders_snap["id"] = export_buy_orders_snap["id"].astype(str)
    # keep in buy_orders only the rows that are in op_buy_orders_snapshot
    op_buy_orders = buy_orders_filtered[buy_orders_filtered["customer_reference"].isin(list(export_buy_orders_snap["id"]))]


    if op_buy_orders is not None and buy_orders_snapshot is not None and not buy_orders_snapshot.empty:
        op_buy_orders["customer_reference"] = op_buy_orders["customer_reference"].astype(str)
        buy_orders_snapshot["optiply_id"] = buy_orders_snapshot["optiply_id"].astype(str)
        # keep in op_buy_orders only the rows that are not in buy_orders_snapshot
        #op_buy_orders = op_buy_orders[~op_buy_orders["customer_reference"].isin(list(buy_orders_snapshot["optiply_id"]))]

    #get order_lines snapshot
    buy_order_lines_snapshot = get_snapshot("orders_lines", SNAPSHOT_DIR)
    if op_buy_orders is not None and buy_order_lines_snapshot is not None and not buy_order_lines_snapshot.empty:
        op_buy_orders["id"] = op_buy_orders["id"].astype(str)
        buy_orders_snapshot["buyOrderId"] = buy_orders_snapshot["buyOrderId"].astype(str)
        # keep in op_buy_orders only the rows that are not in buy_orders_snapshot
        op_buy_orders = op_buy_orders[~op_buy_orders["id"].isin(list(buy_order_lines_snapshot["buyOrderId"]))]
        del buy_order_lines_snapshot

    # keep in op_buy_orders only the rows that are not in deleted_buy_orders_snapshot
    if op_buy_orders is not None and not op_buy_orders.empty and deleted_buy_orders_snap is not None and not deleted_buy_orders_snap.empty:
        deleted_buy_orders_snap["optiply_id"] = deleted_buy_orders_snap["optiply_id"].astype(str)
        op_buy_orders = op_buy_orders[~op_buy_orders["customer_reference"].isin(list(deleted_buy_orders_snap["optiply_id"]))]
    # set a new column optiply_id with the value of the column id from op_buy_orders_snapshot
    if op_buy_orders is not None and not op_buy_orders.empty:
        op_buy_orders["optiply_id"] = op_buy_orders["customer_reference"]
        # append op_buy_orders to buy_orders.snapshot.csv
        snapshot_records(op_buy_orders, "buy_orders", SNAPSHOT_DIR, pk="buyOrderId")

        # keep only buy_orders where cancelled is not empty
        #op_buy_orders = op_buy_orders[op_buy_orders["cancelled"] != ""]
        op_buy_orders = op_buy_orders[op_buy_orders["cancelled"].str.len() < 2]
else:
    op_buy_orders = None

#-----------------------------------------------------------------------

buy_orders_snapshot = get_snapshot("buy_orders", SNAPSHOT_DIR)
if buy_orders_snapshot is not None and buy_orders is not None:
    buy_orders_snapshot["buyOrderId"] = buy_orders_snapshot["buyOrderId"].apply(try_convert_to_int)
    buy_orders["buyOrderId"] = buy_orders["buyOrderId"].apply(try_convert_to_int)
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
    del update_buy_orders_copy

    # If there are updatable buy_orders check the date modified
    # and filter it by it
    if not update_buy_orders.empty:
        update_buy_orders = update_buy_orders.merge(
            buy_orders_snapshot[["buyOrderId", "optiply_id", "status"]].rename(columns={"status": "status_snapshot"}),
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

#get optiply_id from suppliers_snapshot to new_buy_orders if both exist and not empty
if new_buy_orders is not None and suppliers_snapshot is not None:
    new_buy_orders = new_buy_orders.merge(
        suppliers_snapshot[["name", "optiply_id"]],
        how="left",
        left_on="supplierName",
        right_on="name"
    )
    del suppliers_snapshot

    new_buy_orders = new_buy_orders.rename(columns={"optiply_id": "supplier_OP_id"})
    new_buy_orders = new_buy_orders.drop(columns=["name"])
    new_buy_orders = new_buy_orders[new_buy_orders["supplier_OP_id"].notnull()]
else:
    new_buy_orders = None

if new_buy_orders is not None and not new_buy_orders.empty:

    #drop lines where status is completed
    new_buy_orders = new_buy_orders[new_buy_orders["status"] != "completed"]
    new_buy_orders = new_buy_orders[new_buy_orders["status"] != "archived"]
    #new_buy_orders = new_buy_orders[new_buy_orders["status"] != "closed"]
    new_buy_orders = new_buy_orders[new_buy_orders["status"] != "draft"]
    # Preparing the URL

    new_buy_orders_ = new_buy_orders.copy()
    del new_buy_orders
    new_buy_orders_ = new_buy_orders_.reset_index(drop=True)
    url = f"{optiply_base_url}/buyOrders?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    new_buy_orders_["optiply_id"] = None
    new_buy_orders_["optiply_uuid"] = None
    #set supplier_OP_id to int
    new_buy_orders_["supplier_OP_id"] = new_buy_orders_["supplier_OP_id"].apply(try_convert_to_int)

    # Iterating buy_orders
    try:
        for i, row in new_buy_orders_.iterrows():
            # preparing payload for buy_orders
            url = f"{optiply_base_url}/buyOrders?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

            payload = json.dumps(
                {
                    "data": {
                        "type": "buyOrders",
                        "attributes": {
                            "placed": row["placed"].split("+")[0] + "Z",
                            "totalValue": row["totalValue"],
                            "supplierId": row["supplier_OP_id"],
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
            new_buy_orders_.loc[i, "optiply_uuid"] = str(response.json()["data"]["attributes"]["uuid"])
     
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out buy_orders without 'optiply_id' (Non posted records)
        new_buy_orders_ = new_buy_orders_[~new_buy_orders_["optiply_uuid"].isna()]    
        if "supplier_OP_id" in new_buy_orders_.columns:
            new_buy_orders_ = new_buy_orders_.drop(columns=["supplier_OP_id"])
        snapshot_records(new_buy_orders_, "buy_orders", SNAPSHOT_DIR, pk="buyOrderId")
        del new_buy_orders_
        

#keep only the lines where status is completed
if update_buy_orders is not None:
    #buy_orders_snapshot = buy_orders_snapshot[buy_orders_snapshot["status"] != "completed"]
    #buy_orders_snapshot = buy_orders_snapshot[buy_orders_snapshot["status"] != "archived"]
    #buy_orders_snapshot = buy_orders_snapshot[buy_orders_snapshot["status"] != "closed"]

    #update_buy_orders = update_buy_orders[update_buy_orders["status"] == "completed"]
    #keep only lines from update_buy_orders that are in buy_orders_snapshot
    update_buy_orders = update_buy_orders[update_buy_orders["buyOrderId"].isin(list(buy_orders_snapshot["buyOrderId"]))]
    del buy_orders_snapshot

if update_buy_orders is not None:
    #set buyOrderId to int

    update_buy_orders["buyOrderId"] = update_buy_orders["buyOrderId"].apply(try_convert_to_int)
    if "optiply_uuid" in update_buy_orders.columns:
        update_buy_orders["optiply_uuid"] = None
    #Iterating buy_orders
    for i, row in update_buy_orders.iterrows():

        buyOrderId = row['optiply_id']
        #Preparing the URL
        url = f"{optiply_base_url}/buyOrders/{buyOrderId}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

        #preparing pre_payload
        pre_payload = {
                "data": {
                    "type": "buyOrders",
                    "attributes": {
                        "completed": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "remoteId": row["id"],
                        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
                            "%Y-%m-%dT%H:%M:%SZ"
                        ),
                    },
                }
            }
        

        if row["status"] != "completed" and row["status"] != "archived":
            pre_payload["data"]["attributes"].pop("completed", None)

        if row["status_snapshot"]=="archived" and row["status"]!="archived":
            #add "resetCompleted": true to pre_payload
            pre_payload["data"]["attributes"]["resetCompleted"] = True
           
        # set final payload as JSON
        payload = json.dumps(pre_payload)
        
        #Send the updated buy_order
        response = auth._request("PATCH", url=url, data=payload)
        update_buy_orders.loc[i, "optiply_uuid"] = str(response.json()["data"]["attributes"]["uuid"])

    #drop status_snapshot column
    update_buy_orders = update_buy_orders.drop(columns=["status_snapshot"])
    #Appending product information on optiply_buy_orders table
    snapshot_records(update_buy_orders, "buy_orders", SNAPSHOT_DIR, pk="buyOrderId")
    del update_buy_orders


deleted_buy_orders_snapshot = get_snapshot("deleted_buy_orders", SNAPSHOT_DIR)
if deleted_buy_orders is not None:
    deleted_buy_orders = deleted_buy_orders[~deleted_buy_orders["optiply_id"].isna()]
    deleted_buy_orders["optiply_id"] = deleted_buy_orders["optiply_id"].astype(str)
    #remove duplicated lines from deleted_buy_orders on optiply_id column
    deleted_buy_orders = deleted_buy_orders.drop_duplicates(subset=["optiply_id"])
    if deleted_buy_orders_snapshot is not None:
        deleted_buy_orders_snapshot["optiply_id"] = deleted_buy_orders_snapshot["optiply_id"].astype(str)
        mask = deleted_buy_orders["optiply_id"].isin(list(deleted_buy_orders_snapshot["optiply_id"]))
        # Applying the Mask
        deleted_buy_orders = deleted_buy_orders[~mask]
        del mask
    #set optiply_id to int
    deleted_buy_orders["optiply_id"] = deleted_buy_orders["optiply_id"]
    # Iterating 
    try:    
        for i, row in deleted_buy_orders.iterrows():

            buy_order_id = row['optiply_id']
            # Preparing the URL
            url = f"{optiply_base_url}/buyOrders/{buy_order_id}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

            # Send the updated product
            response = auth._request("DELETE", url=url)

            if response.status_code == 404:
                    continue
    except:
        raise Exception(
            f"ETL FAILED WHILE DELETING RECORDS -- SNAPSHOTTING DELETED RECORDS"
        )
    finally:
        # Creating a snapshot of the deleted sell_orders table 
        snapshot_records(deleted_buy_orders, "deleted_buy_orders", SNAPSHOT_DIR, pk="id")

    #delete buy order lines from snapshot where buyOrderId is in deleted_buy_orders
    buy_order_lines_snapshot = get_snapshot("orders_lines", SNAPSHOT_DIR)

    if buy_order_lines_snapshot is not None and not buy_order_lines_snapshot.empty and deleted_buy_orders is not None and not deleted_buy_orders.empty:
        mask = buy_order_lines_snapshot["buyOrderId"].isin(list(deleted_buy_orders["buyOrderId"]))
        buy_order_lines_snapshot = buy_order_lines_snapshot[mask]
        del mask 
        delete_from_snapshot(buy_order_lines_snapshot, "orders_lines", SNAPSHOT_DIR, pk="id")
        del buy_order_lines_snapshot

    del deleted_buy_orders

### order_lines (buy order by Id) - 
orders_lines = input.get("buy_orders_by_id", dtype="object")
#drop duplicate lines from orders_lines
if orders_lines is not None:
    orders_lines = orders_lines.drop_duplicates(subset=["id"])
orders_lines_v2 = input.get("buy_orders_by_id_v2", dtype="object")
#drop duplicate lines from orders_lines_v2
if orders_lines_v2 is not None:
    orders_lines_v2 = orders_lines_v2.drop_duplicates(subset=["id"])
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

if orders_lines is not None and products is not None and orders_lines.empty == False:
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
        if not orders_lines.empty:
            #get optiply_id from products snapshot to orders_lines by articleCode
            orders_lines = orders_lines.merge(
                products[["articleCode", "product_optiply_id"]],
                how="left",
                on="articleCode",
            )
            orders_lines["product_optiply_id"] = orders_lines["product_optiply_id"].fillna("")
        else:
            orders_lines = None


if orders_lines_v2 is not None and products is not None:
    # Keeping only relevant columns
    orders_lines_v2 = orders_lines_v2[["id", "purchase_order_products", "purchase_order_suppliers"]]
    orders_lines_v2["purchase_order_suppliers"] = orders_lines_v2["purchase_order_suppliers"].fillna("[]")
    #drop lines where purchase_order_suppliers is []
    orders_lines_v2 = orders_lines_v2[orders_lines_v2['purchase_order_suppliers'] != "[]"]

    #if orders_lines_v2 is not empty, then explode purchase_order_suppliers
    if not orders_lines_v2.empty:
        orders_lines_v2 = gs.explode_json_to_rows(orders_lines_v2, "purchase_order_suppliers")
        orders_lines_v2 = orders_lines_v2[["id", "purchase_order_suppliers.supplier.name","purchase_order_products"]]
        orders_lines_v2 = orders_lines_v2.rename(
        columns={
            "purchase_order_suppliers.supplier.name": "supplier_name",
            "purchase_order_products": "products",
        }
        )
        orders_lines_v2["products"] = orders_lines_v2["products"].fillna("[]")
        orders_lines_v2 = orders_lines_v2[orders_lines_v2['products'] != "[]"]
    else:
        orders_lines_v2 = None


if orders_lines_v2 is not None and products is not None and orders_lines_v2.empty == False:
    # Exploding nested rows
    orders_lines_v2["products"] = orders_lines_v2["products"].apply(extract_decimals)
    orders_lines_v2 = gs.explode_json_to_rows(orders_lines_v2, "products")
    if "products.product" in orders_lines_v2.columns and "products.product.id" not in orders_lines_v2.columns:
        orders_lines_v2["products.product"] = orders_lines_v2["products.product"].fillna("")
        orders_lines_v2 = orders_lines_v2[orders_lines_v2['products.product'] != ""]

if orders_lines_v2 is not None:
    if not orders_lines_v2.empty and "products.id" in orders_lines_v2.columns:
        orders_lines_v2 = orders_lines_v2[
            [   
                    'id',
                    'supplier_name',
                    'products.id',
                    'products.fulfillment_product_id',
                    'products.amount',
                    'products.fulfillment_product.ean',
                    'products.fulfillment_product.sku',
                    'products.fulfillment_product.name',
            ]
        ]

        orders_lines_v2 = orders_lines_v2.rename(
            columns={
                "id": "buyOrderId",
                "products.id": "id",
                "products.amount": "quantity",
                "products.fulfillment_product_id": "articleCode",
                # "products.product.price_store": "price",
                # "products.product.price_cost": "price_cost",
                # "products.product.amount_total": "stockLevel",
                "products.fulfillment_product.name": "name",
                "products.fulfillment_product.sku": "skuCode",
                "products.fulfillment_product.ean": "eanCode",
            }
        )

    #import products snapshot
    products = get_snapshot("products", SNAPSHOT_DIR)


    #get "price","price_cost" and "stockLevel" from products snapshot to orders_lines_v2 by articleCode
    if not products.empty and not orders_lines_v2.empty:
        products = products[["articleCode", "optiply_id", "price_cost"]].rename(columns={"optiply_id": "product_optiply_id"})
        orders_lines_v2 = orders_lines_v2.merge(
            products[["articleCode", "product_optiply_id", "price_cost"]],
            how="left",
            on="articleCode",
        )
        del products

        #filling empty values
        orders_lines_v2["product_optiply_id"] = orders_lines_v2["product_optiply_id"].fillna("")
        #set product_optiply_id as int
        orders_lines_v2 = orders_lines_v2[orders_lines_v2['product_optiply_id'] != ""]
        orders_lines_v2["product_optiply_id"] = orders_lines_v2["product_optiply_id"].apply(try_convert_to_int)
        orders_lines_v2["price_cost"] = orders_lines_v2["price_cost"].fillna(0)
        orders_lines_v2["quantity"] = orders_lines_v2["quantity"].fillna(0)
        orders_lines_v2["articleCode"] = orders_lines_v2["articleCode"].fillna("")

#Merge orders_lines_v2 with orders_lines if they both exist and not empty else equal orders_lines to orders_lines_v2
if orders_lines_v2 is not None and not orders_lines_v2.empty and orders_lines is not None and not orders_lines.empty:
    orders_lines = pd.concat([orders_lines, orders_lines_v2], ignore_index=True)
elif orders_lines_v2 is not None and not orders_lines_v2.empty:
    orders_lines = orders_lines_v2
    #drop orders_lines_v2
    del orders_lines_v2


#---------------delete buy_order_lines
delete_bol = get_snapshot("orders_lines", SNAPSHOT_DIR)
if delete_bol is not None and not delete_bol.empty and orders_lines is not None and not orders_lines.empty:
    delete_bol = delete_bol[["buyOrderId", "id","optiply_id"]]
    delete_bol["buyOrderId"] = delete_bol["buyOrderId"].astype(str)
    orders_lines["buyOrderId"] = orders_lines["buyOrderId"].astype(str)
    #keep only the delete_bol lines where buyOrderId is in orders_lines.buyOrderId
    delete_bol = delete_bol[delete_bol["buyOrderId"].isin(list(orders_lines["buyOrderId"]))]
    delete_bol["id"] = delete_bol["id"].astype(str)
    orders_lines["id"] = orders_lines["id"].astype(str)
    #keep only lines where id is not in orders_lines.id
    delete_bol = delete_bol[~delete_bol["id"].isin(list(orders_lines["id"]))]
    #set delete_bol.optiply_id to int
    delete_bol["optiply_id"] = delete_bol["optiply_id"].apply(try_convert_to_int)


    if delete_bol is not None and not delete_bol.empty:
        try:
            for i, row in delete_bol.iterrows():
                bol_id =row['optiply_id']
                # Preparing the URL
                url = f"{optiply_base_url}/buyOrderLines/{bol_id}?accountId={api_creds['account_id']}"
                        
                # Send the updated product
                response = auth._request("DELETE", url=url)
        except:
            raise Exception(
            f"ETL FAILED WHILE DELETING RECORDS -- SNAPSHOTTING DELETED RECORDS"
        )
        finally:
            delete_bol["optiply_id"] = delete_bol["optiply_id"].astype(str)
            delete_from_snapshot(delete_bol, "orders_lines", SNAPSHOT_DIR, pk="optiply_id")
            del delete_bol

#import buy_orders snapshot
buy_orders_snapshot = get_snapshot("buy_orders", SNAPSHOT_DIR)

if buy_orders_snapshot is not None and not buy_orders_snapshot.empty:
    #keep only buy_orders_snapshot lines where cancelled is not NaN
    buy_orders_snapshot = buy_orders_snapshot[~buy_orders_snapshot["cancelled"].notna()]
    #keep only the lines where buyOrderId is in buy_orders_snapshot['id']
    if orders_lines is not None and not orders_lines.empty and buy_orders_snapshot is not None and not buy_orders_snapshot.empty:
        orders_lines["buyOrderId"] = orders_lines["buyOrderId"].astype(str)
        buy_orders_snapshot["id"] = buy_orders_snapshot["id"].astype(str)
        orders_lines = orders_lines[orders_lines["buyOrderId"].isin(list(buy_orders_snapshot["id"]))]

deleted_buy_orders_snapshot = get_snapshot("deleted_buy_orders", SNAPSHOT_DIR)
if orders_lines is not None and not orders_lines.empty and deleted_buy_orders_snapshot is not None and not deleted_buy_orders_snapshot.empty:
    orders_lines["buyOrderId"] = orders_lines["buyOrderId"].astype(str)
    deleted_buy_orders_snapshot["buyOrderId"] = deleted_buy_orders_snapshot["buyOrderId"].astype(str)
    orders_lines = orders_lines[~orders_lines["buyOrderId"].isin(list(deleted_buy_orders_snapshot["buyOrderId"]))]
    del deleted_buy_orders_snapshot

deleted_buy_orders_snapshot = get_snapshot("deleted_buy_orders", SNAPSHOT_DIR)
orders_lines_snapshot = get_snapshot("orders_lines", SNAPSHOT_DIR)
if orders_lines_snapshot is not None:
    orders_lines_snapshot["id"] = orders_lines_snapshot["id"].astype(str)
    #remove .0 from id
    orders_lines_snapshot["id"] = orders_lines_snapshot["id"].apply(lambda x: x.split(".")[0])
    orders_lines_snapshot["buyOrderId"] = orders_lines_snapshot["buyOrderId"].astype(str).apply(lambda x: x.split(".")[0])
    orders_lines_snapshot["quantity"] = orders_lines_snapshot["quantity"].astype(str).apply(lambda x: x.split(".")[0])
    orders_lines_snapshot["product_optiply_id"] = orders_lines_snapshot["product_optiply_id"].astype(str).apply(lambda x: x.split(".")[0])

if orders_lines_snapshot is not None and orders_lines is not None:

    # mask to filter in/out the orders_lines present on the snapshot
    orders_lines["id"] = orders_lines["id"].astype(str)
    orders_lines_snapshot["id"] = orders_lines_snapshot["id"].astype(str)
    mask = orders_lines["id"].isin(list(orders_lines_snapshot["id"]))

    # Applying the Mask
    new_orders_lines = orders_lines[~mask]
    update_orders_lines = orders_lines[mask]
    del mask

    if not update_orders_lines.empty and deleted_buy_orders_snapshot is not None:
        if not deleted_buy_orders_snapshot.empty:
            deleted_mask = update_orders_lines["buyOrderId"].isin(list(deleted_buy_orders_snapshot["buyOrderId"]))
            update_orders_lines = update_orders_lines[~deleted_mask]
        del deleted_buy_orders_snapshot

    if not update_orders_lines.empty:
        update_orders_lines = update_orders_lines.merge(
            orders_lines_snapshot[["id", "optiply_id"]],
            how="inner",
            on="id",
        )
    else:
        # If no updateble orders_lines are given, then this should be none
        update_orders_lines = None
    del orders_lines_snapshot

else:
    new_orders_lines = orders_lines
    update_orders_lines = None
del orders_lines
#-----------------------------------------------------------------------

# update order_lines.snapshot with the lines from the exported optiply buy orders
if new_orders_lines is not None and not new_orders_lines.empty:
    # keep only rows where quantity > 0
    new_orders_lines = new_orders_lines[new_orders_lines["quantity"] > 0]

# keep in op_buy_orders only the lines where cancelled is empty
if op_buy_orders is not None:
    op_buy_orders = op_buy_orders[op_buy_orders["cancelled"] == ""]

op_orderlines_to_snap = None

# If there were new buyOrders sent to QLS, get the lines from Optiply and update the snapshot
if new_orders_lines is not None and not new_orders_lines.empty and op_buy_orders is not None and not op_buy_orders.empty:
    # Get the buyOrder lines from Optiply
    op_orderlines_to_snap = pd.DataFrame()
    for i, row in op_buy_orders.iterrows():
        # Preparing the URL
        url = f"{optiply_base_url}/buyOrderLines?filter[buyOrderId]={row['optiply_id']}&accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

        print(f"GET buyOrderLines from Optiply, buyOrderId = {row['id']}")

        # Request to get the buyOrder lines
        buyorderlines_data = auth.get_data(url, pagination= True)
        op_orderlines_data = pd.DataFrame(buyorderlines_data)

        if op_orderlines_data.empty:
            continue
        else:
            # add column id from op_buy_orders to op_order_lines
            op_orderlines_data["qls_buyOrderId"] = row['id']

            # Keep only columns: id, productId
            op_orderlines_data = op_orderlines_data[["qls_buyOrderId","id", "attributes"]]
            # explode attributes to get productId
            op_orderlines_data = pd.concat([op_orderlines_data.drop(['attributes'], axis=1), op_orderlines_data['attributes'].apply(pd.Series)], axis=1)

            # keep only columns: id and productId
            op_orderlines_data = op_orderlines_data[["qls_buyOrderId", "id", "productId"]]

            # Rename columns: id -> optiply_id
            op_orderlines_data = op_orderlines_data.rename(columns={"id": "optiply_id"})

            # append op_order_lines to op_orderlines_to_snap
            #op_orderlines_to_snap = op_orderlines_to_snap.append(op_orderlines_data)
            op_orderlines_to_snap = pd.concat([op_orderlines_to_snap, op_orderlines_data], ignore_index=True)

    del op_orderlines_data

    if op_orderlines_to_snap is not None and not op_orderlines_to_snap.empty:
        # Convert column optiply_id to int, and product_optiply_id to int
        op_orderlines_to_snap["productId"] = op_orderlines_to_snap["productId"].astype(int)
        new_orders_lines["product_optiply_id"] = new_orders_lines["product_optiply_id"].astype(int)
        op_orderlines_to_snap["qls_buyOrderId"] = op_orderlines_to_snap["qls_buyOrderId"].astype(str)
        new_orders_lines["buyOrderId"] = new_orders_lines["buyOrderId"].astype(str)

        # Add optiply_id to the buyOrder lines (merge with productId=product_optiply_id and qls_buyOrderId=buyOrderId)
        add_orderlines_to_snap = new_orders_lines.merge(
            op_orderlines_to_snap[["optiply_id", "productId", "qls_buyOrderId"]],
            how="right",
            left_on=["product_optiply_id", "buyOrderId"],
            right_on=["productId", "qls_buyOrderId"],
        )

        # drop columns productId and qls_buyOrderId
        add_orderlines_to_snap = add_orderlines_to_snap.drop(columns=["productId", "qls_buyOrderId"])

        # Add op_order_lines to the snapshot orders_lines
        snapshot_records(add_orderlines_to_snap, "orders_lines", SNAPSHOT_DIR, pk="id")
        del add_orderlines_to_snap


    #convert buyOrderId to str
    op_buy_orders["id"] = op_buy_orders["id"].astype(str)
    #convert new_orders_lines["buyOrderId"] to str
    new_orders_lines["buyOrderId"] = new_orders_lines["buyOrderId"].astype(str)
    # Remove from new_orders_lines the rows where op_order_lines['id'] == new_orders_lines['buyOrderId']
    new_orders_lines = new_orders_lines[~new_orders_lines["buyOrderId"].isin(list(op_buy_orders["id"]))]

    # Delete op_order_lines and op_buy_orders
    del op_orderlines_to_snap

# if len of new_orders_lines = 0, then set new_orders_lines to None
if new_orders_lines is not None and len(new_orders_lines) == 0:
    new_orders_lines = None

#-----------------------------------------------------------------------
# If the state id is in the new_orders_lines table, then discart it!
if (
    state_json is not None
    and new_orders_lines is not None
    and new_orders_lines["id"].isin([state_json.get("id")]).sum() > 0
):
    state_json = None

if new_orders_lines is not None and not new_orders_lines.empty:
    #convert new_orders_lines['buyOrderId'] to int 
    new_orders_lines["buyOrderId"] = new_orders_lines["buyOrderId"].astype(str)
    #remove .0 from new_orders_lines["buyOrderId"]
    new_orders_lines["buyOrderId"] = new_orders_lines["buyOrderId"].str.replace('.0', '', regex=False)  
if buy_orders_ids is not None and not buy_orders_ids.empty:
    #remove .0 from buy_orders_ids['buyOrderId '] and convert it to str
    buy_orders_ids["buyOrderId"] = buy_orders_ids["buyOrderId"].astype(str)
    buy_orders_ids["buyOrderId"] = buy_orders_ids["buyOrderId"].str.replace('.0', '', regex=False)

if new_orders_lines is not None and buy_orders_ids is not None:
    # Preparing the URL
    new_orders_lines_ = new_orders_lines.copy()
    del new_orders_lines
    new_orders_lines_ = new_orders_lines_.reset_index(drop=True)
    url = f"{optiply_base_url}/buyOrderLines?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    new_orders_lines_["optiply_id"] = None
    new_orders_lines_["optiply_uuid"] = None
    #set product_id and buyOrderId to int
    new_orders_lines_["product_optiply_id"] = new_orders_lines_["product_optiply_id"].apply(try_convert_to_int)
    new_orders_lines_["buyOrderId"] = new_orders_lines_["buyOrderId"].apply(try_convert_to_int)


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
                # preparing payload for order_lines
                subtotalValue = int(row["quantity"]) * float(row["price_cost"])
                #round subtotalValue to 2 decimals
                subtotalValue = round(subtotalValue, 2)
                payload = json.dumps(
                    {
                        "data": {
                            "type": "buyOrderLines",
                            "attributes": {
                                "subtotalValue": subtotalValue,
                                "productId": product_id,
                                "buyOrderId": buyOrderId,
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
                url = f"{optiply_base_url}/buyOrderLines?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"
                response = auth._request("POST", url=url, data=payload)

                # Keeping the data for the new order_line
                new_orders_lines_.loc[i, "optiply_id"] = str(
                    response.json()["data"]["id"]
                )
                new_orders_lines_.loc[i, "optiply_uuid"] = str(response.json()["data"]["attributes"]["uuid"])
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out orders_lines without 'optiply_id'
        new_orders_lines_ = new_orders_lines_[~new_orders_lines_["optiply_uuid"].isna()]
        snapshot_records(new_orders_lines_, "orders_lines", SNAPSHOT_DIR, pk="id")
        del new_orders_lines_

if update_orders_lines is not None:

    update_orders_lines = update_orders_lines[~update_orders_lines["optiply_id"].isna()]
    buy_orders_lines_ids = get_snapshot("orders_lines", SNAPSHOT_DIR)

    #convert buy_orders_lines_ids.quantity and update_orders_lines.quantity  to float with one decimal
    buy_orders_lines_ids["quantity"] = buy_orders_lines_ids["quantity"].astype(float)
    buy_orders_lines_ids["quantity"] = buy_orders_lines_ids["quantity"].round(1)
    update_orders_lines["quantity"] = update_orders_lines["quantity"].astype(float)
    update_orders_lines["quantity"] = update_orders_lines["quantity"].round(1)
  
    #create column concat_data in boths dataframes with quantity and price values separeted by _|_
    update_orders_lines["concat_data"] = update_orders_lines["quantity"].astype(str) + "_|_" + update_orders_lines["price_cost"].astype(str)
    buy_orders_lines_ids["concat_data"] = buy_orders_lines_ids["quantity"].astype(str) + "_|_" + buy_orders_lines_ids["price_cost"].astype(str)
    #get concat_data column from buy_orders_lines_ids to update_orders_lines using id as key

    #convert buy_orders_lines_ids["id"] to str
    buy_orders_lines_ids["id"] = buy_orders_lines_ids["id"].astype(str) 
    #convert update_orders_lines["id"] to str
    update_orders_lines["id"] = update_orders_lines["id"].astype(str)

    update_orders_lines = update_orders_lines.merge(
        buy_orders_lines_ids[["id", "concat_data"]],
        how="left",
        on="id",
        suffixes=("", "_old")
    )
    #remove lines from update_orders_lines where concat_data == concat_data_old
    update_orders_lines = update_orders_lines[update_orders_lines["concat_data"] != update_orders_lines["concat_data_old"]]
    #drop column concat_data_old
    update_orders_lines = update_orders_lines.drop(columns=["concat_data_old"])
    if "optiply_uuid" in update_orders_lines.columns:
        update_orders_lines["optiply_uuid"] = None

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
                buyOrderLineId = int(float(buyOrderLineId))
                url = f"{optiply_base_url}/buyOrderLines/{buyOrderLineId}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"
                subtotalValue = int(row["quantity"]) * float(row["price_cost"])
                #round subtotalValue to 2 decimals
                subtotalValue = round(subtotalValue, 2)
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
                update_orders_lines.loc[i, "optiply_uuid"] = str(response.json()["data"]["attributes"]["uuid"])

    #drop concat_data column
    update_orders_lines = update_orders_lines.drop(columns=["concat_data"])
    # Appending product information on optiply_orders_lines table
    snapshot_records(update_orders_lines, "orders_lines", SNAPSHOT_DIR, pk="id")
    del update_orders_lines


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

    if len(receipt_lines_snapshot) == 0:
        receipt_lines_snapshot = None


if receipt_lines_snapshot is not None and receipt_lines is not None:
    # mask to filter in/out the receipt_lines present on the snapshot
    receipt_lines["uuid"] = receipt_lines["uuid"].astype(str)
    mask = receipt_lines["uuid"].isin(list(receipt_lines_snapshot["uuid"]))

    # Applying the Mask
    new_receipt_lines = receipt_lines[~mask]
    update_receipt_lines = receipt_lines[mask]
    del mask
    #get the quantity of the receipt_lines that are in the snapshot to update_receipt_lines
    update_receipt_lines = update_receipt_lines.merge(
        receipt_lines_snapshot[["uuid", "quantity"]],
        how="left",
        on="uuid",
        suffixes=("", "_old")
    )
    #if update_receipt_lines is not empty  an exists then add a column called test5
    if update_receipt_lines is not None and not update_receipt_lines.empty:
        #delete lines from update_receipt_lines where quantity == quantity_old
        update_receipt_lines = update_receipt_lines[update_receipt_lines["quantity"] != update_receipt_lines["quantity_old"]]
        #drop column quantity_old
        update_receipt_lines = update_receipt_lines.drop(columns=["quantity_old"])


    if not update_receipt_lines.empty and deleted_buy_orders_snapshot is not None:
        if not deleted_buy_orders_snapshot.empty:
            deleted_mask = update_receipt_lines["buyOrderId"].isin(list(deleted_buy_orders_snapshot["buyOrderId"]))
            update_receipt_lines = update_receipt_lines[~deleted_mask]
            del deleted_mask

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
    del new_receipt_lines
    new_receipt_lines_ = new_receipt_lines_.reset_index(drop=True)
    url = f"{optiply_base_url}/receiptLines?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    new_receipt_lines_["optiply_id"] = None
    new_receipt_lines_["optiply_uuid"] = None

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
                                "buyOrderLineId": int(float(buyOrderLineId)),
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
                new_receipt_lines_.loc[i, "optiply_uuid"] = str(response.json()["data"]["attributes"]["uuid"])
                #new_receipt_lines_.loc[i, "resource_id"] = str(
                #    response.json()["data"]["attributes"]["resourceId"]
                #)
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out receipt_lines without 'optiply_id' (Non posted records)
        new_receipt_lines_ = new_receipt_lines_[
            ~new_receipt_lines_["optiply_uuid"].isna()
        ]
        snapshot_records(new_receipt_lines_, "receipt_lines", SNAPSHOT_DIR, pk="uuid")
        del new_receipt_lines_
        receipt_lines = get_snapshot("receipt_lines", SNAPSHOT_DIR)
    del buy_orders_lines_ids

if update_receipt_lines is not None:

    update_receipt_lines = update_receipt_lines[
        ~update_receipt_lines["optiply_id"].isna()
    ]
    if "optiply_uuid" in update_receipt_lines.columns:
        update_receipt_lines["optiply_uuid"] = None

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
        ReceiptLineId = int(float(ReceiptLineId))
        url = f"{optiply_base_url}/receiptLines/{ReceiptLineId}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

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
        update_receipt_lines.loc[i, "optiply_uuid"] = str(response.json()["data"]["attributes"]["uuid"])

    # Appending product information on optiply_receipt_lines table
    snapshot_records(update_receipt_lines, "receipt_lines", SNAPSHOT_DIR, pk="uuid")
    del update_receipt_lines
    del receipt_lines_snapshot

### receipt_lines V2
receipt_lines_v2 = input_data.get("buy_orders_by_id_v2")


#if receipt_lines_v2 is not None, then keep only the lines where status is not cancelled
if receipt_lines_v2 is not None:
    #drop lines where purchase_order_products is []
    receipt_lines_v2 = receipt_lines_v2[receipt_lines_v2['purchase_order_products'] != "[]"]
    receipt_lines_v2 = receipt_lines_v2[receipt_lines_v2["status"] != "cancelled"]
    receipt_lines_v2 = receipt_lines_v2[["id", "purchase_order_products"]]
    receipt_lines_v2 = receipt_lines_v2[receipt_lines_v2['purchase_order_products'].apply(len) > 0]
    buy_orders_ids = get_snapshot("buy_orders", SNAPSHOT_DIR)
    #if buy_orders_ids is not none keep only the lines where id is in buy_orders_ids
    if buy_orders_ids is not None:
        buy_orders_ids = buy_orders_ids[["id"]]
        buy_orders_ids["id"] = buy_orders_ids["id"].astype(str)
        receipt_lines_v2["id"] = receipt_lines_v2["id"].astype(str)
        receipt_lines_v2 = receipt_lines_v2[receipt_lines_v2["id"].isin(list(buy_orders_ids["id"]))]
        del buy_orders_ids
    
    #if receipt_lines_v2 not empty, then keep only the lines where purchase_order_products is not empty
    if not receipt_lines_v2.empty:
        
        #explode purchase_order_products
        receipt_lines_v2 = gs.explode_json_to_rows(receipt_lines_v2, "purchase_order_products")
        #keep only id, purchase_order_products.amount','purchase_order_products.purchase_order_label_products'
        receipt_lines_v2 = receipt_lines_v2[["purchase_order_products.id", "purchase_order_products.purchase_order_label_products"]]
        #delete rows where purchase_order_products.purchase_order_label_products  len is 0
        receipt_lines_v2 = receipt_lines_v2[receipt_lines_v2['purchase_order_products.purchase_order_label_products'].apply(len) > 0]
    else:
        receipt_lines_v2 = None

    if receipt_lines_v2 is not None and not receipt_lines_v2.empty:
        receipt_lines_v2 = gs.explode_json_to_rows(receipt_lines_v2, "purchase_order_products.purchase_order_label_products")
        #keep only id, 'purchase_order_products.purchase_order_label_products.amount', 'purchase_order_products.purchase_order_label_products.created'],
        receipt_lines_v2 = receipt_lines_v2[["purchase_order_products.id", "purchase_order_products.purchase_order_label_products.amount", "purchase_order_products.purchase_order_label_products.created"]]
        #rename columns
        receipt_lines_v2 = receipt_lines_v2.rename(
            columns={
                "purchase_order_products.id": "id",
                "purchase_order_products.purchase_order_label_products.amount": "quantity",
                "purchase_order_products.purchase_order_label_products.created": "occurred",
            }
        )
        #apply strftime and int to occurred column
        receipt_lines_v2["delivery_id_date"] = receipt_lines_v2["occurred"].apply(lambda x: int(datetime.datetime.strptime(x, "%Y-%m-%dT%H:%M:%S%z").strftime("%Y%m%d%H%M%S")))
        receipt_lines_v2["id"] = receipt_lines_v2["id"].astype(str)
        receipt_lines_v2["delivery_id_date"] = receipt_lines_v2["delivery_id_date"].astype(str)
        receipt_lines_v2["uuid"] = receipt_lines_v2["id"] + "_|_" + receipt_lines_v2["delivery_id_date"].astype(str)
        receipt_lines_v2 = receipt_lines_v2.drop(columns=["delivery_id_date"])
        #get orders_lines snapshot
        orders_lines = get_snapshot("orders_lines", SNAPSHOT_DIR)
        if receipt_lines_v2 is not None and not receipt_lines_v2.empty:
            receipt_lines_v2["id"] = receipt_lines_v2["id"].astype(str)

        #if orders_lines is not empty, then merge receipt_lines_v2 with orders_lines
        if orders_lines is not None and not orders_lines.empty:
            #convert orders_lines["id"] to str
            orders_lines["id"] = orders_lines["id"].astype(str)

            receipt_lines_v2 = receipt_lines_v2.merge(
                orders_lines[["id", "optiply_id"]],
                how="left",
                on="id",
            )
            del orders_lines
            #drop rows where optiply_id is empty
            receipt_lines_v2 = receipt_lines_v2[receipt_lines_v2["optiply_id"].notna()]
            #rename optiply_id to buyOrderLineId
            receipt_lines_v2 = receipt_lines_v2.rename(columns={"optiply_id": "buyOrderLineId"})
        else:
            receipt_lines_v2 = None
    else:
        receipt_lines_v2 = None

if receipt_lines_v2 is not None:
    receipt_lines_v2_snapshot = get_snapshot("receipt_lines_v2", SNAPSHOT_DIR)
    if receipt_lines_v2_snapshot is not None:
        #delete rows where uuid is in receipt_lines_v2_snapshot
        receipt_lines_v2 = receipt_lines_v2[~receipt_lines_v2["uuid"].isin(list(receipt_lines_v2_snapshot["uuid"]))]
        del receipt_lines_v2_snapshot

    receipt_lines_v2_ = receipt_lines_v2.copy()
    del receipt_lines_v2
    receipt_lines_v2_ = receipt_lines_v2_.reset_index(drop=True)
    url = f"{optiply_base_url}/receiptLines?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    receipt_lines_v2_["optiply_id"] = None
    receipt_lines_v2_["optiply_uuid"] = None

    # Iterating receipt_lines_v2
    try:
        for i, row in receipt_lines_v2_.iterrows():

            payload = json.dumps(
                {
                    "data": {
                        "type": "receiptLines",
                        "attributes": {
                            "quantity": int(row["quantity"]),
                            "buyOrderLineId": int(float(row["buyOrderLineId"])),
                            "occurred": row["occurred"].split("+")[0] + "Z",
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
            receipt_lines_v2_.loc[i, "optiply_id"] = str(
                response.json()["data"]["id"]
            )
            receipt_lines_v2_.loc[i, "optiply_uuid"] = str(response.json()["data"]["attributes"]["uuid"])
    except:
        raise Exception(
            f"ETL FAILED WHILE POSTING RECORDS -- SNAPSHOTTING POSTED RECORDS"
        )
    finally:
        # Filter out receipt_lines_v2 without 'optiply_id' (Non posted records)
        receipt_lines_v2_ = receipt_lines_v2_[~receipt_lines_v2_["optiply_uuid"].isna()]
        snapshot_records(receipt_lines_v2_, "receipt_lines_v2", SNAPSHOT_DIR, pk="uuid")
        del receipt_lines_v2_