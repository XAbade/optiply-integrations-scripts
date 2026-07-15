from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel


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
    status: Optional[str]
    assembled: Optional[bool]
    createdAtRemote: Optional[datetime]
    stockMeasurementUnit: Optional[str]
    notBeingBought: Optional[bool]

class ProductCompositions(BaseModel):
    composedProductId: str
    partProductId: str
    partQuantity: int
    remoteId: Optional[str]
    remoteDataSyncedToDate: datetime
    batchQuantity: Optional[int]

class Supplier(BaseModel):
    name: str
    remoteId: str
    emails: Optional[List[str]]
    deliveryTime: Optional[int]
    currency: Optional[str]
    remoteDataSyncedToDate: datetime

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
    costPrice: Optional[float]
    discountPrice: Optional[float]
    economicOrderQuantity: Optional[int]
    secondaryCurrencyPrice: Optional[float]
    remoteDataSyncedToDate: datetime

class SellOrder(BaseModel):
    totalValue: float
    remoteId: str
    placed: datetime
    completed: Optional[datetime]
    remoteDataSyncedToDate: datetime

class SellOrderLine(BaseModel):
    quantity: int
    subtotalValue: float
    productId: str
    placed: Optional[datetime]
    remoteId: str

class BuyOrder(BaseModel):
    remoteId: str
    supplierId: str
    placed: datetime
    totalValue: float
    remoteDataSyncedToDate: datetime
    completed: Optional[datetime]
    expectedDeliveryDate: Optional[datetime]

class BuyOrderLine(BaseModel):
    quantity: int
    subtotalValue: float
    buyOrderId: str
    productId: str
    remoteId: str
    remoteDataSyncedToDate: datetime
    expectedDeliveryDate: Optional[datetime]

class ReceiptLine(BaseModel):
    occurred: datetime
    quantity: int
    buyOrderLineId: str
    remoteId: str
    remoteDataSyncedToDate: datetime
