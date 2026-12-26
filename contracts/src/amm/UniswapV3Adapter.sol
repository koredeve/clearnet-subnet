// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IAmmAdapter} from "../ClearNetSettlement.sol";
import {AdapterBase} from "./AdapterBase.sol";
import {TokenUtils} from "./TokenUtils.sol";

interface IUniswapV3Factory {
    function getPool(address tokenA, address tokenB, uint24 fee) external view returns (address pool);
}

interface ISwapRouterV3 {
    struct ExactInputSingleParams {
        address tokenIn;
        address tokenOut;
        uint24 fee;
        address recipient;
        uint256 deadline;
        uint256 amountIn;
        uint256 amountOutMinimum;
        uint160 sqrtPriceLimitX96;
    }

    function factory() external view returns (address);

    function exactInputSingle(ExactInputSingleParams calldata params)
        external
        payable
        returns (uint256 amountOut);
}

/// @title UniswapV3Adapter
/// @notice Concrete single-pool Uniswap V3 adapter for ClearNetSettlement.
/// @dev Supports the canonical Uniswap V3 SwapRouter (`exactInputSingle` with deadline).
///      Owner registers `keccak256(bytes(problem pool_id)) => (pool, fee)`. At swap time the
///      registered pool must equal `factory.getPool(tokenIn, tokenOut, fee)`.
contract UniswapV3Adapter is IAmmAdapter, AdapterBase {
    struct PoolConfig {
        address pool;
        uint24 fee;
    }

    address public immutable router;
    address public immutable factory;

    mapping(bytes32 => PoolConfig) public poolConfig;

    error InvalidRouter(address router);
    error RouterFactoryMismatch(address expected, address actual);
    error UnknownPool(bytes32 poolIdHash);
    error PoolMismatch(bytes32 poolIdHash, address expected, address actual);
    error InvalidAmount();
    error InvalidTokenPair();
    error InsufficientOutput(uint256 received, uint256 required);

    event PoolRegistered(bytes32 indexed poolIdHash, address indexed pool, uint24 fee);

    constructor(address _router, address _factory) {
        if (_router == address(0) || _factory == address(0)) revert ZeroAddress();
        if (_router.code.length == 0) revert InvalidRouter(_router);
        address actualFactory = ISwapRouterV3(_router).factory();
        if (actualFactory != _factory) revert RouterFactoryMismatch(_factory, actualFactory);
        router = _router;
        factory = _factory;
    }

    /// @notice Bind a ClearNet pool-id hash to its Uniswap V3 pool address and fee tier.
    function setPool(bytes32 poolIdHash, address pool, uint24 fee) external onlyOwner {
        if (pool == address(0) || pool.code.length == 0) revert InvalidPool(pool);
        poolConfig[poolIdHash] = PoolConfig({pool: pool, fee: fee});
        emit PoolRegistered(poolIdHash, pool, fee);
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

        PoolConfig memory cfg = poolConfig[poolIdHash];
        if (cfg.pool == address(0)) revert UnknownPool(poolIdHash);
        address actualPool = IUniswapV3Factory(factory).getPool(tokenIn, tokenOut, cfg.fee);
        if (actualPool != cfg.pool) revert PoolMismatch(poolIdHash, cfg.pool, actualPool);

        TokenUtils.safeTransferFrom(tokenIn, msg.sender, address(this), amountIn);
        TokenUtils.safeApprove(tokenIn, router, amountIn);

        amountOut = ISwapRouterV3(router).exactInputSingle(
            ISwapRouterV3.ExactInputSingleParams({
                tokenIn: tokenIn,
                tokenOut: tokenOut,
                fee: cfg.fee,
                recipient: recipient,
                deadline: block.timestamp,
                amountIn: amountIn,
                amountOutMinimum: minAmountOut,
                sqrtPriceLimitX96: 0
            })
        );
        if (amountOut < minAmountOut) revert InsufficientOutput(amountOut, minAmountOut);

        TokenUtils.safeApprove(tokenIn, router, 0);
    }
}
