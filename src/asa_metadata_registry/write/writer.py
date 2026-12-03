from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from algokit_utils import (
    AlgoAmount,
    AssetInformation,
    CommonAppCallParams,
    PaymentParams,
    SendAtomicTransactionComposerResults,
    SendParams,
    SigningAccount,
)
from algosdk.atomic_transaction_composer import TransactionSigner
from algosdk.transaction import ApplicationCallTxn, PaymentTxn

from .. import constants as const
from .. import flags
from ..codec import b64_decode
from ..errors import (
    AsaMetadataRegistryError,
    AsaNotFoundError,
    InvalidFlagIndexError,
    InvalidSliceError,
    MetadataHashMismatchError,
    MetadataNotFoundError,
    MissingAppClientError,
)
from ..generated.asa_metadata_registry_client import (
    AsaMetadataRegistryClient,
    AsaMetadataRegistryComposer,
)
from ..hashing import compute_arc3_metadata_hash
from ..models import AssetMetadata, AssetMetadataBox, MbrDelta, RegistryParameters
from ..read.avm import AsaMetadataRegistryAvmRead, SimulateOptions
from ..validation import (
    ARC3_PROPERTIES_FLAG_TO_KEY,
    decode_metadata_json,
    is_arc3_asa,
    validate_arc3_properties,
    validate_arc3_schema,
    validate_arc3_values,
    validate_flag_properties,
)

_FEE_USAGE_SCALE = 1_000_000  # `group-usage` is in millionths of the min fee
_FEE_PROBE_TXNS = 4 * const.MAX_GROUP_SIZE  # min fees carried by the probing group

_BOX_REFERENCE_BYTES = 2048  # Box I/O budget per box reference (consensus v41)
_BOX_REFERENCES_PER_APP_CALL = 8


def _chunks_for_create(
    metadata: AssetMetadata, params: RegistryParameters | None = None
) -> list[bytes]:
    return metadata.body.chunked_payload(params=params)


def _chunks_for_replace(
    metadata: AssetMetadata, params: RegistryParameters | None = None
) -> list[bytes]:
    return metadata.body.chunked_payload(params=params)


