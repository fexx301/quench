// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {QuenchEscrow} from "../src/QuenchEscrow.sol";
import {QuenchEscrowV4} from "../src/QuenchEscrowV4.sol";
import {MockMetagraph, MockUidLookup, MockStaking} from "./QuenchEscrow.t.sol";

contract DebitStake is Test {
    uint256 public total;
    function addStake(bytes32, uint256 amount, uint256) external payable {
        total += amount;
        vm.deal(msg.sender, msg.sender.balance - amount * 1e9);
    }
}

contract QuenchEscrowV4Test is Test {
    QuenchEscrowV4 e;
    address customer = address(20);
    address translator = address(30);
    address[] payees;
    bytes32 root = keccak256("round evidence");
    uint256 id;

    function setUp() public {
        vm.etch(address(0x802), address(new MockMetagraph()).code);
        vm.etch(address(0x806), address(new MockUidLookup()).code);
        vm.etch(address(0x805), address(new DebitStake()).code);
        for (uint16 u = 1; u <= 2; u++) {
            MockMetagraph(address(0x802)).set(u, true);
            MockUidLookup(address(0x806)).set(address(uint160(100 + u)), u);
        }
        e = new QuenchEscrowV4(692, 1 ether, bytes32(uint256(1)), 2);
        vm.deal(customer, 11 ether);
        vm.deal(translator, 1 ether);
        vm.prank(customer);
        id = e.postJobWithAudit{value:10 ether}(root, 10, 5, 50);
        for (uint16 i = 30; i <= 42; ++i) {
            MockUidLookup(address(0x806)).set(address(uint160(i)), i);
            // Match the observed testnet combination of an unused permit and no weight updates.
            MockMetagraph(address(0x802)).set(i, true);
            MockMetagraph(address(0x802)).setMiner(i, i < 40 ? 1 : 2, false, bytes32(uint256(i)));
        }
        commit(translator, id);
        vm.roll(block.number + 50);
        reveal(translator, id, 0);
        vm.roll(block.number + e.DISCLOSURE());
        approve(id, 0, root);
        payees.push(address(41));
        payees.push(address(42));
    }

    function commit(address who, uint256 job) internal {
        bytes32 commitment = keccak256(abi.encode(block.chainid, address(e), job, who, root, root));
        vm.deal(who, 1 ether);
        vm.prank(who);
        e.bond{value:1 ether}(job, commitment);
    }

    function reveal(address who, uint256 job, uint256 idx) internal {
        vm.prank(who);
        e.disclose(job, idx, root, root);
    }

    function approve(uint256 job, uint256 idx, bytes32 digest) internal {
        vm.prank(address(101));
        e.acceptModule(job, idx, digest);
        vm.prank(address(102));
        e.acceptModule(job, idx, digest);
    }

    function vote(address voter, bytes32 evidence) internal {
        vm.prank(voter);
        e.attestCoverage(id, 0, evidence, payees);
    }

    function test_feesWithoutAKillAndWithdrawal() public {
        vm.roll(block.number + 10);
        vote(address(101), root);
        assertEq(e.coverageRoot(id), bytes32(0));
        vote(address(102), root);
        assertEq(e.coverageRoot(id), root);
        vm.roll(block.number + 5);
        e.close(id);
        assertEq(e.claimable(translator), 8 ether);
        assertEq(e.claimable(address(41)), 1 ether);
        assertEq(e.claimable(address(42)), 1 ether);
        assertEq(MockStaking(address(0x805)).total(), 1e9);
        vm.prank(address(41));
        e.withdraw();
        assertEq(address(41).balance, 1 ether);
        assertEq(e.claimable(address(41)), 0);
    }

    function test_splitVoteRefundsAndCannotBlockClose() public {
        vm.roll(block.number + 10);
        vote(address(101), root);
        vm.expectRevert(QuenchEscrow.BadState.selector);
        vote(address(101), root);
        vote(address(102), keccak256("other"));
        vm.roll(block.number + 5);
        e.close(id);
        assertEq(e.claimable(customer), 2 ether);
        assertEq(e.claimable(translator), 8 ether);
        assertEq(e.claimable(address(41)), 0);
    }

    function test_timeBoundsAndInvalidPayees() public {
        vm.expectRevert(QuenchEscrow.WindowOpen.selector);
        vote(address(101), root);
        vm.roll(block.number + 10);
        vm.expectRevert(QuenchEscrow.NotAValidator.selector);
        vote(customer, root);
        payees[1] = payees[0];
        vm.expectRevert(QuenchEscrow.InvalidParams.selector);
        vote(address(101), root);
        payees[0] = customer;
        vm.expectRevert(QuenchEscrow.InvalidParams.selector);
        vote(address(101), root);
        vm.roll(block.number + 5);
        vm.expectRevert(QuenchEscrow.WindowClosed.selector);
        vote(address(101), root);
    }

    function test_noSurvivorNoCoverageFee() public {
        vm.roll(block.number + 10);
        vote(address(101), root);
        vote(address(102), root);
        vm.prank(address(101));
        e.auditKill(id, 0, hex"00", 1);
        vm.prank(address(102));
        e.auditKill(id, 0, hex"00", 1);
        vm.roll(block.number + 50);
        e.close(id);
        assertEq(e.claimable(address(41)), 0);
        assertEq(e.claimable(customer), 10 ether);
    }

    function test_phasesUidAndDuplicateRefund() public {
        vm.prank(customer);
        uint256 job = e.postJobWithAudit{value:1 ether}(root, 10, 5, 5);
        commit(translator, job);
        MockUidLookup(address(0x806)).set(address(32), 30);
        vm.deal(address(32), 1 ether);
        vm.expectRevert(QuenchEscrow.InvalidParams.selector);
        vm.prank(address(32));
        e.bond{value:1 ether}(job, root);
        commit(address(31), job);
        vm.expectRevert(QuenchEscrow.BadState.selector);
        reveal(translator, job, 0);
        vm.roll(block.number + 5);
        vm.deal(address(33), 1 ether);
        vm.expectRevert(QuenchEscrow.BadState.selector);
        vm.prank(address(33));
        e.bond{value:1 ether}(job, root);
        vm.expectRevert(QuenchEscrow.InvalidParams.selector);
        vm.prank(translator);
        e.disclose(job, 0, root, bytes32(0));
        reveal(translator, job, 0);
        reveal(address(31), job, 1);
        vm.expectRevert(QuenchEscrow.BadState.selector);
        e.accept(job, 0);
        vm.expectRevert(QuenchEscrow.BadState.selector);
        e.acceptModule(job, 0, root);
        vm.roll(block.number + e.DISCLOSURE());
        approve(job, 0, root);
        approve(job, 1, root);
        assertEq(e.activeBonds(job), 1);
        assertEq(e.claimable(address(31)), 1 ether);
        vm.roll(block.number + 15);
        e.close(job);
        assertEq(e.claimable(translator), 1.7 ether);
        assertEq(e.claimable(customer), .2 ether);
    }

    function test_noRoleOverlapOrDuplicateUid() public {
        MockUidLookup(address(0x806)).set(address(40), 30);
        vm.expectRevert(QuenchEscrow.InvalidParams.selector);
        vm.prank(address(40));
        e.submitWitness(id, 0, hex"01", 1);
        vm.expectRevert(QuenchEscrow.InvalidParams.selector);
        vm.prank(address(101));
        e.kill(id, 0, translator, hex"01", 1);
        vm.roll(block.number + 10);
        payees[0] = address(40);
        vm.expectRevert(QuenchEscrow.InvalidParams.selector);
        vote(address(101), root);
        MockUidLookup(address(0x806)).set(address(40), 42);
        vm.expectRevert(QuenchEscrow.InvalidParams.selector);
        vote(address(101), root);
        payees[0] = address(39);
        MockUidLookup(address(0x806)).set(address(39), 1);
        vm.expectRevert(QuenchEscrow.InvalidParams.selector);
        vote(address(101), root);
    }

    function test_noopStakeDoesNotStrandFees() public {
        vm.etch(address(0x805), address(new MockStaking()).code);
        vm.roll(block.number + 15);
        e.close(id);
        assertEq(e.claimable(translator), 9 ether);
        assertEq(e.claimable(customer), 2 ether);
        assertEq(address(e).balance, 11 ether);
    }

    function testFuzz_accounting(uint96 amount) public {
        uint256 fee = bound(uint256(amount), 1, 100 ether);
        vm.deal(customer, fee);
        vm.prank(customer);
        uint256 job = e.postJobWithAudit{value:fee}(root, 10, 5, 5);
        commit(translator, job);
        vm.roll(block.number + 5);
        reveal(translator, job, 0);
        vm.roll(block.number + e.DISCLOSURE());
        approve(job, 0, root);
        vm.roll(block.number + 10);
        vm.prank(address(101));
        e.attestCoverage(job, 0, root, payees);
        vm.prank(address(102));
        e.attestCoverage(job, 0, root, payees);
        vm.roll(block.number + 5);
        e.close(job);
        uint256 credits = e.claimable(translator) + e.claimable(customer)
            + e.claimable(address(41)) + e.claimable(address(42));
        assertEq(credits + DebitStake(address(0x805)).total() * 1e9, fee + 1 ether);
        assertEq(address(e).balance, credits + 11 ether);
    }

    function test_minerRoleAndActivity() public {
        MockMetagraph meta = MockMetagraph(address(0x802));
        assertEq(e.minerUid(translator, 1), 30);
        assertEq(e.minerUid(address(41), 2), 41);
        vm.expectRevert(QuenchEscrow.InvalidParams.selector);
        e.minerUid(address(41), 1);
        vm.expectRevert(QuenchEscrow.InvalidParams.selector);
        e.minerUid(address(55), 2);
        meta.setMiner(41, 2, true, root);
        vm.expectRevert(QuenchEscrow.InvalidParams.selector);
        e.minerUid(address(41), 2);
        meta.set(41, false);
        assertEq(e.minerUid(address(41), 2), 41);
        meta.setMiner(41, 2, false, bytes32(0));
        vm.expectRevert(QuenchEscrow.InvalidParams.selector);
        e.minerUid(address(41), 2);
    }

    function test_breakerCannotBecomeVoterOrChangeIdentity() public {
        MockMetagraph meta = MockMetagraph(address(0x802));
        vm.prank(address(41));
        e.submitWitness(id, 0, hex"01", 1);
        meta.setMiner(41, 2, true, root);
        vm.expectRevert(QuenchEscrow.InvalidParams.selector);
        vm.prank(address(41));
        e.auditKill(id, 0, hex"01", 1);
        meta.setMiner(41, 2, false, root);
        vm.expectRevert(QuenchEscrow.InvalidParams.selector);
        vm.prank(address(101));
        e.attestKill(id, 0, 0, hex"01");
    }

    function test_voterCannotBecomeBreaker() public {
        MockMetagraph(address(0x802)).setMiner(1, 2, false, bytes32(uint256(2)));
        vm.expectRevert(QuenchEscrow.InvalidParams.selector);
        vm.prank(address(101));
        e.submitWitness(id, 0, hex"01", 1);
    }

    function test_payeeCannotSwitchUidBetweenVotes() public {
        vm.roll(block.number + 10);
        vote(address(101), root);
        MockUidLookup(address(0x806)).set(address(41), 40);
        vm.expectRevert(QuenchEscrow.InvalidParams.selector);
        vote(address(102), root);
        assertEq(e.coverageRoot(id), bytes32(0));
    }

    function test_missingDisclosureExpiresAndReturnsBothAmounts() public {
        vm.prank(customer);
        uint256 job = e.postJobWithAudit{value:1 ether}(root, 10, 5, 6);
        commit(address(31), job);
        vm.roll(block.number + 6 + e.DISCLOSURE());
        vm.expectRevert(QuenchEscrow.InvalidParams.selector);
        vm.prank(address(101));
        e.acceptModule(job, 0, root);
        vm.expectRevert(QuenchEscrow.WindowOpen.selector);
        e.close(job);
        vm.roll(block.number + e.REVIEW());
        e.close(job);
        assertEq(e.claimable(address(31)), 1 ether);
        assertEq(e.claimable(customer), 1 ether);
    }
}
