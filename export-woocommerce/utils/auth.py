import requests
import datetime

class OptiplyAuthenticator:

    def __init__(self,credentials,dir_path) -> None:
        self.config = credentials
        self.config_path = dir_path
        self.last_refreshed = None

    def is_token_valid(self):

        if not self.config.get("access_token"):
            return False

        if self.last_refreshed: 
            date = self.last_refreshed

            if date + datetime.timedelta(minutes=55) > datetime.datetime.utcnow():
                return True
        else: 
            self.get_access()

    def get_access(self):

        url = "https://dashboard.optiply.nl/api/auth/oauth/token?grant_type=password"

        data = {
            "password":self.config.get("username"),
            "username":self.config.get("password")
        }
        
        client_id = self.config.get("client_id")
        client_secret = self.config.get("client_secret")

        resp = requests.post(url,data = data,auth=(client_id,client_secret))

        self.validate_and_update(resp)

    def validate_and_update(self,resp):


        if (500 <= resp.status_code < 600):
            msg = resp.text
            raise Exception(msg)
        elif 400 <= resp.status_code < 500:
            msg = resp.text
            raise Exception(msg)

        resp = resp.json()

        self.last_refreshed = datetime.datetime.utcnow()

        self.config["access_token"] = resp["access_token"]
        self.config["refresh_token"] = resp["refresh_token"]

        
    def update_token(self) -> None:

        url = "https://dashboard.optiply.nl/api/auth/oauth/token"

        params = {
            "grant_type" : "refresh_token",
            "refresh_token" : self.config["refresh_token"]
        }

        resp = requests.post(url,auth=(self.config["client_id"],self.config["client_secret"]),params=params)

        self.validate_and_update(resp)

    def access_token(self):

        if self.is_token_valid():
            return self.config["access_token"]

        self.update_token()
        return self.config["access_token"]

        
       

    





    

