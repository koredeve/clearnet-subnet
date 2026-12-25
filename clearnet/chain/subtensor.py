"""Thin Bittensor SDK v11 adapter (wallets, sr25519, live dict metagraph, ServeAxon, epoch consensus)."""

from __future__ import annotations

import hashlib
import ipaddress
from typing import Any

import bittensor as bt
from bittensor.wallet import Keypair, Wallet
from pydantic import BaseModel


class ChainNeuron(BaseModel):
    uid: int
    hotkey: str
    coldkey: str = ""
    stake_tao: float = 0.0
    validator_permit: bool = False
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


def _decode_axon_ip(ip_val: Any, ip_type: Any) -> str:
    if isinstance(ip_val, str) and "." in ip_val:
        return ip_val
    try:
        ip_int = int(ip_val or 0)
        if ip_int <= 0:
            return ""
        if int(ip_type or 4) == 6:
            return str(ipaddress.IPv6Address(ip_int))
        return str(ipaddress.IPv4Address(ip_int))
    except Exception:
        return ""


def _to_float_tao(val: Any, int_is_rao: bool = False) -> float:
    if val is None:
        return 0.0
    if hasattr(val, "tao"):
        return float(val.tao)
    if isinstance(val, int) and int_is_rao:
        return float(val) / 1_000_000_000.0
    try:
        return float(str(val).replace("τ", "").replace(",", "").strip())
    except Exception:
        return 0.0


def parse_metagraph_payload(mg: Any) -> list[ChainNeuron]:
    """Parse Bittensor v11 sub.read('metagraph') dict (or object fallback) into ChainNeuron list."""
    if mg is None:
        return []
    if isinstance(mg, dict):
        hotkeys = mg.get("hotkeys") or []
        coldkeys = mg.get("coldkeys") or []
        stakes = mg.get("total_stake") or mg.get("tao_stake") or mg.get("stake") or []
        permits = mg.get("validator_permit") or []
        axons = mg.get("axons") or []
        neurons: list[ChainNeuron] = []
        for uid, hk in enumerate(hotkeys):
            ck = str(coldkeys[uid]) if uid < len(coldkeys) else ""
            stk = _to_float_tao(stakes[uid], int_is_rao=True) if uid < len(stakes) else 0.0
            perm = bool(permits[uid]) if uid < len(permits) else False
            ax = axons[uid] if uid < len(axons) and isinstance(axons[uid], dict) else {}
            ip = _decode_axon_ip(ax.get("ip", 0), ax.get("ip_type", 4))
            port = int(ax.get("port", 0) or 0)
            neurons.append(
                ChainNeuron(
                    uid=uid,
                    hotkey=str(hk),
                    coldkey=ck,
                    stake_tao=stk,
                    validator_permit=perm,
                    axon_ip=ip,
                    axon_port=port,
                )
            )
        return neurons

    raw_neurons = getattr(mg, "neurons", [])
    out: list[ChainNeuron] = []
    for n in raw_neurons:
        ax = getattr(n, "axon", None)
        ip = str(getattr(ax, "ip", "")) if ax is not None else ""
        port = int(getattr(ax, "port", 0)) if ax is not None else 0
        out.append(
            ChainNeuron(
                uid=int(getattr(n, "uid", 0)),
                hotkey=str(getattr(n, "hotkey", "")),
                coldkey=str(getattr(n, "coldkey", "")),
                stake_tao=_to_float_tao(getattr(n, "stake", 0.0)),
                validator_permit=bool(getattr(n, "validator_permit", False)),
                axon_ip=ip,
                axon_port=port,
            )
        )
    return out


