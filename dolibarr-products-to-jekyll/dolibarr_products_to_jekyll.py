#!/usr/bin/env python3
"""Dolibarr products -> a Jekyll `products` collection. One shared script for every Jekyll site.

Two modes (same engine, different defaults):
  resale  (default, eagles-techs.com) stage 1, no payment: each page links OUT to the product's marketplace ads (Vinted, Leboncoin).
  shop    (modabyflora.com and any shop) publishes the products whose Dolibarr field "Site web - statut" is "En ligne" with price, stock and a
          checkout SKU; also writes a small JSON data file the site's checkout function reads (never trust a price sent by a browser).

  python3 dolibarr_products_to_jekyll.py --site-dir ../site --lang fr                                    # dry run (default), resale mode
  python3 dolibarr_products_to_jekyll.py --site-dir ../site --lang fr --mark --apply                     # resale: website_status=listed for live items with an ad
  python3 dolibarr_products_to_jekyll.py --site-dir ../site --mode shop --lang fr --apply --images --prune \\
        --data-file _data/dolibarr_products.json --summary-file sync-summary.md

Selection (explicit, never guessed): a product is published when its extrafield (--publish-field) holds one of --publish-values.
  resale: website_status in listed, reserved, sold (sold items stay as a "Vendu" page).   shop: website_status = listed ("En ligne") AND the product is "en vente"
  (any other extrafield works: --publish-field website_publish --publish-values 1,oui).
Pages carry `generated_by: dolibarr-products-to-jekyll`; only those are ever overwritten or pruned. A page without that marker that has the
same name is a COLLISION: the run stops (exit 4) and writes nothing. Nothing outside the collection (and assets/products, data file) is touched.
Safety guards, checked BEFORE any file is written: an API error stops the run (exit 5); a prune that would remove more than --max-prune-ratio
(default 30 %) of the generated pages, or all of them, stops it (exit 3) unless --force-prune; --min-products N refuses a suspiciously small catalogue.
Env: DOLIBARR_URL, DOLIBARR_API_KEY (or DOLIBARR_APIKEY). Python stdlib only (Pillow is optional, for --max-image-px); the Dolibarr front
rejects the default urllib agent, so a curl agent is sent.
Never put the site address in a marketplace ad (marketplace rules).
"""
from __future__ import annotations

import argparse
import base64
import html
import http.client
import io
import json
import math
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

MARK = "generated_by: dolibarr-products-to-jekyll"
SITE_STATUSES = ("listed", "reserved", "sold")
CONDITION_LABEL = {"fr": {"new": "Neuf", "like_new": "Comme neuf", "good": "Bon état", "fair": "État correct", "parts": "Pour pièces"},
                   "en": {"new": "New", "like_new": "Like new", "good": "Good condition", "fair": "Fair condition", "parts": "For parts"}}
BUY_LABEL = {"fr": "Acheter sur {}", "en": "Buy on {}"}
STATUS = {"listed": "available", "reserved": "reserved", "sold": "sold"}
IMG_RE = re.compile(r"\.(jpe?g|png|webp)$", re.I)
SAFE_IMG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.(jpe?g|png|webp)$", re.I)   # shop: a photo name ends up in HTML attributes and URLs
TRUE_VALUES = ("1", "true", "yes", "oui", "on")
# Defaults per mode. The CLI overrides any of them.
MODES = {
    "resale": {"publish_field": "website_status", "publish_values": SITE_STATUSES, "collection": "_products/{lang}",
               "layout": "resale-product", "include": "common/ecommerce/resale-product.html", "category": "occasion"},
    "shop": {"publish_field": "website_status", "publish_values": ("listed",), "collection": "_products/dolibarr/{lang}",
             "layout": "shop-product", "include": "", "category": "boutique"},
}
MAX_PRICE = 1_000_000
XOF_RATE = 655.957                                                          # fixed CFA franc / euro peg (currency-board constant, not a live rate)
TAG_PARENTS = ("tags", "etiquettes", "mots-cles")                           # Dolibarr product categories whose PARENT has one of these names become tags
SIZE_PARENTS = ("tailles", "taille", "sizes")                               # ... or sizes
FEATURED_LABELS = ("populaires", "notre selection", "selection")           # a product in one of these categories is "featured" (home + popular widgets)
NEW_DAYS = 45                                                               # shop catalog: created less than this many days ago = is_new
MIN_PRICE = 0.01                                                            # a price that rounds to 0 cents is never published
EXIT_GUARD, EXIT_COLLISION, EXIT_API, EXIT_APPLY = 3, 4, 5, 6
CTRL_RE = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff\ufffe\uffff]')   # what YAML refuses, plus line separators


