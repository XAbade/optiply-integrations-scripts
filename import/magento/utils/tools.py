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

def delete_from_snapshot(delete_items, stream, snapshot_dir, pk="id"):
    if os.path.isfile(f"{snapshot_dir}/{stream}.snapshot.csv"):
        snapshot = pd.read_csv(f"{snapshot_dir}/{stream}.snapshot.csv")
        snapshot[pk] = snapshot[pk].astype(str)
    else:
        return None
    delete_items[pk] = delete_items[pk].astype(str)
    delete_items = pd.concat([snapshot, delete_items])
    delete_items = delete_items.drop_duplicates(pk, keep=False)
    delete_items.to_csv(f"{snapshot_dir}/{stream}.snapshot.csv", index=False)

    return delete_items


def snapshot_records(stream_data, stream, snapshot_dir, pk="id", return_full=False):
    if stream_data is None:
        return None

    return_data = None

    if os.path.isfile(f"{snapshot_dir}/{stream}.snapshot.csv"):
        snapshot = pd.read_csv(f"{snapshot_dir}/{stream}.snapshot.csv")
        snapshot[pk] = snapshot[pk].astype(str)
    else:
        snapshot = None

    if snapshot is not None:
        # If snapshot is present, drop any duplicats from the return data
        stream_data[pk] = stream_data[pk].astype(str)
        stream_data = pd.concat([snapshot, stream_data])
        return_data = stream_data.drop_duplicates(pk, keep=False)
        # Save the updated snapshot
        stream_data = stream_data.drop_duplicates(pk, keep="last")
        stream_data.to_csv(f"{snapshot_dir}/{stream}.snapshot.csv", index=False)
        if return_full:
            return stream_data
    else:
        # Otherwise, snapshot and use stream_data as the return
        stream_data.to_csv(f"{snapshot_dir}/{stream}.snapshot.csv", index=False)
        return_data = stream_data

    return return_data
