"""Equipment: list, card, issue and acceptance."""
from __future__ import annotations

import asyncio
from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import Response

from app import labels
from app.config import config
from app.web import auth, bff
from app.web.common import (
    ACTIVE_DISTRIBUTION_STATUSES, ITEM_STATUSES, active_by_item, all_pages,
    club_members, club_storages, csrf_error, fio, form_int, is_staff,
    overdue_days, page_request, pager, render, redirect, safe_next, with_query,
)
from app.web.export import (
    csv_response, export_date, export_filename, json_response, now_iso,
)

router = APIRouter(include_in_schema=False)


def _as_list(value) -> list:
    return value if isinstance(value, list) else []


def _forbidden() -> Response:
    """Downloads are not HTML pages, so a non-staff user gets a plain 403."""
    return Response(
        "Недостаточно прав", status_code=403,
        media_type="text/plain; charset=utf-8",
    )


def _wanted_format(value: Optional[str]) -> str:
    return "json" if (value or "").lower() == "json" else "csv"


def _staff_clubs(user: dict, clubs: list) -> list:
    allowed = {
        membership.get("club_id")
        for membership in user.get("memberships") or []
        if membership.get("role") in labels.STAFF_ROLES
    }
    return [club for club in clubs if club["id"] in allowed]


async def _parameters_with_values(token: str, category_id: Optional[int]) -> list:
    """Effective parameters of a category with their predefined values."""
    if not category_id:
        return []
    _, parameters = await bff.get(
        f"/api/categories/{category_id}/parameters", token)
    _, values = await bff.get("/api/values/", token)

    values_by_parameter: dict[int, list] = {}
    for value in values or []:
        values_by_parameter.setdefault(value["parameter_id"], []).append(value)

    return [
        {**parameter, "variants": values_by_parameter.get(parameter["id"], [])}
        for parameter in parameters or []
    ]


async def _parameter_payloads(request: Request, token: str,
                              category_id: int) -> list:
    """Read the dynamic property inputs from the submitted form."""
    form = await request.form()
    payloads = []
    for parameter in await _parameters_with_values(token, category_id):
        parameter_id = parameter["id"]
        if parameter["variants"]:
            raw = form.get(f"value_{parameter_id}")
            if raw not in (None, ""):
                payloads.append({
                    "parameter_id": parameter_id, "value_id": int(raw)})
        else:
            raw = (form.get(f"custom_{parameter_id}") or "").strip()
            if raw:
                payloads.append({
                    "parameter_id": parameter_id, "custom_value": raw})
    return payloads


def _property_value_text(entry: dict, value_texts: dict) -> str:
    """Readable value of one item property (predefined or custom)."""
    if entry.get("value_id") is not None:
        text = value_texts.get(entry["value_id"], "")
    else:
        text = entry.get("custom_value") or ""
    if text == "true":
        return "да"
    if text == "false":
        return "нет"
    return text


def _property_rows(entries: list, parameter_names: dict,
                   value_texts: dict) -> list[dict]:
    return [
        {
            "name": parameter_names.get(entry["parameter_id"], ""),
            "value": _property_value_text(entry, value_texts),
        }
        for entry in entries or []
    ]


def _property_pairs(entries: list, parameter_names: dict,
                    value_texts: dict) -> dict[int, list[dict]]:
    """Properties grouped by item, structured for the JSON export."""
    result: dict[int, list[dict]] = {}
    for entry in entries or []:
        result.setdefault(entry["item_id"], []).append({
            "name": parameter_names.get(entry["parameter_id"], ""),
            "value": _property_value_text(entry, value_texts),
        })
    return result


def _property_text(pairs: list) -> str:
    return "; ".join(f"{pair['name']} — {pair['value']}" for pair in pairs)


def _item_export_records(items: list, club_names: dict, category_names: dict,
                         storage_names: dict, property_pairs: dict,
                         active_items: dict, users_by_id: dict) -> list[dict]:
    records = []
    for item in items:
        issue = active_items.get(item["id"]) or {}
        getter = users_by_id.get(issue.get("getter_id")) or {}
        records.append({
            "id": item["id"],
            "name": item.get("name") or "",
            "model": item.get("model") or item.get("name") or "",
            "club": club_names.get(item.get("club_id"), ""),
            "category": category_names.get(item.get("category_id"), ""),
            "storage": storage_names.get(item.get("storage_id"), ""),
            "status": item.get("status") or "",
            "status_label": labels.translate_status(item.get("status")),
            "serial_number": item.get("serial_number") or "",
            "properties": property_pairs.get(item["id"], []),
            "issued_to": fio(getter),
            "issued_to_phone": getter.get("phone") or "",
            "expiration_date": issue.get("expiration_date") or "",
            "overdue_days": overdue_days(issue),
        })
    return records


def _active_export_records(records: list, items_by_id: dict, club_names: dict,
                           storage_names: dict, users_by_id: dict) -> list[dict]:
    result = []
    for record in records:
        item = items_by_id.get(record["item_id"]) or {}
        getter = users_by_id.get(record.get("getter_id")) or {}
        giver = users_by_id.get(record.get("giver_id")) or {}
        result.append({
            "id": record["id"],
            "item_id": record["item_id"],
            "item_name": item.get("name") or "",
            "model": item.get("model") or item.get("name") or "",
            "club": club_names.get(item.get("club_id"), ""),
            "storage": storage_names.get(item.get("storage_id"), ""),
            "getter": fio(getter),
            "getter_phone": getter.get("phone") or "",
            "giver": fio(giver),
            "date": record.get("date") or "",
            "expiration_date": record.get("expiration_date") or "",
            "overdue_days": overdue_days(record),
            "status": record.get("status") or "",
            "status_label": labels.translate_status(record.get("status")),
            "comment": record.get("comment") or "",
        })
    result.sort(key=lambda row: (
        -row["overdue_days"], row["expiration_date"] or "9999-12-31",
        row["id"]))
    return result


