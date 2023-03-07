from datetime import datetime
from locale import currency
from typing import List, Optional
from typing_extensions import Literal
from pydantic import BaseModel, Field, validator, constr


class Product(BaseModel):
    name: str
    unlimitedStock: bool = False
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

class SupplierProduct(BaseModel):
    name: str
    remoteId: str
    price: Optional[float]
    skuCode: Optional[str]
    status: Optional[str]
    eanCode: Optional[str]
    lotSize: Optional[int]
    minimumPurchaseQuantity: Optional[int]
    deliveryTime: Optional[int]
    productId: str
    supplierId: str

class SellOrder(BaseModel):
    totalValue: str
    remoteId: str
    placed: datetime
    completed: Optional[datetime]

class SellOrderLine(BaseModel):
    optiplyWebshopProductArticleCode: Optional[str]
    quantity: int
    subtotalValue: float
    sellOrderId: str
    productId: str

class BuyOrder(BaseModel):
    remoteId: str
    supplierId: str
    placed: datetime
    totalValue: float

class BuyOrderLine(BaseModel):
    optiplyWebshopProductArticleCode: Optional[str]
    quantity: int
    subtotalValue: float
    buyOrderId: str
    productId: str
    remoteId: str