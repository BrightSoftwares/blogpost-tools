#!/usr/bin/env python3
"""
Stripe Product Sync Script

Reads product markdown files from Jekyll blog, creates products in Stripe,
and updates the files with real Stripe Price IDs.

Usage:
    python stripe_product_sync.py --products-dir /path/to/_products --stripe-key sk_test_xxx
"""

import os
import re
import argparse
import json
from pathlib import Path
from typing import Dict, List, Tuple

try:
    import stripe
except ImportError:
    print("Error: stripe package not installed. Install with: pip install stripe")
    exit(1)


def parse_product_frontmatter(file_path: Path) -> Dict[str, str]:
    """Extract frontmatter from markdown file."""
    with open(file_path, 'r', encoding='utf-8') as f:
        content = f.read()

    # Extract frontmatter (between --- markers)
    match = re.search(r'^---\n(.*?)\n---', content, re.DOTALL)
    if not match:
        return {}

    frontmatter = match.group(1)
    data = {}

    # Parse YAML-like frontmatter
    for line in frontmatter.split('\n'):
        if ':' in line:
            key, value = line.split(':', 1)
            data[key.strip()] = value.strip().strip('"')

    return data


def extract_price_from_string(price_str: str) -> Tuple[int, str]:
    """Extract numeric price and currency from string like '$29' or '€39'."""
    # Remove spaces and extract number (keep a trailing .xx / ,xx fraction, e.g. resale half-euro prices)
    price_match = re.search(r'[\$€]?(\d+(?:[.,]\d{1,2})?)', price_str)
    if not price_match:
        raise ValueError(f"Could not extract price from: {price_str}")

    amount = float(price_match.group(1).replace(',', '.'))

    # Detect currency
    if '€' in price_str:
        currency = 'eur'
    else:
        currency = 'usd'

    # Convert to cents
    amount_cents = round(amount * 100)

    return amount_cents, currency


def extract_price(data: Dict[str, str]) -> Tuple[int, str]:
    """Numeric `price:` + a `currency:` field (dolibarr-products-to-jekyll shop mode, e.g. price: 24.0,
    currency: EUR) is used directly; a string price like '$29' or '€39' (the original digital-product
    sites) falls back to extract_price_from_string. Never guesses a currency the file doesn't state."""
    price_raw = data.get('price', '')
    currency_field = (data.get('currency') or '').strip().lower()
    if currency_field and re.fullmatch(r'-?\d+(?:\.\d+)?', price_raw or ''):
        return round(float(price_raw) * 100), currency_field
    return extract_price_from_string(price_raw or '$0')


def create_stripe_product(title: str, description: str, amount_cents: int, currency: str,
                          stripe_key: str, lang: str) -> Tuple[str, str]:
    """Create product in Stripe and return product_id and price_id."""
    stripe.api_key = stripe_key

    # Create product
    product = stripe.Product.create(
        name=f"{title} ({lang.upper()})",
        description=description[:500],  # Stripe limits description length
        metadata={
            'lang': lang,
            'source': 'beaconharbor-blog'
        }
    )

    # Create price
    price = stripe.Price.create(
        product=product.id,
        unit_amount=amount_cents,
        currency=currency,
    )

    print(f"✅ Created: {title} ({lang.upper()}) - {amount_cents / 100:.2f} {currency.upper()} - Price ID: {price.id}")

    return product.id, price.id


def update_product_file(file_path: Path, new_price_id: str) -> None:
    """Update stripe_price_id in product file."""
    with open(file_path, 'r', encoding='utf-8') as f:
        content = f.read()

    # Replace placeholder with real price ID
    updated_content = re.sub(
        r'stripe_price_id:\s*["\']?price_PLACEHOLDER[^"\']*["\']?',
        f'stripe_price_id: "{new_price_id}"',
        content
    )

    with open(file_path, 'w', encoding='utf-8') as f:
        f.write(updated_content)

    print(f"   Updated file: {file_path.name}")