class GuardError(Exception):
    """A safety guard stopped the run before anything was written."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


class ApplyError(Exception):
    """Something failed after the run started writing: the run is idempotent, re-running it finishes the job."""


class Dolibarr:
    def __init__(self, url: str, key: str):
        self.base, self.key = url.rstrip("/") + "/api/index.php", key

    def _req(self, method: str, path: str, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"DOLAPIKEY": self.key, "User-Agent": "curl/8.5.0", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)

    def products(self) -> list[dict]:
        """Every product. Any error stops the run (a partial list must never reach the prune step); a 404 on a later page is the end of the list."""
        out, page = [], 0
        while True:
            try:
                rows = self._req("GET", f"/products?limit=100&page={page}&sortfield=t.rowid&sortorder=ASC&includeextrafields=1")
            except urllib.error.HTTPError as e:
                if e.code == 404 and page > 0:
                    return out
                raise
            out += rows
            if len(rows) < 100:
                return out
            page += 1

    def product_categories(self) -> dict[str, list[dict]]:
        """product id -> [{label, parent}] from the Dolibarr product categories. Empty on any API problem (categories are optional)."""
        try:
            cats = self._req("GET", "/categories?type=product&limit=500&sortfield=t.rowid&sortorder=ASC") or []
        except urllib.error.HTTPError as e:
            if e.code == 404:                                              # no category at all
                return {}
            raise                                                          # any other answer is a glitch: plan phase, nothing is written
        label = {str(c.get("id")): c.get("label", "") for c in cats}
        res: dict[str, list[dict]] = {}
        for c in cats:
            try:
                objs = self._req("GET", f"/categories/{c['id']}/objects?type=product&limit=1000") or []
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    continue                                               # 404 = no product in that category
                raise
            for o in objs:
                res.setdefault(str(o.get("id")), []).append({"label": c.get("label", ""), "parent": label.get(str(c.get("fk_parent")), "")})
        return res

    def documents(self, product_id) -> list[dict]:
        try:
            return self._req("GET", f"/documents?modulepart=product&id={product_id}") or []
        except urllib.error.HTTPError as e:
            if e.code == 404:                                              # Dolibarr answers 404 when a product has no document
                return []
            raise

    def download(self, ref: str, name: str) -> bytes:
        f = self._req("GET", "/documents/download?modulepart=product&original_file=" + urllib.request.quote(f"{ref}/{name}"))
        return base64.b64decode(f["content"])

    def update(self, product_id, body: dict):
        return self._req("PUT", f"/products/{product_id}", body)


def xof_round(eur: float) -> int:
    """Euro price shown in FCFA, rounded UP: below 10 000 to the next 50, from 10 000 to the next 10 (1234 -> 1250, 13113 -> 13120)."""
    x = max(eur, 0.0) * XOF_RATE
    step = 50 if x < 10000 else 10
    return int(math.ceil(x / step - 1e-9) * step)


def taxonomy(cats: list[dict]) -> dict:
    """Split a product's Dolibarr categories into categories / tags / sizes and a featured flag (names are matched without accents or case)."""
    out = {"categories": [], "tags": [], "sizes": [], "featured": False}
    for c in cats or []:
        lab, par = CTRL_RE.sub("", c.get("label") or "").strip(), slugify(c.get("parent") or "")
        if not lab:
            continue
        if par in TAG_PARENTS:
            out["tags"].append(lab)
        elif par in SIZE_PARENTS:
            out["sizes"].append(lab)
        elif slugify(lab).replace("-", " ") in FEATURED_LABELS:
            out["featured"] = True
        else:
            out["categories"].append(lab)
    return out


def opt(p: dict, name: str):
    v = (p.get("array_options") or {}).get("options_" + name)
    return None if v in ("", None) else v


def slugify(text: str) -> str:
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:70].strip("-")


def to_text(raw: str) -> str:
    t = re.sub(r"(?i)<\s*br\s*/?>|</p>|</li>|</div>", "\n", raw or "")
    t = html.unescape(re.sub(r"<[^>]+>", "", t))
    t = CTRL_RE.sub("", t)
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+\n", "\n", t)).strip()


def liquid_safe(text: str) -> str:
    """A product description is data, never a template: when it holds Liquid syntax every `{` becomes an HTML entity (renders the same, cannot run)."""
    if "{%" in text or "{{" in text or "{#" in text:
        return text.replace("{", "&#123;")
    return text


def is_generated(text: str) -> bool:
    """The marker must be the second line of the file (inside the front matter), not a quote somewhere in a hand-made page."""
    lines = text.split("\n", 2)
    return len(lines) > 1 and lines[0].strip() == "---" and lines[1].strip() == MARK


