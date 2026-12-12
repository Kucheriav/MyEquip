"""Catalog: storages, categories and their properties."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import Response

from app.config import config
from app.web import auth, bff
from app.web.common import (
    PARAM_TYPES, PARAM_TYPE_LABELS, csrf_error, form_int, is_staff, led_clubs,
    render, redirect,
)

router = APIRouter(include_in_schema=False)


def _led_club_list(user: dict, clubs: list) -> list:
    led_ids = set(led_clubs(user))
    return [club for club in clubs if club["id"] in led_ids]


async def _upload_library_photo(
    token: str, club_id: int, file: UploadFile
) -> tuple[int, object]:
    """Send a chosen file to the shared library and return the new asset."""
    limit = config.PHOTO_MAX_MB * 1024 * 1024
    if (getattr(file, "size", None) or 0) > limit:
        return 413, {"detail": "Photo is too large"}
    data = await file.read()
    return await bff.post_files(
        "/api/media-assets/",
        token,
        {"file": (file.filename or "photo", data,
                  file.content_type or "application/octet-stream")},
        data={"club_id": club_id},
    )


@router.get("/app/media-assets/{asset_id}/file")
async def media_asset_file(
    request: Request,
    asset_id: int,
    user: dict = Depends(auth.require_user),
):
    """Proxy a library image so the session cookie grants access."""
    status, content, content_type = await bff.get_bytes(
        f"/api/media-assets/{asset_id}/file", auth.session_token(request))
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


# ---------- storages ----------
@router.get("/app/storages")
async def storages_page(
    request: Request,
    user: dict = Depends(auth.require_user),
):
    if not is_staff(user):
        return render(request, "tourist.html", user=user)

    token = auth.session_token(request)
    code, storages = await bff.get("/api/storages/", token)
    _, clubs = await bff.get("/api/clubs/", token)

    storages = storages if isinstance(storages, list) else []
    clubs = clubs if isinstance(clubs, list) else []
    club_names = {club["id"]: club["name"] for club in clubs}
    led_ids = set(led_clubs(user))

    rows = [
        {**storage, "club_name": club_names.get(storage["club_id"], "")}
        for storage in storages
    ]

    return render(
        request, "storages.html", user=user, active="storages",
        rows=rows, clubs=_led_club_list(user, clubs), led_ids=led_ids,
        api_error=bff.error_detail(storages) if code >= 400 else None,
    )


@router.post("/app/storages")
async def create_storage(
    request: Request,
    club_id: int = Form(...),
    name: str = Form(...),
    address: str = Form(""),
    csrf_token: str = Form(""),
    user: dict = Depends(auth.require_user),
):
    if not auth.check_csrf(request, csrf_token):
        return csrf_error(request)
    if not is_staff(user):
        return redirect("/app/storages", error="Недостаточно прав")

    if not name.strip():
        return redirect("/app/storages", error="Укажите название склада")

    payload = {"name": name.strip(), "club_id": club_id}
    if address.strip():
        payload["address"] = address.strip()

    status, data = await bff.post(
        "/api/storages/", auth.session_token(request), payload)
    if status != 201:
        return redirect("/app/storages", error=bff.error_detail(data))
    return redirect("/app/storages", ok="storage_created")


# ---------- categories ----------
def _group_values(values: list) -> dict[int, list[dict]]:
    grouped: dict[int, list[dict]] = {}
    for value in values or []:
        grouped.setdefault(value["parameter_id"], []).append(value)
    return grouped


async def _category_parameters(token: str, category_id: int,
                               values: list) -> list:
    """Effective parameters with their predefined values grouped in."""
    _, parameters = await bff.get(
        f"/api/categories/{category_id}/parameters", token)
    values_by_parameter = _group_values(values)

    result = []
    for parameter in parameters or []:
        result.append({
            **parameter,
            "variants": values_by_parameter.get(parameter["id"], []),
            "type_label": PARAM_TYPE_LABELS.get(parameter.get("param_type"),
                                                parameter.get("param_type", "")),
        })
    return result


# Every item already has these columns, so they are not properties: they
# are listed first, read-only, to stop people from creating duplicates.
BUILTIN_ITEM_FIELDS = (
    ("Наименование", "Текст"),
    ("Серийный номер", "Текст"),
    ("Статус", "Список"),
    ("Клуб", "Справочник"),
    ("Категория", "Справочник"),
    ("Склад", "Справочник"),
)


def _parameter_catalog(parameters: list, values: list) -> list:
    """Every reusable property, with a readable type and its variants.

    Properties are global: a name entered in one category may already
    exist in another one. The page lists this catalog so a leader can
    see and attach an existing property instead of typing its name
    blindly and wondering where it came from.
    """
    values_by_parameter = _group_values(values)
    return [
        {
            "id": parameter["id"],
            "name": parameter.get("name", ""),
            "type_label": PARAM_TYPE_LABELS.get(
                parameter.get("param_type"), parameter.get("param_type", "")),
            "variants": [
                value["value"]
                for value in values_by_parameter.get(parameter["id"], [])
            ],
        }
        for parameter in parameters or []
    ]


def _builtin_catalog() -> list:
    return [
        {
            "id": None,
            "name": name,
            "type_label": type_label,
            "variants": [],
            "status": "builtin",
        }
        for name, type_label in BUILTIN_ITEM_FIELDS
    ]


@router.get("/app/categories")
async def categories_page(
    request: Request,
    user: dict = Depends(auth.require_user),
    category_id: Optional[int] = None,
):
    if not is_staff(user):
        return render(request, "tourist.html", user=user)

    token = auth.session_token(request)
    _, clubs = await bff.get("/api/clubs/", token)
    code, categories = await bff.get("/api/categories/", token)
    _, all_parameters = await bff.get("/api/parameters/", token, limit=1000)
    _, all_values = await bff.get("/api/values/", token, limit=1000)
    _, library_assets = await bff.get(
        "/api/media-assets/", token, limit=1000)

    clubs = clubs if isinstance(clubs, list) else []
    categories = categories if isinstance(categories, list) else []
    all_parameters = all_parameters if isinstance(all_parameters, list) else []
    all_values = all_values if isinstance(all_values, list) else []
    library_assets = (
        library_assets if isinstance(library_assets, list) else [])
    club_names = {club["id"]: club["name"] for club in clubs}
    titles = {category["id"]: category.get("title", "") for category in categories}
    categories_by_id = {
        category["id"]: category for category in categories}
    assets_by_id = {asset["id"]: asset for asset in library_assets}

    def effective_standard(category_id):
        """(asset id, category id that owns it) up the parent chain."""
        seen = set()
        while category_id and category_id not in seen:
            seen.add(category_id)
            category = categories_by_id.get(category_id)
            if category is None:
                return None, None
            if category.get("standard_asset_id"):
                return category["standard_asset_id"], category["id"]
            category_id = category.get("parent_id")
        return None, None

    selected = category_id
    if selected not in titles:
        selected = categories[0]["id"] if categories else None
    selected_category = next(
        (category for category in categories if category["id"] == selected), None)
    parameters = (await _category_parameters(token, selected, all_values)
                  if selected else [])
    selected_asset_id, selected_owner_id = effective_standard(selected)
    selected_standard = assets_by_id.get(selected_asset_id)

    effective = {parameter["id"]: parameter for parameter in parameters}
    catalog = _parameter_catalog(all_parameters, all_values)
    status_order = {"attached": 0, "inherited": 1, "free": 2}
    for entry in catalog:
        current = effective.get(entry["id"])
        if current is None:
            entry["status"] = "free"
        elif current.get("inherited"):
            entry["status"] = "inherited"
        else:
            entry["status"] = "attached"
    # The category's own properties come first, then inherited ones, then
    # the rest of the global catalog: one list instead of two tables.
    catalog.sort(key=lambda entry: (status_order[entry["status"]],
                                    entry["name"].lower()))
    # Built-in item columns are not properties and stay on top in a fixed
    # order (name, serial number, status...) with no actions.
    catalog = _builtin_catalog() + catalog

    rows = [
        {
            **category,
            "club_name": club_names.get(category["club_id"], ""),
            "parent_title": titles.get(category.get("parent_id"), "") or "—",
            "standard_asset": assets_by_id.get(
                category.get("standard_asset_id")),
        }
        for category in categories
    ]

    return render(
        request, "categories.html", user=user, active="categories",
        rows=rows, categories=categories, clubs=_led_club_list(user, clubs),
        club_names=club_names, led_ids=set(led_clubs(user)),
        selected_category_id=selected, selected_title=titles.get(selected, ""),
        selected_club_id=(
            selected_category["club_id"] if selected_category else None),
        parameters=parameters, catalog=catalog, param_types=PARAM_TYPES,
        library_assets=library_assets, selected_standard=selected_standard,
        selected_standard_owner=titles.get(selected_owner_id, ""),
        selected_has_own_standard=bool(
            selected_category and selected_category.get("standard_asset_id")),
        max_photo_mb=config.PHOTO_MAX_MB,
        api_error=bff.error_detail(categories) if code >= 400 else None,
    )


@router.post("/app/categories")
async def create_category(
    request: Request,
    club_id: int = Form(...),
    title: str = Form(...),
    parent_id: str = Form(""),
    standard_asset_id: str = Form(""),
    standard_file: Optional[UploadFile] = File(None),
    csrf_token: str = Form(""),
    user: dict = Depends(auth.require_user),
):
    if not auth.check_csrf(request, csrf_token):
        return csrf_error(request)
    if not is_staff(user):
        return redirect("/app/categories", error="Недостаточно прав")

    if not title.strip():
        return redirect("/app/categories", error="Укажите название категории")

    token = auth.session_token(request)
    payload = {"title": title.strip(), "club_id": club_id}
    parent = form_int(parent_id)
    if parent is not None:
        payload["parent_id"] = parent
    chosen_asset = form_int(standard_asset_id)
    if chosen_asset is not None:
        payload["standard_asset_id"] = chosen_asset

    status, data = await bff.post("/api/categories/", token, payload)
    if status != 201:
        return redirect("/app/categories", error=bff.error_detail(data))

    category_id = data.get("id") if isinstance(data, dict) else None
    if standard_file is not None and standard_file.filename:
        upload_status, asset = await _upload_library_photo(
            token, club_id, standard_file)
        if upload_status != 201:
            return redirect("/app/categories", category_id=category_id,
                            error=bff.error_detail(asset))
        put_status, updated = await bff.put(
            f"/api/categories/{category_id}", token,
            {"standard_asset_id": asset["id"]})
        if put_status != 200:
            return redirect("/app/categories", category_id=category_id,
                            error=bff.error_detail(updated))

    return redirect("/app/categories", category_id=category_id,
                    ok="category_created")


@router.post("/app/categories/{category_id}/standard-photo")
async def set_category_standard_photo(
    request: Request,
    category_id: int,
    asset_id: str = Form(""),
    clear: str = Form(""),
    file: Optional[UploadFile] = File(None),
    csrf_token: str = Form(""),
    user: dict = Depends(auth.require_user),
):
    """Change or clear the category's own standard photo.

    A chosen library photo and an uploaded file are both accepted; the file
    wins when both are sent. An empty standard means the category inherits
    the nearest parent's photo.
    """
    if not auth.check_csrf(request, csrf_token):
        return csrf_error(request)
    if not is_staff(user):
        return redirect("/app/categories", category_id=category_id,
                        error="Недостаточно прав")

    token = auth.session_token(request)
    category = await _led_category(token, user, category_id)
    if category is None:
        return redirect("/app/categories", category_id=category_id,
                        error="Недостаточно прав")

    if clear:
        status, data = await bff.put(
            f"/api/categories/{category_id}", token,
            {"standard_asset_id": None})
    elif file is not None and file.filename:
        upload_status, asset = await _upload_library_photo(
            token, category["club_id"], file)
        if upload_status != 201:
            return redirect("/app/categories", category_id=category_id,
                            error=bff.error_detail(asset))
        status, data = await bff.put(
            f"/api/categories/{category_id}", token,
            {"standard_asset_id": asset["id"]})
    else:
        chosen_asset = form_int(asset_id)
        if chosen_asset is None:
            return redirect("/app/categories", category_id=category_id,
                            error="Выберите фото из библиотеки или загрузите файл")
        status, data = await bff.put(
            f"/api/categories/{category_id}", token,
            {"standard_asset_id": chosen_asset})

    if status != 200:
        return redirect("/app/categories", category_id=category_id,
                        error=bff.error_detail(data))
    return redirect("/app/categories", category_id=category_id,
                    ok="category_photo_saved")


@router.post("/app/categories/{category_id}/parameters")
async def attach_parameter(
    request: Request,
    category_id: int,
    name: str = Form(""),
    param_type: str = Form("str"),
    variants: str = Form(""),
    parameter_id: str = Form(""),
    csrf_token: str = Form(""),
    user: dict = Depends(auth.require_user),
):
    if not auth.check_csrf(request, csrf_token):
        return csrf_error(request)
    if not is_staff(user):
        return redirect("/app/categories", category_id=category_id,
                        error="Недостаточно прав")

    token = auth.session_token(request)

    # The catalog on the page attaches an existing property by its id:
    # no name guessing and no duplicate names.
    chosen = form_int(parameter_id)
    if chosen is not None:
        status, data = await bff.post(
            f"/api/categories/{category_id}/parameters", token,
            {"parameter_id": chosen})
        if status not in (200, 201):
            return redirect("/app/categories", category_id=category_id,
                            error=bff.error_detail(data))
        return redirect("/app/categories", category_id=category_id,
                        ok="parameter_attached")

    if not name.strip():
        return redirect("/app/categories", category_id=category_id,
                        error="Введите название свойства")
    if param_type not in dict(PARAM_TYPES):
        return redirect("/app/categories", category_id=category_id,
                        error="Неизвестный тип свойства")

    # Reuse a parameter with the same name; create it (with its variants)
    # only when it does not exist yet - same rule as the desktop client.
    _, parameters = await bff.get("/api/parameters/", token, limit=1000)
    existing = next(
        (p for p in parameters or [] if p["name"].lower() == name.strip().lower()),
        None,
    )

    if existing is None:
        status, data = await bff.post(
            "/api/parameters/", token,
            {"name": name.strip(), "param_type": param_type})
        if status != 201:
            return redirect("/app/categories", category_id=category_id,
                            error=bff.error_detail(data))
        existing = data
        for variant in [v.strip() for v in variants.split(",") if v.strip()]:
            await bff.post("/api/values/", token,
                           {"value": variant, "parameter_id": existing["id"]})

    status, data = await bff.post(
        f"/api/categories/{category_id}/parameters", token,
        {"parameter_id": existing["id"]})
    if status not in (200, 201):
        return redirect("/app/categories", category_id=category_id,
                        error=bff.error_detail(data))
    return redirect("/app/categories", category_id=category_id,
                    ok="parameter_attached")


async def _led_category(token: str, user: dict, category_id: int) -> Optional[dict]:
    """The category when the user leads its club (edit rights), else None."""
    _, categories = await bff.get("/api/categories/", token)
    category = next(
        (entry for entry in categories or [] if entry.get("id") == category_id),
        None)
    if category is None or category["club_id"] not in set(led_clubs(user)):
        return None
    return category


@router.get("/app/categories/{category_id}/parameters/{parameter_id}/edit")
async def edit_parameter_page(
    request: Request,
    category_id: int,
    parameter_id: int,
    user: dict = Depends(auth.require_user),
):
    if not is_staff(user):
        return render(request, "tourist.html", user=user)

    token = auth.session_token(request)
    category = await _led_category(token, user, category_id)
    if category is None:
        return redirect("/app/categories", category_id=category_id,
                        error="Недостаточно прав")

    code, parameter = await bff.get(f"/api/parameters/{parameter_id}", token)
    if code != 200 or not isinstance(parameter, dict):
        return redirect("/app/categories", category_id=category_id,
                        error=bff.error_detail(parameter, "Свойство не найдено"))

    _, values = await bff.get(f"/api/values/parameter/{parameter_id}", token)
    return render(
        request, "parameter_edit.html", user=user, active="categories",
        category_id=category_id, category_title=category.get("title", ""),
        parameter=parameter,
        action=f"/app/categories/{category_id}/parameters/{parameter_id}/edit",
        cancel_href=f"/app/categories?category_id={category_id}",
        variants=", ".join(value["value"] for value in values or []),
        type_label=PARAM_TYPE_LABELS.get(
            parameter.get("param_type"), parameter.get("param_type", "")),
    )


async def _save_parameter(token: str, parameter_id: int, name: str,
                          variants: str) -> tuple[Optional[str], list[str]]:
    """Rename a global property and sync its variants.

    Returns ``(error, skipped)``: a user-facing error, or the variants
    kept because items already use them. The type is never changed: its
    values are already stored, and text -> number would break items.
    """
    clean_name = name.strip()
    if not clean_name:
        return "Введите название свойства", []

    # Names are reused globally: renaming to a name that already exists
    # would create two identical properties.
    _, all_parameters = await bff.get("/api/parameters/", token, limit=1000)
    duplicate = next(
        (item for item in all_parameters or []
         if item["id"] != parameter_id
         and item["name"].strip().lower() == clean_name.lower()),
        None,
    )
    if duplicate is not None:
        return (f"Свойство «{duplicate['name']}» уже существует — "
                "привяжите его к категории"), []

    status, data = await bff.put(
        f"/api/parameters/{parameter_id}", token, {"name": clean_name})
    if status != 200:
        return bff.error_detail(data), []

    # Variants are global too: add new ones, drop unused old ones. A value
    # used by an item is kept so no item loses its value.
    _, current_values = await bff.get(
        f"/api/values/parameter/{parameter_id}", token)
    _, usages = await bff.get(
        f"/api/item-parameters/parameter/{parameter_id}", token, limit=1000)
    used_ids = {entry.get("value_id") for entry in usages or []
                if entry.get("value_id") is not None}

    desired: list[str] = []
    for variant in variants.split(","):
        text = variant.strip()
        if text and text.lower() not in {item.lower() for item in desired}:
            desired.append(text)
    desired_lower = {item.lower() for item in desired}

    skipped: list[str] = []
    for value in current_values or []:
        if value["value"].strip().lower() in desired_lower:
            continue
        if value["id"] in used_ids:
            skipped.append(value["value"])
            continue
        delete_status, _ = await bff.delete(
            f"/api/values/{value['id']}", token)
        if delete_status not in (200, 204):
            skipped.append(value["value"])

    existing_lower = {value["value"].strip().lower()
                      for value in current_values or []}
    for text in desired:
        if text.lower() in existing_lower:
            continue
        add_status, add_data = await bff.post(
            "/api/values/", token,
            {"value": text, "parameter_id": parameter_id})
        if add_status != 201:
            return bff.error_detail(add_data), skipped

    return None, skipped


@router.post("/app/categories/{category_id}/parameters/{parameter_id}/edit")
async def update_parameter(
    request: Request,
    category_id: int,
    parameter_id: int,
    name: str = Form(""),
    variants: str = Form(""),
    csrf_token: str = Form(""),
    user: dict = Depends(auth.require_user),
):
    if not auth.check_csrf(request, csrf_token):
        return csrf_error(request)
    if not is_staff(user):
        return redirect("/app/categories", category_id=category_id,
                        error="Недостаточно прав")

    token = auth.session_token(request)
    if await _led_category(token, user, category_id) is None:
        return redirect("/app/categories", category_id=category_id,
                        error="Недостаточно прав")

    error, skipped = await _save_parameter(token, parameter_id, name, variants)
    if error:
        return redirect("/app/categories", category_id=category_id,
                        error=error)
    if skipped:
        return redirect(
            "/app/categories", category_id=category_id, ok="parameter_updated",
            error="Значения используются вещами и оставлены: " + ", ".join(skipped))
    return redirect("/app/categories", category_id=category_id,
                    ok="parameter_updated")


# ---------- global property registry ----------
def _as_list(payload) -> list:
    return payload if isinstance(payload, list) else []


def _can_manage_properties(user: dict) -> bool:
    return bool(led_clubs(user)) or user.get("role") == "leader"


@router.get("/app/properties")
async def properties_page(
    request: Request,
    q: str = "",
    user: dict = Depends(auth.require_user),
):
    if not is_staff(user):
        return render(request, "tourist.html", user=user)

    token = auth.session_token(request)
    _, parameters = await bff.get("/api/parameters/", token, limit=1000)
    _, usage = await bff.get("/api/parameters/usage", token)
    _, values = await bff.get("/api/values/", token, limit=1000)
    usage_by_id = {
        entry.get("parameter_id"): entry for entry in _as_list(usage)
    }
    variants_by_parameter: dict[int, list[str]] = {}
    for value in _as_list(values):
        variants_by_parameter.setdefault(
            value["parameter_id"], []).append(value["value"])

    rows = []
    for parameter in _as_list(parameters):
        counts = usage_by_id.get(parameter["id"], {})
        rows.append({
            **parameter,
            "type_label": PARAM_TYPE_LABELS.get(
                parameter.get("param_type"), parameter.get("param_type", "")),
            "variants": variants_by_parameter.get(parameter["id"], []),
            # Explicit names: plain "items" would be shadowed by dict.items
            # inside the template and render the method instead of a count.
            "category_count": int(counts.get("categories") or 0),
            "item_count": int(counts.get("items") or 0),
        })

    query = q.strip().lower()
    if query:
        rows = [row for row in rows if query in row["name"].lower()]
    rows.sort(key=lambda row: row["name"].lower())

    return render(
        request, "properties.html", user=user, active="properties",
        rows=rows, q=q, can_manage=_can_manage_properties(user),
    )


@router.get("/app/properties/{parameter_id}/edit")
async def edit_property_page(
    request: Request,
    parameter_id: int,
    user: dict = Depends(auth.require_user),
):
    if not is_staff(user):
        return render(request, "tourist.html", user=user)
    if not _can_manage_properties(user):
        return redirect("/app/properties", error="Недостаточно прав")

    token = auth.session_token(request)
    code, parameter = await bff.get(f"/api/parameters/{parameter_id}", token)
    if code != 200 or not isinstance(parameter, dict):
        return redirect("/app/properties",
                        error=bff.error_detail(parameter, "Свойство не найдено"))

    _, values = await bff.get(f"/api/values/parameter/{parameter_id}", token)
    return render(
        request, "parameter_edit.html", user=user, active="properties",
        parameter=parameter, category_title=None,
        action=f"/app/properties/{parameter_id}/edit",
        cancel_href="/app/properties",
        variants=", ".join(value["value"] for value in values or []),
        type_label=PARAM_TYPE_LABELS.get(
            parameter.get("param_type"), parameter.get("param_type", "")),
    )


@router.post("/app/properties/{parameter_id}/edit")
async def update_property(
    request: Request,
    parameter_id: int,
    name: str = Form(""),
    variants: str = Form(""),
    csrf_token: str = Form(""),
    user: dict = Depends(auth.require_user),
):
    if not auth.check_csrf(request, csrf_token):
        return csrf_error(request)
    if not _can_manage_properties(user):
        return redirect("/app/properties", error="Недостаточно прав")

    error, skipped = await _save_parameter(
        auth.session_token(request), parameter_id, name, variants)
    if error:
        return redirect("/app/properties", error=error)
    if skipped:
        return redirect(
            "/app/properties", ok="parameter_updated",
            error="Значения используются вещами и оставлены: " + ", ".join(skipped))
    return redirect("/app/properties", ok="parameter_updated")


@router.post("/app/properties/{parameter_id}/delete")
async def delete_property(
    request: Request,
    parameter_id: int,
    csrf_token: str = Form(""),
    user: dict = Depends(auth.require_user),
):
    if not auth.check_csrf(request, csrf_token):
        return csrf_error(request)
    if not _can_manage_properties(user):
        return redirect("/app/properties", error="Недостаточно прав")

    status, data = await bff.delete(
        f"/api/parameters/{parameter_id}", auth.session_token(request))
    if status not in (200, 204):
        return redirect("/app/properties", error=bff.error_detail(data))
    return redirect("/app/properties", ok="property_deleted")


@router.post("/app/categories/{category_id}/parameters/{parameter_id}/detach")
async def detach_parameter(
    request: Request,
    category_id: int,
    parameter_id: int,
    csrf_token: str = Form(""),
    user: dict = Depends(auth.require_user),
):
    if not auth.check_csrf(request, csrf_token):
        return csrf_error(request)
    if not is_staff(user):
        return redirect("/app/categories", category_id=category_id,
                        error="Недостаточно прав")

    status, data = await bff.delete(
        f"/api/categories/{category_id}/parameters/{parameter_id}",
        auth.session_token(request))
    if status != 204:
        return redirect("/app/categories", category_id=category_id,
                        error=bff.error_detail(data))
    return redirect("/app/categories", category_id=category_id,
                    ok="parameter_detached")
