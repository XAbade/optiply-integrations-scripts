import datetime
from collections.abc import Iterable
from utils.models import Product, ProductCompositions, Supplier, SupplierProduct, SellOrderWithLines, SellOrder, SellOrderLine, Promotion, PromotionProduct, BuyOrder, BuyOrderLine, ReceiptLine
from utils.utils import clean_payload#, get_row_value, get_status, str_to_datetime
from utils.tools import nan_to_none

import pandas as pd


def normalize_supplier_emails(value):
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None

    values = []
    if isinstance(value, str):
        values = value.split(",")
    elif isinstance(value, Iterable):
        for item in value:
            if item is None or (isinstance(item, float) and pd.isna(item)):
                continue
            if isinstance(item, str):
                values.extend(item.split(","))
            else:
                values.append(item)
    else:
        values = [value]

    emails = [str(item).strip() for item in values if str(item).strip()]
    return emails or None


def get_product_payload(row):
    # if optiply_id doesn't exist set action="POST"
    action = "POST" if row.get('optiply_id') is None else "PATCH"

    # Conditional logic for unlimitedStock
    if action == "POST" and 'unlimitedStock' not in row:
        unlimited_stock = False
    else:
        unlimited_stock = None if 'unlimitedStock' not in row else bool(row['unlimitedStock'])#bool(row['unlimitedStock']) if 'unlimitedStock' in row else None

    product = {
        "remoteId": row.get('remoteId', None),
        "name": row.get('name', None),
        "skuCode": row.get('skuCode', None),
        "articleCode": row.get('articleCode', None),
        "price": nan_to_none(row.get('price', None)),
        "unlimitedStock": unlimited_stock,#None if 'unlimitedStock' not in row else bool(row['unlimitedStock']),
        "stockLevel": row.get('stockLevel', None),
        "status": row.get('status', None),
        "eanCode": row.get('eanCode', None),
        "assembled": row.get('assembled', None),
        "createdAtRemote": None if pd.isna(row.get('created_at')) else row.get('created_at'),
        "notBeingBought": None if 'notBeingBought' not in row else bool(row['notBeingBought']),
        "minimumStock": row.get('minimumStock', None),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    #validating and cleaning the product payload
    product = Product(**product)
    product_payload = clean_payload(product.dict())
    return product_payload


def get_product_compositions_payload(row):
    product_compositions = {
        "composedProductId": row.get('composedProductId', None),
        "partProductId": row.get('partProductId', None),
        "partQuantity": row.get('partQuantity', None),
        "batchQuantity": nan_to_none(row.get('batchQuantity', None)),
        "remoteId": row.get('remoteId', None),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    #validating and cleaning the product payload
    product_compositions = ProductCompositions(**product_compositions)
    product_compositions_payload = clean_payload(product_compositions.dict())
    return product_compositions_payload


def get_supplier_payload(row):
    supplier = {
        "name": row.get('name', None),
        "remoteId": row.get('remoteId', None),
        "emails": normalize_supplier_emails(row.get('emails', None)),
        "ignored": row.get('ignored', None),
        "deliveryTime": nan_to_none(row.get('deliveryTime', None)),
        "fixedCosts": nan_to_none(row.get('fixedCosts', None)),
        "currency": row.get('currency', None),
        "userReplenishmentPeriod": nan_to_none(row.get('userReplenishmentPeriod', None)),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    #validating and cleaning the product payload
    supplier = Supplier(**supplier)
    supplier_payload = clean_payload(supplier.dict())
    return supplier_payload


def get_supplier_product_payload(row):
    supplier_product= {
        "name": row.get('name', None),
        "remoteId": row.get('remoteId', None),
        "skuCode": row.get('skuCode', None),
        "articleCode": nan_to_none(row.get('articleCode', None)),
        "status": row.get('status', None),
        "eanCode": row.get('eanCode', None),
        "preferred": row.get('preferred', None),
        "price": nan_to_none(row.get('price', None)),
        "costPrice": nan_to_none(row.get('costPrice', None)),
        "discountPrice": nan_to_none(row.get('discountPrice', None)),
        "secondaryCurrencyPrice": nan_to_none(row.get('secondaryCurrencyPrice', row.get('secondPrice', None))),
        "deliveryTime": nan_to_none(row.get('deliveryTime', None)),
        "productId": row.get('productId', None),
        "supplierId": row.get('supplierId', None),
        "lotSize": nan_to_none(row.get('lotSize', None)),
        "minimumPurchaseQuantity": nan_to_none(row.get('minimumPurchaseQuantity', None)),
        "economicOrderQuantity": nan_to_none(row.get('economicOrderQuantity', None)),
        "weight": nan_to_none(row.get('weight', None)),
        "volume": nan_to_none(row.get('volume', None)),
        "freeStock": nan_to_none(row.get('freeStock', None)),
        "availabilityDate": nan_to_none(row.get('availabilityDate', None)),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    #validating and cleaning the product payload
    supplier_product = SupplierProduct(**supplier_product)
    supplier_product_payload = clean_payload(supplier_product.dict())
    return supplier_product_payload


def get_sell_order_withlines_payload(row):
    sell_order_withlines = {
        "totalValue": row.get('totalValue', None),
        "remoteId": row.get('remoteId', None),
        "placed": row.get('placed', None),
        "orderLines": row.get('lines', None),
        "completed": nan_to_none(row.get('completed', None)),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    #validating and cleaning the product payload
    sell_order_withlines = SellOrderWithLines(**sell_order_withlines)
    sell_order_withlines_payload = clean_payload(sell_order_withlines.dict())
    return sell_order_withlines_payload


def get_sell_order_payload(row):
    sell_order = {
        "totalValue": row.get('totalValue', None),
        "remoteId": row.get('remoteId', None),
        "placed": row.get('placed', None),
        "completed": nan_to_none(row.get('completed', None)),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    #validating and cleaning the product payload
    sell_order = SellOrder(**sell_order)
    sell_order_payload = clean_payload(sell_order.dict())
    return sell_order_payload


def get_sell_order_line_payload(row):
    sell_order_line = {
        "quantity": row.get('quantity', None),
        "sellOrderId":row.get('sellOrderId', None),
        "productId":row.get('productId', None),
        "subtotalValue": row.get('subtotalValue', None),
        "placed": nan_to_none(row.get('placed', None)),
        "remoteId": row.get('remoteId', None)
    }

    #validating and cleaning the product payload
    sell_order_line = SellOrderLine(**sell_order_line)
    sell_order_line_payload = clean_payload(sell_order_line.dict())
    return sell_order_line_payload


def get_promotion_payload(row):
    promotion = {
        "name": row.get('name', None),
        "startDate": nan_to_none(row.get('startDate', None)),
        "endDate": nan_to_none(row.get('endDate', None)),
        "upliftType": row.get('upliftType', None),
        "upliftIncrease": nan_to_none(row.get('upliftIncrease', None)),
        "enabled": row.get('enabled', None),
        "entireShop": row.get('entireShop', None),
        "remoteId": row.get('remoteId', None),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    promotion = Promotion(**promotion)
    return clean_payload(promotion.dict())


def get_promotion_product_payload(row):
    promotion_product = {
        "promotionId": row.get('promotionId', None),
        "productId": row.get('productId', None),
        "specificUpliftType": row.get('specificUpliftType', None),
        "specificUpliftIncrease": nan_to_none(row.get('specificUpliftIncrease', None)),
        "remoteId": row.get('remoteId', None),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    promotion_product = PromotionProduct(**promotion_product)
    return clean_payload(promotion_product.dict())


def get_buy_order_payload(row):
    buy_order = {
        "remoteId": row.get('remoteId', None),
        "supplierId": row.get('supplierId', None),
        "placed": row.get('placed', None),
        "totalValue": row.get('totalValue', None),
        "completed": nan_to_none(row.get('completed', None)),
        "expectedDeliveryDate": nan_to_none(row.get('expectedDeliveryDate', None)),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    #validating and cleaning the product payload
    buy_order = BuyOrder(**buy_order)
    buy_order_payload = clean_payload(buy_order.dict())
    return buy_order_payload


def get_buy_order_line_payload(row):
    buy_order_line = {
        "productId": row.get('productId', None),
        #"productsId": int(float(row['productId'])),
        "quantity": row.get('quantity', None),
        "subtotalValue": row.get('subtotalValue', None),
        "buyOrderId": row.get('buyOrderId', None),
        #"buyOrderId": int(float(row['buyOrderId'])),
        "expectedDeliveryDate": nan_to_none(row.get('expectedDeliveryDate', None)),
        "remoteId": row.get('remoteId', None),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    #validating and cleaning the product payload
    buy_order_line = BuyOrderLine(**buy_order_line)
    buy_order_line_payload = clean_payload(buy_order_line.dict())
    return buy_order_line_payload


def get_receipt_line_payload(row):
    receipt_line = {
        "occurred": row.get('occurred', None),
        "quantity": row.get('quantity', None),
        "buyOrderLineId":row.get('buyOrderLineId', None),
        "remoteId": row.get('remoteId', None),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    #validating and cleaning the product payload
    receipt_line = ReceiptLine(**receipt_line)
    receipt_line_payload = clean_payload(receipt_line.dict())
    return receipt_line_payload