def inside(base: Path, path: Path) -> Path:
    """Refuse any path that would land outside `base` (a hostile ref or photo name must never write elsewhere)."""
    if not path.resolve().is_relative_to(base.resolve()):
        raise GuardError(EXIT_GUARD, f"refusing to touch {path}: outside {base}")
    return path


def page_slug(p: dict) -> str:
    ref = slugify(str(opt(p, "public_ref") or p.get("ref") or p.get("id")))
    title = re.sub(r"\s*[-·]\s*R\d+\s*$", "", p.get("label") or "", flags=re.I)   # titles end with the ref: do not repeat it
    return f"{ref}-{slugify(title)}".strip("-") or f"p{int(to_float(p.get('id')))}"


def wants_site(p: dict, field: str = "website_status", values=SITE_STATUSES, shop: bool = False) -> bool:
    v = opt(p, field)
    if v is None or str(v).strip().lower() not in values:
        return False
    return not shop or str(p.get("status", "1")) == "1"          # shop: only products "en vente" in Dolibarr


def markable(p: dict) -> bool:
    """Live on a marketplace (lifecycle listed + an ad URL), not sold, and not already on the site."""
    return (opt(p, "lifecycle") == "listed" and bool(opt(p, "vinted_url") or opt(p, "leboncoin_url")) and not opt(p, "website_status")
            and opt(p, "vinted_status") != "sold" and opt(p, "leboncoin_status") != "sold")


def buy_links(p: dict, lang: str) -> list[dict]:
    out = []
    for key, name in (("vinted_url", "Vinted"), ("leboncoin_url", "Leboncoin")):
        u = opt(p, key)
        if u and str(u).startswith("https://"):
            out.append({"label": BUY_LABEL[lang].format(name), "url": u})
    return out


def to_float(v, default=0.0) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def front_matter(p: dict, lang: str, images: list[str], layout: str, currency: str, mode: str = "resale", stock_policy: str = "ignore",
                 permalink: str = "/{lang}/products/{slug}/", stripe_site_slug: str | None = None,
                 existing_stripe_price_id: str | None = None, alt_lang_url: str | None = None) -> dict:
    s = page_slug(p)
    price = opt(p, "website_price") or p.get("price_ttc") or p.get("price") or 0
    fm = {"layout": layout, "lang": lang, "title": re.sub(r"\s*[-·]\s*R\d+\s*$", "", p.get("label") or s, flags=re.I),
          "description": to_text(p.get("description"))[:160].replace("\n", " "), "price": round(to_float(price), 2), "currency": currency,
          "product_id": opt(p, "public_ref") or p.get("ref"), "slug": s, "permalink": permalink.format(lang=lang, slug=s),
          "category": (opt(p, "website_category") if mode == "shop" else None) or MODES[mode]["category"],
          "condition": CONDITION_LABEL[lang].get(opt(p, "item_condition") or ""),
          "dolibarr_id": int(p["id"])}
    shop = mode == "shop"
    if shop:                                                        # shop pages sit next to a checkout: entity-decoded markup must never become live HTML
        fm["description"] = html.escape(fm["description"], quote=False)
    if not shop:                                                    # key order of the original script: condition, status, dolibarr_id, image(s), buy_links
        fm = {**{k: v for k, v in fm.items() if k != "dolibarr_id"}, "status": STATUS.get(opt(p, "website_status"), "available"),
              "dolibarr_id": fm["dolibarr_id"]}
    else:
        goods = str(p.get("type", "0")) == "0"
        stock = int(to_float(p.get("stock_reel")))
        fm["sku"] = p.get("ref")
        if existing_stripe_price_id:                                    # a real id from a previous Stripe sync: never regress it to a placeholder
            fm["stripe_price_id"] = existing_stripe_price_id
        elif stripe_site_slug:                                          # placeholder until the Stripe sync workflow writes the real price_id
            fm["stripe_price_id"] = f"price_PLACEHOLDER_{stripe_site_slug}_{fm['sku']}_{lang}"
        fm["status"] = "out_of_stock" if (stock_policy == "track" and goods and stock <= 0) else "available"
        if stock_policy == "track" and goods:
            fm["stock"] = max(stock, 0)
        tx = p.get("_taxo") or {}
        fm["price_xof"] = xof_round(fm["price"])
        for k in ("categories", "tags", "sizes"):
            if tx.get(k):
                fm[k] = tx[k]
        if tx.get("categories") and not opt(p, "website_category"):
            fm["category"] = tx["categories"][0]
        if alt_lang_url:                                                # shop pages are usually single-language: no real translated twin to
            fm["alt_lang_url"] = alt_lang_url                           # link to, so this points the language switcher at the best fallback
                                                                          # (e.g. the other language's shop index) instead of a naive-swap 404
    if images:
        fm["image"], fm["images"] = images[0], images
    if not shop and buy_links(p, lang):
        fm["buy_links"] = buy_links(p, lang)
    return {k: (CTRL_RE.sub("", v) if isinstance(v, str) else v) for k, v in fm.items() if v not in (None, "")}


