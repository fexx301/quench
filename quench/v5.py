"""Off-chain encoding for experimental batch escrow. No provider or account defaults."""
from eth_abi import encode
from eth_account import Account
from eth_account.messages import encode_typed_data
from eth_utils import keccak, to_checksum_address

VOTE_ABI = "(address,uint8,bytes32,bytes32)[2]"
ZERO = bytes(32)


def tree(digests):
    """Return the ordered root and one inclusion path per function."""
    n = len(digests)
    if not 1 <= n <= 32 or any(len(d) != 32 or d == ZERO for d in digests):
        raise ValueError("expected 1–32 nonzero 32-byte digests")
    padded = list(digests) + [ZERO] * (2**(n-1).bit_length() - n)
    layer = [keccak(bytes([0, i]) + d) for i, d in enumerate(padded)]
    proofs = [[] for _ in digests]
    while len(layer) > 1:
        for i, path in enumerate(proofs):
            path.append(layer[(i >> len(path)) ^ 1])
        layer = [keccak(b"\x01" + a + b) for a, b in zip(layer[::2], layer[1::2])]
    return layer[0], proofs


def review_action(c_root, rust_root, mask, modules):
    if not 0 < mask < 2**32 or mask.bit_count() != len(modules):
        raise ValueError("one module digest per selected function")
    return keccak(encode(["string","bytes32","bytes32","uint32","bytes32[]"],
                         ["review", c_root, rust_root, mask, modules]))


def coverage_action(mask, evidence, payees, identities):
    if (not 1 <= len(payees) <= 32 or len(payees) != len(identities)
            or [int(a,16) for a in payees] != sorted(set(int(a,16) for a in payees))):
        raise ValueError("expected distinct sorted addresses and aligned identities")
    return keccak(encode(["string","uint32","bytes32","address[]","bytes32[]"],
                         ["coverage", mask, evidence, payees, identities]))


def kill_action(index, beneficiary, identity, witness, cap):
    return keccak(encode(["string","uint8","address","bytes32","bytes32","uint32"],
                         ["kill",index,beneficiary,identity,keccak(witness),cap]))


def ballot(chain_id, contract, batch, bond, action, identity, *, version="5"):
    """The validator computes the action locally before signing."""
    if version not in ("5", "5.1"):
        raise ValueError("unsupported ballot version")
    return {
        "domain": dict(name="QuenchEscrow", version=version, chainId=chain_id, verifyingContract=contract),
        "primaryType": "BatchVote",
        "types": {
            "EIP712Domain": [dict(name=k,type=t) for k,t in (
                ("name","string"),("version","string"),("chainId","uint256"),("verifyingContract","address"))],
            "BatchVote": [dict(name=k,type=t) for k,t in (
                ("batchId","uint256"),("bondIndex","uint8"),("action","bytes32"),("identity","bytes32"))],
        },
        "message": dict(batchId=batch,bondIndex=bond,action="0x"+action.hex(),identity="0x"+identity.hex())
    }


def quorum(signed):
    """Check the same decision and two distinct EVM signers. UIDs are checked on chain."""
    if len(signed) != 2:
        raise ValueError("two signatures required")
    result = []
    for address, message, signature in signed:
        if len(signature) != 65:
            raise ValueError("invalid signature length")
        signer = Account.recover_message(encode_typed_data(full_message=message), signature=signature)
        if signer != to_checksum_address(address):
            raise ValueError("unexpected voter")
        v = signature[64]
        result.append((signer,v+27 if v < 2 else v,signature[:32],signature[32:64]))
    left, right = [m for _,m,_ in signed]
    if (result[0][0] == result[1][0] or left["domain"] != right["domain"] or
            any(left["message"][k] != right["message"][k] for k in ("batchId","bondIndex","action"))):
        raise ValueError("inconsistent quorum")
    return sorted(result,key=lambda row:int(row[0],16))


def encode_call(signature, *args):
    """Encode a batch call without splitting the nested validator tuple."""
    params = signature[signature.index("(")+1:-1]
    if params.endswith(VOTE_ABI):
        types = params.removesuffix(","+VOTE_ABI).split(",") + [VOTE_ABI]
    else:
        types = params.split(",") if params else []
    return "0x"+(keccak(text=signature)[:4]+encode(types,args)).hex()


class CreditLedger:
    """Reconcile a complete ordered stream of pull-payment receipts from one escrow."""

    def __init__(self, escrow):
        self.escrow = to_checksum_address(escrow)
        self.outstanding = {}
        self.paid = {}
        self.last_position = (-1, -1)

    def apply(self, receipt):
        from eth_abi import decode

        position = (int(receipt["blockNumber"], 16), int(receipt["transactionIndex"], 16))
        if receipt["status"] != "0x1" or position <= self.last_position:
            raise ValueError("unordered or failed receipt")
        pending, paid = self.outstanding.copy(), self.paid.copy()
        for log in receipt["logs"]:
            if to_checksum_address(log["address"]) != self.escrow:
                continue
            topics = log["topics"]
            topic = topics[0]
            if topic == "0x"+keccak(text="Credit(uint256,address,uint256)").hex():
                who = topics[2]
            elif topic in ("0x"+keccak(text="Credited(address,uint256)").hex(),
                           "0x"+keccak(text="Withdrawn(address,uint256)").hex()):
                who = topics[1]
            else:
                continue
            address = to_checksum_address("0x"+who[-40:])
            amount, = decode(["uint256"],bytes.fromhex(log["data"][2:]))
            if topic == "0x"+keccak(text="Withdrawn(address,uint256)").hex():
                if amount == 0 or amount != pending.get(address,0):
                    raise ValueError("withdrawal does not match accumulated credits")
                pending.pop(address)
                paid[address] = paid.get(address,0) + amount
            else:
                pending[address] = pending.get(address,0) + amount
        self.outstanding, self.paid, self.last_position = pending, paid, position


def archived_inputs(records):
    """Recheck archived v4 data for a local v5 rehearsal, never as new live work."""
    from . import v4_replay

    if not 1 <= len(records) <= 32:
        raise ValueError("expected 1–32 jobs")
    inputs = {name: [] for name in ("c", "rust", "module", "evidence")}
    cohort = None
    for record in records:
        v4_replay.offline(record)
        if record["survivors"] != 1 or len(record["payees"]) != 2:
            raise ValueError("rehearsal requires one survivor and two coverage recipients")
        module, = [key for key, entry in record["targets"].items() if "kill" not in entry]
        uid = str(record["targets"][module]["uid"])
        terms = (record["plan"]["participants"], record["payees"])
        if cohort is not None and cohort != terms:
            raise ValueError("inconsistent participants")
        cohort = terms
        inputs["c"].append(bytes.fromhex(record["plan"]["c_sha256"]))
        inputs["rust"].append(bytes.fromhex(record["sources"][uid]))
        inputs["module"].append(bytes.fromhex(module))
        inputs["evidence"].append(bytes.fromhex(record["coverage"]))
    return inputs
