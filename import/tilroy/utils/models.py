from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel


class Product(BaseModel):
    name: str
    unlimitedStock: bool
    stockLevel: int
    skuCode: Optional[str]
    eanCode: Optional[str]
    articleCode: Optional[str]
    price: Optional[float] # Round to 2 decimal places
    remoteId: Optional[str]
    remoteDataSyncedToDate: Optional[datetime]
    status: Optional[str] # enabled or disabled
    assembled: Optional[bool]
    createdAtRemote: Optional[datetime]
    notBeingBought: Optional[bool]
    minimumStock: Optional[int]
    stockMeasurementUnit: Optional[str]
    maximumStock: Optional[int]
    manualServiceLevel: Optional[float]
    resumingPurchase: Optional[datetime]
    ignored: Optional[bool]
    #notBeingBought: Optional[bool]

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
    minimumOrderValue: Optional[float]
    fixedCosts: Optional[float]
    userReplenishmentPeriod: Optional[int]
    reactingToLostSales: Optional[bool]
    deliveryTime: Optional[int]
    lostSalesMovReaction: Optional[int]
    lostSalesReaction: Optional[int]
    backorders: Optional[bool]
    backorderThreshold: Optional[int]
    backordersReaction: Optional[int]
    ignored: Optional[bool]
    maxLoadCapacity: Optional[float]
    containerVolume: Optional[float]
    globalLocationNumber: Optional[str]
    type: Optional[str]
    remoteDataSyncedToDate: Optional[datetime]

class SupplierProduct(BaseModel):
    name: str
    remoteId: str
    price: Optional[float] # Round to 2 decimal places
    skuCode: Optional[str]
    status: Optional[str] # enabled or disabled
    eanCode: Optional[str]
    lotSize: Optional[int]
    minimumPurchaseQuantity: Optional[int]
    deliveryTime: Optional[int]
    productId: str
    supplierId: str
    availability: Optional[bool]
    remoteDataSyncedToDate: Optional[datetime]
    freeStock: Optional[int]
    preferred: Optional[bool]
    weight: Optional[float] # in grams. Round to 2 decimal places
    volume: Optional[float] # in cubic centimeters. Round to 2 decimal places

class SellOrderWithLines(BaseModel):
    totalValue: float # Round to 2 decimal places
    remoteId: Optional[str]
    placed: datetime
    orderLines: list
    completed: Optional[datetime]
    remoteDataSyncedToDate: Optional[datetime]

class SellOrder(BaseModel):
    totalValue: float # Round to 2 decimal places
    remoteId: Optional[str]
    placed: datetime
    completed: Optional[datetime]
    remoteDataSyncedToDate: Optional[datetime]

class SellOrderLine(BaseModel):
    quantity: int
    subtotalValue: float # Round to 2 decimal places
    productId: str
    remoteId: Optional[str]

class BuyOrder(BaseModel):
    remoteId: str
    supplierId: str
    placed: datetime
    totalValue: float # Round to 2 decimal places
    remoteDataSyncedToDate: Optional[datetime]
    completed: Optional[datetime]

class BuyOrderLine(BaseModel):
    quantity: int
    subtotalValue: float # Round to 2 decimal places
    buyOrderId: int
    productId: int
    remoteId: Optional[str]
    remoteDataSyncedToDate: Optional[datetime]

class ReceiptLine(BaseModel):
    occurred: datetime
    quantity: int
    buyOrderLineId: str
    remoteId: Optional[str]
    remoteDataSyncedToDate: Optional[datetime]
