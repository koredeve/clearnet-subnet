"""Thin Bittensor SDK v11 adapter (wallets, sr25519 signatures, metagraph, set_weights)."""

from __future__ import annotations

from typing import Any

import bittensor as bt
from bittensor.wallet import Keypair, Wallet
from pydantic import BaseModel


class ChainNeuron(BaseModel):
    uid: int
    hotkey: str
    coldkey: str = ""
    stake_tao: float = 0.0
    axon_ip: str = ""
    axon_port: int = 0


class WeightSubmitResult(BaseModel):
    submitted: bool
    dry_run: bool
    network: str
    netuid: int
    uids: list[int]
    weights: list[float]
    extrinsic_id: str | None = None
    block_hash: str | None = None
    explorer_url: str | None = None
    tx_hash: str | None = None
    block_number: int | None = None
    detail: str = ""


def create_ephemeral_keypair() -> Keypair:
    """Create an in-memory sr25519 keypair (useful for tests/local dev without disk files)."""
    mnemonic = Keypair.generate_mnemonic()
    return Keypair.create_from_mnemonic(mnemonic)


def sign_message(keypair: Keypair, message: bytes) -> str:
    """Sign raw bytes with a Bittensor sr25519 Keypair and return hex signature."""
    sig = keypair.sign(message)
    return bytes(sig).hex()


def verify_signature(ss58_address: str, message: bytes, signature_hex: str) -> bool:
    """Verify a hex sr25519 signature against a Bittensor SS58 hotkey address."""
    if not ss58_address or not signature_hex:
        return False
    try:
        sig_bytes = bytes.fromhex(signature_hex)
        if len(sig_bytes) != 64:
            return False
        pub_kp = Keypair(ss58_address=ss58_address)
        return bool(pub_kp.verify(message, sig_bytes))
    except Exception:
        return False


class ChainClient:
    """Bittensor v11 chain client using the unified Subtensor + SetWeights intent API."""

    def __init__(
        self,
        network: str = "test",
        netuid: int = 0,
        wallet_name: str = "clearnet_test_validator",
        hotkey_name: str = "default",
        dry_run: bool = True,
    ) -> None:
        self.network = network
        self.netuid = netuid
        self.wallet_name = wallet_name
        self.hotkey_name = hotkey_name
        self.dry_run = dry_run
        self._subtensor: bt.Subtensor | None = None
        self._wallet: Wallet | None = None

    @property
    def subtensor(self) -> bt.Subtensor:
        if self._subtensor is None:
            self._subtensor = bt.Subtensor(network=self.network)
        return self._subtensor

    @property
    def wallet(self) -> Wallet:
        if self._wallet is None:
            self._wallet = Wallet(name=self.wallet_name, hotkey=self.hotkey_name)
        return self._wallet

    def get_balance_tao(self, ss58_address: str | None = None) -> float:
        addr = ss58_address or self.wallet.coldkeypub.ss58_address
        bal = self.subtensor.read("balance", coldkey_ss58=addr)
        try:
            return float(bal.tao)
        except Exception:
            return float(str(bal).replace("τ", "").strip())

    def get_metagraph_neurons(self) -> list[ChainNeuron]:
        """Read live neurons from the configured Bittensor subnet metagraph."""
        if self.netuid <= 0:
            return []
        mg = self.subtensor.read("metagraph", netuid=self.netuid)
        if mg is None:
            return []
        neurons: list[ChainNeuron] = []
        raw_neurons = getattr(mg, "neurons", [])
        for n in raw_neurons:
            uid = int(getattr(n, "uid", 0))
            hotkey = str(getattr(n, "hotkey", ""))
            coldkey = str(getattr(n, "coldkey", ""))
            stake_obj = getattr(n, "stake", 0.0)
            stake = float(getattr(stake_obj, "tao", stake_obj) or 0.0)
            axon = getattr(n, "axon", None)
            ip = str(getattr(axon, "ip", "")) if axon is not None else ""
            port = int(getattr(axon, "port", 0)) if axon is not None else 0
            neurons.append(
                ChainNeuron(
                    uid=uid,
                    hotkey=hotkey,
                    coldkey=coldkey,
                    stake_tao=stake,
                    axon_ip=ip,
                    axon_port=port,
                )
            )
        return neurons

    def submit_weights(self, weights: dict[int, float]) -> WeightSubmitResult:
        """Submit normalized weights to Subtensor using Bittensor v11 SetWeights intent."""
        ordered = [(int(uid), float(w)) for uid, w in sorted(weights.items()) if w > 0.0]
        uids = [u for u, _ in ordered]
        vals = [w for _, w in ordered]

        if not uids:
            return WeightSubmitResult(
                submitted=False,
                dry_run=self.dry_run,
                network=self.network,
                netuid=self.netuid,
                uids=[],
                weights=[],
                detail="no positive weights to submit",
            )

        if self.dry_run or self.netuid <= 0:
            return WeightSubmitResult(
                submitted=False,
                dry_run=True,
                network=self.network,
                netuid=self.netuid,
                uids=uids,
                weights=vals,
                detail="dry_run or netuid not yet registered",
            )

        intent = bt.SetWeights(netuid=self.netuid, uids=uids, weights=vals)
        plan: Any = self.subtensor.plan(intent, self.wallet)
        result: Any = self.subtensor.execute(intent, self.wallet)
        if hasattr(result, "raise_for_failure"):
            result.raise_for_failure()
        r_dict = result.to_dict() if hasattr(result, "to_dict") else {}
        ext_id = getattr(result, "extrinsic_id", None) or r_dict.get("extrinsic_id")
        blk_hash = getattr(result, "block_hash", None) or r_dict.get("block_hash")
        exp_url = getattr(result, "explorer_url", None) or r_dict.get("explorer_url")
        msg = getattr(result, "message", None) or r_dict.get("message") or ""
        return WeightSubmitResult(
            submitted=True,
            dry_run=False,
            network=self.network,
            netuid=self.netuid,
            uids=uids,
            weights=vals,
            extrinsic_id=str(ext_id) if ext_id else None,
            block_hash=str(blk_hash) if blk_hash else None,
            explorer_url=str(exp_url) if exp_url else None,
            tx_hash=str(ext_id or blk_hash) if (ext_id or blk_hash) else None,
            detail=f"planned={type(plan).__name__} msg={msg}".strip(),
        )
