
"""Advisory lot identity and traceability; stock ledger remains authoritative.

Lot observations are non-posting snapshots and are NOT guaranteed genealogy.
Do not claim FEFO enforced or use observations alone to ship regulated goods.
"""
from datetime import datetime, date, timezone, timedelta
import re
from sqlalchemy import select, func, update, exists, and_, or_
from sqlalchemy.orm import Session
from .errors import DomainError
from .models import (Product, Warehouse, WarehouseBin, BinStock, InventoryLot,
                     LotBinObservation, InventoryLotEvent, utcnow)

CODE = re.compile(r'[A-Z0-9][A-Z0-9._:-]{0,79}\Z')

def normalize_code(value):
    code = (value or '').strip().upper()
    if not CODE.fullmatch(code):
        raise DomainError('Lot code must be 1-80 letters, numbers or ._:-')
    return code
