"""Domain service: moving items between storages.

Rule: a transfer is only possible from the item's current storage,
the item must not be currently issued or lost, and after the transfer
the item physically lives in the destination storage.
"""
from sqlalchemy import func
from sqlalchemy.orm import Session
from app.crud.item_crud import item_crud
from app.crud.storage_crud import storage_crud
from app.crud.transfer_crud import transfer_crud
from app.models import Item, Transfer
from app.schemas.transfer_schema import TransferBatchCreate, TransferCreate
from app.services.exceptions import BusinessRuleError


# One batch should stay a deliberate action, not an accidental 10k rows.
MAX_BATCH_ITEMS = 100


def create_transfer(db: Session, data: TransferCreate) -> Transfer:
    item = item_crud.get(db, data.item_id)
    if not item:
        raise BusinessRuleError("Item not found")

    if data.from_storage_id == data.to_storage_id:
        raise BusinessRuleError("Source and destination storages must differ")

    if storage_crud.get(db, data.from_storage_id) is None:
        raise BusinessRuleError("Source storage not found")
    if storage_crud.get(db, data.to_storage_id) is None:
        raise BusinessRuleError("Destination storage not found")

    if item.status == "issued":
        raise BusinessRuleError("Item is currently issued to a person and cannot be transferred")
    if item.status == "lost":
        raise BusinessRuleError("Item is lost and cannot be transferred")

    if item.storage_id != data.from_storage_id:
        raise BusinessRuleError(
            f"Item is not in the source storage "
            f"(actual storage id: {item.storage_id})"
        )

    transfer = transfer_crud.create(db, obj_in=data)

    item.storage_id = data.to_storage_id
    db.add(item)
    db.commit()
    db.refresh(item)

    return transfer


def create_transfers_batch(db: Session, data: TransferBatchCreate) -> list[Transfer]:
    """Move several units of one or more models in one transaction.

    The units are picked by model from the source storage and locked with
    SELECT ... FOR UPDATE. An insufficient line rolls the whole batch
    back, so a model never ends up split between two storages by accident.
    """
    if not data.lines:
        raise BusinessRuleError("Batch must not be empty")
    total = sum(line.quantity for line in data.lines)
    if total < 1:
        raise BusinessRuleError("Batch must contain at least one item")
    if total > MAX_BATCH_ITEMS:
        raise BusinessRuleError(
            f"Too many items in one batch (max {MAX_BATCH_ITEMS})")
    if data.from_storage_id == data.to_storage_id:
        raise BusinessRuleError("Source and destination storages must differ")

    from_storage = storage_crud.get(db, data.from_storage_id)
    to_storage = storage_crud.get(db, data.to_storage_id)
    if not from_storage:
        raise BusinessRuleError("Source storage not found")
    if not to_storage:
        raise BusinessRuleError("Destination storage not found")
    if from_storage.club_id != data.club_id:
        raise BusinessRuleError("Source storage belongs to another club")
    if to_storage.club_id != data.club_id:
        raise BusinessRuleError("Destination storage belongs to another club")

    created: list[Transfer] = []
    for line in data.lines:
        model = (line.model or "").strip()
        if not model:
            raise BusinessRuleError("Item model is required")
        if line.quantity < 1:
            raise BusinessRuleError("Quantity must be at least 1")

        items = (
            db.query(Item)
            .filter(
                Item.club_id == data.club_id,
                Item.category_id == line.category_id,
                Item.storage_id == data.from_storage_id,
                func.coalesce(Item.model, Item.name) == model,
                Item.status.notin_(("issued", "lost")),
            )
            .order_by(Item.id)
            .with_for_update()
            .limit(line.quantity)
            .all()
        )
        if len(items) < line.quantity:
            raise BusinessRuleError(
                f"Not enough units for model '{model}' in the source storage "
                f"(requested {line.quantity}, available {len(items)})")

        for item in items:
            transfer = Transfer(
                item_id=item.id,
                from_storage_id=data.from_storage_id,
                to_storage_id=data.to_storage_id,
                date=data.date,
                mover_id=data.mover_id,
                receiver_id=data.receiver_id,
                comment=data.comment,
            )
            item.storage_id = data.to_storage_id
            db.add(transfer)
            db.add(item)
            created.append(transfer)

        # The session does not autoflush; the next line may name the same
        # model, so flush before its SELECT.
        db.flush()

    db.commit()
    for transfer in created:
        db.refresh(transfer)
    return created