def render(p: dict, lang: str, images: list[str], layout: str, currency: str, include: str, **kw) -> str:
    fm = front_matter(p, lang, images, layout, currency, **kw)
    lines = ["---", MARK] + [f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in fm.items()] + ["---"]
    tail = f"\n\n{{% include {include} %}}\n" if include else "\n"
    body = to_text(p.get("description"))
    if kw.get("mode") == "shop":
        # Block HTML, never Markdown: kramdown would turn "{: onmouseover=..}" or "[x](javascript:..)" into live attributes/links.
        paras = [x.strip() for x in re.split(r"\n\s*\n", body) if x.strip()]
        body = "\n\n".join("<p>" + html.escape(x, quote=True).replace("\n", "<br>") + "</p>" for x in paras)
        for ch, ent in (("{", "&#123;"), ("}", "&#125;"), ("[", "&#91;"), ("]", "&#93;"), ("*", "&#42;"), ("_", "&#95;"), ("`", "&#96;")):
            body = body.replace(ch, ent)
    return "\n".join(lines) + f"\n\n{liquid_safe(body)}" + tail


def shrink(data: bytes, max_px: int) -> bytes:
    """Resize a photo to at most max_px on its long side (Pillow optional: without it the original is kept)."""
    if not max_px:
        return data
    try:
        from PIL import Image
    except ImportError:
        return data
    try:
        im = Image.open(io.BytesIO(data))
        fmt = (im.format or "JPEG").upper()
        if fmt not in ("JPEG", "PNG", "WEBP"):
            return data
        if max(im.size) <= max_px and len(data) < 300_000:
            return data
        im.thumbnail((max_px, max_px))
        buf = io.BytesIO()
        if fmt == "PNG":
            im.save(buf, "PNG", optimize=True)
        elif fmt == "WEBP":
            im.save(buf, "WEBP", quality=82)
        else:
            im.convert("RGB").save(buf, "JPEG", quality=82, optimize=True)
        return buf.getvalue() if len(buf.getvalue()) < len(data) else data
    except Exception:
        return data


