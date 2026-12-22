"""Document ingestion, either immediate or queued. Source URLs are provenance only."""

import base64
import io
import mimetypes
import re
import uuid
import zipfile
from collections import Counter, defaultdict
from datetime import UTC, datetime
from html.parser import HTMLParser

from blake3 import blake3
from defusedxml.ElementTree import fromstring
from fastapi import HTTPException, Response
from pypdf import PdfReader

from common import clauses, page, visible

MAX_BYTES = 8 * 1024 * 1024
MAX_TEXT = 2_000_000
GRAPH_EDGES = {
    "knowledge_has_keyword",
    "section_match",
    "document_link",
    "document_summary",
}


class HTMLText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hidden = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden = True

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = False

    def handle_data(self, text):
        if not self.hidden:
            self.parts.append(text)


def _office(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if sum(info.file_size for info in archive.infolist()) > 4 * MAX_BYTES:
            raise HTTPException(413, "Office archive too large")
        for name in sorted(archive.namelist()):
            if re.fullmatch(
                r"word/document.xml|ppt/slides/slide\d+.xml|content.xml", name
            ):
                root = fromstring(archive.read(name))
                for elem in root.iter():
                    if elem.tag.endswith("}p"):
                        yield "".join(elem.itertext())


def _extract(raw, filename, mime):
    try:
        if raw.startswith(b"%PDF") or mime == "application/pdf":
            text = "\n".join(
                x.extract_text() or "" for x in PdfReader(io.BytesIO(raw)).pages
            )
        elif raw.startswith(b"PK"):
            text = "\n".join(_office(raw))
        else:
            text = raw.decode("utf-8-sig")
            if "\0" in text:
                raise ValueError
            if mime == "text/html" or filename.lower().endswith((".html", ".htm")):
                parser = HTMLText()
                parser.feed(text)
                parser.close()
                text = " ".join(parser.parts)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, "Invalid or unsupported document") from exc
    if not text.strip():
        raise HTTPException(422, "No extractable text")
    if len(text) > MAX_TEXT:
        raise HTTPException(413, "Extracted text too large")
    return text.strip()


def _chunks(text):
    while len(text) > 1024:
        end = max(text.rfind(mark, 600, 1024) for mark in ("\n", " ", "。", "."))
        end = end + 1 if end >= 0 else 1024
        yield text[:end]
        text = text[end - 96 :]
    yield text


def _keywords(text):
    counts = Counter()
    for word in re.findall(r"[\u3400-\u9fff]+|[^\W_]{2,64}", text.casefold()):
        if "\u3400" <= word[0] <= "\u9fff":
            counts.update(word[i : i + 2] for i in range(len(word) - 1))
        elif word not in {
            "the",
            "and",
            "to",
            "of",
            "in",
            "is",
            "are",
            "an",
            "for",
            "with",
            "on",
        }:
            counts[word] += 1
    return [k for k, _ in counts.most_common(64)]


def _remove_derived(state, doc_id):
    state["rows"] = [
        row for row in state.get("rows", []) if row.get("documentId") != doc_id
    ]