def _distribution_rows(records: list, items_by_id: dict, club_names: dict,
                       storage_names: dict, user_names: dict,
                       users_by_id: dict, storages: list) -> list[dict]:
    rows = []
    for record in records:
        item = items_by_id.get(record["item_id"], {})
        getter = users_by_id.get(record.get("getter_id")) or {}
        rows.append({
            **record,
            "item_name": item.get("name", ""),
            "item_model": item.get("model") or item.get("name", ""),
            "item_club_id": item.get("club_id"),
            "item_club_name": club_names.get(item.get("club_id"), ""),
            "item_storage_id": item.get("storage_id"),
            "storage_name": storage_names.get(item.get("storage_id"), ""),
            "giver_name": user_names.get(record.get("giver_id"), ""),
            "getter_name": user_names.get(record.get("getter_id"), ""),
            "getter_phone": getter.get("phone", ""),
            "accepter_name": user_names.get(record.get("accepter_id"), ""),
            "accept_storages": club_storages(storages, item.get("club_id")),
            "overdue_days": overdue_days(record),
        })
    return rows


def _available_groups(items: list, club_names: dict, category_names: dict) -> list:
    """Available units folded into model rows for the issue form.

    A storekeeper should pick "Карабин — 12 шт.", not scroll through
    twelve identical options (or know which unit ids exist).
    """
    groups: dict[tuple, dict] = {}
    for item in items:
        if item.get("status") != "available":
            continue
        model = item.get("model") or item.get("name") or ""
        key = (item.get("club_id"), item.get("category_id"), model)
        group = groups.get(key)
        if group is None:
            group = {
                "key": ":".join(str(part) for part in key),
                "club_id": item.get("club_id"),
                "category_id": item.get("category_id"),
                "model": model,
                "club_name": club_names.get(item.get("club_id"), ""),
                "category_title": category_names.get(item.get("category_id"), ""),
                "sample_item_id": item.get("id"),
                "available": 0,
            }
            groups[key] = group
        group["available"] += 1

    result = list(groups.values())
    result.sort(key=lambda group: (
        group["model"].lower(), group["club_name"], group["category_title"]))
    return result


def _group_active_rows(rows: list) -> list:
    """Fold active issues into recipient + model rows.

    The journal stays flat; only "Выдано сейчас" collapses, because
    accepting a group back is a single action in real life.
    """
    groups: dict[tuple, dict] = {}
    for row in rows:
        key = (row.get("getter_id"), row.get("item_club_id"), row.get("item_model"))
        group = groups.get(key)
        if group is None:
            group = {
                "key": key,
                "item_model": row.get("item_model") or "",
                "item_club_name": row.get("item_club_name") or "",
                "getter_id": row.get("getter_id"),
                "getter_name": row.get("getter_name") or "",
                "getter_phone": row.get("getter_phone") or "",
                "giver_name": row.get("giver_name") or "",
                "storage_name": row.get("storage_name") or "",
                "count": 0,
                "distribution_ids": [],
                "units": [],
                "date": row.get("date") or "",
                "expiration_date": "",
                "overdue_days": 0,
                "status": row.get("status") or "issued",
            }
            groups[key] = group

        group["count"] += 1
        group["distribution_ids"].append(row["id"])
        group["units"].append(row)

        row_date = row.get("date") or ""
        if row_date and (not group["date"] or row_date < group["date"]):
            group["date"] = row_date
        expiration = row.get("expiration_date") or ""
        if expiration and (
                not group["expiration_date"]
                or expiration < group["expiration_date"]):
            group["expiration_date"] = expiration
        group["overdue_days"] = max(
            group["overdue_days"], row.get("overdue_days") or 0)
        if row.get("status") == "extended":
            group["status"] = "extended"

    result = list(groups.values())
    for group in result:
        names = [unit.get("item_name") or "" for unit in group["units"]]
        group["unit_summary"] = ", ".join(names[:3])
        if len(names) > 3:
            group["unit_summary"] += " …"
        group["distribution_ids_csv"] = ",".join(
            str(distribution_id) for distribution_id in group["distribution_ids"])

    result.sort(key=lambda group: (
        -group["overdue_days"], group["expiration_date"] or "9999-12-31",
        group["item_model"], group["getter_name"]))
    return result


@router.get("/app")
async def app_index():
    return redirect("/app/items")


