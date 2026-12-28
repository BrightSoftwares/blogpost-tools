# dolibarr-products-to-jekyll

One shared script that publishes Dolibarr products to **any** Jekyll site that keeps products per language. Python stdlib only.

| Mode | Site example | What the page has |
|---|---|---|
| `resale` (default) | eagles-techs.com | marketplace buy links (Vinted, Leboncoin), no payment |
| `shop` | modabyflora.com | price, SKU, stock status, photos, and a JSON data file for the checkout function |

```bash
export DOLIBARR_URL=https://dolibarr.example DOLIBARR_API_KEY=...        # read-only API user recommended
# resale (unchanged behaviour)
python3 dolibarr_products_to_jekyll.py --site-dir ../my-site --lang fr                         # dry run
python3 dolibarr_products_to_jekyll.py --site-dir ../my-site --lang fr --mark --apply          # website_status=listed for live items with an ad
python3 dolibarr_products_to_jekyll.py --site-dir ../my-site --lang fr --apply --images --prune
# shop
python3 dolibarr_products_to_jekyll.py --site-dir ../my-site --mode shop --lang fr --apply --images --max-image-px 1200 --prune \
        --data-file _data/dolibarr_products.json --summary-file "$GITHUB_STEP_SUMMARY"
```

## Use it on a new site (3 steps)
1. In Dolibarr, products to publish have the field **Site web - Jekyll + Stripe - statut = En ligne** (`website_status=listed`). Use another field with `--publish-field` / `--publish-values`.
2. In the site add a layout named after `--layout` (shop default `shop-product`) that renders `page.sku`, `page.price`, `page.status`, `page.images`. Resale pages render the shared include `common/ecommerce/resale-product.html`.
3. Call the reusable workflow `reusable_dolibarr-sync.yml` (daily cron + manual button; added in the next commit of this series, see its header for a 15-line caller).

## Rules and safety
- A product is published when its field holds one of `--publish-values`; in `shop` mode it must also be "en vente" in Dolibarr. Dolibarr is the source of truth.
- Pages carry `generated_by: dolibarr-products-to-jekyll`; **only those are overwritten or pruned**. A same-name page without the marker is a collision: exit 4, nothing written.
- Guards run before any write: Dolibarr API error -> exit 5; prune of at least 2 pages AND more than 30 % of the generated pages, or of all of them -> exit 3 (`--force-prune` after checking Dolibarr); the checkout data file cannot shrink the same way; `--min-products N`. A failure while writing -> exit 6 (partial, idempotent: fix and re-run). Shop products without a price are skipped and listed in the summary.
- Descriptions are data: when they contain Liquid syntax every `{` becomes `&#123;`. Refs and photo names are slugified/validated, and no path may leave the site checkout.
- `--mark` is resale-only. Resale pages are byte-identical to the previous version of the script (golden test); only two things differ on purpose: pages with Liquid in the description, and the log line shows the Dolibarr ref when there is no public ref.
- Photos: copied to `assets/products/<slug>/`, re-downloaded only when Dolibarr's size/date changed (shop mode keeps a `.sync.json` manifest), `--max-image-px` shrinks them (needs Pillow, optional).
- Data file (`--data-file`, shop): `{"products": {SKU: {price_cents, currency, status, stock?, slug, title, permalink, image?}}}`. The checkout function must read the price from it, never from the browser.
- `--stock-policy track` marks goods with Dolibarr stock <= 0 as `out_of_stock` (default `ignore`: most small shops do not keep Dolibarr stock).
- `--alt-lang-url` (shop): writes `alt_lang_url` into each page's front matter for sites whose language switcher reads it (e.g. a shared `page.alt_lang_url | default: <naive swap>` pattern) - useful since single-language shop products have no real translated twin. Preserved across a later run that omits the flag, the same way a real `stripe_price_id` is never regressed to a placeholder.
- Adapted from `infra-automation/services/resale-photos/tools/resale/website_sync.py`. Never put the site address in a marketplace ad.
- Tests: `python3 -m pytest dolibarr-products-to-jekyll`.

## Notes
- Needs Python 3.9 or newer (Pillow only for `--max-image-px`).
- Optional Dolibarr extrafield `website_category` sets the page category in `shop` mode (default `boutique`); resale mode ignores it (default `occasion`).
- Shop pages: markup that Dolibarr text carries (even entity-encoded) is escaped, never live HTML. Characters YAML refuses (C0/C1 controls, line separators, lone surrogates) are removed from every text field.
- A Dolibarr glitch that answers thinly (missing descriptions or photos, fewer products) is stopped by the guards when it touches 2+ pages and more than 30 % of them. A smaller loss goes through, and several consecutive small runs could add up: keep the daily run's summary visible and the git history (every run is one revertable commit).

## Shop mode: categories, tags, sizes, FCFA and catalog file (added 2026-12-17)

- Dolibarr product categories are exported to the page front matter: a category whose **parent** is named `Tags` becomes a tag, parent `Tailles` becomes a size, a product in category `Populaires` or `Notre sélection` is `featured` (catalog file only); every other category is a category.
- `price_xof` = the euro price converted at the fixed peg 655.957 and rounded **up** (below 10 000 to the next 50, from 10 000 to the next 10: 1234 -> 1250, 13113 -> 13120). Shown next to the euro price.
- `--catalog-file _data/products.yml` also writes the whole published catalog in the WooCommerce shape the Belle theme reads (JSON content, valid YAML) so shop, home, category and cart pages keep working unchanged.
