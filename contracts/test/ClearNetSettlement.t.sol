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

contract MockAmmAdapter is IAmmAdapter {
    uint256 public payoutOut;
    bool public shortchange;

    constructor(uint256 _payoutOut) {
        payoutOut = _payoutOut;
    }

    function setShortchange(bool _shortchange) external {
        shortchange = _shortchange;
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

contract ClearNetSettlementTest {
    Vm private constant vm = Vm(0x7109709ECfa91a80626fF3989D68f67F5b1DD12D);

    uint256 private constant ALICE_PK = 0xA11CE;
    uint256 private constant BOB_PK = 0xB0B;
    uint256 private constant PY_ANVIL_PK =
        0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80;

    ClearNetSettlement private settlement;
    MockERC20 private weth;
    MockERC20 private usdc;
    MockAmmAdapter private adapter;

    address private alice;
    address private bob;

    function setUp() public {
        vm.chainId(1);
        vm.warp(1_700_000_000);
        settlement = new ClearNetSettlement();
        weth = new MockERC20("WETH");
        usdc = new MockERC20("USDC");
        // AMM swaps remaining 1 WETH -> 2100 USDC
        adapter = new MockAmmAdapter(2_100e6);
        usdc.mint(address(adapter), 10_000e6);

        alice = vm.addr(ALICE_PK);
        bob = vm.addr(BOB_PK);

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

        settlement.settleBatch(keccak256("round_001"), intents, sigs, fills, swaps);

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

        vm.expectRevert(abi.encodeWithSelector(ClearNetSettlement.NonceAlreadyUsed.selector, alice, 1));
        settlement.settleBatch(keccak256("round_replay"), intents, sigs, fills, swaps);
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

        vm.expectRevert(abi.encodeWithSelector(ClearNetSettlement.IntentExpired.selector, alice, 1_800_000_000));
        settlement.settleBatch(keccak256("round_exp"), intents, sigs, fills, swaps);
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

        vm.expectRevert(abi.encodeWithSelector(ClearNetSettlement.InvalidSignature.selector, alice));
        settlement.settleBatch(keccak256("round_forged"), intents, sigs, fills, swaps);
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

        vm.expectRevert(
            abi.encodeWithSelector(ClearNetSettlement.SlippageExceeded.selector, 0, 3_999e6, 4_000e6)
        );
        settlement.settleBatch(keccak256("round_slip"), intents, sigs, fills, swaps);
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

        vm.expectRevert();
        settlement.settleBatch(keccak256("round_insolvent"), intents, sigs, fills, swaps);
    }

    function testCrossLanguagePythonEip712VectorMatchesSolidity() public {
        // Deploy settlement deterministically at CREATE(0x0000...bEEF, nonce 0) = 0x29ced945BB6A5acc52d2A29C7c7e8E5f84Cf299d
        vm.prank(address(0x000000000000000000000000000000000000bEEF));
        ClearNetSettlement pySettlement = new ClearNetSettlement();
        assert(address(pySettlement) == 0x29ced945BB6A5acc52d2A29C7c7e8E5f84Cf299d);

        address pySigner = 0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266;
        address tokenWeth = 0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2;
        address tokenUsdc = 0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48;
        assert(vm.addr(PY_ANVIL_PK) == pySigner);

        ClearNetSettlement.SignedIntent memory intent = ClearNetSettlement.SignedIntent({
            signer: pySigner,
            tokenIn: tokenWeth,
            tokenOut: tokenUsdc,
            amountIn: 1e18,
            minAmountOut: 2_000e6,
            nonce: 42,
            deadline: 2_000_000_000,
            allowPartial: false
        });

        bytes32 expectedDigest = 0xa33278df3526f75b1580461b74e53ac6a92f5e270e041b9eee53ce6b02e7c2ef;
        assert(pySettlement.hashTypedData(intent) == expectedDigest);

        // Etch MockERC20 bytecode onto mainnet WETH/USDC addresses and execute Python-generated signature!
        vm.etch(tokenWeth, address(weth).code);
        vm.etch(tokenUsdc, address(usdc).code);
        MockERC20(tokenWeth).mint(pySigner, 1e18);
        vm.prank(pySigner);
        MockERC20(tokenWeth).approve(address(pySettlement), 1e18);

        MockAmmAdapter pyAdapter = new MockAmmAdapter(2_050e6);
        MockERC20(tokenUsdc).mint(address(pyAdapter), 5_000e6);

        ClearNetSettlement.SignedIntent[] memory intents = new ClearNetSettlement.SignedIntent[](1);
        intents[0] = intent;
        bytes[] memory sigs = new bytes[](1);
        sigs[0] =
            hex"d87ef16f9488561d3fc0f5cfe94bdf55323ed9266ea0fd13e2ddfc36e5c6f85732484e2a1b1f2c104d223b338ff5eae3f24a54aa1fa82c7eaafc32b6e890d3af1b";

        ClearNetSettlement.IntentFillCall[] memory fills = new ClearNetSettlement.IntentFillCall[](1);
        fills[0] = ClearNetSettlement.IntentFillCall(0, 1e18, 2_050e6);
        ClearNetSettlement.AmmSwapCall[] memory swaps = new ClearNetSettlement.AmmSwapCall[](1);
        swaps[0] = ClearNetSettlement.AmmSwapCall(
            address(pyAdapter),
            keccak256("v2_weth_usdc"),
            tokenWeth,
            tokenUsdc,
            1e18,
            2_050e6
        );

        pySettlement.settleBatch(keccak256("py_cross_lang"), intents, sigs, fills, swaps);
        assert(MockERC20(tokenUsdc).balanceOf(pySigner) == 2_050e6);
        assert(pySettlement.usedNonces(pySigner, 42));
    }
}
