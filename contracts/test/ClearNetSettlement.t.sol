// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {ClearNetSettlement, IERC20, IAmmAdapter} from "../src/ClearNetSettlement.sol";

interface Vm {
    function addr(uint256 privateKey) external returns (address);
    function sign(uint256 privateKey, bytes32 digest) external returns (uint8 v, bytes32 r, bytes32 s);
    function prank(address caller) external;
    function startPrank(address caller) external;
    function stopPrank() external;
    function warp(uint256 newTimestamp) external;
    function chainId(uint256 newChainId) external;
    function etch(address target, bytes calldata runtimeBytecode) external;
    function expectRevert(bytes calldata revertData) external;
    function expectRevert(bytes4 selector) external;
    function expectRevert() external;
}

contract MockERC20 is IERC20 {
    string public name;
    mapping(address => uint256) public override balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;

    constructor(string memory _name) {
        name = _name;
    }

    function mint(address to, uint256 amount) external {
        balanceOf[to] += amount;
    }

    function approve(address spender, uint256 value) external override returns (bool) {
        allowance[msg.sender][spender] = value;
        return true;
    }

    function transfer(address to, uint256 value) external override returns (bool) {
        require(balanceOf[msg.sender] >= value, "bal");
        balanceOf[msg.sender] -= value;
        balanceOf[to] += value;
        return true;
    }

    function transferFrom(address from, address to, uint256 value) external override returns (bool) {
        uint256 allow = allowance[from][msg.sender];
        require(allow >= value, "allow");
        require(balanceOf[from] >= value, "bal");
        allowance[from][msg.sender] = allow - value;
        balanceOf[from] -= value;
        balanceOf[to] += value;
        return true;
    }
}

/// @dev USDT-style token: approve/transfer/transferFrom return no data (void).
contract NoReturnERC20 {
    mapping(address => uint256) public balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;

    function mint(address to, uint256 amount) external {
        balanceOf[to] += amount;
    }

    function approve(address spender, uint256 value) external {
        allowance[msg.sender][spender] = value;
    }

    function transfer(address to, uint256 value) external {
        require(balanceOf[msg.sender] >= value, "bal");
        balanceOf[msg.sender] -= value;
        balanceOf[to] += value;
    }

    function transferFrom(address from, address to, uint256 value) external {
        uint256 allow = allowance[from][msg.sender];
        require(allow >= value, "allow");
        require(balanceOf[from] >= value, "bal");
        allowance[from][msg.sender] = allow - value;
        balanceOf[from] -= value;
        balanceOf[to] += value;
    }
}

contract MockAmmAdapter is IAmmAdapter {
    uint256 public payoutOut;
    bool public shortchange;

    constructor(uint256 _payoutOut) {
        payoutOut = _payoutOut;
    }

    function setShortchange(bool _shortchange) external {
        shortchange = _shortchange;
    }

    function setPayoutOut(uint256 _payoutOut) external {
        payoutOut = _payoutOut;
    }

    function swap(
        bytes32,
        address tokenIn,
        address tokenOut,
        uint256 amountIn,
        uint256,
        address recipient
    ) external override returns (uint256 amountOut) {
        require(IERC20(tokenIn).transferFrom(msg.sender, address(this), amountIn), "pull");
        amountOut = shortchange ? payoutOut / 2 : payoutOut;
        require(IERC20(tokenOut).transfer(recipient, amountOut), "push");
    }
}

contract NoReturnAdapter is IAmmAdapter {
    uint256 public payoutOut;

    constructor(uint256 _payoutOut) {
        payoutOut = _payoutOut;
    }

    function swap(
        bytes32,
        address tokenIn,
        address tokenOut,
        uint256 amountIn,
        uint256,
        address recipient
    ) external override returns (uint256 amountOut) {
        NoReturnERC20(tokenIn).transferFrom(msg.sender, address(this), amountIn);
        amountOut = payoutOut;
        NoReturnERC20(tokenOut).transfer(recipient, amountOut);
    }
}

