// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {QuenchEscrowV5Test} from "./QuenchEscrowV5.t.sol";

/// Test double for a staking endpoint that consumes all gas supplied to it.
contract UnavailableStake {
    function addStake(bytes32, uint256, uint256) external payable {
        assembly {
            invalid()
        }
    }
}

contract BoundedStakeTest is QuenchEscrowV5Test {
    function testLimitedCloseWithUnavailableStake() public {
        vm.etch(address(0x805), address(new UnavailableStake()).code);
        open(3, FEE, false);
        accept(0, 0, 7, modules(3));
        vm.roll(deadline + 74);
        cover(0, 0, 7);
        vm.roll(deadline + 79);
        bool expected = vm.envBool("QUENCH_BOUNDED_STAKE");
        (bool ok,) = address(e).call{gas: 500_000}(abi.encodeCall(e.close, (0, 7)));
        assertEq(ok, expected);
        if (ok) {
            assertEq(e.claimable(miner), 27 ether);
            assertEq(e.claimable(a), 3 ether);
            assertEq(e.claimable(b), 3 ether);
            vm.prank(miner);
            e.withdraw();
            vm.prank(a);
            e.withdraw();
            vm.prank(b);
            e.withdraw();
            assertEq(address(e).balance, 0);
        } else {
            assertEq(e.claimable(miner), 0);
            assertEq(address(e).balance, 33 ether);
        }
    }
}
