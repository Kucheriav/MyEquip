"""
Smoke test for the MyEquip API (authenticated mode, role model).

Checks auth + typed invites + roles + club isolation + the domain workflow
against a running server (default http://127.0.0.1:8000):

    bootstrap invite -> first leader -> club/storages
    -> leader invite -> tourist upgrade (same id)
    -> storekeeper invite -> storekeeper registration
    -> storekeeper may work with items but not manage the club
    -> foreign leader sees nothing
    -> issue/return -> breakdown/repair -> transfer
    -> storekeepers join a club only by invite; passwords; invite claims

Usage:
    python scripts/smoke_test.py            # against 127.0.0.1:8000
    python scripts/smoke_test.py BASE_URL   # custom base URL
"""
import base64
import hashlib
import os
import sys
import time
from datetime import date, datetime, timedelta

import requests

BASE_URL = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000") + "/api"

# The first leader invite code is written here by the server bootstrap
INVITE_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "invite_code.txt")

today = date.today()
stamp = datetime.now().strftime("%Y%m%d%H%M%S%f")  # unique suffix per run

failures = []


def check(name, response, expected_status=200):
    ok = response.status_code == expected_status
    print(f"{'PASS' if ok else 'FAIL'}  {name}: {response.status_code} (expected {expected_status})")
    if not ok:
        failures.append(name)
        try:
            print("      ->", response.json())
        except Exception:
            print("      ->", response.text[:200])
        return None
    if response.status_code == 204 or not response.content:
        return True
    return response.json()


def expect(name, condition, detail=""):
    if condition:
        print(f"PASS  {name}")
    else:
        print(f"FAIL  {name} {detail}")
        failures.append(name)


def register(phone, invite_code, name="Тест", surname="Тестов", password="pw123456", email=None):
    return requests.post(f"{BASE_URL}/auth/register", json={
        "name": name, "surname": surname, "phone": phone,
        "email": email, "password": password, "invite_code": invite_code,
    })


def login(login_value, password):
    return requests.post(f"{BASE_URL}/auth/login", json={
        "login": login_value, "password": password,
    })


# ============ 0. Invite bootstrap ============
if not os.path.exists(INVITE_FILE):
    print(f"FAIL  invite_code.txt not found at {INVITE_FILE}")
    sys.exit(1)
first_code = None
for line in open(INVITE_FILE, encoding="utf-8"):
    line = line.strip()
    if len(line) == 8 and line.isalnum():
        first_code = line
        break
expect("invite code found in invite_code.txt", bool(first_code), first_code or "")

# ============ 1. Registration is impossible without / with a bad code ============
check(
    "register without invite code rejected",
    requests.post(f"{BASE_URL}/auth/register", json={
        "name": "X", "surname": "Y", "phone": "+70000000000",
        "password": "pw123456", "invite_code": "",
    }),
    400,
)
check(
    "register with wrong invite code rejected",
    requests.post(f"{BASE_URL}/auth/register", json={
        "name": "X", "surname": "Y", "phone": "+70000000001",
        "password": "pw123456", "invite_code": "DEADBEEF",
    }),
    400,
)

# ============ 2. First leader registers with the bootstrap code ============
leader_phone = f"+7900{stamp[-7:]}"
leader = check(
    "first leader registers with bootstrap code",
    register(leader_phone, first_code, name="Анна", surname="Руководительева",
             password="Leader-pass1", email=f"anna-{stamp}@example.com"),
    201,
)
expect("first leader status is 'full'", leader and leader["status"] == "full", leader)
expect("first leader role is 'leader'", leader and leader["role"] == "leader", leader)
expect("first leader starts without clubs", leader and leader["club_ids"] == [], leader)
leader_id = leader["id"] if leader else None

check(
    "first leader logs in",
    login(leader_phone, "Leader-pass1"),
)
login_resp = login(leader_phone, "Leader-pass1")
token = login_resp.json()["access_token"] if login_resp.status_code == 200 else ""
auth = {"Authorization": f"Bearer {token}"}

me = check("GET /auth/me", requests.get(f"{BASE_URL}/auth/me", headers=auth))
expect("me reports leader role", me and me["role"] == "leader", me)

check(
    "bootstrap code is single-use",
    register("+79990000001", first_code),
    400,
)

# ============ 3. Leader creates a club and storages ============
club = check("create club", requests.post(
    f"{BASE_URL}/clubs/", headers=auth, json={"name": f"test-club-{stamp}"}), 201)
club_id = club["id"]

me = requests.get(f"{BASE_URL}/auth/me", headers=auth).json()
expect("leader is a member of the created club", club_id in me["club_ids"], me)

storage = check(
    "create storage",
    requests.post(f"{BASE_URL}/storages/", headers=auth, json={
        "name": f"test-storage-{stamp}", "address": "ул. Лесная, 1", "club_id": club_id,
    }),
    201,
)
storage_id = storage["id"]
storage2 = check(
    "create second storage",
    requests.post(f"{BASE_URL}/storages/", headers=auth, json={
        "name": f"test-storage2-{stamp}", "address": "ул. Горная, 2", "club_id": club_id,
    }),
    201,
)
storage2_id = storage2["id"]

# ============ 4. Leader generates typed invite codes ============
invite_leader2 = check(
    "leader creates an independent-leader invite",
    requests.post(f"{BASE_URL}/invites/", headers=auth, json={"role": "leader"}), 201,
)
invite_sk = check(
    "leader creates a storekeeper invite for their club",
    requests.post(f"{BASE_URL}/invites/", headers=auth, json={
        "role": "storekeeper", "club_id": club_id}), 201,
)
expect("storekeeper invite carries the club",
       invite_sk and invite_sk["club_id"] == club_id, invite_sk)

check(
    "storekeeper invite without a club rejected",
    requests.post(f"{BASE_URL}/invites/", headers=auth, json={"role": "storekeeper"}),
    400,
)
check("leader lists their invites", requests.get(f"{BASE_URL}/invites/", headers=auth))
check("anonymous cannot create invites", requests.post(
    f"{BASE_URL}/invites/", json={"role": "leader"}), 401)

# ============ 5. Tourist upgrade by phone match (history preserved) ============
tourist_phone = f"+7903{stamp[-7:]}"
tourist = check(
    "leader records a tourist in the club",
    requests.post(f"{BASE_URL}/users/", headers=auth, json={
        "club_id": club_id,
        "name": "Борис", "surname": "Туристов", "last_name": None,
        "email": None, "phone": tourist_phone,
        "pswd_hash": None, "status": "guest",
    }),
    201,
)
tourist_id = tourist["id"] if tourist else None
expect("tourist is a club member", tourist and club_id in tourist["club_ids"], tourist)

check(
    "tourist creation without a club rejected",
    requests.post(f"{BASE_URL}/users/", headers=auth, json={
        "name": "Без", "surname": "Клуба", "phone": f"+7908{stamp[-7:]}",
        "pswd_hash": None, "status": "guest",
    }),
    400,
)

upgraded = check(
    "tourist registers with same phone + leader invite",
    register(tourist_phone, invite_leader2["code"],
             name="Борис", surname="Туристов",
             password="Tourist-pass1", email=f"boris-new-{stamp}@example.com"),
    201,
)
expect("upgrade keeps the same user id (history preserved)",
       upgraded and upgraded["id"] == tourist_id,
       f"tourist_id={tourist_id}, upgraded_id={upgraded and upgraded['id']}")
expect("upgraded user becomes a leader", upgraded and upgraded["role"] == "leader")
expect("upgraded leader keeps the old membership",
       upgraded and club_id in upgraded["club_ids"], upgraded)
check(
    "upgraded tourist logs in by phone",
    login(tourist_phone, "Tourist-pass1"),
)

