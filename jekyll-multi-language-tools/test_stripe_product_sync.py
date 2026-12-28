"""Tests for update_data_file() - the checkout-catalog patch that was missing entirely before
this fix, which is why every eagles-techs.com checkout failed even after the Stripe sync ran."""
import json
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
try:
    import stripe  # noqa: F401
except ImportError:
    # stripe_product_sync.py hard-exits on import if the stripe package is missing; stub it so
    # this file's own tests (which never call anything stripe-side) can still run in a bare CI.
    sys.modules['stripe'] = types.ModuleType('stripe')
from stripe_product_sync import update_data_file  # noqa: E402


def _write_catalog(dir_path: Path, products: dict) -> Path:
    f = dir_path / "dolibarr_products.json"
    f.write_text(json.dumps({"products": products}), encoding="utf-8")
    return f


def test_patches_only_the_matching_sku():
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        f = _write_catalog(d, {
            "MAT-0001": {"stripe_price_id": "price_PLACEHOLDER_a"},
            "MAT-0002": {"stripe_price_id": "price_PLACEHOLDER_b"},
        })
        update_data_file(f, "MAT-0001", "price_real_123")
        data = json.loads(f.read_text(encoding="utf-8"))
        assert data["products"]["MAT-0001"]["stripe_price_id"] == "price_real_123"
        assert data["products"]["MAT-0002"]["stripe_price_id"] == "price_PLACEHOLDER_b"


def test_missing_data_file_is_a_noop_not_a_crash():
    with tempfile.TemporaryDirectory() as td:
        missing = Path(td) / "does-not-exist.json"
        update_data_file(missing, "MAT-0001", "price_real_123")  # must not raise
        assert not missing.exists()


def test_sku_absent_from_catalog_is_a_noop():
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        f = _write_catalog(d, {"MAT-0001": {"stripe_price_id": "price_PLACEHOLDER_a"}})
        update_data_file(f, "MAT-9999", "price_real_999")
        data = json.loads(f.read_text(encoding="utf-8"))
        assert "MAT-9999" not in data["products"]
        assert data["products"]["MAT-0001"]["stripe_price_id"] == "price_PLACEHOLDER_a"


if __name__ == "__main__":
    test_patches_only_the_matching_sku()
    test_missing_data_file_is_a_noop_not_a_crash()
    test_sku_absent_from_catalog_is_a_noop()
    print("All tests passed.")
