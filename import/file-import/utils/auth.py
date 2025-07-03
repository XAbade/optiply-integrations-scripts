import os
import requests
import datetime
import backoff
import json
import pandas as pd
import random
import logging
logging.getLogger('backoff').setLevel(logging.CRITICAL)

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

        print(self.config)
        optiply_base_url = os.environ.get('optiply_base_url', 'https://dashboard.acceptance.optiply.com/api')
        url = f"{optiply_base_url}/auth/oauth/token?grant_type=password"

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

    @backoff.on_exception(backoff.constant, Exception, max_tries=10,interval = 20)
    def _request(self, method, dummy=False, **kwargs):
        # Log the request
        print(f"{method} URL=[{kwargs.get('url')}] Payload=[{kwargs.get('data')}]")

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

        # uptade the headers to use the latest access_token
        if not dummy and self.config.get("access_token", None):
            kwargs.update(
                {
                    "headers": {
                        "Content-Type": "application/vnd.api+json",
                        "Authorization": f'Bearer {self.config["access_token"]}',
                    }
                }
            )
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
                print("DEBUG -- Getting new access_token")
                self.get_access()
                # Retry the request with the new token
                if not dummy and self.config.get("access_token", None):
                    kwargs.update(
                        {
                            "headers": {
                                "Content-Type": "application/vnd.api+json",
                                "Authorization": f'Bearer {self.config["access_token"]}',
                            }
                        }
                    )
                response = requests.request(method, **kwargs, timeout=60)
                print(f"STATUS CODE after retry: {response.status_code}")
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
            #and not (response.status_code == 500 and method == 'POST' and ('supplierProducts' in kwargs.get("url")))
        ):
            raise Exception(response.text)
        return response


    def get_data(self,url):

        # Preparing Parameters
        parameters = {
            "page[limit]" : 100,
            "page[offset]": 0,
            "sort": "id"
        }

        # Array to save the data
        data = []

        # Looping on pages
        paginate = 0
        while paginate is not None:

            # Getting the repsonse from the endpoint
            # print(parameters) # ancient loop debugging method
            response = self._request("GET", url=url,params=parameters)
            paginate += 1 

            if response.status_code == 200:
                
                # parsing the repsonse 
                resp = response.json()
                data += resp['data']

                # Stop paginating if the endpoint returns empty array
                if len(response.json()['data']) == 0:
                    paginate = None
                else:
                    parameters.update({"page[offset]": (paginate)*parameters['page[limit]']})
                
            else:
                raise Exception(response.text)

        return data

    def update_tenant_config(self, access_token):
    # Confirm the file exists
        if not os.path.exists(self.config_path):
            raise FileNotFoundError(f"Config file not found: {self.config_path}")

        print(f"DEBUG -- Reading config from: {self.config_path}")

        # Read data from tenant_config.json
        with open(self.config_path, "r") as json_f:
            data = json.load(json_f)

        updated = False

        # Update/Create access_token in the correct section
        if "importCredentials" in data:
            data["importCredentials"]["access_token"] = access_token
            updated = True
            print("DEBUG -- Updated access_token in importCredentials section")

        if "apiCredentials" in data:
            data["apiCredentials"]["access_token"] = access_token
            updated = True
            print("DEBUG -- Updated access_token in apiCredentials section")

        if not updated:
            print("WARNING -- Neither importCredentials nor apiCredentials section was found in config.")

        # Write it back to the tenant_config.json
        with open(self.config_path, "w") as json_f:
            json.dump(data, json_f, indent=2)

        print(f"DEBUG -- New access_token written to: {self.config_path}")
        print(f"DEBUG -- access_token value: {access_token}")

    def check_access(self):
        """Returns True if the token is valid, false if it's not"""
        # Dummy endpoit to check access
        optiply_base_url = os.environ.get('optiply_base_url', 'https://api-accept.optiply.com/v1')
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