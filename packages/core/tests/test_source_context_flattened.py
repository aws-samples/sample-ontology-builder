"""A warehouse holding a flattened document export: its lower-cased, `_`-joined columns
and array child tables bind to a dictionary's declared JSON paths; file lineage stays
case-exact."""

import io
import json

from openpyxl import Workbook

from core.source_context.bind import bind, bind_matched
from core.source_context.match import flattened
from core.source_context.model import Dataset, MaterialRef
from core.source_context.schema_sheet import read_schema
from core.sources.catalog import Column, Table
from core.sources.json_files import prepare_json
from core.sources.json_lineage import from_manifest, physical_catalogs

HEAD = ["그룹", "서비스", "컬렉션", "필드 경로", "물리 필드명", "타입", "설명", "조인키"]
REF = MaterialRef(document_id="doc", purpose="schema", analysis_version=1, sha256="digest")


def material(rows):
    book = Workbook()
    sheet = book.active
    for row in [HEAD, *rows]:
        sheet.append(row)
    data = io.BytesIO()
    book.save(data)
    return read_schema(data.getvalue(), REF)[0]


def row(collection, path, kind, description=""):
    return ["G", "Shop", collection, path, "", kind, description or path, ""]


def table(name, *columns):
    return Table(
        database="wh",
        name=name,
        columns=[Column(name=c, type=t) for c, t in (c.split(":") for c in columns)],
    )


def warehouse(*tables):
    groups = physical_catalogs(list(tables))
    datasets = [
        Dataset(
            id=root,
            source_id="source",
            root_table=root,
            tables=sorted(o.table for o in group),
            file_name=root.split(".", 1)[1],
        )
        for root, group in groups.items()
    ]
    return datasets, [o for group in groups.values() for o in group]


EXPORT = (
    table("orders", "id:string", "ordernumber:string", "meta_createdon:timestamp"),
    table("orders_lineitems", "_parent_id:string", "_index:int", "sku:string", "unitprice:double"),
    table("orders_tags", "_parent_id:string", "_index:int", "value:string"),
    table("orders_lineitems_codes", "_parent_id:string", "_index:int", "value:string"),
)


def statuses(context):
    return {b.claim.path and "/".join(b.claim.path): b.status for b in context.bindings}


def test_flattened_paths_have_the_shape_of_json_lineage():
    assert flattened(["k:meta", "k:createdOn"]) == ("k:meta_createdon",)
    assert flattened(["k:lineItems", "[]", "k:unitPrice"]) == ("k:lineitems", "[]", "k:unitprice")
    assert flattened(["k:tags", "[]"]) == ("k:tags", "[]")
    assert flattened(["k:a", "[]", "k:b", "[]"]) == ("k:a_b", "[]")


def test_a_flattened_export_binds_nested_keys_top_level_keys_and_array_children():
    datasets, origins = warehouse(*EXPORT)
    [dataset] = datasets
    assert dataset.tables == sorted(f"wh.{t.name}" for t in EXPORT)
    doc = material(
        [
            row("orders", "id", "String"),
            row("orders", "orderNumber", "String"),
            row("orders", "meta", "Object"),
            row("orders", "meta.createdOn", "Date"),
            row("orders", "lineItems", "List"),
            row("orders", "lineItems[].sku", "String"),
            row("orders", "lineItems[].unitPrice", "Number"),
            row("orders", "tags[]", "String"),
            row("orders", "lineItems[].codes[]", "String"),
            row("orders", "discount", "Number"),
        ]
    )
    context = bind("source", "catalog", [doc], datasets, origins)
    assert context.datasets[0].collection_id == doc.collections[0].id
    assert statuses(context) == {
        "k:id": "exact",
        "k:orderNumber": "exact",
        "k:meta": "structural",
        "k:meta/k:createdOn": "exact",
        "k:lineItems": "structural",
        "k:lineItems/[]/k:sku": "exact",
        "k:lineItems/[]/k:unitPrice": "exact",
        "k:tags/[]": "exact",
        "k:lineItems/[]/k:codes/[]": "exact",
        "k:discount": "unavailable",
    }
    columns = {
        "/".join(b.claim.path): (b.targets[0].table, b.targets[0].column)
        for b in context.bindings
        if b.status == "exact"
    }
    assert columns["k:meta/k:createdOn"] == ("wh.orders", "meta_createdon")
    assert columns["k:orderNumber"] == ("wh.orders", "ordernumber")
    assert columns["k:lineItems/[]/k:unitPrice"] == ("wh.orders_lineitems", "unitprice")
    assert columns["k:tags/[]"] == ("wh.orders_tags", "value")
    assert columns["k:lineItems/[]/k:codes/[]"] == ("wh.orders_lineitems_codes", "value")


