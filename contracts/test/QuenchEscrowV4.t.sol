// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {QuenchEscrow} from "../src/QuenchEscrow.sol";
import {QuenchEscrowV4} from "../src/QuenchEscrowV4.sol";
import {MockMetagraph, MockUidLookup, MockStaking} from "./QuenchEscrow.t.sol";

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
        vm.etch(address(0x805), address(new MockStaking()).code);
        for (uint16 u = 1; u <= 2; u++) {
            MockMetagraph(address(0x802)).set(u, true);
            MockUidLookup(address(0x806)).set(address(uint160(100 + u)), u);
        }
        e = new QuenchEscrowV4(692, 1 ether, bytes32(uint256(1)), 2);
        vm.deal(customer, 11 ether);
        vm.deal(translator, 1 ether);
        vm.prank(customer);
        id = e.postJobWithAudit{value:10 ether}(root, 10, 5, 50);
        vm.prank(translator);
        e.bond{value:1 ether}(id, root);
        vm.prank(address(101));
        e.accept(id, 0);
        vm.prank(address(102));
        e.accept(id, 0);
        payees.push(address(41));
        payees.push(address(42));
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
}