@router.get("/app/items")
async def items_page(
    request: Request,
    user: dict = Depends(auth.require_user),
    club_id: Optional[int] = None,
    storage_id: Optional[int] = None,
    status: Optional[str] = None,
    model: Optional[str] = None,
    view: str = "groups",
    q: Optional[str] = None,
):
    if not is_staff(user):
        return render(request, "tourist.html", user=user)

    view = "units" if view == "units" else "groups"
    token = auth.session_token(request)
    page, skip, limit = page_request(request)
    _, clubs = await bff.get("/api/clubs/", token)
    _, storages = await bff.get("/api/storages/", token)
    _, categories = await bff.get("/api/categories/", token)
    _, covers = await bff.get("/api/item-photos/covers", token)
    _, active = await bff.get("/api/distributions/active/", token)

    cover_by_item = {
        row["item_id"]: row["photo_id"]
        for row in (covers if isinstance(covers, list) else [])
    }
    club_names = {c["id"]: c["name"] for c in clubs or []}
    storage_names = {s["id"]: s["name"] for s in storages or []}
    category_names = {c["id"]: c.get("title", "") for c in categories or []}
    overdue_by_item = {}
    for item_id, issue in active_by_item(_as_list(active)).items():
        days = overdue_days(issue)
        if days:
            overdue_by_item[item_id] = days

    filters = {
        "club_id": club_id, "storage_id": storage_id, "status": status,
        "model": model, "q": q,
    }
    export_params = dict(filters)
    groups_view_url = with_query("/app/items", view="groups", **filters)
    units_view_url = with_query("/app/items", view="units", **filters)
    return_url = with_query("/app/items", view=view, page=page, **filters)

    if view == "units":
        _, item_parameters = await bff.get(
            "/api/item-parameters/", token, limit=1000)
        _, parameters = await bff.get("/api/parameters/", token)
        _, values = await bff.get("/api/values/", token)

        parameter_names = {p["id"]: p["name"] for p in parameters or []}
        value_texts = {v["id"]: v["value"] for v in values or []}
        property_pairs = _property_pairs(
            item_parameters or [], parameter_names, value_texts)
        props_by_item = {
            item_id: _property_text(pairs)
            for item_id, pairs in property_pairs.items()
        }

        code, raw_items = await bff.get(
            "/api/items/", token, **filters, skip=skip, limit=limit)
        items = raw_items if isinstance(raw_items, list) else []
        pager_data = pager(items, page, "/app/items", view="units", **filters)

        return render(
            request, "items.html", user=user, active="items", view="units",
            items=pager_data["rows"], pager=pager_data,
            clubs=clubs or [], storages=storages or [], statuses=ITEM_STATUSES,
            club_names=club_names, storage_names=storage_names,
            category_names=category_names, props_by_item=props_by_item,
            cover_by_item=cover_by_item, overdue_by_item=overdue_by_item,
            export_csv_url=with_query(
                "/app/items/export", format="csv", **export_params),
            export_json_url=with_query(
                "/app/items/export", format="json", **export_params),
            filters=filters, q=q or "",
            api_error=bff.error_detail(raw_items) if code >= 400 else None,
            groups_view_url=groups_view_url, units_view_url=units_view_url,
            return_url=return_url,
        )

    code, raw_groups = await bff.get(
        "/api/items/groups", token, **filters, skip=skip, limit=limit)
    groups = raw_groups if isinstance(raw_groups, list) else []
    pager_data = pager(groups, page, "/app/items", view="groups", **filters)

    rows = []
    for group in pager_data["rows"]:
        units_url = with_query(
            "/app/items", view="units",
            club_id=group["club_id"], category_id=group["category_id"],
            model=group["model"], status=status, storage_id=storage_id, q=q)
        rows.append({
            **group,
            "club_name": club_names.get(group["club_id"], ""),
            "category_title": category_names.get(group["category_id"], ""),
            "photo_item_id": (group["sample_item_id"]
                              if cover_by_item.get(group["sample_item_id"])
                              else None),
            "units_url": units_url,
            "overdue_days": overdue_by_item.get(group["sample_item_id"], 0),
            "single_item_url": (f"/app/items/{group['sample_item_id']}"
                                if group["total"] == 1 else None),
        })

    return render(
        request, "items.html", user=user, active="items", view="groups",
        groups=rows, pager=pager_data,
        clubs=clubs or [], storages=storages or [], statuses=ITEM_STATUSES,
        cover_by_item=cover_by_item,
        export_csv_url=with_query(
            "/app/items/export", format="csv", **export_params),
        export_json_url=with_query(
            "/app/items/export", format="json", **export_params),
        filters=filters, q=q or "",
        api_error=bff.error_detail(raw_groups) if code >= 400 else None,
        groups_view_url=groups_view_url, units_view_url=units_view_url,
        return_url=return_url,
    )


@router.get("/app/items/export")
async def export_items(
    request: Request,
    user: dict = Depends(auth.require_user),
    club_id: Optional[int] = None,
    storage_id: Optional[int] = None,
    status: Optional[str] = None,
    model: Optional[str] = None,
    q: Optional[str] = None,
    format: str = "csv",
):
    """Download the equipment list, honouring the filters of the page."""
    if not is_staff(user):
        return _forbidden()

    token = auth.session_token(request)
    fmt = _wanted_format(format)

    items = await all_pages(
        "/api/items/", token, club_id=club_id, storage_id=storage_id,
        status=status, model=model, q=q)
    clubs = await all_pages("/api/clubs/", token)
    storages = await all_pages("/api/storages/", token)
    categories = await all_pages("/api/categories/", token)
    parameters = await all_pages("/api/parameters/", token)
    values = await all_pages("/api/values/", token)
    item_parameters = await all_pages("/api/item-parameters/", token)
    users = await all_pages("/api/users/", token)
    _, active = await bff.get("/api/distributions/active/", token)

    parameter_names = {p["id"]: p["name"] for p in parameters}
    value_texts = {v["id"]: v["value"] for v in values}
    records = _item_export_records(
        items,
        {club["id"]: club["name"] for club in clubs},
        {category["id"]: category.get("title", "") for category in categories},
        {storage["id"]: storage["name"] for storage in storages},
        _property_pairs(item_parameters, parameter_names, value_texts),
        active_by_item(_as_list(active)),
        {entry["id"]: entry for entry in users},
    )

    if fmt == "json":
        return json_response(
            {"generated_at": now_iso(), "count": len(records),
             "items": records},
            export_filename("items", fmt),
        )

    rows = [
        [
            record["id"], record["name"], record["model"], record["club"],
            record["category"], record["storage"], record["status_label"],
            record["serial_number"], _property_text(record["properties"]),
            record["issued_to"], export_date(record["expiration_date"]),
            record["overdue_days"] or "",
        ]
        for record in records
    ]
    return csv_response(
        labels.EXPORT_ITEM_HEADERS, rows, export_filename("items", fmt))


