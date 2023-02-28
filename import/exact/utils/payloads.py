import datetime
from utils.models import Product, Supplier
from utils.utils import get_row_value, get_status, clean_payload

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