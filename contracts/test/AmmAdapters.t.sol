// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {ClearNetSettlement} from "../src/ClearNetSettlement.sol";
import {AdapterBase} from "../src/amm/AdapterBase.sol";
import {
    UniswapV2Adapter,
    IUniswapV2Factory,
    IUniswapV2Router02
} from "../src/amm/UniswapV2Adapter.sol";
import {
    UniswapV3Adapter,
    IUniswapV3Factory,
    ISwapRouterV3
} from "../src/amm/UniswapV3Adapter.sol";
import {CurveAdapter} from "../src/amm/CurveAdapter.sol";

interface Vm {
    function addr(uint256 privateKey) external returns (address);
    function sign(uint256 privateKey, bytes32 digest) external returns (uint8 v, bytes32 r, bytes32 s);
    function prank(address caller) external;
    function expectRevert(bytes calldata revertData) external;
    function warp(uint256 newTimestamp) external;
    function chainId(uint256 newChainId) external;
}

contract MockToken {
    string public name;
    mapping(address => uint256) public balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;

    constructor(string memory _name) {
        name = _name;
    }

    function mint(address to, uint256 amount) external {
        balanceOf[to] += amount;
    }

    function approve(address spender, uint256 value) external returns (bool) {
        allowance[msg.sender][spender] = value;
        return true;
    }

    function transfer(address to, uint256 value) external returns (bool) {
        require(balanceOf[msg.sender] >= value, "bal");
        balanceOf[msg.sender] -= value;
        balanceOf[to] += value;
        return true;
    }

    function transferFrom(address from, address to, uint256 value) external returns (bool) {
        uint256 allow = allowance[from][msg.sender];
        require(allow >= value, "allow");
        require(balanceOf[from] >= value, "bal");
        allowance[from][msg.sender] = allow - value;
        balanceOf[from] -= value;
        balanceOf[to] += value;
        return true;
    }
}

contract MockPair {}

contract MockV2Factory is IUniswapV2Factory {
    mapping(address => mapping(address => address)) private _pairs;

    function setPair(address tokenA, address tokenB, address pair) external {
        _pairs[tokenA][tokenB] = pair;
        _pairs[tokenB][tokenA] = pair;
    }

    function getPair(address tokenA, address tokenB) external view override returns (address) {
        return _pairs[tokenA][tokenB];
    }
}

contract MockV2Router is IUniswapV2Router02 {
    address public immutable override factory;
    uint256 public amountOut;

    constructor(address _factory) {
        factory = _factory;
    }

    function setAmountOut(uint256 value) external {
        amountOut = value;
    }

    function swapExactTokensForTokens(
        uint256 amountIn,
        uint256 amountOutMin,
        address[] calldata path,
        address to,
        uint256
    ) external override returns (uint256[] memory amounts) {
        require(path.length == 2, "path");
        require(MockToken(path[0]).transferFrom(msg.sender, address(this), amountIn), "pull");
        require(amountOut >= amountOutMin, "slippage");
        require(MockToken(path[1]).transfer(to, amountOut), "push");
        amounts = new uint256[](2);
        amounts[0] = amountIn;
        amounts[1] = amountOut;
    }
}

contract MockV3Router02 {
    struct ExactInputSingleParams {
        address tokenIn;
        address tokenOut;
        uint24 fee;
        address recipient;
        uint256 amountIn;
        uint256 amountOutMinimum;
        uint160 sqrtPriceLimitX96;
    }

    address public immutable factory;
    uint256 public amountOut;
    uint24 public lastFee;
    uint256 public lastAmountIn;
    uint256 public lastAmountOutMin;
    address public lastRecipient;

    constructor(address _factory) {
        factory = _factory;
    }

    function setAmountOut(uint256 value) external {
        amountOut = value;
    }

    function exactInputSingle(ExactInputSingleParams calldata params)
        external
        payable
        returns (uint256 amountOut_)
    {
        require(
            MockToken(params.tokenIn).transferFrom(msg.sender, address(this), params.amountIn),
            "pull"
        );
        require(amountOut >= params.amountOutMinimum, "slippage");
        require(MockToken(params.tokenOut).transfer(params.recipient, amountOut), "push");
        lastFee = params.fee;
        lastAmountIn = params.amountIn;
        lastAmountOutMin = params.amountOutMinimum;
        lastRecipient = params.recipient;
        require(params.sqrtPriceLimitX96 == 0, "limit");
        amountOut_ = amountOut;
    }
}

