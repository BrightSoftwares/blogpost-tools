"""Tests with an injected fake Dolibarr: selection, front matter, idempotence, prune only touches generated pages."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dolibarr_products_to_jekyll as m  # noqa: E402


def prod(i, ref, label, **o):
    return {"id": str(i), "ref": f"MAT-{i}", "label": label, "description": "<p>Bon <b>adaptateur</b><br>Vendu en l'état</p>", "price": "8.00000000",
            "array_options": {f"options_{k}": v for k, v in {"public_ref": ref, **o}.items()}}


class Fake:
    def __init__(self, rows):
        self.rows, self.updates = rows, []

    def products(self): return self.rows
    def documents(self, pid): return [{"name": "MAT-1-02.jpg"}, {"name": "MAT-1-01.jpg"}, {"name": "note.pdf"}]
    def download(self, ref, name): return b"jpg"
    def update(self, pid, body): self.updates.append((pid, body))


ROWS = lambda: [
    prod(1, "R44", "Adaptateur Mini DisplayPort blanc - R44", lifecycle="listed", vinted_url="https://www.vinted.fr/items/1", leboncoin_url="https://www.leboncoin.fr/ad/x/2", item_condition="good", website_status="listed"),
    prod(2, "R45", "Casque Bluedio", lifecycle="listed", leboncoin_url="https://www.leboncoin.fr/ad/x/3", item_condition="like_new"),
    prod(3, "R46", "Vendu déjà", lifecycle="sold", vinted_url="https://www.vinted.fr/items/9", website_status="sold"),
    prod(4, "R47", "Pas encore", lifecycle="draft"),
]


def run(tmp, rows=None, **kw):
    args = dict(apply=True, images=False, prune=False, mark=False, collection="_products/{lang}", layout="resale-product", currency="EUR", include="common/ecommerce/resale-product.html", out=lambda s: None)
    args.update(kw)
    return m.sync(Fake(rows or ROWS()), tmp, "fr", **args)


def test_slug_drops_the_ref_suffix_and_accents():
    assert m.page_slug(ROWS()[0]) == "r44-adaptateur-mini-displayport-blanc"
    assert m.slugify("Café à l'huile") == "cafe-a-l-huile"


def test_only_website_listed_reserved_sold_are_published(tmp_path):
    run(tmp_path)
    assert sorted(p.name for p in (tmp_path / "_products" / "fr").glob("*.md")) == ["r44-adaptateur-mini-displayport-blanc.md", "r46-vendu-deja.md"]


def test_front_matter_has_links_condition_and_no_html(tmp_path):
    run(tmp_path)
    t = (tmp_path / "_products/fr/r44-adaptateur-mini-displayport-blanc.md").read_text()
    assert "generated_by: dolibarr-products-to-jekyll" in t and '"layout": "resale-product"' not in t and 'layout: "resale-product"' in t
    assert 'condition: "Bon état"' in t and 'status: "available"' in t and "price: 8.0" in t
    assert '"label": "Acheter sur Vinted"' in t and '"label": "Acheter sur Leboncoin"' in t
    assert "<b>" not in t and "Vendu en l'état" in t and "{% include common/ecommerce/resale-product.html %}" in t
    assert 'permalink: "/fr/products/r44-adaptateur-mini-displayport-blanc/"' in t


def test_sold_page_status(tmp_path):
    run(tmp_path)
    assert 'status: "sold"' in (tmp_path / "_products/fr/r46-vendu-deja.md").read_text()


def test_dry_run_writes_nothing_and_second_run_is_a_noop(tmp_path):
    assert run(tmp_path, apply=False)["written"] and not (tmp_path / "_products").exists()
    assert run(tmp_path)["written"] and run(tmp_path)["written"] == []


def test_mark_selects_live_items_with_an_ad_only(tmp_path):
    f = Fake(ROWS())
    r = m.sync(f, tmp_path, "fr", True, False, False, True, "_products/{lang}", "resale-product", "EUR", "x", out=lambda s: None)
    assert r["marked"] == ["R45"] and f.updates == [("2", {"array_options": {"options_website_status": "listed"}})]
    assert (tmp_path / "_products/fr" / "r45-casque-bluedio.md").exists()      # marked in the same run, so it is published


def test_prune_removes_only_generated_stale_pages(tmp_path):
    coll = tmp_path / "_products/fr"
    coll.mkdir(parents=True)
    (coll / "stale.md").write_text(f"---\n{m.MARK}\n---\n")
    (coll / "handmade.md").write_text("---\ntitle: mine\n---\n")
    r = run(tmp_path, prune=True)
    assert r["pruned"] == [str(coll / "stale.md")] and (coll / "handmade.md").exists()


def test_images_are_copied_in_name_order_and_non_images_skipped(tmp_path):
    r = run(tmp_path, images=True)
    d = tmp_path / "assets/products/r44-adaptateur-mini-displayport-blanc"
    assert sorted(x.name for x in d.iterdir()) == ["MAT-1-01.jpg", "MAT-1-02.jpg"] and r["images"] == 4
    assert 'image: "/assets/products/r44-adaptateur-mini-displayport-blanc/MAT-1-01.jpg"' in (tmp_path / "_products/fr/r44-adaptateur-mini-displayport-blanc.md").read_text()


def test_non_https_links_are_dropped():
    p = prod(5, "R5", "x", vinted_url="javascript:alert(1)", leboncoin_url="http://x")
    assert m.buy_links(p, "fr") == []


# ---------------------------------------------------------------- shop mode, guards, safety (added with the generalisation) ----------
import json  # noqa: E402

import pytest  # noqa: E402


def shop_prod(i, label, publish="listed", **extra):
    p = {"id": str(i), "ref": f"MBF-{i:03d}", "label": label, "description": "<p>Belle <b>robe</b></p>", "price": "20.00000000",
         "price_ttc": "24.00000000", "status": "1", "type": "0", "stock_reel": "3", "array_options": {"options_website_status": publish}}
    p.update(extra)
    return p


def shop(tmp, rows, **kw):
    args = dict(apply=True, images=False, prune=True, mark=False, collection="_products/dolibarr/{lang}", layout="shop-product", currency="EUR",
                include="", out=lambda s: None, mode="shop", data_file="_data/dolibarr_products.json")
    args.update(kw)
    return m.sync(Fake(rows), tmp, "fr", **args)


def test_shop_publishes_ticked_and_on_sale_products_only(tmp_path):
    rows = [shop_prod(1, "Robe rouge"), shop_prod(2, "Robe bleue", publish=""), shop_prod(3, "Robe verte", status="0"), shop_prod(4, "Jupe", publish="listed"), shop_prod(5, "Brouillon", publish="draft"), shop_prod(6, "Vendue", publish="sold")]
    r = shop(tmp_path, rows)
    assert sorted(p.name for p in (tmp_path / "_products/dolibarr/fr").glob("*.md")) == ["mbf-001-robe-rouge.md", "mbf-004-jupe.md"]
    assert r["published"] == 2


def test_shop_page_has_sku_price_and_no_include(tmp_path):
    shop(tmp_path, [shop_prod(1, "Robe rouge")], stock_policy="track")
    t = next((tmp_path / "_products/dolibarr/fr").glob("*.md")).read_text()
    assert 'sku: "MBF-001"' in t and "price: 24.0" in t and 'status: "available"' in t and "stock: 3" in t and "{% include" not in t
    assert "buy_links" not in t and 'layout: "shop-product"' in t


def test_shop_stock_policy(tmp_path):
    shop(tmp_path, [shop_prod(1, "Robe", stock_reel="0")], stock_policy="track")
    assert 'status: "out_of_stock"' in next((tmp_path / "_products/dolibarr/fr").glob("*.md")).read_text()
    other = tmp_path / "b"
    shop(other, [shop_prod(1, "Robe", stock_reel="0")], stock_policy="ignore")
    assert 'status: "available"' in next((other / "_products/dolibarr/fr").glob("*.md")).read_text()


def test_data_file_is_the_checkout_source_of_truth_and_idempotent(tmp_path):
    shop(tmp_path, [shop_prod(1, "Robe rouge")])
    d = json.loads((tmp_path / "_data/dolibarr_products.json").read_text())
    assert d["products"]["MBF-001"]["price_cents"] == 2400 and d["products"]["MBF-001"]["currency"] == "EUR"
    assert shop(tmp_path, [shop_prod(1, "Robe rouge")])["written"] == [] and shop(tmp_path, [shop_prod(1, "Robe rouge")])["data_file"] is None


def test_collision_with_a_handmade_page_stops_and_writes_nothing(tmp_path):
    coll = tmp_path / "_products/dolibarr/fr"
    coll.mkdir(parents=True)
    (coll / "mbf-001-robe-rouge.md").write_text("---\ntitle: handmade\n---\n")
    with pytest.raises(m.GuardError) as e:
        shop(tmp_path, [shop_prod(1, "Robe rouge"), shop_prod(2, "Robe bleue")])
    assert e.value.code == m.EXIT_COLLISION and (coll / "mbf-001-robe-rouge.md").read_text() == "---\ntitle: handmade\n---\n"
    assert not (coll / "mbf-002-robe-bleue.md").exists() and not (tmp_path / "_data").exists()


def test_two_products_with_the_same_page_name_stop(tmp_path):
    a, b = shop_prod(1, "Robe"), shop_prod(1, "Robe")
    b["id"] = "9"
    with pytest.raises(m.GuardError):
        shop(tmp_path, [a, b])


def seed_generated(tmp_path, n):
    coll = tmp_path / "_products/dolibarr/fr"
    coll.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        (coll / f"old-{i}.md").write_text(f"---\n{m.MARK}\n---\n")
    return coll


def test_prune_guard_refuses_to_remove_most_pages(tmp_path):
    coll = seed_generated(tmp_path, 10)
    with pytest.raises(m.GuardError) as e:
        shop(tmp_path, [shop_prod(1, "Robe")])
    assert e.value.code == m.EXIT_GUARD and len(list(coll.glob("old-*.md"))) == 10
    assert not (coll / "mbf-001-robe.md").exists()                           # nothing was written either


def test_prune_guard_refuses_an_empty_catalogue_and_force_overrides(tmp_path):
    coll = seed_generated(tmp_path, 3)
    with pytest.raises(m.GuardError):
        shop(tmp_path, [])
    shop(tmp_path, [], force_prune=True)
    assert list(coll.glob("old-*.md")) == []


def test_prune_within_the_limit_is_allowed(tmp_path):
    coll = seed_generated(tmp_path, 1)
    r = shop(tmp_path, [shop_prod(1, "Robe"), shop_prod(2, "Jupe")])
    assert len(r["pruned"]) == 1 and not (coll / "old-0.md").exists()


def test_min_products_guard(tmp_path):
    with pytest.raises(m.GuardError):
        shop(tmp_path, [shop_prod(1, "Robe")], min_products=2)


def test_liquid_in_a_description_cannot_run(tmp_path):
    shop(tmp_path, [shop_prod(1, "Robe", description="Promo {{ site.secret }} {% include x %} {% endraw %}")])
    t = next((tmp_path / "_products/dolibarr/fr").glob("*.md")).read_text()
    body = t.split("---\n", 2)[2]
    assert body.strip().startswith("{% raw %}") and body.strip().endswith("{% endraw %}") and body.count("endraw") == 1


def test_front_matter_is_valid_yaml_for_awkward_titles(tmp_path):
    yaml = pytest.importorskip("yaml")
    shop(tmp_path, [shop_prod(1, 'Robe "Été": 50% # promo\nligne2 \\ ✓')])
    t = next((tmp_path / "_products/dolibarr/fr").glob("*.md")).read_text()
    fm = yaml.safe_load(t.split("---\n")[1] + "\n") if t.startswith("---\n") else None
    assert fm and fm["title"].startswith('Robe "Été"')


def test_resale_output_is_unchanged_and_has_no_sku(tmp_path):
    run(tmp_path)
    t = (tmp_path / "_products/fr/r44-adaptateur-mini-displayport-blanc.md").read_text()
    assert "sku:" not in t and 'category: "occasion"' in t and t.endswith("{% include common/ecommerce/resale-product.html %}\n")


def test_image_manifest_redownloads_only_when_the_photo_changed(tmp_path):
    class Docs(Fake):
        stamp = "1:a"
        calls = 0

        def documents(self, pid): return [{"name": "a.jpg", "size": "1", "date": self.stamp[2:]}]
        def download(self, ref, name):
            Docs.calls += 1
            return b"x"

    api = Docs([shop_prod(1, "Robe")])
    args = dict(apply=True, images=True, prune=False, mark=False, collection="_products/dolibarr/{lang}", layout="shop-product", currency="EUR",
                include="", out=lambda s: None, mode="shop")
    m.sync(api, tmp_path, "fr", **args)
    m.sync(api, tmp_path, "fr", **args)
    assert Docs.calls == 1
    Docs.stamp = "1:b"
    m.sync(api, tmp_path, "fr", **args)
    assert Docs.calls == 2


def test_api_error_exits_5_without_touching_files(tmp_path, monkeypatch):
    def boom(self): raise m.urllib.error.URLError("down")
    monkeypatch.setattr(m.Dolibarr, "products", boom)
    monkeypatch.setenv("DOLIBARR_URL", "https://x.example")
    monkeypatch.setenv("DOLIBARR_API_KEY", "k")
    seed_generated(tmp_path, 2)
    assert m.main(["--site-dir", str(tmp_path), "--mode", "shop", "--prune", "--apply"]) == m.EXIT_API
    assert len(list((tmp_path / "_products/dolibarr/fr").glob("*.md"))) == 2


def test_pagination_stops_on_404_after_a_full_page(monkeypatch):
    pages = {0: [{"id": str(i)} for i in range(100)]}

    def fake(self, method, path, body=None):
        page = int(re.search(r"page=(\d+)", path).group(1))
        if page in pages:
            return pages[page]
        raise m.urllib.error.HTTPError("u", 404, "nf", {}, None)
    import re
    monkeypatch.setattr(m.Dolibarr, "_req", fake)
    assert len(m.Dolibarr("https://x", "k").products()) == 100


def test_custom_publish_field_still_works(tmp_path):
    rows = [shop_prod(1, "Robe"), shop_prod(2, "Jupe")]
    rows[0]["array_options"] = {"options_website_publish": "oui"}
    rows[1]["array_options"] = {"options_website_publish": "0"}
    assert shop(tmp_path, rows, publish_field="website_publish", publish_values=("1", "oui"))["published"] == 1