# Legacy record (client-side sha256 hash from old GUI) is also upgradeable
legacy_phone = f"+7904{stamp[-7:]}"
legacy = check(
    "leader records a tourist (legacy sha256 hash)",
    requests.post(f"{BASE_URL}/users/", headers=auth, json={
        "club_id": club_id,
        "name": "Вера", "surname": "Легаси", "last_name": None,
        "email": f"vera-{stamp}@example.com", "phone": legacy_phone,
        "pswd_hash": hashlib.sha256("legacy".encode()).hexdigest(),
        "status": "guest",
    }),
    201,
)
legacy_id = legacy["id"] if legacy else None
invite3 = check("leader creates another leader invite", requests.post(
    f"{BASE_URL}/invites/", headers=auth, json={"role": "leader"}), 201)
upgraded2 = check(
    "legacy tourist registers with same phone + invite",
    register(legacy_phone, invite3["code"], name="Вера", surname="Легаси",
             password="Legacy-pass1", email=f"vera-new-{stamp}@example.com"),
    201,
)
expect("legacy upgrade keeps the same user id",
       upgraded2 and upgraded2["id"] == legacy_id,
       f"legacy_id={legacy_id}, upgraded_id={upgraded2 and upgraded2['id']}")

# A real (bcrypt) account cannot be re-registered on the same phone
invite4 = check("leader creates one more leader invite", requests.post(
    f"{BASE_URL}/invites/", headers=auth, json={"role": "leader"}), 201)
hijack = register(tourist_phone, invite4["code"], name="Злодей", surname="Похититель",
                  password="Hijack-pass1")
expect("re-registration on a protected phone rejected with 400",
       hijack.status_code == 400, hijack.status_code)

# Two tourists without email must both be creatable
check(
    "leader records tourist #1 without email",
    requests.post(f"{BASE_URL}/users/", headers=auth, json={
        "club_id": club_id,
        "name": "Без", "surname": "Почты-1", "phone": f"+7905{stamp[-7:]}",
        "email": None, "status": "guest",
    }),
    201,
)
no_email_2 = requests.post(f"{BASE_URL}/users/", headers=auth, json={
    "club_id": club_id,
    "name": "Без", "surname": "Почты-2", "phone": f"+7906{stamp[-7:]}",
    "email": None, "status": "guest",
})
expect("leader records tourist #2 without email (no false duplicate)",
       no_email_2.status_code == 201, no_email_2.status_code)

dup_email = requests.post(f"{BASE_URL}/users/", headers=auth, json={
    "club_id": club_id,
    "name": "Дубль", "surname": "Почты", "phone": f"+7907{stamp[-7:]}",
    "email": f"boris-new-{stamp}@example.com", "status": "guest",
})
expect("duplicate email rejected with 400", dup_email.status_code == 400, dup_email.status_code)

dup_phone = requests.post(f"{BASE_URL}/users/", headers=auth, json={
    "club_id": club_id,
    "name": "Дубль", "surname": "Телефона", "phone": f"+7905{stamp[-7:]}",
    "email": None, "status": "guest",
})
expect("duplicate phone rejected with readable 400", dup_phone.status_code == 400, dup_phone.status_code)

# ============ 6. Storekeeper registration and permissions ============
sk_phone = f"+7910{stamp[-7:]}"
storekeeper = check(
    "storekeeper registers with the storekeeper invite",
    register(sk_phone, invite_sk["code"], name="Степан", surname="Кладовщиков",
             password="Store-pass1", email=f"sk-{stamp}@example.com"),
    201,
)
sk_id = storekeeper["id"] if storekeeper else None
expect("storekeeper role is 'storekeeper'",
       storekeeper and storekeeper["role"] == "storekeeper", storekeeper)
expect("storekeeper belongs only to the invite's club",
       storekeeper and storekeeper["club_ids"] == [club_id], storekeeper)

check("storekeeper logs in", login(sk_phone, "Store-pass1"))
sk_login = login(sk_phone, "Store-pass1")
sk_token = sk_login.json()["access_token"] if sk_login.status_code == 200 else ""
sk_auth = {"Authorization": f"Bearer {sk_token}"}

sk_me = requests.get(f"{BASE_URL}/auth/me", headers=sk_auth).json()
expect("storekeeper /auth/me reports role and club",
       sk_me.get("role") == "storekeeper" and sk_me.get("club_ids") == [club_id], sk_me)

# The GUI needs per-club roles to offer only staff as givers
users_payload = requests.get(f"{BASE_URL}/users", headers=auth).json()
sk_row = next((u for u in users_payload if u["id"] == sk_id), None)
expect("users expose per-club roles",
       sk_row is not None and any(
           m["club_id"] == club_id and m["role"] == "storekeeper"
           for m in sk_row.get("memberships", [])),
       sk_row)

check("storekeeper cannot create a club", requests.post(
    f"{BASE_URL}/clubs/", headers=sk_auth, json={"name": f"sk-club-{stamp}"}), 403)
check("storekeeper cannot create a storage", requests.post(
    f"{BASE_URL}/storages/", headers=sk_auth, json={
        "name": "sk-storage", "club_id": club_id}), 403)
check("storekeeper cannot create a category", requests.post(
    f"{BASE_URL}/categories/", headers=sk_auth, json={
        "title": "sk-category", "club_id": club_id}), 403)
check("storekeeper cannot create a person", requests.post(
    f"{BASE_URL}/users/", headers=sk_auth, json={
        "club_id": club_id, "name": "Нельзя", "surname": "Создать",
        "phone": f"+7911{stamp[-7:]}", "status": "guest"}), 403)
check("storekeeper cannot create a parameter", requests.post(
    f"{BASE_URL}/parameters/", headers=sk_auth, json={
        "name": f"sk-param-{stamp}", "param_type": "str"}), 403)
check("storekeeper can read people of the club", requests.get(
    f"{BASE_URL}/users/", headers=sk_auth))

# ============ 7. Domain workflow (leader) ============
user = check(
    "create user (giver, member of the club)",
    requests.post(f"{BASE_URL}/users/", headers=auth, json={
        "club_id": club_id,
        "name": "Иван", "surname": "Тестов", "last_name": None,
        "email": f"ivan-{stamp}@example.com", "phone": f"+7901{stamp[-7:]}",
        "pswd_hash": hashlib.sha256("test-password".encode()).hexdigest(),
        "status": "full",
    }),
    201,
)
user_id = user["id"]
user2 = check(
    "create user (getter, member of the club)",
    requests.post(f"{BASE_URL}/users/", headers=auth, json={
        "club_id": club_id,
        "name": "Мария", "surname": "Петрова", "last_name": None,
        "email": f"maria-{stamp}@example.com", "phone": f"+7902{stamp[-7:]}",
        "pswd_hash": hashlib.sha256("test-password".encode()).hexdigest(),
        "status": "full",
    }),
    201,
)
user2_id = user2["id"]

category = check(
    "create category",
    requests.post(f"{BASE_URL}/categories/", headers=auth, json={
        "title": "Палатки", "club_id": club_id, "parent_id": None,
    }),
    201,
)
category_id = category["id"]

parameter = check(
    "create parameter",
    requests.post(f"{BASE_URL}/parameters/", headers=auth, json={
        "name": f"Вместимость-{stamp}", "param_type": "int",
    }),
    201,
)
parameter_id = parameter["id"]
value = check(
    "create value",
    requests.post(f"{BASE_URL}/values/", headers=auth, json={
        "value": "4", "parameter_id": parameter_id}),
    201,
)
value_id = value["id"]

# The item belongs to the club; it has no owner field any more
item = check(
    "create item",
    requests.post(f"{BASE_URL}/items/", headers=auth, json={
        "name": "Палатка North Face", "category_id": category_id,
        "storage_id": storage_id, "status": "available",
        "serial_number": f"SN-{stamp}",
    }),
    201,
)
item_id = item["id"]
expect("item gets the club from its category/storage", item and item["club_id"] == club_id, item)

check(
    "category and storage from different clubs rejected",
    requests.post(f"{BASE_URL}/items/", headers=auth, json={
        "name": "Чужая палатка", "category_id": category_id,
        "storage_id": 999999, "status": "available",
    }),
    404,
)

