import datetime
from utils.models import Product, ProductCompositions, Supplier, SupplierProduct, SellOrder, SellOrderLine, BuyOrder, BuyOrderLine, ReceiptLine
from utils.utils import get_row_value, get_status, clean_payload, str_to_datetime, clean_nan, nan_to_none
import math

def get_product_payload(row, map, use_BOM_to_prodAssembled):
    # map assembled based on BillOfMaterials or IsMakeItem
    prod_assembled = None
    if not use_BOM_to_prodAssembled:
        prod_assembled = get_row_value(row, map, "assembled")

    product = {
        "remoteId": get_row_value(row, map, "remoteId"),
        "name": get_row_value(row, map, "name"),
        "skuCode": clean_nan(get_row_value(row, map, "skuCode")),
        "articleCode": clean_nan(get_row_value(row, map, "articleCode")),
        "price": get_row_value(row, map, "price"),
        "unlimitedStock": get_row_value(row, map, "unlimitedStock"),
        "stockLevel": get_row_value(row, map, "stockLevel"),
        "status": get_row_value(row, map, "status"),
        "eanCode": nan_to_none(get_row_value(row, map, "eanCode")),
        "assembled": prod_assembled,
        "stockMeasurementUnit": clean_nan(get_row_value(row, map, "unit")),
        "notBeingBought": nan_to_none(get_row_value(row, map, "notBeingBought")),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "createdAtRemote": get_row_value(row, map, "createdAtRemote"),
    }

    #validating and cleaning the product payload
    product = Product(**product)
    product_payload = clean_payload(product.dict())
    return product_payload

def get_product_compositions_payload(row, map):
    part_quantity = get_row_value(row, map, "partQuantity")
    part_quantity = float(part_quantity)
    part_quantity = max(1, round(part_quantity))

    product_compositions = {
        "composedProductId": get_row_value(row, map, "composedProductId"),
        "partProductId": get_row_value(row, map, "partProductId"),
        "partQuantity": part_quantity,
        "remoteId": get_row_value(row, map, "remoteId"),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "batchQuantity": get_row_value(row, map, "batchQuantity"),
    }

    #validating and cleaning the product payload
    product_compositions = ProductCompositions(**product_compositions)
    product_compositions_payload = clean_payload(product_compositions.dict())
    return product_compositions_payload

