import os
import pandas as pd
import requests
import hashlib 

def get_snaphot(stream,snapshot_dir):
    if os.path.isfile(f"{snapshot_dir}/{stream}.snapshot.csv"):
        snapshot = pd.read_csv(f"{snapshot_dir}/{stream}.snapshot.csv")
    else:
        snapshot = None

    return snapshot

def delete_from_snapshot(delete_items,stream,snapshot_dir,pk='id'):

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


def snapshot_records(stream_data, stream, snapshot_dir, pk="id", return_full = False):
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
        snapshot = pd.read_csv(f"{snapshot_dir}/{stream}.snapshot.csv")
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

def read_csv_folder_(path, converters={}, index_cols={}, ignore=[],ensure_type = {}):
    """
    Convenience method to read a set of CSV files in a folder, based on the read_csv(). This method assumes that the
    files are being pulled in a stream and follow a naming convention with the stream/ entity / table name is the first
    word in the file name for example; Account-20200811T121507.csv is for an entity called "Account".

    :param path: the folder directory
    :param converters: a dictionary with an array of converters that are passed to
    read_csv, the key of the dictionary is the name of the entity.
    :param index_cols: a dictionary with an array of
    index_cols, the key of the dictionary is the name of the entity.

    ignore = [...] -> List of files to ignore

    :return: a dict of pandas.DataFrames. the keys of which are the entity names

    Examples
    --------
    IN[31]: entity_data = read_csv_folder(CSV_FOLDER_PATH, index_cols={'Invoice': 'DocNumber'},
                        converters={'Invoice': {'Line': ast.literal_eval, 'CustomField': ast.literal_eval,
                                                'Categories': ast.literal_eval}})
    IN[32]: df = entity_data['Account']
    """

    is_directory = os.path.isdir(path)
    all_files = []
    results = {}
    if is_directory:
        for entry in os.listdir(path):
            if os.path.isfile(os.path.join(path, entry)) and os.path.join(path, entry).endswith('.csv'):
                all_files.append(os.path.join(path, entry))

    else:
        all_files.append(path)

    #print(f"Collecting data for {all_files}")

    for file in all_files:
        split_path = file.split('/')
        entity_type = split_path[len(split_path) - 1].split('.csv')[0]

        if '-' in entity_type:
            entity_type = entity_type.split('-')[0]

        if entity_type not in results and entity_type not in ignore:
            #print(f"Reading file of type {entity_type} in the data file {file}")
            results[entity_type] = pd.read_csv(file, index_col=index_cols.get(entity_type),
                                               converters=converters.get(entity_type),dtype=ensure_type.get(entity_type))

    return results