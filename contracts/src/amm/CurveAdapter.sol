// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IAmmAdapter} from "../ClearNetSettlement.sol";
import {AdapterBase} from "./AdapterBase.sol";
import {TokenUtils} from "./TokenUtils.sol";

interface ICurvePoolCoins {
    function coins(uint256 index) external view returns (address);
}

/// @title CurveAdapter
/// @notice Concrete Curve StableSwap adapter for ClearNetSettlement.
/// @dev Supports standard int128-index StableSwap pools with either:
///      - `exchange(int128,int128,uint256,uint256)` (classic 3pool-style, output to caller), or
///      - `exchange(int128,int128,uint256,uint256,address)` (receiver-aware pools).
///      Owner registers `keccak256(bytes(problem pool_id)) => Curve pool address`.
contract CurveAdapter is IAmmAdapter, AdapterBase {
    uint256 private constant MAX_COINS = 8;
    bytes4 private constant EXCHANGE_4_SELECTOR =
        bytes4(keccak256("exchange(int128,int128,uint256,uint256)"));
    bytes4 private constant EXCHANGE_5_SELECTOR =
        bytes4(keccak256("exchange(int128,int128,uint256,uint256,address)"));

    mapping(bytes32 => address) public poolByHash;

    error UnknownPool(bytes32 poolIdHash);
    error TokenNotInPool(address pool, address token);
    error InvalidAmount();
    error InvalidTokenPair();
    error InsufficientOutput(uint256 received, uint256 required);

    event PoolRegistered(bytes32 indexed poolIdHash, address indexed pool);

    /// @notice Bind a ClearNet pool-id hash to its Curve StableSwap pool address.
    function setPool(bytes32 poolIdHash, address pool) external onlyOwner {
        if (pool == address(0) || pool.code.length == 0) revert InvalidPool(pool);
        poolByHash[poolIdHash] = pool;
        emit PoolRegistered(poolIdHash, pool);
    }

    function _findCoin(address pool, address token) internal view returns (int128) {
        for (uint256 i = 0; i < MAX_COINS; ++i) {
            (bool ok, bytes memory ret) = pool.staticcall(
                abi.encodeWithSelector(ICurvePoolCoins.coins.selector, i)
            );
            if (!ok || ret.length < 32) break;
            address coin = abi.decode(ret, (address));
            if (coin == address(0)) break;
            if (coin == token) return int128(int256(i));
        }
        revert TokenNotInPool(pool, token);
    }

    /// @inheritdoc IAmmAdapter
    function swap(
        bytes32 poolIdHash,
        address tokenIn,
        address tokenOut,
        uint256 amountIn,
        uint256 minAmountOut,
        address recipient
    ) external override returns (uint256 amountOut) {
        if (amountIn == 0) revert InvalidAmount();
        if (tokenIn == address(0) || tokenOut == address(0) || tokenIn == tokenOut) {
            revert InvalidTokenPair();
        }
        if (recipient == address(0)) revert ZeroAddress();

        address pool = poolByHash[poolIdHash];
        if (pool == address(0)) revert UnknownPool(poolIdHash);

        int128 i = _findCoin(pool, tokenIn);
        int128 j = _findCoin(pool, tokenOut);

        TokenUtils.safeTransferFrom(tokenIn, msg.sender, address(this), amountIn);
        TokenUtils.safeApprove(tokenIn, pool, amountIn);

        uint256 adapterBefore = TokenUtils.balanceOf(tokenOut, address(this));
        uint256 recipientBefore = TokenUtils.balanceOf(tokenOut, recipient);

        (bool ok, bytes memory ret) = pool.call(
            abi.encodeWithSelector(EXCHANGE_4_SELECTOR, i, j, amountIn, minAmountOut)
        );
        if (ok) {
            // Classic pool sends tokenOut to msg.sender (this adapter); forward exact delta.
            uint256 adapterAfter = TokenUtils.balanceOf(tokenOut, address(this));
            amountOut = adapterAfter > adapterBefore ? adapterAfter - adapterBefore : 0;
            if (amountOut < minAmountOut) revert InsufficientOutput(amountOut, minAmountOut);
            if (amountOut > 0) {
                TokenUtils.safeTransfer(tokenOut, recipient, amountOut);
            }
        } else {
            // Receiver-aware pools send output directly to `recipient`.
            (ok, ret) = pool.call(
                abi.encodeWithSelector(
                    EXCHANGE_5_SELECTOR,
                    i,
                    j,
                    amountIn,
                    minAmountOut,
                    recipient
                )
            );
            if (!ok) {
                assembly {
                    revert(add(ret, 32), mload(ret))
                }
            }
            uint256 recipientAfter = TokenUtils.balanceOf(tokenOut, recipient);
            amountOut = recipientAfter > recipientBefore ? recipientAfter - recipientBefore : 0;
            if (amountOut < minAmountOut) revert InsufficientOutput(amountOut, minAmountOut);
        }

        TokenUtils.safeApprove(tokenIn, pool, 0);
    }
}