@router.get("/app/distributions")
async def distributions_page(
    request: Request,
    user: dict = Depends(auth.require_user),
    item_id: Optional[int] = None,
    view: Optional[str] = None,
):
    if not is_staff(user):
        return render(request, "tourist.html", user=user)

    token = auth.session_token(request)
    page, skip, limit = page_request(request)
    view = "active" if view == "active" else "history"
    clubs = await all_pages("/api/clubs/", token)
    storages = await all_pages("/api/storages/", token)
    items = await all_pages("/api/items/", token)
    users = await all_pages("/api/users/", token)
    categories = await all_pages("/api/categories/", token)

    items_by_id = {item["id"]: item for item in items}
    users_by_id = {entry["id"]: entry for entry in users}
    club_names = {club["id"]: club["name"] for club in clubs}
    storage_names = {storage["id"]: storage["name"] for storage in storages}
    category_names = {category["id"]: category.get("title", "")
                      for category in categories}
    user_names = {
        entry_id: fio(entry) for entry_id, entry in users_by_id.items()}

    available_items = [item for item in items if item.get("status") == "available"]
    available_groups = _available_groups(
        available_items, club_names, category_names)
    selected_item = items_by_id.get(item_id) if item_id else None
    if selected_item is None and available_items:
        selected_item = available_items[0]
    selected_group = None
    if selected_item is not None:
        selected_key = ":".join(str(part) for part in (
            selected_item.get("club_id"), selected_item.get("category_id"),
            selected_item.get("model") or selected_item.get("name") or ""))
        selected_group = next(
            (group for group in available_groups
             if group["key"] == selected_key),
            available_groups[0] if available_groups else None)
    elif available_groups:
        selected_group = available_groups[0]
    selected_club_id = selected_item.get("club_id") if selected_item else None
    getters = club_members(users, selected_club_id)

    pager_data = None
    active_count = None
    overdue_count = 0
    if view == "active":
        _, active_records = await bff.get("/api/distributions/active/", token)
        unit_rows = _distribution_rows(
            _as_list(active_records), items_by_id, club_names, storage_names,
            user_names, users_by_id, storages)
        active_count = len(unit_rows)
        overdue_count = sum(1 for row in unit_rows if row["overdue_days"])
        rows = _group_active_rows(unit_rows)
    else:
        _, distributions = await bff.get(
            "/api/distributions/", token, skip=skip, limit=limit)
        pager_data = pager(
            _as_list(distributions), page, "/app/distributions")
        rows = _distribution_rows(
            pager_data["rows"], items_by_id, club_names, storage_names,
            user_names, users_by_id, storages)

    return render(
        request, "distributions.html", user=user, active="distributions",
        view=view,
        available_items=available_items, available_groups=available_groups,
        selected_item=selected_item, selected_group=selected_group,
        selected_club_id=selected_club_id, getters=getters,
        club_names=club_names, storage_names=storage_names,
        rows=rows, pager=pager_data,
        active_count=active_count,
        overdue_count=overdue_count,
        export_csv_url=with_query(
            "/app/distributions/active/export", format="csv"),
        export_json_url=with_query(
            "/app/distributions/active/export", format="json"),
        today=date.today().isoformat(),
        default_expiration=(date.today() + timedelta(days=14)).isoformat(),
        me_id=user["id"],
    )


@router.get("/app/distributions/active/export")
async def export_active_distributions(
    request: Request,
    user: dict = Depends(auth.require_user),
    format: str = "csv",
):
    """Download everything that is issued right now (issued + extended)."""
    if not is_staff(user):
        return _forbidden()

    token = auth.session_token(request)
    fmt = _wanted_format(format)

    _, active = await bff.get("/api/distributions/active/", token)
    items = await all_pages("/api/items/", token)
    clubs = await all_pages("/api/clubs/", token)
    storages = await all_pages("/api/storages/", token)
    users = await all_pages("/api/users/", token)

    records = _active_export_records(
        _as_list(active),
        {item["id"]: item for item in items},
        {club["id"]: club["name"] for club in clubs},
        {storage["id"]: storage["name"] for storage in storages},
        {entry["id"]: entry for entry in users},
    )

    if fmt == "json":
        return json_response(
            {"generated_at": now_iso(), "count": len(records),
             "distributions": records},
            export_filename("issued", fmt),
        )

    rows = [
        [
            record["id"], record["item_id"], record["item_name"],
            record["model"], record["club"], record["storage"],
            record["getter"], record["getter_phone"], record["giver"],
            export_date(record["date"]),
            export_date(record["expiration_date"]),
            record["overdue_days"] or "", record["comment"],
        ]
        for record in records
    ]
    return csv_response(
        labels.EXPORT_ACTIVE_HEADERS, rows, export_filename("issued", fmt))


