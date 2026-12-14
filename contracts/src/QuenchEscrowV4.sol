// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {QuenchEscrow, IUidLookup} from "./QuenchEscrow.sol";

/// Experimental. Validators verify canary evidence off chain and attest an identical
/// sorted list of participating breakers. A kill still transfers the full bond.
contract QuenchEscrowV4 is QuenchEscrow {
    uint256 public constant COVERAGE_BPS = 2000;
    uint256 public constant MAX_PAYEES = 32;
    mapping(uint256 => address[]) private eligible;
    mapping(uint256 => bytes32) public coverageRoot;
    mapping(uint256 => mapping(uint16 => bytes32)) public coverageVote;

    uint256 public constant DISCLOSURE = 32;
    uint256 public constant REVIEW = 32;
    mapping(uint256 => mapping(uint16 => bool)) public translatorUid;
    mapping(uint256 => mapping(address => bool)) public translatorAddress;
    mapping(uint256 => mapping(uint256 => bool)) public disclosed;
    mapping(uint256 => mapping(bytes32 => bool)) public acceptedModule;
    mapping(uint256 => mapping(uint256 => mapping(uint16 => bool))) public reviewed;
    mapping(uint256 => uint256) public coverageBond;
    event Disclosed(uint256 indexed jobId, uint256 idx, bytes32 sourceHash);
    event ModuleReviewed(uint256 indexed jobId, uint256 idx, bytes32 digest, bool duplicate);

    event Coverage(uint256 indexed jobId, bytes32 evidence, address[] breakers);
    event CoveragePaid(uint256 indexed jobId, uint256 perBreaker, uint256 refunded);

    constructor(uint16 network, uint256 minimum, bytes32 hotkey, uint8 votes)
        QuenchEscrow(network, minimum, hotkey, votes)
    {
        if (votes < 2) revert InvalidParams();
    }

    function _postJob(bytes32 cHash, uint32 window, uint32 auditWindow, uint64 ttl)
        internal override returns (uint256)
    {
        if (auditWindow == 0 || msg.value == 0) revert InvalidParams();
        return super._postJob(cHash, window, auditWindow, ttl);
    }

    function _miner(uint256 id, address who) internal view returns (uint16 uid) {
        if (who == jobs[id].customer || who == address(0) || translatorAddress[id][who]) revert InvalidParams();
        IUidLookup.LookupItem[] memory items = UID_LOOKUP.uidLookup(netuid, who, 64);
        if (items.length != 1) revert InvalidParams();
        uid = items[0].uid;
        if (translatorUid[id][uid] || !METAGRAPH.getIsActive(netuid, uid)
            || METAGRAPH.getValidatorStatus(netuid, uid)) revert InvalidParams();
        IUidLookup.LookupItem[] memory customers = UID_LOOKUP.uidLookup(netuid, jobs[id].customer, 64);
        for (uint256 i; i < customers.length; ++i) if (customers[i].uid == uid) revert InvalidParams();
    }

    function _attest(uint256 id, bytes32 action) internal override returns (bool) {
        uint16 uid = validatorUid(msg.sender);
        if (translatorUid[id][uid] || translatorAddress[id][msg.sender] || msg.sender == jobs[id].customer)
            revert InvalidParams();
        IUidLookup.LookupItem[] memory customers = UID_LOOKUP.uidLookup(netuid, jobs[id].customer, 64);
        for (uint256 i; i < customers.length; ++i) if (customers[i].uid == uid) revert InvalidParams();
        return super._attest(id, action);
    }

    function _checkBreaker(uint256 id, address who) internal view override {
        _miner(id, who);
    }

    function bond(uint256 id, bytes32 commitment) public payable override returns (uint256) {
        uint16 uid = _miner(id, msg.sender);
        translatorUid[id][uid] = true;
        translatorAddress[id][msg.sender] = true;
        return super.bond(id, commitment);
    }

    function disclose(uint256 id, uint256 idx, bytes32 sourceHash, bytes32 nonce) external {
        Bond storage b = bonds[id][idx];
        uint256 deadline = jobs[id].deadline;
        if (block.number < deadline || block.number >= deadline + DISCLOSURE) revert BadState();
        if (b.translator != msg.sender || disclosed[id][idx] || sourceHash == 0 ||
            b.rustHash != keccak256(abi.encode(block.chainid, address(this), id, msg.sender, sourceHash, nonce)))
            revert InvalidParams();
        disclosed[id][idx] = true;
        b.rustHash = sourceHash;
        emit Disclosed(id, idx, sourceHash);
    }

    function _closeAfter(Job storage j) internal view override returns (uint256) {
        return uint256(j.deadline) + DISCLOSURE + REVIEW;
    }

    function _review(uint256 id, uint256 idx) internal {
        Job storage j = jobs[id];
        if (block.number < j.deadline + DISCLOSURE || block.number >= _closeAfter(j)
            || bonds[id][idx].state != State.Bonded) revert BadState();
        uint16 uid = validatorUid(msg.sender);
        if (reviewed[id][idx][uid] || translatorUid[id][uid] || msg.sender == j.customer) revert BadState();
        reviewed[id][idx][uid] = true;
    }

    function accept(uint256, uint256) external pure override { revert BadState(); }

    function reject(uint256 id, uint256 idx) public override {
        _review(id, idx);
        super.reject(id, idx);
    }

    function acceptModule(uint256 id, uint256 idx, bytes32 digest) external {
        _review(id, idx);
        if (!disclosed[id][idx] || digest == 0) revert InvalidParams();
        if (!_attest(id, keccak256(abi.encode("module", id, idx, digest)))) return;
        Bond storage b = bonds[id][idx];
        bool duplicate = acceptedModule[id][digest];
        emit ModuleReviewed(id, idx, digest, duplicate);
        if (duplicate) {
            b.state = State.Expired;
            activeBonds[id]--;
            _credit(b.translator, b.amount);
            return;
        }
        acceptedModule[id][digest] = true;
        b.state = State.Accepted;
        b.acceptedAt = uint64(block.number);
        emit Accepted(id, idx);
    }

    // Account for the actual subnet precompile debit, including a successful no-op.
    function _stake(uint256 rao) internal override returns (uint256 spent) {
        uint256 beforeStake = address(this).balance;
        super._stake(rao);
        spent = beforeStake - address(this).balance;
        if (spent > rao * 1e9) revert BadState();
    }

    /// Only after an accepted bond has completed its break window. The audit window
    /// allows time to agree before permissionless close. No quorum never locks funds.
    function attestCoverage(uint256 jobId, uint256 idx, bytes32 evidence, address[] calldata breakers) external {
        Job storage j = jobs[jobId];
        Bond storage b = bonds[jobId][idx];
        if (j.closed || b.state != State.Accepted || coverageRoot[jobId] != 0) revert BadState();
        if (block.number < b.acceptedAt + j.window) revert WindowOpen();
        if (block.number >= b.acceptedAt + j.window + j.auditWindow) revert WindowClosed();
        if (evidence == 0 || breakers.length == 0 || breakers.length > MAX_PAYEES) revert InvalidParams();
        uint16[] memory uids = new uint16[](breakers.length);
        address last;
        for (uint256 i; i < breakers.length; ++i) {
            if (breakers[i] <= last || breakers[i] == j.customer) revert InvalidParams();
            uids[i] = _miner(jobId, breakers[i]);
            for (uint256 k; k < i; ++k) if (uids[k] == uids[i]) revert InvalidParams();
            last = breakers[i];
        }
        bytes32 action = keccak256(abi.encode("coverage", jobId, idx, evidence, breakers, uids));
        uint16 uid = validatorUid(msg.sender);
        if (coverageVote[jobId][uid] != 0) revert BadState();
        coverageVote[jobId][uid] = action;
        if (!_attest(jobId, action)) return;
        coverageBond[jobId] = idx;
        coverageRoot[jobId] = evidence;
        eligible[jobId] = breakers;
        emit Coverage(jobId, evidence, breakers);
    }

    function _reserve(uint256 jobId, uint256 fee) internal override returns (uint256 pool) {
        pool = fee * COVERAGE_BPS / 10_000;
        address[] storage list = eligible[jobId];
        bool valid = list.length > 0 && bonds[jobId][coverageBond[jobId]].state == State.Survived;
        uint256 each = valid ? pool / list.length : 0;
        for (uint256 i; i < list.length; ++i) _credit(list[i], each);
        uint256 refund = pool - each * list.length;
        _credit(jobs[jobId].customer, refund);
        emit CoveragePaid(jobId, each, refund);
    }
}
