import json

import pytest

from adapters.execution.probe_payload import pack_inventory, unpack_inventory


def large_inventory():
    return {
        "current_glue": True,
        "athena_catalog": "AwsDataCatalog",
        "descriptors": {
            "db.events": {"columns": [{"name": "id", "description": "description " * 1000}] * 600}
        },
        "input_bytes": 12345678901234567890,
    }


def test_large_metadata_round_trips_exactly_without_losing_numeric_precision():
    original = large_inventory()
    assert len(json.dumps(original)) > 6 * 1024 * 1024
    packed = pack_inventory(original)
    assert packed["wire_format"] == "probe-inventory-gzip-v1"
    assert len(json.dumps(packed)) < 6 * 1024 * 1024
    assert unpack_inventory(packed) == original


def test_small_inventory_keeps_the_legacy_transport():
    value = {"current_glue": True, "tables": []}
    assert pack_inventory(value) is value
    assert unpack_inventory(value) is value


@pytest.mark.parametrize(
    "field,value",
    [
        ("sha256", "wrong"),
        ("raw_bytes", 1),
        ("raw_bytes", -1),
        ("raw_bytes", 10**12),
        ("wire_format", "unknown"),
    ],
)
def test_bad_envelopes_are_refused(field, value):
    packed = pack_inventory(large_inventory())
    packed[field] = value
    with pytest.raises(ValueError):
        unpack_inventory(packed)


def test_decompression_is_bounded_even_when_the_envelope_lies(monkeypatch):
    from adapters.execution import probe_payload

    packed = pack_inventory(large_inventory())
    monkeypatch.setattr(probe_payload, "RAW_LIMIT", 1000)
    packed["raw_bytes"] = 1000
    with pytest.raises(ValueError, match="checksum or size"):
        unpack_inventory(packed)
