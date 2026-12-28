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


def test_shop_alt_lang_url_is_written_when_passed(tmp_path):
    shop(tmp_path, [shop_prod(1, "Robe rouge")], alt_lang_url="/en/shop/")
    t = next((tmp_path / "_products/dolibarr/fr").glob("*.md")).read_text()
    assert 'alt_lang_url: "/en/shop/"' in t


def test_shop_alt_lang_url_absent_when_not_passed(tmp_path):
    shop(tmp_path, [shop_prod(1, "Robe rouge")])
    t = next((tmp_path / "_products/dolibarr/fr").glob("*.md")).read_text()
    assert "alt_lang_url" not in t


def test_shop_alt_lang_url_survives_a_regeneration_that_forgets_the_flag(tmp_path):
    # a caller that omits --alt-lang-url on a later run must not silently wipe out
    # the language-switcher fallback an earlier run set (same pattern as stripe_price_id)
    shop(tmp_path, [shop_prod(1, "Robe rouge")], alt_lang_url="/en/shop/")
    shop(tmp_path, [shop_prod(1, "Robe rouge")])
    t = next((tmp_path / "_products/dolibarr/fr").glob("*.md")).read_text()
    assert 'alt_lang_url: "/en/shop/"' in t


def test_shop_alt_lang_url_does_not_leak_between_products_in_one_run(tmp_path):
    # product 1 has a pre-existing alt_lang_url on disk, product 2 does not and the
    # flag is omitted this run: product 2 must not pick up product 1's leftover value
    shop(tmp_path, [shop_prod(1, "Robe rouge")], alt_lang_url="/en/shop/")
    shop(tmp_path, [shop_prod(1, "Robe rouge"), shop_prod(2, "Robe bleue")])
    files = {p.name: p.read_text() for p in (tmp_path / "_products/dolibarr/fr").glob("*.md")}
    assert 'alt_lang_url: "/en/shop/"' in files["mbf-001-robe-rouge.md"]
    assert "alt_lang_url" not in files["mbf-002-robe-bleue.md"]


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
    for hostile in ("Promo {{ site.secret }} {% include x %} {% endraw %}", "{% endr{% endraw %}aw %}{{ site.github }}", "{# c #}{%- raw -%}"):
        shop(tmp_path, [shop_prod(1, "Robe", description=hostile)], force_prune=True)
        body = next((tmp_path / "_products/dolibarr/fr").glob("*.md")).read_text().split("---\n", 2)[2]
        assert "{%" not in body and "{{" not in body and "{#" not in body and "&#123;" in body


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


def test_resale_page_is_byte_identical_to_the_original_script():
    golden = (Path(__file__).parent / "golden_resale_r44.md").read_text()
    imgs = ["/assets/products/x/MAT-1-01.jpg", "/assets/products/x/MAT-1-02.jpg"]
    assert m.render(ROWS()[0], "fr", imgs, "resale-product", "EUR", "common/ecommerce/resale-product.html") == golden


