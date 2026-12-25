from uuid import uuid4

import pytest

from agent_e2e import api
from agent_e2e.app import storefront
from agent_e2e.retrieval import Library


def test_cleanup_on_failure_and_ownership(monkeypatch):
    log = []
    with storefront() as origin:
        with pytest.raises(AssertionError, match="browser"):
            with api.seed_basket(origin, 4, log.append) as url:
                path = "/api/baskets/" + url.split("=")[-1]
                assert api.request(origin, "GET", path) == 200
                with api.seed_basket(origin, 2, log.append) as other:
                    assert url != other
                assert api.request(origin, "GET", path) == 200
                raise AssertionError("browser")
        assert api.request(origin, "GET", path) == 404
        assert [e["status"] for e in log] == [201, 201, 204, 204]
        assert log[-1]["verify"] == 404
        uid = uuid4()
        monkeypatch.setattr(api, "uuid4", lambda: uid)
        key = "/api/baskets/" + uid.hex
        assert api.request(origin, "PUT", key, {"quantity": 1}) == 201
        with pytest.raises(RuntimeError, match="409"), api.seed_basket(origin, 4, log.append):
            pytest.fail("unexpected overwrite")
        assert api.request(origin, "GET", key) == 200
        assert api.request(origin, "DELETE", key) == 204


def test_demo_api_input():
    with storefront() as origin:
        for value in [0, 51, True, "2"]:
            assert (
                api.request(origin, "PUT", "/api/baskets/" + uuid4().hex, {"quantity": value})
                == 422
            )
    with pytest.raises(ValueError):
        api.request("https://example.invalid", "PUT", "/")


def test_local_knowledge(tmp_path):
    db = tmp_path / "corpus.npz"
    library = Library.build()
    library.save(db)
    saved = Library.read(db)
    for query, expected in [
        ("造数与清理", "fixtures.md"),
        ("按钮改名", "catalog.md"),
        ("discount total", "offers.md"),
    ]:
        result = saved.search(query, 1)
        assert result == library.search(query, 1)
        top = result[0]
        assert top["file"] == expected and top["line"] <= top["end"]
        assert top["bm25"] > 0 and top["cosine"] > 0
    assert saved.search("nothingmatchesxyz") == []


def test_custom_notes(tmp_path):
    with pytest.raises(ValueError):
        Library.build(tmp_path)
    path = tmp_path / "handbook.md"
    path.write_text("# Launch\nKeep badge visible.\n## Close\nDismiss modal.", encoding="utf-8")
    before = Library.build(tmp_path).search("badge")[0]
    assert before["line"] == before["end"] == 2
    path.write_text("# Launch\nNew badge description.", encoding="utf-8")
    after = Library.build(tmp_path).search("badge")[0]
    assert before["fingerprint"] != after["fingerprint"]