def _upload(state, p, old=None):
    docs = state["documents"]
    raw = p.get("file")
    if raw is None and isinstance(p.get("bytes_base64"), str):
        try:
            raw = base64.b64decode(p["bytes_base64"], validate=True)
        except ValueError as exc:
            raise HTTPException(400, "Invalid base64") from exc
    if not isinstance(raw, bytes) or not raw:
        raise HTTPException(400, "File required")
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, "Upload exceeds 8 MiB")
    scopes = (
        old["scopes"] if old else clauses(p.get("scopes", p.get("scope"))) or [["/"]]
    )
    labels = old["labels"] if old else p.get("labels", [])
    if not isinstance(labels, list) or any(
        not isinstance(x, str) or not re.fullmatch(r"[^_=\s][^=\s]*=.+", x)
        for x in labels
    ):
        raise HTTPException(400, "Expected key=value labels without reserved prefixes")
    if len(labels) > 64:
        raise HTTPException(409, "Too many labels")
    digest = "blake3:" + blake3(raw).hexdigest()
    if not old:
        for doc in docs.values():
            if not doc.get("forgottenAt") and (
                doc["contentHash"],
                doc["scopes"],
                doc["labels"],
            ) == (
                digest,
                scopes,
                labels,
            ):
                return _receipt(doc, True)

    now = datetime.now(UTC).isoformat()
    try:
        observed = datetime.fromisoformat(p.get("observedAt", now))
        if not observed.tzinfo:
            raise ValueError
    except (ValueError, AttributeError, TypeError) as exc:
        raise HTTPException(400, "Invalid observedAt, expected RFC 3339") from exc
    filename = p.get("filename") or (old or {}).get("filename", "document.txt")
    mime = p.get("mimeType") or p.get("mime_type")
    if not isinstance(filename, str) or (mime and not isinstance(mime, str)):
        raise HTTPException(400, "Invalid filename or MIME type")
    if not mime or mime == "application/octet-stream":
        mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    doc = {
        "id": old["id"] if old else "doc:" + uuid.uuid4().hex,
        "version": old["version"] + 1 if old else 1,
        "status": "queued",
        "contentHash": digest,
        "filename": filename,
        "title": p.get("title") or (old or {}).get("title", filename),
        "mimeType": mime,
        "source": p.get("source", filename),
        "scopes": scopes,
        "labels": labels,
        "size": len(raw),
        "createdAt": old["createdAt"] if old else now,
        "updatedAt": now,
        "observedAt": observed.astimezone(UTC).isoformat(),
        "raw": base64.b64encode(raw).decode(),
        "chunks": [],
        "keywords": [],
    }
    if not all(isinstance(doc[key], str) for key in ("title", "source")):
        raise HTTPException(400, "Invalid title or source")
    rows = [] if p.get("_queue") else process(doc)
    if old:
        _remove_derived(state, old["id"])
    state.setdefault("rows", []).extend(rows)
    docs[doc["id"]] = doc
    return _receipt(doc, False)


def process(doc):
    """Build all derived data before publishing the new revision."""
    import engine

    text = _extract(base64.b64decode(doc["raw"]), doc["filename"], doc["mimeType"])
    chunks = list(_chunks(text))
    pending = {"rows": []}
    for position, chunk in enumerate(chunks):
        if chunk.strip():
            engine.ingest(
                pending,
                {
                    "_doc": doc["id"],
                    "_source": {
                        "kind": "document",
                        "id": doc["id"],
                        "chunk": position,
                        "version": doc["version"],
                    },
                    "text": chunk,
                    "observed_at": doc["observedAt"],
                    "scopes": doc["scopes"],
                    "infer": "full",
                },
            )
    doc.update(status="ready", chunks=chunks, keywords=_keywords(text))
    return pending["rows"]


def _receipt(doc, dedup):
    return {k: doc[k] for k in ("id", "status", "contentHash", "version")} | {
        "deduplicated": dedup
    }


def _meta(doc):
    return {
        k: v
        for k, v in doc.items()
        if k not in {"raw", "chunks", "keywords", "embeddings"}
    } | {"chunkCount": len(doc["chunks"])}


def _list(key, rows, p):
    rows, info = page(rows, p)
    return {key: rows, "page": info}


