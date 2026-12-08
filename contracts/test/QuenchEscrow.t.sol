// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {QuenchEscrow, IUidLookup} from "../src/QuenchEscrow.sol";

contract MockMetagraph {
    mapping(uint16 => bool) public permit;
    function set(uint16 uid, bool p) external { permit[uid] = p; }
    function getValidatorStatus(uint16, uint16 uid) external view returns (bool) { return permit[uid]; }
    function getIsActive(uint16, uint16) external pure returns (bool) { return true; }
}

contract MockUidLookup {
    mapping(address => uint16) public uidOf;
    mapping(address => bool) public has;
    function set(address a, uint16 uid) external { uidOf[a] = uid; has[a] = true; }
    function uidLookup(uint16, address a, uint16) external view returns (IUidLookup.LookupItem[] memory items) {
        if (!has[a]) return new IUidLookup.LookupItem[](0);
        items = new IUidLookup.LookupItem[](1);
        items[0] = IUidLookup.LookupItem(uidOf[a], 1);
    }
}

contract MockStaking {
    uint256 public total;
    function addStake(bytes32, uint256 amount, uint256) external payable { total += amount; }
}

contract QuenchEscrowTest is Test {
    QuenchEscrow esc;
    address customer = address(0xC0);
    address translator = address(0x71);
    address other = address(0x72);
    address breaker = address(0xB0);
    address v0 = address(0xA0);
    address v3 = address(0xA3);
    address minerKey = address(0xA1);
    bytes witness = hex"7ff2f79bca0774de90dc";

    function setUp() public {
        vm.etch(address(0x802), address(new MockMetagraph()).code);
        vm.etch(address(0x806), address(new MockUidLookup()).code);
        vm.etch(address(0x805), address(new MockStaking()).code);
        MockMetagraph(address(0x802)).set(0, true);    // UIDs 0 and 3 hold validator permits
        MockMetagraph(address(0x802)).set(3, true);
        MockMetagraph(address(0x802)).set(1, false);   // UID 1 is a miner
        MockUidLookup(address(0x806)).set(v0, 0);
        MockUidLookup(address(0x806)).set(v3, 3);
        MockUidLookup(address(0x806)).set(minerKey, 1);
        esc = new QuenchEscrow(692, 0.01 ether, bytes32(uint256(1)), 1);
        vm.deal(customer, 10 ether);
        vm.deal(translator, 1 ether);
        vm.deal(other, 1 ether);
    }

    function _job(QuenchEscrow e) internal returns (uint256 id) {
        vm.prank(customer);
        id = e.postJob{value: 1 ether}(keccak256("c"), 10, 1000);
    }

    function _bond(QuenchEscrow e, address who, uint256 id) internal returns (uint256) {
        vm.prank(who);
        return e.bond{value: 0.1 ether}(id, keccak256(abi.encode(who)));
    }

    function test_killPaysBreakerAndPutsWitnessOnChain() public {
        uint256 id = _job(esc);
        uint256 idx = _bond(esc, translator, id);
        vm.prank(v0);
        esc.accept(id, idx);
        vm.expectEmit(true, false, false, true);
        emit QuenchEscrow.Killed(id, idx, breaker, witness, 0);
        vm.prank(v0);
        esc.kill(id, idx, breaker, witness, 0);
        assertEq(breaker.balance, 0.1 ether);
    }

    function test_quorumOfTwo() public {
        QuenchEscrow e2 = new QuenchEscrow(692, 0.01 ether, bytes32(uint256(1)), 2);
        uint256 id = _job(e2);
        uint256 idx = _bond(e2, translator, id);
        vm.prank(v0);
        e2.accept(id, idx);
        (,,,, QuenchEscrow.State s) = e2.bonds(id, idx);
        assertEq(uint8(s), uint8(QuenchEscrow.State.Bonded)); // one vote is not enough
        vm.prank(v0);
        e2.accept(id, idx); // the same validator voting twice still counts once
        (,,,, s) = e2.bonds(id, idx);
        assertEq(uint8(s), uint8(QuenchEscrow.State.Bonded));
        vm.prank(v3);
        e2.accept(id, idx);
        (,,,, s) = e2.bonds(id, idx);
        assertEq(uint8(s), uint8(QuenchEscrow.State.Accepted));
        vm.prank(v0); // a lone validator can't take the bond either
        e2.kill(id, idx, breaker, witness, 0);
        assertEq(breaker.balance, 0);
        vm.prank(v3);
        e2.kill(id, idx, breaker, witness, 0);
        assertEq(breaker.balance, 0.1 ether);
    }

    function test_quorumVotesMustMatchTheSameWitnessAndBreaker() public {
        QuenchEscrow e2 = new QuenchEscrow(692, 0.01 ether, bytes32(uint256(1)), 2);
        uint256 id = _job(e2);
        uint256 idx = _bond(e2, translator, id);
        vm.prank(v0); e2.accept(id, idx);
        vm.prank(v3); e2.accept(id, idx);
        vm.prank(v0); e2.kill(id, idx, breaker, witness, 0);
        vm.prank(v3); e2.kill(id, idx, address(0xBAD), witness, 0); // different payee: separate action
        assertEq(breaker.balance, 0);
        assertEq(address(0xBAD).balance, 0);
    }

    function test_closeSplitsFeeAmongSurvivorsAndStakesBuyback() public {
        uint256 id = _job(esc);
        uint256 a = _bond(esc, translator, id);
        uint256 b = _bond(esc, other, id);
        vm.startPrank(v0);
        esc.accept(id, a);
        esc.accept(id, b);
        vm.stopPrank();
        vm.expectRevert(QuenchEscrow.WindowOpen.selector);
        esc.close(id);
        vm.roll(block.number + 10);
        uint256 ta = translator.balance;
        uint256 tb = other.balance;
        esc.close(id); // permissionless, and the order of settlement no longer matters
        assertEq(translator.balance - ta, 0.1 ether + 0.45 ether);
        assertEq(other.balance - tb, 0.1 ether + 0.45 ether);
        assertEq(MockStaking(address(0x805)).total(), 0.1 ether / 1e9);
    }

    function test_onlyPermittedValidatorsAttest() public {
        uint256 id = _job(esc);
        uint256 idx = _bond(esc, translator, id);
        vm.prank(minerKey);
        vm.expectRevert(QuenchEscrow.NotAValidator.selector);
        esc.accept(id, idx);
        vm.prank(breaker);
        vm.expectRevert(QuenchEscrow.NotAValidator.selector);
        esc.accept(id, idx);
    }

    function test_noKillAfterWindowAndRejectPaysCustomer() public {
        uint256 id = _job(esc);
        uint256 idx = _bond(esc, translator, id);
        vm.prank(v0);
        esc.accept(id, idx);
        vm.roll(block.number + 10);
        vm.prank(v0);
        vm.expectRevert(QuenchEscrow.WindowClosed.selector);
        esc.kill(id, idx, breaker, witness, 0);
        uint256 junk = _bond(esc, other, id);
        uint256 before = customer.balance;
        vm.prank(v0);
        esc.reject(id, junk);
        assertEq(customer.balance - before, 0.1 ether);
    }

    function test_noSurvivorRefundsCustomerAfterDeadlineAndReturnsUnreviewedBonds() public {
        uint256 id = _job(esc);
        vm.prank(translator);
        vm.expectRevert(QuenchEscrow.BondTooSmall.selector);
        esc.bond{value: 0.001 ether}(id, keccak256("cheap"));
        uint256 idx = _bond(esc, translator, id); // never reviewed
        vm.expectRevert(QuenchEscrow.WindowOpen.selector);
        esc.close(id);
        vm.roll(block.number + 1000);
        uint256 c = customer.balance;
        uint256 t = translator.balance;
        esc.close(id);
        assertEq(customer.balance - c, 1 ether);
        assertEq(translator.balance - t, 0.1 ether);
        idx;
    }
}
