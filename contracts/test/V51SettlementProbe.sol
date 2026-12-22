// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {QuenchEscrowV51} from "../src/QuenchEscrowV51.sol";

/// Synthetic post-review fixture for eth_call only. The inherited settlement logic is unchanged.
contract V51ReadyBatch is QuenchEscrowV51 {
    constructor(bytes32 key) payable QuenchEscrowV51(692, 0.01 ether, key, 2, 2_100_000) {
        // Six earlier batches reserved 300,000 rao apiece. Their miners have withdrawn.
        pendingStakeWei = 0.0018 ether;
        batches.push(Batch(address(20), 1, 3, 1, 0.001 ether, 12, 16, 0, 7, bytes32(uint256(1))));
        bonds[0][0] = Bond(address(30), 7, 7, true, bytes32(uint256(2)));
        address[] memory payees = new address[](2);
        payees[0] = address(41);
        payees[1] = address(42);
        groups[0].push(Group(7, 0, payees));
    }
}

/// Run a close and flush against the actual testnet precompile without committing any state.
contract V51SettlementProbe {
    constructor(bytes32 key) payable {
        require(block.chainid == 945 && msg.value == 0.034802 ether);
        V51ReadyBatch candidate = new V51ReadyBatch{value: 0.034801 ether}(key);
        uint256 beforeClose = gasleft();
        candidate.close{gas: 500_000}(0, 7);
        uint256 closeGas = beforeClose - gasleft();
        uint256 pending = candidate.pendingStakeWei();
        uint256 beforeStake = address(candidate).balance;
        uint256 beforeFlush = gasleft();
        candidate.flushStake{gas: 400_000}();
        uint256 flushGas = beforeFlush - gasleft();
        bytes memory result = abi.encode(
            closeGas,
            flushGas,
            pending,
            candidate.pendingStakeWei(),
            beforeStake - address(candidate).balance,
            candidate.claimable(address(30)),
            candidate.claimable(address(41)),
            candidate.claimable(address(42))
        );
        assembly {
            return(add(result, 32), mload(result))
        }
    }
}