def atomic_write(path: Path, text: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + path.name + ".tmp")                          # dot-prefixed: Jekyll never publishes a leftover
    if isinstance(text, bytes):
        tmp.write_bytes(text)
    else:
        tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def sync(api, site: Path, lang: str, apply: bool, images: bool, prune: bool, mark: bool, collection: str, layout: str, currency: str,
         include: str, out=print, *, mode: str = "resale", publish_field: str | None = None, publish_values=None, stock_policy: str = "ignore",
         permalink: str = "/{lang}/products/{slug}/", data_file: str | None = None, max_prune_ratio: float = 0.3, force_prune: bool = False,
         min_products: int = 0, max_image_px: int = 0, catalog_file: str | None = None, stripe_site_slug: str | None = None,
         alt_lang_url: str | None = None) -> dict:
    cfg = MODES[mode]
    if catalog_file:
        if mode != "shop":
            raise GuardError(EXIT_GUARD, "--catalog-file is for shop mode only")
        inside(site, site / catalog_file)
        if data_file and Path(catalog_file) == Path(data_file):
            raise GuardError(EXIT_GUARD, "--catalog-file and --data-file must be different files")
    publish_field = publish_field or cfg["publish_field"]
    publish_values = tuple(v.strip().lower() for v in (publish_values or cfg["publish_values"]))
    shop = mode == "shop"
    coll = site / collection.format(lang=lang)
    rows = api.products()                                                  # raises on any API problem: nothing is written
    res = {"marked": [], "written": [], "pruned": [], "images": 0, "published": 0, "data_file": None}
    # ---- plan phase: decide everything and run the guards before the first write ----
    to_mark = [p for p in rows if mark and markable(p) and str(p.get("id", "")).isdigit()]
    res["marked"] = [opt(p, "public_ref") for p in to_mark]
    res["skipped"] = []
    selected = [p for p in rows if wants_site(p, publish_field, publish_values, shop) or p in to_mark]
    for p in [p for p in selected if not str(p.get("id", "")).isdigit()]:
        res["skipped"].append(f"{p.get('ref')}: no Dolibarr id")
    selected = [p for p in selected if str(p.get("id", "")).isdigit()]
    if shop:                                                               # a product without a price must never be sold for 0
        priced = []
        for p in selected:
            if MIN_PRICE <= round(to_float(opt(p, "website_price") or p.get("price_ttc") or p.get("price")), 2) <= MAX_PRICE:
                priced.append(p)
            else:
                res["skipped"].append(f"{p.get('ref')}: no usable price")
                out(f"[SKIP ] {p.get('ref')} has no usable price in Dolibarr, not published")
        selected = priced
        cats = api.product_categories() if selected and hasattr(api, "product_categories") else {}
        for p in selected:
            p["_taxo"] = taxonomy(cats.get(str(p.get("id")), []))
    seen: dict[str, dict] = {}
    for p in selected:
        s = page_slug(p)
        if s in seen:
            raise GuardError(EXIT_COLLISION, f"two products share the page name {s}.md ({seen[s].get('ref')} and {p.get('ref')})")
        seen[s] = p
    keys: dict[str, str] = {}
    for s_, p in (seen.items() if shop else []):                         # the SKU is only used by the shop data file
        k = str(p.get("ref"))
        if k in keys:
            raise GuardError(EXIT_COLLISION, f"two products share the SKU {k} ({keys[k]} and {s_}): fix it in Dolibarr, nothing was written")
        keys[k] = s_
    if len(seen) < min_products:
        raise GuardError(EXIT_GUARD, f"only {len(seen)} product(s) selected, --min-products is {min_products}: refusing to continue")
    existing = sorted(coll.glob("*.md")) if coll.exists() else []
    generated = [f for f in existing if is_generated(f.read_text(encoding="utf-8", errors="ignore")[:400])]
    for s in seen:
        f = inside(coll, coll / f"{s}.md")
        inside(site / "assets" / "products", site / "assets" / "products" / s)
        if f.exists() and f not in generated:
            raise GuardError(EXIT_COLLISION, f"{f} exists and is not generated by this script: rename the product or the file, nothing was written")
    to_prune = [f for f in generated if f"{f.stem}" not in seen] if prune else []
    if to_prune and not force_prune:
        if not seen:
            raise GuardError(EXIT_GUARD, f"the run would remove all {len(generated)} generated pages and publish none: refusing (use --force-prune)")
        if len(to_prune) >= 2 and len(to_prune) > max_prune_ratio * len(generated):
            raise GuardError(EXIT_GUARD, f"the run would remove {len(to_prune)} of {len(generated)} generated pages "
                                         f"(limit {int(max_prune_ratio * 100)} %): refusing (use --force-prune after checking Dolibarr)")
    docs = {s_: api.documents(p["id"]) for s_, p in seen.items()} if images else {}      # read in the plan phase: an API error here writes nothing
    thin = 0                                                               # existing pages that a thin Dolibarr answer would empty (body or photos)
    for s_, p in seen.items():
        f = coll / f"{s_}.md"
        if f in generated:
            old = f.read_text(encoding="utf-8", errors="ignore")
            had_body = bool(old.split("---\n", 2)[-1].replace("{% include", "").strip()) if old.count("---\n") >= 2 else False
            lost_body = had_body and not to_text(p.get("description"))
            lost_img = images and "\nimage:" in old and not any(IMG_RE.search(d.get("name", "")) for d in docs[s_])
            thin += bool(lost_body or lost_img)
    n_existing = len([1 for s_ in seen if coll / f"{s_}.md" in generated])
    if not force_prune and thin >= 2 and thin > max_prune_ratio * n_existing:
        raise GuardError(EXIT_GUARD, f"{thin} of {n_existing} existing pages would lose their text or photos (thin Dolibarr answer?): refusing (use --force-prune)")
    if data_file and shop and not force_prune:                             # the checkout data must not collapse because Dolibarr answered thinly
        old = site / data_file
        try:
            before = len(json.loads(old.read_text(encoding="utf-8")).get("products", {})) if old.exists() else 0
        except (ValueError, AttributeError):
            before = 0
        if before and (not seen or (before - len(seen) >= 2 and before - len(seen) > max_prune_ratio * before)):
            raise GuardError(EXIT_GUARD, f"the checkout data file would shrink from {before} to {len(seen)} products: refusing (use --force-prune)")
    # ---- apply phase (anything failing from here on leaves a partial but idempotent state: re-run to finish) ----
    try:
        _apply(api, site, lang, apply, images, collection, layout, currency, include, out, mode, shop, publish_field, stock_policy, permalink,
               data_file, max_image_px, to_mark, seen, coll, to_prune, res, docs, catalog_file, stripe_site_slug, alt_lang_url)
    except (GuardError, ApplyError):
        raise
    except Exception as e:
        raise ApplyError(f"{type(e).__name__}: {e}") from e
    return res