@router.get("/app/distributions/getters")
async def getters_fragment(
    request: Request,
    item_id: Optional[int] = None,
    group: Optional[str] = None,
    club_id: Optional[int] = None,
    user: dict = Depends(auth.require_user),
):
    """HTMX fragment: members of the selected item's or group's club."""
    token = auth.session_token(request)
    _, users = await bff.get("/api/users/", token)

    if club_id is None and group:
        club_id = form_int(group.split(":", 1)[0])
    if club_id is None and item_id:
        _, item = await bff.get(f"/api/items/{item_id}", token)
        if isinstance(item, dict):
            club_id = item.get("club_id")
    getters = club_members(users or [], club_id)

    return render(request, "_getter_select.html", getters=getters)


@router.post("/app/distributions")
async def issue_item(
    request: Request,
    item_id: str = Form(""),
    group: str = Form(""),
    quantity: str = Form("1"),
    getter_id: int = Form(...),
    expiration_date: str = Form(""),
    comment: str = Form(""),
    csrf_token: str = Form(""),
    user: dict = Depends(auth.require_user),
):
    if not auth.check_csrf(request, csrf_token):
        return csrf_error(request)
    if not is_staff(user):
        return redirect("/app/distributions", error="Недостаточно прав")

    from app.web.common import parse_date

    common = {
        "giver_id": user["id"],
        "getter_id": getter_id,
        "date": date.today().isoformat(),
    }
    if expiration_date.strip():
        common["expiration_date"] = parse_date(expiration_date, date.today())
    if comment.strip():
        common["comment"] = comment.strip()

    if item_id.strip():
        # The single-item form used before models existed.
        payload = {"item_id": form_int(item_id), **common, "status": "issued"}
    else:
        parts = group.split(":", 2)
        if len(parts) != 3:
            return redirect("/app/distributions",
                            error="Выберите модель снаряжения")
        club, category, model = parts
        count = form_int(quantity) or 1
        if count < 1:
            return redirect("/app/distributions",
                            error="Количество должно быть положительным")
        payload = {
            **common,
            "club_id": form_int(club),
            "lines": [{
                "category_id": form_int(category),
                "model": model,
                "quantity": count,
            }],
        }

    path = "/api/distributions/" if item_id.strip() else "/api/distributions/batch"
    status, data = await bff.post(path, auth.session_token(request), payload)
    if status != 201:
        return redirect("/app/distributions", error=bff.error_detail(data))
    return redirect("/app/distributions", ok="issued")


@router.post("/app/distributions/accept-batch")
async def accept_distributions_batch(
    request: Request,
    distribution_ids: list[str] = Form(default=[]),
    accepting_date: str = Form(""),
    comment: str = Form(""),
    view: str = Form(""),
    csrf_token: str = Form(""),
    user: dict = Depends(auth.require_user),
):
    if not auth.check_csrf(request, csrf_token):
        return csrf_error(request)
    back_view = "active" if view == "active" else None
    if not is_staff(user):
        return redirect("/app/distributions", view=back_view,
                        error="Недостаточно прав")

    from app.web.common import parse_date

    ids: list[int] = []
    for raw in distribution_ids:
        for chunk in raw.split(","):
            value = form_int(chunk)
            if value is not None and value not in ids:
                ids.append(value)
    if not ids:
        return redirect("/app/distributions", view=back_view,
                        error="Отметьте выдачи, которые принимаете")

    payload = {
        "distribution_ids": ids,
        "accepter_id": user["id"],
        "accepting_date": parse_date(accepting_date, date.today()),
    }
    if comment.strip():
        payload["comment"] = comment.strip()

    status, data = await bff.post(
        "/api/distributions/return-batch",
        auth.session_token(request), payload)
    if status != 200:
        return redirect("/app/distributions", view=back_view,
                        error=bff.error_detail(data))
    return redirect("/app/distributions", view=back_view, ok="accepted_batch")


@router.post("/app/distributions/{distribution_id}/accept")
async def accept_item(
    request: Request,
    distribution_id: int,
    storage_id: str = Form(""),
    accepting_date: str = Form(""),
    comment: str = Form(""),
    view: str = Form(""),
    csrf_token: str = Form(""),
    user: dict = Depends(auth.require_user),
):
    if not auth.check_csrf(request, csrf_token):
        return csrf_error(request)
    back_view = "active" if view == "active" else None
    if not is_staff(user):
        return redirect("/app/distributions", view=back_view,
                        error="Недостаточно прав")

    from app.web.common import parse_date

    payload = {
        "accepter_id": user["id"],
        "accepting_date": parse_date(accepting_date, date.today()),
    }
    storage = form_int(storage_id)
    if storage is not None:
        payload["storage_id"] = storage
    if comment.strip():
        payload["comment"] = comment.strip()

    status, data = await bff.post(
        f"/api/distributions/{distribution_id}/return",
        auth.session_token(request), payload)
    if status != 200:
        return redirect("/app/distributions", view=back_view,
                        error=bff.error_detail(data))
    return redirect("/app/distributions", view=back_view, ok="accepted")


# ---------- item create / edit ----------
def _item_context(user: dict, clubs: list, storages: list, categories: list,
                  club_id: Optional[int] = None,
                  selected_category_id: Optional[int] = None,
                  selected_storage_id: Optional[int] = None) -> dict:
    """Filter the lookups to one club and pick sensible defaults."""
    staff_clubs = _staff_clubs(user, clubs)
    if club_id is None:
        club_id = staff_clubs[0]["id"] if staff_clubs else None

    club_storages_list = club_storages(storages, club_id)
    club_categories = [c for c in categories if c.get("club_id") == club_id]

    category_ids = {c["id"] for c in club_categories}
    storage_ids = {s["id"] for s in club_storages_list}
    if selected_category_id not in category_ids:
        selected_category_id = club_categories[0]["id"] if club_categories else None
    if selected_storage_id not in storage_ids:
        selected_storage_id = club_storages_list[0]["id"] if club_storages_list else None

    return {
        "clubs": staff_clubs,
        "club_id": club_id,
        "storages": club_storages_list,
        "categories": club_categories,
        "selected_category_id": selected_category_id,
        "selected_storage_id": selected_storage_id,
        "selected_storage_name": next(
            (storage["name"] for storage in club_storages_list
             if storage["id"] == selected_storage_id),
            "",
        ),
    }