# ============ 8. Storekeeper equipment operations ============
sk_item = check(
    "storekeeper creates an item",
    requests.post(f"{BASE_URL}/items/", headers=sk_auth, json={
        "name": "Спальник", "category_id": category_id,
        "storage_id": storage_id, "status": "available",
    }),
    201,
)
sk_item_id = sk_item["id"] if sk_item else None

check(
    "storekeeper updates the item",
    requests.put(f"{BASE_URL}/items/{sk_item_id}", headers=sk_auth, json={
        "name": "Спальник тёплый"}),
    200,
)
check(
    "storekeeper cannot delete the item",
    requests.delete(f"{BASE_URL}/items/{sk_item_id}", headers=sk_auth),
    403,
)
check(
    "storekeeper attaches a parameter value to an item",
    requests.post(f"{BASE_URL}/item-parameters/", headers=sk_auth, json={
        "item_id": item_id, "parameter_id": parameter_id,
        "value_id": value_id, "custom_value": None,
    }),
    201,
)
check(
    "storekeeper cannot attach a parameter to a category",
    requests.post(f"{BASE_URL}/categories/{category_id}/parameters", headers=sk_auth,
                  json={"parameter_id": parameter_id}),
    403,
)

# ============ 9. Category parameters: attach, duplicates, inheritance ============
attach_resp = requests.post(
    f"{BASE_URL}/categories/{category_id}/parameters", headers=auth,
    json={"parameter_id": parameter_id},
)
expect("attach parameter to category", attach_resp.status_code == 201, attach_resp.status_code)

dup_attach = requests.post(
    f"{BASE_URL}/categories/{category_id}/parameters", headers=auth,
    json={"parameter_id": parameter_id},
)
expect("double attach rejected with 400", dup_attach.status_code == 400, dup_attach.status_code)

own_params = requests.get(
    f"{BASE_URL}/categories/{category_id}/parameters", headers=auth).json()
expect(
    "own category parameter listed as not inherited",
    any(p["id"] == parameter_id and not p["inherited"] for p in own_params),
    own_params,
)

child_category = check(
    "create child category",
    requests.post(f"{BASE_URL}/categories/", headers=auth, json={
        "title": "Зимние палатки", "club_id": club_id, "parent_id": category_id,
    }),
    201,
)
child_category_id = child_category["id"]

child_params_all = requests.get(
    f"{BASE_URL}/categories/{child_category_id}/parameters?include_inherited=true", headers=auth).json()
expect(
    "child inherits parent's parameter (inherited=True)",
    any(p["id"] == parameter_id and p["inherited"] for p in child_params_all),
    child_params_all,
)
child_params_own = requests.get(
    f"{BASE_URL}/categories/{child_category_id}/parameters?include_inherited=false", headers=auth).json()
expect(
    "child's own-only list excludes inherited parameter",
    all(p["id"] != parameter_id for p in child_params_own),
    child_params_own,
)

child_item = check(
    "create item in child category",
    requests.post(f"{BASE_URL}/items/", headers=auth, json={
        "name": "Зимняя палатка", "category_id": child_category_id,
        "storage_id": storage_id, "status": "available",
    }),
    201,
)
free_value = check(
    "store free-input parameter value on item",
    requests.post(f"{BASE_URL}/item-parameters/", headers=auth, json={
        "item_id": child_item["id"], "parameter_id": parameter_id,
        "value_id": None, "custom_value": "6",
    }),
    201,
)
item_values = requests.get(
    f"{BASE_URL}/item-parameters/item/{child_item['id']}", headers=auth).json()
expect(
    "item parameter value readable back",
    any(v["parameter_id"] == parameter_id and v["custom_value"] == "6" for v in item_values),
    item_values,
)
requests.delete(f"{BASE_URL}/item-parameters/{free_value['id']}", headers=auth)
check("leader deletes an item", requests.delete(
    f"{BASE_URL}/items/{child_item['id']}", headers=auth), 204)

detach_resp = requests.delete(
    f"{BASE_URL}/categories/{category_id}/parameters/{parameter_id}", headers=auth)
expect("detach parameter from category", detach_resp.status_code == 204, detach_resp.status_code)
re_params = requests.get(
    f"{BASE_URL}/categories/{child_category_id}/parameters?include_inherited=true", headers=auth).json()
expect(
    "detached parameter disappears from child's inherited set",
    all(p["id"] != parameter_id for p in re_params),
    re_params,
)

# ============ 9b. Global property usage and safe deletion ============
usage_rows = requests.get(f"{BASE_URL}/parameters/usage", headers=auth).json()
usage_by_id = {row["parameter_id"]: row for row in usage_rows}
expect(
    "usage counters: a detached property is still used by an item",
    usage_by_id.get(parameter_id, {}).get("categories") == 0
    and usage_by_id.get(parameter_id, {}).get("items") == 1,
    usage_by_id.get(parameter_id),
)

check(
    "a property used by items cannot be deleted",
    requests.delete(f"{BASE_URL}/parameters/{parameter_id}", headers=auth),
    400,
)
expect(
    "the blocked property still exists",
    requests.get(f"{BASE_URL}/parameters/{parameter_id}", headers=auth).status_code == 200,
)

attached_only = check(
    "create a property that is only attached",
    requests.post(f"{BASE_URL}/parameters/", headers=auth, json={
        "name": f"Только-привязка-{stamp}", "param_type": "str",
    }),
    201,
)
attached_only_id = attached_only["id"]
check(
    "attach the temporary property",
    requests.post(f"{BASE_URL}/categories/{category_id}/parameters", headers=auth,
                  json={"parameter_id": attached_only_id}),
    201,
)
attached_usage = requests.get(f"{BASE_URL}/parameters/usage", headers=auth).json()
expect(
    "usage counters: the property is attached to one category",
    next((row for row in attached_usage
          if row["parameter_id"] == attached_only_id), {}).get("categories") == 1,
)
check(
    "an attached property cannot be deleted",
    requests.delete(f"{BASE_URL}/parameters/{attached_only_id}", headers=auth),
    400,
)
check(
    "detach the temporary property",
    requests.delete(
        f"{BASE_URL}/categories/{category_id}/parameters/{attached_only_id}",
        headers=auth),
    204,
)
check(
    "a detached unused property is deleted",
    requests.delete(f"{BASE_URL}/parameters/{attached_only_id}", headers=auth),
    204,
)
check(
    "the deleted property is gone",
    requests.get(f"{BASE_URL}/parameters/{attached_only_id}", headers=auth),
    404,
)

free_param = check(
    "create a free property",
    requests.post(f"{BASE_URL}/parameters/", headers=auth, json={
        "name": f"Свободное-{stamp}", "param_type": "str",
    }),
    201,
)
free_param_id = free_param["id"]
free_usage = requests.get(f"{BASE_URL}/parameters/usage", headers=auth).json()
expect(
    "usage counters: a fresh property is unused",
    next((row for row in free_usage
          if row["parameter_id"] == free_param_id), {}).get("items") == 0,
)
check(
    "a free property is deleted",
    requests.delete(f"{BASE_URL}/parameters/{free_param_id}", headers=auth),
    204,
)
check(
    "the free property is gone",
    requests.get(f"{BASE_URL}/parameters/{free_param_id}", headers=auth),
    404,
)

# ============ 10. Distribution: issue by leader, return by storekeeper ============
check(
    "issue where the giver is a tourist rejected with 400",
    requests.post(f"{BASE_URL}/distributions/", headers=auth, json={
        "item_id": item_id, "giver_id": user2_id, "getter_id": user_id,
        "date": today.isoformat(), "status": "issued",
    }),
    400,
)
distribution = check(
    "leader issues the item",
    requests.post(f"{BASE_URL}/distributions/", headers=auth, json={
        "item_id": item_id, "giver_id": leader_id, "getter_id": user2_id,
        "date": today.isoformat(),
        "expiration_date": (today + timedelta(days=14)).isoformat(),
        "status": "issued", "comment": "на поход выходного дня",
    }),
    201,
)
distribution_id = distribution["id"]
issued_item = requests.get(f"{BASE_URL}/items/{item_id}", headers=sk_auth).json()
expect("item status is 'issued' after issue", issued_item["status"] == "issued", issued_item["status"])

