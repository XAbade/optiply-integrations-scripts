from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel


class Product(BaseModel):
    name: Optional[str]
    unlimitedStock: bool
    stockLevel: int
    skuCode: Optional[str]
    eanCode: Optional[str]
    articleCode: Optional[str]
    price: Optional[float]
    remoteId: Optional[str]
    remoteDataSyncedToDate: Optional[datetime]
    status: Optional[str]
    assembled: Optional[bool]

class ProductCompositions(BaseModel):
    composedProductId: str
    partProductId: str
    partQuantity: int
    remoteId: Optional[str]
    remoteDataSyncedToDate: datetime

class Supplier(BaseModel):
    name: str
    remoteId: str
    emails: Optional[List[str]]
    deliveryTime: Optional[int]
    remoteDataSyncedToDate: datetime

class SupplierProduct(BaseModel):
    name: Optional[str]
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
    remoteDataSyncedToDate: Optional[datetime]

class SellOrderWithLines(BaseModel):
    totalValue: float
    remoteId: Optional[str]
    placed: datetime
    orderLines: list
    completed: Optional[datetime]
    remoteDataSyncedToDate: Optional[datetime]

class SellOrder(BaseModel):
    totalValue: float
    remoteId: Optional[str]
    placed: datetime
    completed: Optional[datetime]
    remoteDataSyncedToDate: Optional[datetime]

class SellOrderLine(BaseModel):
    quantity: int
    subtotalValue: float
    productId: str
    remoteId: Optional[str]

class BuyOrder(BaseModel):
    remoteId: str
    supplierId: str
    placed: datetime
    totalValue: float
    remoteDataSyncedToDate: Optional[datetime]
    completed: Optional[datetime]

class BuyOrderLine(BaseModel):
    quantity: int
    subtotalValue: float
    buyOrderId: str
    productId: str
    remoteId: Optional[str]
    remoteDataSyncedToDate: Optional[datetime]

class ReceiptLine(BaseModel):
    occurred: datetime
    quantity: int
    buyOrderLineId: str
    remoteId: Optional[str]
    remoteDataSyncedToDate: Optional[datetime]
