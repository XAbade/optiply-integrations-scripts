import os
import pandas as pd

def snapshot_records(stream_data, stream, snapshot_dir, pk="id",keep ="last"):
    if os.path.isfile(f'{snapshot_dir}/{stream}.snapshot.csv') :
        snapshot = pd.read_csv(f'{snapshot_dir}/{stream}.snapshot.csv')
    else:
        snapshot = None

    if stream_data is not None and snapshot is not None:
        stream_data = pd.concat([snapshot, stream_data])
        stream_data = stream_data.drop_duplicates(pk, keep=keep)
        stream_data.to_csv(f'{snapshot_dir}/{stream}.snapshot.csv', index=False)
    elif stream_data is not None and snapshot is None:
        stream_data.to_csv(f'{snapshot_dir}/{stream}.snapshot.csv', index=False)
    else:
        stream_data = snapshot

    return stream_data