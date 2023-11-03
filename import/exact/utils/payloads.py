import datetime
from utils.models import Product, ProductCompositions, Supplier, SupplierProduct, SellOrder, SellOrderLine, BuyOrder, BuyOrderLine, ReceiptLine
from utils.utils import get_row_value, get_status, clean_payload, str_to_datetime
import math

def get_product_payload(row, map, multiple_warehouses, unit_factors, unit_filter, use_BOM_to_prodAssembled):
    purchase_unit = get_row_value(row, map, "Unit")
    if unit_filter and purchase_unit:
        unit_factor = unit_factors[row[purchase_unit]]
    else:
        unit_factor = 1
    
    status = get_status(row["IsMakeItem"], row["IsPurchaseItem"])
    single_stock = row["CurrentStock"] - row["PlannedStockOut"]
    multiple_stock = row["InStock"] - row["PlanningOut"]
    stock = (multiple_stock if multiple_warehouses else single_stock) * unit_factor
    stock = math.floor(stock)

    # Set maximum price to 9 numbers: 9999999.99
    price = get_row_value(row, map, "price")
    if price is not None:
        price = float(price)
        price = min(9999999.99, round(price, 2))

    # map assembled based on BillOfMaterials or IsMakeItem
    prod_assembled = None
    if not use_BOM_to_prodAssembled:
        prod_assembled = get_row_value(row, map, "assembled")

    product = {
        "remoteId": get_row_value(row, map, "remoteId"),
        "name": get_row_value(row, map, "name"),
        "skuCode": get_row_value(row, map, "skuCode"),
        "articleCode": get_row_value(row, map, "articleCode"),
        "price": get_row_value(row, map, "price"),
        "unlimitedStock": get_row_value(row, map, "unlimitedStock"),
        "stockLevel": stock,
        "status": status,
        "eanCode": get_row_value(row, map, "eanCode"),
        "assembled": prod_assembled,
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
    }

    #validating and cleaning the product payload
    product = Product(**product)
    product_payload = clean_payload(product.dict())
    return product_payload

def get_product_compositions_payload(row, map):
    part_quantity = get_row_value(row, map, "partQuantity")
    part_quantity = float(part_quantity)
    part_quantity = max(1, round(part_quantity))
    # if part_quantity > 1:
    #     part_quantity = part_quantity
    # else:
    #     part_quantity = 1

    product_compositions = {
        "composedProductId": get_row_value(row, map, "composedProductId"),
        "partProductId": get_row_value(row, map, "partProductId"),
        "partQuantity": part_quantity,
        "remoteId": get_row_value(row, map, "remoteId"),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
    }

    #validating and cleaning the product payload
    product_compositions = ProductCompositions(**product_compositions)
    product_compositions_payload = clean_payload(product_compositions.dict())
    return product_compositions_payload

def get_supplier_payload(row, map, map_supplier_mail, use_lead_time):
    emails = []
    if map_supplier_mail and get_row_value(row, map, "emails"):
        emails.append(get_row_value(row, map, "emails"))
        
    supplier = {
        "name": get_row_value(row, map, "name"),
        "remoteId": get_row_value(row, map, "remoteId"),
        "emails": emails if len(emails) else None,
        "deliveryTime": get_row_value(row, map, "deliveryTime")if use_lead_time else None,
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
    }

    #validating and cleaning the product payload
    supplier = Supplier(**supplier)
    supplier_payload = clean_payload(supplier.dict())
    return supplier_payload