@router.get("/app/items/new")
async def new_item_page(
    request: Request,
    user: dict = Depends(auth.require_user),
    club_id: Optional[int] = None,
    category_id: Optional[int] = None,
):
    if not is_staff(user):
        return render(request, "tourist.html", user=user)

    token = auth.session_token(request)
    _, clubs = await bff.get("/api/clubs/", token)
    _, storages = await bff.get("/api/storages/", token)
    _, categories = await bff.get("/api/categories/", token)

    context = _item_context(
        user, clubs or [], storages or [], categories or [], club_id=club_id,
        selected_category_id=category_id)
    parameters = await _parameters_with_values(
        token, context["selected_category_id"])

    return render(
        request, "item_form.html", user=user, active="items", mode="create",
        action="/app/items", item=None, parameters=parameters,
        current_values={}, statuses=ITEM_STATUSES, **context,
    )


@router.get("/app/items/options")
async def item_options_fragment(
    request: Request,
    club_id: Optional[int] = None,
    user: dict = Depends(auth.require_user),
):
    """HTMX fragment: categories and storages of the chosen club."""
    token = auth.session_token(request)
    _, clubs = await bff.get("/api/clubs/", token)
    _, storages = await bff.get("/api/storages/", token)
    _, categories = await bff.get("/api/categories/", token)

    context = _item_context(
        user, clubs or [], storages or [], categories or [], club_id=club_id)
    parameters = await _parameters_with_values(
        token, context["selected_category_id"])

    return render(
        request, "_item_options.html", parameters=parameters,
        current_values={}, **context,
    )


@router.get("/app/items/fields")
async def item_fields_fragment(
    request: Request,
    category_id: Optional[int] = None,
    user: dict = Depends(auth.require_user),
):
    """HTMX fragment: property inputs of the chosen category."""
    parameters = await _parameters_with_values(
        auth.session_token(request), category_id)
    return render(
        request, "_item_param_fields.html", parameters=parameters,
        current_values={},
    )


@router.get("/app/items/{item_id}/edit")
async def edit_item_page(
    request: Request,
    item_id: int,
    user: dict = Depends(auth.require_user),
):
    if not is_staff(user):
        return render(request, "tourist.html", user=user)

    token = auth.session_token(request)
    code, item = await bff.get(f"/api/items/{item_id}", token)
    if code != 200 or not isinstance(item, dict):
        return redirect("/app/items", error=bff.error_detail(item, "Вещь не найдена"))

    _, clubs = await bff.get("/api/clubs/", token)
    _, storages = await bff.get("/api/storages/", token)
    _, categories = await bff.get("/api/categories/", token)
    _, item_parameters = await bff.get(
        f"/api/item-parameters/item/{item_id}", token)

    context = _item_context(
        user, clubs or [], storages or [], categories or [],
        club_id=item["club_id"],
        selected_category_id=item["category_id"],
        selected_storage_id=item["storage_id"],
    )
    parameters = await _parameters_with_values(token, item["category_id"])

    current_values = {}
    for entry in item_parameters or []:
        current_values[entry["parameter_id"]] = {
            "value_id": entry.get("value_id"),
            "custom_value": entry.get("custom_value") or "",
        }

    return render(
        request, "item_form.html", user=user, active="items", mode="edit",
        action=f"/app/items/{item_id}", item=item, parameters=parameters,
        current_values=current_values, statuses=ITEM_STATUSES,
        club_name=next(
            (club["name"] for club in clubs or [] if club["id"] == item["club_id"]),
            "",
        ),
        **context,
    )


@router.post("/app/items")
async def create_item(
    request: Request,
    name: str = Form(...),
    category_id: int = Form(...),
    storage_id: int = Form(...),
    status: str = Form("available"),
    serial_number: str = Form(""),
    quantity: str = Form("1"),
    serial_numbers: str = Form(""),
    csrf_token: str = Form(""),
    user: dict = Depends(auth.require_user),
):
    if not auth.check_csrf(request, csrf_token):
        return csrf_error(request)
    if not is_staff(user):
        return redirect("/app/items", error="Недостаточно прав")

    base_name = name.strip()
    if not base_name:
        return redirect("/app/items/new", error="Введите название")

    count = form_int(quantity) or 1
    if count < 1 or count > 100:
        return redirect("/app/items/new",
                        error="Количество должно быть от 1 до 100")

    serials = [
        line.strip() for line in serial_numbers.replace("\r", "").split("\n")
        if line.strip()
    ]
    if count > 1 and len(serials) > count:
        return redirect(
            "/app/items/new",
            error="Серийных номеров больше, чем единиц в партии")

    if count == 1:
        entries = [{
            "name": base_name,
            "model": base_name,
            "category_id": category_id,
            "storage_id": storage_id,
            "status": status,
            "serial_number": serial_number.strip() or None,
        }]
    else:
        # Keep the generated unit names inside the 100-char API limit.
        suffix = f" №{count}"
        prefix = base_name[:max(1, 100 - len(suffix))].rstrip()
        entries = []
        for index in range(1, count + 1):
            entries.append({
                "name": f"{prefix} №{index}",
                "model": base_name[:100],
                "category_id": category_id,
                "storage_id": storage_id,
                "status": status,
                "serial_number": (serials[index - 1]
                                  if index <= len(serials) else None),
            })

    token = auth.session_token(request)
    status_code, data = await bff.post(
        "/api/items/batch", token, {"items": entries})
    if status_code != 201:
        return redirect("/app/items/new", error=bff.error_detail(data))

    created = data if isinstance(data, list) else []
    for item in created:
        item_id = item.get("id")
        for extra in await _parameter_payloads(request, token, category_id):
            await bff.post("/api/item-parameters/", token,
                           {"item_id": item_id, **extra})

    return redirect("/app/items",
                    ok="items_created" if count > 1 else "item_created")


