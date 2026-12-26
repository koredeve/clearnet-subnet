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
/// @dev Settlement is permissionless to submit, but the exact batch (round id, intents,
///      fills and AMM legs) must carry an EIP-712 attestation from the owner-appointed
///      attester (the ClearNet validator). The attester binds every amount, pool, adapter
///      and recipient slot, so callers cannot substitute a different fill schedule or
///      redirect surplus/escrow. Each batch must also be self-funded: pre-existing token
///      balances held by this contract can never decrease during a settlement.
contract ClearNetSettlement {
    bytes32 public constant EIP712_DOMAIN_TYPEHASH = keccak256(
        "EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)"
    );
    bytes32 public constant NAME_HASH = keccak256("ClearNetSettlement");
    bytes32 public constant VERSION_HASH = keccak256("1");
    bytes32 public constant INTENT_TYPEHASH = keccak256(
        "SwapIntent(address signer,address tokenIn,address tokenOut,uint256 amountIn,uint256 minAmountOut,uint256 nonce,uint256 deadline,bool allowPartial)"
    );
    bytes32 public constant SETTLEMENT_APPROVAL_TYPEHASH = keccak256(
        "SettlementApproval(bytes32 roundIdHash,bytes32 intentsHash,bytes32 fillsHash,bytes32 ammSwapsHash)"
    );
    bytes32 public constant INTENTS_HASH_SEED = keccak256("ClearNetSettlement.Intents.v1");
    bytes32 public constant FILLS_HASH_SEED = keccak256("ClearNetSettlement.Fills.v1");
    bytes32 public constant SWAPS_HASH_SEED = keccak256("ClearNetSettlement.Swaps.v1");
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

    address public owner;
    address public attester;

    error Reentrancy();
    error Unauthorized(address caller);
    error ZeroAddress();
    error InvalidAttester(address attester);
    error InvalidAttestation(address recovered, address expected);
    error IntentExpired(address signer, uint256 deadline);
    error NonceAlreadyUsed(address signer, uint256 nonce);
    error InvalidSignature(address expectedSigner);
    error InvalidFillAmount(uint256 intentIndex);
    error SlippageExceeded(uint256 intentIndex, uint256 received, uint256 required);
    error AdapterShortfall(uint256 swapIndex, uint256 received, uint256 expectedOut);
    error ArrayLengthMismatch();
    error TransferFailed(address token);
    error BatchNotSelfFunded(address token, uint256 balanceBefore, uint256 balanceAfter);

    event IntentSettled(
        bytes32 indexed roundIdHash,
        address indexed signer,
        address indexed tokenIn,
        address tokenOut,
        uint256 amountInFilled,
        uint256 amountOutReceived,
        uint256 nonce
    );

    event BatchSettled(
        bytes32 indexed roundIdHash,
        bytes32 indexed settlementDigest,
        uint256 fillsCount,
        uint256 ammSwapsCount
    );
    event AttesterUpdated(address indexed previousAttester, address indexed newAttester);
    event TokenRescued(address indexed token, address indexed to, uint256 amount);

    modifier nonReentrant() {
        if (_locked != 1) revert Reentrancy();
        _locked = 2;
        _;
        _locked = 1;
    }

    constructor(address initialAttester) {
        if (initialAttester == address(0)) revert InvalidAttester(address(0));
        owner = msg.sender;
        attester = initialAttester;
    }

    function setAttester(address newAttester) external {
        if (msg.sender != owner) revert Unauthorized(msg.sender);
        if (newAttester == address(0)) revert InvalidAttester(address(0));
        address previous = attester;
        attester = newAttester;
        emit AttesterUpdated(previous, newAttester);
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

    /// @notice Sequential hash over every intent in order (binds array length and contents).
    function hashIntents(SignedIntent[] calldata intents) public pure returns (bytes32 h) {
        h = INTENTS_HASH_SEED;
        for (uint256 i = 0; i < intents.length; ++i) {
            SignedIntent calldata it = intents[i];
            h = keccak256(
                abi.encode(
                    h,
                    i,
                    it.signer,
                    it.tokenIn,
                    it.tokenOut,
                    it.amountIn,
                    it.minAmountOut,
                    it.nonce,
                    it.deadline,
                    it.allowPartial
                )
            );
        }
    }

    /// @notice Sequential hash over every fill in order (binds executed output amounts).
    function hashFills(IntentFillCall[] calldata fills) public pure returns (bytes32 h) {
        h = FILLS_HASH_SEED;
        for (uint256 i = 0; i < fills.length; ++i) {
            IntentFillCall calldata f = fills[i];
            h = keccak256(
                abi.encode(h, i, f.intentIndex, f.amountInFilled, f.amountOutReceived)
            );
        }
    }

    /// @notice Sequential hash over every AMM leg in order (binds pool/adapter/amounts).
    function hashSwaps(AmmSwapCall[] calldata ammSwaps) public pure returns (bytes32 h) {
        h = SWAPS_HASH_SEED;
        for (uint256 i = 0; i < ammSwaps.length; ++i) {
            AmmSwapCall calldata s = ammSwaps[i];
            h = keccak256(
                abi.encode(
                    h,
                    i,
                    s.adapter,
                    s.poolIdHash,
                    s.tokenIn,
                    s.tokenOut,
                    s.amountIn,
                    s.expectedAmountOut
                )
            );
        }
    }

    /// @notice EIP-712 digest the attester signs to authorize one exact settlement batch.
    function settlementDigest(
        bytes32 roundIdHash,
        SignedIntent[] calldata intents,
        IntentFillCall[] calldata fills,
        AmmSwapCall[] calldata ammSwaps
    ) public view returns (bytes32) {
        bytes32 structHash = keccak256(
            abi.encode(
                SETTLEMENT_APPROVAL_TYPEHASH,
                roundIdHash,
                hashIntents(intents),
                hashFills(fills),
                hashSwaps(ammSwaps)
            )
        );
        return keccak256(abi.encodePacked("\x19\x01", DOMAIN_SEPARATOR(), structHash));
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

    function _callToken(address token, bytes memory data) internal {
        if (token.code.length == 0) revert TransferFailed(token);
        (bool ok, bytes memory ret) = token.call(data);
        if (!ok) revert TransferFailed(token);
        if (ret.length > 0) {
            if (ret.length < 32 || !abi.decode(ret, (bool))) revert TransferFailed(token);
        }
    }

    function _safeTransferFrom(address token, address from, address to, uint256 amount) internal {
        _callToken(token, abi.encodeWithSelector(IERC20.transferFrom.selector, from, to, amount));
    }

    function _safeTransfer(address token, address to, uint256 amount) internal {
        _callToken(token, abi.encodeWithSelector(IERC20.transfer.selector, to, amount));
    }

    function _safeApprove(address token, address spender, uint256 amount) internal {
        // Reset first for non-standard tokens (e.g. USDT) that require zero before nonzero.
        _callToken(token, abi.encodeWithSelector(IERC20.approve.selector, spender, 0));
        if (amount > 0) {
            _callToken(token, abi.encodeWithSelector(IERC20.approve.selector, spender, amount));
        }
    }

    function _appendUnique(address[] memory arr, uint256 count, address token)
        internal
        pure
        returns (uint256)
    {
        if (token == address(0)) return count;
        for (uint256 i = 0; i < count; ++i) {
            if (arr[i] == token) return count;
        }
        arr[count] = token;
        return count + 1;
    }

    function _collectTokens(
        SignedIntent[] calldata intents,
        AmmSwapCall[] calldata ammSwaps
    ) internal pure returns (address[] memory tokens) {
        address[] memory tmp = new address[](intents.length * 2 + ammSwaps.length * 2);
        uint256 count = 0;
        for (uint256 i = 0; i < intents.length; ++i) {
            count = _appendUnique(tmp, count, intents[i].tokenIn);
            count = _appendUnique(tmp, count, intents[i].tokenOut);
        }
        for (uint256 j = 0; j < ammSwaps.length; ++j) {
            count = _appendUnique(tmp, count, ammSwaps[j].tokenIn);
            count = _appendUnique(tmp, count, ammSwaps[j].tokenOut);
        }
        assembly {
            mstore(tmp, count)
        }
        return tmp;
    }

    /// @notice Rescue tokens accidentally transferred to this contract outside a batch.
    /// @dev Cannot be used to spend batch escrow (settlement is atomic and self-funded).
    function rescueToken(address token, address to, uint256 amount) external nonReentrant {
        if (msg.sender != owner) revert Unauthorized(msg.sender);
        if (token == address(0) || to == address(0)) revert ZeroAddress();
        _safeTransfer(token, to, amount);
        emit TokenRescued(token, to, amount);
    }

    function _snapshotBalances(address[] memory tokens)
        internal
        view
        returns (uint256[] memory balances)
    {
        balances = new uint256[](tokens.length);
        for (uint256 t = 0; t < tokens.length; ++t) {
            balances[t] = IERC20(tokens[t]).balanceOf(address(this));
        }
    }

    function _validateAndPullFills(
        SignedIntent[] calldata intents,
        bytes[] calldata signatures,
        IntentFillCall[] calldata fills
    ) internal {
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

            {
                bytes32 intentDigest = hashTypedData(intent);
                address recovered = _recoverSigner(intentDigest, signatures[fill.intentIndex]);
                if (intent.signer == address(0) || recovered != intent.signer) {
                    revert InvalidSignature(intent.signer);
                }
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
    }

    function _executeAmmSwaps(AmmSwapCall[] calldata ammSwaps) internal {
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
    }

    function _deliverFills(
        bytes32 roundIdHash,
        SignedIntent[] calldata intents,
        IntentFillCall[] calldata fills
    ) internal {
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
    }

    function _assertSelfFunded(address[] memory tokens, uint256[] memory balancesBefore) internal view {
        for (uint256 t = 0; t < tokens.length; ++t) {
            uint256 balanceAfter = IERC20(tokens[t]).balanceOf(address(this));
            if (balanceAfter < balancesBefore[t]) {
                revert BatchNotSelfFunded(tokens[t], balancesBefore[t], balanceAfter);
            }
        }
    }

    function settleBatch(
        bytes32 roundIdHash,
        SignedIntent[] calldata intents,
        bytes[] calldata signatures,
        IntentFillCall[] calldata fills,
        AmmSwapCall[] calldata ammSwaps,
        bytes calldata attestation
    ) external nonReentrant {
        if (intents.length != signatures.length || fills.length == 0) {
            revert ArrayLengthMismatch();
        }

        // 0. Attester must have authorized this exact (round, intents, fills, swaps) batch.
        bytes32 digest = settlementDigest(roundIdHash, intents, fills, ammSwaps);
        address recoveredAttester = _recoverSigner(digest, attestation);
        if (recoveredAttester == address(0) || recoveredAttester != attester) {
            revert InvalidAttestation(recoveredAttester, attester);
        }

        // 1. Record pre-existing token balances so a batch can never spend stranded funds.
        address[] memory tokens = _collectTokens(intents, ammSwaps);
        uint256[] memory balancesBefore = _snapshotBalances(tokens);

        // 2. Validate signatures, nonces, deadlines, limit prices, and pull input escrow
        _validateAndPullFills(intents, signatures, fills);

        // 3. Execute routed AMM legs against escrow balance and assert minimum delivery
        _executeAmmSwaps(ammSwaps);

        // 4. Deliver output tokens to intent signers (atomic solvency across CoW + AMM escrow)
        _deliverFills(roundIdHash, intents, fills);

        // 5. Batch must be self-funded: no pre-existing balance of any touched token may shrink.
        _assertSelfFunded(tokens, balancesBefore);

        emit BatchSettled(roundIdHash, digest, fills.length, ammSwaps.length);
    }
}
