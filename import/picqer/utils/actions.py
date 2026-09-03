import json
import os

optiply_base_url = os.environ.get("OPTIPLY_BASE_URL") or os.environ.get(
    "optiply" + "_base_url",
    "https://api.optiply.com/v1",
)
print("optiply_base_url: ", optiply_base_url)


# POST RECORDS TO OPTIPLY
def post_optiply(api_creds, auth, payload, entity, timeout=300):
    # entity_url = entity.lower()
    url = f"{optiply_base_url}/{entity}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    # Preparing payload for the entity
    payload = json.dumps({"data": {"type": entity, "attributes": payload}})

    response = auth._request("POST", url=url, data=payload, timeout=timeout)
    return response


# PATCH RECORDS TO OPTIPLY
def patch_optiply(api_creds, auth, payload, optiply_id, entity, timeout=300):
    # entity_url = entity.lower()
    url = f"{optiply_base_url}/{entity}/{optiply_id}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    # Preparing payload for the entity
    payload = json.dumps({"data": {"type": entity, "attributes": payload}})

    response = auth._request("PATCH", url=url, data=payload, timeout=timeout)
    return response


# DELETE RECORDS TO OPTIPLY
def delete_optiply(api_creds, auth, optiply_id, entity, timeout=300):
    # entity_url = entity.lower()
    url = f"{optiply_base_url}/{entity}/{optiply_id}?accountId={api_creds['account_id']}&couplingId={api_creds['couplingId']}"

    # Send the updated product
    response = auth._request("DELETE", url=url, timeout=timeout)
    return response


# GET RECORDS TO OPTIPLY
def get_optiply(api_creds, auth, url, timeout=300):
    # Send the updated product
    response = auth._request("GET", url=url, timeout=timeout)
    return response