@router.post("/app/items/{item_id}/duplicate")
async def duplicate_item(
    request: Request,
    item_id: int,
    quantity: str = Form("1"),
    next: str = Form("/app/items"),
    csrf_token: str = Form(""),
    user: dict = Depends(auth.require_user),
):
    target = safe_next(next)
    if not auth.check_csrf(request, csrf_token):
        return csrf_error(request)
    if not is_staff(user):
        return redirect("/app/items", error="Недостаточно прав")

    count = form_int(quantity) or 1
    if count < 1 or count > 100:
        return redirect(target, error="Количество должно быть от 1 до 100")

    status_code, data = await bff.post(
        f"/api/items/{item_id}/duplicate",
        auth.session_token(request), {"quantity": count})
    if status_code != 201:
        return redirect(target, error=bff.error_detail(data))
    return redirect(
        target, ok="item_duplicated" if count == 1 else "items_duplicated")


@router.post("/app/items/{item_id}/delete")
async def delete_item(
    request: Request,
    item_id: int,
    next: str = Form("/app/items"),
    csrf_token: str = Form(""),
    user: dict = Depends(auth.require_user),
):
    """Delete an item; the API allows this for the club leader only."""
    target = safe_next(next)
    if not auth.check_csrf(request, csrf_token):
        return csrf_error(request)
    if not is_staff(user):
        return redirect("/app/items", error="Недостаточно прав")

    status_code, data = await bff.delete(
        f"/api/items/{item_id}", auth.session_token(request))
    if status_code not in (200, 204):
        return redirect(target, error=bff.error_detail(data))
    return redirect(target, ok="item_deleted")


@router.post("/app/items/{item_id}")
async def update_item(
    request: Request,
    item_id: int,
    name: str = Form(...),
    model: str = Form(""),
    category_id: int = Form(...),
    status: str = Form("available"),
    serial_number: str = Form(""),
    csrf_token: str = Form(""),
    user: dict = Depends(auth.require_user),
):
    if not auth.check_csrf(request, csrf_token):
        return csrf_error(request)
    if not is_staff(user):
        return redirect("/app/items", error="Недостаточно прав")

    token = auth.session_token(request)
    payload = {
        "name": name.strip(),
        "model": model.strip() or name.strip(),
        "category_id": category_id,
        "status": status,
        "serial_number": serial_number.strip() or None,
    }
    status_code, data = await bff.put(
        f"/api/items/{item_id}", token, payload)
    if status_code != 200:
        return redirect(f"/app/items/{item_id}/edit",
                        error=bff.error_detail(data))

    # Properties are replaced as a set: the API has no per-value update.
    _, existing = await bff.get(
        f"/api/item-parameters/item/{item_id}", token)
    for entry in existing or []:
        await bff.delete(f"/api/item-parameters/{entry['id']}", token)
    for extra in await _parameter_payloads(request, token, category_id):
        await bff.post("/api/item-parameters/", token, {"item_id": item_id, **extra})

    return redirect(f"/app/items/{item_id}", ok="item_updated")


