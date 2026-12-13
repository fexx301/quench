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

/// v2 as deployed at 0x1Fde4C1FD9Aa3b909be00620883280CeCd9277DA on the Bittensor EVM testnet (chain 945),
/// where customer jobs 0-2 ran (docs/escrow-run.md, docs/jobs/). Kept unchanged except the contract name;
/// new jobs use QuenchEscrow (v3).
/// Customer jobs for Quench: a customer pays to have C translated into safe Rust.
///
/// Translators bond. Validators (neurons with a validator permit that are active, checked live through
/// the UID-lookup and metagraph precompiles) attest that a bonded translation passed the hidden tests,
/// which opens its break window, or that a breaker's witness makes it disagree with the C. Each action
/// executes once `quorum` distinct validators have attested to it. A kill pays the breaker the bond, and
/// its witness bytes go on chain, so anyone can replay it. When the job closes, every survivor gets its
/// bond back, the fee is split evenly among survivors, and a slice of the fee is staked into the subnet.
contract QuenchEscrowV2 {
    IMetagraph constant METAGRAPH = IMetagraph(0x0000000000000000000000000000000000000802);
    IStakingV2 constant STAKING = IStakingV2(0x0000000000000000000000000000000000000805);
    IUidLookup constant UID_LOOKUP = IUidLookup(0x0000000000000000000000000000000000000806);

    uint16 public immutable netuid;
    uint256 public immutable minBond;
    bytes32 public immutable stakeHotkey;
    uint8 public immutable quorum;
    uint256 public constant BUYBACK_BPS = 1000; // 10% of the fee is staked into the subnet
    uint256 public constant MAX_BONDS = 16;

    enum State { Bonded, Accepted, Rejected, Killed, Survived, Expired }

    struct Job {
        address customer;
        bytes32 cHash;
        uint256 fee;
        uint32 window; // blocks a translation stays open to breakers after acceptance
        uint64 deadline; // last block to bond; unreviewed bonds and an unpaid fee are returned after it
        bool closed;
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
    mapping(bytes32 => mapping(uint16 => bool)) public attested;
    mapping(bytes32 => uint8) public attestations;

    event JobPosted(uint256 indexed jobId, address customer, bytes32 cHash, uint256 fee, uint32 window);
    event Bonded(uint256 indexed jobId, uint256 idx, address translator, bytes32 rustHash, uint256 amount);
    event Attested(bytes32 indexed action, uint16 validatorUid, uint8 count);
    event Accepted(uint256 indexed jobId, uint256 idx);
    event Rejected(uint256 indexed jobId, uint256 idx);
    event Killed(uint256 indexed jobId, uint256 idx, address breaker, bytes witness, uint32 cap);
    event Closed(uint256 indexed jobId, uint256 survivors, uint256 feeShare, uint256 staked);

    error NotAValidator();
    error BadState();
    error BondTooSmall();
    error WindowOpen();
    error WindowClosed();
    error TooManyBonds();

    constructor(uint16 _netuid, uint256 _minBond, bytes32 _stakeHotkey, uint8 _quorum) {
        require(_quorum >= 1, "quorum");
        netuid = _netuid;
        minBond = _minBond;
        stakeHotkey = _stakeHotkey;
        quorum = _quorum;
    }

    /// The caller must be an EVM key associated with a neuron that holds a validator permit and is active.
    function validatorUid(address who) public view returns (uint16) {
        IUidLookup.LookupItem[] memory items = UID_LOOKUP.uidLookup(netuid, who, 8);
        for (uint256 i = 0; i < items.length; i++) {
            uint16 uid = items[i].uid;
            if (METAGRAPH.getValidatorStatus(netuid, uid) && METAGRAPH.getIsActive(netuid, uid)) return uid;
        }
        revert NotAValidator();
    }

    /// Record this validator's vote for `action`; true once `quorum` distinct validators agree.
    function _attest(bytes32 action) private returns (bool) {
        uint16 uid = validatorUid(msg.sender);
        if (!attested[action][uid]) {
            attested[action][uid] = true;
            attestations[action] += 1;
            emit Attested(action, uid, attestations[action]);
        }
        return attestations[action] == quorum;
    }

    function postJob(bytes32 cHash, uint32 window, uint64 ttlBlocks) external payable returns (uint256 id) {
        id = jobs.length;
        jobs.push(Job(msg.sender, cHash, msg.value, window, uint64(block.number) + ttlBlocks, false));
        emit JobPosted(id, msg.sender, cHash, msg.value, window);
    }

    function bond(uint256 jobId, bytes32 rustHash) external payable returns (uint256 idx) {
        if (msg.value < minBond) revert BondTooSmall();
        if (jobs[jobId].closed || block.number >= jobs[jobId].deadline) revert BadState();
        if (bonds[jobId].length >= MAX_BONDS) revert TooManyBonds();
        idx = bonds[jobId].length;
        bonds[jobId].push(Bond(msg.sender, rustHash, msg.value, 0, State.Bonded));
        emit Bonded(jobId, idx, msg.sender, rustHash, msg.value);
    }

    /// The translation passed the safe-Rust gate and the hidden tests: open its break window.
    function accept(uint256 jobId, uint256 idx) external {
        Bond storage b = bonds[jobId][idx];
        if (b.state != State.Bonded) revert BadState();
        if (!_attest(keccak256(abi.encode("accept", jobId, idx)))) return;
        b.state = State.Accepted;
        b.acceptedAt = uint64(block.number);
        emit Accepted(jobId, idx);
    }

    /// The translation failed the gate or the hidden tests: its bond goes to the customer (spam costs).
    function reject(uint256 jobId, uint256 idx) external {
        Bond storage b = bonds[jobId][idx];
        if (b.state != State.Bonded) revert BadState();
        if (!_attest(keccak256(abi.encode("reject", jobId, idx)))) return;
        b.state = State.Rejected;
        emit Rejected(jobId, idx);
        _send(jobs[jobId].customer, b.amount);
    }

    /// Validators replayed `witness` and saw the Rust disagree with the C. The breaker takes the bond,
    /// and the witness is emitted so anyone can replay the kill.
    function kill(uint256 jobId, uint256 idx, address breaker, bytes calldata witness, uint32 cap) external {
        Bond storage b = bonds[jobId][idx];
        if (b.state != State.Accepted) revert BadState();
        if (block.number >= b.acceptedAt + jobs[jobId].window) revert WindowClosed();
        if (!_attest(keccak256(abi.encode("kill", jobId, idx, breaker, keccak256(witness), cap)))) return;
        b.state = State.Killed;
        emit Killed(jobId, idx, breaker, witness, cap);
        _send(breaker, b.amount);
    }

    /// Anyone may close a job once no translation is still open. Survivors get their bonds back and split
    /// the fee evenly (no race to settle first); unreviewed bonds are returned after the deadline; with no
    /// survivor the fee goes back to the customer.
    function close(uint256 jobId) external {
        Job storage j = jobs[jobId];
        if (j.closed) revert BadState();
        bool expired = block.number >= j.deadline;
        Bond[] storage bs = bonds[jobId];
        uint256 survivors;
        for (uint256 i = 0; i < bs.length; i++) {
            Bond storage b = bs[i];
            if (b.state == State.Bonded) {
                if (!expired) revert WindowOpen();
                b.state = State.Expired;
                _send(b.translator, b.amount);
            } else if (b.state == State.Accepted) {
                if (block.number < b.acceptedAt + j.window) revert WindowOpen();
                b.state = State.Survived;
                survivors++;
            }
        }
        j.closed = true;
        if (survivors == 0) {
            if (!expired) revert WindowOpen();
            emit Closed(jobId, 0, 0, 0);
            _send(j.customer, j.fee);
            return;
        }
        uint256 buyback = j.fee * BUYBACK_BPS / 10_000;
        uint256 staked = 0;
        // Stake the buyback into the subnet; amounts are in rao (1e9) on the substrate side.
        try STAKING.addStake(stakeHotkey, buyback / 1e9, netuid) {
            staked = buyback;
        } catch {}
        uint256 share = (j.fee - staked) / survivors;
        emit Closed(jobId, survivors, share, staked);
        for (uint256 i = 0; i < bs.length; i++) {
            if (bs[i].state == State.Survived) _send(bs[i].translator, bs[i].amount + share);
        }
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
