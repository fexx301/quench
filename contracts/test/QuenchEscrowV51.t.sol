// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {QuenchEscrowV5Test} from "./QuenchEscrowV5.t.sol";
import {QuenchEscrowV5} from "../src/QuenchEscrowV5.sol";
import {QuenchEscrowV51} from "../src/QuenchEscrowV51.sol";
import {DebitStake} from "./QuenchEscrowV4.t.sol";
import {MockStaking} from "./QuenchEscrow.t.sol";

import {Test} from "forge-std/Test.sol";

contract PartialStake is Test {
    receive() external payable {}

    function addStake(bytes32, uint256 amount, uint256) external payable {
        // A real EVM value transfer participates in rollback. vm.deal does not.
        vm.prank(msg.sender);
        (bool sent,) = payable(address(this)).call{value: (amount / 2) * 1e9}("");
        require(sent);
    }
}

contract QuenchEscrowV51Test is QuenchEscrowV5Test {
    QuenchEscrowV51 candidate;
    uint64 constant FLOOR = 2_100_000;
    uint256 constant PRICE = 0.001 ether;
    address constant STAKE = address(0x805);

    function setUp() public override {
        super.setUp();
        candidate = new QuenchEscrowV51(692, BOND, C, 2, FLOOR);
        // Reuse all V5 interaction tests via unchanged method selectors.
        e = QuenchEscrowV5(address(candidate));
    }

    function pendingStake() internal view override returns (uint256) {
        return candidate.pendingStakeWei();
    }

    function settleThree() private {
        uint256 id = open(3, PRICE, false);
        accept(id, 0, 7, modules(3));
        vm.roll(deadline + 74);
        cover(id, 0, 7);
        vm.roll(deadline + 79);
        e.close{gas: 500_000}(id, 7);
    }

    function testSevenBatchesAndSeparateFlush() public {
        for (uint256 i = 1; i <= 7; i++) {
            settleThree();
            assertEq(pendingStake(), i * 0.0003 ether);
            assertEq(DebitStake(STAKE).total(), 0);
            assertEq(e.claimable(miner), 3 * BOND + 0.0021 ether);
            assertEq(e.claimable(a), 0.0003 ether);
            assertEq(e.claimable(b), 0.0003 ether);
            vm.prank(miner);
            e.withdraw();
            vm.prank(a);
            e.withdraw();
            vm.prank(b);
            e.withdraw();
            assertEq(address(e).balance, pendingStake());
            if (i < 7) {
                vm.expectRevert(QuenchEscrowV51.BelowStakeFloor.selector);
                candidate.flushStake();
            }
        }
        vm.prank(address(100));
        candidate.flushStake();
        assertEq(pendingStake(), 0);
        assertEq(DebitStake(STAKE).total(), FLOOR);
        assertEq(address(e).balance, 0);
        vm.expectRevert(QuenchEscrowV51.BelowStakeFloor.selector);
        candidate.flushStake();
    }

    function testCloseSurvivesFailedStakeAndCanRetry() public {
        vm.etch(STAKE, hex"fe"); // local fixture consumes its entire allowance
        open(3, FEE, false);
        accept(0, 0, 7, modules(3));
        vm.roll(deadline + 74);
        cover(0, 0, 7);
        vm.roll(deadline + 79);
        e.close{gas: 500_000}(0, 7);
        vm.expectRevert(QuenchEscrowV51.StakeNotDebited.selector);
        candidate.flushStake{gas: 400_000}();
        assertEq(pendingStake(), 3 ether);
        vm.prank(miner);
        e.withdraw();
        assertEq(e.claimable(miner), 0);
        assertEq(address(e).balance, 9 ether);
        vm.etch(STAKE, address(new DebitStake()).code);
        candidate.flushStake();
        assertEq(address(e).balance, 6 ether);
        assertEq(pendingStake(), 0);
    }

    function testNoOpAndOptionalTopUp() public {
        settleThree();
        uint256 before = customer.balance;
        vm.startPrank(customer);
        vm.expectRevert(QuenchEscrowV51.BelowStakeFloor.selector);
        candidate.flushStake{value: 0.0019 ether}();
        vm.etch(STAKE, address(new MockStaking()).code);
        vm.expectRevert(QuenchEscrowV51.StakeNotDebited.selector);
        candidate.flushStake{value: 0.0018 ether}();
        assertEq(customer.balance, before);
        assertEq(pendingStake(), 0.0003 ether);
        assertEq(address(e).balance, 3 * (PRICE + BOND));
        vm.etch(STAKE, address(new DebitStake()).code);
        candidate.flushStake{value: 0.0018 ether}();
        vm.stopPrank();
        assertEq(pendingStake(), 0);
        assertEq(customer.balance, before - 0.0018 ether);
        assertEq(address(e).balance, 3 * BOND + 0.0027 ether);
    }

    function testPartialDebitRollsBack() public {
        settleThree();
        vm.etch(STAKE, address(new PartialStake()).code);
        vm.expectCall(STAKE, 0.00105 ether, hex"");
        vm.expectRevert(QuenchEscrowV51.StakeNotDebited.selector);
        candidate.flushStake{value: 0.0018 ether}();
        assertEq(pendingStake(), 0.0003 ether);
        assertEq(address(e).balance, 3 * (PRICE + BOND));
    }

    function testFuzzSplitCloseQueue(uint96 amount) public {
        uint256 fee = bound(amount, 1, 10 ether);
        open(3, fee, false);
        accept(0, 0, 7, modules(3));
        vm.roll(deadline + 79);
        e.close(0, 1);
        e.close(0, 6);
        uint256 unit = fee / 10 / 1e9;
        assertEq(pendingStake(), unit * 3 * 1e9);
        assertEq(e.claimable(customer), (fee / 5) * 3);
        assertEq(e.claimable(customer) + e.claimable(miner) + pendingStake(), 3 * (fee + BOND));
    }
}