def _box_io_extra_resources(box_size: int, *, other_app_calls: int = 0) -> int:
    """
    `extra_resources` calls needed to cover the Box I/O budget of a `box_size` bytes box.

    The head call spends one reference slot on the asset (seven box references left);
    every other app call in the group (extra payloads, extra resources) adds eight.
    """
    head_capacity = (_BOX_REFERENCES_PER_APP_CALL - 1) * _BOX_REFERENCE_BYTES
    call_capacity = _BOX_REFERENCES_PER_APP_CALL * _BOX_REFERENCE_BYTES
    needed_calls = max(0, -(-(box_size - head_capacity) // call_capacity))
    return max(0, needed_calls - other_app_calls)


def _chunks_for_slice(payload: bytes, max_size: int) -> list[bytes]:
    if max_size <= 0:
        raise ValueError("max_size must be > 0")
    if payload == b"":
        return [b""]
    return [payload[i : i + max_size] for i in range(0, len(payload), max_size)]


def _append_extra_payload(
    composer: AsaMetadataRegistryComposer,
    *,
    asset_id: int,
    chunks: Sequence[bytes],
    sender: str,
    signer: TransactionSigner,
) -> None:
    """
    Append `arc89_extra_payload` calls for chunks[1:].
    """
    for i, chunk in enumerate(chunks[1:]):
        composer.arc89_extra_payload(
            args=(asset_id, chunk),
            params=CommonAppCallParams(
                sender=sender,
                signer=signer,
                note=i.to_bytes(8, "big", signed=False),
                static_fee=AlgoAmount(micro_algo=0),
            ),
        )


def _append_extra_resources(
    composer: AsaMetadataRegistryComposer,
    *,
    count: int,
    sender: str,
    signer: TransactionSigner,
) -> None:
    """
    Append `extra_resources` calls to increase resource budget.

    ARC-89 includes this utility method to make large read/write groups easier to simulate/send.
    """
    if count <= 0:
        return

    for i in range(count):
        composer.extra_resources(
            params=CommonAppCallParams(
                sender=sender,
                signer=signer,
                note=i.to_bytes(8, "big", signed=False),
                static_fee=AlgoAmount(micro_algo=0),
            )
        )


def _parse_metadata_box(
    client: AsaMetadataRegistryClient, asset_id: int
) -> AssetMetadataBox | None:
    """Read and parse the metadata box for `asset_id`, or return None if not found."""
    try:
        box_value = client.state.box.asset_metadata.get_value(asset_id)
    except Exception as ex:
        code = getattr(ex, "code", None)
        if code == 404 or (
            not isinstance(code, int) and "box not found" in str(ex).lower()
        ):
            return None
        raise
    return (
        AssetMetadataBox.parse(asset_id=asset_id, value=box_value)
        if box_value is not None
        else None
    )


def _get_asa_params(
    client: AsaMetadataRegistryClient, asset_id: int
) -> AssetInformation:
    """Raise AsaNotFoundError if the ASA does not exist on-chain."""
    try:
        asa_params = client.algorand.asset.get_by_id(asset_id)
    # TODO: Use less general exception when/if AlgoKit Utils exposes Algod's errors.
    except Exception as ex:
        msg = str(ex).lower()
        if "not exist" in msg:
            raise AsaNotFoundError(f"Asset {asset_id} does not exist.") from ex
        raise
    return asa_params


def _asa_bytes(value: object) -> bytes:
    """Normalize an ASA bytes field (AlgoKit Utils returns algod's base64 string)."""
    if isinstance(value, str):
        return b64_decode(value)
    return bytes(value) if isinstance(value, bytes | bytearray) else b""


def _verify_asa_am(asa: AssetInformation, metadata: AssetMetadata) -> None:
    """Raise unless `metadata` matches a nonzero ASA `am`, which the registry copies unchecked."""
    am = _asa_bytes(asa.metadata_hash)
    if not any(am):
        return
    metadata.compute_metadata_hash(asa_am=am)  # immutable; native non-ARC-3 hash
    arc3 = metadata.is_arc3_compliant or is_arc3_asa(
        name=_asa_bytes(asa.asset_name_b64), url=_asa_bytes(asa.url_b64)
    )
    if arc3 and compute_arc3_metadata_hash(metadata.body.raw_bytes) != am:
        raise MetadataHashMismatchError(
            f"ASA {metadata.asset_id} am does not match the ARC-3 hash of the metadata "
            "bytes; pass the original file bytes, or verify_am=False."
        )


@dataclass(frozen=True, slots=True)
class WriteOptions:
    """
    Controls how ARC-89 write groups are built and sent.

    Notes:
    - Algorand supports *fee pooling* in groups; this SDK sets fee=0 on most txns
      and pools fees on the first app call via `static_fee`.
    - The fee pool is the fee simulate reports for the group (one simulate per build).
    - `fee_padding_txns` adds extra min-fee units to the fee pool, for what the unsigned
      probe cannot see (signature surcharges, state changed before the send).
    - `fee_pool` (microAlgos) sets the fee pool as is and skips the simulate: for groups
      valid only inside a larger group, which the caller sizes.
    - The groups carry no resource references: with `populate_app_call_resources=False`
      the caller must add them to the composer.
    - The MBR payment is built with the group: send it within the validity window.
    """

    extra_resources: int = 0
    fee_padding_txns: int = 0
    cover_app_call_inner_transaction_fees: bool = True
    populate_app_call_resources: bool = True
    fee_pool: int | None = None

    def __post_init__(self) -> None:
        if self.extra_resources < 0 or self.fee_padding_txns < 0:
            raise ValueError("extra_resources and fee_padding_txns must be >= 0")
        if self.fee_pool is not None and self.fee_pool < 0:
            raise ValueError("fee_pool must be >= 0")


@dataclass(slots=True)
class AsaMetadataRegistryWrite:
    """
    Write API for ARC-89.

    This wraps the generated AlgoKit AppClient to:
    - split metadata into payload chunks
    - build atomic groups (create/replace/delete + extra payload)
    - optionally simulate before sending
    """

    client: AsaMetadataRegistryClient
    params: RegistryParameters | None = None

    def __post_init__(self) -> None:
        if self.client is None:
            raise MissingAppClientError(
                "Write module requires a generated AsaMetadataRegistryClient"
            )

    def _params(self) -> RegistryParameters:
        if self.params is not None:
            return self.params
        # Prefer on-chain registry parameters (simulate).
        self.params = AsaMetadataRegistryAvmRead(
            self.client
        ).arc89_get_metadata_registry_parameters()
        return self.params

    def _use_signer(self, account: SigningAccount) -> None:
        """Register the signer of `account` for the plain transactions of the group."""
        signer = getattr(account, "signer", None)
        if signer is not None:
            self.client.algorand.account.set_signer(account.address, signer)

    def _box_extra_resources(self, asset_id: int) -> int:
        """`extra_resources` calls to touch the current box of `asset_id`."""
        box = _parse_metadata_box(self.client, asset_id)
        if box is None:
            return 0
        return _box_io_extra_resources(self._params().header_size + box.body.size)

    def _affordable_fee(self, group: AsaMetadataRegistryComposer) -> int:
        """MicroAlgos the fee payer of `group` can spend on fees, after its payments in the group."""
        txns = [t.txn for t in group.composer().build().atc.clone().txn_list]
        payer = next(t.sender for t in txns if isinstance(t, ApplicationCallTxn))
        account = self.client.algorand.account.get_information(payer)
        paid = sum(
            t.amt for t in txns if isinstance(t, PaymentTxn) and t.sender == payer
        )
        return int(account.amount.micro_algo - account.min_balance.micro_algo - paid)

    def _sized(
        self,
        build: Callable[[int], AsaMetadataRegistryComposer],
        options: WriteOptions,
    ) -> AsaMetadataRegistryComposer:
        """Build the group with the fee simulate reports for it (`group-usage`)."""
        if options.fee_pool is not None:
            return build(options.fee_pool)
        min_fee = self.client.algorand.get_suggested_params().min_fee
        probe_fee = _FEE_PROBE_TXNS * min_fee

        def simulate(fee_pool: int) -> Any:
            return (
                build(fee_pool)
                .simulate(allow_unnamed_resources=True, skip_signatures=True)
                .simulate_response
            )

        try:
            response = simulate(probe_fee)
        except Exception as ex:
            # Simulate checks the balances: a sender that cannot spend the probe fee gets
            # what it can spend
            affordable = self._affordable_fee(build(0))
            if not 0 < affordable < probe_fee:
                raise
            try:
                response = simulate(affordable)
            except Exception:
                raise ex from None
        usage = (response or {}).get("txn-groups", [{}])[0].get("group-usage")
        if usage is None:
            raise AsaMetadataRegistryError("simulate did not report the group usage")
        fee = -(-min_fee * usage // _FEE_USAGE_SCALE)
        return build(fee + options.fee_padding_txns * min_fee)

    # ------------------------------------------------------------------
    # Group builders
    # ------------------------------------------------------------------

    def build_create_metadata_group(
        self,
        *,
        asset_manager: SigningAccount,
        metadata: AssetMetadata,
        options: WriteOptions | None = None,
    ) -> AsaMetadataRegistryComposer:
        """
        Build (but do not send) an ARC-89 create metadata group.

        Returns the generated client's composer, so callers can `.simulate()` or `.send()`.
        """
        self._use_signer(asset_manager)
        opt = options or WriteOptions()
        params = self._params()

        metadata.body.validate_size(params)
        chunks = _chunks_for_create(metadata, params)
        io_extra = _box_io_extra_resources(
            params.header_size + metadata.body.size, other_app_calls=len(chunks) - 1
        )

        # Determine MBR delta via on-chain getter (simulate).
        mbr_delta = AsaMetadataRegistryAvmRead(
            self.client
        ).arc89_get_metadata_mbr_delta(
            asset_id=metadata.asset_id,
            new_size=metadata.body.size,
        )

        # Build payment txn for MBR delta (fee pooled).
        pay_amount = mbr_delta.amount if mbr_delta.is_positive else 0

        def build(fee_pool: int) -> AsaMetadataRegistryComposer:
            mbr_payment = self.client.algorand.create_transaction.payment(
                PaymentParams(
                    sender=asset_manager.address,
                    receiver=self.client.app_address,
                    amount=AlgoAmount(micro_algo=pay_amount),
                    static_fee=AlgoAmount(micro_algo=0),
                )
            )
            composer = self.client.new_group()
            composer.arc89_create_metadata(
                args=(
                    metadata.asset_id,
                    metadata.flags.reversible_byte,
                    metadata.flags.irreversible_byte,
                    metadata.body.size,
                    chunks[0],
                    mbr_payment,
                ),
                params=CommonAppCallParams(
                    sender=asset_manager.address,
                    signer=asset_manager.signer,
                    static_fee=AlgoAmount(micro_algo=fee_pool),
                ),
            )

            _append_extra_payload(
                composer,
                asset_id=metadata.asset_id,
                chunks=chunks,
                sender=asset_manager.address,
                signer=asset_manager.signer,
            )
            _append_extra_resources(
                composer,
                count=io_extra + opt.extra_resources,
                sender=asset_manager.address,
                signer=asset_manager.signer,
            )
            return composer

        return self._sized(build, opt)

    def build_replace_metadata_group(
        self,
        *,
        asset_manager: SigningAccount,
        metadata: AssetMetadata,
        options: WriteOptions | None = None,
        assume_current_size: int | None = None,
    ) -> AsaMetadataRegistryComposer:
        """
        Build a replace group, automatically choosing `replace_metadata` or `replace_metadata_larger`.

        If you already know the current on-chain metadata size, pass `assume_current_size` to avoid
        an extra simulate read.
        """
        self._use_signer(asset_manager)
        opt = options or WriteOptions()
        avm = AsaMetadataRegistryAvmRead(self.client)

        current_size = assume_current_size
        if current_size is None:
            pagination = avm.arc89_get_metadata_pagination(asset_id=metadata.asset_id)
            current_size = pagination.metadata_size

        if metadata.body.size <= current_size:
            return self._build_replace_smaller_or_equal(
                asset_manager=asset_manager,
                metadata=metadata,
                options=opt,
                current_size=current_size,
            )
        return self._build_replace_larger(
            asset_manager=asset_manager, metadata=metadata, options=opt
        )

    def _build_replace_smaller_or_equal(
        self,
        *,
        asset_manager: SigningAccount,
        metadata: AssetMetadata,
        options: WriteOptions,
        current_size: int,
    ) -> AsaMetadataRegistryComposer:
        params = self._params()
        metadata.body.validate_size(params)
        chunks = _chunks_for_replace(metadata, params)
        # The whole existing box is touched (resize), size the I/O budget on it.
        io_extra = _box_io_extra_resources(
            params.header_size + current_size, other_app_calls=len(chunks) - 1
        )

        def build(fee_pool: int) -> AsaMetadataRegistryComposer:
            composer = self.client.new_group()
            composer.arc89_replace_metadata(
                args=(metadata.asset_id, metadata.body.size, chunks[0]),
                params=CommonAppCallParams(
                    sender=asset_manager.address,
                    signer=asset_manager.signer,
                    static_fee=AlgoAmount(micro_algo=fee_pool),
                ),
            )
            _append_extra_payload(
                composer,
                asset_id=metadata.asset_id,
                chunks=chunks,
                sender=asset_manager.address,
                signer=asset_manager.signer,
            )
            _append_extra_resources(
                composer,
                count=io_extra + options.extra_resources,
                sender=asset_manager.address,
                signer=asset_manager.signer,
            )
            return composer

        return self._sized(build, options)

    def _build_replace_larger(
        self,
        *,
        asset_manager: SigningAccount,
        metadata: AssetMetadata,
        options: WriteOptions,
    ) -> AsaMetadataRegistryComposer:
        params = self._params()
        metadata.body.validate_size(params)
        chunks = _chunks_for_replace(metadata, params)
        io_extra = _box_io_extra_resources(
            params.header_size + metadata.body.size, other_app_calls=len(chunks) - 1
        )

        avm = AsaMetadataRegistryAvmRead(self.client)
        mbr_delta = avm.arc89_get_metadata_mbr_delta(
            asset_id=metadata.asset_id, new_size=metadata.body.size
        )

        pay_amount = mbr_delta.amount if mbr_delta.is_positive else 0

        def build(fee_pool: int) -> AsaMetadataRegistryComposer:
            mbr_payment = self.client.algorand.create_transaction.payment(
                PaymentParams(
                    sender=asset_manager.address,
                    receiver=self.client.app_address,
                    amount=AlgoAmount(micro_algo=pay_amount),
                    static_fee=AlgoAmount(micro_algo=0),
                )
            )
            composer = self.client.new_group()
            composer.arc89_replace_metadata_larger(
                args=(metadata.asset_id, metadata.body.size, chunks[0], mbr_payment),
                params=CommonAppCallParams(
                    sender=asset_manager.address,
                    signer=asset_manager.signer,
                    static_fee=AlgoAmount(micro_algo=fee_pool),
                ),
            )
            _append_extra_payload(
                composer,
                asset_id=metadata.asset_id,
                chunks=chunks,
                sender=asset_manager.address,
                signer=asset_manager.signer,
            )
            _append_extra_resources(
                composer,
                count=io_extra + options.extra_resources,
                sender=asset_manager.address,
                signer=asset_manager.signer,
            )
            return composer

        return self._sized(build, options)

    def build_replace_metadata_slice_group(
        self,
        *,
        asset_manager: SigningAccount,
        asset_id: int,
        offset: int,
        payload: bytes,
        options: WriteOptions | None = None,
    ) -> AsaMetadataRegistryComposer:
        """
        Build a group that replaces a slice of the on-chain metadata.

        If `payload` exceeds the registry's replace payload limit, this builds multiple
        `arc89_replace_metadata_slice` calls in one group, adjusting the offset for each chunk.
        """
        self._use_signer(asset_manager)
        opt = options or WriteOptions()
        params = self._params()

        chunks = _chunks_for_slice(payload, params.replace_payload_max_size)
        io_extra = max(0, self._box_extra_resources(asset_id) - (len(chunks) - 1))

        def build(fee_pool: int) -> AsaMetadataRegistryComposer:
            composer = self.client.new_group()

            # First call pays pooled fees.
            composer.arc89_replace_metadata_slice(
                args=(asset_id, offset, chunks[0]),
                params=CommonAppCallParams(
                    sender=asset_manager.address,
                    signer=asset_manager.signer,
                    static_fee=AlgoAmount(micro_algo=fee_pool),
                ),
            )

            # Subsequent calls have 0 fee.
            for i, chunk in enumerate(chunks[1:], start=1):
                composer.arc89_replace_metadata_slice(
                    args=(
                        asset_id,
                        offset + i * params.replace_payload_max_size,
                        chunk,
                    ),
                    params=CommonAppCallParams(
                        sender=asset_manager.address,
                        signer=asset_manager.signer,
                        static_fee=AlgoAmount(micro_algo=0),
                    ),
                )

            _append_extra_resources(
                composer,
                count=io_extra + opt.extra_resources,
                sender=asset_manager.address,
                signer=asset_manager.signer,
            )
            return composer

        return self._sized(build, opt)

    def build_delete_metadata_group(
        self,
        *,
        asset_manager: SigningAccount,
        asset_id: int,
        options: WriteOptions | None = None,
    ) -> AsaMetadataRegistryComposer:
        self._use_signer(asset_manager)
        opt = options or WriteOptions()
        io_extra = self._box_extra_resources(asset_id)

        def build(fee_pool: int) -> AsaMetadataRegistryComposer:
            composer = self.client.new_group()
            composer.arc89_delete_metadata(
                args=(asset_id,),
                params=CommonAppCallParams(
                    sender=asset_manager.address,
                    signer=asset_manager.signer,
                    static_fee=AlgoAmount(micro_algo=fee_pool),
                ),
            )
            _append_extra_resources(
                composer,
                count=io_extra + opt.extra_resources,
                sender=asset_manager.address,
                signer=asset_manager.signer,
            )
            return composer

        return self._sized(build, opt)

    # ------------------------------------------------------------------
    # High-level send helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _send_group(
        *,
        send_params: SendParams | None,
        options: WriteOptions | None = None,
        composer: AsaMetadataRegistryComposer,
        simulate: SimulateOptions | None = None,
    ) -> SendAtomicTransactionComposerResults:
        """
        Send or simulate a transaction group.
        If `simulate` is provided, simulate instead of sending.
        """

        if simulate is not None:
            return composer.simulate(
                allow_more_logs=simulate.allow_more_logs,
                allow_empty_signatures=simulate.allow_empty_signatures,
                allow_unnamed_resources=simulate.allow_unnamed_resources,
                extra_opcode_budget=simulate.extra_opcode_budget,
                exec_trace_config=simulate.exec_trace_config,
                simulation_round=simulate.simulation_round,
                skip_signatures=simulate.skip_signatures,
            )

        if send_params is None:
            opt = options or WriteOptions()
            send_params = SendParams(
                cover_app_call_inner_transaction_fees=opt.cover_app_call_inner_transaction_fees,
                populate_app_call_resources=opt.populate_app_call_resources,
            )

        return composer.send(send_params=send_params)

    def create_metadata(
        self,
        *,
        asset_manager: SigningAccount,
        metadata: AssetMetadata,
        options: WriteOptions | None = None,
        send_params: SendParams | None = None,
        validate_arc3: bool = True,
        verify_am: bool = True,
    ) -> MbrDelta:

        asa_params: AssetInformation | None = None
        if validate_arc3:
            body_json = metadata.body.json
            # An ARC-20 Smart ASA has its own decimals, which may differ from the ASA ones
            if metadata.is_arc20_smart_asa:
                validate_arc3_values(body_json, asa_decimals=None)
            elif "decimals" in body_json:
                asa_params = _get_asa_params(self.client, metadata.asset_id)
                asa_decimals = asa_params.decimals
                validate_arc3_values(body_json, asa_decimals=asa_decimals)
        if verify_am:
            asa_params = asa_params or _get_asa_params(self.client, metadata.asset_id)
            _verify_asa_am(asa_params, metadata)

        composer = self.build_create_metadata_group(
            asset_manager=asset_manager, metadata=metadata, options=options
        )
        result = self._send_group(
            send_params=send_params,
            options=options,
            composer=composer,
        )
        ret_val = result.returns[0].value
        assert isinstance(ret_val, (tuple, list))
        return MbrDelta.from_tuple(ret_val)  # type: ignore[arg-type]

    def replace_metadata(
        self,
        *,
        asset_manager: SigningAccount,
        metadata: AssetMetadata,
        options: WriteOptions | None = None,
        send_params: SendParams | None = None,
        assume_current_size: int | None = None,
        validate_arc3: bool = True,
    ) -> MbrDelta:

        if validate_arc3:
            body_json = metadata.body.json
            # The Flags of the record stay: the new body must still honour them
            box = _parse_metadata_box(self.client, metadata.asset_id)
            # An ARC-20 Smart ASA has its own decimals, which may differ from the ASA ones
            arc20 = box is not None and box.header.flags.reversible.arc20
            if arc20:
                validate_arc3_values(body_json, asa_decimals=None)
            elif "decimals" in body_json:
                asa_params = _get_asa_params(self.client, metadata.asset_id)
                asa_decimals = asa_params.decimals
                validate_arc3_values(body_json, asa_decimals=asa_decimals)
            if box is not None:
                validate_flag_properties(body_json, box.header.flags)
                if box.header.flags.irreversible.arc3:
                    validate_arc3_schema(body_json)

        composer = self.build_replace_metadata_group(
            asset_manager=asset_manager,
            metadata=metadata,
            options=options,
            assume_current_size=assume_current_size,
        )
        result = self._send_group(
            send_params=send_params,
            options=options,
            composer=composer,
        )
        ret_val = result.returns[0].value
        assert isinstance(ret_val, (tuple, list))
        return MbrDelta.from_tuple(ret_val)  # type: ignore[arg-type]

    def replace_metadata_slice(
        self,
        *,
        asset_manager: SigningAccount,
        asset_id: int,
        offset: int,
        payload: bytes,
        options: WriteOptions | None = None,
        send_params: SendParams | None = None,
        validate: bool = True,
    ) -> None:
        if validate:
            # ARC-89: clients MUST validate the complete post-replacement Metadata.
            box = _parse_metadata_box(self.client, asset_id)
            if box is None:
                raise MetadataNotFoundError(f"No metadata box for asset {asset_id}")
            body = box.body.raw_bytes
            if offset < 0 or offset + len(payload) > len(body):
                raise InvalidSliceError("Slice exceeds the Metadata size")
            new_body = body[:offset] + payload + body[offset + len(payload) :]
            obj = decode_metadata_json(new_body)
            validate_flag_properties(obj, box.header.flags)
            if box.header.flags.irreversible.arc3:
                validate_arc3_schema(obj)

        composer = self.build_replace_metadata_slice_group(
            asset_manager=asset_manager,
            asset_id=asset_id,
            offset=offset,
            payload=payload,
            options=options,
        )
        self._send_group(
            send_params=send_params,
            options=options,
            composer=composer,
        )

    def delete_metadata(
        self,
        *,
        asset_manager: SigningAccount,
        asset_id: int,
        options: WriteOptions | None = None,
        send_params: SendParams | None = None,
    ) -> MbrDelta:
        composer = self.build_delete_metadata_group(
            asset_manager=asset_manager, asset_id=asset_id, options=options
        )
        result = self._send_group(
            send_params=send_params,
            options=options,
            composer=composer,
        )
        ret_val = result.returns[0].value
        assert isinstance(ret_val, (tuple, list))
        return MbrDelta.from_tuple(ret_val)  # type: ignore[arg-type]

    # ------------------------------------------------------------------
    # Flag & migration
    # ------------------------------------------------------------------

    def set_reversible_flag(
        self,
        *,
        asset_manager: SigningAccount,
        asset_id: int,
        flag_index: int,
        value: bool,
        options: WriteOptions | None = None,
        send_params: SendParams | None = None,
    ) -> None:
        if not flags.REV_FLG_ARC20 <= flag_index <= flags.REV_FLG_RESERVED_7:
            raise InvalidFlagIndexError(
                f"Invalid reversible flag index: {flag_index}, must be in [0, 7]"
            )

        if value and flag_index in ARC3_PROPERTIES_FLAG_TO_KEY:
            box = _parse_metadata_box(self.client, asset_id)
            if box is not None:
                validate_arc3_properties(
                    box.body.json, ARC3_PROPERTIES_FLAG_TO_KEY[flag_index]
                )

        self._use_signer(asset_manager)
        opt = options or WriteOptions()
        io_extra = self._box_extra_resources(asset_id)

        def build(fee_pool: int) -> AsaMetadataRegistryComposer:
            composer = self.client.new_group()
            composer.arc89_set_reversible_flag(
                args=(asset_id, flag_index, value),
                params=CommonAppCallParams(
                    sender=asset_manager.address,
                    signer=asset_manager.signer,
                    static_fee=AlgoAmount(micro_algo=fee_pool),
                ),
            )
            _append_extra_resources(
                composer,
                count=io_extra + opt.extra_resources,
                sender=asset_manager.address,
                signer=asset_manager.signer,
            )
            return composer

        composer = self._sized(build, opt)

        if send_params is None:
            send_params = SendParams(
                cover_app_call_inner_transaction_fees=opt.cover_app_call_inner_transaction_fees,
                populate_app_call_resources=opt.populate_app_call_resources,
            )
        composer.send(send_params=send_params)

    def set_irreversible_flag(
        self,
        *,
        asset_manager: SigningAccount,
        asset_id: int,
        flag_index: int,
        options: WriteOptions | None = None,
        send_params: SendParams | None = None,
    ) -> None:
        if not flags.IRR_FLG_ARC54 <= flag_index <= flags.IRR_FLG_RESERVED_6:
            raise InvalidFlagIndexError(
                f"Invalid irreversible flag index: {flag_index}, must be in [2, 6]."
                f" Flags 0, 1 are creation only. Flag 7 is reserved to set_immutable."
            )

        self._use_signer(asset_manager)
        opt = options or WriteOptions()
        io_extra = self._box_extra_resources(asset_id)

        def build(fee_pool: int) -> AsaMetadataRegistryComposer:
            composer = self.client.new_group()
            composer.arc89_set_irreversible_flag(
                args=(asset_id, flag_index),
                params=CommonAppCallParams(
                    sender=asset_manager.address,
                    signer=asset_manager.signer,
                    static_fee=AlgoAmount(micro_algo=fee_pool),
                ),
            )
            _append_extra_resources(
                composer,
                count=io_extra + opt.extra_resources,
                sender=asset_manager.address,
                signer=asset_manager.signer,
            )
            return composer

        composer = self._sized(build, opt)

        if send_params is None:
            send_params = SendParams(
                cover_app_call_inner_transaction_fees=opt.cover_app_call_inner_transaction_fees,
                populate_app_call_resources=opt.populate_app_call_resources,
            )
        composer.send(send_params=send_params)

    def set_immutable(
        self,
        *,
        asset_manager: SigningAccount,
        asset_id: int,
        options: WriteOptions | None = None,
        send_params: SendParams | None = None,
    ) -> None:
        self._use_signer(asset_manager)
        opt = options or WriteOptions()
        io_extra = self._box_extra_resources(asset_id)

        def build(fee_pool: int) -> AsaMetadataRegistryComposer:
            composer = self.client.new_group()
            composer.arc89_set_immutable(
                args=(asset_id,),
                params=CommonAppCallParams(
                    sender=asset_manager.address,
                    signer=asset_manager.signer,
                    static_fee=AlgoAmount(micro_algo=fee_pool),
                ),
            )
            _append_extra_resources(
                composer,
                count=io_extra + opt.extra_resources,
                sender=asset_manager.address,
                signer=asset_manager.signer,
            )
            return composer

        composer = self._sized(build, opt)

        if send_params is None:
            send_params = SendParams(
                cover_app_call_inner_transaction_fees=opt.cover_app_call_inner_transaction_fees,
                populate_app_call_resources=opt.populate_app_call_resources,
            )
        composer.send(send_params=send_params)

    def migrate_metadata(
        self,
        *,
        asset_manager: SigningAccount,
        asset_id: int,
        new_registry_id: int,
        options: WriteOptions | None = None,
        send_params: SendParams | None = None,
    ) -> None:
        self._use_signer(asset_manager)
        opt = options or WriteOptions()
        io_extra = self._box_extra_resources(asset_id)

        def build(fee_pool: int) -> AsaMetadataRegistryComposer:
            composer = self.client.new_group()
            composer.arc89_migrate_metadata(
                args=(asset_id, new_registry_id),
                params=CommonAppCallParams(
                    sender=asset_manager.address,
                    signer=asset_manager.signer,
                    static_fee=AlgoAmount(micro_algo=fee_pool),
                ),
            )
            _append_extra_resources(
                composer,
                count=io_extra + opt.extra_resources,
                sender=asset_manager.address,
                signer=asset_manager.signer,
            )
            return composer

        composer = self._sized(build, opt)

        if send_params is None:
            send_params = SendParams(
                cover_app_call_inner_transaction_fees=opt.cover_app_call_inner_transaction_fees,
                populate_app_call_resources=opt.populate_app_call_resources,
            )
        composer.send(send_params=send_params)
