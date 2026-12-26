// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {TokenUtils} from "./TokenUtils.sol";

/// @notice Minimal ownership + token-rescue base for ClearNet AMM adapters.
/// @dev Adapters are stateless routing wrappers between ClearNetSettlement and DEX pools.
///      The owner only registers which on-chain pools correspond to ClearNet pool-id hashes.
abstract contract AdapterBase {
    address public owner;

    error Unauthorized(address caller);
    error ZeroAddress();
    error InvalidPool(address pool);

    event OwnershipTransferred(address indexed previousOwner, address indexed newOwner);
    event TokenRescued(address indexed token, address indexed to, uint256 amount);

    constructor() {
        owner = msg.sender;
        emit OwnershipTransferred(address(0), msg.sender);
    }

    modifier onlyOwner() {
        if (msg.sender != owner) revert Unauthorized(msg.sender);
        _;
    }

    function transferOwnership(address newOwner) external onlyOwner {
        if (newOwner == address(0)) revert ZeroAddress();
        emit OwnershipTransferred(owner, newOwner);
        owner = newOwner;
    }

    /// @notice Recover tokens accidentally sent directly to this adapter contract.
    function rescueToken(address token, address to, uint256 amount) external onlyOwner {
        if (token == address(0) || to == address(0)) revert ZeroAddress();
        TokenUtils.safeTransfer(token, to, amount);
        emit TokenRescued(token, to, amount);
    }
}
