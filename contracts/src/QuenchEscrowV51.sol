// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IMetagraph, IUidLookup, IStakingV2} from "./QuenchEscrow.sol";
import {IQuenchAxons} from "./QuenchEscrowV4.sol";

/// V5.1 candidate. Settlement never depends on a staking call.
/// Version 5 stays frozen to reproduce the historical testnet bytecode.
/// One bit per function. All masks refer to the zero-based order committed by the customer.
contract QuenchEscrowV51 {
    IMetagraph private constant META = IMetagraph(address(0x802));
    IQuenchAxons private constant AXONS = IQuenchAxons(address(0x802));
    IUidLookup private constant LOOKUP = IUidLookup(address(0x806));
    IStakingV2 private constant STAKING = IStakingV2(address(0x805));
    uint256 public constant STAKE_GAS = 200_000;
    uint256 public constant RAO = 1e9;
    uint256 public immutable minStakeRao;
    uint256 public pendingStakeWei;
    uint256 public constant DISCLOSURE = 32;
    uint256 public constant REVIEW = 32;
    uint8 public constant quorum = 2;
    uint8 public constant MAX_FUNCTIONS = 32;
    uint8 public constant MAX_BONDS = 16;
    uint8 public constant MAX_PAYEES = 32;
    uint16 public immutable netuid;
    uint256 public immutable minBond;
    bytes32 public immutable stakeHotkey;

    struct Batch {
        address customer;
        uint48 deadline;
        uint8 count;
        uint8 bonds;
        uint128 fee;
        uint32 window;
        uint32 auditWindow;
        uint32 closed;
        uint32 covered;
        bytes32 cRoot;
    }

    struct Bond {
        address owner;
        uint32 reviewed;
        uint32 live;
        bool disclosed;
        bytes32 root;
    }

    struct Vote {
        address signer;
        uint8 v;
        bytes32 r;
        bytes32 s;
    }

    struct Group {
        uint32 mask;
        uint8 bond;
        address[] payees;
    }

    Batch[] public batches;
    mapping(uint256 => mapping(uint8 => Bond)) public bonds;
    mapping(uint256 => Group[]) internal groups;
    mapping(uint256 => mapping(uint16 => bytes32)) private byUid;
    mapping(uint256 => mapping(address => bytes32)) private byAddress;
    mapping(uint256 => mapping(bytes32 => uint32)) private admitted;
    mapping(address => uint256) public claimable;
    uint256 private unlocked = 1;

    bytes32 private constant DOMAIN =
        keccak256("EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)");
    bytes32 private constant VOTE =
        keccak256("BatchVote(uint256 batchId,uint8 bondIndex,bytes32 action,bytes32 identity)");
    uint256 private constant HALF_N = 0x7fffffffffffffffffffffffffffffff5d576e7357a4501ddfe92f46681b20a0;

    error Invalid();
    error Phase();
    error Ineligible();
    error BadQuorum();
    error AlreadyDone();
    error PaymentFailed();

    event Posted(
        uint256 indexed id,
        address customer,
        bytes32 cRoot,
        uint8 count,
        uint256 fee,
        uint48 deadline,
        uint32 window,
        uint32 audit
    );
    event Bonded(uint256 indexed id, uint8 index, address translator, bytes32 commitment, uint256 total);
    event Disclosed(uint256 indexed id, uint8 index, bytes32 rustRoot);
    event Quorum(uint256 indexed id, uint8 index, bytes32 action, uint16 first, uint16 second);
    event Reviewed(uint256 indexed id, uint8 index, uint32 mask, uint32 accepted, uint32 duplicates);
    event Killed(uint256 indexed id, uint8 index, uint8 functionIndex, address beneficiary, bytes witness, uint32 cap);
    event Coverage(uint256 indexed id, uint8 index, uint32 mask, bytes32 evidence, address[] payees);
    // Distinguish fee reservations from completed staking debits in downstream ledgers.
    event BatchClosed(uint256 indexed id, uint32 mask, uint32 successful, uint256 reservedWei, uint256 refund);
    event StakeFlushed(address indexed caller, uint256 reservedWei, uint256 topUpWei, uint256 debitedWei);
    error BelowStakeFloor();
    error StakeNotDebited();
    event Credit(uint256 indexed id, address indexed who, uint256 amount);
    event Withdrawn(address indexed who, uint256 amount);

    modifier locked() {
        if (unlocked != 1) revert AlreadyDone();
        unlocked = 2;
        _;
        unlocked = 1;
    }

    constructor(uint16 network, uint256 minimum, bytes32 stakeKey, uint8 votes, uint64 floorRao) {
        if (floorRao == 0 || stakeKey == bytes32(0)) revert Invalid();
        minStakeRao = floorRao;
        if (minimum == 0 || minimum > type(uint128).max || votes != quorum) revert Invalid();
        netuid = network;
        minBond = minimum;
        stakeHotkey = stakeKey;
    }

    function _bits(uint8 count) private pure returns (uint32) {
        return uint32((uint256(1) << count) - 1);
    }

    function _count(uint32 mask) private pure returns (uint256 n) {
        while (mask != 0) {
            mask &= mask - 1;
            ++n;
        }
    }

    /// Ordered leaves bind the index. Pad to the next power of two with zero digests.
    function verifyLeaf(bytes32 root, uint8 count, uint8 index, bytes32 value, bytes32[] calldata proof)
        external
        pure
        returns (bool)
    {
        if (index >= count || count > MAX_FUNCTIONS || value == 0) return false;
        bytes32 h = keccak256(abi.encodePacked(bytes1(0), index, value));
        uint256 i;
        for (; (uint256(1) << i) < count; ++i) {
            if (i >= proof.length) return false;
            h = (index >> i) & 1 == 0
                ? keccak256(abi.encodePacked(hex"01", h, proof[i]))
                : keccak256(abi.encodePacked(hex"01", proof[i], h));
        }
        return proof.length == i && h == root;
    }

    function postBatch(bytes32 cRoot, uint8 count, uint32 window, uint32 audit, uint32 ttl)
        external
        payable
        returns (uint256 id)
    {
        if (
            count == 0 || count > MAX_FUNCTIONS || cRoot == 0 || window == 0 || audit == 0 || ttl == 0 || msg.value == 0
                || msg.value % count != 0 || msg.value / count > type(uint128).max
        ) revert Invalid();
        uint48 deadline = uint48(block.number + ttl);
        id = batches.length;
        batches.push(Batch(msg.sender, deadline, count, 0, uint128(msg.value / count), window, audit, 0, 0, cRoot));
        emit Posted(id, msg.sender, cRoot, count, msg.value / count, deadline, window, audit);
    }

    function _identity(address who, uint8 role) private view returns (uint16 uid, bytes32 key) {
        IUidLookup.LookupItem[] memory items = LOOKUP.uidLookup(netuid, who, 64);
        if (who == address(0) || items.length != 1) revert Ineligible();
        uid = items[0].uid;
        bool voter = META.getValidatorStatus(netuid, uid) && META.getIsActive(netuid, uid);
        if (role == 3) {
            if (!voter) revert Ineligible();
        } else {
            IQuenchAxons.Axon memory a = AXONS.getAxon(netuid, uid);
            if (voter || a.protocol != role || a.updated == 0 || a.ip == 0 || a.port == 0) revert Ineligible();
        }
        bytes32 hotkey = AXONS.getHotkey(netuid, uid);
        if (hotkey == 0) revert Ineligible();
        key = keccak256(abi.encode(who, items[0], hotkey, role));
    }

    function _pin(uint256 id, address who, uint8 role, IUidLookup.LookupItem[] memory customer)
        private
        returns (uint16 uid, bytes32 key)
    {
        if (who == batches[id].customer) revert Ineligible();
        (uid, key) = _identity(who, role);
        for (uint256 i; i < customer.length; ++i) {
            if (customer[i].uid == uid) revert Ineligible();
        }
        bytes32 u = byUid[id][uid];
        bytes32 a = byAddress[id][who];
        if (u == 0 && a == 0) {
            byUid[id][uid] = key;
            byAddress[id][who] = key;
        } else if (role == 1 || u != key || a != key) {
            revert Ineligible();
        }
    }

    function _customer(uint256 id) private view returns (IUidLookup.LookupItem[] memory) {
        return LOOKUP.uidLookup(netuid, batches[id].customer, 64);
    }

    function bond(uint256 id, bytes32 commitment) external payable returns (uint8 idx) {
        Batch storage b = batches[id];
        if (block.number >= b.deadline) revert Phase();
        if (b.bonds >= MAX_BONDS || commitment == 0 || msg.value != minBond * b.count) revert Invalid();
        _pin(id, msg.sender, 1, _customer(id));
        idx = b.bonds++;
        bonds[id][idx] = Bond(msg.sender, 0, 0, false, commitment);
        emit Bonded(id, idx, msg.sender, commitment, msg.value);
    }

    function disclose(uint256 id, uint8 idx, bytes32 rustRoot, bytes32 nonce) external {
        uint256 deadline = batches[id].deadline;
        Bond storage t = bonds[id][idx];
        if (block.number < deadline || block.number >= deadline + DISCLOSURE) revert Phase();
        if (
            t.disclosed || rustRoot == 0 || t.owner != msg.sender
                || t.root != keccak256(abi.encode(block.chainid, address(this), id, msg.sender, rustRoot, nonce))
        ) revert Invalid();
        t.disclosed = true;
        t.root = rustRoot;
        emit Disclosed(id, idx, rustRoot);
    }

    function _digest(uint256 id, uint8 idx, bytes32 action, bytes32 identity) private view returns (bytes32) {
        bytes32 domain =
            keccak256(abi.encode(DOMAIN, keccak256("QuenchEscrow"), keccak256("5.1"), block.chainid, address(this)));
        return keccak256(abi.encodePacked(hex"1901", domain, keccak256(abi.encode(VOTE, id, idx, action, identity))));
    }

    function voterIdentity(address who) external view returns (bytes32 identity) {
        (, identity) = _identity(who, 3);
    }

    function voteDigest(uint256 id, uint8 idx, bytes32 action, address who) external view returns (bytes32) {
        (, bytes32 identity) = _identity(who, 3);
        return _digest(id, idx, action, identity);
    }

    function _approve(
        uint256 id,
        uint8 idx,
        bytes32 action,
        Vote[2] calldata votes,
        IUidLookup.LookupItem[] memory customer
    ) private {
        uint16 first;
        uint16 uid;
        if (votes[0].signer >= votes[1].signer) revert BadQuorum();
        for (uint256 i; i < 2; ++i) {
            Vote calldata v = votes[i];
            bytes32 identity;
            (uid, identity) = _pin(id, v.signer, 3, customer);
            if (i == 0) first = uid;
            if (
                (v.v != 27 && v.v != 28) || uint256(v.s) > HALF_N
                    || ecrecover(_digest(id, idx, action, identity), v.v, v.r, v.s) != v.signer
            ) revert BadQuorum();
        }
        if (first == uid) revert BadQuorum();
        emit Quorum(id, idx, action, first, uid);
    }

    /// Digests follow ascending set-bit order. Zero rejects only that function.
    function review(uint256 id, uint8 idx, uint32 mask, bytes32[] calldata modules, Vote[2] calldata votes) external {
        Batch storage b = batches[id];
        Bond storage t = bonds[id][idx];
        uint256 start = b.deadline + DISCLOSURE;
        if (block.number < start || block.number >= start + REVIEW) revert Phase();
        if (!t.disclosed || mask == 0 || mask & ~_bits(b.count) != 0 || modules.length != _count(mask)) {
            revert Invalid();
        }
        if (t.reviewed & mask != 0) revert AlreadyDone();
        _approve(id, idx, keccak256(abi.encode("review", b.cRoot, t.root, mask, modules)), votes, _customer(id));
        t.reviewed |= mask;
        (uint32 accepted, uint32 duplicates) = _classify(id, mask, modules, b.bonds > 1);
        t.live |= accepted;
        emit Reviewed(id, idx, mask, accepted, duplicates);
        _credit(id, t.owner, minBond * _count(duplicates));
        _credit(id, b.customer, minBond * _count(mask & ~(accepted | duplicates)));
    }

    function _classify(uint256 id, uint32 mask, bytes32[] calldata modules, bool dedup)
        private
        returns (uint32 accepted, uint32 duplicates)
    {
        uint256 cursor;
        for (uint32 rest = mask; rest != 0; rest &= rest - 1) {
            uint32 bit = rest & (~rest + 1);
            bytes32 module = modules[cursor++];
            if (module == 0) continue;
            // No new bonds can arrive after disclosure starts.
            if (dedup) {
                if (admitted[id][module] & bit != 0) {
                    duplicates |= bit;
                    continue;
                }
                admitted[id][module] |= bit;
            }
            accepted |= bit;
        }
    }

    function _breakEnd(Batch storage b) private view returns (uint256) {
        return b.deadline + DISCLOSURE + REVIEW + b.window;
    }

    function kill(
        uint256 id,
        uint8 idx,
        uint8 item,
        address breaker,
        bytes calldata witness,
        uint32 cap,
        Vote[2] calldata votes
    ) external {
        Batch storage b = batches[id];
        Bond storage t = bonds[id][idx];
        uint32 bit = uint32(1) << item;
        if (item >= b.count || t.live & bit == 0 || b.closed & bit != 0 || witness.length > 4096 || cap > 4096) {
            revert Invalid();
        }
        uint256 end = _breakEnd(b);
        if (block.number >= end + b.auditWindow || (breaker != address(0) && block.number >= end)) revert Phase();
        IUidLookup.LookupItem[] memory customer = _customer(id);
        bytes32 key;
        if (breaker != address(0)) (, key) = _pin(id, breaker, 2, customer);
        bytes32 action = keccak256(abi.encode("kill", item, breaker, key, keccak256(witness), cap));
        _approve(id, idx, action, votes, customer);
        t.live &= ~bit;
        emit Killed(id, idx, item, breaker, witness, cap);
        if (breaker != address(0)) {
            _credit(id, breaker, minBond);
        } else {
            (bool ok,) = payable(address(0xdead)).call{value: minBond}("");
            if (!ok) revert PaymentFailed();
        }
    }

    function attestCoverage(
        uint256 id,
        uint8 idx,
        uint32 mask,
        bytes32 evidence,
        address[] calldata payees,
        Vote[2] calldata votes
    ) external {
        Batch storage b = batches[id];
        uint256 end = _breakEnd(b);
        if (block.number < end || block.number >= end + b.auditWindow) revert Phase();
        if (
            mask == 0 || evidence == 0 || payees.length == 0 || payees.length > MAX_PAYEES
                || bonds[id][idx].live & mask != mask || b.covered & mask != 0
        ) revert Invalid();
        IUidLookup.LookupItem[] memory customer = _customer(id);
        bytes32[] memory keys = new bytes32[](payees.length);
        for (uint256 i; i < payees.length; ++i) {
            if (i > 0 && payees[i] <= payees[i - 1]) revert Invalid();
            (, keys[i]) = _pin(id, payees[i], 2, customer);
        }
        _approve(id, idx, keccak256(abi.encode("coverage", mask, evidence, payees, keys)), votes, customer);
        b.covered |= mask;
        groups[id].push(Group(mask, idx, payees));
        emit Coverage(id, idx, mask, evidence, payees);
    }

    function breakerIdentity(address who) external view returns (bytes32 identity) {
        (, identity) = _identity(who, 2);
    }

    function _credit(uint256 id, address who, uint256 amount) private {
        if (amount == 0) return;
        claimable[who] += amount;
        emit Credit(id, who, amount);
    }

    function withdraw() external locked {
        uint256 amount = claimable[msg.sender];
        if (amount == 0) revert Invalid();
        claimable[msg.sender] = 0;
        emit Withdrawn(msg.sender, amount);
        (bool ok,) = payable(msg.sender).call{value: amount}("");
        if (!ok) revert PaymentFailed();
    }

    /// Flush the complete queue to the fixed subnet destination. The caller pays gas.
    /// If activity stops below the floor, a caller may supply the exact shortfall.
    /// Failed or partial debits revert the flush including any optional top-up.
    function flushStake() external payable locked {
        uint256 reserved = pendingStakeWei;
        if (reserved == 0) revert BelowStakeFloor();
        uint256 floorWei = minStakeRao * RAO;
        uint256 shortfall = reserved < floorWei ? floorWei - reserved : 0;
        if (msg.value != shortfall) revert BelowStakeFloor();
        uint256 amount = reserved + shortfall;
        // Native staking uses u64 rao. Bound each transfer without losing excess.
        if (amount > type(uint64).max * RAO) amount = type(uint64).max * RAO;
        uint256 fromPool = amount - shortfall;
        pendingStakeWei = reserved - fromPool;
        uint256 beforeStake = address(this).balance;
        try STAKING.addStake{gas: STAKE_GAS}(stakeHotkey, amount / RAO, netuid) {}
        catch {
            revert StakeNotDebited();
        }
        if (address(this).balance + amount != beforeStake) revert StakeNotDebited();
        emit StakeFlushed(msg.sender, fromPool, shortfall, amount);
    }

    function _coverage(uint256 id, uint32 mask, uint256 pool) private returns (uint256 paid) {
        Group[] storage list = groups[id];
        for (uint256 i; i < list.length; ++i) {
            Group storage g = list[i];
            uint32 eligible = mask & g.mask & bonds[id][g.bond].live;
            if (eligible == 0) continue;
            // Round per function so splitting a close never changes a payee's share.
            // forge-lint: disable-next-line(divide-before-multiply)
            uint256 each = (pool / g.payees.length) * _count(eligible);
            for (uint256 k; k < g.payees.length; ++k) {
                _credit(id, g.payees[k], each);
            }
            paid += each * g.payees.length;
        }
    }

    /// Anyone may close any disjoint subset, including a single function.
    function close(uint256 id, uint32 mask) external locked {
        Batch storage b = batches[id];
        if (block.number < _breakEnd(b) + b.auditWindow) revert Phase();
        if (mask == 0 || mask & ~_bits(b.count) != 0 || b.closed & mask != 0) revert Invalid();
        b.closed |= mask;
        uint32 successful;
        uint8[32] memory survivors;
        for (uint8 i; i < b.bonds; ++i) {
            uint32 live = bonds[id][i].live & mask;
            successful |= live;
            if (live == 0) continue;
            for (uint8 k; k < b.count; ++k) {
                if (live & (uint32(1) << k) != 0) ++survivors[k];
            }
        }
        uint256 fee = b.fee;
        uint256 n = _count(successful);
        // Match independent v4 jobs, each rounded down to integer rao.
        // forge-lint: disable-next-line(divide-before-multiply)
        uint256 perFunction = (fee / 10 / RAO) * RAO;
        uint256 reserved = perFunction * n;
        if (reserved != 0) pendingStakeWei += reserved;
        uint256 pool = fee / 5;
        uint256 net = fee - pool - perFunction;
        uint256 paid = _coverage(id, mask, pool);
        paid += _payTranslators(id, mask, net, survivors);
        uint256 refund = fee * _count(mask) - reserved - paid;
        _credit(id, b.customer, refund);
        emit BatchClosed(id, mask, successful, reserved, refund);
    }

    function _payTranslators(uint256 id, uint32 mask, uint256 net, uint8[32] memory survivors)
        private
        returns (uint256 paid)
    {
        Batch storage b = batches[id];
        for (uint8 i; i < b.bonds; ++i) {
            Bond storage t = bonds[id][i];
            uint32 live = t.live & mask;
            uint256 share;
            for (uint8 k; k < b.count; ++k) {
                if (live & (uint32(1) << k) != 0) share += net / survivors[k];
            }
            paid += share;
            _credit(id, t.owner, share + minBond * _count(live | (mask & ~t.reviewed)));
        }
    }
}
