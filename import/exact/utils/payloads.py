import datetime
from utils.models import Product, Supplier, SupplierProduct, SellOrder, SellOrderLine
from utils.utils import get_row_value, get_status, clean_payload, str_to_datetime

def get_product_payload(row, map):
    status = get_status(row["IsMakeItem"], row["IsPurchaseItem"])
    product = {
        "remoteId": get_row_value(row, map, "remoteId"),
        "name": get_row_value(row, map, "name"),
        "skuCode": get_row_value(row, map, "skuCode"),
        "articleCode": get_row_value(row, map, "articleCode"),
        "price": get_row_value(row, map, "price"),
        "unlimitedStock": get_row_value(row, map, "unlimitedStock"),
        "currentStock": 0,
        "stockLevel": 0,
        "status": status,
        "eanCode": get_row_value(row, map, "eanCode"),
        "assembled": get_row_value(row, map, "assembled"),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
    }

    #validating and cleaning the product payload
    product = Product(**product)
    product_payload = clean_payload(product.dict())
    return product_payload

def get_supplier_payload(row, map):
    supplier = {
        "name": get_row_value(row, map, "name"),
        "remoteId": get_row_value(row, map, "remoteId"),
        "emails": get_row_value(row, map, "emails"),
        "deliveryTime": get_row_value(row, map, "deliveryTime"),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
    }

    #validating and cleaning the product payload
    supplier = Supplier(**supplier)
    supplier_payload = clean_payload(supplier.dict())
    return supplier_payload

def get_supplier_product_payload(row, map):

    price = float(row["PurchasePrice"]) / float(row["PurchaseUnitFactor"])
    deliveryTime = int(get_row_value(row, map, "deliveryTime"))
    supplier_product= {
        "name": get_row_value(row, map, "name"),
        "remoteId": get_row_value(row, map, "remoteId"),
        "skuCode": get_row_value(row, map, "skuCode"),
        "status": get_row_value(row, map, "status"),
        "eanCode": get_row_value(row, map, "eanCode"),
        "price": price,
        "deliveryTime": 1 if deliveryTime <= 0 else deliveryTime,
        "status": "enabled",
        "productId": get_row_value(row, map, "productId"),
        "supplierId": get_row_value(row, map, "supplierId"),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
    }
    #validating and cleaning the product payload
    supplier_product = SupplierProduct(**supplier_product)
    supplier_product_payload = clean_payload(supplier_product.dict())
    return supplier_product_payload

def get_sell_order_payload(row, map):

    placed = get_row_value(row, map, "placed")
    completed = get_row_value(row, map, "completed")
    sell_order = {
        "totalValue": get_row_value(row, map, "totalValue"),
        "remoteId": get_row_value(row, map, "remoteId"),
        "placed": str_to_datetime(placed),
        "completed": str_to_datetime(completed),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
    }

    #validating and cleaning the product payload
    sell_order = SellOrder(**sell_order)
    sell_order_payload = clean_payload(sell_order.dict())
    return sell_order_payload

def get_sell_order_line_payload(row, map):
    sell_order_line = {
        "optiplyWebshopProductArticleCode": get_row_value(row, map, "optiplyWebshopProductArticleCode"),
        "quantity": get_row_value(row, map, "quantity"),
        "subtotalValue": get_row_value(row, map, "subtotalValue"),
        "sellOrderId":get_row_value(row, map, "sellOrderId"),
        "productId":get_row_value(row, map, "productId"),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
    }

    #validating and cleaning the product payload
    sell_order_line = SellOrderLine(**sell_order_line)
    sell_order_line_payload = clean_payload(sell_order_line.dict())
    return sell_order_line_payload
