// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {QuenchEscrow} from "./QuenchEscrow.sol";

/// Experimental. Validators verify canary evidence off chain and attest an identical
/// sorted list of participating breakers. A kill still transfers the full bond.
contract QuenchEscrowV4 is QuenchEscrow {
    uint256 public constant COVERAGE_BPS = 2000;
    uint256 public constant MAX_PAYEES = 32;
    mapping(uint256 => address[]) private eligible;
    mapping(uint256 => bytes32) public coverageRoot;
    mapping(uint256 => mapping(uint16 => bytes32)) public coverageVote;

    event Coverage(uint256 indexed jobId, bytes32 evidence, address[] breakers);
    event CoveragePaid(uint256 indexed jobId, uint256 perBreaker, uint256 refunded);

    constructor(uint16 network, uint256 minimum, bytes32 hotkey, uint8 votes)
        QuenchEscrow(network, minimum, hotkey, votes)
    {
        if (votes < 2) revert InvalidParams();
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
        address last;
        for (uint256 i; i < breakers.length; ++i) {
            if (breakers[i] <= last || breakers[i] == j.customer) revert InvalidParams();
            last = breakers[i];
        }
        bytes32 action = keccak256(abi.encode("coverage", jobId, idx, evidence, breakers));
        uint16 uid = validatorUid(msg.sender);
        if (coverageVote[jobId][uid] != 0) revert BadState();
        coverageVote[jobId][uid] = action;
        if (!_attest(action)) return;
        coverageRoot[jobId] = evidence;
        eligible[jobId] = breakers;
        emit Coverage(jobId, evidence, breakers);
    }

    function _reserve(uint256 jobId, uint256 fee) internal override returns (uint256 pool) {
        pool = fee * COVERAGE_BPS / 10_000;
        address[] storage list = eligible[jobId];
        uint256 each = list.length == 0 ? 0 : pool / list.length;
        for (uint256 i; i < list.length; ++i) _credit(list[i], each);
        uint256 refund = pool - each * list.length;
        _credit(jobs[jobId].customer, refund);
        emit CoveragePaid(jobId, each, refund);
    }
}
