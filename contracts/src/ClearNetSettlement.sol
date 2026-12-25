// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

interface IERC20 {
    function balanceOf(address account) external view returns (uint256);
    function approve(address spender, uint256 value) external returns (bool);
    function transfer(address to, uint256 value) external returns (bool);
    function transferFrom(address from, address to, uint256 value) external returns (bool);
}

interface IAmmAdapter {
    function swap(
        bytes32 poolIdHash,
        address tokenIn,
        address tokenOut,
        uint256 amountIn,
        uint256 minAmountOut,
        address recipient
    ) external returns (uint256 amountOut);
}

/// @title ClearNetSettlement
/// @notice Atomic EIP-712 signed batch-auction escrow & CoW + AMM settlement contract.
contract ClearNetSettlement {
    bytes32 public constant EIP712_DOMAIN_TYPEHASH = keccak256(
        "EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)"
    );
    bytes32 public constant NAME_HASH = keccak256("ClearNetSettlement");
    bytes32 public constant VERSION_HASH = keccak256("1");
    bytes32 public constant INTENT_TYPEHASH = keccak256(
        "SwapIntent(address signer,address tokenIn,address tokenOut,uint256 amountIn,uint256 minAmountOut,uint256 nonce,uint256 deadline,bool allowPartial)"
    );
    uint256 private constant HALF_SECP256K1_ORDER =
        0x7FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF5D576E7357A4501DDFE92F46681B20A0;

    struct SignedIntent {
        address signer;
        address tokenIn;
        address tokenOut;
        uint256 amountIn;
        uint256 minAmountOut;
        uint256 nonce;
        uint256 deadline;
        bool allowPartial;
    }

    struct IntentFillCall {
        uint256 intentIndex;
        uint256 amountInFilled;
        uint256 amountOutReceived;
    }

    struct AmmSwapCall {
        address adapter;
        bytes32 poolIdHash;
        address tokenIn;
        address tokenOut;
        uint256 amountIn;
        uint256 expectedAmountOut;
    }

    mapping(address => mapping(uint256 => bool)) public usedNonces;
    uint256 private _locked = 1;

    error Reentrancy();
    error IntentExpired(address signer, uint256 deadline);
    error NonceAlreadyUsed(address signer, uint256 nonce);
    error InvalidSignature(address expectedSigner);
    error InvalidFillAmount(uint256 intentIndex);
    error SlippageExceeded(uint256 intentIndex, uint256 received, uint256 required);
    error AdapterShortfall(uint256 swapIndex, uint256 received, uint256 expectedOut);
    error ArrayLengthMismatch();
    error TransferFailed(address token);

    event IntentSettled(
        bytes32 indexed roundIdHash,
        address indexed signer,
        address indexed tokenIn,
        address tokenOut,
        uint256 amountInFilled,
        uint256 amountOutReceived,
        uint256 nonce
    );

    event BatchSettled(bytes32 indexed roundIdHash, uint256 fillsCount, uint256 ammSwapsCount);

    modifier nonReentrant() {
        if (_locked != 1) revert Reentrancy();
        _locked = 2;
        _;
        _locked = 1;
    }

    function DOMAIN_SEPARATOR() public view returns (bytes32) {
        return keccak256(
            abi.encode(
                EIP712_DOMAIN_TYPEHASH,
                NAME_HASH,
                VERSION_HASH,
                block.chainid,
                address(this)
            )
        );
    }

    function hashIntent(SignedIntent calldata intent) public pure returns (bytes32) {
        return keccak256(
            abi.encode(
                INTENT_TYPEHASH,
                intent.signer,
                intent.tokenIn,
                intent.tokenOut,
                intent.amountIn,
                intent.minAmountOut,
                intent.nonce,
                intent.deadline,
                intent.allowPartial
            )
        );
    }

    function hashTypedData(SignedIntent calldata intent) public view returns (bytes32) {
        return keccak256(abi.encodePacked("\x19\x01", DOMAIN_SEPARATOR(), hashIntent(intent)));
    }

    function _recoverSigner(bytes32 digest, bytes calldata signature) internal pure returns (address) {
        if (signature.length != 65) return address(0);
        bytes32 r;
        bytes32 s;
        uint8 v;
        assembly {
            r := calldataload(signature.offset)
            s := calldataload(add(signature.offset, 32))
            v := byte(0, calldataload(add(signature.offset, 64)))
        }
        if (uint256(s) > HALF_SECP256K1_ORDER) return address(0);
        if (v < 27) v += 27;
        if (v != 27 && v != 28) return address(0);
        return ecrecover(digest, v, r, s);
    }

    function _safeTransferFrom(address token, address from, address to, uint256 amount) internal {
        if (!IERC20(token).transferFrom(from, to, amount)) revert TransferFailed(token);
    }

    function _safeTransfer(address token, address to, uint256 amount) internal {
        if (!IERC20(token).transfer(to, amount)) revert TransferFailed(token);
    }

    function _safeApprove(address token, address spender, uint256 amount) internal {
        if (!IERC20(token).approve(spender, amount)) revert TransferFailed(token);
    }

    function settleBatch(
        bytes32 roundIdHash,
        SignedIntent[] calldata intents,
        bytes[] calldata signatures,
        IntentFillCall[] calldata fills,
        AmmSwapCall[] calldata ammSwaps
    ) external nonReentrant {
        if (intents.length != signatures.length || fills.length == 0) {
            revert ArrayLengthMismatch();
        }

        // 1. Validate signatures, nonces, deadlines, limit prices, and pull input escrow
        for (uint256 i = 0; i < fills.length; ++i) {
            IntentFillCall calldata fill = fills[i];
            if (fill.intentIndex >= intents.length) revert ArrayLengthMismatch();
            SignedIntent calldata intent = intents[fill.intentIndex];

            if (block.timestamp > intent.deadline) {
                revert IntentExpired(intent.signer, intent.deadline);
            }
            if (usedNonces[intent.signer][intent.nonce]) {
                revert NonceAlreadyUsed(intent.signer, intent.nonce);
            }
            usedNonces[intent.signer][intent.nonce] = true;

            bytes32 digest = hashTypedData(intent);
            address recovered = _recoverSigner(digest, signatures[fill.intentIndex]);
            if (intent.signer == address(0) || recovered != intent.signer) {
                revert InvalidSignature(intent.signer);
            }

            if (fill.amountInFilled == 0 || fill.amountInFilled > intent.amountIn) {
                revert InvalidFillAmount(fill.intentIndex);
            }
            if (!intent.allowPartial && fill.amountInFilled != intent.amountIn) {
                revert InvalidFillAmount(fill.intentIndex);
            }
            // Cross-multiplied slippage check: amountOutReceived * amountIn >= minAmountOut * amountInFilled
            if (fill.amountOutReceived * intent.amountIn < intent.minAmountOut * fill.amountInFilled) {
                revert SlippageExceeded(
                    fill.intentIndex,
                    fill.amountOutReceived,
                    (intent.minAmountOut * fill.amountInFilled) / intent.amountIn
                );
            }

            _safeTransferFrom(intent.tokenIn, intent.signer, address(this), fill.amountInFilled);
        }

        // 2. Execute routed AMM legs against escrow balance and assert minimum delivery
        for (uint256 j = 0; j < ammSwaps.length; ++j) {
            AmmSwapCall calldata leg = ammSwaps[j];
            if (leg.adapter == address(0)) revert InvalidSignature(address(0));
            uint256 beforeBal = IERC20(leg.tokenOut).balanceOf(address(this));
            _safeApprove(leg.tokenIn, leg.adapter, leg.amountIn);
            IAmmAdapter(leg.adapter).swap(
                leg.poolIdHash,
                leg.tokenIn,
                leg.tokenOut,
                leg.amountIn,
                leg.expectedAmountOut,
                address(this)
            );
            _safeApprove(leg.tokenIn, leg.adapter, 0);
            uint256 afterBal = IERC20(leg.tokenOut).balanceOf(address(this));
            uint256 delta = afterBal >= beforeBal ? (afterBal - beforeBal) : 0;
            if (delta < leg.expectedAmountOut) {
                revert AdapterShortfall(j, delta, leg.expectedAmountOut);
            }
        }

        // 3. Deliver output tokens to intent signers (atomic solvency across CoW + AMM escrow)
        for (uint256 i = 0; i < fills.length; ++i) {
            IntentFillCall calldata fill = fills[i];
            SignedIntent calldata intent = intents[fill.intentIndex];
            if (fill.amountOutReceived > 0) {
                _safeTransfer(intent.tokenOut, intent.signer, fill.amountOutReceived);
            }
            emit IntentSettled(
                roundIdHash,
                intent.signer,
                intent.tokenIn,
                intent.tokenOut,
                fill.amountInFilled,
                fill.amountOutReceived,
                intent.nonce
            );
        }

        emit BatchSettled(roundIdHash, fills.length, ammSwaps.length);
    }
}