# ---------- item card ----------
@router.get("/app/items/{item_id}")
async def item_card_page(
    request: Request,
    item_id: int,
    user: dict = Depends(auth.require_user),
):
    if not is_staff(user):
        return render(request, "tourist.html", user=user)

    token = auth.session_token(request)
    code, item = await bff.get(f"/api/items/{item_id}", token)
    if code != 200 or not isinstance(item, dict):
        return redirect("/app/items", error=bff.error_detail(item, "Вещь не найдена"))

    results = await asyncio.gather(
        bff.get("/api/clubs/", token),
        bff.get("/api/storages/", token),
        bff.get("/api/categories/", token),
        bff.get(f"/api/item-parameters/item/{item_id}", token),
        bff.get("/api/parameters/", token),
        bff.get("/api/values/", token),
        bff.get(f"/api/item-photos/item/{item_id}", token),
        bff.get(f"/api/distributions/item/{item_id}", token),
        bff.get(f"/api/transfers/item/{item_id}", token),
        bff.get(f"/api/breakdowns/item/{item_id}", token),
        bff.get("/api/users/", token, limit=1000),
        bff.get("/api/media-assets/", token, club_id=item["club_id"],
                limit=1000),
    )
    (_, clubs), (_, storages), (_, categories), (_, item_parameters), \
        (_, parameters), (_, values), (_, photos), (_, distributions), \
        (_, transfers), (_, breakdowns), (_, users), (_, library_assets) = results

    parameter_names = {p["id"]: p["name"] for p in _as_list(parameters)}
    value_texts = {v["id"]: v["value"] for v in _as_list(values)}
    user_names = {u["id"]: fio(u) for u in _as_list(users)}
    category_rows = _as_list(categories)
    categories_by_id = {c["id"]: c for c in category_rows}

    def effective_standard_id(category_id):
        seen = set()
        while category_id and category_id not in seen:
            seen.add(category_id)
            category = categories_by_id.get(category_id)
            if category is None:
                return None
            if category.get("standard_asset_id"):
                return category["standard_asset_id"]
            category_id = category.get("parent_id")
        return None

    standard_asset_id = effective_standard_id(item["category_id"])
    standard_asset_ids = {
        category["standard_asset_id"]
        for category in category_rows
        if category.get("standard_asset_id")
    }
    photo_rows = sorted(_as_list(photos), key=lambda photo: photo["id"])
    photo_asset_ids = {
        photo.get("asset_id") for photo in photo_rows if photo.get("asset_id")
    }
    distributions = sorted(
        _as_list(distributions), key=lambda row: row["id"], reverse=True)
    active_distribution = next(
        (row for row in distributions
         if row.get("status") in ACTIVE_DISTRIBUTION_STATUSES), None)

    return render(
        request, "item_card.html", user=user, active="items",
        item=item,
        club_name=next(
            (club["name"] for club in _as_list(clubs)
             if club["id"] == item["club_id"]), ""),
        category_title=next(
            (category.get("title", "") for category in _as_list(categories)
             if category["id"] == item["category_id"]), ""),
        storage_name=next(
            (storage["name"] for storage in _as_list(storages)
             if storage["id"] == item["storage_id"]), ""),
        properties=_property_rows(
            _as_list(item_parameters), parameter_names, value_texts),
        photos=photo_rows,
        library_assets=_as_list(library_assets),
        standard_asset_id=standard_asset_id,
        standard_asset_ids=standard_asset_ids,
        photo_asset_ids=photo_asset_ids,
        active_distribution=active_distribution,
        distributions=distributions,
        transfers=sorted(
            _as_list(transfers), key=lambda row: row["id"], reverse=True),
        breakdowns=sorted(
            _as_list(breakdowns), key=lambda row: row["id"], reverse=True),
        user_names=user_names,
        storage_names={
            storage["id"]: storage["name"] for storage in _as_list(storages)},
        max_photo_mb=config.PHOTO_MAX_MB,
        max_photos=config.PHOTO_MAX_PER_ITEM,
    )


@router.post("/app/items/{item_id}/photos")
async def upload_item_photo(
    request: Request,
    item_id: int,
    file: UploadFile = File(...),
    csrf_token: str = Form(""),
    user: dict = Depends(auth.require_user),
):
    if not auth.check_csrf(request, csrf_token):
        return csrf_error(request)
    if not is_staff(user):
        return redirect(f"/app/items/{item_id}", error="Недостаточно прав")

    limit = config.PHOTO_MAX_MB * 1024 * 1024
    if (getattr(file, "size", None) or 0) > limit:
        return redirect(f"/app/items/{item_id}", error="Фото слишком большое")

    data = await file.read()
    status, payload = await bff.post_files(
        f"/api/item-photos/item/{item_id}",
        auth.session_token(request),
        {"file": (file.filename or "photo", data,
                  file.content_type or "application/octet-stream")},
    )
    if status != 201:
        return redirect(f"/app/items/{item_id}", error=bff.error_detail(payload))
    return redirect(f"/app/items/{item_id}", ok="photo_added")


@router.post("/app/items/{item_id}/photos/from-asset")
async def attach_item_photo_from_asset(
    request: Request,
    item_id: int,
    asset_id: int = Form(...),
    csrf_token: str = Form(""),
    user: dict = Depends(auth.require_user),
):
    """Attach a photo that already lives in the club library."""
    if not auth.check_csrf(request, csrf_token):
        return csrf_error(request)
    if not is_staff(user):
        return redirect(f"/app/items/{item_id}", error="Недостаточно прав")

    status, payload = await bff.post(
        f"/api/item-photos/item/{item_id}/from-asset",
        auth.session_token(request), {"asset_id": asset_id})
    if status != 201:
        return redirect(f"/app/items/{item_id}", error=bff.error_detail(payload))
    return redirect(f"/app/items/{item_id}", ok="photo_attached")


@router.post("/app/items/{item_id}/photos/{photo_id}/delete")
async def delete_item_photo(
    request: Request,
    item_id: int,
    photo_id: int,
    csrf_token: str = Form(""),
    user: dict = Depends(auth.require_user),
):
    if not auth.check_csrf(request, csrf_token):
        return csrf_error(request)
    if not is_staff(user):
        return redirect(f"/app/items/{item_id}", error="Недостаточно прав")

    status, payload = await bff.delete(
        f"/api/item-photos/{photo_id}", auth.session_token(request))
    if status not in (200, 204):
        return redirect(f"/app/items/{item_id}", error=bff.error_detail(payload))
    return redirect(f"/app/items/{item_id}", ok="photo_deleted")


@router.get("/app/items/{item_id}/photos/{photo_id}/file")
async def item_photo_file(
    request: Request,
    item_id: int,
    photo_id: int,
    user: dict = Depends(auth.require_user),
):
    """Proxy the image so the session cookie (not a public URL) grants access."""
    status, content, content_type = await bff.get_bytes(
        f"/api/item-photos/{photo_id}/file", auth.session_token(request))
    if status != 200:
        return Response(status_code=status)
    return Response(
        content=content,
        media_type=content_type,
        headers={
            "Cache-Control": "private, max-age=300",
            "X-Content-Type-Options": "nosniff",
        },
    )
