"""Protocol and semantic retrieval tests. No network or model needed."""
import json
from types import SimpleNamespace
import numpy as np
from projectmap import mcp_server as server
from projectmap.hybrid import Hybrid, LocalVectors, rank

META = {server.PROTOCOL_META: "2026-07-28", server.CAPS_META: {}}


def rpc(method, meta=META, **params):
    return server.handle({"jsonrpc":"2.0", "id":1, "method":method, "params":{"_meta":meta, **params}}, None)


def test_discovery_and_cache():
    assert rpc("server/discover")["result"]["supportedVersions"] == ["2026-07-28"]
    result = rpc("tools/list")["result"]
    assert result["cacheScope"] == "private" and result["ttlMs"] > 0
    assert result["resultType"] == "complete"
    assert rpc("initialize", {}, protocolVersion="2025-11-25")["result"]["protocolVersion"] == "2025-11-25"
    assert rpc("tools/list")["result"] == result
    assert "ttlMs" not in rpc("tools/list", {})["result"]


def test_bad_version_and_arguments():
    assert rpc("tools/list", {**META, server.PROTOCOL_META:"2099-01-01"})["error"]["code"] == -32022
    assert rpc("server/discover", {})["error"]["code"] == -32602
    assert rpc("tools/call", name="trace_flow", arguments={"query":"missing"})["error"]["code"] == -32602
    assert rpc("tools/call", name="stats", arguments=[])["error"]["code"] == -32602
    assert server.handle([], None)["error"]["code"] == -32600
    assert rpc("initialize")["error"]["code"] == -32601


def test_vectors_survive_restart_and_invalidate(tmp_path, monkeypatch):
    calls = []
    digest = ["1"]
    def fake(self, method, data=None):
        if method == "tags":
            return {"models":[{"name":"test", "digest":digest[0]}]}
        calls.extend(data["input"])
        return {"embeddings":[[3., 4.] for _ in data["input"]]}
    monkeypatch.setattr(LocalVectors, "request", fake)
    a = LocalVectors(tmp_path, "test").vectors(["a","a","b"])
    assert np.allclose(a, [[.6,.8]]*3) and calls == ["a","b"]
    LocalVectors(tmp_path, "test").vectors(["a","c"])
    assert calls == ["a","b","c"]
    digest[0] = "2"
    LocalVectors(tmp_path, "test").vectors(["a"])
    assert calls[-1] == "a"
    LocalVectors(tmp_path/"other", "test").vectors(["b"])
    assert calls == ["a","b","c","a","b"]


def test_graph_prioritizes_connected_peer():
    nodes = [{"id":str(i)} for i in range(4)]
    g = SimpleNamespace(data={"edges":[{"from":"0","to":"1","rel":"calls"}]})
    scores = rank(g,nodes,np.array([1.,.2,.2,.1]))
    assert scores[1] > scores[2]


def test_offline_fallback_and_exact_bypass(tmp_path, monkeypatch):
    node = {"kind":"symbol","id":"sym:a::hello","label":"hello"}
    g = SimpleNamespace(root=tmp_path,nodes={"node":node})
    def fail(*args):
        raise OSError("offline")
    h = Hybrid(SimpleNamespace(vectors=fail), lambda: [], set())
    monkeypatch.setattr(h, "code", lambda graph: [(node,"hello")])
    monkeypatch.setattr("projectmap.hybrid.task_context", lambda graph, args: "fallback")
    assert h.task(g,{"query":"hello"}) == "fallback"
    assert "Без BGE-M3" in h.task(g,{"query":"greetings"})
