"""Master data through the repository: the SupplierSource the agents' tools and live runs read."""

from collections.abc import Callable, Sequence

from supplier_risk.application.ports import UnitOfWork
from supplier_risk.domain.master import SupplierOrder


class StoredSuppliers:
    """SupplierSource over the store: each call reads the current master data in its own unit of work."""

    def __init__(self, new_uow: Callable[[], UnitOfWork]) -> None:
        self._new_uow = new_uow

    def orders(self) -> list[SupplierOrder]:
        with self._new_uow() as uow:
            return uow.repo.orders()


def import_orders(uow: UnitOfWork, orders: Sequence[SupplierOrder]) -> int:
    """Insert or update suppliers and their purchase orders (e.g. from suppliers.csv)."""
    with uow:
        written = uow.repo.upsert_orders(orders)
        uow.commit()
    return written
