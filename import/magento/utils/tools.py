import os
import pandas as pd
import numpy as np


def get_snapshot(stream, snapshot_dir, converters={}):
    if os.path.isfile(f"{snapshot_dir}/{stream}.snapshot.csv"):
        snapshot = pd.read_csv(f"{snapshot_dir}/{stream}.snapshot.csv", converters=converters)
    else:

        #create empty products.snapshot with columns name,skuCode,product_id,articleCode,price,updated_at,status,qty,UnlimitedStock,optiply_id if stream == 'products' and save it as csv to snapshot_dir
        if stream == 'products':
            snapshot = pd.DataFrame(columns=['name', 'skuCode', 'articleCode', 'price', 'updated_at', 'status', 'qty', 'UnlimitedStock', 'optiply_id', 'mergedinfo'])
            snapshot.to_csv(f"{snapshot_dir}/{stream}.snapshot.csv", index=False)

        #else with columns created_at,entity_id,subtotal,updated_at,items,state,optiply_id if stream == 'orders' and save it as csv to snapshot_dir
        elif stream == 'orders':
            snapshot = pd.DataFrame(columns=['created_at', 'entity_id', 'optiply_id'])
            snapshot.to_csv(f"{snapshot_dir}/{stream}.snapshot.csv", index=False)

    return snapshot