def get_supplier_product_payload(row, map, useMOQ, useLOT, unit_factors, use_lead_time, unit_filter):

    purchase_unit = get_row_value(row, map, "PurchaseUnit")
    if unit_filter and purchase_unit:
        unit_factor = unit_factors[row[purchase_unit]]
    else:
        unit_factor = 1

    minimumPurchaseQuantity = None
    if useMOQ:
        minimumPurchaseQuantity = get_row_value(row, map, "MinimumQuantity")
        if minimumPurchaseQuantity is not None:
            minimumPurchaseQuantity = float(minimumPurchaseQuantity) * unit_factor
            # minimum MOQ=1, so if MOQ<0 we need to set it to 1
            minimumPurchaseQuantity = max(1, round(minimumPurchaseQuantity))
        else:
            minimumPurchaseQuantity = 1

    price = float(row["PurchasePrice"])
    price = round(price, 2)
    lotSize = None
    if useLOT:
        lotSize = int(get_row_value(row, map, "PurchaseUnitFactor")) * unit_factor        
        if lotSize > 0:
            lotSize = lotSize
            price = float(row["PurchasePrice"]) / lotSize
            #rounding the price to 2 decimals
            price = round(price, 2)
        else:
            lotSize = 1 
 
    

    deliveryTime = None
    if use_lead_time and get_row_value(row, map, "deliveryTime"):
        deliveryTime = int(get_row_value(row, map, "deliveryTime"))
        if deliveryTime != None:
            if deliveryTime > 0:
                deliveryTime = deliveryTime
            else: 
                deliveryTime = None

    supplier_product= {
        "name": get_row_value(row, map, "name"),
        "remoteId": get_row_value(row, map, "remoteId"),
        "skuCode": get_row_value(row, map, "skuCode"),
        "status": get_row_value(row, map, "status"),
        "eanCode": get_row_value(row, map, "eanCode"),
        "preferred": get_row_value(row, map, "preferred"),
        "price": price,
        "deliveryTime": deliveryTime,
        "status": "enabled",
        "productId": get_row_value(row, map, "productId"),
        "supplierId": get_row_value(row, map, "supplierId"),
        "lotSize": lotSize,
        "minimumPurchaseQuantity": minimumPurchaseQuantity,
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
    if not get_row_value(row, map, "totalValue"):
        total_value = 0
    else:
        total_value = get_row_value(row, map, "totalValue")
    sell_order = {
        "totalValue": total_value,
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
        "sellOrderId":get_row_value(row, map, "sellOrderId"),
        "productId":get_row_value(row, map, "productId"),
        "remoteId": get_row_value(row, map, "remoteId"),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
    }

    if get_row_value(row, map, "subtotalValue"):
        sell_order_line["subtotalValue"] = abs(float(get_row_value(row, map, "subtotalValue")))

    #validating and cleaning the product payload
    sell_order_line = SellOrderLine(**sell_order_line)
    sell_order_line_payload = clean_payload(sell_order_line.dict())
    return sell_order_line_payload

def get_buy_order_payload(row, map):
    completed = datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ") if (get_row_value(row, map, "OrderStatus") in [30, 40] or get_row_value(row, map, "ReceiptStatus") in [30, 40] )else None

    buy_order = {
        "remoteId": get_row_value(row, map, "remoteId"),
        "supplierId": get_row_value(row, map, "supplierId"),
        "placed": get_row_value(row, map, "placed"),
        "totalValue": get_row_value(row, map, "totalValue"),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
        "completed": completed
    }

    #validating and cleaning the product payload
    buy_order = BuyOrder(**buy_order)
    buy_order_payload = clean_payload(buy_order.dict())
    return buy_order_payload

def get_buy_order_line_payload(row, map, useLOT):

    # quantity = float(get_row_value(row, map, "quantity"))
    # if get_row_value(row, map, "lotsize") and useLOT:
    #     quantity = quantity/float(get_row_value(row, map, "lotsize"))
    # quantity = math.ceil(quantity)

    quantity = math.ceil(float(get_row_value(row, map, "quantity")))

    buy_order_line = {
        "optiplyWebshopProductArticleCode": get_row_value(row, map, "optiplyWebshopProductArticleCode"),
        "quantity": quantity,
        "subtotalValue": get_row_value(row, map, "subtotalValue"),
        "buyOrderId":get_row_value(row, map, "buyOrderId"),
        "productId":get_row_value(row, map, "productId"),
        "remoteId": get_row_value(row, map, "remoteId"),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
    }

    #validating and cleaning the product payload
    buy_order_line = BuyOrderLine(**buy_order_line)
    buy_order_line_payload = clean_payload(buy_order_line.dict())
    return buy_order_line_payload

def get_receipt_line_payload(row, map, useLOT):
    occurred = get_row_value(row, map, "occurred")
    quantity = get_row_value(row, map, "quantity")
    
    # if get_row_value(row, map, "lotsize") and useLOT:
    #     quantity = int(quantity) * int(get_row_value(row, map, "lotsize"))
    
    if quantity == None:
        quantity = 0
    
    quantity = int(float(quantity))

    receipt_line = {
        "occurred": datetime.datetime.utcnow().strftime(occurred),
        "quantity": quantity,
        "buyOrderLineId":get_row_value(row, map, "buyOrderLineId"),
        "remoteId": get_row_value(row, map, "remoteId"),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
    }

    #validating and cleaning the product payload
    receipt_line = ReceiptLine(**receipt_line)
    receipt_line_payload = clean_payload(receipt_line.dict())
    return receipt_line_payload
