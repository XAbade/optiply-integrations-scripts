from datetime import datetime
from locale import currency
from typing import List, Optional
from typing_extensions import Literal
from pydantic import BaseModel, Field, validator, constr


class Product(BaseModel):
    name: str
    unlimitedStock: bool
    stockLevel: int
    skuCode: Optional[str]
    eanCode: Optional[str]
    articleCode: Optional[str]
    price: Optional[float]
    remoteId: str
    remoteDataSyncedToDate: datetime
    currentStock: Optional[int]
    status: Optional[str]
    assembled: Optional[bool]

class Supplier(BaseModel):
    name: str
    remoteId: str
    emails: Optional[List[str]]
    deliveryTime: Optional[int]