def test_two_paths_flattening_to_one_column_are_ambiguous_never_exact():
    datasets, origins = warehouse(table("orders", "id:string", "meta_source:string"))
    doc = material(
        [
            row("orders", "id", "String"),
            row("orders", "meta.source", "String", "출처"),
            row("orders", "meta_source", "String", "출처"),
        ]
    )
    context = bind("source", "catalog", [doc], datasets, origins)
    assert statuses(context) == {
        "k:id": "exact",
        "k:meta/k:source": "ambiguous",
        "k:meta_source": "ambiguous",
    }


def test_one_path_meeting_two_columns_is_ambiguous():
    datasets, origins = warehouse(table("orders", "id:string", "Total:double", "total:double"))
    doc = material([row("orders", "id", "String"), row("orders", "total", "Number")])
    context = bind("source", "catalog", [doc], datasets, origins)
    assert statuses(context)["k:total"] == "ambiguous"
    assert len(context.bindings[1].targets) == 2


def test_a_file_s_json_lineage_stays_case_exact():
    value = [{"id": "a", "createdOn": 1, "meta_source": "x", "meta": {"Kind": "y"}}]
    manifest = prepare_json(
        io.BytesIO(json.dumps(value).encode()), "orders.json", "test", lambda *_: None
    )
    names = {t.key: f"db.{t.spec.table_name}" for t in manifest.tables}
    catalog = {
        names[t.key]: Table(
            database="db",
            name=t.spec.table_name,
            columns=[Column(name=c.name, type=c.type) for c in t.spec.columns],
        )
        for t in manifest.tables
    }
    origins = from_manifest(manifest, names, catalog)
    assert not any(o.flattened for o in origins)
    dataset = Dataset(
        id="upload",
        source_id="source",
        root_table=names[manifest.tables[0].key],
        tables=list(names.values()),
        file_name="orders.json",
    )
    doc = material(
        [
            row("orders", "id", "String"),
            row("orders", "createdOn", "Number"),
            row("orders", "createdon", "Number"),
            row("orders", "meta.source", "String"),
            row("orders", "meta.kind", "String"),
        ]
    )
    context = bind("source", "capture", [doc], [dataset], origins)
    assert statuses(context) == {
        "k:id": "exact",
        "k:createdOn": "exact",
        "k:createdon": "unavailable",
        "k:meta/k:source": "unavailable",
        "k:meta/k:kind": "unavailable",
    }


def test_flattened_fields_suggest_a_collection_its_name_does_not():
    datasets, origins = warehouse(
        table(
            "archive_2026",
            "ordernumber:string",
            "meta_createdon:timestamp",
            "shippingaddress_city:string",
        )
    )
    doc = material(
        [
            row("orders", "orderNumber", "String"),
            row("orders", "meta.createdOn", "Date"),
            row("orders", "shippingAddress.city", "String"),
            row("invoices", "invoiceNumber", "String"),
            row("invoices", "issuedAt", "Date"),
        ]
    )
    context, [match] = bind_matched("source", "catalog", [doc], datasets, origins)
    orders = next(c.id for c in doc.collections if c.name == "orders")
    assert match.basis == "suggested"
    assert match.candidates[0].collection == orders
    assert match.candidates[0].matched == 3
    assert context.datasets[0].suggested_collections == [orders]


def test_a_table_without_row_markers_is_its_own_root():
    datasets, _ = warehouse(
        table("orders", "id:string"), table("orders_daily", "day:string", "total:double")
    )
    assert sorted(d.root_table for d in datasets) == ["wh.orders", "wh.orders_daily"]
