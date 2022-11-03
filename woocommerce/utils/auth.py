import requests
import datetime
import backoff
import json

class OptiplyAuthenticator:
    def __init__(self, credentials, dir_path) -> None:
        self.config = credentials
        self.config_path = dir_path
        self.last_refreshed = None
    
    # Checks if there's an access_token in the tenant_config.json
    def is_token_valid(self):
        # If there is not, return False -> Create new token
        if not self.config.get("access_token"):
            return False

        # If there is, check if it's valid 
        # If it is -> use it!
        # If it is not -> Create new token! 
        if self.check_access(self.config.get("access_token")):
            return True 
        return False

    def get_access(self):
        url = "https://dashboard.optiply.nl/api/auth/oauth/token?grant_type=password"

        data = {
            "username": self.config.get("username"),
            "password": self.config.get("password"),
        }
        client_id = self.config.get("client_id")
        client_secret = self.config.get("client_secret")

        resp = self._request("POST",
            url = url, data=data, auth=(client_id, client_secret))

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

    def update_token(self) -> None:

        url = "https://dashboard.optiply.nl/api/auth/oauth/token"

        params = {
            "grant_type": "refresh_token",
            "refresh_token": self.config["refresh_token"],
        }

        resp = self._request("POST",
            url = url,
            auth=(self.config["client_id"], self.config["client_secret"]),
            params=params,
        )

        self.validate_and_update(resp)

    def access_token(self):
        # Check if access token is valid
        if self.is_token_valid():
            # If it is, return it
            return self.config["access_token"]

        # If it isn't, we need to refresh

        # Check if refresh_token is present
        if "refresh_token" in self.config:
            # Use it to refresh
            self.update_token()
            return self.config["access_token"]

        # Otherwise, we need to generate access_token and refresh_token
        self.get_access()
        return self.config["access_token"]
    
    @backoff.on_exception(backoff.expo, Exception, max_tries=4, factor=3)
    def _request(self, method, **kwargs):
        response = requests.request(method, **kwargs)
        if response.status_code == 401:
            self.get_access()
        if response.status_code>404:
            response.raise_for_status()
        return response

    def update_tenant_config(self,access_token):

        # Read data from tenant_config.json
        json_f = open(self.config_path,"r")
        data = json.load(json_f)    
        
        # Update/Create access_token 
        data["apiCredentials"]["access_token"] = access_token

        # Write it on the tenant_config.json
        json_f = open(self.config_path,"w")
        json.dump(data,json_f)
        print("DEBUG -- new access_token written in tenant_config.json")

    def check_access(self,access_token):
        ''' Returns True if the token is valid, false if it's not '''
        # Dummy endpoit to check access
        url = 'https://api.optiply.com/v1/products?page[limit]=1&page[offset]=0'
        headers = {'Authorization': f'Bearer {access_token}'}
        response = self._request("GET",url=url,headers=headers)

        if response.status_code == 200:
            print("DEBUG -- access_token in tenant_config.json is valid!")
            return True 
        print("DEBUG -- access_token in tenant_config.json is NOT VALID!")
        return False
