# ClearNet — Live Arbitrum Sepolia Settlement Proof

**Status:** Verified on public **Arbitrum Sepolia** (`chainId 421614`) on `2026-12-26`. This is a testnet deployment and a single real attested settlement transaction — not a mainnet deployment, production orderflow, or independent-validator run.

## Contract Deployment

| Item | Address / Transaction | Block |
|---|---|---:|
| `ClearNetSettlement` | [`0xc6b85C7e163409D5148740896c32BBEa6D31B176`](https://sepolia.arbiscan.io/address/0xc6b85C7e163409D5148740896c32BBEa6D31B176) | deployed in `341117069` |
| Deploy settlement | [`0xbf03414c…cc7e9`](https://sepolia.arbiscan.io/tx/0xbf03414c97811c8945e32bba03feddc42a1d49f79b8a0fec36e9f680701cc7e9) | `341117069` |
| `UniswapV3Adapter` | [`0xB0D055315B29f62607a91a0620408aa0E30e83F9`](https://sepolia.arbiscan.io/address/0xB0D055315B29f62607a91a0620408aa0E30e83F9) | deployed in `341117080` |
| Deploy V3 adapter | [`0x1bfbdd7f…89e2a`](https://sepolia.arbiscan.io/tx/0x1bfbdd7f259c369fd716a128477d2be4a4b73ed5b60cbd77ba38b4abeb189e2a) | `341117080` |
| Register `v3_weth_usdc_5` pool | [`0x10c6ee0d…34b78`](https://sepolia.arbiscan.io/tx/0x10c6ee0d55ad4c71606eaf498a96538351d673b6cf894d99d42438dc19c34b78) | `341117092` |

- Deployer / owner: `0x8E0Fea1a7f77364f43e9c9D0EA69289c77448544`
- Appointed attester: `0x8E0Fea1a7f77364f43e9c9D0EA69289c77448544` (same EOA in this testnet run; see caveats)
- Uniswap V3 router: `0x101F443B4d1b059569D643917553c771E1b9663E` (SwapRouter02)
- Canonical factory: `0x248AB79Bbb9bC29bB72f7Cd42F17e054Fc40188e`
- Registered pool: `0x6F112d524DC998381C09b4e53C7e5e2cc260f877` (WETH/USDC, fee `500` = 0.05%)
- Pool hash: `0xf29c90f2f20b2fe5fbeacde11a9c47c5d0475a4f2d77baef60480e8e57625056`

## Attested Settlement Transaction

| Field | Value |
|---|---|
| Transaction | [`0x23098e1f6df32d9e1e045d656cc3dbe7149953a382ab0dbd9b02dc76935b3ea5`](https://sepolia.arbiscan.io/tx/0x23098e1f6df32d9e1e045d656cc3dbe7149953a382ab0dbd9b02dc76935b3ea5) |
| Block / status | `341117691` / `0x1` |
| Round ID | `clearnet_arbitrum_sepolia_live_v1` |
| Round ID hash | `0x2d81fbce76173b1936ef951c1e28eac6cb9c8b3b9c625b6364a2bcd9489754eb` |
| Settlement digest | `0x062ee5b2e4c98a8176228f6b215c11eedbe21cf0fcede031c221941a31ffd2bf` |
| Intent | User `0xDdc9503e3205EA834cd9BBe640bCE68adAF95643` signs one `WETH -> USDC` swap, nonce `1`, deadline `1798266084` |
| Input | `0.001 WETH` (`1000000000000000` wei) |
| Router quote | `2.478319 USDC` |
| Attested fill | `2.428752 USDC` delivered to the intent signer (`2%` buffer below quote) |
| Surplus sweep | [`0x98f6aff3…b29e2`](https://sepolia.arbiscan.io/tx/0x98f6aff3d6230a5bec8857674af5edf83cfe0a23f9527ea5c4d5fd3ad48b29e2) rescued `0.049567 USDC` to the signer |
| Total received | `2.478319 USDC` |

The settlement transaction calls `settleBatch(bytes32,(address,address,address,uint256,uint256,uint256,uint256,bool)[],bytes[],(uint256,uint256,uint256)[],(address,bytes32,address,address,uint256,uint256)[],bytes)` (selector `0x26d6d335`). The V3 adapter first tries the canonical SwapRouter selector and falls back to SwapRouter02's `0x04e45aaf`; the live Arbitrum Sepolia router used SwapRouter02.

Historical token balances read by the verifier at block `341117690` (pre), `341117691` (post-settlement), and `341117731` (post-rescue):

| Token / holder | Pre | Post-settlement | Post-rescue |
|---|---:|---:|---:|
| User WETH | `1000000000000000` | `0` | `0` |
| User USDC | `0` | `2428752` | `2478319` |
| Settlement WETH | `0` | `0` | `0` |
| Settlement USDC | `0` | `49567` | `0` |

## Reproduce the Verification

```bash
# No network: validates proof/deployment consistency, calldata decoding, EIP-712
# intent signature, settlement digest, attester signature and balance arithmetic.
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B scripts/verify_arbitrum_settlement_proof.py --offline

# Full read-only check against Arbitrum Sepolia JSON-RPC: deployment receipts,
# contract code, attester/owner/router/factory/pool registration, exact on-chain
# calldata, BatchSettled/IntentSettled/TokenRescued logs, used nonce, and
# historical ERC-20 balances at the recorded blocks.
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B scripts/verify_arbitrum_settlement_proof.py
```

**Online RPC requirement (checked `2026-12-30`):** offline bundle/signature verification passes, but full online verification currently needs an archive-capable RPC. The recorded default endpoint no longer serves the historical state required for the ERC-20 balance `eth_call`s at blocks `341117690`, `341117691`, and `341117731` (`historical state ... is not available`).

No private keys or mnemonics are stored in the proof, deployment record, config, or this document. The ephemeral intent-user key used for the live swap was kept outside the repository; the small USDC balance left with that user is testnet dust and is not recoverable from repository artifacts.

## Honest Caveats

- **Testnet, single settlement:** This demonstrates the deployed Solidity contracts, ABI encoding, EIP-712 attestation path and a real Uniswap V3 swap on a public testnet. It is not mainnet evidence, a multi-intent batch, or a durable production service.
- **Deployer and attester are the same EOA:** The live proof demonstrates the attester authorization path, but not separation between contract ownership and validator/attester signing authority. Production should use a distinct owner/deployer and attester (and ideally multisig/governance ownership).
- **Attester approval is not round-winner proof:** `settleBatch` accepts an owner-appointed attester signature over the exact batch. That proves the attester approved the batch; it does not by itself prove the batch was the deterministic verifier's winning Bittensor round plan. Production should tie attestation to the validator set or threshold signatures rather than one operator key.
- **Full surplus delivery was not atomic in this proof:** The attested swap/fill (`2.428752 USDC`) was atomic inside `settleBatch`, but the remaining `0.049567 USDC` surplus was swept afterwards in a separate owner-only `rescueToken` transaction (`0x98f6aff3…b29e2`). If the owner does not rescue, the fill remains with the user but the surplus stays in settlement.
- **Online RPC dependency:** Full online re-verification currently needs an archive-capable RPC because the recorded default endpoint no longer serves the required historical state; the offline bundle verifier remains self-contained and passing.
- **Only V3 is live-deployed:** `UniswapV2Adapter` and `CurveAdapter` have the same code-level coverage through the 21 Foundry tests (including atomic settlement through all three adapters) and the local Anvil deployment test, but no public testnet deployment/transaction is claimed for them yet.
- **No always-on production orderflow:** Gateway hosting, persistent public miner endpoints, mainnet pool indexing and independent live-validator consensus remain rollout work; the Bittensor proof artifacts cover the recorded Testnet rounds.

## Artifacts

- [`data/arbitrum_sepolia_settlement_deployment.json`](../data/arbitrum_sepolia_settlement_deployment.json)
- [`data/arbitrum_sepolia_settlement_proof.json`](../data/arbitrum_sepolia_settlement_proof.json)
- [`config/arbitrum_sepolia_adapters.json`](../config/arbitrum_sepolia_adapters.json)
- [`scripts/verify_arbitrum_settlement_proof.py`](../scripts/verify_arbitrum_settlement_proof.py)
