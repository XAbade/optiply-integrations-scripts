import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from utils.auth import OptiplyAuthenticator
import os

optiply_base_url = os.environ.get('optiply_base_url', 'https://api.optiply.com/v1')

DEFAULT_WRITE_WORKERS = 3
MAX_WRITE_WORKERS = 5


def get_write_workers_from_env():
    """Number of parallel Optiply write workers, from env var OPTIPLY_WRITE_WORKERS (1-5)."""
    raw = os.environ.get("OPTIPLY_WRITE_WORKERS")
    if raw is None or raw.strip() == "":
        return DEFAULT_WRITE_WORKERS
    try:
        workers = int(raw)
    except ValueError:
        print(f"WARNING -- invalid OPTIPLY_WRITE_WORKERS={raw!r}, using {DEFAULT_WRITE_WORKERS}")
        return DEFAULT_WRITE_WORKERS
    return max(1, min(workers, MAX_WRITE_WORKERS))


OPTIPLY_WRITE_WORKERS = get_write_workers_from_env()
print("OPTIPLY_WRITE_WORKERS: ", OPTIPLY_WRITE_WORKERS)


# RUN ONE REQUEST FUNCTION PER ROW, IN PARALLEL WHEN OPTIPLY_WRITE_WORKERS > 1
def run_rows(records, send_row, workers=None):
    """Call send_row(i, row) for every row of records, raising the first error like a plain loop.

    After the first failure no new rows start; rows already in flight finish before the raise.
    send_row must not write to records (pandas is not thread-safe): collect results in a dict.
    """
    workers = OPTIPLY_WRITE_WORKERS if workers is None else max(1, workers)

    if workers == 1:
        for i, row in records.iterrows():
            send_row(i, row)
        return

    error = None
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(send_row, i, row) for i, row in records.iterrows()]
        for future in as_completed(futures):
            if future.cancelled():
                continue
            if future.exception() is not None and error is None:
                error = future.exception()
                for pending in futures:
                    pending.cancel()
    if error is not None:
        raise error

# POST RECORDS TO OPTIPLY
def post_optiply(api_creds, auth, payload, entity):
    #entity_url = entity.lower()
    url = f"{optiply_base_url}/{entity}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    # Preparing payload for the entity
    payload = json.dumps({
        "data": {
            "type": entity,
            "attributes": payload
        }
    })

    response = auth._request("POST", url=url, data=payload)
    return response


# PATCH RECORDS TO OPTIPLY
def patch_optiply(api_creds, auth, payload, optiply_id, entity):
    #entity_url = entity.lower()
    url = f"{optiply_base_url}/{entity}/{optiply_id}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    # Preparing payload for the entity
    payload = json.dumps({
        "data": {
            "type": entity,
            "attributes": payload
        }
    })

    response = auth._request("PATCH", url=url, data=payload)
    return response


# DELETE RECORDS TO OPTIPLY
def delete_optiply(api_creds, auth, optiply_id, entity):
    #entity_url = entity.lower()
    url = f"{optiply_base_url}/{entity}/{optiply_id}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    # Send the updated product
    response = auth._request("DELETE", url=url)
    return response


# GET RECORDS TO OPTIPLY
def get_optiply(api_creds, auth, url):
    # Send the updated product
    response = auth._request("GET", url=url)
    return response