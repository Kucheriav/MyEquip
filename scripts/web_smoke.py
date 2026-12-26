"""Smoke test for the web UI (vertical slice).

Run against a freshly created empty database with the server started on
a non-default port, exactly like scripts/smoke_test.py:

    $env:DB_NAME='my_equip_test'
    .\\.venv\\Scripts\\python.exe -m uvicorn app.main:app --port 8001
    .\\.venv\\Scripts\\python.exe scripts/web_smoke.py http://127.0.0.1:8001

Checks the browser flow (login by cookie, issue, accept) and that the
forms cannot override the "executor is the logged-in user" rule.
"""
import sys
import os
import base64
import csv
import io
import re
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import requests

BASE_URL = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
STAMP = str(int(__import__("time").time()))
INVITE_FILE = Path(__file__).resolve().parent.parent / "invite_code.txt"

FAILURES = []


def check(name, condition, details=""):
    if condition:
        print(f"PASS  {name}")
    else:
        print(f"FAIL  {name}" + (f": {details}" if details else ""))
        FAILURES.append(name)
    return condition


def expect(name, response, status):
    return check(name, response.status_code == status,
                 f"got {response.status_code}, expected {status}: {response.text[:200]}")


def main():
    if not INVITE_FILE.exists():
        print(f"No {INVITE_FILE.name}: run this against an empty database")
        return 2
    invite = INVITE_FILE.read_text(encoding="utf-8").splitlines()[1].strip()

    leader_phone = f"+7999{STAMP[-7:]}"
    leader_password = "Web-pass1"
    api = requests.Session()

    # ---------- 1. API setup: leader, club, storages, category, item, tourist ----------
    expect("leader registers with the bootstrap invite", api.post(
        f"{BASE_URL}/api/auth/register", json={
            "name": "Веб", "surname": "Лидер", "phone": leader_phone,
            "password": leader_password, "invite_code": invite,
        }), 201)

    login = api.post(f"{BASE_URL}/api/auth/login",
                     json={"login": leader_phone, "password": leader_password})
    expect("leader logs in through the API", login, 200)
    token = login.json()["access_token"]
    auth = {"Authorization": f"Bearer {token}"}
    me = api.get(f"{BASE_URL}/api/auth/me", headers=auth).json()
    leader_id = me["id"]

    club = api.post(f"{BASE_URL}/api/clubs/", headers=auth,
                    json={"name": f"web-club-{STAMP}"}).json()
    club_id = club["id"]
    storage1 = api.post(f"{BASE_URL}/api/storages/", headers=auth,
                        json={"name": "Веб-склад 1", "club_id": club_id}).json()
    storage2 = api.post(f"{BASE_URL}/api/storages/", headers=auth,
                        json={"name": "Веб-склад 2", "club_id": club_id}).json()
    category = api.post(f"{BASE_URL}/api/categories/", headers=auth,
                        json={"title": "Веб-категория", "club_id": club_id}).json()
    item = api.post(f"{BASE_URL}/api/items/", headers=auth, json={
        "name": "Веб-рюкзак", "category_id": category["id"],
        "storage_id": storage1["id"],
    }).json()
    item_id = item["id"]

    tourist = api.post(f"{BASE_URL}/api/users/", headers=auth, json={
        "name": "Турист", "surname": "Вебов", "phone": f"+7888{STAMP[-7:]}",
        "club_id": club_id,
    }).json()
    tourist_id = tourist["id"]

    # ---------- 2. Browser session ----------
    browser = requests.Session()
    anonymous = requests.Session()

    redirect = anonymous.get(f"{BASE_URL}/app/items", allow_redirects=False)
    check("anonymous page redirects to /login",
          redirect.status_code == 303 and "/login" in redirect.headers.get("location", ""),
          f"{redirect.status_code} {redirect.headers.get('location')}")

    root = anonymous.get(f"{BASE_URL}/", allow_redirects=False)
    check("the site root leads into the web app",
          root.status_code == 303
          and root.headers.get("location", "").endswith("/app/items"),
          f"{root.status_code} {root.headers.get('location')}")

    anon_export = anonymous.get(
        f"{BASE_URL}/app/items/export", allow_redirects=False)
    check("anonymous export redirects to /login",
          anon_export.status_code == 303
          and "/login" in anon_export.headers.get("location", ""),
          f"{anon_export.status_code} {anon_export.headers.get('location')}")

    api_banner = anonymous.get(f"{BASE_URL}/api")
    check("the API banner is served from /api",
          api_banner.status_code == 200
          and api_banner.json().get("docs") == "/docs",
          f"{api_banner.status_code} {api_banner.text[:120]}")

    page = anonymous.get(f"{BASE_URL}/login")
    expect("login page renders", page, 200)
    check("login page has the form", 'action="/login"' in page.text, page.text[:200])

    form_login = browser.post(f"{BASE_URL}/login", allow_redirects=False, data={
        "login": leader_phone, "password": leader_password, "next": "/app/items",
    })
    check("web login sets a session cookie and redirects",
          form_login.status_code == 303
          and "myequip_session" in browser.cookies
          and "myequip_csrf" in browser.cookies,
          f"{form_login.status_code} cookies={list(browser.cookies.keys())}")

    csrf = browser.cookies.get("myequip_csrf")

    items_page = browser.get(f"{BASE_URL}/app/items", params={"view": "units"})
    expect("items page renders", items_page, 200)
    check("items page lists the item", "Веб-рюкзак" in items_page.text)
    check("items page shows a Russian status", "Доступен" in items_page.text)
    check("navigation shows the logged-in leader",
          "Лидер Веб" in items_page.text and "Руководитель" in items_page.text)
    check("static assets are served", browser.get(f"{BASE_URL}/static/app.css").status_code == 200)

    chips_page = browser.get(f"{BASE_URL}/app/items")
    check("model chips are rendered above the unit table",
          'class="model-chip"' in chips_page.text
          and 'data-table-filter="items-units"' in chips_page.text
          and "доступно" in chips_page.text,
          chips_page.text[:300])

    empty_filters = browser.get(f"{BASE_URL}/app/items", params={
        "q": "", "club_id": "", "storage_id": storage1["id"],
        "status": "",
    })
    check("empty select values do not break the equipment filters",
          empty_filters.status_code == 200 and "Веб-рюкзак" in empty_filters.text,
          f"{empty_filters.status_code} {empty_filters.text[:200]}")

    empty_export = browser.get(f"{BASE_URL}/app/items/export", params={
        "format": "csv", "club_id": "", "storage_id": ""})
    check("empty select values do not break the equipment export",
          empty_export.status_code == 200 and "Веб-рюкзак" in empty_export.text,
          f"{empty_export.status_code} {empty_export.text[:200]}")

    # ---------- 3. Issue exact units from the equipment list ----------
    dist_page = browser.get(f"{BASE_URL}/app/distributions")
    expect("distributions page renders", dist_page, 200)
    check("active issues are the default distributions view",
          "Выдано сейчас:" in dist_page.text
          and 'class="tab active" href="/app/distributions"' in dist_page.text)
    check("the journal links to the equipment list for issuing",
          'href="/app/items"' in dist_page.text,
          dist_page.text[:400])
    check("the old bulk issue form is gone from the journal",
          'name="group"' not in dist_page.text,
          dist_page.text[:400])

    fragment = browser.get(f"{BASE_URL}/app/distributions/getters", params={"item_id": item_id})
    check("HTMX getter fragment returns the club member",
          fragment.status_code == 200 and "Турист" in fragment.text,
          fragment.text[:200])

    issue_page = browser.get(
        f"{BASE_URL}/app/items", params={"status": "available"})
    expect("equipment list renders for issuing", issue_page, 200)
    check("the list offers exact-unit issue controls",
          'class="issue-check"' in issue_page.text
          and "Выдать отмеченные" in issue_page.text
          and "issue-dialog" in issue_page.text,
          issue_page.text[:400])
    check("the list shows who holds each unit and until when",
          "<th>У кого</th>" in issue_page.text
          and "<th>Вернуть до</th>" in issue_page.text)
    default_items_page = browser.get(f"{BASE_URL}/app/items")
    check("equipment opens in the exact-unit view",
          'data-table-tools="items-units"' in default_items_page.text
          and "Сводка по моделям" not in default_items_page.text)

    # A duplicated item_id must not issue the same unit twice.
    issued = browser.post(f"{BASE_URL}/app/distributions/units", allow_redirects=False, data={
        "item_id": [item_id, item_id],
        "getter_id": tourist_id,
        "expiration_date": (date.today() + timedelta(days=7)).isoformat(),
        "comment": "веб-выдача поштучно",
        "next": "/app/items",
        "csrf_token": csrf,
        # A spoofed giver must be ignored: the page always uses the session user
        "giver_id": tourist_id,
    })
    check("exact-unit issue redirects back with a success flash",
          issued.status_code == 303 and "ok=issued" in issued.headers.get("location", ""),
          f"{issued.status_code} {issued.headers.get('location')}")

    distributions = api.get(f"{BASE_URL}/api/distributions/", headers=auth).json()
    item_records = [row for row in distributions if row["item_id"] == item_id]
    check("a repeated item id still creates one distribution",
          len(item_records) == 1, item_records)
    record = max(item_records, key=lambda row: row["id"])
    check("distribution is stored with the logged-in leader as giver",
          record["giver_id"] == leader_id and record["getter_id"] == tourist_id,
          record)
    item_after_issue = api.get(f"{BASE_URL}/api/items/{item_id}", headers=auth).json()
    check("item becomes 'issued'", item_after_issue["status"] == "issued",
          item_after_issue["status"])

    # ---------- 4. Accept through the web form ----------
    accepted = browser.post(
        f"{BASE_URL}/app/distributions/{record['id']}/accept",
        allow_redirects=False, data={
            "storage_id": storage2["id"],
            "accepting_date": date.today().isoformat(),
            "csrf_token": csrf,
            "accepter_id": tourist_id,  # must be ignored as well
        })
    check("accept redirects back with a success flash",
          accepted.status_code == 303 and "ok=accepted" in accepted.headers.get("location", ""),
          f"{accepted.status_code} {accepted.headers.get('location')}")

    returned = api.get(f"{BASE_URL}/api/distributions/{record['id']}", headers=auth).json()
    check("distribution is returned and accepted by the leader",
          returned["status"] == "returned" and returned["accepter_id"] == leader_id,
          returned)
    item_after_return = api.get(f"{BASE_URL}/api/items/{item_id}", headers=auth).json()
    check("item is available again on the chosen storage",
          item_after_return["status"] == "available"
          and item_after_return["storage_id"] == storage2["id"],
          item_after_return)

    text_page = browser.get(
        f"{BASE_URL}/app/distributions", params={"view": "history"})
    check("history shows the returned status in Russian", "Возвращён" in text_page.text)

    # ---------- 5. Transfers through the web form ----------
    transfers_page = browser.get(f"{BASE_URL}/app/transfers")
    expect("transfers page renders", transfers_page, 200)
    check("transfers page shows the current storage", "Веб-склад 2" in transfers_page.text)

    targets = browser.get(f"{BASE_URL}/app/transfers/targets", params={"item_id": item_id})
    check("HTMX transfer fragment offers the other club storage",
          targets.status_code == 200 and "Веб-склад 1" in targets.text
          and "Веб-склад 2" not in targets.text.split("На склад")[-1],
          targets.text[:300])

    moved = browser.post(f"{BASE_URL}/app/transfers", allow_redirects=False, data={
        "item_id": item_id,
        "to_storage_id": storage1["id"],
        "comment": "веб-перемещение",
        "csrf_token": csrf,
        "mover_id": tourist_id,  # must be ignored
    })
    check("transfer redirects back with a success flash",
          moved.status_code == 303 and "ok=transferred" in moved.headers.get("location", ""),
          f"{moved.status_code} {moved.headers.get('location')}")

    transfers = api.get(f"{BASE_URL}/api/transfers/", headers=auth).json()
    transfer = max(transfers, key=lambda row: row["id"])
    check("transfer is stored with the logged-in leader as mover",
          transfer["mover_id"] == leader_id
          and transfer["to_storage_id"] == storage1["id"],
          transfer)
    item_after_transfer = api.get(f"{BASE_URL}/api/items/{item_id}", headers=auth).json()
    check("item physically moved to the destination storage",
          item_after_transfer["storage_id"] == storage1["id"], item_after_transfer)

    bad_move = browser.post(f"{BASE_URL}/app/transfers", allow_redirects=False, data={
        "item_id": item_id, "to_storage_id": storage1["id"], "csrf_token": csrf,
    })
    check("moving to the same storage is refused with a message",
          bad_move.status_code == 303 and "error=" in bad_move.headers.get("location", ""),
          f"{bad_move.status_code} {bad_move.headers.get('location')}")

    # ---------- 6. Breakdowns through the web form ----------
    breakdowns_page = browser.get(f"{BASE_URL}/app/breakdowns")
    expect("breakdowns page renders", breakdowns_page, 200)

    repairer_fragment = browser.get(
        f"{BASE_URL}/app/breakdowns/repairers", params={"item_id": item_id})
    check("HTMX repairer fragment lists the club staff",
          repairer_fragment.status_code == 200 and "Лидер" in repairer_fragment.text,
          repairer_fragment.text[:300])

    reported = browser.post(f"{BASE_URL}/app/breakdowns", allow_redirects=False, data={
        "item_id": item_id,
        "comment": "порвалась лямка",
        "repairer_id": "",
        "csrf_token": csrf,
    })
    check("breakdown redirects back with a success flash",
          reported.status_code == 303
          and "ok=breakdown_reported" in reported.headers.get("location", ""),
          f"{reported.status_code} {reported.headers.get('location')}")

    breakdowns = api.get(f"{BASE_URL}/api/breakdowns/", headers=auth).json()
    breakdown = max(breakdowns, key=lambda row: row["id"])
    check("breakdown is stored for the item", breakdown["item_id"] == item_id, breakdown)
    item_after_breakdown = api.get(f"{BASE_URL}/api/items/{item_id}", headers=auth).json()
    check("item goes into maintenance", item_after_breakdown["status"] == "maintenance",
          item_after_breakdown["status"])

    repaired = browser.post(
        f"{BASE_URL}/app/breakdowns/{breakdown['id']}/repair",
        allow_redirects=False, data={"repaired_date": date.today().isoformat(),
                                     "csrf_token": csrf})
    check("repair redirects back with a success flash",
          repaired.status_code == 303
          and "ok=breakdown_repaired" in repaired.headers.get("location", ""),
          f"{repaired.status_code} {repaired.headers.get('location')}")

    breakdown_after = api.get(
        f"{BASE_URL}/api/breakdowns/{breakdown['id']}", headers=auth).json()
    check("breakdown carries the logged-in leader as repairer",
          breakdown_after["repaired_date"] == date.today().isoformat()
          and breakdown_after["repairer_id"] == leader_id,
          breakdown_after)
    item_after_repair = api.get(f"{BASE_URL}/api/items/{item_id}", headers=auth).json()
    check("item is available again after the repair",
          item_after_repair["status"] == "available", item_after_repair["status"])

    # ---------- 7. People, clubs and access ----------
    people_page = browser.get(f"{BASE_URL}/app/people")
    expect("people page renders", people_page, 200)
    check("people page lists the club member", "Турист" in people_page.text)
    check("people page offers the add form", "Добавить туриста" in people_page.text)
    check("leader sees the delete-user action",
          "/app/people/" in people_page.text
          and "/delete" in people_page.text
          and "Удалить" in people_page.text)

    empty_people = browser.get(
        f"{BASE_URL}/app/people", params={"q": "", "club_id": ""})
    check("empty select values do not break the people filters",
          empty_people.status_code == 200 and "Турист" in empty_people.text,
          f"{empty_people.status_code} {empty_people.text[:200]}")

    new_phone = f"+7666{STAMP[-7:]}"
    created_person = browser.post(f"{BASE_URL}/app/people", allow_redirects=False, data={
        "club_id": club_id,
        "surname": "Новый",
        "name": "Человек",
        "phone": new_phone,
        "status": "guest",
        "csrf_token": csrf,
    })
    check("person is added through the web form",
          created_person.status_code == 303
          and "ok=person_created" in created_person.headers.get("location", ""),
          f"{created_person.status_code} {created_person.headers.get('location')}")

    users = api.get(f"{BASE_URL}/api/users/", headers=auth).json()
    new_person = next((entry for entry in users if entry["phone"] == new_phone), None)
    check("the new person belongs to the club",
          new_person is not None
          and any(m["club_id"] == club_id and m["role"] == "tourist"
                  for m in new_person["memberships"]),
          new_person)
    new_person_id = new_person["id"] if new_person else 0

    edit_page = browser.get(f"{BASE_URL}/app/people/{new_person_id}/edit")
    expect("person edit page renders", edit_page, 200)
    check("person edit page is prefilled", "Новый" in edit_page.text)

    updated_person = browser.post(
        f"{BASE_URL}/app/people/{new_person_id}", allow_redirects=False, data={
            "surname": "Обновлённый", "name": "Человек", "phone": new_phone,
            "status": "full", "csrf_token": csrf,
        })
    check("person is updated through the web form",
          updated_person.status_code == 303
          and "ok=person_updated" in updated_person.headers.get("location", ""),
          f"{updated_person.status_code} {updated_person.headers.get('location')}")
    person_after = api.get(f"{BASE_URL}/api/users/{new_person_id}", headers=auth).json()
    check("person changes are saved", person_after["surname"] == "Обновлённый"
          and person_after["status"] == "full", person_after)

    delete_target = api.post(f"{BASE_URL}/api/users/", headers=auth, json={
        "club_id": club_id, "name": "На удаление", "surname": "Тестовый",
        "phone": f"+7444{STAMP[-7:]}", "status": "guest",
    })
    expect("create a person to test deletion", delete_target, 201)
    delete_target_id = delete_target.json()["id"]
    deleted = browser.post(
        f"{BASE_URL}/app/people/{delete_target_id}/delete",
        allow_redirects=False, data={"csrf_token": csrf},
    )
    check("leader deletes a person through the web UI",
          deleted.status_code == 303
          and "ok=person_deleted" in deleted.headers.get("location", ""),
          f"{deleted.status_code} {deleted.headers.get('location')}")
    check("deleted person is removed from the API",
          api.get(f"{BASE_URL}/api/users/{delete_target_id}",
                  headers=auth).status_code == 404)

    template = browser.get(f"{BASE_URL}/app/people/import-template")
    expect("people CSV template downloads", template, 200)
    template_text = template.content.decode("utf-8-sig")
    check("template has a BOM and the expected columns",
          template.content.startswith(b"\xef\xbb\xbf")
          and "Фамилия;Имя;Отчество;Телефон;Почта;Дата рождения;Статус"
          in template_text,
          template_text[:200])

    bulk_phone_1 = f"+7555{STAMP[-7:]}"
    bulk_phone_2 = f"8{STAMP}"
    bulk_csv = (
        "Фамилия;Имя;Отчество;Телефон;Почта;Дата рождения;Статус\r\n"
        f"Пакетов;Иван;Петрович;{bulk_phone_1};"
        f"ivan-{STAMP}@example.com;01.02.1990;Гость\r\n"
        f"Восьмёров;Пётр;;{bulk_phone_2};;;Подтверждён\r\n"
        "БезТелефона;Имя;;;;;\r\n"
    )
    imported = browser.post(
        f"{BASE_URL}/app/people/import",
        data={"club_id": club_id, "csrf_token": csrf},
        files={"file": ("people.csv", bulk_csv.encode("utf-8"), "text/csv")},
    )
    expect("people CSV upload is accepted", imported, 200)
    check("import reports two created and one skipped",
          "Добавлено: <strong>2</strong>" in imported.text
          and "Пропущено: 1" in imported.text,
          imported.text[:500])
    check("import lists the skipped row",
          "<td>4</td>" in imported.text and "не заполнено: Телефон" in imported.text,
          imported.text[:1200])

    imported_users = api.get(
        f"{BASE_URL}/api/users/", headers=auth, params={"limit": 500}).json()
    bulk_one = next((entry for entry in imported_users
                     if entry["phone"] == bulk_phone_1), None)
    bulk_two = next((entry for entry in imported_users
                     if entry["phone"] == f"+7{STAMP}"), None)
    check("imported people are created with normalized phones",
          bulk_one is not None and bulk_two is not None
          and bulk_two["status"] == "full",
          f"{bulk_one} {bulk_two}")
    check("imported birth date is parsed",
          bulk_one is not None and bulk_one["date_of_birth"] == "1990-02-01",
          bulk_one)
    check("imported people are tourists of the club",
          bulk_one is not None
          and any(m["club_id"] == club_id and m["role"] == "tourist"
                  for m in bulk_one["memberships"]),
          bulk_one)

    duplicate_csv = (
        "Фамилия;Имя;Телефон\r\n"
        f"Дубль;Иван;{bulk_phone_1}\r\n"
    )
    duplicate_import = browser.post(
        f"{BASE_URL}/app/people/import",
        data={"club_id": club_id, "csrf_token": csrf},
        files={"file": ("duplicate.csv", duplicate_csv.encode("utf-8"), "text/csv")},
    )
    check("a duplicate phone is reported instead of failing the page",
          duplicate_import.status_code == 200
          and "Пропущено: 1" in duplicate_import.text
          and "уже зарегистрирован" in duplicate_import.text,
          duplicate_import.text[:800])

    bad_csv = "Имя;Фамилия\r\nИван;БезТелефона\r\n"
    bad_import = browser.post(
        f"{BASE_URL}/app/people/import",
        data={"club_id": club_id, "csrf_token": csrf},
        files={"file": ("bad.csv", bad_csv.encode("utf-8"), "text/csv")},
    )
    check("a file without the phone column is rejected",
          bad_import.status_code == 200
          and "нет обязательных колонок" in bad_import.text,
          bad_import.text[:600])

    clubs_page = browser.get(f"{BASE_URL}/app/clubs")
    expect("clubs page renders", clubs_page, 200)
    check("clubs page lists the club", f"web-club-{STAMP}" in clubs_page.text)

    second_club_name = f"web-club-2-{STAMP}"
    created_club = browser.post(f"{BASE_URL}/app/clubs", allow_redirects=False,
                                data={"name": second_club_name, "csrf_token": csrf})
    check("club is created through the web form",
          created_club.status_code == 303
          and "ok=club_created" in created_club.headers.get("location", ""),
          f"{created_club.status_code} {created_club.headers.get('location')}")
    clubs = api.get(f"{BASE_URL}/api/clubs/", headers=auth).json()
    check("the new club exists and is led by the leader",
          any(club["name"] == second_club_name for club in clubs), clubs)

    team_page = browser.get(f"{BASE_URL}/app/team", params={"club_id": club_id})
    expect("access page renders for a leader", team_page, 200)
    check("access page offers invite buttons",
          "Инвайт для завхоза" in team_page.text and "Инвайт для нового руководителя" in team_page.text)

    invite_created = browser.post(
        f"{BASE_URL}/app/team/invite-storekeeper", allow_redirects=False,
        data={"club_id": club_id, "csrf_token": csrf})
    check("storekeeper invite is created through the web form",
          invite_created.status_code == 303
          and "ok=invite_created" in invite_created.headers.get("location", ""),
          f"{invite_created.status_code} {invite_created.headers.get('location')}")
    web_invite = browser.cookies.get("myequip_new_invite") or ""
    check("the new invite code is handed over in a cookie", bool(web_invite), web_invite)

    invite_page = browser.get(f"{BASE_URL}/app/team", params={"club_id": club_id})
    check("the new code is shown once on the page",
          web_invite and web_invite in invite_page.text
          and "Новый код приглашения" in invite_page.text)
    check("the one-shot invite cookie is cleared",
          browser.cookies.get("myequip_new_invite") in (None, ""))

    # ---------- 8. Catalog: storages, categories, properties ----------
    storages_page = browser.get(f"{BASE_URL}/app/storages")
    expect("storages page renders", storages_page, 200)
    check("storages page lists a club storage", "Веб-склад 1" in storages_page.text)

    new_storage_name = f"Веб-склад 3-{STAMP}"
    created_storage = browser.post(f"{BASE_URL}/app/storages", allow_redirects=False,
                                   data={"club_id": club_id, "name": new_storage_name,
                                         "address": "пер. Тестовый, 1",
                                         "csrf_token": csrf})
    check("storage is created through the web form",
          created_storage.status_code == 303
          and "ok=storage_created" in created_storage.headers.get("location", ""),
          f"{created_storage.status_code} {created_storage.headers.get('location')}")
    storages_api = api.get(f"{BASE_URL}/api/storages/", headers=auth).json()
    check("the new storage exists in the club",
          any(s["name"] == new_storage_name and s["club_id"] == club_id
              for s in storages_api), storages_api)

    categories_page = browser.get(f"{BASE_URL}/app/categories")
    expect("categories page renders", categories_page, 200)
    check("categories page lists the club category", "Веб-категория" in categories_page.text)

    category_title = f"Веб-палатки-{STAMP}"
    created_category = browser.post(f"{BASE_URL}/app/categories", allow_redirects=False,
                                    data={"club_id": club_id, "title": category_title,
                                          "parent_id": "", "csrf_token": csrf})
    check("category is created through the web form",
          created_category.status_code == 303
          and "ok=category_created" in created_category.headers.get("location", ""),
          f"{created_category.status_code} {created_category.headers.get('location')}")
    new_category_id = int(parse_qs(urlparse(
        created_category.headers.get("location", "")).query).get("category_id", ["0"])[0])
    categories_api = api.get(f"{BASE_URL}/api/categories/", headers=auth).json()
    check("the new category exists",
          any(c["id"] == new_category_id and c["title"] == category_title
              for c in categories_api), categories_api)

    category_view = browser.get(
        f"{BASE_URL}/app/categories", params={"category_id": new_category_id})
    check("a new category offers the add-property form",
          "Добавить свойство к категории" in category_view.text
          and f"/app/categories/{new_category_id}/parameters" in category_view.text,
          category_view.text[:400])
    check("the property panel explains the built-in item fields",
          "серийный номер" in category_view.text
          and 'list="parameter-names"' in category_view.text,
          category_view.text[:400])

    child_title = f"Веб-подкатегория-{STAMP}"
    created_child = browser.post(f"{BASE_URL}/app/categories", allow_redirects=False,
                                 data={"club_id": club_id, "title": child_title,
                                       "parent_id": new_category_id,
                                       "csrf_token": csrf})
    check("subcategory is created through the web form",
          created_child.status_code == 303
          and "ok=category_created" in created_child.headers.get("location", ""),
          f"{created_child.status_code} {created_child.headers.get('location')}")
    child_category_id = int(parse_qs(urlparse(
        created_child.headers.get("location", "")).query).get("category_id", ["0"])[0])
    categories_api = api.get(f"{BASE_URL}/api/categories/", headers=auth).json()
    check("the subcategory keeps its parent",
          any(c["id"] == child_category_id and c["title"] == child_title
              and c["parent_id"] == new_category_id for c in categories_api),
          categories_api)

    attached = browser.post(
        f"{BASE_URL}/app/categories/{new_category_id}/parameters",
        allow_redirects=False,
        data={"name": "Состояние", "param_type": "str",
              "variants": "новое, б/у", "csrf_token": csrf})
    check("property is attached to the category through the web form",
          attached.status_code == 303
          and "ok=parameter_attached" in attached.headers.get("location", ""),
          f"{attached.status_code} {attached.headers.get('location')}")

    parameters_api = api.get(
        f"{BASE_URL}/api/categories/{new_category_id}/parameters", headers=auth).json()
    state_param = next((p for p in parameters_api if p["name"] == "Состояние"), None)
    check("the category has the new property", state_param is not None, parameters_api)
    state_values = api.get(
        f"{BASE_URL}/api/values/parameter/{state_param['id']}", headers=auth).json()
    check("the property variants are stored",
          {v["value"] for v in state_values} == {"новое", "б/у"}, state_values)

    catalog_view = browser.get(
        f"{BASE_URL}/app/categories", params={"category_id": new_category_id})
    check("the common property list shows the attached property",
          "Свойства категории" in catalog_view.text
          and "Состояние" in catalog_view.text
          and "В категории" in catalog_view.text,
          catalog_view.text[:600])
    check("built-in item fields head the common list",
          "Наименование" in catalog_view.text
          and "Серийный номер" in catalog_view.text
          and "Встроенное" in catalog_view.text
          and "Есть у каждой вещи" in catalog_view.text
          and catalog_view.text.index("Наименование")
              < catalog_view.text.index("Состояние"),
          catalog_view.text[:800])

    # The global property registry: usage counters, search, edit, delete.
    properties_page = browser.get(f"{BASE_URL}/app/properties")
    expect("properties page renders", properties_page, 200)
    check("the properties page lists the property with usage",
          "Состояние" in properties_page.text
          and "Привязано к категориям: 1" in properties_page.text,
          properties_page.text[:600])

    free_title = f"Свободное-{STAMP}"
    free_param = api.post(f"{BASE_URL}/api/parameters/", headers=auth,
                          json={"name": free_title, "param_type": "str"}).json()
    free_param_id = free_param["id"]
    search_page = browser.get(f"{BASE_URL}/app/properties",
                              params={"q": "Состояние"})
    check("properties search keeps only matches",
          "Состояние" in search_page.text
          and free_title not in search_page.text,
          search_page.text[:600])

    free_edit = browser.get(f"{BASE_URL}/app/properties/{free_param_id}/edit")
    expect("registry edit form renders", free_edit, 200)
    free_renamed = f"{free_title}-2"
    free_saved = browser.post(
        f"{BASE_URL}/app/properties/{free_param_id}/edit",
        allow_redirects=False,
        data={"name": free_renamed, "variants": "", "csrf_token": csrf})
    check("a property is edited from the registry",
          free_saved.status_code == 303
          and "ok=parameter_updated" in free_saved.headers.get("location", "")
          and "/app/properties" in free_saved.headers.get("location", ""),
          f"{free_saved.status_code} {free_saved.headers.get('location')}")
    renamed_params = api.get(f"{BASE_URL}/api/parameters/", headers=auth).json()
    check("the registry rename is saved",
          any(p["id"] == free_param_id and p["name"] == free_renamed
              for p in renamed_params), renamed_params)

    free_deleted = browser.post(
        f"{BASE_URL}/app/properties/{free_param_id}/delete",
        allow_redirects=False, data={"csrf_token": csrf})
    check("an unused property is deleted from the registry",
          free_deleted.status_code == 303
          and "ok=property_deleted" in free_deleted.headers.get("location", ""),
          f"{free_deleted.status_code} {free_deleted.headers.get('location')}")
    params_after_delete = api.get(f"{BASE_URL}/api/parameters/", headers=auth).json()
    check("the deleted property is gone from the API",
          all(p["id"] != free_param_id for p in params_after_delete),
          params_after_delete)

    # Edit a property: its name and variants are safe to change, the type
    # is locked because item values are already stored.
    editable_title = f"Правка-{STAMP}"
    created_editable = browser.post(
        f"{BASE_URL}/app/categories/{new_category_id}/parameters",
        allow_redirects=False,
        data={"name": editable_title, "param_type": "str",
              "variants": "один", "csrf_token": csrf})
    check("a property for editing is created",
          created_editable.status_code == 303,
          f"{created_editable.status_code} {created_editable.headers.get('location')}")
    parameters_api = api.get(
        f"{BASE_URL}/api/categories/{new_category_id}/parameters", headers=auth).json()
    editable_param = next(
        (p for p in parameters_api if p["name"] == editable_title), None)
    check("the property for editing exists", editable_param is not None, parameters_api)

    edit_view = browser.get(
        f"{BASE_URL}/app/categories/{new_category_id}/parameters/"
        f"{editable_param['id']}/edit")
    expect("property edit form renders", edit_view, 200)
    check("the edit form locks the property type",
          "Тип изменить нельзя" in edit_view.text, edit_view.text[:400])

    renamed_title = f"Правка2-{STAMP}"
    edited = browser.post(
        f"{BASE_URL}/app/categories/{new_category_id}/parameters/"
        f"{editable_param['id']}/edit",
        allow_redirects=False,
        data={"name": renamed_title, "variants": "один, два",
              "csrf_token": csrf})
    check("the property is edited through the web form",
          edited.status_code == 303
          and "ok=parameter_updated" in edited.headers.get("location", ""),
          f"{edited.status_code} {edited.headers.get('location')}")
    parameters_api = api.get(
        f"{BASE_URL}/api/categories/{new_category_id}/parameters", headers=auth).json()
    edited_param = next(
        (p for p in parameters_api if p["id"] == editable_param["id"]), None)
    check("the renamed property is visible through the API",
          edited_param is not None and edited_param["name"] == renamed_title,
          parameters_api)
    edited_values = api.get(
        f"{BASE_URL}/api/values/parameter/{editable_param['id']}",
        headers=auth).json()
    check("the edited property variants are stored",
          {v["value"] for v in edited_values} == {"один", "два"}, edited_values)

    duplicate_edit = browser.post(
        f"{BASE_URL}/app/categories/{new_category_id}/parameters/"
        f"{editable_param['id']}/edit",
        allow_redirects=False,
        data={"name": "Состояние", "variants": "один, два",
              "csrf_token": csrf})
    check("renaming a property to an existing name is rejected",
          duplicate_edit.status_code == 303
          and "error=" in duplicate_edit.headers.get("location", ""),
          duplicate_edit.headers.get("location"))

    detached_editable = browser.post(
        f"{BASE_URL}/app/categories/{new_category_id}/parameters/"
        f"{editable_param['id']}/detach",
        allow_redirects=False, data={"csrf_token": csrf})
    check("the edited property is detached again",
          detached_editable.status_code == 303
          and "ok=parameter_detached" in detached_editable.headers.get("location", ""),
          f"{detached_editable.status_code} "
          f"{detached_editable.headers.get('location')}")

    extra = browser.post(
        f"{BASE_URL}/app/categories/{new_category_id}/parameters",
        allow_redirects=False,
        data={"name": "Лишнее", "param_type": "str", "csrf_token": csrf})
    check("a second property can be attached", extra.status_code == 303)
    parameters_api = api.get(
        f"{BASE_URL}/api/categories/{new_category_id}/parameters", headers=auth).json()
    extra_param = next((p for p in parameters_api if p["name"] == "Лишнее"), None)
    check("the second property is attached", extra_param is not None, parameters_api)
    detached = browser.post(
        f"{BASE_URL}/app/categories/{new_category_id}/parameters/{extra_param['id']}/detach",
        allow_redirects=False, data={"csrf_token": csrf})
    check("property is detached from the category through the web form",
          detached.status_code == 303
          and "ok=parameter_detached" in detached.headers.get("location", ""),
          f"{detached.status_code} {detached.headers.get('location')}")
    parameters_api = api.get(
        f"{BASE_URL}/api/categories/{new_category_id}/parameters", headers=auth).json()
    check("the detached property is gone",
          not any(p["name"] == "Лишнее" for p in parameters_api), parameters_api)

    # The child category inherits the parent's properties and sees the
    # global catalog: an existing property can be attached by id alone.
    child_view = browser.get(
        f"{BASE_URL}/app/categories", params={"category_id": child_category_id})
    check("the child category sees inherited and free properties in one list",
          "Свойства категории" in child_view.text
          and "Унаследовано" in child_view.text
          and "Не привязано" in child_view.text
          and "Лишнее" in child_view.text
          and "Привязать" in child_view.text,
          child_view.text[:800])
    check("an inherited property has no edit or detach action",
          f"/app/categories/{child_category_id}/parameters/"
          f"{state_param['id']}/edit" not in child_view.text
          and f"/app/categories/{child_category_id}/parameters/"
              f"{state_param['id']}/detach" not in child_view.text,
          child_view.text[:800])

    attached_by_id = browser.post(
        f"{BASE_URL}/app/categories/{child_category_id}/parameters",
        allow_redirects=False,
        data={"parameter_id": extra_param["id"], "csrf_token": csrf})
    check("an existing property is attached by its id",
          attached_by_id.status_code == 303
          and "ok=parameter_attached" in attached_by_id.headers.get("location", ""),
          f"{attached_by_id.status_code} {attached_by_id.headers.get('location')}")
    child_parameters_api = api.get(
        f"{BASE_URL}/api/categories/{child_category_id}/parameters",
        headers=auth).json()
    check("the property attached by id is visible through the API",
          any(p["id"] == extra_param["id"] and not p["inherited"]
              for p in child_parameters_api),
          child_parameters_api)

    # ---------- 9. Item create and edit with properties ----------
    item_form = browser.get(f"{BASE_URL}/app/items/new",
                            params={"club_id": club_id, "category_id": new_category_id})
    expect("item form renders", item_form, 200)
    check("item form shows the dynamic property",
          "Состояние" in item_form.text and "новое" in item_form.text)

    new_item_name = f"Веб-палатка-{STAMP}"
    created_item = browser.post(f"{BASE_URL}/app/items", allow_redirects=False, data={
        "name": new_item_name,
        "category_id": new_category_id,
        "storage_id": storage1["id"],
        "status": "available",
        "serial_number": f"SN-{STAMP}",
        f"value_{state_param['id']}": next(
            v["id"] for v in state_values if v["value"] == "новое"),
        "csrf_token": csrf,
    })
    check("item is created through the web form",
          created_item.status_code == 303
          and "ok=item_created" in created_item.headers.get("location", ""),
          f"{created_item.status_code} {created_item.headers.get('location')}")

    items_api = api.get(f"{BASE_URL}/api/items/", headers=auth).json()
    new_item = next((i for i in items_api if i["name"] == new_item_name), None)
    check("the new item belongs to the club and storage",
          new_item is not None and new_item["club_id"] == club_id
          and new_item["storage_id"] == storage1["id"], new_item)
    new_item_id = new_item["id"] if new_item else 0

    item_params_api = api.get(
        f"{BASE_URL}/api/item-parameters/item/{new_item_id}", headers=auth).json()
    chosen_value = next(v["id"] for v in state_values if v["value"] == "новое")
    check("the item stores the chosen property value",
          any(p["parameter_id"] == state_param["id"] and p["value_id"] == chosen_value
              for p in item_params_api), item_params_api)

    used_delete = browser.post(
        f"{BASE_URL}/app/properties/{state_param['id']}/delete",
        allow_redirects=False, data={"csrf_token": csrf})
    check("a property used by an item cannot be deleted",
          used_delete.status_code == 303
          and "error=" in used_delete.headers.get("location", ""),
          used_delete.headers.get("location"))
    item_params_after_delete = api.get(
        f"{BASE_URL}/api/item-parameters/item/{new_item_id}", headers=auth).json()
    check("the blocked deletion keeps the item value",
          any(p["parameter_id"] == state_param["id"]
              for p in item_params_after_delete),
          item_params_after_delete)
    used_page = browser.get(f"{BASE_URL}/app/properties")
    check("the properties page shows the item usage",
          "Используется у вещей: 1" in used_page.text, used_page.text[:800])

    list_page = browser.get(f"{BASE_URL}/app/items", params={"view": "units"})
    check("the items list shows the property in Russian",
          new_item_name in list_page.text and "Состояние — новое" in list_page.text)

    edit_form = browser.get(f"{BASE_URL}/app/items/{new_item_id}/edit")
    expect("item edit form renders", edit_form, 200)
    check("item edit form is prefilled", new_item_name in edit_form.text)

    updated_item_name = f"{new_item_name}-2"
    updated_item = browser.post(f"{BASE_URL}/app/items/{new_item_id}",
                                allow_redirects=False, data={
        "name": updated_item_name,
        "category_id": new_category_id,
        "status": "maintenance",
        "serial_number": f"SN-{STAMP}",
        f"value_{state_param['id']}": chosen_value,
        "csrf_token": csrf,
    })
    check("item is updated through the web form",
          updated_item.status_code == 303
          and "ok=item_updated" in updated_item.headers.get("location", ""),
          f"{updated_item.status_code} {updated_item.headers.get('location')}")
    item_after_edit = api.get(f"{BASE_URL}/api/items/{new_item_id}", headers=auth).json()
    check("item changes are saved", item_after_edit["name"] == updated_item_name
          and item_after_edit["status"] == "maintenance", item_after_edit)
    check("the edit form cannot move the item to another storage",
          item_after_edit["storage_id"] == storage1["id"], item_after_edit)
    item_params_after = api.get(
        f"{BASE_URL}/api/item-parameters/item/{new_item_id}", headers=auth).json()
    check("item properties survive the edit",
          any(p["parameter_id"] == state_param["id"] and p["value_id"] == chosen_value
              for p in item_params_after), item_params_after)

    # ---------- 9b. Item card and photos ----------
    card = browser.get(f"{BASE_URL}/app/items/{new_item_id}")
    expect("item card renders", card, 200)
    check("item card shows the name and properties",
          updated_item_name in card.text and "Состояние" in card.text,
          card.text[:400])
    history_card = browser.get(f"{BASE_URL}/app/items/{item_id}")
    check("item card shows the history sections",
          "История выдач" in history_card.text
          and "Перемещения" in history_card.text)

    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
        "YAAAAAYAAjCB0C8AAAAASUVORK5CYII=")
    upload = browser.post(
        f"{BASE_URL}/app/items/{new_item_id}/photos",
        allow_redirects=False, data={"csrf_token": csrf},
        files={"file": ("tiny.png", png, "image/png")})
    check("photo is uploaded through the item card",
          upload.status_code == 303
          and "ok=photo_added" in upload.headers.get("location", ""),
          f"{upload.status_code} {upload.headers.get('location')}")

    photos_api = api.get(
        f"{BASE_URL}/api/item-photos/item/{new_item_id}", headers=auth).json()
    check("photo metadata is stored",
          len(photos_api) == 1 and photos_api[0]["content_type"] == "image/png"
          and photos_api[0]["size"] == len(png), photos_api)
    photo_id = photos_api[0]["id"] if photos_api else 0

    card_with_photo = browser.get(f"{BASE_URL}/app/items/{new_item_id}")
    check("item card shows the uploaded photo",
          f"/app/items/{new_item_id}/photos/{photo_id}/file" in card_with_photo.text)

    photo_file = browser.get(
        f"{BASE_URL}/app/items/{new_item_id}/photos/{photo_id}/file")
    check("the photo file is served through the session",
          photo_file.status_code == 200 and photo_file.content == png,
          photo_file.status_code)

    list_with_photo = browser.get(
        f"{BASE_URL}/app/items", params={"q": f"SN-{STAMP}"})
    check("the items list shows a thumbnail",
          f"/app/items/{new_item_id}/photos/{photo_id}/file" in list_with_photo.text)

    bad_upload = browser.post(
        f"{BASE_URL}/app/items/{new_item_id}/photos",
        allow_redirects=False, data={"csrf_token": csrf},
        files={"file": ("evil.txt", b"not an image", "image/png")})
    check("a non-image file is rejected",
          bad_upload.status_code == 303
          and "error=" in bad_upload.headers.get("location", ""),
          f"{bad_upload.status_code} {bad_upload.headers.get('location')}")
    check("the rejected upload did not add a photo",
          len(api.get(f"{BASE_URL}/api/item-photos/item/{new_item_id}",
                      headers=auth).json()) == 1)

    removed_photo = browser.post(
        f"{BASE_URL}/app/items/{new_item_id}/photos/{photo_id}/delete",
        allow_redirects=False, data={"csrf_token": csrf})
    check("photo is deleted through the item card",
          removed_photo.status_code == 303
          and "ok=photo_deleted" in removed_photo.headers.get("location", ""),
          f"{removed_photo.status_code} {removed_photo.headers.get('location')}")
    check("deleted photo is gone from the API",
          api.get(f"{BASE_URL}/api/item-photos/item/{new_item_id}",
                  headers=auth).json() == [])
    check("deleted photo file is no longer served",
          browser.get(
              f"{BASE_URL}/app/items/{new_item_id}/photos/{photo_id}/file"
          ).status_code == 404)

    # ---------- 9b. Standard category photo and the club library ----------
    photo_category_title = f"Фото-категория-{STAMP}"
    created_photo_category = browser.post(
        f"{BASE_URL}/app/categories", allow_redirects=False,
        data={"club_id": club_id, "title": photo_category_title,
              "parent_id": "", "standard_asset_id": "",
              "csrf_token": csrf},
        files={"standard_file": ("standard.png", png, "image/png")})
    check("a category is created with a standard photo through the web form",
          created_photo_category.status_code == 303
          and "ok=category_created"
          in created_photo_category.headers.get("location", ""),
          f"{created_photo_category.status_code} "
          f"{created_photo_category.headers.get('location')}")
    photo_category_id = int(parse_qs(urlparse(
        created_photo_category.headers.get("location", "")).query
    ).get("category_id", ["0"])[0])
    photo_categories = api.get(f"{BASE_URL}/api/categories/", headers=auth).json()
    photo_category = next(
        (c for c in photo_categories if c["id"] == photo_category_id), None)
    standard_asset_id = (photo_category or {}).get("standard_asset_id")
    check("the category standard photo is stored",
          bool(standard_asset_id), photo_category)
    category_page = browser.get(
        f"{BASE_URL}/app/categories", params={"category_id": photo_category_id})
    check("the category page shows its own standard photo",
          "Своё фото" in category_page.text, category_page.text[:400])

    std_item_name = f"Фото-палатка-{STAMP}"
    created_std_item = browser.post(
        f"{BASE_URL}/app/items", allow_redirects=False, data={
            "name": std_item_name, "category_id": photo_category_id,
            "storage_id": storage1["id"], "status": "available",
            "serial_number": f"PHOTO-SN-{STAMP}", "csrf_token": csrf})
    check("an item is created in the photo category through the web form",
          created_std_item.status_code == 303
          and "ok=item_created" in created_std_item.headers.get("location", ""),
          f"{created_std_item.status_code} "
          f"{created_std_item.headers.get('location')}")
    std_item = next(
        (i for i in api.get(f"{BASE_URL}/api/items/", headers=auth).json()
         if i["name"] == std_item_name), None)
    std_item_id = (std_item or {}).get("id", 0)
    std_photos = api.get(
        f"{BASE_URL}/api/item-photos/item/{std_item_id}", headers=auth).json()
    check("a new item gets the standard photo",
          len(std_photos) == 1
          and std_photos[0]["asset_id"] == standard_asset_id, std_photos)

    std_card = browser.get(f"{BASE_URL}/app/items/{std_item_id}")
    check("the item card marks the standard photo",
          "Стандартное фото" in std_card.text
          and "Добавить из библиотеки клуба" in std_card.text,
          std_card.text[:400])
    check("the library proxy serves the standard photo",
          browser.get(
              f"{BASE_URL}/app/media-assets/{standard_asset_id}/file"
          ).status_code == 200)

    second_upload = browser.post(
        f"{BASE_URL}/app/items/{std_item_id}/photos", allow_redirects=False,
        data={"csrf_token": csrf},
        files={"file": ("library.png", png, "image/png")})
    check("a web upload adds a photo to the club library",
          second_upload.status_code == 303
          and "ok=photo_added" in second_upload.headers.get("location", ""),
          second_upload.headers.get("location"))
    std_photos = api.get(
        f"{BASE_URL}/api/item-photos/item/{std_item_id}", headers=auth).json()
    library_photo = next(
        (p for p in std_photos if p["asset_id"] != standard_asset_id), None)
    check("the uploaded photo has a library asset",
          library_photo is not None, std_photos)

    second_item = api.post(f"{BASE_URL}/api/items/", headers=auth, json={
        "name": f"Фото-палатка-2-{STAMP}",
        "category_id": photo_category_id,
        "storage_id": storage1["id"]}).json()
    attached_library = browser.post(
        f"{BASE_URL}/app/items/{second_item['id']}/photos/from-asset",
        allow_redirects=False,
        data={"asset_id": library_photo["asset_id"], "csrf_token": csrf})
    check("a library photo is attached from the item card",
          attached_library.status_code == 303
          and "ok=photo_attached"
          in attached_library.headers.get("location", ""),
          f"{attached_library.status_code} "
          f"{attached_library.headers.get('location')}")
    second_photos = api.get(
        f"{BASE_URL}/api/item-photos/item/{second_item['id']}",
        headers=auth).json()
    check("both the standard and the chosen library photo are on the item",
          {p["asset_id"] for p in second_photos}
          == {standard_asset_id, library_photo["asset_id"]}, second_photos)

    changed_standard = browser.post(
        f"{BASE_URL}/app/categories/{photo_category_id}/standard-photo",
        allow_redirects=False,
        data={"asset_id": library_photo["asset_id"], "csrf_token": csrf})
    check("the category standard is changed through the web form",
          changed_standard.status_code == 303
          and "ok=category_photo_saved"
          in changed_standard.headers.get("location", ""),
          changed_standard.headers.get("location"))
    photo_categories = api.get(f"{BASE_URL}/api/categories/", headers=auth).json()
    photo_category = next(
        c for c in photo_categories if c["id"] == photo_category_id)
    check("the changed standard is stored",
          photo_category["standard_asset_id"] == library_photo["asset_id"],
          photo_category)

    cleared_standard = browser.post(
        f"{BASE_URL}/app/categories/{photo_category_id}/standard-photo",
        allow_redirects=False,
        data={"clear": "1", "csrf_token": csrf})
    check("the category standard is cleared through the web form",
          cleared_standard.status_code == 303
          and "ok=category_photo_saved"
          in cleared_standard.headers.get("location", ""),
          cleared_standard.headers.get("location"))
    photo_categories = api.get(f"{BASE_URL}/api/categories/", headers=auth).json()
    photo_category = next(
        c for c in photo_categories if c["id"] == photo_category_id)
    check("the cleared standard is gone",
          photo_category["standard_asset_id"] is None, photo_category)

    # ---------- 9c. Overdue highlighting and exports ----------
    overdue_issue = browser.post(
        f"{BASE_URL}/app/distributions", allow_redirects=False, data={
            "item_id": item_id,
            "getter_id": tourist_id,
            "expiration_date": (date.today() - timedelta(days=3)).isoformat(),
            "comment": "просроченная выдача",
            "csrf_token": csrf,
        })
    check("an issue with a past return date is created",
          overdue_issue.status_code == 303
          and "ok=issued" in overdue_issue.headers.get("location", ""),
          f"{overdue_issue.status_code} {overdue_issue.headers.get('location')}")
    active_issue = max(
        api.get(f"{BASE_URL}/api/distributions/", headers=auth).json(),
        key=lambda row: row["id"])
    check("the API lists the current issue as active",
          active_issue["item_id"] == item_id
          and active_issue["expiration_date"] == (
              date.today() - timedelta(days=3)).isoformat(),
          active_issue)

    active_page = browser.get(
        f"{BASE_URL}/app/distributions", params={"view": "active"})
    expect("active issues page renders", active_page, 200)
    check("active issues page shows the issue and the overdue badge",
          "Веб-рюкзак" in active_page.text
          and "Просрочено · 3 дн." in active_page.text,
          active_page.text[:400])
    check("active issues page offers both exports",
          "/app/distributions/active/export?format=csv" in active_page.text
          and "/app/distributions/active/export?format=json" in active_page.text)

    overdue_items = browser.get(f"{BASE_URL}/app/items", params={"q": "Веб-рюкзак"})
    check("the equipment list marks the overdue issue",
          "Просрочено · 3 дн." in overdue_items.text, overdue_items.text[:400])
    check("the overdue row is highlighted", 'class="overdue"' in overdue_items.text)
    overdue_card = browser.get(f"{BASE_URL}/app/items/{item_id}")
    check("the item card marks the overdue issue",
          "Просрочено · 3 дн." in overdue_card.text, overdue_card.text[:400])

    items_csv = browser.get(f"{BASE_URL}/app/items/export", params={"format": "csv"})
    check("items CSV export is served",
          items_csv.status_code == 200
          and items_csv.headers.get("content-type", "").startswith("text/csv")
          and items_csv.content.startswith(b"\xef\xbb\xbf"),
          f"{items_csv.status_code} {items_csv.headers.get('content-type')}")
    items_csv_text = items_csv.content.decode("utf-8-sig")
    check("items CSV has a semicolon header and the item",
          items_csv_text.splitlines()[0].count(";") >= 8
          and "Наименование" in items_csv_text
          and "Веб-рюкзак" in items_csv_text,
          items_csv_text[:300])
    csv_rows = list(csv.reader(io.StringIO(items_csv_text), delimiter=";"))
    overdue_row = next(
        (row for row in csv_rows if len(row) > 1 and row[1] == "Веб-рюкзак"), [])
    check("items CSV includes the overdue days",
          "Просрочено, дн." in items_csv_text
          and bool(overdue_row) and overdue_row[-1] == "3",
          overdue_row or items_csv_text[:300])

    items_json = browser.get(f"{BASE_URL}/app/items/export", params={"format": "json"})
    check("items JSON export is served",
          items_json.status_code == 200
          and items_json.headers.get("content-type", "").startswith("application/json"),
          f"{items_json.status_code} {items_json.headers.get('content-type')}")
    items_data = items_json.json()
    check("items JSON contains the overdue item",
          any(row["id"] == item_id and row["overdue_days"] == 3
              and row["issued_to"] for row in items_data["items"]),
          items_data)

    missing_csv = browser.get(
        f"{BASE_URL}/app/items/export", params={"format": "csv", "q": "нет-такого"})
    check("items export respects the search filter",
          len(missing_csv.content.decode("utf-8-sig").strip().splitlines()) == 1,
          missing_csv.content[:200])

    active_csv = browser.get(
        f"{BASE_URL}/app/distributions/active/export", params={"format": "csv"})
    check("active issues CSV export is served with the issue",
          active_csv.status_code == 200
          and active_csv.content.startswith(b"\xef\xbb\xbf")
          and "Веб-рюкзак" in active_csv.content.decode("utf-8-sig"),
          f"{active_csv.status_code} {active_csv.text[:200]}")

    active_json = browser.get(
        f"{BASE_URL}/app/distributions/active/export", params={"format": "json"})
    active_data = active_json.json()
    check("active issues JSON contains the overdue issue",
          active_json.status_code == 200
          and any(row["id"] == active_issue["id"] and row["overdue_days"] == 3
                  and row["getter_phone"] for row in active_data["distributions"]),
          active_data)

    # ---------- 9d. Batches, models and grouped acceptance ----------
    batch_model = f"Веб-карабин-{STAMP}"
    batch_created = browser.post(
        f"{BASE_URL}/app/items", allow_redirects=False, data={
            "name": batch_model,
            "quantity": "3",
            "serial_numbers": f"B-{STAMP}-1\nB-{STAMP}-2",
            "category_id": category["id"],
            "storage_id": storage1["id"],
            "status": "available",
            "serial_number": "",
            "csrf_token": csrf,
        })
    check("a batch of units is created through the web form",
          batch_created.status_code == 303
          and "ok=items_created" in batch_created.headers.get("location", ""),
          f"{batch_created.status_code} {batch_created.headers.get('location')}")

    batch_units = api.get(
        f"{BASE_URL}/api/items/", headers=auth,
        params={"model": batch_model}).json()
    check("the batch has three separately named units",
          len(batch_units) == 3
          and all(unit["model"] == batch_model for unit in batch_units)
          and any(unit["name"].endswith("№3") for unit in batch_units),
          batch_units)

    batch_groups = api.get(
        f"{BASE_URL}/api/items/groups", headers=auth,
        params={"club_id": club_id, "q": batch_model}).json()
    batch_group = next(
        (row for row in batch_groups if row["model"] == batch_model), None)
    check("the API groups the batch by model with counters",
          batch_group and batch_group["total"] == 3
          and batch_group["available"] == 3, batch_group)

    units_page = browser.get(
        f"{BASE_URL}/app/items", params={"model": batch_model})
    check("the unit view lists individual names and preselects the model",
          "№1" in units_page.text and "№3" in units_page.text
          and f'data-initial-filter-value="{batch_model}"' in units_page.text)

    batch_export = browser.get(
        f"{BASE_URL}/app/items/export",
        params={"format": "csv", "model": batch_model})
    check("the equipment export has a model column",
          "Модель" in batch_export.text
          and batch_model in batch_export.text, batch_export.text[:300])

    batch_issue = browser.post(
        f"{BASE_URL}/app/distributions", allow_redirects=False, data={
            "group": f"{club_id}:{category['id']}:{batch_model}",
            "quantity": "2",
            "getter_id": tourist_id,
            "expiration_date": (date.today() + timedelta(days=5)).isoformat(),
            "comment": "веб-партия",
            "csrf_token": csrf,
        })
    check("two units are issued by model through the web form",
          batch_issue.status_code == 303
          and "ok=issued" in batch_issue.headers.get("location", ""),
          f"{batch_issue.status_code} {batch_issue.headers.get('location')}")

    active_page = browser.get(
        f"{BASE_URL}/app/distributions", params={"view": "active"})
    check("the active page shows the recipient with the models and the comment",
          batch_model in active_page.text
          and "Принять отмеченные" in active_page.text
          and "Принять всё" in active_page.text
          and "веб-партия" in active_page.text)
    active_now = api.get(f"{BASE_URL}/api/distributions/active/", headers=auth).json()
    batch_unit_ids = {unit["id"] for unit in batch_units}
    batch_rows = [row for row in active_now
                  if row["getter_id"] == tourist_id and row["item_id"] in batch_unit_ids]
    batch_ids = [str(row["id"]) for row in batch_rows]
    row_values = re.findall(r'name="distribution_ids"\s+value="([^"]+)"', active_page.text)
    check("the recipient row carries both batch distribution ids",
          len(batch_ids) == 2
          and any(set(batch_ids) <= set(value.split(",")) for value in row_values),
          row_values)

    batch_accept = browser.post(
        f"{BASE_URL}/app/distributions/accept-batch",
        allow_redirects=False, data={
            "distribution_ids": ",".join(batch_ids),
            "accepting_date": date.today().isoformat(),
            "view": "active",
            "csrf_token": csrf,
        })
    check("the batch is accepted in one action",
          batch_accept.status_code == 303
          and "ok=accepted_batch" in batch_accept.headers.get("location", ""),
          f"{batch_accept.status_code} {batch_accept.headers.get('location')}")
    accepted_batch = [
        api.get(f"{BASE_URL}/api/distributions/{distribution_id}",
                headers=auth).json()
        for distribution_id in batch_ids
    ]
    check("both batch distributions are returned",
          len(accepted_batch) == 2
          and all(row["status"] == "returned" for row in accepted_batch),
          accepted_batch)
    batch_card = browser.get(
        f"{BASE_URL}/app/items/{batch_rows[0]['item_id']}")
    check("the item card history shows the issue comment",
          "веб-партия" in batch_card.text)

    # ---------- 9e. Duplicate and delete items ----------
    duplicate_batch = browser.post(
        f"{BASE_URL}/app/items/{batch_units[0]['id']}/duplicate",
        allow_redirects=False, data={
            "quantity": "2",
            "next": f"/app/items?q={batch_model}",
            "csrf_token": csrf,
        })
    check("two copies are created from the model row",
          duplicate_batch.status_code == 303
          and "ok=items_duplicated" in duplicate_batch.headers.get("location", ""),
          f"{duplicate_batch.status_code} {duplicate_batch.headers.get('location')}")

    units_after_copy = api.get(
        f"{BASE_URL}/api/items/", headers=auth,
        params={"model": batch_model}).json()
    copies = [unit for unit in units_after_copy
              if unit["name"].endswith(("№4", "№5"))]
    check("copies continue the numbering without the serial number",
          len(copies) == 2
          and all(unit["serial_number"] is None
                  and unit["status"] == "available" for unit in copies),
          copies)
    check("copies keep the model and storage of the source",
          all(unit["model"] == batch_model
              and unit["storage_id"] == batch_units[0]["storage_id"]
              for unit in copies), copies)

    duplicate_one = browser.post(
        f"{BASE_URL}/app/items/{batch_units[0]['id']}/duplicate",
        allow_redirects=False, data={
            "quantity": "1",
            "next": f"/app/items?model={batch_model}",
            "csrf_token": csrf,
        })
    check("a single copy is created from the unit row",
          duplicate_one.status_code == 303
          and "ok=item_duplicated" in duplicate_one.headers.get("location", ""),
          f"{duplicate_one.status_code} {duplicate_one.headers.get('location')}")

    throwaway = api.post(f"{BASE_URL}/api/items/", headers=auth, json={
        "name": f"Удаляемая-{STAMP}", "category_id": category["id"],
        "storage_id": storage1["id"], "status": "available",
    }).json()
    throwaway_id = throwaway["id"]
    throwaway_card = browser.get(f"{BASE_URL}/app/items/{throwaway_id}")
    check("the item card offers delete when there is no history",
          f'action="/app/items/{throwaway_id}/delete"' in throwaway_card.text)
    deleted = browser.post(
        f"{BASE_URL}/app/items/{throwaway_id}/delete", allow_redirects=False,
        data={"next": f"/app/items/{throwaway_id}", "csrf_token": csrf})
    check("the leader deletes an item from its card and lands on the list",
          deleted.status_code == 303
          and deleted.headers.get("location", "").startswith("/app/items?ok=item_deleted"),
          f"{deleted.status_code} {deleted.headers.get('location')}")
    check("the deleted item is gone",
          api.get(f"{BASE_URL}/api/items/{throwaway_id}",
                  headers=auth).status_code == 404)

    blocked_card = browser.get(f"{BASE_URL}/app/items/{item_id}")
    check("the item card hides delete when the item has history",
          f'action="/app/items/{item_id}/delete"' not in blocked_card.text
          and "Удалить нельзя" in blocked_card.text)
    blocked_delete = browser.post(
        f"{BASE_URL}/app/items/{item_id}/delete", allow_redirects=False,
        data={"next": f"/app/items/{item_id}", "csrf_token": csrf})
    blocked_location = unquote(blocked_delete.headers.get("location", ""))
    check("an item with history cannot be deleted from the web",
          blocked_delete.status_code == 303
          and blocked_location.startswith(f"/app/items/{item_id}?error=")
          and "история" in blocked_location
          and "Потеряно" in blocked_location,
          blocked_location)
    check("the blocked item still exists",
          api.get(f"{BASE_URL}/api/items/{item_id}",
                  headers=auth).status_code == 200)

    transfers_page = browser.get(f"{BASE_URL}/app/transfers")
    check("the transfers page offers a batch form",
          "Переместить партией" in transfers_page.text)
    batch_group_value = re.search(
        r'<option value="([^"]+)"[^>]*>\s*' + re.escape(batch_model),
        (re.search(r'<select name="group".*?</select>',
                   transfers_page.text, re.S) or [""])[0])
    batch_moved = browser.post(
        f"{BASE_URL}/app/transfers/batch", allow_redirects=False, data={
            "group": batch_group_value.group(1) if batch_group_value else "",
            "to_storage_id": storage2["id"],
            "quantity": "1",
            "comment": "веб-перемещение партии",
            "csrf_token": csrf,
        })
    check("a model batch is moved through the web form",
          batch_moved.status_code == 303
          and "ok=transferred" in batch_moved.headers.get("location", ""),
          f"{batch_moved.status_code} {batch_moved.headers.get('location')}")
    moved_units = [
        unit for unit in api.get(
            f"{BASE_URL}/api/items/", headers=auth,
            params={"model": batch_model}).json()
        if unit["storage_id"] == storage2["id"]
    ]
    check("exactly one unit of the batch changed storage",
          len(moved_units) == 1, moved_units)
    transfer_history = browser.get(f"{BASE_URL}/app/transfers")
    check("the movement history shows the model",
          batch_model in transfer_history.text and "Модель" in transfer_history.text)

    # ---------- 10. Search and pagination ----------
    search_hit = browser.get(f"{BASE_URL}/app/items", params={"q": f"SN-{STAMP}"})
    check("item search finds the item by serial number",
          updated_item_name in search_hit.text, search_hit.text[:400])
    check("item search leaves other items out", "Веб-рюкзак" not in search_hit.text)

    search_miss = browser.get(f"{BASE_URL}/app/items", params={"q": "нет-такого-предмета"})
    check("empty item search shows the empty state",
          "По этим условиям снаряжения нет" in search_miss.text)

    people_hit = browser.get(f"{BASE_URL}/app/people", params={"q": "Обновлённый"})
    check("people search finds the person by surname",
          "Обновлённый" in people_hit.text)
    people_miss = browser.get(f"{BASE_URL}/app/people", params={"q": "zzz-нет-такого"})
    check("empty people search shows the empty state",
          "Людей пока нет" in people_miss.text)

    check("item list exposes column controls",
          'data-table-tools="items-units"' in search_hit.text)
    table_tools = browser.get(f"{BASE_URL}/static/table-tools.js")
    expect("table tools script is served", table_tools, 200)
    check("table tools implement column filters, sorting and pagination",
          "Фильтр по столбцу" in table_tools.text
          and "По возрастанию" in table_tools.text
          and "По убыванию" in table_tools.text
          and "Страница " in table_tools.text)

    # ---------- 10b. Mobile layout hooks ----------
    check("pages declare a mobile viewport", 'name="viewport"' in search_hit.text)
    css = browser.get(f"{BASE_URL}/static/app.css")
    expect("stylesheet is served", css, 200)
    check("stylesheet has the mobile breakpoints",
          "@media (max-width: 720px)" in css.text
          and "@media (max-width: 560px)" in css.text
          and "@media (max-width: 400px)" in css.text)
    check("the name column is sticky on narrow screens",
          ".col-name" in css.text and "position: sticky" in css.text)
    check("list tables mark the name column",
          'class="col-name"' in search_hit.text
          and 'class="col-name"' in people_hit.text)
    check("people list exposes column controls",
          'data-table-tools="people"' in people_hit.text)

    # ---------- 11. Protection ----------
    no_csrf = browser.post(f"{BASE_URL}/app/distributions", allow_redirects=False, data={
        "item_id": item_id, "getter_id": tourist_id,
        "expiration_date": date.today().isoformat(),
    })
    expect("form without a CSRF token is rejected", no_csrf, 400)

    bad_login = requests.post(f"{BASE_URL}/login", allow_redirects=False, data={
        "login": leader_phone, "password": "wrong", "next": "/app/items",
    })
    check("wrong password does not create a session",
          bad_login.status_code == 401 and "myequip_session" not in bad_login.cookies,
          bad_login.status_code)

    # ---------- 12. Storekeeper access ----------
    expect("leader creates a storekeeper invite", invite_created, 303)
    sk_phone = f"+7777{STAMP[-7:]}"
    expect("storekeeper registers with the invite", api.post(
        f"{BASE_URL}/api/auth/register", json={
            "name": "Склад", "surname": "Завхозов", "phone": sk_phone,
            "password": "Web-pass2", "invite_code": web_invite,
        }), 201)

    sk_browser = requests.Session()
    sk_login = sk_browser.post(f"{BASE_URL}/login", allow_redirects=False, data={
        "login": sk_phone, "password": "Web-pass2", "next": "/app/items",
    })
    check("storekeeper logs into the web UI",
          sk_login.status_code == 303 and "myequip_session" in sk_browser.cookies,
          sk_login.status_code)
    sk_page = sk_browser.get(f"{BASE_URL}/app/items")
    expect("storekeeper sees the equipment page", sk_page, 200)
    check("storekeeper sees the club equipment", "Веб-рюкзак" in sk_page.text)
    sk_people_page = sk_browser.get(f"{BASE_URL}/app/people")
    check("storekeeper does not see delete-user actions",
          sk_people_page.status_code == 200 and "/delete" not in sk_people_page.text,
          sk_people_page.text[:400])
    sk_delete = sk_browser.post(
        f"{BASE_URL}/app/people/{new_person_id}/delete",
        allow_redirects=False,
        data={"csrf_token": sk_browser.cookies.get("myequip_csrf")},
    )
    delete_error = parse_qs(
        urlparse(sk_delete.headers.get("location", "")).query
    ).get("error", [])
    check("storekeeper cannot delete a person",
          sk_delete.status_code == 303
          and delete_error == ["Удалять людей может только руководитель"],
          f"{sk_delete.status_code} {sk_delete.headers.get('location')}")
    sk_units = sk_browser.get(f"{BASE_URL}/app/items", params={"view": "units"})
    check("storekeeper does not get delete buttons",
          sk_units.status_code == 200 and "/delete" not in sk_units.text,
          sk_units.text[:400])

    sk_template = sk_browser.get(
        f"{BASE_URL}/app/people/import-template", allow_redirects=False)
    check("storekeeper cannot download the people template",
          sk_template.status_code == 303
          and "error=" in sk_template.headers.get("location", ""),
          f"{sk_template.status_code} {sk_template.headers.get('location')}")
    sk_import = sk_browser.post(
        f"{BASE_URL}/app/people/import", allow_redirects=False,
        data={"club_id": club_id,
              "csrf_token": sk_browser.cookies.get("myequip_csrf")},
        files={"file": ("people.csv", bulk_csv.encode("utf-8"), "text/csv")},
    )
    check("storekeeper cannot import people",
          sk_import.status_code == 303
          and "error=" in sk_import.headers.get("location", ""),
          f"{sk_import.status_code} {sk_import.headers.get('location')}")

    sk_users = api.get(f"{BASE_URL}/api/users/", headers=auth).json()
    sk_person = next((entry for entry in sk_users if entry["phone"] == sk_phone), None)
    sk_id = sk_person["id"] if sk_person else 0

    team_with_sk = browser.get(f"{BASE_URL}/app/team", params={"club_id": club_id})
    check("access page lists the new storekeeper", "Завхозов" in team_with_sk.text)
    check("invite history marks the code as used", web_invite in team_with_sk.text)

    check("the access page has no direct storekeeper grant",
          "Назначить завхоза" not in team_with_sk.text)
    sk_edit_page = browser.get(f"{BASE_URL}/app/people/{sk_id}/edit")
    check("the leader can reset a storekeeper's password on the person page",
          f'action="/app/people/{sk_id}/password"' in sk_edit_page.text)
    members = api.get(f"{BASE_URL}/api/clubs/{club_id}/members", headers=auth).json()

    removed = browser.post(
        f"{BASE_URL}/app/team/storekeepers/{club_id}/{sk_id}/remove",
        allow_redirects=False, data={"csrf_token": csrf})
    check("leader removes a storekeeper through the web form",
          removed.status_code == 303
          and "ok=member_removed" in removed.headers.get("location", ""),
          f"{removed.status_code} {removed.headers.get('location')}")
    members_after = api.get(f"{BASE_URL}/api/clubs/{club_id}/members", headers=auth).json()
    check("the removed person is no longer in the club",
          not any(m["user_id"] == sk_id for m in members_after), members_after)

    sk_after_removal = sk_browser.get(f"{BASE_URL}/app/items")
    check("a person without a staff role sees the tourist stub",
          "Доступ пока только для сотрудников клуба" in sk_after_removal.text)
    sk_export = sk_browser.get(
        f"{BASE_URL}/app/items/export", params={"format": "csv"})
    check("a person without a staff role cannot export the list",
          sk_export.status_code == 403, sk_export.status_code)

    logout = browser.post(f"{BASE_URL}/logout", allow_redirects=False)
    check("logout clears the session",
          logout.status_code == 303 and "myequip_session" not in browser.cookies,
          logout.status_code)
    after_logout = browser.get(f"{BASE_URL}/app/items", allow_redirects=False)
    check("after logout the page redirects to /login",
          after_logout.status_code == 303 and "/login" in after_logout.headers.get("location", ""),
          after_logout.status_code)

    # ---------- 13. File logging ----------
    # Only checked when the server writes logs to a known local folder:
    # $env:LOG_DIR='logs_test'; $env:MYEQUIP_LOG_DIR='logs_test'
    log_dir = os.environ.get("MYEQUIP_LOG_DIR")
    if log_dir:
        log_dir = Path(log_dir)
        security_log = log_dir / "security.log"
        security_text = (security_log.read_text(encoding="utf-8")
                         if security_log.exists() else "")
        check("security events are written to security.log",
              "login ok" in security_text, str(security_log))
        check("failed logins are written to security.log",
              "login failed" in security_text, str(security_log))
        check("application log file is created",
              (log_dir / "app.log").exists(), str(log_dir / "app.log"))

    print()
    if FAILURES:
        print(f"RESULT: {len(FAILURES)} FAILED -> {FAILURES}")
        return 1
    print("RESULT: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
