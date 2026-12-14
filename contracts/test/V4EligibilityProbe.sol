// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {QuenchEscrowV4} from "../src/QuenchEscrowV4.sol";

/// Constructor-only probe for eth_call. Never broadcast this init code.
contract V4EligibilityProbe {
    constructor(address translator, address breaker, address voterA, address voterB) {
        QuenchEscrowV4 escrow = new QuenchEscrowV4(692, 0.01 ether, bytes32(uint256(1)), 2);
        uint16 t = escrow.minerUid(translator, 1);
        uint16 b = escrow.minerUid(breaker, 2);
        uint16 a = escrow.validatorUid(voterA);
        uint16 v = escrow.validatorUid(voterB);
        require(t != b && a != v && t != a && t != v && b != a && b != v, "role conflict");
        try escrow.minerUid(translator, 2) { revert("wrong breaker"); } catch {}
        try escrow.minerUid(breaker, 1) { revert("wrong translator"); } catch {}
        try escrow.validatorUid(translator) { revert("translator votes"); } catch {}
        try escrow.validatorUid(breaker) { revert("breaker votes"); } catch {}
        bytes memory result = abi.encode(t, b, a, v);
        assembly {
            return(add(result, 32), mload(result))
        }
    }
}
