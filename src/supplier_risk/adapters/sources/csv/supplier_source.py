"""Suppliers from a CSV file (data/suppliers.csv): the SupplierSource port."""

import csv
from pathlib import Path

from supplier_risk.domain.csv_signals import Row


class CsvSupplierSource:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def rows(self) -> list[Row]:
        with self.path.open() as f:
            return list(csv.DictReader(f))
