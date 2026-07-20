import os
import pandas as pd
import requests
import hashlib 

#def get_snaphot(stream,snapshot_dir):
def get_snaphot(stream,snapshot_dir, converters={}):
    if os.path.isfile(f"{snapshot_dir}/{stream}.snapshot.csv"):
        #snapshot = pd.read_csv(f"{snapshot_dir}/{stream}.snapshot.csv")
        snapshot = pd.read_csv(f"{snapshot_dir}/{stream}.snapshot.csv", converters=converters)#, dtype="object")
    else:
        snapshot = None

    return snapshot


def get_unit_conversion_units(unit_factors):
    """Return normalized source units whose configured factor changes quantity."""
    if not unit_factors:
        return set()

    conversion_units = set()
    for mapping in unit_factors:
        normalized_mapping = {str(key).casefold(): value for key, value in mapping.items()}
        unit = normalized_mapping.get("unit")
        try:
            factor = float(normalized_mapping.get("factor", 1))
        except (TypeError, ValueError):
            continue

        if unit is not None and factor != 1:
            conversion_units.add(str(unit).strip().casefold())

    return conversion_units


def apply_exact_lot_size_export_rules(
    buy_order_lines,
    use_lot,
    use_purchase_lot_size,
    unit_filter,
    unit_conversion_units,
):
    """Keep lot division only for rows with an explicitly converted purchase unit."""
    if buy_order_lines is None or buy_order_lines.empty:
        return buy_order_lines

    if not use_lot:
        buy_order_lines["lot_size"] = 1
        return buy_order_lines

    if not use_purchase_lot_size:
        return buy_order_lines

    normalized_conversion_units = {
        str(unit).strip().casefold() for unit in unit_conversion_units if unit is not None
    }
    if not unit_filter or not normalized_conversion_units or "PurchaseUnit" not in buy_order_lines.columns:
        buy_order_lines["lot_size"] = 1
        return buy_order_lines

    purchase_units = (
        buy_order_lines["PurchaseUnit"]
        .fillna("")
        .astype(str)
        .str.strip()
        .str.casefold()
    )
    buy_order_lines.loc[~purchase_units.isin(normalized_conversion_units), "lot_size"] = 1
    return buy_order_lines


def delete_from_snapshot(delete_items,stream,snapshot_dir,pk='id'):

    if os.path.isfile(f"{snapshot_dir}/{stream}.snapshot.csv"):
        snapshot = pd.read_csv(f"{snapshot_dir}/{stream}.snapshot.csv")#, dtype="object")
        snapshot[pk] = snapshot[pk].astype(str)
    else:
        return None
    delete_items[pk] = delete_items[pk].astype(str)
    delete_items = pd.concat([snapshot, delete_items])
    delete_items = delete_items.drop_duplicates(pk, keep=False)
    delete_items.to_csv(f"{snapshot_dir}/{stream}.snapshot.csv", index=False)

    return delete_items


def snapshot_records(stream_data, stream, snapshot_dir, pk="id", return_full = False):
    if stream_data is None:
        return None

    return_data = None

    if os.path.isfile(f"{snapshot_dir}/{stream}.snapshot.csv"):
        snapshot = pd.read_csv(f"{snapshot_dir}/{stream}.snapshot.csv", dtype="object")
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


def get_data(url,token):
    # Preparing Parameters
    parameters = {
        "page[limit]" : 100,
        "page[offset]": 0
    }

    # Preparing Auth Headers
    headers = {
        'Content-Type': 'application/vnd.api+json',
        'Authorization': f'Bearer {token}'
    }

    # Array to save the data
    data = []

    # Looping on pages
    paginate = 0
    while paginate is not None:

        # Getting the repsonse from the endpoint
        # print(parameters) # ancient loop debugging method
        response = requests.request("GET", url, headers=headers,params=parameters)
        paginate += 1 

        if response.status_code == 200:
            
            # parsing the repsonse 
            resp = response.json()
            data += resp['data']

            # Stop paginating if the endpoint returns empty array
            if len(response.json()['data']) < 1:
                paginate = None
            else:
                parameters.update({"page[offset]": (paginate)*parameters['page[limit]']})
            
            
        else:
            raise Exception(response.text)

    return data


def update_and_snapshot(stream_data:pd.DataFrame, stream, snapshot_dir, pk="id") -> list:
    """
    Snapshotting logic suitable for incremental sync in the case that we DO NOT want the 
    old data to be sent toguether along with the new data. 

    stream_data : pd.DataFrame containing the data from the sync.
    stream : stream name to be written on the snapshot csv file 
    snapshot_dir : snapshot folder 
    pk : primary key to check for duplicates and updated

    """
    if stream_data is None:
        return None

    # Return data [new_records,updated_records]
    updated_records = None 
    new_records = None 


    if os.path.isfile(f"{snapshot_dir}/{stream}.snapshot.csv"):
        snapshot = pd.read_csv(f"{snapshot_dir}/{stream}.snapshot.csv", dtype="object")
    else:
        snapshot = None

    if snapshot is not None:
        # If snapshot is present:
        
        # The stream data that is present in the snapshot 
        mask = stream_data[pk].isin(list(snapshot[pk]))
        
        # New records are not in the snapshot 
        new_records = stream_data[~mask]
        # Updated records are in the snapshot but appeared again 
        updated_records = stream_data[mask]


        # Snapshot the data
        stream_data = pd.concat([snapshot, stream_data])
        stream_data = stream_data.drop_duplicates(pk, keep="last")
        stream_data.to_csv(f"{snapshot_dir}/{stream}.snapshot.csv", index=False)
    else:
        # Otherwise, snapshot and use stream_data as the return
        stream_data.to_csv(f"{snapshot_dir}/{stream}.snapshot.csv", index=False)
        new_records = stream_data

    return_data = new_records,updated_records
    return return_data


# --- Debug only - Slack notification ---
import requests
import json
import os

def send_slack_notification(tenant_id: str, entity_name: str, number_of_records: int):
    # Construct the message payload using an f-string
    message = {
        "text": f":rotating_light: EXPORT ETL {tenant_id}! New {entity_name}: {number_of_records} records have been exported."
    }

    # This will send a message to the Slack Xavier Abade
    slack_webhook_url = "https://hooks.slack.com/services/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"

    try:
        # Send the POST request to the webhook URL
        response = requests.post(
            slack_webhook_url, 
            data=json.dumps(message), 
            headers={'Content-Type': 'application/json'}
        )

        # Raise an exception if the request was unsuccessful
        response.raise_for_status()

        print("Message sent successfully!")

    except requests.exceptions.RequestException as e:
        print(f"Failed to send message: {e}")