def derive_epoch_seed(
    network: str,
    netuid: int,
    block_number: int,
    block_hash: str = "",
    epoch_length_blocks: int = 10,
) -> tuple[str, int, int]:
    """Derive deterministic (round_id, seed, epoch_block) anchored to chain block/hash."""
    step = max(1, epoch_length_blocks)
    epoch_block = (int(block_number) // step) * step
    tag = f"clearnet:{network}:{netuid}:{epoch_block}:{block_hash}"
    digest = hashlib.sha256(tag.encode("utf-8")).digest()
    seed = int.from_bytes(digest[:8], "big")
    round_id = f"sn{netuid}_blk{epoch_block}"
    return round_id, seed, epoch_block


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
    """Bittensor v11 chain client using unified Subtensor, read('metagraph'), ServeAxon & SetWeights."""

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
        self.last_weight_block: int = -1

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

    def get_current_block(self) -> int:
        return int(self.subtensor.block)

    def get_block_hash(self, block_number: int, strict: bool = True) -> str:
        try:
            info = self.subtensor.block_info(block_number)
            if isinstance(info, dict) and info.get("hash"):
                return str(info["hash"])
            h = getattr(info, "hash", None) or getattr(info, "block_hash", None)
            if h:
                return str(h)
        except Exception as exc:
            if strict:
                raise RuntimeError(
                    f"Failed to fetch canonical block hash for block {block_number}: {exc}"
                ) from exc
        if strict:
            raise RuntimeError(f"Failed to fetch canonical block hash for block {block_number}")
        return f"blk_{block_number}"

    def get_balance_tao(self, ss58_address: str | None = None) -> float:
        addr = ss58_address or self.wallet.coldkeypub.ss58_address
        bal = self.subtensor.read("balance", coldkey_ss58=addr)
        return _to_float_tao(bal)

    def get_metagraph_neurons(self) -> list[ChainNeuron]:
        """Read live neurons from the configured Bittensor v11 subnet metagraph dict."""
        if self.netuid <= 0:
            return []
        mg = self.subtensor.read("metagraph", netuid=self.netuid)
        return parse_metagraph_payload(mg)

    def get_weights_rate_limit(self) -> int:
        if self.netuid <= 0:
            return 100
        try:
            hp = self.subtensor.read("subnet_hyperparameters", netuid=self.netuid)
            if isinstance(hp, dict) and "weights_rate_limit" in hp:
                return int(hp["weights_rate_limit"])
            mg = self.subtensor.read("metagraph", netuid=self.netuid)
            if isinstance(mg, dict) and "weights_rate_limit" in mg:
                return int(mg["weights_rate_limit"])
        except Exception:
            pass
        return 100

    def get_epoch_seed(self, epoch_length_blocks: int = 10) -> tuple[str, int, int]:
        """Anchor round_id + seed to chain block so independent validators agree (fail-closed)."""
        cur_blk = self.get_current_block()
        epoch_blk = (cur_blk // max(1, epoch_length_blocks)) * max(1, epoch_length_blocks)
        blk_hash = self.get_block_hash(epoch_blk, strict=True)
        return derive_epoch_seed(self.network, self.netuid, cur_blk, blk_hash, epoch_length_blocks)

    def serve_axon(self, ip: str, port: int, protocol: int = 4, version: int = 1) -> dict[str, Any]:
        """Publish this miner's HTTP endpoint on Subtensor via bt.ServeAxon."""
        if self.netuid <= 0:
            raise ValueError("Cannot ServeAxon when netuid <= 0")
        intent = bt.ServeAxon(netuid=self.netuid, ip=ip, port=port, protocol=protocol, version=version)
        res = self.subtensor.execute(intent, self.wallet)
        if hasattr(res, "raise_for_failure"):
            res.raise_for_failure()
        d = res.to_dict() if hasattr(res, "to_dict") else {}
        return {
            "netuid": self.netuid,
            "ip": ip,
            "port": port,
            "extrinsic_id": str(getattr(res, "extrinsic_id", None) or d.get("extrinsic_id") or "") or None,
            "block_hash": str(getattr(res, "block_hash", None) or d.get("block_hash") or "") or None,
            "explorer_url": str(getattr(res, "explorer_url", None) or d.get("explorer_url") or "") or None,
        }

    def submit_weights(
        self,
        weights: dict[int, float],
        respect_rate_limit: bool = True,
        raise_on_error: bool = False,
    ) -> WeightSubmitResult:
        """Submit normalized weights to Subtensor using Bittensor v11 SetWeights intent safely."""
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

        try:
            cur_blk = self.get_current_block()
            if respect_rate_limit and self.last_weight_block >= 0:
                rate_lim = self.get_weights_rate_limit()
                if cur_blk - self.last_weight_block < rate_lim:
                    return WeightSubmitResult(
                        submitted=False,
                        dry_run=False,
                        network=self.network,
                        netuid=self.netuid,
                        uids=uids,
                        weights=vals,
                        block_number=cur_blk,
                        detail=f"cooldown: {rate_lim - (cur_blk - self.last_weight_block)} blocks remaining",
                    )

            intent = bt.SetWeights(netuid=self.netuid, uids=uids, weights=vals)
            plan: Any = self.subtensor.plan(intent, self.wallet)
            result: Any = self.subtensor.execute(intent, self.wallet)
            if hasattr(result, "raise_for_failure"):
                result.raise_for_failure()
            self.last_weight_block = cur_blk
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
                block_number=cur_blk,
                detail=f"planned={type(plan).__name__} msg={msg}".strip(),
            )
        except Exception as exc:
            if raise_on_error:
                raise
            return WeightSubmitResult(
                submitted=False,
                dry_run=False,
                network=self.network,
                netuid=self.netuid,
                uids=uids,
                weights=vals,
                detail=f"submit_weights_skipped: {exc}",
            )