extended = requests.put(f"{BASE_URL}/distributions/{distribution_id}", headers=auth,
                        json={"status": "extended"})
expect("leader extends the issue", extended.status_code == 200, extended.status_code)
active_issues = requests.get(
    f"{BASE_URL}/distributions/active/", headers=auth).json()
expect("a prolonged issue is still listed as active",
       any(row["id"] == distribution_id for row in active_issues), active_issues)

check(
    "storekeeper cannot issue an unavailable item twice",
    requests.post(f"{BASE_URL}/distributions/", headers=sk_auth, json={
        "item_id": item_id, "giver_id": sk_id, "getter_id": user2_id,
        "date": today.isoformat(), "status": "issued",
    }),
    400,
)
check(
    "acceptance by a tourist rejected with 400",
    requests.post(f"{BASE_URL}/distributions/{distribution_id}/return", headers=sk_auth, json={
        "accepter_id": user2_id, "accepting_date": today.isoformat(),
    }),
    400,
)
check(
    "storekeeper returns the item (POST /return)",
    requests.post(f"{BASE_URL}/distributions/{distribution_id}/return", headers=sk_auth, json={
        "accepter_id": sk_id, "accepting_date": today.isoformat(),
    }),
    200,
)
returned_item = requests.get(f"{BASE_URL}/items/{item_id}", headers=sk_auth).json()
expect("item status is 'available' after return",
       returned_item["status"] == "available", returned_item["status"])
check(
    "double return rejected with 400",
    requests.post(f"{BASE_URL}/distributions/{distribution_id}/return", headers=auth, json={}),
    400,
)

# ============ 10b. Models, batches and grouped issue/return ============
carabiner_model = f"Карабин-{stamp}"
lantern_model = f"Фонарь-{stamp}"
batch_units = [
    {
        "name": f"{carabiner_model} №{index}", "model": carabiner_model,
        "category_id": category_id, "storage_id": storage_id,
        "status": "available",
        "serial_number": f"{carabiner_model}-SN-{index}",
    }
    for index in range(1, 4)
] + [
    {
        "name": f"{lantern_model} №{index}", "model": lantern_model,
        "category_id": category_id, "storage_id": storage_id,
        "status": "available",
    }
    for index in range(1, 3)
]
batch = check(
    "create a two-model batch in one transaction",
    requests.post(f"{BASE_URL}/items/batch", headers=auth,
                  json={"items": batch_units}),
    201,
)
expect("the batch returns every created unit",
       batch and len(batch) == 5
       and all(row["model"] in (carabiner_model, lantern_model)
               for row in batch), batch)

groups = requests.get(
    f"{BASE_URL}/items/groups", headers=auth,
    params={"club_id": club_id, "q": carabiner_model}).json()
group = next(
    (row for row in groups
     if row["model"] == carabiner_model and row["club_id"] == club_id), None)
expect("the grouped list folds the batch into one model row",
       group and group["total"] == 3 and group["available"] == 3, group)

lanterns_before = requests.get(
    f"{BASE_URL}/items/", headers=auth,
    params={"model": lantern_model}).json()
duplicate_serial = requests.post(f"{BASE_URL}/items/batch", headers=auth, json={
    "items": [
        {**batch_units[0], "name": "Дубль"},
        {**batch_units[4], "name": "Ещё один",
         "serial_number": f"{lantern_model}-SN-dup"},
    ],
})
expect("a duplicate serial rolls the whole batch back",
       duplicate_serial.status_code == 400
       and len(requests.get(f"{BASE_URL}/items/", headers=auth,
                            params={"model": lantern_model}).json())
       == len(lanterns_before), duplicate_serial.status_code)

batch_issue = check(
    "issue two models in one atomic batch",
    requests.post(f"{BASE_URL}/distributions/batch", headers=auth, json={
        "club_id": club_id, "giver_id": leader_id, "getter_id": user2_id,
        "date": today.isoformat(),
        "expiration_date": (today + timedelta(days=7)).isoformat(),
        "comment": "партия",
        "lines": [
            {"category_id": category_id, "model": carabiner_model,
             "quantity": 2},
            {"category_id": category_id, "model": lantern_model,
             "quantity": 1},
        ],
    }),
    201,
)
batch_distribution_ids = [row["id"] for row in batch_issue or []]
expect("a two-line issue creates three distributions",
       len(batch_distribution_ids) == 3, batch_issue)

carabiners = requests.get(
    f"{BASE_URL}/items/", headers=auth,
    params={"model": carabiner_model}).json()
lanterns = requests.get(
    f"{BASE_URL}/items/", headers=auth,
    params={"model": lantern_model}).json()
expect("only the requested units become 'issued'",
       sum(1 for row in carabiners if row["status"] == "issued") == 2
       and sum(1 for row in carabiners if row["status"] == "available") == 1
       and sum(1 for row in lanterns if row["status"] == "issued") == 1,
       {"carabiners": [r["status"] for r in carabiners],
        "lanterns": [r["status"] for r in lanterns]})

active = requests.get(f"{BASE_URL}/distributions/active/", headers=auth).json()
active_ids = {row["id"] for row in active}
expect("all batch distributions are active",
       len(active_ids & set(batch_distribution_ids)) == 3, active)

check(
    "an over-sized batch line is rejected without side effects",
    requests.post(f"{BASE_URL}/distributions/batch", headers=auth, json={
        "club_id": club_id, "giver_id": leader_id, "getter_id": user2_id,
        "date": today.isoformat(),
        "lines": [{"category_id": category_id, "model": lantern_model,
                   "quantity": 99}],
    }),
    400,
)
# Two of the three carabiners are issued, so a batch of three cannot
# move: the services only pick available units and roll the whole line
# back when there are fewer of them than requested.
check(
    "issued units are not moved by a batch transfer",
    requests.post(f"{BASE_URL}/transfers/batch", headers=auth, json={
        "club_id": club_id, "from_storage_id": storage_id,
        "to_storage_id": storage2_id, "date": today.isoformat(),
        "mover_id": leader_id,
        "lines": [{"category_id": category_id, "model": carabiner_model,
                   "quantity": 3}],
    }),
    400,
)
carabiners_after_failed_move = requests.get(
    f"{BASE_URL}/items/", headers=auth,
    params={"model": carabiner_model}).json()
expect("a rejected batch transfer moves nothing",
       all(row["storage_id"] == storage_id
           for row in carabiners_after_failed_move),
       [row["storage_id"] for row in carabiners_after_failed_move])

returned_batch = check(
    "accept the whole batch at once",
    requests.post(f"{BASE_URL}/distributions/return-batch", headers=auth, json={
        "distribution_ids": batch_distribution_ids,
        "accepter_id": sk_id, "accepting_date": today.isoformat(),
    }),
    200,
)
expect("every batch distribution is returned",
       returned_batch and len(returned_batch) == 3
       and all(row["status"] == "returned" for row in returned_batch),
       returned_batch)
check(
    "a repeated batch acceptance is rejected",
    requests.post(f"{BASE_URL}/distributions/return-batch", headers=auth,
                  json={"distribution_ids": batch_distribution_ids,
                        "accepter_id": sk_id}),
    400,
)

batch_transfer = check(
    "move one unit of the model in a batch transfer",
    requests.post(f"{BASE_URL}/transfers/batch", headers=auth, json={
        "club_id": club_id, "from_storage_id": storage_id,
        "to_storage_id": storage2_id, "date": today.isoformat(),
        "mover_id": leader_id,
        "lines": [{"category_id": category_id, "model": carabiner_model,
                   "quantity": 1}],
    }),
    201,
)
moved_item_id = batch_transfer[0]["item_id"] if batch_transfer else None
moved_item = requests.get(
    f"{BASE_URL}/items/{moved_item_id}", headers=auth).json()
