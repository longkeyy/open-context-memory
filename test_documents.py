import base64

import pytest
from fastapi import HTTPException

from documents import handle


def test_document_lifecycle():
    s = {}
    first = {
        "file": b"<html><body>blueprint</body><script>secret</script></html>",
        "filename": "test.html",
        "labels": ["team=eng"],
        "scopes": [["eng"]],
    }
    result = handle(s, "POST", "/documents", first)
    assert handle(s, "POST", "/documents", first)["deduplicated"]
    path = "/documents/" + result["id"]
    assert handle(s, "GET", path + "/raw", {}).body == first["file"]
    assert handle(s, "GET", path + "/chunks", {})["chunks"][0]["text"] == "blueprint"
    assert "raw" not in handle(s, "GET", path, {})
    assert (
        handle(s, "GET", "/documents/keywords/blueprint", {})["documents"][0]["id"]
        == result["id"]
    )
    with pytest.raises(HTTPException) as denied:
        handle(s, "GET", path, {"lens": [["sales"]]})
    assert denied.value.status_code == 404
    update = {
        "bytes_base64": base64.b64encode(b"replacement").decode(),
        "labels": [],
        "scopes": [["sales"]],
    }
    assert handle(s, "PUT", path, update)["version"] == 2
    meta = handle(s, "GET", path, {})
    assert meta["labels"] == first["labels"] and meta["scopes"] == first["scopes"]
    assert handle(s, "POST", "/documents/query", {"query": "replacement"})["hits"]
    handle(s, "DELETE", path, {})
    assert not handle(s, "GET", "/documents", {})["documents"]
    assert not handle(s, "POST", "/documents/query", {"query": "replacement"})["hits"]


@pytest.mark.parametrize(
    "params,code",
    [
        ({"bytes_base64": "!"}, 400),
        ({"file": b"text", "labels": ["_private=a"]}, 400),
        ({"file": b"text", "observedAt": "not-a-date"}, 400),
        ({"file": b"\x00\xfe"}, 422),
    ],
)
def test_reject_invalid_uploads(params, code):
    s = {}
    with pytest.raises(HTTPException) as error:
        handle(s, "POST", "/documents", params)
    assert error.value.status_code == code
    assert not s.get("documents")


def test_docx_chunks_and_failed_replacement():
    import io
    import zipfile

    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="urn:test"><w:p><w:r><w:t>'
            + "财务记录。" * 300
            + "</w:t></w:r></w:p></w:document>",
        )
    s = {}
    created = handle(
        s, "POST", "/documents", {"file": raw.getvalue(), "filename": "report.docx"}
    )
    path = "/documents/" + created["id"]
    with pytest.raises(HTTPException):
        handle(s, "PUT", path, {"file": b"\xff"})
    chunk_page = handle(s, "GET", path + "/chunks", {"limit": 1})
    assert chunk_page["page"]["hasMore"]
    assert "财务记录" in chunk_page["chunks"][0]["text"]
    assert handle(s, "GET", path + "/raw", {}).body == raw.getvalue()
    handle(s, "DELETE", path, {})
    assert not s["documents"] and not s["rows"]


def test_queue_survives_reopen_and_supersession(tmp_path, monkeypatch):
    import auth
    import documents
    import jobs
    import store

    monkeypatch.setenv("MEMORY_DB", str(tmp_path / "test.db"))
    for var in ("SURREALDB_URL", "MEMORY_MODEL", "MEMORY_EMBED_MODEL"):
        monkeypatch.delenv(var, raising=False)
    key = ("alice", "dev")
    auth.create(*key, "cli")
    with store.partition(*key) as s:
        receipt = handle(
            s, "POST", "/documents", {"file": b"Alice is CTO", "_queue": True}
        )
        path = "/documents/" + receipt["id"]
        assert receipt["status"] == "queued"
        assert not handle(s, "POST", "/documents/query", {"query": "Alice"})["hits"]

    original = documents.process

    def replace_while_running(doc):
        with store.partition(*key) as s:
            handle(s, "PUT", path, {"file": b"Bob is CFO", "_queue": True})
        return original(doc)

    with monkeypatch.context() as patch:
        patch.setattr(documents, "process", replace_while_running)
        jobs.scan()
    with store.partition(*key) as s:
        assert handle(s, "GET", path, {})["status"] == "queued"
        assert not s["rows"]
    jobs.scan()
    with store.partition(*key) as s:
        assert handle(s, "GET", path, {})["status"] == "ready"
        assert handle(s, "POST", "/documents/query", {"query": "Bob"})["hits"]
        assert not any("Alice" in r["text"] for r in s["rows"])
        handle(s, "PUT", path, {"file": b"\x00\xff", "_queue": True})
    jobs.scan()
    with store.partition(*key) as s:
        assert handle(s, "GET", path, {})["status"] == "failed"
        assert not s["rows"]
