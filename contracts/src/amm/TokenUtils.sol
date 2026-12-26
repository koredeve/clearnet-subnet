// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @dev Low-level ERC-20 helpers that tolerate both standard bool-returning tokens
/// and no-return tokens (e.g. USDT-style `approve`/`transfer`/`transferFrom`).
library TokenUtils {
    error TokenCallFailed(address token);

    bytes4 private constant TRANSFER_SELECTOR = 0xa9059cbb; // transfer(address,uint256)
    bytes4 private constant TRANSFER_FROM_SELECTOR = 0x23b872dd; // transferFrom(address,address,uint256)
    bytes4 private constant APPROVE_SELECTOR = 0x095ea7b3; // approve(address,uint256)
    bytes4 private constant BALANCE_OF_SELECTOR = 0x70a08231; // balanceOf(address)

    function _callToken(address token, bytes memory data) internal {
        if (token.code.length == 0) revert TokenCallFailed(token);
        (bool ok, bytes memory ret) = token.call(data);
        if (!ok) revert TokenCallFailed(token);
        if (ret.length > 0) {
            if (ret.length < 32 || !abi.decode(ret, (bool))) revert TokenCallFailed(token);
        }
    }

    function safeTransfer(address token, address to, uint256 amount) internal {
        _callToken(token, abi.encodeWithSelector(TRANSFER_SELECTOR, to, amount));
    }

    function safeTransferFrom(address token, address from, address to, uint256 amount) internal {
        _callToken(token, abi.encodeWithSelector(TRANSFER_FROM_SELECTOR, from, to, amount));
    }

    /// @notice Reset to zero first, then approve the exact amount (non-standard token compatible).
    function safeApprove(address token, address spender, uint256 amount) internal {
        _callToken(token, abi.encodeWithSelector(APPROVE_SELECTOR, spender, 0));
        if (amount > 0) {
            _callToken(token, abi.encodeWithSelector(APPROVE_SELECTOR, spender, amount));
        }
    }

    function balanceOf(address token, address account) internal view returns (uint256 balance) {
        if (token.code.length == 0) revert TokenCallFailed(token);
        (bool ok, bytes memory ret) = token.staticcall(
            abi.encodeWithSelector(BALANCE_OF_SELECTOR, account)
        );
        if (!ok || ret.length < 32) revert TokenCallFailed(token);
        balance = abi.decode(ret, (uint256));
    }
}
