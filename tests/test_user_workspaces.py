from concurrent.futures import ThreadPoolExecutor

from app.household_health.store import HouseholdHealthStore
from app.product.store import ProductStore


def test_user01_presets_extend_existing_family_only(tmp_path):
    product = ProductStore(tmp_path / "families.db")
    product.seed_accounts(["1", "2"])
    store = HouseholdHealthStore(product)
    family = store.create_household("user-1", "原有家庭")
    mother = store.add_member("user-1", family["id"], {
        "display_name": "阿敏", "relationship": "母亲", "age": 38, "goals": ["GENERAL_HEALTH"],
    })
    store.seed_user01_family()
    store.seed_user01_family()
    members = store.household_summary("user-1", family["id"])["members"]
    assert len(members) == 4
    assert next(m for m in members if m["id"] == mother["id"])["age"] == 38
    assert {m["member_type"] for m in members} == {"CHILD", "ADULT", "ELDERLY"}
    assert not store.list_households("user-2")
    device = store.add_appliance("user-1", family["id"], {"category": "OVEN", "display_name": "烤箱"})
    assert not store.delete_appliance("user-2", family["id"], device["id"])
    assert store.delete_appliance("user-1", family["id"], device["id"])
    assert not store.list_appliances("user-1", family["id"])


def test_purchased_items_stock_once_even_on_retry(tmp_path):
    store = ProductStore(tmp_path / "pantry.db")
    store.seed_accounts(["1", "2"])
    shopping = store.create_shopping_list("user-1", "采购", [
        {"ingredient_name": "番茄", "checked": True, "quantity_text": "1.5 斤"},
        {"ingredient_name": "豆腐", "checked": False},
        {"ingredient_name": "鸡蛋", "checked": True, "already_owned": True},
    ])
    assert store.stock_purchases("user-2", shopping["id"]) is None
    with ThreadPoolExecutor(max_workers=2) as pool:
        counts = list(pool.map(lambda _: store.stock_purchases("user-1", shopping["id"]), range(2)))
    assert sorted(counts) == [0, 1]
    items = store.list_fridge("user-1")
    assert [(i["ingredient_name"], i["quantity"], i["unit"]) for i in items] == [("番茄", 1.5, "斤")]
