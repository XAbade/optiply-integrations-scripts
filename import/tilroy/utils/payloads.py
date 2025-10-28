import datetime
from utils.models import Product, ProductCompositions, Supplier, SupplierProduct, SellOrderWithLines, SellOrder, SellOrderLine, BuyOrder, BuyOrderLine, ReceiptLine
from utils.utils import clean_payload#, get_row_value, get_status, str_to_datetime
from utils.tools import nan_to_none

import pandas as pd
import datetime

def get_product_payload(row):
    product = {
        "remoteId": row.get('remoteId', None),
        "name": row.get('name', None),
        "skuCode": row.get('skuCode', None),
        "articleCode": row.get('articleCode', None),
        "price": row.get('price', None),
        "unlimitedStock": None if 'unlimitedStock' not in row else bool(row['unlimitedStock']),
        "stockLevel": row.get('stockLevel', None),
        "status": row.get('status', None),
        "eanCode": row.get('eanCode', None),
        "assembled": row.get('assembled', None),
        "createdAtRemote": None if pd.isna(row.get('created_at')) else row.get('created_at'),
        "notBeingBought": None if 'notBeingBought' not in row else bool(row['notBeingBought']),
        "stockMeasurementUnit" : row.get('stockMeasurementUnit', None),
        "maximumStock": nan_to_none (row.get('maximumStock')),
        "manualServiceLevel": row.get('manualServiceLevel', None),
        "resumingPurchase":None if pd.isna(row.get('resumingPurchase')) else (row.get('resumingPurchase')),
        "ignored" : row.get('ignored', None),
        "minimumStock": nan_to_none (row.get('minimumStock')),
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
        "remoteId": row.get('remoteId', None),
        "remoteDataSyncedToDate": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    #validating and cleaning the product payload
    product_compositions = ProductCompositions(**product_compositions)
    product_compositions_payload = clean_payload(product_compositions.dict())
    return product_compositions_payload


def get_supplier_payload(row):
    emails = []
    if row.get('emails'):
        emails.append(row.get('emails', None))

    supplier = {
        "name": row.get('name', None),
        "remoteId": row.get('remoteId', None),
        # "emails": row.get('emails', None),
        # "emails": emails if len(emails) else None,
        "minimumOrderValue": nan_to_none(row.get('minimumOrderValue')),
        "fixedCosts": nan_to_none(row.get('fixedCosts')),
        "userReplenishmentPeriod": nan_to_none(row.get('userReplenishmentPeriod', None)),
        "reactingToLostSales": nan_to_none(row.get('reactingToLostSales', None)),
        "lostSalesReaction" : nan_to_none(row.get('lostSalesReaction', None)),
        "deliveryTime": nan_to_none(row.get('deliveryTime', None)),
        "lostSalesMovReaction" : nan_to_none(row.get("lostSalesMovReaction",None)),
        "backorders" : row.get("backorders",None),
        "backorderThreshold" : row.get("backorderThreshold",None),
        "backordersReaction" : row.get("backordersReaction",None),
        "ignored" : row.get("ignored",None),
        "maxLoadCapacity" : row.get("maxLoadCapacity",None),
        "containerVolume" : row.get("containerVolume",None),
        "globalLocationNumber" : row.get("globalLocationNumber",None),
        "type" : row.get("type",None),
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
        "status": row.get('status', None),
        "eanCode": row.get('eanCode', None),
        "preferred": row.get('preferred', None),
        "price": row.get('price', None),
        "deliveryTime": nan_to_none(row.get('deliveryTime')),
        "productId": row.get('productId', None),
        "supplierId": row.get('supplierId', None),
        "lotSize": row.get('lotSize', None),
        "minimumPurchaseQuantity": row.get('minimumPurchaseQuantity', None),
        "availability": row.get('availability', None),
        "availabilityDate": None if pd.isna(row.get('availabilityDate')) else (row.get('availabilityDate')),
        "freeStock": nan_to_none(row.get('freeStock', None)),
        "resumingPurchase":None if pd.isna(row.get('resumingPurchase')) else (row.get('resumingPurchase')),
        "weight": nan_to_none( row.get('weight', None)),
        "volume": nan_to_none(row.get('volume', None)),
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
        "completed": row.get('completed', None),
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
        "remoteId": row.get('remoteId', None)
    }

    #validating and cleaning the product payload
    sell_order_line = SellOrderLine(**sell_order_line)
    sell_order_line_payload = clean_payload(sell_order_line.dict())
    return sell_order_line_payload


def get_buy_order_payload(row):
    buy_order = {
        "remoteId": row.get('remoteId', None),
        "supplierId": row.get('supplierId', None),
        "placed": row.get('placed', None),
        "totalValue": row.get('totalValue', None),
        "completed": nan_to_none(row.get('completed', None)),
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