def get_supplier_payload(row, map, map_supplier_mail, sync_leadTime_suppliers):
    emails = []
    if map_supplier_mail and get_row_value(row, map, "emails"):
        # Get the raw string first
        raw_emails_str = get_row_value(row, map, "emails")
        # Split the string and strip whitespace to create the list
        emails = [email.strip() for email in raw_emails_str.split(',')]

    deliveryTime = None
    if sync_leadTime_suppliers and get_row_value(row, map, "deliveryTime"):
        deliveryTime = get_row_value(row, map, "deliveryTime")
        deliveryTime = int(float(deliveryTime))
        if deliveryTime != None:
            if deliveryTime > 365:
                deliveryTime = 365
            elif deliveryTime > 0:
                deliveryTime = deliveryTime
            else: 
                deliveryTime = None

    # get currency and check if is one of the available currencies in the system. If not set None
    currency = get_row_value(row, map, "currency")
    if currency not in ["XXX", "GBP", "EUR", "INR", "USD", "SEK", "CNY", "CAD", "JPY", "CHF", "PLN"]:
        currency = None

    supplier = {
        "name": get_row_value(row, map, "name"),
        "remoteId": get_row_value(row, map, "remoteId"),
        "emails": emails if len(emails) else None,
        "deliveryTime": deliveryTime,
        "currency": currency,
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    #validating and cleaning the product payload
    supplier = Supplier(**supplier)
    supplier_payload = clean_payload(supplier.dict())
    return supplier_payload

def get_supplier_product_payload(row, map, useMOQ, useLOT, sync_leadTime_supProducts):
    minimumPurchaseQuantity = None
    if useMOQ:
        minimumPurchaseQuantity = get_row_value(row, map, "MinimumQuantity")
        if minimumPurchaseQuantity is not None:
            minimumPurchaseQuantity = float(minimumPurchaseQuantity)
            # minimum MOQ=1, so if MOQ<0 we need to set it to 1
            minimumPurchaseQuantity = max(1, round(minimumPurchaseQuantity))
        else:
            minimumPurchaseQuantity = 1

    price = float(row["FinalPrice"])
    price = round(price, 2)

    lotSize = None
    if useLOT:
        lotSize = get_row_value(row, map, "lotSize")
        lotSize = int(float(lotSize))
        if lotSize > 0:
            lotSize = lotSize
        else:
            lotSize = 1
 
    deliveryTime = None
    if sync_leadTime_supProducts and get_row_value(row, map, "deliveryTime"):
        deliveryTime = get_row_value(row, map, "deliveryTime")
        deliveryTime = int(float(deliveryTime))
        if deliveryTime != None:
            if deliveryTime > 365:
                deliveryTime = 365
            elif deliveryTime > 0:
                deliveryTime = deliveryTime
            else: 
                deliveryTime = None

    supplier_product= {
        "name": get_row_value(row, map, "name"),
        "remoteId": get_row_value(row, map, "remoteId"),
        "skuCode": clean_nan(get_row_value(row, map, "skuCode")),
        "status": get_row_value(row, map, "status"),
        "eanCode": clean_nan(get_row_value(row, map, "eanCode")),
        "preferred": get_row_value(row, map, "preferred"),
        "price": nan_to_none(price),
        "deliveryTime": deliveryTime,
        "productId": get_row_value(row, map, "productId"),
        "supplierId": get_row_value(row, map, "supplierId"),
        "lotSize": lotSize,
        "minimumPurchaseQuantity": minimumPurchaseQuantity,
        "costPrice": get_row_value(row, map, "costPrice"),
        "discountPrice": get_row_value(row, map, "discountPrice"),
        "secondaryCurrencyPrice": nan_to_none(get_row_value(row, map, "secondPrice")),
        "economicOrderQuantity": get_row_value(row, map, "economicOrderQuantity"),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    #validating and cleaning the product payload
    supplier_product = SupplierProduct(**supplier_product)
    supplier_product_payload = clean_payload(supplier_product.dict())
    return supplier_product_payload

def get_sell_order_payload(row, map):
    if not get_row_value(row, map, "totalValue"):
        total_value = 0
    else:
        total_value = get_row_value(row, map, "totalValue")
    sell_order = {
        "totalValue": total_value,
        "remoteId": get_row_value(row, map, "remoteId"),
        "placed": get_row_value(row, map, "placed"),
        "completed": get_row_value(row, map, "completed"),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    #validating and cleaning the product payload
    sell_order = SellOrder(**sell_order)
    sell_order_payload = clean_payload(sell_order.dict())
    return sell_order_payload

def get_sell_order_line_payload(row, map):
    subtotalValue = 0
    if get_row_value(row, map, "subtotalValue"):
        subtotalValue = abs(float(get_row_value(row, map, "subtotalValue")))

    sell_order_line = {
        "quantity": get_row_value(row, map, "quantity"),
        "sellOrderId":get_row_value(row, map, "sellOrderId"),
        "productId":get_row_value(row, map, "productId"),
        "subtotalValue": subtotalValue,
        "placed": nan_to_none(get_row_value(row, map, "placed")),
        "remoteId": get_row_value(row, map, "remoteId")
    }

    #validating and cleaning the product payload
    sell_order_line = SellOrderLine(**sell_order_line)
    sell_order_line_payload = clean_payload(sell_order_line.dict())
    return sell_order_line_payload

def get_buy_order_payload(row, map):
    # AssemblyOrders don't have a ReceiptStatus, so i force it to 9999 and i know from there that it is an AssemblyOrder
    receipt_status = get_row_value(row, map, "ReceiptStatus")
    if receipt_status == 9999:
        completed = get_row_value(row, map, "completed") if (
                        get_row_value(row, map, "BO_status_optiply") == "completed"
                    ) else None

    else:
        completed = datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ") if (
                        get_row_value(row, map, "BO_status_optiply") == "completed"
                    ) else None

    buy_order = {
        "remoteId": get_row_value(row, map, "remoteId"),
        "supplierId": get_row_value(row, map, "supplierId"),
        "placed": get_row_value(row, map, "placed"),
        "totalValue": get_row_value(row, map, "totalValue"),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expectedDeliveryDate": get_row_value(row, map, "ReceiptDate"),
        "completed": completed
    }

    #validating and cleaning the product payload
    buy_order = BuyOrder(**buy_order)
    buy_order_payload = clean_payload(buy_order.dict())
    return buy_order_payload

def get_buy_order_line_payload(row, map):
    quantity = math.floor(float(get_row_value(row, map, "quantity")))

    buy_order_line = {
        "quantity": quantity,
        "subtotalValue": get_row_value(row, map, "subtotalValue"),
        "buyOrderId":get_row_value(row, map, "buyOrderId"),
        "productId":get_row_value(row, map, "productId"),
        "remoteId": get_row_value(row, map, "remoteId"),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expectedDeliveryDate": get_row_value(row, map, "ReceiptDate")
    }

    #validating and cleaning the product payload
    buy_order_line = BuyOrderLine(**buy_order_line)
    buy_order_line_payload = clean_payload(buy_order_line.dict())
    return buy_order_line_payload

def get_receipt_line_payload(row, map):
    occurred = get_row_value(row, map, "occurred")
    quantity = math.floor(float(get_row_value(row, map, "quantity")))

    receipt_line = {
        "occurred": datetime.datetime.utcnow().strftime(occurred),
        "quantity": quantity,
        "buyOrderLineId":get_row_value(row, map, "buyOrderLineId"),
        "remoteId": get_row_value(row, map, "remoteId"),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    #validating and cleaning the product payload
    receipt_line = ReceiptLine(**receipt_line)
    receipt_line_payload = clean_payload(receipt_line.dict())
    return receipt_line_payload
