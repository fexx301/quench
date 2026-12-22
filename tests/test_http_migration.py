import json
from zipfile import ZipFile

from quench import judge
from scripts import http_migration as h


def test_generated_job_is_current_and_candidate_is_the_crate_source():
    for path, data in h.generated():
        assert path.read_bytes() == data, path
    for name, digest in h.HASHES.items():
        assert h.sha((h.UP / name).read_bytes()) == digest
    assert len(h.examples()) > 100
    assert (h.CRATE / "src/parser.rs").read_text() in h.candidate()
    assert "unsafe" not in h.candidate()


def test_sandbox_matches_and_catches_a_wrong_translation():
    assert "400 cases match" in h.wasm_cases(400)
    from quench import build
    c = build.compile_c(h.job_c())
    wrong = h.candidate().replace("self.left << 4", "self.left << 5")
    _, wasm = judge.admit_translation(wrong)
    assert any(judge.check_witness(c, wasm, d, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT for d, cap in h.examples())


def test_zip_matches_the_crate():
    with ZipFile(h.ROOT / "dashboard/quench-http.zip") as z:
        names = set(z.namelist())
        for path, name in h.members():
            assert z.read(name) == path.read_bytes()
            names.remove(name)
        assert not names
        assert json.loads(z.read("quench-http/provenance.json"))["commit"] == h.COMMIT
