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
    address validator = address(0xA1);
    address minerKey = address(0xA2);

    function setUp() public {
        vm.etch(address(0x802), address(new MockMetagraph()).code);
        vm.etch(address(0x806), address(new MockUidLookup()).code);
        vm.etch(address(0x805), address(new MockStaking()).code);
        MockMetagraph(address(0x802)).set(0, true);    // UID 0 holds a validator permit
        MockMetagraph(address(0x802)).set(1, false);   // UID 1 is a miner
        MockUidLookup(address(0x806)).set(validator, 0);
        MockUidLookup(address(0x806)).set(minerKey, 1);
        esc = new QuenchEscrow(692, 0.01 ether, bytes32(uint256(1)));
        vm.deal(customer, 10 ether);
        vm.deal(translator, 1 ether);
        vm.deal(other, 1 ether);
    }

    function _job() internal returns (uint256 id) {
        vm.prank(customer);
        id = esc.postJob{value: 1 ether}(keccak256("c"), 10, 1000);
    }

    function test_killPaysBreakerTheBond() public {
        uint256 id = _job();
        vm.prank(translator);
        uint256 idx = esc.bond{value: 0.1 ether}(id, keccak256("rust"));
        vm.prank(validator);
        esc.accept(id, idx);
        vm.prank(validator);
        esc.kill(id, idx, breaker, keccak256("witness"));
        assertEq(breaker.balance, 0.1 ether);
        vm.expectRevert(QuenchEscrow.BadState.selector);
        esc.survive(id, idx);
    }

    function test_survivorGetsBondPlusFeeAndBuybackIsStaked() public {
        uint256 id = _job();
        vm.prank(translator);
        uint256 idx = esc.bond{value: 0.1 ether}(id, keccak256("rust"));
        vm.prank(validator);
        esc.accept(id, idx);
        vm.expectRevert(QuenchEscrow.WindowOpen.selector);
        esc.survive(id, idx);
        vm.roll(block.number + 10);
        uint256 before = translator.balance;
        esc.survive(id, idx); // permissionless
        assertEq(translator.balance - before, 0.1 ether + 0.9 ether);
        assertEq(MockStaking(address(0x805)).total(), 0.1 ether / 1e9);
    }

    function test_secondSurvivorGetsOnlyItsBondBack() public {
        uint256 id = _job();
        vm.prank(translator);
        uint256 a = esc.bond{value: 0.1 ether}(id, keccak256("a"));
        vm.prank(other);
        uint256 b = esc.bond{value: 0.1 ether}(id, keccak256("b"));
        vm.startPrank(validator);
        esc.accept(id, a);
        esc.accept(id, b);
        vm.stopPrank();
        vm.roll(block.number + 10);
        esc.survive(id, a);
        uint256 before = other.balance;
        esc.survive(id, b);
        assertEq(other.balance - before, 0.1 ether);
    }

    function test_onlyPermittedValidatorsAttest() public {
        uint256 id = _job();
        vm.prank(translator);
        uint256 idx = esc.bond{value: 0.1 ether}(id, keccak256("rust"));
        vm.prank(minerKey); // registered, but no validator permit
        vm.expectRevert(QuenchEscrow.InsufficientValidatorConsensus.selector);
        esc.accept(id, idx);
        vm.prank(breaker); // not associated with any neuron
        vm.expectRevert(QuenchEscrow.InsufficientValidatorConsensus.selector);
        esc.accept(id, idx);
    }

    function test_noKillAfterWindowAndRejectPaysCustomer() public {
        uint256 id = _job();
        vm.prank(translator);
        uint256 idx = esc.bond{value: 0.1 ether}(id, keccak256("rust"));
        vm.prank(validator);
        esc.accept(id, idx);
        vm.roll(block.number + 10);
        vm.prank(validator);
        vm.expectRevert(QuenchEscrow.WindowClosed.selector);
        esc.kill(id, idx, breaker, keccak256("late"));

        vm.prank(other);
        uint256 junk = esc.bond{value: 0.1 ether}(id, keccak256("junk"));
        uint256 before = customer.balance;
        vm.prank(validator);
        esc.reject(id, junk);
        assertEq(customer.balance - before, 0.1 ether);
    }

    function test_bondFloorAndRefund() public {
        uint256 id = _job();
        vm.prank(translator);
        vm.expectRevert(QuenchEscrow.BondTooSmall.selector);
        esc.bond{value: 0.001 ether}(id, keccak256("cheap"));
        vm.roll(block.number + 1000);
        uint256 before = customer.balance;
        esc.refund(id);
        assertEq(customer.balance - before, 1 ether);
    }
}
