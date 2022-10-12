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

        return False
        
    def update_token(self) -> None:

        url = "https://dashboard.optiply.nl/api/auth/oauth/token"

        params = {
            "grant_type" : "refresh_token",
            "refresh_token" : self.config["refresh_token"]
        }

        resp = requests.post(url,auth=(self.config["client_id"],self.config["client_secret"]),params=params)

        self.response = resp.json()

        if (500 <= resp.status_code < 600):
            msg = resp.text
            raise Exception(msg)
        elif 400 <= resp.status_code < 500:
            msg = resp.text
            raise Exception(msg)

        self.last_refreshed = datetime.datetime.utcnow()

        self.config["access_token"] = self.response["access_token"]

    def access_token(self):

        if self.is_token_valid():
            return self.config["access_token"]

        self.update_token()
        return self.config["access_token"]

        
       

    





    

