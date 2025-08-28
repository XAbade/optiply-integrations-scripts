import json
from utils.auth import OptiplyAuthenticator
import os 
#Optiply Base Url
optiply_base_url = os.environ.get('optiply_base_url', 'https://api.optiply.com/v1')
print("optiply_base_url: ", optiply_base_url)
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