def update_data_file(data_file: Path, sku: str, new_price_id: str) -> None:
    """Patch one product's stripe_price_id inside the checkout function's JSON catalog
    (e.g. _data/dolibarr_products.json), keyed by sku. dolibarr_products_to_jekyll.py (shop mode)
    is this file's real generator and already copies forward any real price_id on every run - this
    function exists so the Stripe sync alone (with no Dolibarr access, see reusable_stripe-sync.yml)
    can keep the catalog in step too, for a site where the Dolibarr-side regeneration hasn't run
    since the last sync. Only the matching sku's entry is touched; every other product's entry
    (including ones this sync run skipped) is left as-is. Written via a temp file + os.replace so a
    failure mid-write can never leave the checkout function's own require() reading a truncated or
    empty catalog."""
    if not data_file.exists():
        print(f"   ⚠️  --data-file {data_file} not found, skipping checkout data update for {sku}")
        return
    with open(data_file, 'r', encoding='utf-8') as f:
        catalog = json.load(f)
    products = catalog.setdefault('products', {})
    if sku not in products:
        print(f"   ⚠️  sku {sku} not present in {data_file}, skipping checkout data update")
        return
    products[sku]['stripe_price_id'] = new_price_id
    tmp_path = data_file.with_suffix(data_file.suffix + '.tmp')
    with open(tmp_path, 'w', encoding='utf-8') as f:
        json.dump({'products': dict(sorted(products.items()))}, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write('\n')
    os.replace(tmp_path, data_file)
    print(f"   Updated checkout data: {data_file.name} [{sku}]")


def sync_products(products_dir: Path, stripe_key: str, dry_run: bool = False, data_file: Path | None = None) -> Dict[str, str]:
    """Sync all products to Stripe and update files."""
    results = {}

    # Find all product markdown files
    product_files = list(products_dir.glob('**/*.md'))

    print(f"\nFound {len(product_files)} product files")
    key_mode = 'LIVE' if stripe_key.startswith('sk_live_') else 'TEST' if stripe_key.startswith('sk_test_') else 'UNKNOWN'
    print(f"Stripe API Key mode: {key_mode}")  # never print any part of the key itself - a prefix is not masked by GitHub's log redaction

    if dry_run:
        print("\n⚠️  DRY RUN MODE - No changes will be made to Stripe\n")

    for file_path in sorted(product_files):
        print(f"\n📦 Processing: {file_path.relative_to(products_dir)}")

        # Parse frontmatter
        data = parse_product_frontmatter(file_path)

        if not data:
            print(f"   ⚠️  Skipped: No frontmatter found")
            continue

        title = data.get('title', 'Untitled')
        price = data.get('price', '$0')
        lang = data.get('lang', 'en')
        sku = data.get('sku', '') or data.get('ref', '')
        stripe_price_id = data.get('stripe_price_id', '')

        # Skip if already has real Stripe ID
        if stripe_price_id and not stripe_price_id.startswith('price_PLACEHOLDER'):
            print(f"   ℹ️  Skipped: Already has Stripe ID ({stripe_price_id})")
            continue

        # Extract description from content (first paragraph after frontmatter)
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()

        # Get first heading or paragraph as description
        desc_match = re.search(r'#{1,6}\s+(.+?)(?:\n|$)', content)
        if desc_match:
            description = desc_match.group(1)
        else:
            description = title

        try:
            amount_cents, currency = extract_price(data)
        except ValueError as e:
            print(f"   ⚠️  Skipped: {e}")
            continue

        if dry_run:
            print(f"   Would create: {title} ({lang}) - {amount_cents / 100:.2f} {currency.upper()}")
            continue

        try:
            # Create in Stripe
            product_id, price_id = create_stripe_product(
                title=title,
                description=description,
                amount_cents=amount_cents,
                currency=currency,
                stripe_key=stripe_key,
                lang=lang
            )

            # Update file
            update_product_file(file_path, price_id)
            if data_file and sku:
                update_data_file(data_file, sku, price_id)

            results[str(file_path)] = price_id

        except Exception as e:
            print(f"   ❌ Error: {e}")
            continue

    return results


def main():
    parser = argparse.ArgumentParser(description='Sync Jekyll products to Stripe')
    parser.add_argument('--products-dir', required=True, help='Path to _products directory')
    parser.add_argument('--stripe-key', required=True, help='Stripe secret key (sk_test_... or sk_live_...)')
    parser.add_argument('--dry-run', action='store_true', help='Show what would be done without making changes')
    parser.add_argument('--data-file', help='Checkout function JSON catalog to patch in step with each real price_id '
                                             '(e.g. _data/dolibarr_products.json). Optional - omit for sites with no shop checkout function.')

    args = parser.parse_args()

    products_dir = Path(args.products_dir)
    data_file = Path(args.data_file) if args.data_file else None

    if not products_dir.exists():
        print(f"Error: Products directory not found: {products_dir}")
        exit(1)

    print("=" * 60)
    print("Stripe Product Sync")
    print("=" * 60)

    results = sync_products(products_dir, args.stripe_key, args.dry_run, data_file)

    print("\n" + "=" * 60)
    print(f"✅ Sync Complete: {len(results)} products synced")
    print("=" * 60)

    if results:
        print("\nUpdated files:")
        for file_path, price_id in results.items():
            print(f"  • {Path(file_path).name} → {price_id}")


if __name__ == '__main__':
    main()
