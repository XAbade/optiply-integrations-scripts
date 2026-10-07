import os
import requests
import datetime
import backoff
import json
import pandas as pd
import random
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
logging.getLogger('backoff').setLevel(logging.CRITICAL)

DEFAULT_GET_WORKERS = 1
MAX_GET_WORKERS = 5


def get_workers_from_env():
    """Number of parallel Optiply GET workers, from env var OPTIPLY_GET_WORKERS (1-5)."""
    raw = os.environ.get("OPTIPLY_GET_WORKERS")
    if raw is None or raw.strip() == "":
        return DEFAULT_GET_WORKERS
    try:
        workers = int(raw)
    except ValueError:
        print(f"WARNING -- invalid OPTIPLY_GET_WORKERS={raw!r}, using {DEFAULT_GET_WORKERS}")
        return DEFAULT_GET_WORKERS
    return max(1, min(workers, MAX_GET_WORKERS))


OPTIPLY_GET_WORKERS = get_workers_from_env()
print("OPTIPLY_GET_WORKERS: ", OPTIPLY_GET_WORKERS)

class OptiplyAuthenticator:
    def __init__(self, credentials, dir_path, output_dir) -> None:
        self.config = credentials
        self.config_path = dir_path
        self.last_refreshed = None
        self.output_dir = output_dir
        self.test = bool(
            credentials.get("hotglue_test", os.environ.get("IS_TEST", False))
        )
        self.requests_table = None
        if self.test:
            self.prepare_testing()
        self._token_lock = threading.RLock()

    def prepare_testing(self) -> None:
        # Create the test_output.csv
        self.requests_table = pd.DataFrame(columns=["uri", "method", "payload"])

    # Checks if there's an access_token in the tenant_config.json
    def is_token_valid(self):

        # If we're running a test etl return true, since we're not making any real requests.
        if self.test:
            return True

        # If there is not, return False -> Create new token
        if not self.config.get("access_token"):
            return False

        # If there is, check if it's valid
        # If it is -> use it!
        # If it is not -> Create new token!
        if self.check_access():
            return True
        return False

    def get_access(self):
        optiply_dashboard_url = os.environ.get('optiply_dashboard_url', 'https://dashboard.optiply.nl/api')
        # for local testing only
        #optiply_dashboard_url = "https://dashboard.acceptance.optiply.com/api"
        url = f"{optiply_dashboard_url}/auth/oauth/token?grant_type=password"

        data = {
            "username": self.config.get("username"),
            "password": self.config.get("password"),
        }
        client_id = self.config.get("client_id")
        client_secret = self.config.get("client_secret")

        if client_id and client_secret:
            resp = self._request(
                "POST", dummy=True, url=url, data=data, auth=(client_id, client_secret)
            )
        else:
            raise Exception("MISSING CONFIG -- client_id or client_secret")
        print("DEBUG -- resp: ", resp)
        self.validate_and_update(resp)

    def validate_and_update(self, resp):

        if 500 <= resp.status_code < 600:
            msg = resp.text
            raise Exception(msg)
        elif 400 <= resp.status_code < 500:
            msg = resp.text
            raise Exception(msg)

        resp = resp.json()

        self.last_refreshed = datetime.datetime.utcnow()

        self.config["access_token"] = resp["access_token"]
        self.config["refresh_token"] = resp["refresh_token"]

        # Updating the tenant-config
        self.update_tenant_config(self.config["access_token"])

    def access_token(self):
        # Check if access token is valid
        if self.is_token_valid():
            # If it is, return it
            return self.config["access_token"]

        # Otherwise, we need to generate access_token and refresh_token
        self.get_access()
        return self.config["access_token"]

    def _update_auth_headers(self, kwargs, dummy=False):
        """Update kwargs with authorization headers if access token exists and not dummy request"""
        if not dummy and self.config.get("access_token", None):
            kwargs.update(
                {
                    "headers": {
                        "Content-Type": "application/vnd.api+json",
                        "Authorization": f'Bearer {self.config["access_token"]}',
                    }
                }
            )
        return kwargs

    @backoff.on_exception(backoff.constant, Exception, max_tries=10,interval = 20)
    def _request(self, method, dummy=False, **kwargs):
        # Log the request; the token request (dummy) carries credentials, so omit its payload
        payload = "<redacted>" if dummy else kwargs.get("data")
        print(f"{method} URL=[{kwargs.get('url')}] Payload=[{payload}]")

        if self.test and method != "GET":
            # Create the mock response
            response = FakeResponse()
            response.status_code = 200

            # remove remoteDAtaSyncedToDate from payload
            payload = kwargs.get("data", None)
            if payload is not None:
                payload = json.loads(payload)
                payload["data"]["attributes"].pop("remoteDataSyncedToDate")

            # append the url, method and payload to the test_output.csv
            self.requests_table = pd.concat(
                [
                    self.requests_table,
                    pd.DataFrame.from_dict(
                        {
                            "uri": [kwargs.get("url")],
                            "method": [method],
                            "payload": [payload],
                        }
                    ),
                ]
            )

            # save the output
            test_dir = f"{self.output_dir}/test_output.csv"
            self.requests_table.to_csv(test_dir, index=False)

            # return the fake response
            return response

        # Update headers with authorization token
        kwargs = self._update_auth_headers(kwargs, dummy)
        sent_token = self.config.get("access_token")
        response = requests.request(method, **kwargs, timeout=60)
        # Log the response status code
        print(f"STATUS CODE {response.status_code}")

        if response.status_code == 401:
            if (
                "UserDetailsService returned null, which is an interface contract violation"
                in response.text
            ):
                raise Exception(
                    "CREDENTIALS ARE WRONG -- update client_secret and client_id"
                )
            else:
                # Parallel GET workers can hit the same expiry together: one refreshes, the rest
                # wait on the lock and reuse its token (RLock: get_access itself goes through _request).
                with self._token_lock:
                    if self.config.get("access_token") == sent_token:
                        print("DEBUG -- Getting new access_token")
                        self.get_access()
                        # Patch linkedTargets with the new access token
                        self.patch_linked_targets()
                    else:
                        print("DEBUG -- access_token already refreshed by another request")
                # Retry the original request with the new token
                print("DEBUG -- Retrying original request with new token")
                kwargs = self._update_auth_headers(kwargs, dummy)
                response = requests.request(method, **kwargs, timeout=60)
                print(f"STATUS CODE {response.status_code}")
        if (
            response.status_code > 400 or response.status_code < 200
        ) and response.status_code not in [404,409]:
        #) and response.status_code not in [404,409,500]:
            response.raise_for_status()

        # If the status of the response is not a success code, we raise an Exception
        # TODO: Will this cause an issue because of the backoff?
        # if response.status_code not in [200, 201, 204, 409]:
        #     raise Exception(response.text)

        # return response

        if (
            response.status_code not in [200, 201, 204, 409]
            # this error is specific for Suppliers and we will retry the POST without the email
            and not (response.status_code == 400 and "is not a valid address" in response.text)
            # this error is specific for SuppliersProducts that might already been deleted form the customer in our FE OR if is a sellOrder
            and not (response.status_code == 404 and method == 'DELETE' and ('supplierProducts' in kwargs.get("url")))
            and not (response.status_code == 404 and method == 'DELETE' and ('sellOrders' in kwargs.get("url")))
            and not (response.status_code == 404 and method == 'POST' and ('receiptLines' in kwargs.get("url")))
            and not (response.status_code == 404 and method == 'PATCH' and ('supplierProducts' in kwargs.get("url")))
            #and not (response.status_code == 500 and method == 'POST' and ('supplierProducts' in kwargs.get("url")))
        ):
            raise Exception(response.text)
        return response


    def _get_page(self, url, offset, limit):
        parameters = {
            "page[limit]": limit,
            "page[offset]": offset,
            "sort": "id"
        }
        response = self._request("GET", url=url, params=parameters)
        if response.status_code != 200:
            raise Exception(response.text)
        return response.json()['data']

    def get_data(self, url, workers=None):
        workers = OPTIPLY_GET_WORKERS if workers is None else max(1, workers)
        limit = 100

        # First page runs alone so a token refresh (401) happens before threads share auth state.
        page = self._get_page(url, 0, limit)
        data = list(page)
        next_page = 1

        # Fetch the remaining pages in ordered waves of `workers`; stop at the first empty page.
        with ThreadPoolExecutor(max_workers=workers) as executor:
            while page:
                offsets = [(next_page + i) * limit for i in range(workers)]
                pages = executor.map(lambda offset: self._get_page(url, offset, limit), offsets)
                for page in pages:
                    if not page:
                        break
                    data += page
                next_page += workers

        return data

    def update_tenant_config(self, access_token):
        # Read data from tenant_config.json
        json_f = open(self.config_path, "r")
        data = json.load(json_f)
        # Update/Create access_token
        data["importCredentials"]["access_token"] = access_token
        # Write it on the tenant_config.json
        json_f = open(self.config_path, "w")
        json.dump(data, json_f)
        print("DEBUG -- new access_token written in tenant_config.json")

    def patch_linked_targets(self):
        """Patch linkedTargets with the new access token"""
        try:
            tenant_id = os.environ.get('USER_ID', os.environ.get('TENANT'))
            env_id = os.environ.get('ENV_ID')
            if not tenant_id or not env_id:
                print("WARNING -- USER_ID/TENANT or ENV_ID not set, skipping linkedTargets patch")
                return

            url = f"https://client-api.hotglue.xyz/{env_id}/pf3QPfFOz/{tenant_id}/linkedTargets"
            
            payload = {
                "target": "optiply",
                "config": {
                    "access_token": self.config["access_token"]
                }
            }
            
            headers = {
                "Content-Type": "application/json",
                "x-api-key": os.environ.get("API_KEY")
            }
            print(f"🔧 PATCHING LINKED TARGETS -- Tenant: {tenant_id}")
            print(f"🔧 PATCHING LINKED TARGETS -- URL: {url}")
            print(f"🔧 PATCHING LINKED TARGETS -- New access token: {self.config['access_token'][:20]}...")
            
            response = requests.patch(
                url,
                json=payload,
                headers=headers,
                timeout=60
            )
            
            if response.status_code in [200, 201, 204]:
                print(f"✅ SUCCESS -- LinkedTargets patched successfully for tenant {tenant_id}")
            else:
                print(f"❌ FAILED -- LinkedTargets patch failed: {response.status_code} - {response.text}")
                
        except Exception as e:
            print(f"❌ ERROR -- Exception while patching linkedTargets: {str(e)}")

    def check_access(self):
        """Returns True if the token is valid, false if it's not"""
        # Dummy endpoit to check access
        optiply_base_url = os.environ.get('optiply_base_url', 'https://api.optiply.com/v1')
        url = f"{optiply_base_url}/products?page[limit]=1&page[offset]=0"
        response = self._request("GET", url=url)

        if response.status_code == 200:
            print("DEBUG -- access_token in tenant_config.json is valid!")
            return True
        print("DEBUG -- access_token in tenant_config.json is NOT VALID!")
        return False


class FakeResponse(requests.Response):
    def json(self, **kwargs):
        return {"data": {"id": random.randint(0, 1e10)}}