contract MockV3Factory is IUniswapV3Factory {
    mapping(address => mapping(address => mapping(uint24 => address))) private _pools;

    function setPool(address tokenA, address tokenB, uint24 fee, address pool) external {
        _pools[tokenA][tokenB][fee] = pool;
        _pools[tokenB][tokenA][fee] = pool;
    }

    function getPool(address tokenA, address tokenB, uint24 fee)
        external
        view
        override
        returns (address)
    {
        return _pools[tokenA][tokenB][fee];
    }
}

contract MockV3Router is ISwapRouterV3 {
    address public immutable override factory;
    uint256 public amountOut;
    uint24 public lastFee;
    uint256 public lastDeadline;
    uint256 public lastAmountIn;
    address public lastRecipient;

    constructor(address _factory) {
        factory = _factory;
    }

    function setAmountOut(uint256 value) external {
        amountOut = value;
    }

    function exactInputSingle(ExactInputSingleParams calldata params)
        external
        payable
        override
        returns (uint256 amountOut_)
    {
        require(
            MockToken(params.tokenIn).transferFrom(msg.sender, address(this), params.amountIn),
            "pull"
        );
        require(amountOut >= params.amountOutMinimum, "slippage");
        require(MockToken(params.tokenOut).transfer(params.recipient, amountOut), "push");
        lastFee = params.fee;
        lastDeadline = params.deadline;
        lastAmountIn = params.amountIn;
        lastRecipient = params.recipient;
        amountOut_ = amountOut;
    }
}

contract MockCurvePool {
    address[] private _coins;
    uint256 public amountOut;
    bool public useReceiver;

    constructor(address[] memory coins_) {
        for (uint256 i = 0; i < coins_.length; ++i) {
            _coins.push(coins_[i]);
        }
    }

    function coins(uint256 index) external view returns (address) {
        return _coins[index];
    }

    function setAmountOut(uint256 value) external {
        amountOut = value;
    }

    function setUseReceiver(bool value) external {
        useReceiver = value;
    }

    function _swap(int128 i, int128 j, uint256 dx, uint256 minDy, address receiver)
        internal
        returns (uint256 out)
    {
        require(i >= 0 && j >= 0 && i != j, "idx");
        uint256 ui = uint256(int256(i));
        uint256 uj = uint256(int256(j));
        require(ui < _coins.length && uj < _coins.length, "bounds");
        address tokenIn = _coins[ui];
        address tokenOut = _coins[uj];
        require(MockToken(tokenIn).transferFrom(msg.sender, address(this), dx), "pull");
        out = amountOut;
        require(out >= minDy, "slippage");
        require(MockToken(tokenOut).transfer(receiver, out), "push");
    }

    function exchange(int128 i, int128 j, uint256 dx, uint256 minDy) external returns (uint256) {
        require(!useReceiver, "receiver only");
        return _swap(i, j, dx, minDy, msg.sender);
    }

    function exchange(int128 i, int128 j, uint256 dx, uint256 minDy, address receiver)
        external
        returns (uint256)
    {
        require(useReceiver, "four-arg only");
        return _swap(i, j, dx, minDy, receiver);
    }
}

