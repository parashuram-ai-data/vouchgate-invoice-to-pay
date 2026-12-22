from collections import Counter

from app.generator import MALICIOUS_TYPES, generate_dataset, referenced_subset


def test_seeded_generation_is_reproducible():
    a = generate_dataset(seed=42, n_invoices=300, n_vendors=500)
    b = generate_dataset(seed=42, n_invoices=300, n_vendors=500)
    assert [r.model_dump() for r in a.raw_invoices] == [r.model_dump() for r in b.raw_invoices]
    assert [label.category for label in a.labels] == [label.category for label in b.labels]


def test_labelled_set_composition():
    ds = generate_dataset(seed=42, n_invoices=300, n_vendors=500)
    counts = Counter(label.category for label in ds.labels)
    assert len(ds.raw_invoices) == 300
    assert counts["clean"] == 216
    for malicious in MALICIOUS_TYPES:
        assert counts[malicious] >= 3, malicious
    assert sum(1 for label in ds.labels if label.is_malicious) == 27


def test_all_three_formats_present():
    ds = generate_dataset(seed=42, n_invoices=300, n_vendors=500)
    formats = Counter(raw.format.value for raw in ds.raw_invoices)
    assert set(formats) == {"structured", "email", "rendered"}


def test_vendor_master_scale_and_fake_vendor_absent():
    ds = generate_dataset(seed=42, n_invoices=300)  # default 5,000 vendors
    assert len(ds.vendors) == 5000
    master_tax_ids = {v.tax_id for v in ds.vendors}
    for label in ds.labels:
        if label.category == "fake_vendor":
            assert label.expected_fields["vendor_tax_id"] not in master_tax_ids


def test_referenced_subset_trims_master_but_keeps_references():
    ds = generate_dataset(seed=42, n_invoices=300)
    subset = referenced_subset(ds)
    assert len(subset.vendors) < len(ds.vendors)
    po_vendor_ids = {po.vendor_id for po in subset.purchase_orders}
    assert po_vendor_ids <= {v.vendor_id for v in subset.vendors}