def test_hostile_refs_cannot_write_outside_the_site(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    bad = shop_prod(1, "Robe")
    bad["array_options"]["options_public_ref"] = "../../../evil"
    shop(site, [bad], images=False)
    assert not (tmp_path / "evil-robe.md").exists()
    assert [p.relative_to(site).parts[0] for p in site.rglob("*.md")] == ["_products"]
    assert m.page_slug(bad) == "evil-robe"


def test_hostile_photo_name_is_skipped(tmp_path):
    class Docs(Fake):
        def documents(self, pid): return [{"name": "../../x.jpg"}, {"name": ".hidden.jpg"}, {"name": "ok.jpg", "size": "1", "date": "d"}]
    api = Docs([shop_prod(1, "Robe")])
    m.sync(api, tmp_path, "fr", True, True, False, False, "_products/dolibarr/{lang}", "shop-product", "EUR", "", mode="shop", out=lambda s: None)
    assert sorted(x.name for x in (tmp_path / "assets/products").rglob("*.jpg")) == ["ok.jpg"] and not (tmp_path / "x.jpg").exists()


def test_shop_skips_products_without_a_price(tmp_path):
    r = shop(tmp_path, [shop_prod(1, "Gratuit", price="0", price_ttc="0"), shop_prod(2, "Robe")])
    assert r["published"] == 1 and r["skipped"] == ["MBF-001: no usable price"]
    assert "MBF-001" not in json.loads((tmp_path / "_data/dolibarr_products.json").read_text())["products"]


def test_data_file_cannot_collapse(tmp_path):
    shop(tmp_path, [shop_prod(i, f"Robe {i}") for i in range(1, 6)], prune=False)
    with pytest.raises(m.GuardError):
        shop(tmp_path, [], prune=False)
    assert len(json.loads((tmp_path / "_data/dolibarr_products.json").read_text())["products"]) == 5


def test_mark_is_refused_in_shop_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("DOLIBARR_URL", "https://x.example")
    monkeypatch.setenv("DOLIBARR_API_KEY", "k")
    with pytest.raises(SystemExit):
        m.main(["--site-dir", str(tmp_path), "--mode", "shop", "--mark"])


def test_control_characters_are_stripped_from_front_matter(tmp_path):
    shop(tmp_path, [shop_prod(1, "Robe\x7f\u2028rouge\x85")])
    t = next((tmp_path / "_products/dolibarr/fr").glob("*.md")).read_text()
    assert "\x7f" not in t and "\u2028" not in t and "\x85" not in t


def test_a_failing_documents_call_stops_before_any_write(tmp_path):
    class Boom(Fake):
        def documents(self, pid): raise m.urllib.error.HTTPError("u", 500, "err", {}, None)
    with pytest.raises(m.urllib.error.HTTPError):
        m.sync(Boom([shop_prod(1, "Robe")]), tmp_path, "fr", True, True, False, False, "_products/dolibarr/{lang}", "shop-product", "EUR", "",
               mode="shop", out=lambda s: None, data_file="_data/d.json")
    assert list(tmp_path.rglob("*")) == []


def test_a_failure_while_writing_is_reported_as_partial_exit_6(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "Dolibarr", lambda url, key: Fake([shop_prod(1, "Robe")]))
    monkeypatch.setattr(m, "atomic_write", lambda path, text: (_ for _ in ()).throw(PermissionError("disk is read-only")))
    monkeypatch.setenv("DOLIBARR_URL", "https://x.example")
    monkeypatch.setenv("DOLIBARR_API_KEY", "k")
    assert m.main(["--site-dir", str(tmp_path), "--mode", "shop", "--apply"]) == m.EXIT_APPLY


def test_truncated_response_is_exit_5_not_a_traceback(tmp_path, monkeypatch):
    def boom(self): raise m.http.client.IncompleteRead(b"x")
    monkeypatch.setattr(m.Dolibarr, "products", boom)
    monkeypatch.setenv("DOLIBARR_URL", "https://x.example")
    monkeypatch.setenv("DOLIBARR_API_KEY", "k")
    assert m.main(["--site-dir", str(tmp_path), "--mode", "shop"]) == m.EXIT_API


def test_marker_must_be_the_second_line(tmp_path):
    coll = tmp_path / "_products/dolibarr/fr"
    coll.mkdir(parents=True)
    (coll / "handmade.md").write_text(f"---\ntitle: mine\n---\nI quote {m.MARK} in my text\n")
    (coll / "old-0.md").write_text(f"---\n{m.MARK}\n---\n")
    shop(tmp_path, [shop_prod(1, "Robe"), shop_prod(2, "Jupe")], max_prune_ratio=1)
    assert (coll / "handmade.md").exists() and not (coll / "old-0.md").exists()


def test_prune_does_not_follow_symlinked_photo_folders(tmp_path):
    coll = tmp_path / "_products/dolibarr/fr"
    coll.mkdir(parents=True)
    (coll / "old-0.md").write_text(f"---\n{m.MARK}\n---\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / ".sync.json").write_text("{}")
    (outside / "keep.jpg").write_text("x")
    (tmp_path / "assets/products").mkdir(parents=True)
    (tmp_path / "assets/products/old-0").symlink_to(outside)
    shop(tmp_path, [shop_prod(1, "Robe"), shop_prod(2, "Jupe")], max_prune_ratio=1)
    assert (outside / "keep.jpg").exists() and not (coll / "old-0.md").exists()


def test_photo_seen_before_the_manifest_is_remembered(tmp_path):
    class Docs(Fake):
        stamp = "a"
        calls = 0
        def documents(self, pid): return [{"name": "a.jpg", "size": "1", "date": self.stamp}]
        def download(self, ref, name):
            Docs.calls += 1
            return b"x"
    api = Docs([shop_prod(1, "Robe")])
    (tmp_path / "assets/products/mbf-001-robe").mkdir(parents=True)
    (tmp_path / "assets/products/mbf-001-robe/a.jpg").write_bytes(b"old")
    args = dict(apply=True, images=True, prune=False, mark=False, collection="_products/dolibarr/{lang}", layout="shop-product", currency="EUR",
                include="", out=lambda s: None, mode="shop")
    m.sync(api, tmp_path, "fr", **args)
    assert Docs.calls == 0
    Docs.stamp = "b"
    m.sync(api, tmp_path, "fr", **args)
    assert Docs.calls == 1


def test_website_category_is_ignored_in_resale_mode(tmp_path):
    rows = ROWS()
    rows[0]["array_options"]["options_website_category"] = "robes"
    run(tmp_path, rows=rows)
    assert 'category: "occasion"' in (tmp_path / "_products/fr/r44-adaptateur-mini-displayport-blanc.md").read_text()
    shop(tmp_path / "s", [shop_prod(1, "Robe", array_options={"options_website_status": "listed", "options_website_category": "robes"})])
    assert 'category: "robes"' in next((tmp_path / "s/_products/dolibarr/fr").glob("*.md")).read_text()


def test_every_char_yaml_refuses_is_stripped(tmp_path):
    yaml = pytest.importorskip("yaml")
    nasty = "Sac\x90 \x85 \ufffe \uffff \ud800 \x7f \u2028 fin"
    shop(tmp_path, [shop_prod(1, nasty)])
    t = next((tmp_path / "_products/dolibarr/fr").glob("*.md")).read_text()
    assert yaml.safe_load(t.split("---\n")[1])["title"].startswith("Sac")


def test_entity_encoded_markup_is_inert_in_shop_pages(tmp_path):
    shop(tmp_path, [shop_prod(1, "Robe", description="&lt;script&gt;alert(1)&lt;/script&gt; <b>ok</b>")])
    t = next((tmp_path / "_products/dolibarr/fr").glob("*.md")).read_text()
    assert "<script>" not in t and "&lt;script&gt;" in t


def test_absurd_price_is_skipped(tmp_path):
    r = shop(tmp_path, [shop_prod(1, "Robe", price_ttc="1e307"), shop_prod(2, "Jupe")])
    assert r["published"] == 1 and len(r["skipped"]) == 1


def test_thin_dolibarr_answer_cannot_empty_the_pages(tmp_path):
    rows = [shop_prod(i, f"Robe {i}") for i in range(1, 6)]
    shop(tmp_path, rows, prune=False)
    thin = [shop_prod(i, f"Robe {i}", description="") for i in range(1, 6)]
    with pytest.raises(m.GuardError):
        shop(tmp_path, thin, prune=False)
    assert "Belle" in next((tmp_path / "_products/dolibarr/fr").glob("*.md")).read_text()


def test_missing_photos_answer_cannot_strip_every_page(tmp_path):
    class Docs(Fake):
        have = True
        def documents(self, pid): return [{"name": "a.jpg", "size": "1", "date": "d"}] if Docs.have else []
    rows = [shop_prod(i, f"Robe {i}") for i in range(1, 5)]
    args = dict(apply=True, images=True, prune=False, mark=False, collection="_products/dolibarr/{lang}", layout="shop-product", currency="EUR",
                include="", out=lambda s: None, mode="shop")
    m.sync(Docs(rows), tmp_path, "fr", **args)
    Docs.have = False
    with pytest.raises(m.GuardError):
        m.sync(Docs(rows), tmp_path, "fr", **args)


def test_prune_deletes_only_files_listed_in_the_manifest(tmp_path):
    coll = tmp_path / "_products/dolibarr/fr"
    coll.mkdir(parents=True)
    (coll / "old-0.md").write_text(f"---\n{m.MARK}\n---\n")
    d = tmp_path / "assets/products/old-0"
    d.mkdir(parents=True)
    (d / ".sync.json").write_text(json.dumps({"a.jpg": "1:d"}))
    (d / "a.jpg").write_text("x")
    (d / "handmade.txt").write_text("keep me")
    shop(tmp_path, [shop_prod(1, "Robe"), shop_prod(2, "Jupe")], max_prune_ratio=1)
    assert (d / "handmade.txt").exists() and not (d / "a.jpg").exists() and not (d / ".sync.json").exists()


def test_summary_lists_skipped_products():
    r = {"published": 1, "written": [], "pruned": [], "images": 0, "marked": [], "skipped": ["MBF-001: no usable price"]}
    assert "MBF-001: no usable price" in m.summary_markdown(r, "shop", False)


def test_no_tmp_file_is_left_visible(tmp_path):
    shop(tmp_path, [shop_prod(1, "Robe")])
    assert [p for p in tmp_path.rglob("*") if p.name.endswith(".tmp")] == []


def test_price_that_rounds_to_zero_cents_is_skipped(tmp_path):
    r = shop(tmp_path, [shop_prod(1, "Robe", price_ttc="0.001"), shop_prod(2, "Jupe")])
    assert r["published"] == 1 and len(r["skipped"]) == 1


def test_one_failing_photo_does_not_block_the_run(tmp_path):
    class Docs(Fake):
        def documents(self, pid): return [{"name": "bad.jpg", "size": "1", "date": "d"}] if pid == "1" else [{"name": "ok.jpg", "size": "1", "date": "d"}]
        def download(self, ref, name):
            if name == "bad.jpg":
                raise m.urllib.error.HTTPError("u", 500, "err", {}, None)
            return b"x"
    rows = [shop_prod(1, "Robe"), shop_prod(2, "Jupe", price_ttc="30")]
    r = m.sync(Docs(rows), tmp_path, "fr", True, True, False, False, "_products/dolibarr/{lang}", "shop-product", "EUR", "", mode="shop",
               out=lambda s: None, data_file="_data/d.json")
    d = json.loads((tmp_path / "_data/d.json").read_text())["products"]
    assert d["MBF-002"]["price_cents"] == 3000 and r["published"] == 2 and any("bad.jpg" in x for x in r["skipped"])
    assert "image:" not in (tmp_path / "_products/dolibarr/fr/mbf-001-robe.md").read_text()


def test_duplicate_sku_stops(tmp_path):
    a, b = shop_prod(1, "Robe"), shop_prod(2, "Jupe")
    b["ref"] = a["ref"]
    with pytest.raises(m.GuardError):
        shop(tmp_path, [a, b])


def test_product_without_id_is_skipped_not_a_crash(tmp_path):
    p = shop_prod(1, "Robe")
    del p["id"]
    r = shop(tmp_path, [p, shop_prod(2, "Jupe")])
    assert r["published"] == 1 and any("no Dolibarr id" in x for x in r["skipped"])


def test_photo_removed_in_dolibarr_leaves_the_site(tmp_path):
    class Docs(Fake):
        names = ["a.jpg", "b.jpg"]
        def documents(self, pid): return [{"name": n, "size": "1", "date": "d"} for n in Docs.names]
    args = dict(apply=True, images=True, prune=False, mark=False, collection="_products/dolibarr/{lang}", layout="shop-product", currency="EUR",
                include="", out=lambda s: None, mode="shop")
    api = Docs([shop_prod(1, "Robe")])
    m.sync(api, tmp_path, "fr", **args)
    Docs.names = ["a.jpg"]
    m.sync(api, tmp_path, "fr", **args)
    d = tmp_path / "assets/products/mbf-001-robe"
    assert (d / "a.jpg").exists() and not (d / "b.jpg").exists()


def test_shop_photo_name_with_quote_or_space_is_skipped(tmp_path):
    bad = ['x" onerror="alert(1) a.jpg', "a b.jpg", "a'b.jpg", "a<b>.jpg", "é.jpg"]

    class Docs(Fake):
        def documents(self, pid): return [{"name": n} for n in bad] + [{"name": "ok-1_2.JPG", "size": "1", "date": "d"}]
    m.sync(Docs([shop_prod(1, "Robe")]), tmp_path, "fr", True, True, False, False, "_products/dolibarr/{lang}", "shop-product", "EUR", "", mode="shop", out=lambda s: None)
    assert sorted(x.name for x in (tmp_path / "assets/products").rglob("*.*") if x.suffix.lower() == ".jpg") == ["ok-1_2.JPG"]
    page = next((tmp_path / "_products/dolibarr/fr").glob("*.md")).read_text()
    assert '"' not in page.split("image:")[1].split("\n")[0].strip()[1:-1]


def test_shop_body_cannot_become_markdown_attributes_or_js_links():
    p = shop_prod(1, "Robe")
    p["description"] = 'Belle robe\n{: onmouseover="alert(2)" }\n\n[clic](javascript:alert(3)) <script>x</script> {{ 7*7 }}'
    out = m.render(p, "fr", [], "shop-product", "EUR", "", mode="shop")
    body = out.split("---\n", 2)[2]
    for bad in ("{:", "](", "<script", "{{", "onmouseover=\""):
        assert bad not in body, bad
    assert body.strip().startswith("<p>") and body.strip().endswith("</p>")


def test_xof_rounding_examples_from_the_owner():
    assert m.xof_round(1234 / m.XOF_RATE) == 1250 and m.xof_round(13113 / m.XOF_RATE) == 13120
    assert m.xof_round(7.0) == 4600 and m.xof_round(0) == 0 and m.xof_round(100.0) == 65600


def test_taxonomy_splits_categories_tags_sizes_and_featured():
    t = m.taxonomy([{"label": "Robes", "parent": ""}, {"label": "Fête", "parent": "Tags"}, {"label": "M", "parent": "Tailles"}, {"label": "Populaires", "parent": ""}])
    assert t == {"categories": ["Robes"], "tags": ["Fête"], "sizes": ["M"], "featured": True}


def test_shop_catalog_file_and_front_matter_have_categories_and_both_prices(tmp_path):
    class Cats(Fake):
        def product_categories(self): return {"1": [{"label": "Robes", "parent": ""}, {"label": "Soirée", "parent": "Tags"}, {"label": "L", "parent": "Tailles"}]}
    p = shop_prod(1, "Robe rouge")
    m.sync(Cats([p]), tmp_path, "fr", apply=True, images=False, prune=False, mark=False, collection="_products/dolibarr/{lang}", layout="shop-product",
           currency="EUR", include="", out=lambda s: None, mode="shop", catalog_file="_data/products.yml", permalink="/products/{slug}/")
    import json as _j
    data = _j.loads((tmp_path / "_data/products.yml").read_text().split("\n", 1)[1])
    assert len(data) == 1 and data[0]["status"] == "publish" and data[0]["categories"] == ["Robes"] and data[0]["tags"] == ["Soirée"] and data[0]["sizes"] == ["L"]
    assert data[0]["price_xof"] > 0 and data[0]["permalink"].startswith("/products/")
    page = next((tmp_path / "_products/dolibarr/fr").glob("*.md")).read_text()
    assert 'categories: ["Robes"]' in page and "price_xof:" in page


def test_catalog_escapes_markup_and_control_chars_and_api_errors_stop_the_run(tmp_path):
    class Cats(Fake):
        def product_categories(self): return {"1": [{"label": "Ro\x9bbes", "parent": ""}]}
    p = shop_prod(1, "Robe <b>x</b>", description="&lt;img src=x onerror=alert(1)&gt;")
    m.sync(Cats([p]), tmp_path, "fr", apply=True, images=False, prune=False, mark=False, collection="_products/dolibarr/{lang}", layout="shop-product",
           currency="EUR", include="", out=lambda s: None, mode="shop", catalog_file="_data/products.yml")
    import json as _j
    d = _j.loads((tmp_path / "_data/products.yml").read_text().split("\n", 1)[1])[0]
    assert "<img" not in d["description"] and "&lt;img" in d["description"] and "<b>" not in d["name"] and d["categories"] == ["Robes"]

    class Boom(Fake):
        def product_categories(self): raise m.urllib.error.HTTPError("u", 500, "err", {}, None)
    with pytest.raises(m.urllib.error.HTTPError):
        m.sync(Boom([shop_prod(2, "Autre")]), tmp_path / "b", "fr", apply=True, images=False, prune=False, mark=False, collection="_products/dolibarr/{lang}",
               layout="shop-product", currency="EUR", include="", out=lambda s: None, mode="shop")
    with pytest.raises(m.GuardError):
        m.sync(Fake([]), tmp_path, "fr", apply=False, images=False, prune=False, mark=False, collection="x", layout="l", currency="EUR", include="", mode="shop", catalog_file="../x.yml")
