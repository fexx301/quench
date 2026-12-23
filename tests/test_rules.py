import pytest

from quench import build, job, judge, rules, sandbox
from quench.round import evaluate_translations
from quench.tasks import make_task
from scripts import http_migration as h


@pytest.mark.parametrize("family", ["siphash", "inflate", "forth", "dn_expand", "tar_list"])
def test_families_pass_hidden_tests(family):
    task = make_task(family, 4711, staged=True)
    result = evaluate_translations(task, {1: rules.translate(task.c_src)}, "rules-test")[1]
    assert result.verdict == judge.ACCEPTED and result.survived_hidden


def test_whole_http_library_passes():
    verdict, failure = job.run_tests(h.job_c(), rules.translate(h.job_c()), job.hidden_tests(h.job_c(), h.examples(), "rules"))
    assert verdict.code == judge.ACCEPTED and failure is None


def test_output_is_identical_on_every_run():
    first = rules.translate(h.job_c())
    assert "0x" not in first and all(rules.translate(h.job_c()) == first for _ in range(3))


def same(body, inputs, extra=""):
    c = (f"#include <string.h>\n{extra}\nint32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {{"
         f"if (n < 4 || cap < 8) return -1; {body} }}")
    runs = [sandbox.Runner(w) for w in (build.compile_c(c), build.compile_rust(rules.translate(c)))]
    for data in inputs:
        a, b = (r.run(data, 64) for r in runs)
        assert not a.trapped and a.observable() == b.observable(), (data, a, b)


INPUTS = [bytes([a, b, 200, 3]) for a in (0, 1, 2, 3, 127, 128, 255) for b in (0, 1, 7, 255)]


@pytest.mark.parametrize("body,extra", [
    ("signed char c = in[0]; int s = c >> 1; unsigned u = c; out[0] = s; memcpy(out + 1, &u, 4); return 5;", ""),
    ("int r = 0; switch (in[0]) { case 0: r = 1; case 1: r += 2; break; default: r = 9; case 3: r += 4; } return r;", ""),
    ("int r = 0; for (int i = 0; i < 9; i++) { if (i == in[0]) continue; if (i == in[1]) break; r += i; } return r;", ""),
    ("int r = 1; if (in[0] > 2) goto done; { int k = in[1]; r = k + 5; if (k == 7) goto done; } r++; done: return r;", ""),
    ("struct p a[2] = {{1, {2, 3}}, {.x = in[0]}}, b = a[1]; struct p *q = &b; q->y[1] = 7; return b.x + a[1].y[1] + a[0].y[1] + q->y[1];",
     "struct p { char tag; short y[2]; int x; };"),
    ("static int calls; int x = in[0], *p = &x; *p += 3; calls++; return x + calls + T[in[1] & 3] + f(in[0] & 7);",
     "static const unsigned short T[] = {9, 500, E}; enum { Z, E = 6 }; static int f(int n) { return n ? n + f(n - 1) : 0; }"
     .replace("static const unsigned short T[] = {9, 500, E}; enum { Z, E = 6 };", "enum { Z, E = 6 }; static const unsigned short T[4] = {9, 500, E};")),
    ("const char *s = \"a\\x41\\101\\n\\\"\"; uint32_t w = 0; while (*s) out[w++] = *s++; do { out[w++] = in[0]--[&in[0]] ; } while (0); return w;"
     .replace("in[0]--[&in[0]]", "in[0]"), ""),
    ("static int t[2] __attribute__((aligned(16))) = {4, 5}; int k __attribute__((unused)) = in[0]; return g(k) + t[1];",
     "__attribute__((pure, noinline)) static int g(int a) { return a * 2; }"),
    ("uint64_t v = (uint64_t)in[0] << 40 | in[1]; v = ~v * 3 % 1000003; uint32_t i = 0; out[i++] = v; out[i++] = v >> 8; return i;", ""),
])
def test_c_semantics(body, extra):
    same(body, INPUTS, extra)