contract ClearNetSettlementTest {
    Vm private constant vm = Vm(0x7109709ECfa91a80626fF3989D68f67F5b1DD12D);

    uint256 private constant ALICE_PK = 0xA11CE;
    uint256 private constant BOB_PK = 0xB0B;
    uint256 private constant ATTESTER_PK = 0xA77E57;
    uint256 private constant MALLORY_PK = 0xBAD;
    uint256 private constant PY_ANVIL_PK =
        0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80;

    ClearNetSettlement private settlement;
    MockERC20 private weth;
    MockERC20 private usdc;
    MockAmmAdapter private adapter;

    address private alice;
    address private bob;
    address private attester;
    address private mallory;

    function setUp() public {
        vm.chainId(1);
        vm.warp(1_700_000_000);
        alice = vm.addr(ALICE_PK);
        bob = vm.addr(BOB_PK);
        attester = vm.addr(ATTESTER_PK);
        mallory = vm.addr(MALLORY_PK);
        settlement = new ClearNetSettlement(attester);
        weth = new MockERC20("WETH");
        usdc = new MockERC20("USDC");
        // AMM swaps remaining 1 WETH -> 2100 USDC
        adapter = new MockAmmAdapter(2_100e6);
        usdc.mint(address(adapter), 10_000e6);

        // Alice sells 2 WETH for >= 4000 USDC
        weth.mint(alice, 2e18);
        vm.prank(alice);
        weth.approve(address(settlement), type(uint256).max);

        // Bob sells 2100 USDC for >= 1 WETH (CoW matches 1 WETH against Alice, 1 WETH goes via AMM)
        usdc.mint(bob, 2_100e6);
        vm.prank(bob);
        usdc.approve(address(settlement), type(uint256).max);
    }

    function _signIntent(uint256 pk, ClearNetSettlement.SignedIntent memory intent)
        internal
        returns (bytes memory)
    {
        bytes32 digest = settlement.hashTypedData(intent);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(pk, digest);
        return abi.encodePacked(r, s, v);
    }

    function _attest(
        bytes32 roundIdHash,
        ClearNetSettlement.SignedIntent[] memory intents,
        ClearNetSettlement.IntentFillCall[] memory fills,
        ClearNetSettlement.AmmSwapCall[] memory swaps
    ) internal returns (bytes memory) {
        return _attestWith(ATTESTER_PK, roundIdHash, intents, fills, swaps);
    }

    function _attestWith(
        uint256 pk,
        bytes32 roundIdHash,
        ClearNetSettlement.SignedIntent[] memory intents,
        ClearNetSettlement.IntentFillCall[] memory fills,
        ClearNetSettlement.AmmSwapCall[] memory swaps
    ) internal returns (bytes memory) {
        bytes32 digest = settlement.settlementDigest(roundIdHash, intents, fills, swaps);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(pk, digest);
        return abi.encodePacked(r, s, v);
    }

    function _expectInvalidAttestation(
        bytes32 roundIdHash,
        ClearNetSettlement.SignedIntent[] memory intents,
        bytes[] memory sigs,
        ClearNetSettlement.IntentFillCall[] memory fills,
        ClearNetSettlement.AmmSwapCall[] memory swaps,
        bytes memory attestation
    ) internal {
        (bool ok, bytes memory ret) = address(settlement).call(
            abi.encodeWithSelector(
                ClearNetSettlement.settleBatch.selector,
                roundIdHash,
                intents,
                sigs,
                fills,
                swaps,
                attestation
            )
        );
        assert(!ok);
        assert(ret.length >= 4);
        bytes4 sel;
        assembly {
            sel := mload(add(ret, 32))
        }
        assert(sel == ClearNetSettlement.InvalidAttestation.selector);
    }

    function _buildAliceBatch()
        internal
        returns (
            ClearNetSettlement.SignedIntent[] memory intents,
            bytes[] memory sigs,
            ClearNetSettlement.IntentFillCall[] memory fills,
            ClearNetSettlement.AmmSwapCall[] memory swaps
        )
    {
        intents = new ClearNetSettlement.SignedIntent[](1);
        intents[0] = ClearNetSettlement.SignedIntent({
            signer: alice,
            tokenIn: address(weth),
            tokenOut: address(usdc),
            amountIn: 2e18,
            minAmountOut: 4_000e6,
            nonce: 1,
            deadline: 1_800_000_000,
            allowPartial: false
        });
        sigs = new bytes[](1);
        sigs[0] = _signIntent(ALICE_PK, intents[0]);
        fills = new ClearNetSettlement.IntentFillCall[](1);
        fills[0] = ClearNetSettlement.IntentFillCall({
            intentIndex: 0,
            amountInFilled: 2e18,
            amountOutReceived: 4_000e6
        });
        swaps = new ClearNetSettlement.AmmSwapCall[](1);
        swaps[0] = ClearNetSettlement.AmmSwapCall({
            adapter: address(adapter),
            poolIdHash: keccak256("v3_weth_usdc_5bps"),
            tokenIn: address(weth),
            tokenOut: address(usdc),
            amountIn: 2e18,
            expectedAmountOut: 4_000e6
        });
    }

    function testAtomicCowAndAmmBatchSettlement() public {
        ClearNetSettlement.SignedIntent[] memory intents = new ClearNetSettlement.SignedIntent[](2);
        intents[0] = ClearNetSettlement.SignedIntent({
            signer: alice,
            tokenIn: address(weth),
            tokenOut: address(usdc),
            amountIn: 2e18,
            minAmountOut: 4_000e6,
            nonce: 1,
            deadline: 1_800_000_000,
            allowPartial: false
        });
        intents[1] = ClearNetSettlement.SignedIntent({
            signer: bob,
            tokenIn: address(usdc),
            tokenOut: address(weth),
            amountIn: 2_100e6,
            minAmountOut: 1e18,
            nonce: 1,
            deadline: 1_800_000_000,
            allowPartial: false
        });

        bytes[] memory sigs = new bytes[](2);
        sigs[0] = _signIntent(ALICE_PK, intents[0]);
        sigs[1] = _signIntent(BOB_PK, intents[1]);

        ClearNetSettlement.IntentFillCall[] memory fills = new ClearNetSettlement.IntentFillCall[](2);
        // Alice receives 4200 USDC (2100 CoW from Bob + 2100 from AMM) -> $200 surplus
        fills[0] = ClearNetSettlement.IntentFillCall({
            intentIndex: 0,
            amountInFilled: 2e18,
            amountOutReceived: 4_200e6
        });
        // Bob receives 1 WETH direct P2P from Alice
        fills[1] = ClearNetSettlement.IntentFillCall({
            intentIndex: 1,
            amountInFilled: 2_100e6,
            amountOutReceived: 1e18
        });

        ClearNetSettlement.AmmSwapCall[] memory swaps = new ClearNetSettlement.AmmSwapCall[](1);
        swaps[0] = ClearNetSettlement.AmmSwapCall({
            adapter: address(adapter),
            poolIdHash: keccak256("v3_weth_usdc_5bps"),
            tokenIn: address(weth),
            tokenOut: address(usdc),
            amountIn: 1e18,
            expectedAmountOut: 2_100e6
        });

        bytes32 roundIdHash = keccak256("round_001");
        bytes memory attestation = _attest(roundIdHash, intents, fills, swaps);
        settlement.settleBatch(roundIdHash, intents, sigs, fills, swaps, attestation);

        assert(weth.balanceOf(alice) == 0);
        assert(usdc.balanceOf(alice) == 4_200e6);
        assert(usdc.balanceOf(bob) == 0);
        assert(weth.balanceOf(bob) == 1e18);
        assert(settlement.usedNonces(alice, 1));
        assert(settlement.usedNonces(bob, 1));
    }

    function testReplayNonceReverts() public {
        testAtomicCowAndAmmBatchSettlement();

        weth.mint(alice, 2e18);
        usdc.mint(bob, 2_100e6);
        usdc.mint(address(adapter), 2_100e6);

        ClearNetSettlement.SignedIntent[] memory intents = new ClearNetSettlement.SignedIntent[](1);
        intents[0] = ClearNetSettlement.SignedIntent({
            signer: alice,
            tokenIn: address(weth),
            tokenOut: address(usdc),
            amountIn: 2e18,
            minAmountOut: 4_000e6,
            nonce: 1,
            deadline: 1_800_000_000,
            allowPartial: false
        });
        bytes[] memory sigs = new bytes[](1);
        sigs[0] = _signIntent(ALICE_PK, intents[0]);
        ClearNetSettlement.IntentFillCall[] memory fills = new ClearNetSettlement.IntentFillCall[](1);
        fills[0] = ClearNetSettlement.IntentFillCall(0, 2e18, 4_000e6);
        ClearNetSettlement.AmmSwapCall[] memory swaps = new ClearNetSettlement.AmmSwapCall[](0);
        bytes32 roundIdHash = keccak256("round_replay");
        bytes memory attestation = _attest(roundIdHash, intents, fills, swaps);

        vm.expectRevert(abi.encodeWithSelector(ClearNetSettlement.NonceAlreadyUsed.selector, alice, 1));
        settlement.settleBatch(roundIdHash, intents, sigs, fills, swaps, attestation);
    }

    function testExpiredDeadlineReverts() public {
        vm.warp(1_800_000_001);
        ClearNetSettlement.SignedIntent[] memory intents = new ClearNetSettlement.SignedIntent[](1);
        intents[0] = ClearNetSettlement.SignedIntent({
            signer: alice,
            tokenIn: address(weth),
            tokenOut: address(usdc),
            amountIn: 2e18,
            minAmountOut: 4_000e6,
            nonce: 7,
            deadline: 1_800_000_000,
            allowPartial: false
        });
        bytes[] memory sigs = new bytes[](1);
        sigs[0] = _signIntent(ALICE_PK, intents[0]);
        ClearNetSettlement.IntentFillCall[] memory fills = new ClearNetSettlement.IntentFillCall[](1);
        fills[0] = ClearNetSettlement.IntentFillCall(0, 2e18, 4_000e6);
        ClearNetSettlement.AmmSwapCall[] memory swaps = new ClearNetSettlement.AmmSwapCall[](0);
        bytes32 roundIdHash = keccak256("round_exp");
        bytes memory attestation = _attest(roundIdHash, intents, fills, swaps);

        vm.expectRevert(abi.encodeWithSelector(ClearNetSettlement.IntentExpired.selector, alice, 1_800_000_000));
        settlement.settleBatch(roundIdHash, intents, sigs, fills, swaps, attestation);
    }

    function testForgedSignatureReverts() public {
        ClearNetSettlement.SignedIntent[] memory intents = new ClearNetSettlement.SignedIntent[](1);
        intents[0] = ClearNetSettlement.SignedIntent({
            signer: alice,
            tokenIn: address(weth),
            tokenOut: address(usdc),
            amountIn: 2e18,
            minAmountOut: 4_000e6,
            nonce: 8,
            deadline: 1_800_000_000,
            allowPartial: false
        });
        bytes[] memory sigs = new bytes[](1);
        // Signed with BOB_PK instead of ALICE_PK
        sigs[0] = _signIntent(BOB_PK, intents[0]);
        ClearNetSettlement.IntentFillCall[] memory fills = new ClearNetSettlement.IntentFillCall[](1);
        fills[0] = ClearNetSettlement.IntentFillCall(0, 2e18, 4_000e6);
        ClearNetSettlement.AmmSwapCall[] memory swaps = new ClearNetSettlement.AmmSwapCall[](0);
        bytes32 roundIdHash = keccak256("round_forged");
        bytes memory attestation = _attest(roundIdHash, intents, fills, swaps);

        vm.expectRevert(abi.encodeWithSelector(ClearNetSettlement.InvalidSignature.selector, alice));
        settlement.settleBatch(roundIdHash, intents, sigs, fills, swaps, attestation);
    }

    function testSlippageExceededReverts() public {
        ClearNetSettlement.SignedIntent[] memory intents = new ClearNetSettlement.SignedIntent[](1);
        intents[0] = ClearNetSettlement.SignedIntent({
            signer: alice,
            tokenIn: address(weth),
            tokenOut: address(usdc),
            amountIn: 2e18,
            minAmountOut: 4_000e6,
            nonce: 9,
            deadline: 1_800_000_000,
            allowPartial: false
        });
        bytes[] memory sigs = new bytes[](1);
        sigs[0] = _signIntent(ALICE_PK, intents[0]);
        ClearNetSettlement.IntentFillCall[] memory fills = new ClearNetSettlement.IntentFillCall[](1);
        // Under-deliver 3999 USDC (< 4000 USDC limit)
        fills[0] = ClearNetSettlement.IntentFillCall(0, 2e18, 3_999e6);
        ClearNetSettlement.AmmSwapCall[] memory swaps = new ClearNetSettlement.AmmSwapCall[](0);
        bytes32 roundIdHash = keccak256("round_slip");
        bytes memory attestation = _attest(roundIdHash, intents, fills, swaps);

        vm.expectRevert(
            abi.encodeWithSelector(ClearNetSettlement.SlippageExceeded.selector, 0, 3_999e6, 4_000e6)
        );
        settlement.settleBatch(roundIdHash, intents, sigs, fills, swaps, attestation);
    }

    function testInsolventEscrowReverts() public {
        ClearNetSettlement.SignedIntent[] memory intents = new ClearNetSettlement.SignedIntent[](1);
        intents[0] = ClearNetSettlement.SignedIntent({
            signer: alice,
            tokenIn: address(weth),
            tokenOut: address(usdc),
            amountIn: 2e18,
            minAmountOut: 4_000e6,
            nonce: 10,
            deadline: 1_800_000_000,
            allowPartial: false
        });
        bytes[] memory sigs = new bytes[](1);
        sigs[0] = _signIntent(ALICE_PK, intents[0]);
        ClearNetSettlement.IntentFillCall[] memory fills = new ClearNetSettlement.IntentFillCall[](1);
        // Claims 4000 USDC out with NO CoW counterparty and NO AMM swap in escrow
        fills[0] = ClearNetSettlement.IntentFillCall(0, 2e18, 4_000e6);
        ClearNetSettlement.AmmSwapCall[] memory swaps = new ClearNetSettlement.AmmSwapCall[](0);
        bytes32 roundIdHash = keccak256("round_insolvent");
        bytes memory attestation = _attest(roundIdHash, intents, fills, swaps);

        vm.expectRevert();
        settlement.settleBatch(roundIdHash, intents, sigs, fills, swaps, attestation);
    }

    function testZeroAttesterDeploymentReverts() public {
        vm.expectRevert(abi.encodeWithSelector(ClearNetSettlement.InvalidAttester.selector, address(0)));
        new ClearNetSettlement(address(0));
    }

    function testAttesterOnlyOwnerCanRotate() public {
        address nextAttester = vm.addr(0xC0FFEE);
        vm.prank(alice);
        vm.expectRevert(abi.encodeWithSelector(ClearNetSettlement.Unauthorized.selector, alice));
        settlement.setAttester(nextAttester);

        settlement.setAttester(nextAttester);
        assert(settlement.attester() == nextAttester);

        vm.expectRevert(abi.encodeWithSelector(ClearNetSettlement.InvalidAttester.selector, address(0)));
        settlement.setAttester(address(0));
    }

    function testAttestationRequiredAndWrongSignerRejected() public {
        (ClearNetSettlement.SignedIntent[] memory intents, bytes[] memory sigs, ClearNetSettlement.IntentFillCall[] memory fills, ClearNetSettlement.AmmSwapCall[] memory swaps) =
            _buildAliceBatch();
        bytes32 roundIdHash = keccak256("round_no_attestation");

        vm.expectRevert(
            abi.encodeWithSelector(ClearNetSettlement.InvalidAttestation.selector, address(0), attester)
        );
        settlement.settleBatch(roundIdHash, intents, sigs, fills, swaps, hex"");

        bytes memory malloryAttestation = _attestWith(MALLORY_PK, roundIdHash, intents, fills, swaps);
        vm.expectRevert(
            abi.encodeWithSelector(ClearNetSettlement.InvalidAttestation.selector, mallory, attester)
        );
        settlement.settleBatch(roundIdHash, intents, sigs, fills, swaps, malloryAttestation);
    }

    function testAttackerCannotStealBatchSurplusWithOwnAttestation() public {
        // Honest batch: Alice 2 WETH -> 4200 USDC (Bob 2100 CoW + AMM 2100).
        ClearNetSettlement.SignedIntent[] memory intents = new ClearNetSettlement.SignedIntent[](2);
        intents[0] = ClearNetSettlement.SignedIntent({
            signer: alice,
            tokenIn: address(weth),
            tokenOut: address(usdc),
            amountIn: 2e18,
            minAmountOut: 4_000e6,
            nonce: 21,
            deadline: 1_800_000_000,
            allowPartial: false
        });
        intents[1] = ClearNetSettlement.SignedIntent({
            signer: bob,
            tokenIn: address(usdc),
            tokenOut: address(weth),
            amountIn: 2_100e6,
            minAmountOut: 1e18,
            nonce: 21,
            deadline: 1_800_000_000,
            allowPartial: false
        });
        bytes[] memory sigs = new bytes[](2);
        sigs[0] = _signIntent(ALICE_PK, intents[0]);
        sigs[1] = _signIntent(BOB_PK, intents[1]);

        ClearNetSettlement.IntentFillCall[] memory fills = new ClearNetSettlement.IntentFillCall[](3);
        fills[0] = ClearNetSettlement.IntentFillCall(0, 2e18, 4_000e6);
        fills[1] = ClearNetSettlement.IntentFillCall(1, 2_100e6, 1e18);
        // Mallory inserts a dust fill paying out the 200 USDC surplus to herself.
        fills[2] = ClearNetSettlement.IntentFillCall(0, 1, 200e6);
        ClearNetSettlement.AmmSwapCall[] memory swaps = new ClearNetSettlement.AmmSwapCall[](1);
        swaps[0] = ClearNetSettlement.AmmSwapCall({
            adapter: address(adapter),
            poolIdHash: keccak256("v3_weth_usdc_5bps"),
            tokenIn: address(weth),
            tokenOut: address(usdc),
            amountIn: 1e18,
            expectedAmountOut: 2_100e6
        });

        bytes32 roundIdHash = keccak256("round_surplus_theft");
        bytes memory malloryAttestation = _attestWith(MALLORY_PK, roundIdHash, intents, fills, swaps);
        vm.expectRevert(
            abi.encodeWithSelector(ClearNetSettlement.InvalidAttestation.selector, mallory, attester)
        );
        settlement.settleBatch(roundIdHash, intents, sigs, fills, swaps, malloryAttestation);
    }

    function testAttestationBindsExactBatchFillsSwapsAndRound() public {
        adapter.setPayoutOut(4_000e6);
        (ClearNetSettlement.SignedIntent[] memory intents, bytes[] memory sigs, ClearNetSettlement.IntentFillCall[] memory fills, ClearNetSettlement.AmmSwapCall[] memory swaps) =
            _buildAliceBatch();
        bytes32 roundIdHash = keccak256("round_binding");
        bytes memory attestation = _attest(roundIdHash, intents, fills, swaps);

        // Same attested batch cannot be replayed under a different round id.
        bytes32 otherRound = keccak256("round_binding_other");
        _expectInvalidAttestation(otherRound, intents, sigs, fills, swaps, attestation);

        // Alter one fill amount after attestation -> digest mismatch.
        ClearNetSettlement.IntentFillCall[] memory tamperedFills = new ClearNetSettlement.IntentFillCall[](1);
        tamperedFills[0] = ClearNetSettlement.IntentFillCall(0, 2e18, 4_001e6);
        _expectInvalidAttestation(roundIdHash, intents, sigs, tamperedFills, swaps, attestation);

        // Alter one AMM leg -> digest mismatch.
        ClearNetSettlement.AmmSwapCall[] memory tamperedSwaps = new ClearNetSettlement.AmmSwapCall[](1);
        tamperedSwaps[0] = ClearNetSettlement.AmmSwapCall({
            adapter: swaps[0].adapter,
            poolIdHash: swaps[0].poolIdHash,
            tokenIn: swaps[0].tokenIn,
            tokenOut: swaps[0].tokenOut,
            amountIn: 999_999_999_999_999_999,
            expectedAmountOut: swaps[0].expectedAmountOut
        });
        _expectInvalidAttestation(roundIdHash, intents, sigs, fills, tamperedSwaps, attestation);

        // Original attested batch still settles exactly once.
        settlement.settleBatch(roundIdHash, intents, sigs, fills, swaps, attestation);
        assert(usdc.balanceOf(alice) == 4_000e6);
        assert(weth.balanceOf(address(adapter)) == 2e18);
        assert(weth.balanceOf(bob) == 0);
    }

    function testStrandedTokenBalanceCannotBeDrained() public {
        adapter.setPayoutOut(4_000e6);
        // Pre-existing 500 USDC sits in the settlement contract (e.g. accidental transfer).
        usdc.mint(address(settlement), 500e6);

        ClearNetSettlement.SignedIntent[] memory intents = new ClearNetSettlement.SignedIntent[](1);
        intents[0] = ClearNetSettlement.SignedIntent({
            signer: alice,
            tokenIn: address(weth),
            tokenOut: address(usdc),
            amountIn: 2e18,
            minAmountOut: 4_000e6,
            nonce: 31,
            deadline: 1_800_000_000,
            allowPartial: false
        });
        bytes[] memory sigs = new bytes[](1);
        sigs[0] = _signIntent(ALICE_PK, intents[0]);
        ClearNetSettlement.IntentFillCall[] memory fills = new ClearNetSettlement.IntentFillCall[](1);
        // Claims 4500 USDC: 4000 from AMM + 500 stolen from pre-existing balance.
        fills[0] = ClearNetSettlement.IntentFillCall(0, 2e18, 4_500e6);
        ClearNetSettlement.AmmSwapCall[] memory swaps = new ClearNetSettlement.AmmSwapCall[](1);
        swaps[0] = ClearNetSettlement.AmmSwapCall({
            adapter: address(adapter),
            poolIdHash: keccak256("v3_weth_usdc_5bps"),
            tokenIn: address(weth),
            tokenOut: address(usdc),
            amountIn: 2e18,
            expectedAmountOut: 4_000e6
        });
        bytes32 roundIdHash = keccak256("round_stranded_drain");
        bytes memory attestation = _attest(roundIdHash, intents, fills, swaps);

        vm.expectRevert(
            abi.encodeWithSelector(
                ClearNetSettlement.BatchNotSelfFunded.selector,
                address(usdc),
                500e6,
                0
            )
        );
        settlement.settleBatch(roundIdHash, intents, sigs, fills, swaps, attestation);
        assert(usdc.balanceOf(address(settlement)) == 500e6);
        assert(usdc.balanceOf(alice) == 0);
    }

    function testLegitimateAttestedBatchPreservesPreExistingStrandedBalance() public {
        adapter.setPayoutOut(4_000e6);
        usdc.mint(address(settlement), 500e6);
        (ClearNetSettlement.SignedIntent[] memory intents, bytes[] memory sigs, ClearNetSettlement.IntentFillCall[] memory fills, ClearNetSettlement.AmmSwapCall[] memory swaps) =
            _buildAliceBatch();
        // _buildAliceBatch uses nonce 1, 2 WETH, 4000 USDC and 2 WETH AMM swap -> payout 4000.
        bytes32 roundIdHash = keccak256("round_preserve");
        bytes memory attestation = _attest(roundIdHash, intents, fills, swaps);
        settlement.settleBatch(roundIdHash, intents, sigs, fills, swaps, attestation);

        assert(usdc.balanceOf(alice) == 4_000e6);
        assert(usdc.balanceOf(address(settlement)) == 500e6);
    }

    function _settleNoReturnBatch(
        ClearNetSettlement nrSettlement,
        NoReturnERC20 tokenIn,
        NoReturnERC20 tokenOut,
        NoReturnAdapter nrAdapter,
        address seller
    ) internal {
        ClearNetSettlement.SignedIntent[] memory intents = new ClearNetSettlement.SignedIntent[](1);
        intents[0] = ClearNetSettlement.SignedIntent({
            signer: seller,
            tokenIn: address(tokenIn),
            tokenOut: address(tokenOut),
            amountIn: 5e18,
            minAmountOut: 1_000e6,
            nonce: 1,
            deadline: 1_800_000_000,
            allowPartial: false
        });
        bytes32 intentDigest = nrSettlement.hashTypedData(intents[0]);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(ALICE_PK, intentDigest);
        bytes[] memory sigs = new bytes[](1);
        sigs[0] = abi.encodePacked(r, s, v);
        ClearNetSettlement.IntentFillCall[] memory fills = new ClearNetSettlement.IntentFillCall[](1);
        fills[0] = ClearNetSettlement.IntentFillCall(0, 5e18, 1_000e6);
        ClearNetSettlement.AmmSwapCall[] memory swaps = new ClearNetSettlement.AmmSwapCall[](1);
        swaps[0] = ClearNetSettlement.AmmSwapCall({
            adapter: address(nrAdapter),
            poolIdHash: keccak256("nr_pool"),
            tokenIn: address(tokenIn),
            tokenOut: address(tokenOut),
            amountIn: 5e18,
            expectedAmountOut: 1_000e6
        });
        bytes32 roundIdHash = keccak256("round_noreturn");
        bytes32 settleDigest = nrSettlement.settlementDigest(roundIdHash, intents, fills, swaps);
        (uint8 av, bytes32 ar, bytes32 asig) = vm.sign(ATTESTER_PK, settleDigest);
        bytes memory attestation = abi.encodePacked(ar, asig, av);
        nrSettlement.settleBatch(roundIdHash, intents, sigs, fills, swaps, attestation);
    }

    function testNonStandardNoReturnErc20SettlementWorks() public {
        NoReturnERC20 tokenIn = new NoReturnERC20();
        NoReturnERC20 tokenOut = new NoReturnERC20();
        NoReturnAdapter nrAdapter = new NoReturnAdapter(1_000e6);
        tokenOut.mint(address(nrAdapter), 5_000e6);

        address nrAttester = vm.addr(ATTESTER_PK);
        ClearNetSettlement nrSettlement = new ClearNetSettlement(nrAttester);
        address seller = vm.addr(ALICE_PK);
        tokenIn.mint(seller, 5e18);
        vm.prank(seller);
        tokenIn.approve(address(nrSettlement), type(uint256).max);

        _settleNoReturnBatch(nrSettlement, tokenIn, tokenOut, nrAdapter, seller);
        assert(tokenIn.balanceOf(seller) == 0);
        assert(tokenOut.balanceOf(seller) == 1_000e6);
    }

    function testRescueTokenRequiresOwnerAndMovesStrandedFunds() public {
        usdc.mint(address(settlement), 123e6);
        vm.prank(alice);
        vm.expectRevert(abi.encodeWithSelector(ClearNetSettlement.Unauthorized.selector, alice));
        settlement.rescueToken(address(usdc), alice, 123e6);

        settlement.rescueToken(address(usdc), bob, 123e6);
        assert(usdc.balanceOf(bob) == 2_100e6 + 123e6);
        assert(usdc.balanceOf(address(settlement)) == 0);
    }

    function _runCrossLanguageBatch(
        ClearNetSettlement pySettlement,
        address pySigner,
        address tokenWeth,
        address tokenUsdc,
        address pyAdapter
    ) internal {
        ClearNetSettlement.SignedIntent[] memory intents = new ClearNetSettlement.SignedIntent[](1);
        intents[0] = ClearNetSettlement.SignedIntent({
            signer: pySigner,
            tokenIn: tokenWeth,
            tokenOut: tokenUsdc,
            amountIn: 1e18,
            minAmountOut: 2_000e6,
            nonce: 42,
            deadline: 2_000_000_000,
            allowPartial: false
        });
        assert(
            pySettlement.hashTypedData(intents[0])
                == 0xa33278df3526f75b1580461b74e53ac6a92f5e270e041b9eee53ce6b02e7c2ef
        );

        bytes[] memory sigs = new bytes[](1);
        sigs[0] =
            hex"d87ef16f9488561d3fc0f5cfe94bdf55323ed9266ea0fd13e2ddfc36e5c6f85732484e2a1b1f2c104d223b338ff5eae3f24a54aa1fa82c7eaafc32b6e890d3af1b";
        ClearNetSettlement.IntentFillCall[] memory fills = new ClearNetSettlement.IntentFillCall[](1);
        fills[0] = ClearNetSettlement.IntentFillCall(0, 1e18, 2_050e6);
        ClearNetSettlement.AmmSwapCall[] memory swaps = new ClearNetSettlement.AmmSwapCall[](1);
        swaps[0] = ClearNetSettlement.AmmSwapCall(
            pyAdapter,
            keccak256("v2_weth_usdc"),
            tokenWeth,
            tokenUsdc,
            1e18,
            2_050e6
        );
        bytes32 roundIdHash = keccak256("py_cross_lang");

        // Digest and attestation produced by Python clearnet.settlement for the exact same arrays.
        assert(
            pySettlement.settlementDigest(roundIdHash, intents, fills, swaps)
                == 0x903eb55613632f5492b7288bfd36563af5e35bb04626d0aa281b0be96d7fc4ac
        );
        pySettlement.settleBatch(
            roundIdHash,
            intents,
            sigs,
            fills,
            swaps,
            hex"fd1ee30de38b2c03268a6073987bbc780b337a917e8e8f273f8f63422caf0a0e2d8983be987f7694157aa3ceec838b59ece293f21f8c27d496f61cd88b90f7e600"
        );
    }

    function testCrossLanguagePythonEip712VectorMatchesSolidity() public {
        // Deploy settlement deterministically at CREATE(0x0000...bEEF, nonce 0) = 0x29ced945BB6A5acc52d2A29C7c7e8E5f84Cf299d
        address pySigner = 0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266;
        assert(vm.addr(PY_ANVIL_PK) == pySigner);
        vm.prank(address(0x000000000000000000000000000000000000bEEF));
        ClearNetSettlement pySettlement = new ClearNetSettlement(pySigner);
        assert(address(pySettlement) == 0x29ced945BB6A5acc52d2A29C7c7e8E5f84Cf299d);

        address tokenWeth = 0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2;
        address tokenUsdc = 0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48;

        // Etch MockERC20 bytecode onto mainnet WETH/USDC addresses and execute Python-generated signatures!
        vm.etch(tokenWeth, address(weth).code);
        vm.etch(tokenUsdc, address(usdc).code);
        MockERC20(tokenWeth).mint(pySigner, 1e18);
        vm.prank(pySigner);
        MockERC20(tokenWeth).approve(address(pySettlement), 1e18);

        // Deploy adapter deterministically at CREATE(0x...cAFE, nonce 0) = 0x2fB4bEC86aBEB9724c036c544313F58a535F1af4
        vm.prank(address(0x000000000000000000000000000000000000cafE));
        MockAmmAdapter pyAdapter = new MockAmmAdapter(2_050e6);
        assert(address(pyAdapter) == 0x2fB4bEC86aBEB9724c036c544313F58a535F1af4);
        MockERC20(tokenUsdc).mint(address(pyAdapter), 5_000e6);

        _runCrossLanguageBatch(pySettlement, pySigner, tokenWeth, tokenUsdc, address(pyAdapter));
        assert(MockERC20(tokenUsdc).balanceOf(pySigner) == 2_050e6);
        assert(pySettlement.usedNonces(pySigner, 42));
    }
}
