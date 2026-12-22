// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IStakingV2} from "../src/QuenchEscrow.sol";

/// Constructor for eth_call only. Its return is observation data, not runtime code.
contract V5StakeProbe {
    constructor(bytes32 stakeKey, uint256 rao, uint256 allowance) payable {
        require(block.chainid == 945 && msg.value == 0.005 ether);
        uint256 beforeStake = address(this).balance;
        uint256 start = gasleft();
        bool accepted;
        try IStakingV2(address(0x805)).addStake{gas: allowance}(stakeKey, rao, 692) {
            accepted = true;
        } catch {}
        uint256 used = start - gasleft();
        bytes memory result = abi.encode(accepted, beforeStake, address(this).balance, used);
        assembly {
            return(add(result, 32), mload(result))
        }
    }
}