expect("the batch transfer moves exactly one unit to the destination",
       moved_item and moved_item["storage_id"] == storage2_id,
       f"storage_id={moved_item and moved_item['storage_id']}")

# ============ 11. Breakdown (storekeeper) ============
breakdown = check(
    "storekeeper reports a breakdown",
    requests.post(f"{BASE_URL}/breakdowns/", headers=sk_auth, json={
        "item_id": item_id, "comment": "сломана дуга",
        "date": today.isoformat(), "repairer_id": None,
    }),
    201,
)
breakdown_id = breakdown["id"]
maintenance_item = requests.get(f"{BASE_URL}/items/{item_id}", headers=sk_auth).json()
expect("item status is 'maintenance' after breakdown",
       maintenance_item["status"] == "maintenance", maintenance_item["status"])
check(
    "storekeeper marks the item repaired",
    requests.post(f"{BASE_URL}/breakdowns/{breakdown_id}/repair", headers=sk_auth, json={
        "repairer_id": user_id, "repaired_date": today.isoformat(),
    }),
    200,
)
repaired_item = requests.get(f"{BASE_URL}/items/{item_id}", headers=sk_auth).json()
expect("item status is 'available' after repair",
       repaired_item["status"] == "available", repaired_item["status"])

# ============ 12. Transfer between storages of the same club ============
check(
    "transfer with a tourist as mover rejected with 400",
    requests.post(f"{BASE_URL}/transfers/", headers=sk_auth, json={
        "item_id": item_id, "from_storage_id": storage_id, "to_storage_id": storage2_id,
        "date": today.isoformat(), "mover_id": user2_id,
    }),
    400,
)
check(
    "storekeeper transfers the item to storage2",
    requests.post(f"{BASE_URL}/transfers/", headers=sk_auth, json={
        "item_id": item_id, "from_storage_id": storage_id, "to_storage_id": storage2_id,
        "date": today.isoformat(), "mover_id": sk_id,
        "comment": "передали на другой склад",
    }),
    201,
)
moved_item = requests.get(f"{BASE_URL}/items/{item_id}", headers=sk_auth).json()
expect("item storage updated after transfer",
       moved_item["storage_id"] == storage2_id,
       f"got {moved_item['storage_id']}, expected {storage2_id}")
check(
    "transfer from a wrong source rejected with 400",
    requests.post(f"{BASE_URL}/transfers/", headers=auth, json={
        "item_id": item_id, "from_storage_id": storage_id, "to_storage_id": storage2_id,
        "date": today.isoformat(),
    }),
    400,
)
check("transfer history", requests.get(f"{BASE_URL}/transfers/item/{item_id}", headers=auth))

# ============ 13. Foreign leader sees nothing ============
foreign_phone = f"+7920{stamp[-7:]}"
invite_foreign = check("leader creates an invite for a foreign leader", requests.post(
    f"{BASE_URL}/invites/", headers=auth, json={"role": "leader"}), 201)
foreign = check(
    "foreign leader registers",
    register(foreign_phone, invite_foreign["code"], name="Чужой", surname="Руководитель",
             password="Foreign-pass1", email=f"foreign-{stamp}@example.com"),
    201,
)
foreign_login = login(foreign_phone, "Foreign-pass1")
foreign_token = foreign_login.json()["access_token"] if foreign_login.status_code == 200 else ""
foreign_auth = {"Authorization": f"Bearer {foreign_token}"}

expect("foreign leader sees no clubs",
       requests.get(f"{BASE_URL}/clubs", headers=foreign_auth).json() == [])
expect("foreign leader sees no items",
       requests.get(f"{BASE_URL}/items", headers=foreign_auth).json() == [])
expect("foreign leader sees no people",
       requests.get(f"{BASE_URL}/users", headers=foreign_auth).json() == [])
check("foreign leader cannot read the club", requests.get(
    f"{BASE_URL}/clubs/{club_id}", headers=foreign_auth), 403)
check("foreign leader cannot read the item", requests.get(
    f"{BASE_URL}/items/{item_id}", headers=foreign_auth), 403)
check("foreign leader cannot create a storekeeper invite for a foreign club",
      requests.post(f"{BASE_URL}/invites/", headers=foreign_auth, json={
          "role": "storekeeper", "club_id": club_id}), 403)
check("foreign leader cannot read club members", requests.get(
    f"{BASE_URL}/clubs/{club_id}/members", headers=foreign_auth), 403)

# ============ 14. Leader grants the storekeeper a second club ============
club2 = check("leader creates a second club", requests.post(
    f"{BASE_URL}/clubs/", headers=auth, json={"name": f"test-club2-{stamp}"}), 201)
club2_id = club2["id"]
storage3 = check(
    "create a storage in the second club",
    requests.post(f"{BASE_URL}/storages/", headers=auth, json={
        "name": f"test-storage3-{stamp}", "address": "ул. Степная, 3",
        "club_id": club2_id,
    }),
    201,
)
storage3_id = storage3["id"]

check(
    "storekeeper cannot grant themselves a club",
    requests.post(f"{BASE_URL}/clubs/{club2_id}/members", headers=sk_auth, json={
        "user_id": sk_id, "role": "storekeeper"}),
    403,
)
check(
    "a storekeeper is never added to a club directly, only by invite",
    requests.post(f"{BASE_URL}/clubs/{club2_id}/members", headers=auth, json={
        "user_id": sk_id, "role": "storekeeper"}),
    400,
)
check(
    "transfer to another club's storage rejected with 400",
    requests.post(f"{BASE_URL}/transfers/", headers=sk_auth, json={
        "item_id": item_id, "from_storage_id": storage2_id, "to_storage_id": storage3_id,
        "date": today.isoformat(),
    }),
    400,
)

# ============ 14b. Phones, passwords and invite claims ============
time.sleep(1.1)  # tokens issued before a password change must be older than it
phone_8_login = login("8" + sk_phone[2:], "Store-pass1")
expect("login accepts the phone typed with 8", phone_8_login.status_code == 200, phone_8_login.text)
found_by_8 = requests.get(f"{BASE_URL}/users", headers=auth, params={"q": "8" + sk_phone[2:]}).json()
expect("people search finds a phone typed with 8",
       any(u["id"] == sk_id for u in found_by_8), found_by_8)

tourist_obj = check("leader records a tourist object", requests.post(f"{BASE_URL}/users/", headers=auth, json={
    "name": "Объект", "surname": "Туристов", "phone": f"+7960{stamp[-7:]}",
    "status": "guest", "club_id": club_id,
}), 201)
tourist_obj_id = tourist_obj["id"] if tourist_obj else 0
check("a tourist object cannot get a password", requests.put(
    f"{BASE_URL}/users/{tourist_obj_id}/password", headers=auth, json={"password": "Tourist-pass9"}), 403)
check("a storekeeper cannot reset passwords", requests.put(
    f"{BASE_URL}/users/{sk_id}/password", headers=sk_auth, json={"password": "Store-pass9"}), 403)
check("a short password is refused", requests.put(
    f"{BASE_URL}/users/{sk_id}/password", headers=auth, json={"password": "short"}), 400)
check("leader resets the storekeeper's password", requests.put(
    f"{BASE_URL}/users/{sk_id}/password", headers=auth, json={"password": "Reset-pass2"}), 204)
expect("the old password stops working", login(sk_phone, "Store-pass1").status_code == 401)
new_sk = login(sk_phone, "Reset-pass2")
expect("the new password works", new_sk.status_code == 200, new_sk.text)
new_sk_auth = {"Authorization": f"Bearer {new_sk.json().get('access_token', '')}"}
expect("the session opened before the reset is closed",
       requests.get(f"{BASE_URL}/auth/me", headers=sk_auth).status_code == 401)

check("a wrong current password is refused on change", requests.post(f"{BASE_URL}/auth/password", headers=new_sk_auth, json={
    "current_password": "wrong", "new_password": "Other-pass4"}), 400)