def _apply(api, site, lang, apply, images, collection, layout, currency, include, out, mode, shop, publish_field, stock_policy, permalink,
           data_file, max_image_px, to_mark, seen, coll, to_prune, res, docs, catalog_file=None, stripe_site_slug=None, alt_lang_url=None):
    for p in to_mark:
        out(f"[{'MARK ' if apply else 'DRY  '}] {opt(p, 'public_ref')} website_status=listed")
        if apply:
            api.update(p["id"], {"array_options": {"options_website_status": "listed"}})
            p.setdefault("array_options", {})["options_website_status"] = "listed"
    catalogue: dict[str, dict] = {}
    catalog: list[dict] = []
    kw = dict(mode=mode, stock_policy=stock_policy, permalink=permalink, stripe_site_slug=stripe_site_slug, alt_lang_url=alt_lang_url)
    res["published"] = len(seen)
    for s, p in seen.items():
        imgs: list[str] = []
        if images:
            sdir = inside(site / "assets" / "products", site / "assets" / "products" / s)
            manifest_path = sdir / ".sync.json"
            try:
                manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
            except ValueError:
                manifest = {}
            changed = False
            for d in sorted(docs.get(s, []), key=lambda d: d.get("name", "")):
                n = d.get("name", "")
                if not IMG_RE.search(n) or Path(n).name != n or n.startswith(".") or (shop and not SAFE_IMG_RE.match(n)):
                    continue
                imgs.append(f"/assets/products/{s}/{n}")
                stamp = f"{d.get('size', '')}:{d.get('date', '')}"
                dest = sdir / n
                if apply and (not dest.exists() or (n in manifest and manifest[n] != stamp)):
                    try:
                        atomic_write(dest, shrink(api.download(p["ref"], n), max_image_px))
                    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError) as e:      # one bad photo must not block every other price and page
                        res["skipped"].append(f"{p.get('ref')}: photo {n} not downloaded ({type(e).__name__})")
                        out(f"[SKIP ] photo {n} of {p.get('ref')}: {type(e).__name__}")
                        if not dest.exists():
                            imgs.remove(f"/assets/products/{s}/{n}")
                        continue
                    manifest[n] = stamp
                    res["images"] += 1
                    changed = True
                elif apply and n not in manifest:                          # photo from before the manifest existed: remember it from now on
                    manifest[n] = stamp
                    changed = True
            if apply and shop:                                              # a photo removed in Dolibarr leaves the site too (manifest entries only)
                current = {d.get("name", "") for d in docs.get(s, [])}
                for n in ([] if not current else [n for n in manifest if n not in current]):   # an empty answer is a glitch, not 'all photos removed'
                    if Path(n).name == n and (sdir / n).is_file() and not (sdir / n).is_symlink():
                        (sdir / n).unlink()
                    del manifest[n]
                    changed = True
            if apply and changed and shop:                              # resale keeps its historical layout: photos only, no manifest
                atomic_write(manifest_path, json.dumps(manifest, sort_keys=True, indent=1) + "\n")
        path = coll / f"{s}.md"
        if shop and kw.get("stripe_site_slug"):                        # never clobber a real Stripe price_id back to a placeholder on re-run
            kw.pop("existing_stripe_price_id", None)
            if path.exists():
                old_text = path.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r'^stripe_price_id:\s*"?(price_[^"\n]*)"?\s*$', old_text, re.M)
                if m and "PLACEHOLDER" not in m.group(1):
                    kw["existing_stripe_price_id"] = m.group(1)
        if shop:
            kw["alt_lang_url"] = alt_lang_url                           # reset every iteration first - a value picked up for one product
            if not alt_lang_url and path.exists():                     # below must never leak into the next one's kw dict
                old_text = path.read_text(encoding="utf-8", errors="ignore")  # a caller that forgot --alt-lang-url on a re-run must not
                m = re.search(r'^alt_lang_url:\s*"?([^"\n]*)"?\s*$', old_text, re.M)  # silently wipe the fallback an earlier run set
                if m:
                    kw["alt_lang_url"] = m.group(1)
        text = render(p, lang, imgs, layout, currency, include, **kw)
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            out(f"[{'WRITE' if apply else 'DRY  '}] {path} ({opt(p, publish_field)}, {opt(p, 'public_ref') or p.get('ref')})")
            res["written"].append(str(path))
            if apply:
                atomic_write(path, text)
        fm = front_matter(p, lang, imgs, layout, currency, **kw)
        catalogue[str(fm.get("sku") or fm.get("product_id") or s)] = (
            {k: fm[k] for k in ("title", "currency", "status", "permalink", "image", "stock", "stripe_price_id") if k in fm}
            | {"price_cents": int(round(fm["price"] * 100)), "slug": s})
        if catalog_file and shop:
            created = int(to_float(p.get("date_creation")))
            tx = p.get("_taxo") or {}
            stock_q = int(fm.get("stock", 0)) if "stock" in fm else None
            esc = lambda v: html.escape(v, quote=False)                     # theme prints these raw: no markup may come from Dolibarr
            body = "\n\n".join("<p>" + html.escape(x.strip(), quote=True).replace("\n", "<br>") + "</p>"
                                for x in re.split(r"\n\s*\n", to_text(p.get("description"))) if x.strip())
            catalog.append({"id": str(p["id"]), "name": html.escape(fm["title"], quote=True).replace("&#x27;", "'"), "slug": s, "sku": fm.get("sku"), "status": "publish", "type": "simple",
                            "price": f"{fm['price']:.2f}", "regular_price": f"{fm['price']:.2f}", "sale_price": "", "on_sale": False,
                            "price_xof": fm["price_xof"], "currency": currency, "permalink": fm["permalink"],
                            "short_description": fm.get("description", ""), "description": body,
                            "images": imgs, "categories": [esc(x) for x in tx.get("categories", [])], "tags": [esc(x) for x in tx.get("tags", [])],
                            "sizes": [esc(x) for x in tx.get("sizes", [])],
                            "featured": bool(tx.get("featured")), "stock_status": "outofstock" if fm["status"] == "out_of_stock" else "instock",
                            "manage_stock": stock_q is not None, "stock_quantity": stock_q,
                            "date_created": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(created)) if created else "",
                            "is_new": bool(created and time.time() - created < NEW_DAYS * 86400)})
    for f in to_prune:
        out(f"[{'PRUNE' if apply else 'DRY  '}] {f}")
        res["pruned"].append(str(f))
        if apply:
            f.unlink()
            adir = site / "assets" / "products" / f.stem
            if adir.is_dir() and not adir.is_symlink() and (adir / ".sync.json").is_file():   # only photo folders this script created
                try:
                    names = list(json.loads((adir / ".sync.json").read_text()))
                except (ValueError, TypeError):
                    names = []
                for n in names + [".sync.json"]:
                    x = adir / n
                    if Path(n).name == n and x.is_file() and not x.is_symlink():
                        x.unlink()
                try:
                    adir.rmdir()
                except OSError:
                    pass
    if catalog_file and shop:
        target = inside(site, site / catalog_file)
        catalog.sort(key=lambda x: x["date_created"], reverse=True)
        text = "# generated_by: dolibarr-products-to-jekyll (do not edit: rewritten by the daily sync)\n" + json.dumps(catalog, ensure_ascii=False, indent=1) + "\n"
        if not target.exists() or target.read_text(encoding="utf-8") != text:
            out(f"[{'WRITE' if apply else 'DRY  '}] {target} ({len(catalog)} products)")
            res["catalog_file"] = str(target)
            if apply:
                atomic_write(target, text)
    if data_file and shop:
        target = site / data_file
        text = json.dumps({"products": dict(sorted(catalogue.items()))}, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
        if not target.exists() or target.read_text(encoding="utf-8") != text:
            out(f"[{'WRITE' if apply else 'DRY  '}] {target}")
            res["data_file"] = str(target)
            if apply:
                atomic_write(target, text)


def summary_markdown(r: dict, mode: str, applied: bool) -> str:
    lines = [f"## Dolibarr sync ({mode}, {'APPLY' if applied else 'DRY RUN'})", "",
             "| | |", "|---|---|", f"| Products published | {r['published']} |", f"| Pages written or changed | {len(r['written'])} |",
             f"| Pages removed | {len(r['pruned'])} |", f"| Photos downloaded | {r['images']} |", f"| Marked in Dolibarr | {len(r['marked'])} |", ""]
    for title, key in (("Written", "written"), ("Removed", "pruned"), ("Skipped (fix in Dolibarr)", "skipped")):
        if r.get(key):
            lines += [f"**{title}**", ""] + [f"- `{x}`" for x in r[key][:50]] + [""]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--site-dir", required=True, help="checkout of the Jekyll site")
    ap.add_argument("--mode", choices=sorted(MODES), default="resale", help="resale (marketplace links) or shop (price, stock, checkout SKU)")
    ap.add_argument("--lang", default="fr")
    ap.add_argument("--collection", help="folder under the site, {lang} is replaced (default depends on --mode)")
    ap.add_argument("--layout", help="site layout (default depends on --mode)")
    ap.add_argument("--include", help="shared include rendered at the end of each page; '' for none (default depends on --mode)")
    ap.add_argument("--currency", default="EUR")
    ap.add_argument("--publish-field", help="Dolibarr extrafield that selects products (default depends on --mode)")
    ap.add_argument("--publish-values", help="comma separated values of that field that mean 'publish' (default depends on --mode)")
    ap.add_argument("--stock-policy", choices=("ignore", "track"), default="ignore", help="shop: track = out_of_stock when Dolibarr stock <= 0 (goods only)")
    ap.add_argument("--permalink", default="/{lang}/products/{slug}/")
    ap.add_argument("--data-file", help="shop: JSON read by the checkout function, relative to --site-dir, e.g. _data/dolibarr_products.json")
    ap.add_argument("--catalog-file", help="shop: also write the whole published catalog as a Jekyll data file in the WooCommerce shape the Belle theme reads, e.g. _data/products.yml (JSON content, valid YAML)")
    ap.add_argument("--stripe-site-slug", help="shop: site tag for the stripe_price_id placeholder (price_PLACEHOLDER_<slug>_<sku>_<lang>), e.g. 'eaglestechs'; omit to skip writing a placeholder")
    ap.add_argument("--alt-lang-url", help="shop: alt_lang_url frontmatter for the language switcher when a page has no real translated twin (e.g. the other language's shop index), e.g. '/en/shop/'")
    ap.add_argument("--summary-file", help="write a markdown summary (use $GITHUB_STEP_SUMMARY)")
    ap.add_argument("--mark", action="store_true", help="resale: set website_status=listed on live items that have an ad")
    ap.add_argument("--images", action="store_true", help="copy the Dolibarr product photos into assets/products/<slug>/")
    ap.add_argument("--max-image-px", type=int, default=0, help="shrink photos to this size on the long side (needs Pillow; 0 = keep)")
    ap.add_argument("--prune", action="store_true", help="remove generated pages that are no longer published")
    ap.add_argument("--max-prune-ratio", type=float, default=0.3, help="refuse to remove more than this share of generated pages")
    ap.add_argument("--force-prune", action="store_true", help="skip the prune guard (after checking Dolibarr by hand)")
    ap.add_argument("--min-products", type=int, default=0, help="refuse to continue if fewer products are selected")
    ap.add_argument("--apply", action="store_true", help="write (default is a dry run)")
    ap.add_argument("--list", action="store_true", help="accepted for readability; the default is already a dry run")
    a = ap.parse_args(argv)
    if a.mode == "shop" and a.mark:
        ap.error("--mark is for resale mode only (in shop mode it would overwrite the field that publishes products)")
    cfg = MODES[a.mode]
    key = os.environ.get("DOLIBARR_API_KEY") or os.environ.get("DOLIBARR_APIKEY")
    if not key or not os.environ.get("DOLIBARR_URL"):
        print("set DOLIBARR_URL and DOLIBARR_API_KEY", file=sys.stderr)
        return 2
    try:
        r = sync(Dolibarr(os.environ["DOLIBARR_URL"], key), Path(a.site_dir), a.lang, a.apply, a.images, a.prune, a.mark,
                 a.collection or cfg["collection"], a.layout or cfg["layout"], a.currency, cfg["include"] if a.include is None else a.include,
                 mode=a.mode, publish_field=a.publish_field, publish_values=a.publish_values.split(",") if a.publish_values else None,
                 stock_policy=a.stock_policy, permalink=a.permalink, data_file=a.data_file, max_prune_ratio=a.max_prune_ratio,
                 force_prune=a.force_prune, min_products=a.min_products, max_image_px=a.max_image_px, catalog_file=a.catalog_file,
                 stripe_site_slug=a.stripe_site_slug, alt_lang_url=a.alt_lang_url)
    except GuardError as e:
        print(f"STOPPED: {e}", file=sys.stderr)
        return e.code
    except ApplyError as e:
        print(f"STOPPED while writing: {e}. Some files or Dolibarr marks may already be changed; the run is idempotent, fix the cause and re-run", file=sys.stderr)
        return EXIT_APPLY
    except (OSError, http.client.HTTPException, ValueError, AttributeError) as e:                # plan phase only: nothing written yet. Never prints the key (header)
        print(f"STOPPED: Dolibarr API problem ({type(e).__name__}: {e}); nothing was written or removed", file=sys.stderr)
        return EXIT_API
    print(f"# marked {len(r['marked'])}, pages {len(r['written'])}, images {r['images']}, pruned {len(r['pruned'])}, mode={'APPLY' if a.apply else 'DRY RUN'}")
    if a.summary_file:
        with open(a.summary_file, "a", encoding="utf-8") as f:
            f.write(summary_markdown(r, a.mode, a.apply) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
