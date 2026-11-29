from __future__ import annotations

import hashlib
import json

from toolstrike.analyze import tag_and_label
from toolstrike.graph.build import build_edges
from toolstrike.graph.paths import enumerate_paths
from toolstrike.ingest.load import load_document
from toolstrike.labels.rules import apply_capability_labels

from .conftest import ROOT


def test_manifest_hashes_match_files_that_exist():
    manifest = json.loads((ROOT / "fixtures" / "MANIFEST.json").read_text(encoding="utf-8"))
    for name, meta in manifest.items():
        path = ROOT / "fixtures" / name
        if not path.is_file():
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        assert digest == meta["sha256"]


def test_mcp_demo_set_counts_and_nested_schema():
    specs = []
    for rel, expected in (
        ("fixtures/mcp_filesystem.tools_list.json", 16),
        ("fixtures/mcp_fetch.tools_list.json", 1),
        ("fixtures/mcp_git.tools_list.json", 14),
    ):
        loaded = load_document(ROOT / rel, rel)
        assert len(loaded) == expected
        specs.extend(loaded)
    assert len(specs) == 31
    by_name = {}
    for tool in specs:
        by_name.setdefault(tool.name, tool)

    fetch = by_name["fetch"]
    url = next(param for param in fetch.params if param.name == "url")
    assert url.format == "uri"
    assert url.required is True
    assert url.semantic == "url"
    assert url.path == "/properties/url"
    max_length = next(param for param in fetch.params if param.name == "max_length")
    assert max_length.required is False
    assert max_length.default is not None

    edit = by_name["edit_file"]
    old = next(param for param in edit.params if param.name == "oldText")
    assert old.path == "/properties/edits/items/properties/oldText"
    assert old.required is True
    assert old.type == "string"

    listed = by_name["list_directory_with_sizes"]
    sort_by = next(param for param in listed.params if param.name == "sortBy")
    assert sort_by.enum == ["name", "size"]
    assert sort_by.default == "name"


def test_openapi_petstore_resolves_refs_and_reaches_money_sink():
    petstore = ROOT / "fixtures" / "openapi_petstore3.json"
    specs = load_document(petstore, "fixtures/openapi_petstore3.json")
    assert len(specs) == 19
    order = next(tool for tool in specs if tool.name == "placeOrder")
    status = next(param for param in order.params if param.name == "status")
    assert status.enum == ["placed", "approved", "delivered"]
    assert status.path == "/properties/status"
    pet = next(tool for tool in specs if tool.name == "getPetById")
    pet_id = next(param for param in pet.params if param.name == "petId")
    assert pet_id.required is True
    assert pet_id.type == "integer"
    added = next(tool for tool in specs if tool.name == "addPet")
    assert any(param.path == "/properties/category/properties/name" for param in added.params)
    tagged = [apply_capability_labels(tag_and_label(tool)) for tool in specs]
    legacy = enumerate_paths(tagged, build_edges(tagged))
    money = [path for path in legacy if path.nodes[-1] == "sink:money"]
    assert money
    assert any(path.risk == "red" for path in money)