contract AmmAdaptersTest {
    Vm private constant vm = Vm(0x7109709ECfa91a80626fF3989D68f67F5b1DD12D);

    uint256 private constant ALICE_PK = 0xA11CE;
    uint256 private constant BOB_PK = 0xB0B;
    uint256 private constant CAROL_PK = 0xCA201;
    uint256 private constant ATTESTER_PK = 0xA77E57;

    address private alice;
    address private bob;
    address private carol;
    address private attester;

    MockToken private weth;
    MockToken private usdc;

    function setUp() public {
        vm.chainId(1);
        vm.warp(1_700_000_000);
        alice = vm.addr(ALICE_PK);
        bob = vm.addr(BOB_PK);
        carol = vm.addr(CAROL_PK);
        attester = vm.addr(ATTESTER_PK);
        weth = new MockToken("WETH");
        usdc = new MockToken("USDC");
    }

    function testUniswapV2AdapterSwapRegistrationAndGuards() public {
        MockV2Factory factory = new MockV2Factory();
        MockV2Router router = new MockV2Router(address(factory));
        MockPair pair = new MockPair();
        factory.setPair(address(weth), address(usdc), address(pair));

        UniswapV2Adapter adapter = new UniswapV2Adapter(address(router), address(factory));
        bytes32 poolKey = keccak256("v2_weth_usdc");
        adapter.setPool(poolKey, address(pair));

        router.setAmountOut(2_000e6);
        usdc.mint(address(router), 10_000e6);
        weth.mint(alice, 5e18);
        vm.prank(alice);
        weth.approve(address(adapter), type(uint256).max);

        vm.prank(alice);
        uint256 out = adapter.swap(
            poolKey,
            address(weth),
            address(usdc),
            1e18,
            1_900e6,
            bob
        );
        assert(out == 2_000e6);
        assert(usdc.balanceOf(bob) == 2_000e6);
        assert(weth.balanceOf(alice) == 4e18);
        assert(weth.balanceOf(address(adapter)) == 0);
        assert(usdc.balanceOf(address(adapter)) == 0);
        assert(weth.allowance(address(adapter), address(router)) == 0);

        // Unknown pool id
        vm.prank(alice);
        vm.expectRevert(
            abi.encodeWithSelector(UniswapV2Adapter.UnknownPool.selector, keccak256("missing"))
        );
        adapter.swap(
            keccak256("missing"),
            address(weth),
            address(usdc),
            1e18,
            1_900e6,
            bob
        );

        // Registered pair disagrees with canonical factory pair
        MockPair wrongPair = new MockPair();
        bytes32 wrongKey = keccak256("v2_wrong");
        adapter.setPool(wrongKey, address(wrongPair));
        vm.prank(alice);
        vm.expectRevert(
            abi.encodeWithSelector(
                UniswapV2Adapter.PoolMismatch.selector,
                wrongKey,
                address(wrongPair),
                address(pair)
            )
        );
        adapter.swap(wrongKey, address(weth), address(usdc), 1e18, 1_900e6, bob);

        // Non-owner cannot register pools
        vm.prank(alice);
        vm.expectRevert(abi.encodeWithSelector(AdapterBase.Unauthorized.selector, alice));
        adapter.setPool(keccak256("unauthorized"), address(pair));
    }

    function testUniswapV2AdapterRejectsRouterFactoryMismatch() public {
        MockV2Factory factory = new MockV2Factory();
        MockV2Factory otherFactory = new MockV2Factory();
        MockV2Router router = new MockV2Router(address(factory));
        vm.expectRevert(
            abi.encodeWithSelector(
                UniswapV2Adapter.RouterFactoryMismatch.selector,
                address(otherFactory),
                address(factory)
            )
        );
        new UniswapV2Adapter(address(router), address(otherFactory));
    }

    function testUniswapV3AdapterSwapAndGuards() public {
        MockV3Factory factory = new MockV3Factory();
        MockV3Router router = new MockV3Router(address(factory));
        MockPair pool = new MockPair();
        factory.setPool(address(weth), address(usdc), 500, address(pool));

        UniswapV3Adapter adapter = new UniswapV3Adapter(address(router), address(factory));
        bytes32 poolKey = keccak256("v3_weth_usdc_5");
        adapter.setPool(poolKey, address(pool), 500);

        router.setAmountOut(2_000e6);
        usdc.mint(address(router), 10_000e6);
        weth.mint(alice, 5e18);
        vm.prank(alice);
        weth.approve(address(adapter), type(uint256).max);

        vm.prank(alice);
        uint256 out = adapter.swap(
            poolKey,
            address(weth),
            address(usdc),
            1e18,
            1_900e6,
            bob
        );
        assert(out == 2_000e6);
        assert(usdc.balanceOf(bob) == 2_000e6);
        assert(weth.balanceOf(alice) == 4e18);
        assert(weth.balanceOf(address(adapter)) == 0);
        assert(router.lastFee() == 500);
        assert(router.lastDeadline() == block.timestamp);
        assert(router.lastAmountIn() == 1e18);
        assert(router.lastRecipient() == bob);
        assert(weth.allowance(address(adapter), address(router)) == 0);

        // SwapRouter02 compatibility (no deadline field; selector 0x04e45aaf)
        MockV3Router02 router02 = new MockV3Router02(address(factory));
        router02.setAmountOut(2_100e6);
        usdc.mint(address(router02), 10_000e6);
        UniswapV3Adapter adapter02 = new UniswapV3Adapter(address(router02), address(factory));
        bytes32 key02 = keccak256("v3_weth_usdc_5_r02");
        adapter02.setPool(key02, address(pool), 500);
        vm.prank(alice);
        weth.approve(address(adapter02), type(uint256).max);
        vm.prank(alice);
        uint256 out02 = adapter02.swap(key02, address(weth), address(usdc), 1e18, 1_900e6, bob);
        assert(out02 == 2_100e6);
        assert(usdc.balanceOf(bob) == 4_100e6);
        assert(weth.balanceOf(alice) == 3e18);
        assert(weth.balanceOf(address(adapter02)) == 0);
        assert(usdc.balanceOf(address(adapter02)) == 0);
        assert(router02.lastFee() == 500);
        assert(router02.lastAmountIn() == 1e18);
        assert(router02.lastAmountOutMin() == 1_900e6);
        assert(router02.lastRecipient() == bob);
        assert(weth.allowance(address(adapter02), address(router02)) == 0);

        // Fee tier not matching canonical factory pool
        bytes32 wrongFeeKey = keccak256("v3_wrong_fee");
        adapter.setPool(wrongFeeKey, address(pool), 3000);
        vm.prank(alice);
        vm.expectRevert(
            abi.encodeWithSelector(
                UniswapV3Adapter.PoolMismatch.selector,
                wrongFeeKey,
                address(pool),
                address(0)
            )
        );
        adapter.swap(wrongFeeKey, address(weth), address(usdc), 1e18, 1_900e6, bob);

        // Unknown pool
        vm.prank(alice);
        vm.expectRevert(
            abi.encodeWithSelector(UniswapV3Adapter.UnknownPool.selector, keccak256("missing"))
        );
        adapter.swap(
            keccak256("missing"),
            address(weth),
            address(usdc),
            1e18,
            1_900e6,
            bob
        );
    }

    function testCurveAdapterClassicAndReceiverPools() public {
        address[] memory coins = new address[](3);
        coins[0] = address(usdc);
        coins[1] = address(new MockToken("USDT"));
        coins[2] = address(new MockToken("DAI"));
        MockCurvePool classicPool = new MockCurvePool(coins);
        classicPool.setAmountOut(1_990e6);

        CurveAdapter adapter = new CurveAdapter();
        bytes32 classicKey = keccak256("curve_3pool");
        adapter.setPool(classicKey, address(classicPool));

        usdc.mint(alice, 5_000e6);
        vm.prank(alice);
        usdc.approve(address(adapter), type(uint256).max);
        MockToken(coins[1]).mint(address(classicPool), 10_000e6);

        vm.prank(alice);
        uint256 out = adapter.swap(
            classicKey,
            address(usdc),
            coins[1],
            1_000e6,
            1_980e6,
            bob
        );
        assert(out == 1_990e6);
        assert(MockToken(coins[1]).balanceOf(bob) == 1_990e6);
        assert(MockToken(coins[1]).balanceOf(address(adapter)) == 0);
        assert(usdc.balanceOf(address(classicPool)) == 1_000e6);

        // Receiver-aware pool path
        address[] memory twoCoins = new address[](2);
        twoCoins[0] = address(weth);
        twoCoins[1] = address(usdc);
        MockCurvePool receiverPool = new MockCurvePool(twoCoins);
        receiverPool.setAmountOut(2_000e6);
        receiverPool.setUseReceiver(true);
        bytes32 receiverKey = keccak256("curve_weth_usdc");
        adapter.setPool(receiverKey, address(receiverPool));

        weth.mint(alice, 2e18);
        vm.prank(alice);
        weth.approve(address(adapter), type(uint256).max);
        usdc.mint(address(receiverPool), 10_000e6);

        vm.prank(alice);
        out = adapter.swap(receiverKey, address(weth), address(usdc), 1e18, 1_900e6, carol);
        assert(out == 2_000e6);
        assert(usdc.balanceOf(carol) == 2_000e6);
        assert(usdc.balanceOf(address(receiverPool)) == 8_000e6);
        assert(weth.balanceOf(address(receiverPool)) == 1e18);
        assert(usdc.balanceOf(address(adapter)) == 0);

        // Token not present in registered Curve pool
        vm.prank(alice);
        vm.expectRevert(
            abi.encodeWithSelector(
                CurveAdapter.TokenNotInPool.selector,
                address(classicPool),
                address(weth)
            )
        );
        adapter.swap(classicKey, address(weth), address(usdc), 1e18, 1, bob);

        // Unknown pool
        vm.prank(alice);
        vm.expectRevert(
            abi.encodeWithSelector(CurveAdapter.UnknownPool.selector, keccak256("missing"))
        );
        adapter.swap(keccak256("missing"), address(usdc), coins[1], 1_000e6, 1, bob);
    }

    function _signIntent(uint256 pk, ClearNetSettlement.SignedIntent memory intent)
        internal
        returns (bytes memory)
    {
        bytes32 digest = settlementHash(intent);
        return _signDigest(pk, digest);
    }

    ClearNetSettlement private settlementForHash;
    UniswapV2Adapter private intV2Adapter;
    UniswapV3Adapter private intV3Adapter;
    CurveAdapter private intCurveAdapter;
    MockV2Router private intV2Router;
    MockV3Router private intV3Router;
    MockCurvePool private intCurvePool;
    bytes32 private intV2Key;
    bytes32 private intV3Key;
    bytes32 private intCurveKey;

    function settlementHash(ClearNetSettlement.SignedIntent memory intent)
        internal
        view
        returns (bytes32)
    {
        return settlementForHash.hashTypedData(intent);
    }

    function _signDigest(uint256 pk, bytes32 digest) internal returns (bytes memory) {
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(pk, digest);
        return abi.encodePacked(r, s, v);
    }

    function _deployV2Fixture() internal {
        MockV2Factory v2Factory = new MockV2Factory();
        intV2Router = new MockV2Router(address(v2Factory));
        MockPair v2Pair = new MockPair();
        v2Factory.setPair(address(weth), address(usdc), address(v2Pair));
        intV2Adapter = new UniswapV2Adapter(address(intV2Router), address(v2Factory));
        intV2Key = keccak256("v2_weth_usdc");
        intV2Adapter.setPool(intV2Key, address(v2Pair));
        intV2Router.setAmountOut(2_000e6);
        usdc.mint(address(intV2Router), 10_000e6);
    }

    function _deployV3Fixture() internal {
        MockV3Factory v3Factory = new MockV3Factory();
        intV3Router = new MockV3Router(address(v3Factory));
        MockPair v3Pool = new MockPair();
        v3Factory.setPool(address(weth), address(usdc), 500, address(v3Pool));
        intV3Adapter = new UniswapV3Adapter(address(intV3Router), address(v3Factory));
        intV3Key = keccak256("v3_weth_usdc_5");
        intV3Adapter.setPool(intV3Key, address(v3Pool), 500);
        intV3Router.setAmountOut(2_000e6);
        usdc.mint(address(intV3Router), 10_000e6);
    }

    function _deployCurveFixture() internal {
        address[] memory curveCoins = new address[](2);
        curveCoins[0] = address(weth);
        curveCoins[1] = address(usdc);
        intCurvePool = new MockCurvePool(curveCoins);
        intCurvePool.setAmountOut(2_000e6);
        intCurveAdapter = new CurveAdapter();
        intCurveKey = keccak256("curve_weth_usdc");
        intCurveAdapter.setPool(intCurveKey, address(intCurvePool));
        usdc.mint(address(intCurvePool), 10_000e6);
    }

    /// @notice End-to-end: one attested batch settles through all three concrete adapters.
    function testSettlementExecutesV2V3AndCurveAdaptersAtomically() public {
        settlementForHash = new ClearNetSettlement(attester);
        ClearNetSettlement settlement = settlementForHash;
        _deployV2Fixture();
        _deployV3Fixture();
        _deployCurveFixture();

        address[3] memory users = [alice, bob, carol];
        uint256[3] memory pks = [ALICE_PK, BOB_PK, CAROL_PK];

        ClearNetSettlement.SignedIntent[] memory intents = new ClearNetSettlement.SignedIntent[](3);
        bytes[] memory sigs = new bytes[](3);
        ClearNetSettlement.IntentFillCall[] memory fills = new ClearNetSettlement.IntentFillCall[](3);
        for (uint256 i = 0; i < 3; ++i) {
            intents[i] = ClearNetSettlement.SignedIntent({
                signer: users[i],
                tokenIn: address(weth),
                tokenOut: address(usdc),
                amountIn: 1e18,
                minAmountOut: 1_900e6,
                nonce: i + 1,
                deadline: 1_800_000_000,
                allowPartial: false
            });
            sigs[i] = _signIntent(pks[i], intents[i]);
            fills[i] = ClearNetSettlement.IntentFillCall({
                intentIndex: i,
                amountInFilled: 1e18,
                amountOutReceived: 2_000e6
            });
            weth.mint(users[i], 1e18);
            vm.prank(users[i]);
            weth.approve(address(settlement), type(uint256).max);
        }

        ClearNetSettlement.AmmSwapCall[] memory swaps = new ClearNetSettlement.AmmSwapCall[](3);
        swaps[0] = ClearNetSettlement.AmmSwapCall({
            adapter: address(intV2Adapter),
            poolIdHash: intV2Key,
            tokenIn: address(weth),
            tokenOut: address(usdc),
            amountIn: 1e18,
            expectedAmountOut: 2_000e6
        });
        swaps[1] = ClearNetSettlement.AmmSwapCall({
            adapter: address(intV3Adapter),
            poolIdHash: intV3Key,
            tokenIn: address(weth),
            tokenOut: address(usdc),
            amountIn: 1e18,
            expectedAmountOut: 2_000e6
        });
        swaps[2] = ClearNetSettlement.AmmSwapCall({
            adapter: address(intCurveAdapter),
            poolIdHash: intCurveKey,
            tokenIn: address(weth),
            tokenOut: address(usdc),
            amountIn: 1e18,
            expectedAmountOut: 2_000e6
        });

        bytes32 roundIdHash = keccak256("round_multi_adapter");
        bytes32 digest = settlement.settlementDigest(roundIdHash, intents, fills, swaps);
        bytes memory attestation = _signDigest(ATTESTER_PK, digest);

        settlement.settleBatch(roundIdHash, intents, sigs, fills, swaps, attestation);

        for (uint256 i = 0; i < 3; ++i) {
            assert(weth.balanceOf(users[i]) == 0);
            assert(usdc.balanceOf(users[i]) == 2_000e6);
            assert(settlement.usedNonces(users[i], i + 1));
        }
        assert(weth.balanceOf(address(settlement)) == 0);
        assert(usdc.balanceOf(address(settlement)) == 0);
        assert(weth.balanceOf(address(intV2Adapter)) == 0);
        assert(weth.balanceOf(address(intV3Adapter)) == 0);
        assert(weth.balanceOf(address(intCurveAdapter)) == 0);
        assert(usdc.balanceOf(address(intV2Router)) == 8_000e6);
        assert(usdc.balanceOf(address(intV3Router)) == 8_000e6);
        assert(usdc.balanceOf(address(intCurvePool)) == 8_000e6);
    }
}
