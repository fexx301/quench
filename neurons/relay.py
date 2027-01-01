"""Let miners without a public address take part (quench/relay.py).

  python neurons/relay.py --port 8110

Any miner that is registered on the subnet can use it, with --relay HOST:8110. It passes on requests from validators only.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bittensor_core import Keypair  # noqa: E402

from neurons.miner import ValidatorGate  # noqa: E402
from quench import chain, relay  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--network", default="test")
    ap.add_argument("--netuid", type=int, default=692)
    a = ap.parse_args()
    miners = ValidatorGate(chain.connect(a.network), a.netuid, admits=lambda n: True)
    srv = relay.serve(a.port, Keypair.create_from_mnemonic(Keypair.generate_mnemonic()), miners, ValidatorGate(chain.connect(a.network), a.netuid))
    print(f"relay for netuid {a.netuid} on :{a.port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
