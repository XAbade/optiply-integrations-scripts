import os
import requests
import datetime
import backoff
import json
import pandas as pd
import random
import uuid
import threading

optiply_base_url = os.environ.get('optiply_base_url', 'https://api.optiply.com/v1')
optiply_dashboard_url = os.environ.get('optiply_dashboard_url', 'https://dashboard.optiply.nl/api')
DEFAULT_REQUEST_TIMEOUT = 60


class FatalAuthError(Exception):
    pass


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
        # Write requests may run in parallel threads (utils.actions.run_rows):
        # one token refresh at a time, one test_output.csv write at a time.
        self._refresh_lock = threading.Lock()
        self._test_output_lock = threading.Lock()
        if self.test:
            self.prepare_testing()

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

    @backoff.on_exception(
        backoff.constant,
        Exception,
        max_tries=10,
        interval=20,
        giveup=lambda exc: isinstance(exc, FatalAuthError),
    )
    def _request(self, method, dummy=False, **kwargs):
        return self._request_once_with_refresh(method, dummy=dummy, **kwargs)

    def _request_once_with_refresh(self, method, dummy=False, **kwargs):
        token_used = self.config.get("access_token")
        response = self._send_request(method, dummy=dummy, **kwargs)

        if response.status_code == 401:
            if (
                "UserDetailsService returned null, which is an interface contract violation"
                in response.text
            ):
                raise FatalAuthError(
                    "CREDENTIALS ARE WRONG -- update client_secret and client_id"
                )
            if dummy:
                raise FatalAuthError(response.text)
            with self._refresh_lock:
                # Another thread may already have refreshed the token this request used.
                if self.config.get("access_token") == token_used:
                    print(f"DEBUG -- refreshing access_token after 401 for {method} {kwargs.get('url')}")
                    self.get_access()
            response = self._send_request(method, dummy=dummy, **kwargs)
            if response.status_code == 401:
                raise FatalAuthError(response.text)

        self._validate_response(response, method, kwargs.get("url"))
        return response

    def _send_request(self, method, dummy=False, **kwargs):
        print(f"{method} URL=[{kwargs.get('url')}]")

        if self.test and method != "GET":
            # Create the mock response
            response = FakeResponse()
            response.status_code = 200

            # remove remoteDataSyncedToDate from payload if present
            payload = kwargs.get("data", None)
            if payload is not None and isinstance(payload, str):
                payload = json.loads(payload)
                payload.get("data", {}).get("attributes", {}).pop(
                    "remoteDataSyncedToDate", None
                )

            # append the url, method and payload to the test_output.csv
            with self._test_output_lock:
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

        if "timeout" not in kwargs:
            kwargs["timeout"] = DEFAULT_REQUEST_TIMEOUT

        # update the headers to use the latest access_token
        if not dummy and self.config.get("access_token", None):
            headers = dict(kwargs.get("headers") or {})
            headers.update(
                {
                    "Content-Type": "application/vnd.api+json",
                    "Authorization": f'Bearer {self.config["access_token"]}',
                    "User-Agent": "hotglue_py_agent",
                }
            )
            kwargs["headers"] = headers

        response = requests.request(method, **kwargs)
        print(f"{method} URL=[{kwargs.get('url')}] STATUS CODE {response.status_code}")
        return response

    def _validate_response(self, response, method, url):
        if (
            response.status_code > 400 or response.status_code < 200
        ) and response.status_code not in [404, 409]:
            response.raise_for_status()

        # If the status of the response is not a success/known compatibility code, raise an Exception.
        if not self._is_compatible_response(response, method, url):
            raise Exception(response.text)

    def _is_compatible_response(self, response, method, url):
        url = url or ""
        return (
            response.status_code in [200, 201, 204, 409]
            # this error is specific for Suppliers and we will retry the POST without the email
            or (response.status_code == 400 and "is not a valid address" in response.text)
            # entity-specific compatibility exceptions preserved from the original Generic authenticator
            or (response.status_code == 404 and method == 'DELETE')
            or (response.status_code == 404 and method == 'POST' and ('receiptLines' in url))
            or (response.status_code == 404 and method == 'PATCH' and ('supplierProducts' in url))
        )

    def update_tenant_config(self, access_token):
        # Read data from tenant_config.json
        with open(self.config_path, "r") as json_f:
            data = json.load(json_f)

        # Update/Create access_token
        data["apiCredentials"]["access_token"] = access_token
        self.config["access_token"] = access_token

        # Write it on the tenant_config.json
        with open(self.config_path, "w") as json_f:
            json.dump(data, json_f)
        print("DEBUG -- new access_token written in tenant_config.json")

    def check_access(self):
        """Returns True if the token is valid, false if it's not"""
        # Dummy endpoint to check access
        url = f"{optiply_base_url}/products?page[limit]=1&page[offset]=0"
        response = self._request("GET", url=url)

        if response.status_code == 200:
            print("DEBUG -- access_token in tenant_config.json is valid!")
            return True
        print("DEBUG -- access_token in tenant_config.json is NOT VALID!")
        return False

    def get_data(self, url, pagination=True, params=None):
        # Preparing Parameters without mutating caller input
        parameters = dict(params or {})

        if not pagination:
            response = self._request("GET", url=url, params=parameters)
            if response.status_code == 200:
                return response.json()['data']
            raise Exception(response.text)

        parameters.setdefault("page[limit]", 100)
        parameters.setdefault("page[offset]", 0)
        parameters.setdefault("sort", "id")

        # Array to save the data
        data = []

        # Looping on pages
        paginate = 0
        while paginate is not None:

            # Getting the response from the endpoint
            response = self._request("GET", url=url, params=parameters)
            paginate += 1

            if response.status_code == 200:

                # parsing the response
                resp = response.json()
                data += resp['data']

                # Stop paginating if the endpoint returns empty array
                if len(resp['data']) == 0:
                    paginate = None
                else:
                    parameters.update({"page[offset]": (paginate) * parameters['page[limit]']})

            else:
                raise Exception(response.text)

        return data


class FakeResponse(requests.Response):
    def json(self, **kwargs):
        response_id = random.randint(0, int(1e10))
        return {"data": {"id": response_id, "attributes": {"uuid": str(uuid.uuid4())}}}