time.sleep(1.1)
own = requests.post(f"{BASE_URL}/auth/password", headers=new_sk_auth, json={
    "current_password": "Reset-pass2", "new_password": "Own-pass3"})
expect("a storekeeper changes their own password", own.status_code == 200, own.text)
own_auth = {"Authorization": f"Bearer {own.json().get('access_token', '')}"}
sk_auth = own_auth  # the storekeeper's sessions before this point are closed
expect("the fresh token after the change works",
       requests.get(f"{BASE_URL}/auth/me", headers=own_auth).status_code == 200)
expect("the token from before the change is closed",
       requests.get(f"{BASE_URL}/auth/me", headers=new_sk_auth).status_code == 401)

claim_phone = f"+7961{stamp[-7:]}"
claim_obj = check("leader records another tourist object", requests.post(f"{BASE_URL}/users/", headers=auth, json={
    "name": "Второй", "surname": "Объектов", "phone": claim_phone,
    "status": "guest", "club_id": club_id,
}), 201)
claim_obj_id = claim_obj["id"] if claim_obj else 0
other_club_invite = check("leader invites a storekeeper of the second club", requests.post(
    f"{BASE_URL}/invites/", headers=auth, json={"role": "storekeeper", "club_id": club2_id}), 201)
expect("a storekeeper invite of another club cannot take over a tourist record",
       register(claim_phone, other_club_invite["code"] if other_club_invite else "",
                name="Чужой", surname="Завхоз", password="Claim-pass1").status_code == 400)
same_club_invite = check("leader invites a storekeeper of this club", requests.post(
    f"{BASE_URL}/invites/", headers=auth, json={"role": "storekeeper", "club_id": club_id}), 201)
claimed = register(claim_phone, same_club_invite["code"] if same_club_invite else "",
                   name="Вася", surname="Болванчиков", password="Claim-pass2")
expect("a storekeeper invite of the same club upgrades the tourist record in place",
       claimed.status_code == 201 and claimed.json().get("id") == claim_obj_id, claimed.text)

# ============ 15. Acceptance with a storage change ============
distribution2 = check(
    "storekeeper issues the item again",
    requests.post(f"{BASE_URL}/distributions/", headers=sk_auth, json={
        "item_id": item_id, "giver_id": sk_id, "getter_id": user2_id,
        "date": today.isoformat(),
        "expiration_date": (today + timedelta(days=7)).isoformat(),
        "status": "issued",
    }),
    201,
)
distribution2_id = distribution2["id"] if distribution2 else None

check(
    "return into another club's storage rejected with 400",
    requests.post(f"{BASE_URL}/distributions/{distribution2_id}/return", headers=sk_auth, json={
        "accepter_id": sk_id, "accepting_date": today.isoformat(),
        "storage_id": storage3_id,
    }),
    400,
)

check(
    "return with a different storage of the club",
    requests.post(f"{BASE_URL}/distributions/{distribution2_id}/return", headers=sk_auth, json={
        "accepter_id": sk_id, "accepting_date": today.isoformat(),
        "storage_id": storage_id, "comment": "вернули на первый склад",
    }),
    200,
)
returned2_item = requests.get(f"{BASE_URL}/items/{item_id}", headers=sk_auth).json()
expect("item moved to the chosen storage on return",
       returned2_item["storage_id"] == storage_id,
       f"got {returned2_item['storage_id']}, expected {storage_id}")
expect("item is available after return", returned2_item["status"] == "available",
       returned2_item["status"])

item_transfers = requests.get(
    f"{BASE_URL}/transfers/item/{item_id}", headers=sk_auth).json()
accept_transfers = [
    t for t in item_transfers
    if t["from_storage_id"] == storage2_id and t["to_storage_id"] == storage_id
]
expect("acceptance with storage change recorded in transfer history",
       bool(accept_transfers), item_transfers)
if accept_transfers:
    record = accept_transfers[-1]
    expect("transfer on acceptance: mover = giver, receiver = accepter",
           record["mover_id"] == sk_id and record["receiver_id"] == sk_id,
           record)

# Returning without storage_id keeps the current storage
distribution3 = check(
    "storekeeper issues the item one more time",
    requests.post(f"{BASE_URL}/distributions/", headers=sk_auth, json={
        "item_id": item_id, "giver_id": sk_id, "getter_id": user2_id,
        "date": today.isoformat(), "status": "issued",
    }),
    201,
)
check(
    "return without storage_id accepted",
    requests.post(f"{BASE_URL}/distributions/{distribution3['id']}/return", headers=sk_auth, json={
        "accepter_id": sk_id, "accepting_date": today.isoformat(),
    }),
    200,
)
returned3_item = requests.get(f"{BASE_URL}/items/{item_id}", headers=sk_auth).json()
expect("item keeps its storage when none is chosen",
       returned3_item["storage_id"] == storage_id, returned3_item["storage_id"])

# ============ 15b. Duplication and safe deletion ============
PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "YAAAAAYAAjCB0C8AAAAASUVORK5CYII=")

dup_model = f"Дубль-{stamp}"
dup_units = check(
    "create numbered units for duplication",
    requests.post(f"{BASE_URL}/items/batch", headers=auth, json={"items": [
        {"name": f"{dup_model} №1", "model": dup_model,
         "category_id": category_id, "storage_id": storage_id,
         "status": "available", "serial_number": f"{dup_model}-SN-1"},
        {"name": f"{dup_model} №2", "model": dup_model,
         "category_id": category_id, "storage_id": storage_id,
         "status": "available"},
    ]}),
    201,
)
dup_source = dup_units[0] if dup_units else None
check(
    "attach a property to the source unit",
    requests.post(f"{BASE_URL}/item-parameters/", headers=auth, json={
        "item_id": dup_source["id"], "parameter_id": parameter_id,
        "value_id": value_id, "custom_value": None}),
    201,
)
check(
    "upload a photo to the source unit",
    requests.post(
        f"{BASE_URL}/item-photos/item/{dup_source['id']}", headers=auth,
        files={"file": ("pixel.png", PNG_1PX, "image/png")}),
    201,
)

copies = check(
    "leader duplicates a unit twice",
    requests.post(f"{BASE_URL}/items/{dup_source['id']}/duplicate",
                  headers=auth, json={"quantity": 2}),
    201,
)
expect("duplication returns two units", copies and len(copies) == 2, copies)
if copies:
    expect("copies continue the model numbering",
           [row["name"] for row in copies]
           == [f"{dup_model} №3", f"{dup_model} №4"], copies)
    expect("copies clear the unique serial number",
           all(row["serial_number"] is None for row in copies), copies)
    expect("copies are available and keep model/club/storage",
           all(row["status"] == "available"
               and row["model"] == dup_model
               and row["club_id"] == club_id
               and row["category_id"] == category_id
               and row["storage_id"] == storage_id
               for row in copies), copies)
    for copy in copies:
        copied_params = requests.get(
            f"{BASE_URL}/item-parameters/item/{copy['id']}",
            headers=auth).json()
        expect(f"properties are copied to unit {copy['id']}",
               any(p["parameter_id"] == parameter_id
                   and p["value_id"] == value_id for p in copied_params),
               copied_params)
        copied_photos = requests.get(
            f"{BASE_URL}/item-photos/item/{copy['id']}", headers=auth).json()
        expect(f"photos are copied to unit {copy['id']}",
               len(copied_photos) == 1
               and copied_photos[0]["size"] == len(PNG_1PX),
               copied_photos)

check(
    "an over-sized duplication is rejected",
    requests.post(f"{BASE_URL}/items/{dup_source['id']}/duplicate",
                  headers=auth, json={"quantity": 101}),
    400,
)
check(
    "a foreign leader cannot duplicate",
    requests.post(f"{BASE_URL}/items/{dup_source['id']}/duplicate",
                  headers=foreign_auth, json={"quantity": 1}),
    403,
)

