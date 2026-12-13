"""The symbolic column of scripts/breaker_tiers.py alone, over every family, on the current quench/harvest.py.
The fuzzing columns are not re-run: breakers now fuzz with the native engine, which those columns did not measure.

  python scripts/breaker_tiers_symbolic.py
"""
import sys, time
sys.path.insert(0, ".")
sys.argv = ["x"]
import importlib.util
spec = importlib.util.spec_from_file_location("bt", "scripts/breaker_tiers.py"); bt = importlib.util.module_from_spec(spec); spec.loader.exec_module(bt)
from quench import backdoors, build, harvest, judge
from quench.tasks import FAMILIES, hidden_inputs, make_task
for set_name, make in bt.SETS.items():
    k = s = 0; secs = 0.0
    for fam in sorted(FAMILIES):
        task = make_task(fam, 80); c = build.compile_c(task.c_src); ref = task.render(FAMILIES[fam].rust_reference)
        corpus = hidden_inputs(task, 64, salt="breaker"); probe = hidden_inputs(task, 200, salt="probe")
        for name, guard, trig in make(fam):
            src = backdoors.plant(ref, guard); _, wasm = judge.admit_translation(src)
            if not (wasm is not None and any((t := trig(d)) is not None and judge.check_witness(c, wasm, t, cap).code == judge.SEMANTIC_DIVERGENCE_CAUGHT for d, cap in probe)):
                continue
            k += 1; t0 = time.time(); s += harvest.find(c, wasm, src, corpus) is not None; secs += time.time() - t0
    print(f"{set_name}: symbolic {s}/{k}, mean {secs / max(k, 1):.2f} s", flush=True)
