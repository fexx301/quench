// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// Bittensor EVM precompiles (verified on testnet chain 945 against NetUID 692).
interface IMetagraph {
    function getValidatorStatus(uint16 netuid, uint16 uid) external view returns (bool);
    function getIsActive(uint16 netuid, uint16 uid) external view returns (bool);
}

interface IUidLookup {
    struct LookupItem {
        uint16 uid;
        uint64 block_associated;
    }

    function uidLookup(uint16 netuid, address evm_address, uint16 limit) external view returns (LookupItem[] memory);
}

interface IStakingV2 {
    function addStake(bytes32 hotkey, uint256 amount, uint256 netuid) external payable;
}

/// Customer jobs for Quench: a customer pays to have C translated into safe Rust.
///
/// Translators bond. A validator (a permitted, active neuron on the subnet, checked live through the
/// metagraph and UID-lookup precompiles) accepts a bonded translation once it passes the hidden tests,
/// which opens a break window. A validator-attested kill inside the window pays the breaker the
/// translator's bond. A translation that outlives the window can be settled by anyone: the translator
/// gets its bond back, the first survivor gets the fee, and a slice of the fee is staked into the
/// subnet. Witnesses are checked off chain by WebAssembly replay, so the chain stores their hashes.
contract QuenchEscrow {
    IMetagraph constant METAGRAPH = IMetagraph(0x0000000000000000000000000000000000000802);
    IStakingV2 constant STAKING = IStakingV2(0x0000000000000000000000000000000000000805);
    IUidLookup constant UID_LOOKUP = IUidLookup(0x0000000000000000000000000000000000000806);

    uint16 public immutable netuid;
    uint256 public immutable minBond;
    bytes32 public immutable stakeHotkey;
    uint256 public constant BUYBACK_BPS = 1000; // 10% of the fee is staked into the subnet

    enum State { Bonded, Accepted, Rejected, Killed, Survived }

    struct Job {
        address customer;
        bytes32 cHash;
        uint256 fee;
        uint32 window; // blocks a translation stays open to breakers after acceptance
        uint64 deadline; // after this block an unpaid fee can be refunded
        bool paid;
    }

    struct Bond {
        address translator;
        bytes32 rustHash;
        uint256 amount;
        uint64 acceptedAt;
        State state;
    }

    Job[] public jobs;
    mapping(uint256 => Bond[]) public bonds;

    event JobPosted(uint256 indexed jobId, address customer, bytes32 cHash, uint256 fee, uint32 window);
    event Bonded(uint256 indexed jobId, uint256 idx, address translator, bytes32 rustHash, uint256 amount);
    event Accepted(uint256 indexed jobId, uint256 idx, uint16 validatorUid);
    event Rejected(uint256 indexed jobId, uint256 idx, uint16 validatorUid);
    event Killed(uint256 indexed jobId, uint256 idx, address breaker, bytes32 witnessHash, uint16 validatorUid);
    event Survived(uint256 indexed jobId, uint256 idx, address translator, uint256 paid, uint256 staked);
    event Refunded(uint256 indexed jobId, uint256 amount);

    error InsufficientValidatorConsensus();
    error BadState();
    error BondTooSmall();
    error WindowOpen();
    error WindowClosed();

    constructor(uint16 _netuid, uint256 _minBond, bytes32 _stakeHotkey) {
        netuid = _netuid;
        minBond = _minBond;
        stakeHotkey = _stakeHotkey;
    }

    /// The caller must be an EVM key associated with a neuron that holds a validator permit and is active.
    function validatorUid(address who) public view returns (uint16) {
        IUidLookup.LookupItem[] memory items = UID_LOOKUP.uidLookup(netuid, who, 8);
        for (uint256 i = 0; i < items.length; i++) {
            uint16 uid = items[i].uid;
            if (METAGRAPH.getValidatorStatus(netuid, uid) && METAGRAPH.getIsActive(netuid, uid)) return uid;
        }
        revert InsufficientValidatorConsensus();
    }

    function postJob(bytes32 cHash, uint32 window, uint64 ttlBlocks) external payable returns (uint256 id) {
        id = jobs.length;
        jobs.push(Job(msg.sender, cHash, msg.value, window, uint64(block.number) + ttlBlocks, false));
        emit JobPosted(id, msg.sender, cHash, msg.value, window);
    }

    function bond(uint256 jobId, bytes32 rustHash) external payable returns (uint256 idx) {
        if (msg.value < minBond) revert BondTooSmall();
        if (jobs[jobId].paid || block.number >= jobs[jobId].deadline) revert BadState();
        idx = bonds[jobId].length;
        bonds[jobId].push(Bond(msg.sender, rustHash, msg.value, 0, State.Bonded));
        emit Bonded(jobId, idx, msg.sender, rustHash, msg.value);
    }

    /// The translation passed the hidden tests: open its break window.
    function accept(uint256 jobId, uint256 idx) external {
        uint16 uid = validatorUid(msg.sender);
        Bond storage b = bonds[jobId][idx];
        if (b.state != State.Bonded) revert BadState();
        b.state = State.Accepted;
        b.acceptedAt = uint64(block.number);
        emit Accepted(jobId, idx, uid);
    }

    /// The translation failed the gate or the hidden tests: its bond goes to the customer (spam costs).
    function reject(uint256 jobId, uint256 idx) external {
        uint16 uid = validatorUid(msg.sender);
        Bond storage b = bonds[jobId][idx];
        if (b.state != State.Bonded) revert BadState();
        b.state = State.Rejected;
        emit Rejected(jobId, idx, uid);
        _send(jobs[jobId].customer, b.amount);
    }

    /// A validator replayed the witness and saw the Rust disagree with the C: the breaker takes the bond.
    function kill(uint256 jobId, uint256 idx, address breaker, bytes32 witnessHash) external {
        uint16 uid = validatorUid(msg.sender);
        Bond storage b = bonds[jobId][idx];
        if (b.state != State.Accepted) revert BadState();
        if (block.number >= b.acceptedAt + jobs[jobId].window) revert WindowClosed();
        b.state = State.Killed;
        emit Killed(jobId, idx, breaker, witnessHash, uid);
        _send(breaker, b.amount);
    }

    /// Anyone may settle a translation that outlived its window.
    function survive(uint256 jobId, uint256 idx) external {
        Job storage j = jobs[jobId];
        Bond storage b = bonds[jobId][idx];
        if (b.state != State.Accepted) revert BadState();
        if (block.number < b.acceptedAt + j.window) revert WindowOpen();
        b.state = State.Survived;
        uint256 pay = b.amount;
        uint256 staked = 0;
        if (!j.paid) {
            j.paid = true;
            uint256 buyback = j.fee * BUYBACK_BPS / 10_000;
            // Stake the buyback into the subnet; amounts are in rao (1e9) on the substrate side.
            try STAKING.addStake(stakeHotkey, buyback / 1e9, netuid) {
                staked = buyback;
            } catch {}
            pay += j.fee - staked;
        }
        emit Survived(jobId, idx, b.translator, pay, staked);
        _send(b.translator, pay);
    }

    function refund(uint256 jobId) external {
        Job storage j = jobs[jobId];
        if (j.paid || block.number < j.deadline) revert BadState();
        j.paid = true;
        emit Refunded(jobId, j.fee);
        _send(j.customer, j.fee);
    }

    function jobCount() external view returns (uint256) {
        return jobs.length;
    }

    function bondCount(uint256 jobId) external view returns (uint256) {
        return bonds[jobId].length;
    }

    function _send(address to, uint256 amount) private {
        (bool ok,) = payable(to).call{value: amount}("");
        require(ok, "transfer failed");
    }
}