if copies:
    copy_to_delete = copies[0]["id"]
    check(
        "leader deletes a copy without history",
        requests.delete(f"{BASE_URL}/items/{copy_to_delete}", headers=auth),
        204,
    )
    check(
        "the deleted copy is gone",
        requests.get(f"{BASE_URL}/items/{copy_to_delete}", headers=auth),
        404,
    )
check(
    "an item with history cannot be deleted",
    requests.delete(f"{BASE_URL}/items/{item_id}", headers=auth),
    400,
)
expect("the item with history still exists",
       requests.get(f"{BASE_URL}/items/{item_id}", headers=auth).status_code == 200)

# ============ 15c. Shared photo library and category standards ============
def upload_library_photo(auth_headers, filename, photo_club_id=None):
    return requests.post(
        f"{BASE_URL}/media-assets/", headers=auth_headers,
        data={"club_id": photo_club_id or club_id},
        files={"file": (filename, PNG_1PX, "image/png")},
    )


std_asset = check(
    "leader uploads a photo to the club library",
    upload_library_photo(auth, "standard.png"),
    201,
)
sk_asset = check(
    "storekeeper uploads a photo to the club library",
    upload_library_photo(sk_auth, "storekeeper.png"),
    201,
)
library = requests.get(
    f"{BASE_URL}/media-assets/", headers=auth, params={"limit": 1000}).json()
expect("the library lists the uploaded photos",
       {std_asset["id"], sk_asset["id"]} <= {a["id"] for a in library}, library)
library_file = requests.get(
    f"{BASE_URL}/media-assets/{std_asset['id']}/file", headers=auth)
expect("a library photo is served through the API",
       library_file.status_code == 200
       and library_file.content[:8] == b"\x89PNG\r\n\x1a\n",
       library_file.status_code)
expect(
    "a foreign leader cannot read a library photo",
    requests.get(f"{BASE_URL}/media-assets/{std_asset['id']}/file",
                 headers=foreign_auth).status_code == 403,
)

photo_category = check(
    "create a category with a standard photo",
    requests.post(f"{BASE_URL}/categories/", headers=auth, json={
        "title": f"photo-cat-{stamp}", "club_id": club_id,
        "standard_asset_id": std_asset["id"]}),
    201,
)
expect("the category stores its standard photo",
       photo_category["standard_asset_id"] == std_asset["id"], photo_category)
check(
    "a storekeeper cannot change the category standard",
    requests.put(f"{BASE_URL}/categories/{photo_category['id']}",
                 headers=sk_auth,
                 json={"standard_asset_id": sk_asset["id"]}),
    403,
)

club2_category = check(
    "create a category in the second club",
    requests.post(f"{BASE_URL}/categories/", headers=auth, json={
        "title": f"photo-club2-{stamp}", "club_id": club2_id}),
    201,
)
check(
    "a standard photo of another club is rejected",
    requests.put(f"{BASE_URL}/categories/{club2_category['id']}",
                 headers=auth,
                 json={"standard_asset_id": std_asset["id"]}),
    400,
)

# The standard is attached at creation time only; inheritance follows the
# nearest parent that has a photo.
parent_category = check(
    "create a photo parent category",
    requests.post(f"{BASE_URL}/categories/", headers=auth, json={
        "title": f"photo-parent-{stamp}", "club_id": club_id}),
    201,
)
child_category = check(
    "create a photo subcategory",
    requests.post(f"{BASE_URL}/categories/", headers=auth, json={
        "title": f"photo-child-{stamp}", "club_id": club_id,
        "parent_id": parent_category["id"]}),
    201,
)
old_child_item = check(
    "create a subcategory item before any standard is set",
    requests.post(f"{BASE_URL}/items/", headers=auth, json={
        "name": f"photo-old-{stamp}", "category_id": child_category["id"],
        "storage_id": storage_id}),
    201,
)
check(
    "the parent standard photo is saved",
    requests.put(f"{BASE_URL}/categories/{parent_category['id']}",
                 headers=auth,
                 json={"standard_asset_id": std_asset["id"]}),
    200,
)
old_photos = requests.get(
    f"{BASE_URL}/item-photos/item/{old_child_item['id']}",
    headers=auth).json()
expect("setting a standard does not change existing items", old_photos == [],
       old_photos)

inherited_item = check(
    "create an item in the subcategory",
    requests.post(f"{BASE_URL}/items/", headers=auth, json={
        "name": f"photo-inherited-{stamp}",
        "category_id": child_category["id"], "storage_id": storage_id}),
    201,
)
inherited_photos = requests.get(
    f"{BASE_URL}/item-photos/item/{inherited_item['id']}",
    headers=auth).json()
expect("a new item inherits the parent standard photo",
       len(inherited_photos) == 1
       and inherited_photos[0]["asset_id"] == std_asset["id"],
       inherited_photos)

check(
    "override the standard on the subcategory",
    requests.put(f"{BASE_URL}/categories/{child_category['id']}",
                 headers=auth,
                 json={"standard_asset_id": sk_asset["id"]}),
    200,
)
overridden_item = check(
    "create an item after the subcategory override",
    requests.post(f"{BASE_URL}/items/", headers=auth, json={
        "name": f"photo-overridden-{stamp}",
        "category_id": child_category["id"], "storage_id": storage_id}),
    201,
)
overridden_photos = requests.get(
    f"{BASE_URL}/item-photos/item/{overridden_item['id']}",
    headers=auth).json()
expect("a new item uses the subcategory's own standard",
       overridden_photos
       and overridden_photos[0]["asset_id"] == sk_asset["id"],
       overridden_photos)

check(
    "clear the subcategory standard",
    requests.put(f"{BASE_URL}/categories/{child_category['id']}",
                 headers=auth, json={"standard_asset_id": None}),
    200,
)
cleared_item = check(
    "create an item after clearing the subcategory standard",
    requests.post(f"{BASE_URL}/items/", headers=auth, json={
        "name": f"photo-cleared-{stamp}", "category_id": child_category["id"],
        "storage_id": storage_id}),
    201,
)
cleared_photos = requests.get(
    f"{BASE_URL}/item-photos/item/{cleared_item['id']}",
    headers=auth).json()
expect("after clearing, a new item inherits the parent again",
       cleared_photos and cleared_photos[0]["asset_id"] == std_asset["id"],
       cleared_photos)

# A batch in a category with a standard photo gets it on every unit.
std_batch = check(
    "create a batch in a category with a standard photo",
    requests.post(f"{BASE_URL}/items/batch", headers=auth, json={"items": [
        {"name": f"photo-batch-{stamp}-1",
         "category_id": photo_category["id"], "storage_id": storage_id},
        {"name": f"photo-batch-{stamp}-2",
         "category_id": photo_category["id"], "storage_id": storage_id},
    ]}),
    201,
)
for unit in std_batch:
    batch_photos = requests.get(
        f"{BASE_URL}/item-photos/item/{unit['id']}", headers=auth).json()
    expect(f"batch unit {unit['id']} gets the standard photo",
           len(batch_photos) == 1
           and batch_photos[0]["asset_id"] == std_asset["id"],
           batch_photos)

# Attaching a library photo reuses the file, and copies share it.
attach_item = check(
    "create an item for attaching library photos",
    requests.post(f"{BASE_URL}/items/", headers=auth, json={
        "name": f"photo-attach-{stamp}",
        "category_id": photo_category["id"], "storage_id": storage_id}),
    201,
)
check(
    "attach an existing library photo to the item",
    requests.post(
        f"{BASE_URL}/item-photos/item/{attach_item['id']}/from-asset",
        headers=auth, json={"asset_id": sk_asset["id"]}),
    201,
)
check(
    "the same library photo cannot be attached twice",
    requests.post(
        f"{BASE_URL}/item-photos/item/{attach_item['id']}/from-asset",
        headers=auth, json={"asset_id": sk_asset["id"]}),
    400,
)
attached_photos = requests.get(
    f"{BASE_URL}/item-photos/item/{attach_item['id']}", headers=auth).json()
expect("the item has the standard and the library photo",
       {p["asset_id"] for p in attached_photos}
       == {std_asset["id"], sk_asset["id"]}, attached_photos)

