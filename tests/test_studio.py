import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node")
def test_studio_economics():
    root = Path(__file__).resolve().parents[1]
    for script in ("test_economics.cjs", "test_judges.cjs"):
        subprocess.run(["node", str(root / "scripts" / script)], check=True)


def test_static_routes_include_operators(tmp_path):
    import json
    import threading
    import urllib.request
    from neurons import dashboard as d
    root = Path(__file__).resolve().parents[1]
    srv = d._HardenedDashboardServer(("127.0.0.1", 0), d.handler(
        d.Log(tmp_path, 600, d.Roster(None, 692)), root / "dashboard" / "index.html"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{srv.server_port}"
        def fetch(path):
            with urllib.request.urlopen(base + path, timeout=10) as r:
                return r.headers["Content-Type"], r.read().decode()
        for path in ("/", "/studio", "/playground", "/operators"):
            kind, body = fetch(path)
            assert kind.startswith("text/html") and "</html>" in body
            assert path == "/operators" or 'href="/operators"' in body
        assert 'href="/judges"' in fetch("/")[1]
        assert 'href="/judges"' in fetch("/studio")[1]
        assert 'src="/judges.js"' in fetch("/judges")[1]
        assert fetch("/judges.js")[0].startswith("text/javascript")
        assert len(json.loads(fetch("/api/allocation")[1])) == 384
        for filename in ["model-trial.csv", "allocation-results.csv", "allocation.md"]:
            assert fetch("/evidence/" + filename)[1] == (root / "docs" / filename).read_text()
        assert 'href="/quench-dns.zip"' in fetch("/studio")[1]
        for path in ("/studio", "/judges"):
            assert 'href="/records/dns_batch_v5.json"' in fetch(path)[1]
            assert 'href="/records/dns_batch_v51.json"' in fetch(path)[1]
        mime, body = fetch("/records/dns_batch_v51.json")
        assert mime == "application/json" and json.loads(body)["kind"] == "v51-dns"
        assert fetch("/evidence/dns_batch_v51.md")[1] == (root / "docs/jobs/dns_batch_v51.md").read_text()
        mime, body = fetch("/records/dns_batch_v5.json")
        assert mime == "application/json" and json.loads(body)["kind"] == "v5-dns"
        for name in ("quench-dns.zip", "quench-http.zip"):
            assert f'href="/{name}"' in fetch("/studio")[1]
            with urllib.request.urlopen(base + "/" + name, timeout=10) as response:
                assert response.headers["Content-Type"] == "application/zip"
                assert response.read() == (root / "dashboard" / name).read_bytes()
        kind, body = fetch("/operators.js")
        assert kind.startswith("text/javascript") and "/api/summary" in body
        summary = json.loads(fetch("/api/summary")[1])
        assert summary["roster_live"] is False and summary["roster_updated"] is None
    finally:
        srv.shutdown()
        srv.server_close()