@pytest.mark.parametrize("body", ["int i = 0; again: i++; if (i < 3) goto again; return i;",
                                  "int (*f)(int) = 0; return f != 0;", "union { int a; char b; } u; u.a = 1; return u.b;"])
def test_unsupported_c_is_refused(body):
    with pytest.raises(rules.Unsupported):
        rules.translate(f"int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) {{ {body} }}")


GOOD_C = "int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) { return n + cap; }"


@pytest.mark.parametrize("failure", ["budget", "empty", "network", "gave up"])
def test_rules_answer_when_the_model_cannot(monkeypatch, failure):
    from neurons import miner
    from quench import spend
    errors = {"budget": spend.BudgetExceeded("limit"), "empty": RuntimeError("empty reply"), "network": OSError("down")}

    def model(*a, **k):
        if failure in errors:
            raise errors[failure]
    monkeypatch.setattr(miner.translate, "translate", model)
    routes = miner.translator_routes("hotkey", miner.either_translate)
    assert routes["/commit"](None, {"task_id": "a", "c_src": GOOD_C})["commit"]
    rust = routes["/reveal"](None, {"task_id": "a"})["rust"]
    assert rust == rules.translate(GOOD_C) and judge.admit_translation(rust)[0].code == judge.ACCEPTED


def test_a_miner_never_submits_rust_it_knows_is_wrong(monkeypatch):
    from neurons import miner
    from quench import translate
    wrong = "```rust\n#![no_std]\npub fn target(input: &[u8], _: &mut [u8]) -> i32 { input.len() as i32 }\n```"
    monkeypatch.setattr(translate, "_chat", lambda messages: wrong)
    assert "input.len()" in translate.translate(GOOD_C, attempts=1, fuzz_s=1, log=lambda m: None)  # the CLI still shows its last try
    assert miner.llm_translate("a", GOOD_C) is None
    assert miner.either_translate("a", GOOD_C) == rules.translate(GOOD_C)


def test_careful_checks_three_seeds(monkeypatch):
    from quench import translate
    seeds = []
    monkeypatch.setattr(translate, "_chat", lambda messages: "```rust\n" + rules.translate(GOOD_C) + "\n```")
    monkeypatch.setattr(translate.fuzz, "find_divergence", lambda *a, seed, **k: seeds.append(seed))
    for careful in (False, True):
        assert translate.translate(GOOD_C, log=lambda m: None, careful=careful)
    assert len(seeds) == 1 + 3 and len(set(seeds[1:])) == 3


def test_model_answer_is_kept_and_both_failing_is_no_answer(monkeypatch):
    from neurons import miner
    monkeypatch.setattr(miner.translate, "translate", lambda *a, **k: "// from the model")
    assert miner.either_translate("a", GOOD_C) == "// from the model"
    monkeypatch.setattr(miner.translate, "translate", lambda *a, **k: None)
    assert miner.either_translate("a", "int32_t target(void) { __asm__(\"nop\"); return 0; }") is None


def test_breakers_still_find_bugs_planted_in_rules_output():
    from quench import backdoors, harvest
    import random
    from quench.tasks import hidden_inputs
    for family in ("calc", "inflate", "tlv"):
        task = make_task(family, 41, staged=True)
        _, guard, _ = backdoors.shapes(random.Random(family))[0]
        bad = backdoors.plant(rules.translate(task.c_src), guard)
        assert harvest.find(build.compile_c(task.c_src), build.compile_rust(bad), bad, hidden_inputs(task, 64, salt="b"), budget_s=20)


def test_miner_declines_instead_of_failing():
    from neurons.miner import rules_translate, translator_routes
    routes = translator_routes("hotkey", rules_translate)
    assert routes["/commit"](None, {"task_id": "a", "c_src": "int32_t target(void) { __asm__(\"nop\"); return 0; }"}) == {"commit": None}
    good = "int32_t target(const uint8_t *in, uint32_t n, uint8_t *out, uint32_t cap) { return n + cap; }"
    assert routes["/commit"](None, {"task_id": "b", "c_src": good})["commit"]
    assert "pub fn target" in routes["/reveal"](None, {"task_id": "b"})["rust"]
