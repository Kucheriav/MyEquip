"""Domain services: keep Item.status in sync with Distribution records.

Rule: an Item status is derived from the last event applied to it
(issue -> 'issued', return -> 'available', lost -> 'lost').
"""
from sqlalchemy import func
from sqlalchemy.orm import Session
from app.crud.distribution_crud import distribution_crud
from app.crud.item_crud import item_crud
from app.crud.storage_crud import storage_crud
from app.models import Distribution, Item, Transfer
from app.schemas.distribution_schema import (
    DistributionBatchCreate, DistributionCreate, DistributionUpdate,
)
from app.services.exceptions import BusinessRuleError


# One batch should stay a deliberate action, not an accidental 10k rows.
MAX_BATCH_ITEMS = 100


# What an item's status becomes after a distribution changes to this status
ITEM_STATUS_BY_DISTRIBUTION_STATUS = {
    "issued": "issued",
    "extended": "issued",
    "returned": "available",
    "lost": "lost",
}


def create_distribution(db: Session, data: DistributionCreate) -> Distribution:
    """Issue an item: validate it is available, log the distribution,
    switch the item to 'issued'."""
    item = item_crud.get(db, data.item_id)
    if not item:
        raise BusinessRuleError("Item not found")
    if item.status != "available":
        raise BusinessRuleError(
            f"Item is not available for issue (current status: {item.status})"
        )

    distribution = distribution_crud.create(db, obj_in=data)

    item.status = "issued"
    db.add(item)
    db.commit()
    db.refresh(item)

    return distribution


def create_distributions_batch(
    db: Session, data: DistributionBatchCreate
) -> list[Distribution]:
    """Issue several units by model in one transaction.

    Rows are locked with SELECT ... FOR UPDATE, so two storekeepers issuing
    the same last unit at the same time cannot both succeed: the second
    one waits and then finds fewer units than requested.

    A line names a model (not an item id), so the caller does not have to
    know individual item ids. The specific units are picked in id order
    and keep their own history.
    """
    if not data.lines:
        raise BusinessRuleError("Batch must not be empty")
    total = sum(line.quantity for line in data.lines)
    if total < 1:
        raise BusinessRuleError("Batch must contain at least one item")
    if total > MAX_BATCH_ITEMS:
        raise BusinessRuleError(
            f"Too many items in one batch (max {MAX_BATCH_ITEMS})")

    created: list[Distribution] = []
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
                func.coalesce(Item.model, Item.name) == model,
                Item.status == "available",
            )
            .order_by(Item.id)
            .with_for_update()
            .limit(line.quantity)
            .all()
        )
        if len(items) < line.quantity:
            raise BusinessRuleError(
                f"Not enough available units for model '{model}' "
                f"(requested {line.quantity}, available {len(items)})")

        for item in items:
            distribution = Distribution(
                item_id=item.id,
                giver_id=data.giver_id,
                getter_id=data.getter_id,
                date=data.date,
                expiration_date=data.expiration_date,
                status="issued",
                comment=data.comment,
            )
            item.status = "issued"
            db.add(distribution)
            db.add(item)
            created.append(distribution)

        # The session does not autoflush, and the next line may name the
        # same model: flush so it sees the statuses we just changed.
        db.flush()

    db.commit()
    for distribution in created:
        db.refresh(distribution)
    return created


def create_distributions_for_items(
    db: Session,
    item_ids: list[int],
    giver_id: int,
    getter_id: int,
    date,
    expiration_date=None,
    comment: str | None = None,
) -> list[Distribution]:
    """Issue exactly the units the storekeeper selected.

    The rows are locked in one query, so a unit cannot be issued twice by
    two storekeepers at the same time. The caller has already checked the
    club and the people; here only availability is enforced.
    """
    unique_ids = list(dict.fromkeys(item_ids))
    if not unique_ids:
        raise BusinessRuleError("No items selected")
    if len(unique_ids) > MAX_BATCH_ITEMS:
        raise BusinessRuleError(
            f"Too many items in one issue (max {MAX_BATCH_ITEMS})")

    items = (
        db.query(Item)
        .filter(Item.id.in_(unique_ids))
        .order_by(Item.id)
        .with_for_update()
        .all()
    )
    if len(items) != len(unique_ids):
        raise BusinessRuleError("Item not found")

    for item in items:
        if item.status != "available":
            raise BusinessRuleError(
                f"Item '{item.name}' is not available for issue "
                f"(current status: {item.status})"
            )

    created: list[Distribution] = []
    for item in items:
        distribution = Distribution(
            item_id=item.id,
            giver_id=giver_id,
            getter_id=getter_id,
            date=date,
            expiration_date=expiration_date,
            status="issued",
            comment=comment,
        )
        item.status = "issued"
        db.add(distribution)
        db.add(item)
        created.append(distribution)

    db.commit()
    for distribution in created:
        db.refresh(distribution)
    return created


