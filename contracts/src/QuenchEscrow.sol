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
/// Hardened v3:
/// - Pull-over-push withdrawals (`claimable` + `withdraw`) eliminate push-payment fund-locking DoS.
/// - Reentrancy guard + checks-effects-interactions prevent cross-job drain in `close`.
/// - On-chain witness claims (`submitWitness` + `attestKill`) prevent quorum vote splits when
///   multiple breakers find valid witnesses in the same round. A claim names its sender as the
///   breaker; validators attest only the claim whose breaker won the off-chain commit-reveal.
/// - Dedicated post-window `auditWindow` + `auditKill` lets validators execute pre-payout audits
///   without racing the break window; an audit kill burns the translator's bond, so it pays nobody
///   (neither a breaker nor the customer gains from it).
/// - `activeBonds` tracks live slots so rejected junk bonds cannot permanently exhaust `MAX_BONDS`.
/// - Exact rao accounting + dust refund leaves zero wei stranded in escrow.
contract QuenchEscrow {
    IMetagraph constant METAGRAPH = IMetagraph(0x0000000000000000000000000000000000000802);
    IStakingV2 constant STAKING = IStakingV2(0x0000000000000000000000000000000000000805);
    IUidLookup constant UID_LOOKUP = IUidLookup(0x0000000000000000000000000000000000000806);

    uint16 public immutable netuid;
    uint256 public immutable minBond;
    bytes32 public immutable stakeHotkey;
    uint8 public immutable quorum;
    uint256 public constant BUYBACK_BPS = 1000; // 10% of the fee is staked into the subnet
    uint256 public constant MAX_BONDS = 16; // max simultaneously active (non-rejected/non-killed) bonds per job
    uint256 public constant MAX_TOTAL_BONDS = 64; // hard gas bound for close() loop
    uint256 public constant MAX_WITNESS_BYTES = 4096;
    uint32 public constant MAX_CAP = 4096;
    address public constant BURN = 0x000000000000000000000000000000000000dEaD;

    enum State { Bonded, Accepted, Rejected, Killed, Survived, Expired }

    struct Job {
        address customer;
        bytes32 cHash;
        uint256 fee;
        uint32 window; // blocks a translation stays open to breakers after acceptance
        uint32 auditWindow; // blocks after `window` during which validators may execute `auditKill`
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

    struct WitnessClaim {
        address breaker;
        bytes32 witnessHash;
        uint32 cap;
    }

    uint256 private _locked = 1;

    Job[] public jobs;
    mapping(uint256 => Bond[]) public bonds;
    mapping(uint256 => uint256) public activeBonds;
    mapping(uint256 => mapping(uint256 => WitnessClaim[])) public claims;
    mapping(bytes32 => mapping(uint16 => bool)) public attested;
    mapping(bytes32 => uint8) public attestations;
    mapping(address => uint256) public claimable;

    event JobPosted(uint256 indexed jobId, address customer, bytes32 cHash, uint256 fee, uint32 window, uint32 auditWindow);
    event Bonded(uint256 indexed jobId, uint256 idx, address translator, bytes32 rustHash, uint256 amount);
    event Attested(bytes32 indexed action, uint16 validatorUid, uint8 count);
    event Accepted(uint256 indexed jobId, uint256 idx);
    event Rejected(uint256 indexed jobId, uint256 idx);
    event WitnessSubmitted(uint256 indexed jobId, uint256 indexed idx, uint256 claimId, address breaker, bytes witness, uint32 cap);
    event Killed(uint256 indexed jobId, uint256 idx, address breaker, bytes witness, uint32 cap);
    event AuditKilled(uint256 indexed jobId, uint256 idx, bytes witness, uint32 cap, uint256 burned);
    event Closed(uint256 indexed jobId, uint256 survivors, uint256 feeShare, uint256 staked);
    event Credited(address indexed to, uint256 amount);
    event Withdrawn(address indexed to, uint256 amount);

    error NotAValidator();
    error BadState();
    error BondTooSmall();
    error WindowOpen();
    error WindowClosed();
    error TooManyBonds();
    error InvalidParams();
    error Reentrant();
    error NothingToWithdraw();

    modifier nonReentrant() {
        if (_locked != 1) revert Reentrant();
        _locked = 2;
        _;
        _locked = 1;
    }

    constructor(uint16 _netuid, uint256 _minBond, bytes32 _stakeHotkey, uint8 _quorum) {
        if (_quorum < 1 || _minBond == 0) revert InvalidParams();
        netuid = _netuid;
        minBond = _minBond;
        stakeHotkey = _stakeHotkey;
        quorum = _quorum;
    }

    /// The caller must be an EVM key associated with a neuron that holds a validator permit and is active.
    function validatorUid(address who) public view returns (uint16) {
        IUidLookup.LookupItem[] memory items = UID_LOOKUP.uidLookup(netuid, who, 64);
        for (uint256 i = 0; i < items.length; i++) {
            uint16 uid = items[i].uid;
            if (METAGRAPH.getValidatorStatus(netuid, uid) && METAGRAPH.getIsActive(netuid, uid)) return uid;
        }
        revert NotAValidator();
    }

    /// Record this validator's vote for `action`; true once `quorum` distinct validators agree.
    function _attest(uint256, bytes32 action) internal virtual returns (bool) {
        uint16 uid = validatorUid(msg.sender);
        if (!attested[action][uid]) {
            attested[action][uid] = true;
            attestations[action] += 1;
            emit Attested(action, uid, attestations[action]);
        }
        return attestations[action] >= quorum;
    }

    function _credit(address to, uint256 amount) internal {
        if (amount == 0) return;
        claimable[to] += amount;
        emit Credited(to, amount);
    }

    /// Pull-payment withdrawal: safe against reverting recipients and reentrancy.
    function withdraw() external nonReentrant {
        uint256 amt = claimable[msg.sender];
        if (amt == 0) revert NothingToWithdraw();
        claimable[msg.sender] = 0;
        emit Withdrawn(msg.sender, amt);
        (bool ok,) = payable(msg.sender).call{value: amt}("");
        require(ok, "transfer failed");
    }

    /// Backwards-compatible 3-arg postJob with zero extra audit window (matches v2 tests).
    function postJob(bytes32 cHash, uint32 window, uint64 ttlBlocks) external payable returns (uint256 id) {
        return _postJob(cHash, window, 0, ttlBlocks);
    }

    /// Post a customer job with an explicit post-break `auditWindow` for pre-payout audits.
    function postJobWithAudit(bytes32 cHash, uint32 window, uint32 auditWindow, uint64 ttlBlocks)
        external
        payable
        returns (uint256 id)
    {
        return _postJob(cHash, window, auditWindow, ttlBlocks);
    }

    function _postJob(bytes32 cHash, uint32 window, uint32 auditWindow, uint64 ttlBlocks) internal virtual returns (uint256 id) {
        if (cHash == bytes32(0) || window == 0 || ttlBlocks == 0) revert InvalidParams();
        id = jobs.length;
        jobs.push(Job(msg.sender, cHash, msg.value, window, auditWindow, uint64(block.number) + ttlBlocks, false));
        emit JobPosted(id, msg.sender, cHash, msg.value, window, auditWindow);
    }

    function bond(uint256 jobId, bytes32 rustHash) public payable virtual returns (uint256 idx) {
        if (rustHash == bytes32(0)) revert InvalidParams();
        if (msg.value < minBond) revert BondTooSmall();
        if (jobs[jobId].closed || block.number >= jobs[jobId].deadline) revert BadState();
        if (activeBonds[jobId] >= MAX_BONDS || bonds[jobId].length >= MAX_TOTAL_BONDS) revert TooManyBonds();
        idx = bonds[jobId].length;
        bonds[jobId].push(Bond(msg.sender, rustHash, msg.value, 0, State.Bonded));
        activeBonds[jobId] += 1;
        emit Bonded(jobId, idx, msg.sender, rustHash, msg.value);
    }

    /// The translation passed the safe-Rust gate and the hidden tests: open its break window.
    function accept(uint256 jobId, uint256 idx) external virtual {
        Bond storage b = bonds[jobId][idx];
        if (b.state != State.Bonded) revert BadState();
        if (!_attest(jobId, keccak256(abi.encode("accept", jobId, idx)))) return;
        b.state = State.Accepted;
        b.acceptedAt = uint64(block.number);
        emit Accepted(jobId, idx);
    }

    /// The translation failed the gate or the hidden tests: its bond goes to the customer (spam costs),
    /// and its active slot is freed so junk cannot block honest translators.
    function reject(uint256 jobId, uint256 idx) public virtual {
        Bond storage b = bonds[jobId][idx];
        if (b.state != State.Bonded) revert BadState();
        if (!_attest(jobId, keccak256(abi.encode("reject", jobId, idx)))) return;
        b.state = State.Rejected;
        activeBonds[jobId] -= 1;
        emit Rejected(jobId, idx);
        _credit(jobs[jobId].customer, b.amount);
    }

    function _checkBreaker(uint256, address) internal view virtual {}
    function _closeAfter(Job storage j) internal view virtual returns (uint256) { return j.deadline; }

    /// Register a candidate witness on chain, with the sender as its breaker, so all validators can replay
    /// and attest the same `claimId` without splitting quorum votes across competing breakers. Nothing
    /// iterates over claims, so their number is unbounded (each costs its sender gas): junk claims can't
    /// crowd out a real one.
    function submitWitness(uint256 jobId, uint256 idx, bytes calldata witness, uint32 cap)
        public
        returns (uint256 claimId)
    {
        if (witness.length > MAX_WITNESS_BYTES || cap > MAX_CAP) revert InvalidParams();
        Bond storage b = bonds[jobId][idx];
        if (b.state != State.Accepted) revert BadState();
        if (block.number >= b.acceptedAt + jobs[jobId].window) revert WindowClosed();
        _checkBreaker(jobId, msg.sender);
        WitnessClaim[] storage list = claims[jobId][idx];
        claimId = list.length;
        list.push(WitnessClaim(msg.sender, keccak256(witness), cap));
        emit WitnessSubmitted(jobId, idx, claimId, msg.sender, witness, cap);
    }

    /// Attest to an on-chain witness claim by `claimId` (prevents multi-validator vote splits).
    function attestKill(uint256 jobId, uint256 idx, uint256 claimId, bytes calldata witness) external {
        Bond storage b = bonds[jobId][idx];
        if (b.state != State.Accepted) revert BadState();
        if (block.number >= b.acceptedAt + jobs[jobId].window) revert WindowClosed();
        WitnessClaim storage c = claims[jobId][idx][claimId];
        _checkBreaker(jobId, c.breaker);
        if (keccak256(witness) != c.witnessHash) revert InvalidParams();
        if (!_attest(jobId, keccak256(abi.encode("killClaim", jobId, idx, claimId)))) return;
        b.state = State.Killed;
        activeBonds[jobId] -= 1;
        emit Killed(jobId, idx, c.breaker, witness, c.cap);
        _credit(c.breaker, b.amount);
    }

    /// Direct 1-tx kill attestation (compatible with v2 callers).
    function kill(uint256 jobId, uint256 idx, address breaker, bytes calldata witness, uint32 cap) external {
        _checkBreaker(jobId, breaker);
        if (breaker == address(0) || witness.length > MAX_WITNESS_BYTES || cap > MAX_CAP) revert InvalidParams();
        Bond storage b = bonds[jobId][idx];
        if (b.state != State.Accepted) revert BadState();
        if (block.number >= b.acceptedAt + jobs[jobId].window) revert WindowClosed();
        if (!_attest(jobId, keccak256(abi.encode("kill", jobId, idx, breaker, keccak256(witness), cap)))) return;
        b.state = State.Killed;
        activeBonds[jobId] -= 1;
        emit Killed(jobId, idx, breaker, witness, cap);
        _credit(breaker, b.amount);
    }

    /// Pre-payout validator audit kill: allowed through `window + auditWindow`. The bond is burned: paying
    /// a breaker would reward a self-kill coalition, and paying the customer would reward a customer who
    /// also runs a validator for killing translations it has already seen.
    function auditKill(uint256 jobId, uint256 idx, bytes calldata witness, uint32 cap) external {
        if (witness.length > MAX_WITNESS_BYTES || cap > MAX_CAP) revert InvalidParams();
        Bond storage b = bonds[jobId][idx];
        if (b.state != State.Accepted) revert BadState();
        Job storage j = jobs[jobId];
        if (block.number >= b.acceptedAt + j.window + j.auditWindow) revert WindowClosed();
        if (!_attest(jobId, keccak256(abi.encode("auditKill", jobId, idx, keccak256(witness), cap)))) return;
        b.state = State.Killed;
        activeBonds[jobId] -= 1;
        emit AuditKilled(jobId, idx, witness, cap, b.amount);
        (bool ok,) = payable(BURN).call{value: b.amount}("");  // BURN has no code, so this can't revert
        require(ok, "burn failed");
    }

    // V3 keeps its original fee split. Derived test contracts can reserve part for breakers.
    function _reserve(uint256, uint256) internal virtual returns (uint256) {
        return 0;
    }

    /// Anyone may close a job once no translation is still open (including its audit window).
    /// All state transitions occur before any external call, and payouts are pull-based (`withdraw()`).
    function close(uint256 jobId) external nonReentrant {
        Job storage j = jobs[jobId];
        if (j.closed) revert BadState();
        bool expired = block.number >= _closeAfter(j);
        Bond[] storage bs = bonds[jobId];
        uint256 survivors;
        for (uint256 i = 0; i < bs.length; i++) {
            Bond storage b = bs[i];
            if (b.state == State.Bonded) {
                if (!expired) revert WindowOpen();
                b.state = State.Expired;
                activeBonds[jobId] -= 1;
                _credit(b.translator, b.amount);
            } else if (b.state == State.Accepted) {
                if (block.number < b.acceptedAt + j.window + j.auditWindow) revert WindowOpen();
                b.state = State.Survived;
                survivors++;
            }
        }
        if (survivors == 0 && !expired) revert WindowOpen();
        j.closed = true;
        if (survivors == 0) {
            emit Closed(jobId, 0, 0, 0);
            _credit(j.customer, j.fee);
            return;
        }
        uint256 buyback = j.fee * BUYBACK_BPS / 10_000;
        uint256 rao = buyback / 1e9;
        uint256 staked = _stake(rao);
        uint256 distributable = j.fee - staked - _reserve(jobId, j.fee);
        uint256 share = distributable / survivors;
        uint256 dust = distributable - share * survivors;
        emit Closed(jobId, survivors, share, staked);
        for (uint256 i = 0; i < bs.length; i++) {
            if (bs[i].state == State.Survived) _credit(bs[i].translator, bs[i].amount + share);
        }
        if (dust > 0) _credit(j.customer, dust);
    }

    function _stake(uint256 rao) internal virtual returns (uint256 staked) {
        // Stake the buyback into the subnet; amounts are in rao (1e9 wei) on the substrate side.
        if (rao > 0) {
            try STAKING.addStake(stakeHotkey, rao, netuid) {
                staked = rao * 1e9;
            } catch {}
        }
    }

    function jobCount() external view returns (uint256) {
        return jobs.length;
    }

    function bondCount(uint256 jobId) external view returns (uint256) {
        return bonds[jobId].length;
    }

    function claimCount(uint256 jobId, uint256 idx) external view returns (uint256) {
        return claims[jobId][idx].length;
    }
}