assets_before = len(requests.get(
    f"{BASE_URL}/media-assets/", headers=auth,
    params={"limit": 1000}).json())
attachment_copies = check(
    "duplicate an item with library photos",
    requests.post(f"{BASE_URL}/items/{attach_item['id']}/duplicate",
                  headers=auth, json={"quantity": 2}),
    201,
)
assets_after = len(requests.get(
    f"{BASE_URL}/media-assets/", headers=auth,
    params={"limit": 1000}).json())
expect("duplication reuses the library files", assets_after == assets_before,
       f"{assets_before} -> {assets_after}")
for copy in attachment_copies:
    copy_photos = requests.get(
        f"{BASE_URL}/item-photos/item/{copy['id']}", headers=auth).json()
    expect(f"copy {copy['id']} references both library photos",
           {p["asset_id"] for p in copy_photos}
           == {std_asset["id"], sk_asset["id"]}, copy_photos)
check(
    "delete one copy that shares library photos",
    requests.delete(
        f"{BASE_URL}/items/{attachment_copies[0]['id']}", headers=auth),
    204,
)
expect(
    "a shared library photo survives while other copies use it",
    requests.get(f"{BASE_URL}/media-assets/{sk_asset['id']}/file",
                 headers=auth).status_code == 200,
)

# A library file is removed only after its last user is gone.
temp_asset = check(
    "upload a photo for the deletion test",
    upload_library_photo(auth, "temporary.png"),
    201,
)
temp_items = []
for suffix in ("one", "two"):
    item = check(
        f"create a deletion-test item ({suffix})",
        requests.post(f"{BASE_URL}/items/", headers=auth, json={
            "name": f"photo-temp-{suffix}-{stamp}",
            "category_id": photo_category["id"], "storage_id": storage_id}),
        201,
    )
    check(
        f"attach the temporary photo ({suffix})",
        requests.post(
            f"{BASE_URL}/item-photos/item/{item['id']}/from-asset",
            headers=auth, json={"asset_id": temp_asset["id"]}),
        201,
    )
    temp_items.append(item)
check(
    "delete the first user of the temporary photo",
    requests.delete(f"{BASE_URL}/items/{temp_items[0]['id']}", headers=auth),
    204,
)
expect(
    "the temporary photo survives its first user",
    requests.get(f"{BASE_URL}/media-assets/{temp_asset['id']}/file",
                 headers=auth).status_code == 200,
)
check(
    "delete the last user of the temporary photo",
    requests.delete(f"{BASE_URL}/items/{temp_items[1]['id']}", headers=auth),
    204,
)
expect(
    "the temporary photo is pruned after its last user",
    requests.get(f"{BASE_URL}/media-assets/{temp_asset['id']}/file",
                 headers=auth).status_code == 404,
)

# A source without photos copies the category standard instead.
bare_category = check(
    "create a category for a photo-less source",
    requests.post(f"{BASE_URL}/categories/", headers=auth, json={
        "title": f"photo-bare-{stamp}", "club_id": club_id}),
    201,
)
bare_item = check(
    "create a photo-less source item",
    requests.post(f"{BASE_URL}/items/", headers=auth, json={
        "name": f"photo-bare-{stamp}", "category_id": bare_category["id"],
        "storage_id": storage_id}),
    201,
)
check(
    "set a standard on the photo-less category",
    requests.put(f"{BASE_URL}/categories/{bare_category['id']}", headers=auth,
                 json={"standard_asset_id": std_asset["id"]}),
    200,
)
bare_copies = check(
    "duplicate a source that has no photos",
    requests.post(f"{BASE_URL}/items/{bare_item['id']}/duplicate",
                  headers=auth, json={"quantity": 1}),
    201,
)
bare_copy_photos = requests.get(
    f"{BASE_URL}/item-photos/item/{bare_copies[0]['id']}", headers=auth).json()
expect("a copy without source photos gets the standard photo",
       len(bare_copy_photos) == 1
       and bare_copy_photos[0]["asset_id"] == std_asset["id"],
       bare_copy_photos)

# ============ 15d. Exact-unit issue (POST /distributions/units) ============
available_carabiners = [
    row for row in requests.get(
        f"{BASE_URL}/items/", headers=auth,
        params={"model": carabiner_model}).json()
    if row["status"] == "available"
]
exact_ids = [row["id"] for row in available_carabiners[:2]]
expect("two available carabiners are ready for an exact issue",
       len(exact_ids) == 2, available_carabiners)

exact_issue = check(
    "issue two exact units by item ids",
    requests.post(f"{BASE_URL}/distributions/units", headers=auth, json={
        "item_ids": exact_ids, "giver_id": leader_id, "getter_id": user2_id,
        "date": today.isoformat(),
        "expiration_date": (today + timedelta(days=3)).isoformat(),
        "comment": "точная выдача",
    }),
    201,
)
expect("an exact issue creates one distribution per unit",
       exact_issue and len(exact_issue) == 2
       and {row["item_id"] for row in exact_issue} == set(exact_ids),
       exact_issue)
for exact_id in exact_ids:
    exact_item = requests.get(
        f"{BASE_URL}/items/{exact_id}", headers=auth).json()
    expect(f"exact unit {exact_id} is 'issued'",
           exact_item["status"] == "issued", exact_item["status"])

check(
    "a repeated exact issue of the same unit is rejected",
    requests.post(f"{BASE_URL}/distributions/units", headers=auth, json={
        "item_ids": [exact_ids[0]], "giver_id": leader_id,
        "getter_id": user2_id, "date": today.isoformat(),
    }),
    400,
)
check(
    "an exact issue without units is rejected",
    requests.post(f"{BASE_URL}/distributions/units", headers=auth, json={
        "item_ids": [], "giver_id": leader_id, "getter_id": user2_id,
        "date": today.isoformat(),
    }),
    400,
)

club2_category = check(
    "create a category in the second club",
    requests.post(f"{BASE_URL}/categories/", headers=auth, json={
        "title": f"club2-category-{stamp}", "club_id": club2_id}),
    201,
)
club2_item = check(
    "create an item in the second club",
    requests.post(f"{BASE_URL}/items/", headers=auth, json={
        "name": f"club2-item-{stamp}",
        "category_id": club2_category["id"], "storage_id": storage3_id}),
    201,
)
check(
    "an exact issue spanning two clubs is rejected",
    requests.post(f"{BASE_URL}/distributions/units", headers=auth, json={
        "item_ids": [exact_ids[0], club2_item["id"]],
        "giver_id": leader_id, "getter_id": user2_id,
        "date": today.isoformat(),
    }),
    400,
)
check(
    "an exact issue by a foreign leader is rejected",
    requests.post(f"{BASE_URL}/distributions/units", headers=foreign_auth,
                  json={
                      "item_ids": exact_ids, "giver_id": foreign["id"],
                      "getter_id": foreign["id"], "date": today.isoformat(),
                  }),
    403,
)
check(
    "an exact issue where the giver is a tourist is rejected",
    requests.post(f"{BASE_URL}/distributions/units", headers=auth, json={
        "item_ids": exact_ids, "giver_id": user2_id, "getter_id": user2_id,
        "date": today.isoformat(),
    }),
    400,
)

check(
    "return the exactly issued units",
    requests.post(f"{BASE_URL}/distributions/return-batch", headers=auth,
                  json={
                      "distribution_ids": [row["id"] for row in exact_issue],
                      "accepter_id": sk_id,
                      "accepting_date": today.isoformat(),
                  }),
    200,
)

# ============ 16. Access control & misc ============
check("anonymous read rejected with 401", requests.get(f"{BASE_URL}/clubs"), 401)
check("wrong password rejected with 401", login(leader_phone, "wrong"), 401)
check("/health", requests.get(BASE_URL.replace("/api", "") + "/health"))

print()
if failures:
    print(f"RESULT: {len(failures)} FAILED: {failures}")
    sys.exit(1)
print("RESULT: ALL CHECKS PASSED")