def update_distribution(
    db: Session, distribution_id: int, data: DistributionUpdate
) -> Distribution:
    """Generic update; if the status changes, sync the item status too."""
    distribution = distribution_crud.get(db, distribution_id)
    if not distribution:
        raise BusinessRuleError("Distribution not found")

    new_status = data.status
    if new_status and new_status not in ITEM_STATUS_BY_DISTRIBUTION_STATUS:
        raise BusinessRuleError(f"Unknown distribution status: {new_status}")

    old_status = distribution.status
    updated = distribution_crud.update(db, db_obj=distribution, obj_in=data)

    if new_status and new_status != old_status:
        item = item_crud.get(db, updated.item_id)
        if item:
            item.status = ITEM_STATUS_BY_DISTRIBUTION_STATUS[new_status]
            db.add(item)
            db.commit()
            db.refresh(item)

    return updated


def _prepare_return(
    db: Session,
    distribution: Distribution,
    accepter_id: int | None,
    accepting_date,
    comment: str | None,
    storage_id: int | None,
) -> tuple[Item, Transfer | None]:
    """Validate one acceptance and mutate the rows without committing.

    The caller commits once, so a batch return stays all-or-nothing.
    """
    if distribution.status == "returned":
        raise BusinessRuleError("Distribution is already returned")

    item = item_crud.get(db, distribution.item_id)
    if not item:
        raise BusinessRuleError("Item not found")

    from_storage_id = item.storage_id
    target_storage_id = storage_id if storage_id is not None else from_storage_id

    transfer = None
    if target_storage_id != from_storage_id:
        storage = storage_crud.get(db, target_storage_id)
        if not storage:
            raise BusinessRuleError("Destination storage not found")
        if storage.club_id != item.club_id:
            raise BusinessRuleError("Destination storage belongs to another club")
        # The item is still 'issued' while being accepted, so the usual
        # transfer_service checks do not apply here.
        transfer = Transfer(
            item_id=item.id,
            from_storage_id=from_storage_id,
            to_storage_id=target_storage_id,
            date=accepting_date,
            mover_id=distribution.giver_id,
            receiver_id=accepter_id,
            comment=comment or "Принято при возврате снаряжения",
        )

    distribution.status = "returned"
    distribution.accepter_id = accepter_id
    distribution.accepting_date = accepting_date
    if comment is not None:
        distribution.comment = comment

    item.storage_id = target_storage_id
    if item.status == "issued":
        item.status = "available"

    return item, transfer


def return_distribution(
    db: Session,
    distribution_id: int,
    accepter_id: int | None,
    accepting_date,
    comment: str | None = None,
    storage_id: int | None = None,
) -> Distribution:
    """Accept an item back.

    The item becomes 'available' and is put back into a storage. By
    default that is its current storage; the accepter may choose
    another storage of the same club, in which case a Transfer record
    keeps the movement history (mover = giver, receiver = accepter).

    Everything is written in one transaction, so a failed return never
    leaves a half-updated item behind.
    """
    distribution = distribution_crud.get(db, distribution_id)
    if not distribution:
        raise BusinessRuleError("Distribution not found")

    item, transfer = _prepare_return(
        db, distribution, accepter_id, accepting_date, comment, storage_id)

    db.add(distribution)
    db.add(item)
    if transfer is not None:
        db.add(transfer)
    db.commit()
    db.refresh(distribution)

    return distribution


def return_distributions_batch(
    db: Session,
    distribution_ids: list[int],
    accepter_id: int | None,
    accepting_date,
    comment: str | None = None,
    storage_id: int | None = None,
) -> list[Distribution]:
    """Accept several issues back in one transaction.

    Used by the grouped "Выдано сейчас" row: one mistake in any unit
    rolls the whole group back, so the list never shows a half-accepted
    batch.
    """
    unique_ids = list(dict.fromkeys(distribution_ids))
    if not unique_ids:
        raise BusinessRuleError("No distributions selected")

    distributions: list[Distribution] = []
    pending: list[Item] = []
    transfers: list[Transfer] = []
    for distribution_id in unique_ids:
        distribution = distribution_crud.get(db, distribution_id)
        if not distribution:
            raise BusinessRuleError("Distribution not found")
        item, transfer = _prepare_return(
            db, distribution, accepter_id, accepting_date, comment, storage_id)
        distributions.append(distribution)
        pending.append(item)
        if transfer is not None:
            transfers.append(transfer)

    for distribution in distributions:
        db.add(distribution)
    for item in pending:
        db.add(item)
    for transfer in transfers:
        db.add(transfer)
    db.commit()
    for distribution in distributions:
        db.refresh(distribution)

    return distributions

