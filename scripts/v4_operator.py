"""Review a v4 testnet plan or serve one explicitly approved job from a private machine."""
import argparse
import fcntl
import getpass
import json
from pathlib import Path

from bittensor_core import Keypair
from eth_account import Account

from quench import v4_jobs as jobs, v4_mailbox as mailbox
from quench.v4_jobs import CHAIN, ESCROW, META, RUNTIME, require
from scripts import v4_live
from scripts.v4_signed import serve_ballots


def approval(args):
    source, examples = args.c.read_text(), args.examples.read_text()
    roster = json.loads(args.roster.read_text())
    control = args.control.read_text() if args.control else None
    plan = v4_live.prepare_plan(source, examples, roster, args.ttl, args.window,
                                args.audit, args.gas_budget_wei)
    plan["control_sha256"] = jobs.sha(control) if control else None
    voters = mailbox.voters(plan)
    require(args.uid in voters and args.caller_uid in voters, "unapproved voter or caller")
    require(int(v4_live.read("eth_chainId", []), 16) == CHAIN, "wrong chain")
    for uid in {args.uid, args.caller_uid}:
        require(int(v4_live.call(ESCROW, "validatorUid(address)", voters[uid]), 16) == uid,
                "validator association mismatch")
    raw = v4_live.call(META, "getHotkey(uint16,uint16)", plan["netuid"], args.caller_uid)
    caller = Keypair(public_key=bytes.fromhex(raw[2:])).ss58_address
    config = dict(plan=plan, runtime=RUNTIME, caller=caller)
    if args.job is not None:
        require(args.job >= 0, "invalid job")
        require(args.post and len(args.post) == 66 and args.post.startswith("0x"), "supply the confirmed --post transaction hash")
        receipt = v4_live.read("eth_getTransactionReceipt", [args.post])
        require(receipt and receipt["transactionHash"] == args.post and
                jobs.posted_id(plan, receipt) == args.job, "incorrect posting receipt")
        config.update(jid=args.job, source=source, examples=examples, control=control)
    return voters[args.uid], config


def serve(path, folder, config, account, rpc, chain_id):
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    require(folder.resolve() != path and path not in folder.resolve().parents, "keep state private")
    with (folder/"operator.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        serve_ballots(mailbox.MailboxChannel(path, config), rpc, account, folder, chain_id)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("c", type=Path)
    parser.add_argument("examples", type=Path)
    parser.add_argument("--roster", type=Path, required=True)
    parser.add_argument("--control", type=Path)
    parser.add_argument("--uid", type=int, required=True)
    parser.add_argument("--caller-uid", type=int, default=3)
    parser.add_argument("--ttl", type=int, default=24)
    parser.add_argument("--window", type=int, default=24)
    parser.add_argument("--audit", type=int, default=30)
    parser.add_argument("--gas-budget-wei", type=int, required=True)
    parser.add_argument("--directory", type=Path, help="private synchronized directory for this voter only")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-in", action="store_true", help="acknowledge the plan without a wallet")
    mode.add_argument("--confirm-voter", action="store_true",
                      help="coordinator side: wait for this voter's --check-in, without a wallet or posting")
    mode.add_argument("--job", type=int, help="locally approved, already posted testnet job ID")
    parser.add_argument("--post", help="confirmed v4 posting transaction for --job")
    parser.add_argument("--keystore", type=Path, help="operator's encrypted test EVM JSON keystore")
    parser.add_argument("--sign-testnet", action="store_true", help="allow the coordinator to relay votes")
    args = parser.parse_args()
    address, config = approval(args)
    print("Voter", args.uid, address, "approval digest", mailbox.digest([address, config]), flush=True)
    if args.job is None:
        require(not args.sign_testnet and not args.keystore, "preflight is wallet-free")
        report = jobs.preflight(config["plan"], v4_live.read)
        print("Preflight", report, flush=True)
        # Identity and association mismatches already raised. Funding gaps must not block
        # the check-in, which is how both sides agree before anyone sends test TAO.
        if not report["ready"]:
            print("Not ready yet:", "; ".join(report["issues"]), flush=True)
    if not (args.check_in or args.confirm_voter or args.sign_testnet):
        raise SystemExit(0 if args.job is not None or report["ready"] else 1)
    require(args.directory and args.directory.is_dir(), "create the private mailbox first")
    path = args.directory.resolve()
    if args.check_in:
        mailbox.check_in(path, address, config)
        print("Plan acknowledged. Check the posted job ID before starting the signer.")
        return
    if args.confirm_voter:
        mailbox.confirm_ready(path, address, config, timeout=180)
        print("Voter", args.uid, "acknowledged the same plan digest. Nothing was signed or posted.")
        return
    require(args.keystore and path not in args.keystore.resolve().parents, "use a private test keystore")
    key = Account.decrypt(json.loads(args.keystore.read_text()), getpass.getpass("Testnet keystore password: "))
    account = Account.from_key(key)
    require(account.address == address, "wrong validator wallet")
    folder = Path.home()/".quench"/"v4-votes"/str(CHAIN)/ESCROW/address/str(args.job)
    serve(path, folder, config, account, v4_live.read, CHAIN)


if __name__ == "__main__":
    main()