def handle(state, method, path, p):
    docs = state.setdefault("documents", {})
    parts = path.strip("/").split("/")
    if method == "POST" and path == "/documents":
        return _upload(state, p)
    if method == "POST" and path == "/documents/query":
        import engine

        edges = p.get("graphEdges", [])
        mode = p.get("mode", "hybrid")
        if not isinstance(edges, list) or any(
            not isinstance(e, str) or e not in GRAPH_EDGES for e in edges
        ):
            raise HTTPException(400, "Unknown graph edge kind")
        if mode not in ("hybrid", "bm25", "vector", "hybrid_graph"):
            raise HTTPException(400, "Unknown document query mode")
        return engine.handle(
            state,
            "POST",
            "/query",
            p
            | {
                "mode": "hybrid" if mode == "hybrid_graph" else mode,
                "include": ["passages"],
                "includeDuplicates": True,
            },
        )
    allowed = {
        k: d
        for k, d in docs.items()
        if not d.get("forgottenAt") and visible(d["scopes"], p.get("lens"))
    }
    if path == "/documents" and method == "GET":
        rows = [
            _meta(d)
            for d in allowed.values()
            if not p.get("mimeType") or p["mimeType"] == d["mimeType"]
        ]
        rows.sort(key=lambda d: (d["createdAt"], d["id"]), reverse=True)
        if "pageSize" in p or "page" in p:
            try:
                size = min(500, int(p.get("pageSize", 100)))
                number = int(p.get("page", 0))
                if size < 1 or number < 0:
                    raise ValueError
            except (ValueError, TypeError) as exc:
                raise HTTPException(400, "Invalid page") from exc
            rows = rows[number * size :]
            p = p | {"limit": size}
        return _list("documents", rows, p)
    if path == "/documents/recompute-links" and method == "POST":
        for d in allowed.values():
            d["keywords"] = _keywords("\n".join(d["chunks"]))
        return {"updated": len(allowed)}
    if parts[:2] == ["documents", "keywords"]:
        linked = defaultdict(list)
        for d in allowed.values():
            for key in d["keywords"]:
                linked[key].append(d["id"])
        if method == "GET" and len(parts) == 3:
            key = parts[2].casefold()
            if key not in linked:
                raise HTTPException(404, "Keyword not found")
            return {"normalised": key} | _list(
                "documents", [_meta(allowed[i]) for i in linked[key]], p
            )
        keys = sorted(linked, key=lambda k: (-len(linked[k]), k))
        if method == "POST" and path == "/documents/keywords/search":
            query = p.get("query")
            if not isinstance(query, str) or not query.strip():
                raise HTTPException(400, "Expected a search query")
            terms = _keywords(query) + [query.casefold()]
            keys = [k for k in keys if any(t in k for t in terms)]
        elif method != "GET" or len(parts) != 2:
            raise HTTPException(404, "Unknown keyword endpoint")
        return _list(
            "keywords",
            [{"normalised": k, "documentCount": len(linked[k])} for k in keys],
            p,
        )
    if len(parts) < 2:
        raise HTTPException(405, "Method not allowed")
    key = parts[1] if parts[1].startswith("doc:") else "doc:" + parts[1]
    if key not in allowed:
        raise HTTPException(404, "Document not found")
    doc = allowed[key]
    if len(parts) == 2:
        if method == "GET":
            return _meta(doc)
        if method == "DELETE":
            _remove_derived(state, key)
            del docs[key]
            return {"deleted": True, "id": key}
        if method == "PUT":
            return _upload(state, p, doc)
    if method == "GET" and len(parts) == 3:
        if parts[2] == "raw":
            return Response(
                base64.b64decode(doc["raw"]),
                media_type="application/octet-stream",
                headers={
                    "Content-Disposition": "attachment",
                    "X-Content-Type-Options": "nosniff",
                },
            )
        if parts[2] == "chunks":
            return _list(
                "chunks",
                [
                    {
                        "id": f"{key}:{i}",
                        "documentId": key,
                        "text": chunk,
                        "index": i,
                        "scopes": doc["scopes"],
                        "labels": doc["labels"],
                        "observedAt": doc["observedAt"],
                    }
                    for i, chunk in enumerate(doc["chunks"])
                ],
                p,
            )
        if parts[2] == "keywords":
            return _list("keywords", [{"normalised": k} for k in doc["keywords"]], p)
    raise HTTPException(404, "Unknown document endpoint")
