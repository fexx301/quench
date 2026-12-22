// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {QuenchEscrowV5 as Escrow} from "../src/QuenchEscrowV5.sol";
import {MockMetagraph, MockUidLookup, MockStaking} from "./QuenchEscrow.t.sol";
import {DebitStake} from "./QuenchEscrowV4.t.sol";

contract QuenchEscrowV5Test is Test {
    Escrow e;
    MockMetagraph meta = MockMetagraph(address(0x802));
    MockUidLookup lookup = MockUidLookup(address(0x806));
    address customer = address(20);
    address miner = address(30);
    address other = address(31);
    address a = address(41);
    address b = address(42);
    uint256 constant A = 12345;
    uint256 constant B = 67890;
    uint256 constant FEE = 10 ether;
    uint256 constant BOND = 1 ether;
    bytes32 constant C = keccak256("c batch");
    bytes32 constant R = keccak256("rust batch");
    bytes32 constant NONCE = keccak256("salt");
    bytes32 constant EVIDENCE = keccak256("control evidence");
    uint256 deadline;

    // V5 pays or returns the stake share immediately. Newer versions may queue it.
    function pendingStake() internal view virtual returns (uint256) {
        return 0;
    }

    function setUp() public virtual {
        vm.etch(address(meta), address(new MockMetagraph()).code);
        vm.etch(address(lookup), address(new MockUidLookup()).code);
        vm.etch(address(0x805), address(new DebitStake()).code);
        e = new Escrow(692, BOND, C, 2);
        lookup.set(vm.addr(A), 0);
        lookup.set(vm.addr(B), 3);
        meta.set(0, true);
        meta.set(3, true);
        for (uint16 u = 30; u <= 42; ++u) {
            lookup.set(address(uint160(u)), u);
            meta.setMiner(u, u < 40 ? 1 : 2, false, bytes32(uint256(u)));
            meta.set(u, true);
        }
        vm.deal(customer, 1000 ether);
        vm.deal(miner, 100 ether);
        vm.deal(other, 100 ether);
    }

    function post(uint8 count, uint256 fee) internal returns (uint256 id) {
        deadline = block.number + 10;
        vm.prank(customer);
        return e.postBatch{value: fee * count}(C, count, 10, 5, 10);
    }

    function bond(uint256 id, uint8 count, address who) internal {
        bytes32 commit = keccak256(abi.encode(block.chainid, address(e), id, who, R, NONCE));
        vm.prank(who);
        e.bond{value: BOND * count}(id, commit);
    }

    function open(uint8 count, uint256 fee, bool two) internal returns (uint256 id) {
        id = post(count, fee);
        bond(id, count, miner);
        if (two) bond(id, count, other);
        vm.roll(deadline);
        vm.prank(miner);
        e.disclose(id, 0, R, NONCE);
        if (two) {
            vm.prank(other);
            e.disclose(id, 1, R, NONCE);
        }
        vm.roll(deadline + 32);
    }

    function signatures(uint256 id, uint8 idx, bytes32 action) internal view returns (Escrow.Vote[2] memory votes) {
        for (uint256 i; i < 2; ++i) {
            uint256 pk = i == 0 ? A : B;
            address voter = vm.addr(pk);
            (uint8 v, bytes32 r, bytes32 s) = vm.sign(pk, e.voteDigest(id, idx, action, voter));
            votes[i] = Escrow.Vote(voter, v, r, s);
        }
        if (votes[0].signer > votes[1].signer) (votes[0], votes[1]) = (votes[1], votes[0]);
    }

    function modules(uint256 n) internal pure returns (bytes32[] memory m) {
        m = new bytes32[](n);
        for (uint256 i; i < n; ++i) {
            m[i] = bytes32(i + 1);
        }
    }

    function reviewVotes(uint256 id, uint8 idx, uint32 mask, bytes32[] memory m)
        internal
        view
        returns (Escrow.Vote[2] memory)
    {
        return signatures(id, idx, keccak256(abi.encode("review", C, R, mask, m)));
    }

    function accept(uint256 id, uint8 idx, uint32 mask, bytes32[] memory m) internal {
        e.review(id, idx, mask, m, reviewVotes(id, idx, mask, m));
    }

    function cover(uint256 id, uint8 idx, uint32 mask) internal {
        address[] memory payees = new address[](2);
        payees[0] = a;
        payees[1] = b;
        bytes32[] memory keys = new bytes32[](2);
        keys[0] = e.breakerIdentity(a);
        keys[1] = e.breakerIdentity(b);
        bytes32 action = keccak256(abi.encode("coverage", mask, EVIDENCE, payees, keys));
        e.attestCoverage(id, idx, mask, EVIDENCE, payees, signatures(id, idx, action));
    }

    function killVotes(uint8 item, address who) internal view returns (Escrow.Vote[2] memory) {
        bytes32 key = who == address(0) ? bytes32(0) : e.breakerIdentity(who);
        return signatures(0, 0, keccak256(abi.encode("kill", item, who, key, keccak256(hex"42"), uint32(1))));
    }

    function testIndependentCloseAndCumulativeWithdrawal() public {
        open(3, FEE, false);
        accept(0, 0, 7, modules(3));
        vm.roll(deadline + 74);
        cover(0, 0, 7);
        vm.roll(deadline + 79);
        e.close(0, 2);
        assertEq(e.claimable(miner), 8 ether);
        assertEq(e.claimable(a), 1 ether);
        vm.expectRevert(Escrow.Invalid.selector);
        e.close(0, 3);
        e.close(0, 5);
        assertEq(e.claimable(miner), 24 ether);
        assertEq(e.claimable(a), 3 ether);
        assertEq(e.claimable(b), 3 ether);
        assertEq(DebitStake(address(0x805)).total() * 1e9 + pendingStake(), 3 ether);
        vm.prank(a);
        e.withdraw();
        assertEq(a.balance, 3 ether);
        vm.expectRevert(Escrow.Invalid.selector);
        vm.prank(a);
        e.withdraw();
    }

    function testReviewQuorumAndScope() public {
        open(2, FEE, false);
        bytes32[] memory m = modules(1);
        Escrow.Vote[2] memory v = reviewVotes(0, 0, 1, m);
        vm.expectRevert(Escrow.BadQuorum.selector);
        e.review(0, 0, 2, m, v);
        m[0] = R;
        vm.expectRevert(Escrow.BadQuorum.selector);
        e.review(0, 0, 1, m, v);
        m[0] = bytes32(uint256(1));
        uint256 original = block.chainid;
        vm.chainId(original + 1);
        vm.expectRevert(Escrow.BadQuorum.selector);
        e.review(0, 0, 1, m, v);
        vm.chainId(original);
        Escrow.Vote memory tmp = v[1];
        v[1] = v[0];
        vm.expectRevert(Escrow.BadQuorum.selector);
        e.review(0, 0, 1, m, v);
        v[1] = tmp;
        e.review(0, 0, 1, m, v);
        vm.expectRevert(Escrow.AlreadyDone.selector);
        e.review(0, 0, 1, m, v);
    }

    function testTwoBondsMixedOutcomes() public {
        open(3, FEE, true);
        accept(0, 0, 7, modules(3));
        bytes32[] memory m = modules(3);
        m[1] = bytes32(0);
        m[2] = R;
        accept(0, 1, 7, m);
        assertEq(e.claimable(other), BOND);
        assertEq(e.claimable(customer), BOND);
        e.kill(0, 0, 1, a, hex"42", 1, killVotes(1, a));
        vm.roll(deadline + 74);
        cover(0, 0, 5);
        e.kill(0, 0, 2, address(0), hex"42", 1, killVotes(2, address(0)));
        vm.roll(deadline + 79);
        e.close(0, 7);
        // First succeeds with coverage. Second has no survivor. Third survives
        // on another bond after its covered bond failed audit.
        assertEq(e.claimable(miner), 8 ether);
        assertEq(e.claimable(other), 9 ether);
        assertEq(e.claimable(customer), 13 ether);
        assertEq(e.claimable(a), 2 ether);
        assertEq(e.claimable(b), 1 ether);
        assertEq(address(0xdead).balance, 1 ether);
        assertEq(address(e).balance, 33 ether + pendingStake());
    }

    function testKillBindsWitnessAndIndex() public {
        open(2, FEE, false);
        accept(0, 0, 3, modules(2));
        Escrow.Vote[2] memory v = killVotes(0, a);
        vm.expectRevert(Escrow.BadQuorum.selector);
        e.kill(0, 0, 1, a, hex"42", 1, v);
        vm.expectRevert(Escrow.BadQuorum.selector);
        e.kill(0, 0, 0, a, hex"43", 1, v);
        vm.expectRevert(Escrow.BadQuorum.selector);
        e.kill(0, 0, 0, b, hex"42", 1, v);
        e.kill(0, 0, 0, a, hex"42", 1, v);
        vm.expectRevert(Escrow.Invalid.selector);
        e.kill(0, 0, 0, a, hex"42", 1, v);
    }

    function testUnreviewedAndUndisclosedRefunds() public {
        post(2, FEE);
        bond(0, 2, miner);
        bond(0, 2, other);
        vm.expectRevert(Escrow.Phase.selector);
        vm.prank(miner);
        e.disclose(0, 0, R, NONCE);
        vm.roll(deadline);
        vm.prank(miner);
        e.disclose(0, 0, R, NONCE);
        vm.roll(deadline + 32);
        accept(0, 0, 1, modules(1));
        vm.roll(deadline + 78);
        vm.expectRevert(Escrow.Phase.selector);
        e.close(0, 3);
        vm.roll(deadline + 79);
        e.close(0, 3);
        assertEq(e.claimable(other), 2 ether);
        assertEq(e.claimable(miner), 9 ether);
        assertEq(e.claimable(customer), 12 ether);
    }

    function testBoundaryBitAndNoopStaking() public {
        vm.etch(address(0x805), address(new MockStaking()).code);
        open(32, FEE, false);
        accept(0, 0, 1 << 31, modules(1));
        vm.roll(deadline + 74);
        cover(0, 0, 1 << 31);
        vm.roll(deadline + 79);
        e.close(0, type(uint32).max);
        assertEq(e.claimable(miner) + pendingStake(), 40 ether);
        assertEq(e.claimable(customer), 310 ether);
        assertEq(e.claimable(a), 1 ether);
        assertEq(e.claimable(b), 1 ether);
    }

    function testCustomerAliasAndDuplicateUid() public {
        post(1, FEE);
        lookup.set(customer, 30);
        vm.expectRevert(Escrow.Ineligible.selector);
        bond(0, 1, miner);
        lookup.set(customer, 20);
        bond(0, 1, miner);
        lookup.set(other, 30);
        vm.expectRevert(Escrow.Ineligible.selector);
        bond(0, 1, other);
    }

    function testFuzzConservation(uint96 amount, uint8 size) public {
        uint8 n = uint8(bound(size, 1, 32));
        uint256 fee = bound(amount, 1, 10 ether);
        open(n, fee, false);
        uint32 mask = uint32((uint256(1) << n) - 1);
        accept(0, 0, mask, modules(n));
        vm.roll(deadline + 74);
        cover(0, 0, mask);
        vm.roll(deadline + 79);
        e.close(0, mask);
        // forge-lint: disable-next-line(divide-before-multiply)
        assertEq(e.claimable(a), (fee / 5 / 2) * n);
        assertEq(e.claimable(b), e.claimable(a));
        uint256 credits = e.claimable(miner) + e.claimable(a) + e.claimable(b) + e.claimable(customer);
        assertEq(address(e).balance, credits + pendingStake());
        assertEq(credits + pendingStake() + DebitStake(address(0x805)).total() * 1e9, (fee + BOND) * n);
    }

    function testVoterPermissionChangesAndDomainSeparation() public {
        open(1, FEE, false);
        bytes32[] memory m = modules(1);
        Escrow.Vote[2] memory v = reviewVotes(0, 0, 1, m);
        meta.set(3, false);
        vm.expectRevert(Escrow.Ineligible.selector);
        e.review(0, 0, 1, m, v);
        meta.set(3, true);
        lookup.set(vm.addr(B), 0);
        // A stale signature no longer covers the reassigned identity.
        vm.expectRevert(Escrow.BadQuorum.selector);
        e.review(0, 0, 1, m, v);
        // Even fresh signatures from two addresses on one UID cannot form a quorum.
        Escrow.Vote[2] memory aliases = reviewVotes(0, 0, 1, m);
        vm.expectRevert(Escrow.Ineligible.selector);
        e.review(0, 0, 1, m, aliases);
        lookup.set(vm.addr(B), 3);
        Escrow otherEscrow = new Escrow(692, BOND, C, 2);
        assertNotEq(e.voteDigest(0, 0, EVIDENCE, vm.addr(A)), otherEscrow.voteDigest(0, 0, EVIDENCE, vm.addr(A)));
        e.review(0, 0, 1, m, v);
    }

    function testCoveragePayeesAndReplay() public {
        open(2, FEE, false);
        accept(0, 0, 3, modules(2));
        address[] memory payees = new address[](1);
        payees[0] = a;
        bytes32[] memory keys = new bytes32[](1);
        keys[0] = e.breakerIdentity(a);
        bytes32 action = keccak256(abi.encode("coverage", uint32(1), EVIDENCE, payees, keys));
        Escrow.Vote[2] memory v = signatures(0, 0, action);
        vm.expectRevert(Escrow.Phase.selector);
        e.attestCoverage(0, 0, 1, EVIDENCE, payees, v);
        vm.roll(deadline + 74);
        payees[0] = b;
        vm.expectRevert(Escrow.BadQuorum.selector);
        e.attestCoverage(0, 0, 1, EVIDENCE, payees, v);
        payees[0] = a;
        vm.expectRevert(Escrow.BadQuorum.selector);
        e.attestCoverage(0, 0, 1, C, payees, v);
        e.attestCoverage(0, 0, 1, EVIDENCE, payees, v);
        vm.expectRevert(Escrow.Invalid.selector);
        e.attestCoverage(0, 0, 1, EVIDENCE, payees, v);
        // Function 1 has no coverage quorum and refunds the reserved pool.
        vm.roll(deadline + 79);
        e.close(0, 3);
        assertEq(e.claimable(a), 2 ether);
        assertEq(e.claimable(customer), 2 ether);
        assertEq(e.claimable(miner), 16 ether);
    }

    function testCoverageDisjointGroupsDoNotDoublePay() public {
        open(4, FEE, false);
        accept(0, 0, 15, modules(4));
        vm.roll(deadline + 74);
        cover(0, 0, 5);
        cover(0, 0, 10);
        vm.roll(deadline + 79);
        e.close(0, 3);
        e.close(0, 12);
        assertEq(e.claimable(a), 4 ether);
        assertEq(e.claimable(b), 4 ether);
        assertEq(e.claimable(miner), 32 ether);
        assertEq(e.claimable(customer), 0);
    }

    function testNoQuorumAndMissingSignature() public {
        open(1, FEE, false);
        bytes32[] memory m = modules(1);
        Escrow.Vote[2] memory v = reviewVotes(0, 0, 1, m);
        v[1].s = bytes32(0);
        vm.expectRevert(Escrow.BadQuorum.selector);
        e.review(0, 0, 1, m, v);
        vm.roll(deadline + 79);
        e.close(0, 1);
        assertEq(e.claimable(customer), FEE);
        assertEq(e.claimable(miner), BOND);
    }

    function testMerkleProofOrderAndLength() public view {
        bytes32 left = keccak256(abi.encodePacked(bytes1(0), uint8(0), C));
        bytes32 right = keccak256(abi.encodePacked(bytes1(0), uint8(1), R));
        bytes32 root = keccak256(abi.encodePacked(hex"01", left, right));
        bytes32[] memory proof = new bytes32[](1);
        proof[0] = right;
        assertTrue(e.verifyLeaf(root, 2, 0, C, proof));
        assertFalse(e.verifyLeaf(root, 2, 1, C, proof));
        assertFalse(e.verifyLeaf(root, 2, 2, C, proof));
        assertFalse(e.verifyLeaf(root, 2, 0, R, proof));
        assertFalse(e.verifyLeaf(root, 2, 0, C, new bytes32[](0)));
        assertFalse(e.verifyLeaf(root, 2, 0, C, new bytes32[](2)));
    }
}
