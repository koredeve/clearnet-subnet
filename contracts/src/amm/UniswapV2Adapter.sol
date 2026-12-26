// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IAmmAdapter} from "../ClearNetSettlement.sol";
import {AdapterBase} from "./AdapterBase.sol";
import {TokenUtils} from "./TokenUtils.sol";

interface IUniswapV2Factory {
    function getPair(address tokenA, address tokenB) external view returns (address pair);
}

interface IUniswapV2Router02 {
    function factory() external view returns (address);
    function swapExactTokensForTokens(
        uint256 amountIn,
        uint256 amountOutMin,
        address[] calldata path,
        address to,
        uint256 deadline
    ) external returns (uint256[] memory amounts);
}

/// @title UniswapV2Adapter
/// @notice Concrete single-hop Uniswap V2 adapter for ClearNetSettlement.
/// @dev Owner registers `keccak256(bytes(problem pool_id)) => Uniswap V2 pair`. At swap time
///      the registered pair must match `factory.getPair(tokenIn, tokenOut)`, so a batch
///      attested for one pool cannot silently route through a different pair.
contract UniswapV2Adapter is IAmmAdapter, AdapterBase {
    address public immutable router;
    address public immutable factory;

    mapping(bytes32 => address) public poolByHash;

    error InvalidRouter(address router);
    error RouterFactoryMismatch(address expected, address actual);
    error UnknownPool(bytes32 poolIdHash);
    error PoolMismatch(bytes32 poolIdHash, address expected, address actual);
    error InvalidAmount();
    error InvalidTokenPair();
    error InvalidAmounts();
    error InsufficientOutput(uint256 received, uint256 required);

    event PoolRegistered(bytes32 indexed poolIdHash, address indexed pair);

    constructor(address _router, address _factory) {
        if (_router == address(0) || _factory == address(0)) revert ZeroAddress();
        if (_router.code.length == 0) revert InvalidRouter(_router);
        address actualFactory = IUniswapV2Router02(_router).factory();
        if (actualFactory != _factory) revert RouterFactoryMismatch(_factory, actualFactory);
        router = _router;
        factory = _factory;
    }

    /// @notice Bind a ClearNet pool-id hash to its canonical Uniswap V2 pair address.
    function setPool(bytes32 poolIdHash, address pair) external onlyOwner {
        if (pair == address(0) || pair.code.length == 0) revert InvalidPool(pair);
        poolByHash[poolIdHash] = pair;
        emit PoolRegistered(poolIdHash, pair);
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

        address registeredPair = poolByHash[poolIdHash];
        if (registeredPair == address(0)) revert UnknownPool(poolIdHash);
        address actualPair = IUniswapV2Factory(factory).getPair(tokenIn, tokenOut);
        if (actualPair != registeredPair) {
            revert PoolMismatch(poolIdHash, registeredPair, actualPair);
        }

        TokenUtils.safeTransferFrom(tokenIn, msg.sender, address(this), amountIn);
        TokenUtils.safeApprove(tokenIn, router, amountIn);

        address[] memory path = new address[](2);
        path[0] = tokenIn;
        path[1] = tokenOut;
        uint256[] memory amounts = IUniswapV2Router02(router).swapExactTokensForTokens(
            amountIn,
            minAmountOut,
            path,
            recipient,
            block.timestamp
        );
        if (amounts.length != 2) revert InvalidAmounts();
        amountOut = amounts[1];
        if (amountOut < minAmountOut) revert InsufficientOutput(amountOut, minAmountOut);

        TokenUtils.safeApprove(tokenIn, router, 0);
    }
}
