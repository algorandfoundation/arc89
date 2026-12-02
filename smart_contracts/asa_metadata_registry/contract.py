from algopy import (
    Account,
    Asset,
    BoxMap,
    Bytes,
    Global,
    OnCompleteAction,
    String,
    TemplateVar,
    TransactionType,
    Txn,
    UInt64,
    arc4,
    ensure_budget,
    gtxn,
    itxn,
    logged_assert,
    logged_err,
    op,
    urange,
)

from smart_contracts.asa_validation import AsaValidation
from smart_contracts.avm_library import (
    arc90_box_query,
    ceil_div,
    trimmed_itob,
    umin,
)
from smart_contracts.template_vars import TRUSTED_DEPLOYER

from .. import constants as const
from . import abi_types as abi
from . import enums as enums
from . import errors as err
from . import flags as flg
from .arc89_interface import Arc89Interface


class AsaMetadataRegistry(Arc89Interface, AsaValidation, avm_version=13):
    """
    Singleton Application providing ASA metadata via Algod API and AVM
    """

    def __init__(self) -> None:
        self.revision = UInt64(0)

        op.AppParamsSet.app_foreign_box_reads(True)  # noqa: FBT003
        self.asset_metadata = BoxMap(Asset, Bytes, key_prefix="")

    def _metadata_exists(self, asa: Asset) -> bool:
        return asa in self.asset_metadata

    def _is_valid_max_metadata_size(self, metadata_size: UInt64) -> bool:
        return metadata_size <= const.MAX_METADATA_SIZE

    def _is_short_metadata_size(self, metadata_size: UInt64) -> bool:
        return metadata_size <= const.SHORT_METADATA_SIZE

    def _get_metadata_identifiers(self, asa: Asset) -> Bytes:
        return self.asset_metadata.box(asa).extract(
            start_index=const.IDX_METADATA_IDENTIFIERS,
            length=const.METADATA_IDENTIFIERS_SIZE,
        )

    def _set_metadata_identifiers(self, asa: Asset, identifiers: Bytes) -> None:
        self.asset_metadata.box(asa).replace(
            start_index=const.IDX_METADATA_IDENTIFIERS, value=identifiers
        )

    def _is_short(self, asa: Asset) -> bool:
        return op.getbit(
            self._get_metadata_identifiers(asa),
            const.BIT_RIGHTMOST_IDENTIFIER - flg.ID_SHORT,
        )

    def _get_reversible_flags(self, asa: Asset) -> Bytes:
        return self.asset_metadata.box(asa).extract(
            start_index=const.IDX_REVERSIBLE_FLAGS, length=const.REVERSIBLE_FLAGS_SIZE
        )

    def _get_reversible_flag_value(self, asa: Asset, flag: UInt64) -> bool:
        return op.getbit(
            self._get_reversible_flags(asa),
            const.BIT_RIGHTMOST_REV_FLAG - flag,
        )

    def _set_reversible_flag_value(
        self, asa: Asset, flag: UInt64, *, value: bool
    ) -> None:
        updated_flags = op.setbit_bytes(
            self._get_reversible_flags(asa), const.BIT_RIGHTMOST_REV_FLAG - flag, value
        )
        self._set_reversible_flags(asa, updated_flags)

    def _set_reversible_flags(self, asa: Asset, flags: Bytes) -> None:
        self.asset_metadata.box(asa).replace(
            start_index=const.IDX_REVERSIBLE_FLAGS, value=flags
        )

    def _get_irreversible_flags(self, asa: Asset) -> Bytes:
        return self.asset_metadata.box(asa).extract(
            start_index=const.IDX_IRREVERSIBLE_FLAGS,
            length=const.IRREVERSIBLE_FLAGS_SIZE,
        )

    def _set_irreversible_flags(self, asa: Asset, flags: Bytes) -> None:
        self.asset_metadata.box(asa).replace(
            start_index=const.IDX_IRREVERSIBLE_FLAGS, value=flags
        )

    def _get_irreversible_flag_value(self, asa: Asset, flag: UInt64) -> bool:
        return op.getbit(
            self._get_irreversible_flags(asa),
            const.BIT_RIGHTMOST_IRR_FLAG - flag,
        )

    def _set_irreversible_flag_value(self, asa: Asset, flag: UInt64) -> None:
        updated_flags = op.setbit_bytes(
            self._get_irreversible_flags(asa),
            const.BIT_RIGHTMOST_IRR_FLAG - flag,
            True,  # noqa: FBT003
        )
        self._set_irreversible_flags(asa, updated_flags)

    def _get_metadata_hash(self, asa: Asset) -> Bytes:
        return self.asset_metadata.box(asa).extract(
            start_index=const.IDX_METADATA_HASH, length=const.METADATA_HASH_SIZE
        )

    def _set_metadata_hash(self, asa: Asset, metadata_hash: Bytes) -> None:
        self.asset_metadata.box(asa).replace(
            start_index=const.IDX_METADATA_HASH, value=metadata_hash
        )

    def _get_revision(self, asa: Asset) -> UInt64:
        return op.btoi(
            self.asset_metadata.box(asa).extract(
                start_index=const.IDX_REVISION,
                length=const.REVISION_SIZE,
            )
        )

    def _set_revision(self, asa: Asset, revision: UInt64) -> None:
        self.asset_metadata.box(asa).replace(
            start_index=const.IDX_REVISION,
            value=op.itob(revision),
        )

    def _next_revision(self) -> UInt64:
        self.revision += 1
        return self.revision

    def _get_deprecated_by(self, asa: Asset) -> UInt64:
        return op.btoi(
            self.asset_metadata.box(asa).extract(
                start_index=const.IDX_DEPRECATED_BY,
                length=const.DEPRECATED_BY_SIZE,
            )
        )

    def _is_deprecated(self, asa: Asset) -> bool:
        return self._get_deprecated_by(asa) != 0

    def _set_deprecated_by(self, asa: Asset, deprecated_by: UInt64) -> None:
        self.asset_metadata.box(asa).replace(
            start_index=const.IDX_DEPRECATED_BY,
            value=op.itob(deprecated_by),
        )

    def _get_metadata_size(self, asa: Asset) -> UInt64:
        return self.asset_metadata.box(asa).length - const.HEADER_SIZE

    def _append_payload(self, asa: Asset, payload: Bytes) -> None:
        old_asset_metadata_box_size = self.asset_metadata.box(asa).length
        self.asset_metadata.box(asa).resize(
            new_size=old_asset_metadata_box_size + payload.length
        )
        self.asset_metadata.box(asa).replace(
            start_index=old_asset_metadata_box_size, value=payload
        )

    def _is_arc20_smart_asa(self, asa: Asset) -> bool:
        return self._get_reversible_flag_value(asa, UInt64(flg.REV_FLG_ARC20))

    def _is_arc3_metadata(self, asa: Asset) -> bool:
        return self._get_irreversible_flag_value(asa, UInt64(flg.IRR_FLG_ARC3))

    def _is_arc54_burnable(self, asa: Asset) -> bool:
        return self._get_irreversible_flag_value(asa, UInt64(flg.IRR_FLG_ARC54))

    def _is_arc89_native(self, asa: Asset) -> bool:
        return self._get_irreversible_flag_value(asa, UInt64(flg.IRR_FLG_ARC89))

    def _is_immutable(self, asa: Asset) -> bool:
        return self._get_irreversible_flag_value(asa, UInt64(flg.IRR_FLG_IMMUTABLE))

    def _is_registry_call(self, txn: gtxn.Transaction) -> bool:
        return (
            txn.type == TransactionType.ApplicationCall
            and txn.app_id == Global.current_application_id
            and txn.on_completion == OnCompleteAction.NoOp
        )

    def _is_extra_payload_call(self, asa: Asset, txn: gtxn.Transaction) -> bool:
        return (
            self._is_registry_call(txn)
            and txn.app_args(const.ARC4_METHOD_SELECTOR_ARG)
            == arc4.arc4_signature(Arc89Interface.arc89_extra_payload)
            and txn.app_args(const.ARC89_EXTRA_PAYLOAD_ARG_ASSET_ID) == op.itob(asa.id)
        )

    def _is_head_call(self, asa: Asset, txn: gtxn.Transaction) -> bool:
        if not self._is_registry_call(txn):
            return False
        selector = txn.app_args(const.ARC4_METHOD_SELECTOR_ARG)
        return (
            selector == arc4.arc4_signature(Arc89Interface.arc89_create_metadata)
            or selector == arc4.arc4_signature(Arc89Interface.arc89_replace_metadata)
            or selector
            == arc4.arc4_signature(Arc89Interface.arc89_replace_metadata_larger)
        ) and txn.app_args(const.ARC89_HEAD_CALL_ARG_ASSET_ID) == op.itob(asa.id)

    def _read_extra_payload(self, txn: gtxn.Transaction) -> Bytes:
        # This subroutine assumes txn is already validated as an extra payload txn
        return arc4.DynamicBytes.from_bytes(
            txn.app_args(const.ARC89_EXTRA_PAYLOAD_ARG_PAYLOAD)
        ).native

    def _set_metadata_payload(
        self, asa: Asset, metadata_size: UInt64, payload: Bytes
    ) -> None:
        # Erase existing metadata payload
        self.asset_metadata.box(asa).resize(new_size=UInt64(const.HEADER_SIZE))

        # Append provided payload
        self._append_payload(asa, payload)
        logged_assert(
            self._get_metadata_size(asa) <= metadata_size, err.PAYLOAD_OVERFLOW
        )

        # Append the contiguous extra payload calls following this head call (if any)
        group_size = Global.group_size
        group_index = Txn.group_index
        for idx in urange(group_index + 1, group_size):
            txn = gtxn.Transaction(idx)
            if not self._is_extra_payload_call(asa, txn):
                break
            extra_payload = self._read_extra_payload(txn)
            logged_assert(
                self._get_metadata_size(asa) + extra_payload.length <= metadata_size,
                err.PAYLOAD_OVERFLOW,
            )
            self._append_payload(asa, extra_payload)
            logged_assert(
                self._get_metadata_size(asa) <= metadata_size, err.PAYLOAD_OVERFLOW
            )
        logged_assert(
            self._get_metadata_size(asa) == metadata_size,
            err.METADATA_SIZE_MISMATCH,
        )

    def _get_total_pages(self, asa: Asset) -> UInt64:
        """
        Total page count, allowing 0 pages for empty metadata.
        ceil(metadata_size / PAGE_SIZE)
        """
        n = self._get_metadata_size(asa)
        return ceil_div(num=n, den=UInt64(const.PAGE_SIZE))

    def _get_metadata_page(self, asa: Asset, page_index: UInt64) -> Bytes:
        """
        Return the content of the page identified by 0-based index from the HEAD.
        Page `p` covers `[p*PAGE_SIZE, min((p+1)*PAGE_SIZE, metadata_size))`.
        Final page may be shorter; intermediate pages SHOULD be exactly PAGE_SIZE.
        If page_index is out of range (>= total_pages), returns empty bytes.
        """
        ps = UInt64(const.PAGE_SIZE)
        n = self._get_metadata_size(asa)

        start = page_index * ps
        if start >= n:
            # Out-of-range page (including empty metadata with page_index > 0)
            return Bytes(b"")

        remaining = n - start
        length = umin(ps, remaining)

        return self.asset_metadata.box(asa).extract(
            start_index=const.IDX_METADATA + start, length=length
        )

    def _get_slice(self, asa: Asset, offset: UInt64, size: UInt64) -> Bytes:
        return self.asset_metadata.box(asa).extract(
            start_index=const.IDX_METADATA + offset, length=size
        )

    def _get_short_metadata(self, asa: Asset) -> Bytes:
        logged_assert(self._is_short(asa), err.METADATA_NOT_SHORT)
        return self._get_slice(asa, UInt64(0), self._get_metadata_size(asa))

    def _identify_metadata(self, asa: Asset) -> None:
        metadata_size = self._get_metadata_size(asa)
        identifiers = op.setbit_bytes(
            self._get_metadata_identifiers(asa),
            const.BIT_RIGHTMOST_IDENTIFIER - flg.ID_SHORT,
            self._is_short_metadata_size(metadata_size),
        )
        self._set_metadata_identifiers(asa, identifiers)

    def _compute_header_hash(self, asa: Asset, extra_budget: UInt64) -> Bytes:
        # hh = SHA-512/256("arc0089/header" || Metadata Identifiers || Reversible Flags
        # || Irreversible Flags || Metadata Size)
        ensure_budget(required_budget=const.HEADER_HASH_OP_BUDGET + extra_budget)
        domain = Bytes(const.HASH_DOMAIN_HEADER)
        metadata_identifiers = self._get_metadata_identifiers(asa)
        reversible_flags = self._get_reversible_flags(asa)
        irreversible_flags = self._get_irreversible_flags(asa)
        metadata_size = trimmed_itob(
            uint=self._get_metadata_size(asa),
            size=UInt64(const.UINT16_SIZE),
        )
        return op.sha512_256(
            domain
            + metadata_identifiers
            + reversible_flags
            + irreversible_flags
            + metadata_size
        )

    def _compute_page_hash(
        self, page_index: UInt64, page_content: Bytes, extra_budget: UInt64
    ) -> Bytes:
        # ph[i] = SHA-512/256("arc0089/page" || Page Index || Page Size || Page Content)
        ensure_budget(required_budget=const.PAGE_HASH_OP_BUDGET + extra_budget)
        domain = Bytes(const.HASH_DOMAIN_PAGE)
        page_idx = trimmed_itob(uint=page_index, size=UInt64(const.UINT8_SIZE))
        page_size = trimmed_itob(
            uint=page_content.length, size=UInt64(const.UINT16_SIZE)
        )
        return op.sha512_256(domain + page_idx + page_size + page_content)

    def _tail_budget(self) -> UInt64:
        # Budget to leave for the calls after this head call in the Group
        return (
            Global.group_size - Txn.group_index - 1
        ) * const.GROUP_TAIL_OP_BUDGET_PER_TXN

    def _ensure_entry_budget(self) -> None:
        # A call following another one in the Group starts from what that one left
        ensure_budget(required_budget=const.ENTRY_OP_BUDGET + self._tail_budget())

    def _compute_metadata_hash(self, asa: Asset, end_budget: UInt64) -> Bytes:
        # am = SHA-512/256("arc0089/am" || hh || ph[0] || ph[1] || ... || ph[total_pages - 1]) or
        # am = SHA-512/256("arc0089/am" || hh), if no pages
        domain = Bytes(const.HASH_DOMAIN_METADATA)
        extra_budget = end_budget + self._tail_budget()
        hh = self._compute_header_hash(
            asa, extra_budget + const.EMPTY_METADATA_END_OP_BUDGET
        )
        total_pages = self._get_total_pages(asa)
        concatenated_ph = Bytes()
        if total_pages > 0:
            for page_index in urange(0, total_pages):
                page_content = self._get_metadata_page(asa, page_index)
                ph = self._compute_page_hash(page_index, page_content, extra_budget)
                concatenated_ph += ph
        return op.sha512_256(domain + hh + concatenated_ph)

    def _check_base_preconditions(self, asa: Asset, metadata_size: UInt64) -> None:
        logged_assert(self._asa_exists(asa), err.ASA_NOT_EXIST)
        logged_assert(self._is_asa_manager(asa), err.UNAUTHORIZED)
        logged_assert(
            self._is_valid_max_metadata_size(metadata_size),
            err.EXCEEDS_MAX_METADATA_SIZE,
        )

    def _check_update_preconditions(self, asa: Asset, metadata_size: UInt64) -> None:
        self._check_base_preconditions(asa, metadata_size)
        logged_assert(self._metadata_exists(asa), err.ASSET_METADATA_NOT_EXIST)
        logged_assert(not self._is_immutable(asa), err.IMMUTABLE)
        logged_assert(not self._is_deprecated(asa), err.ASSET_METADATA_DEPRECATED)

    def _check_existence_preconditions(self, asa: Asset) -> None:
        logged_assert(self._asa_exists(asa), err.ASA_NOT_EXIST)
        logged_assert(self._metadata_exists(asa), err.ASSET_METADATA_NOT_EXIST)

    def _check_set_flag_preconditions(self, asa: Asset) -> None:
        self._check_migrate_preconditions(asa)
        logged_assert(not self._is_deprecated(asa), err.ASSET_METADATA_DEPRECATED)

    def _check_migrate_preconditions(self, asa: Asset) -> None:
        self._check_existence_preconditions(asa)
        logged_assert(self._is_asa_manager(asa), err.UNAUTHORIZED)
        logged_assert(not self._is_immutable(asa), err.IMMUTABLE)

    def _emit_updated_event(self, asa: Asset, metadata_hash: Bytes) -> None:
        arc4.emit(
            abi.Arc89MetadataUpdated(
                asset_id=asa.id,
                round=Global.round,
                timestamp=Global.latest_timestamp,
                revision=self._get_revision(asa),
                reversible_flags=arc4.Byte(op.btoi(self._get_reversible_flags(asa))),
                irreversible_flags=arc4.Byte(
                    op.btoi(self._get_irreversible_flags(asa))
                ),
                is_short=self._is_short(asa),
                hash=abi.Hash.from_bytes(metadata_hash),  # No length validation
            )
        )

    def _update_header_excluding_flags_and_emit(self, asa: Asset) -> None:
        # ⚠️ The subroutine assumes that Metadata Flags have already been set
        self._identify_metadata(asa)
        metadata_hash = self._compute_metadata_hash(
            asa, UInt64(const.UPDATE_END_OP_BUDGET)
        )
        self._set_metadata_hash(asa, metadata_hash)
        self._set_revision(asa, self._next_revision())
        self._emit_updated_event(asa, metadata_hash)

    @arc4.baremethod(create="require")
    def deploy(self) -> None:
        """
        Deploy the ASA Metadata Registry Application, restricted to the Trusted Deployer.
        """
        # Preconditions
        logged_assert(
            Txn.sender == TemplateVar[Account](TRUSTED_DEPLOYER),
            err.UNTRUSTED_DEPLOYER,
        )

    @arc4.abimethod
    def arc89_create_metadata(
        self,
        *,
        asset_id: Asset,
        reversible_flags: arc4.Byte,
        irreversible_flags: arc4.Byte,
        metadata_size: arc4.UInt16,
        payload: Bytes,
        mbr_delta_payment: gtxn.PaymentTransaction,
    ) -> abi.MbrDelta:
        """
        Create Asset Metadata for an existing ASA, restricted to the ASA Manager Address.

        Args:
            asset_id: The Asset ID to create the Asset Metadata for
            reversible_flags: The Reversible Flags
            irreversible_flags: The Irreversible Flags. WARNING: LSB and 1 can be set only at creation
                                time; if the MSB is True the Asset Metadata is IMMUTABLE
            metadata_size: The Metadata byte size to be created
            payload: The Metadata payload (without Header). WARNING: Payload larger than args capacity
                     must be provided with arc89_extra_payload calls in the Group
            mbr_delta_payment: Payment of the MBR Delta amount (microALGO) for the Asset Metadata Box creation

        Returns:
            MBR Delta: tuple of (sign enum, amount in microALGO)
        """
        self._ensure_entry_budget()

        # Preconditions
        self._check_base_preconditions(asset_id, metadata_size.as_uint64())
        logged_assert(not self._metadata_exists(asset_id), err.ASSET_METADATA_EXIST)
        logged_assert(
            mbr_delta_payment.receiver == Global.current_application_address,
            err.MBR_DELTA_RECEIVER_INVALID,
        )

        # Initialize empty Asset Metadata Box
        mbr_i = Global.current_application_address.min_balance
        _exists = self.asset_metadata.box(asset_id).create(size=UInt64(0))

        # Set Metadata Body
        if payload.length > 0:
            ensure_budget(required_budget=const.APP_CALL_OP_BUDGET)
        self._set_metadata_payload(asset_id, metadata_size.as_uint64(), payload)

        # Update Metadata Header
        self._identify_metadata(asset_id)
        self._set_reversible_flags(
            asset_id,
            trimmed_itob(
                uint=reversible_flags.as_uint64(), size=UInt64(const.BYTE_SIZE)
            ),
        )
        self._set_irreversible_flags(
            asset_id,
            trimmed_itob(
                uint=irreversible_flags.as_uint64(), size=UInt64(const.BYTE_SIZE)
            ),
        )

        asa_metadata_hash = asset_id.metadata_hash
        has_am = asa_metadata_hash != Bytes(const.BYTES32_SIZE * b"\x00")
        if has_am:
            logged_assert(self._is_immutable(asset_id), err.REQUIRES_IMMUTABLE)
            metadata_hash = asa_metadata_hash
            # No hash guard on this path
            ensure_budget(
                required_budget=const.AM_CREATE_END_OP_BUDGET + self._tail_budget()
            )
        else:
            metadata_hash = self._compute_metadata_hash(
                asset_id, UInt64(const.CREATE_END_OP_BUDGET)
            )
        self._set_metadata_hash(asset_id, metadata_hash)
        self._set_revision(asset_id, self._next_revision())
        self._set_deprecated_by(asset_id, UInt64(0))

        # Postconditions
        if self._is_arc3_metadata(asset_id):
            logged_assert(self._is_arc3_compliant(asset_id), err.ASA_NOT_ARC3_COMPLIANT)
        if self._is_arc54_burnable(asset_id):
            logged_assert(
                self._is_arc54_compliant(asset_id), err.ASA_NOT_ARC54_COMPLIANT
            )
        if self._is_arc20_smart_asa(asset_id):
            logged_assert(
                self._is_arc20_compliant(asset_id), err.ASA_NOT_ARC20_COMPLIANT
            )
        if self._is_arc89_native(asset_id):
            ensure_budget(
                required_budget=const.ASA_URL_CHECK_OP_BUDGET + self._tail_budget()
            )
            arc89_partial_uri = arc90_box_query(
                Global.current_application_id.id, Bytes()
            )
            logged_assert(
                self._is_arc89_compliant(asset_id, arc89_partial_uri),
                err.ASA_NOT_ARC89_COMPLIANT,
            )
            if self._is_arc89_arc3_url(asset_id, arc89_partial_uri):
                logged_assert(self._is_arc3_metadata(asset_id), err.REQUIRES_ARC3)
            if has_am and not self._is_arc3_metadata(asset_id):
                logged_assert(
                    asa_metadata_hash
                    == self._compute_metadata_hash(
                        asset_id, UInt64(const.CREATE_END_OP_BUDGET)
                    ),
                    err.ASA_METADATA_HASH_MISMATCH,
                )

        self._emit_updated_event(asset_id, metadata_hash)

        mbr_delta_amount = Global.current_application_address.min_balance - mbr_i
        logged_assert(
            mbr_delta_payment.amount >= mbr_delta_amount,
            err.MBR_DELTA_AMOUNT_INVALID,
        )

        return abi.MbrDelta(
            sign=arc4.UInt8(enums.MBR_DELTA_POS), amount=mbr_delta_amount
        )

    @arc4.abimethod
    def arc89_replace_metadata(
        self,
        *,
        asset_id: Asset,
        metadata_size: arc4.UInt16,
        payload: Bytes,
    ) -> abi.MbrDelta:
        """
        Replace mutable Metadata with a smaller or equal size payload for an existing ASA,
        restricted to the ASA Manager Address.

        Args:
            asset_id: The Asset ID to replace the Asset Metadata for
            metadata_size: The new Metadata byte size, must be less than or equal to the existing
            payload: The Metadata payload (without Header). WARNING: Payload larger than args capacity
                    must be provided with arc89_extra_payload calls in the Group

        Returns:
            MBR Delta: tuple of (sign enum, amount in microALGO)
        """
        self._ensure_entry_budget()

        # Preconditions
        self._check_update_preconditions(asset_id, metadata_size.as_uint64())
        logged_assert(
            metadata_size.as_uint64() <= self._get_metadata_size(asset_id),
            err.LARGER_METADATA_SIZE,
        )

        # Update Metadata Body
        mbr_i = Global.current_application_address.min_balance
        self._set_metadata_payload(asset_id, metadata_size.as_uint64(), payload)

        # Update Metadata Header
        self._update_header_excluding_flags_and_emit(asset_id)

        # Postconditions
        logged_assert(
            self._get_metadata_size(asset_id) == metadata_size.as_uint64(),
            err.METADATA_SIZE_MISMATCH,
        )

        mbr_delta_amount = mbr_i - Global.current_application_address.min_balance
        if mbr_delta_amount == UInt64(0):
            sign = UInt64(enums.MBR_DELTA_NULL)
        else:
            sign = UInt64(enums.MBR_DELTA_NEG)
            itxn.Payment(
                receiver=asset_id.manager,
                amount=mbr_delta_amount,
            ).submit()

        return abi.MbrDelta(sign=arc4.UInt8(sign), amount=mbr_delta_amount)

    @arc4.abimethod
    def arc89_replace_metadata_larger(
        self,
        *,
        asset_id: Asset,
        metadata_size: arc4.UInt16,
        payload: Bytes,
        mbr_delta_payment: gtxn.PaymentTransaction,
    ) -> abi.MbrDelta:
        """
        Replace mutable Metadata with a larger size payload for an existing ASA,
        restricted to the ASA Manager Address.

        Args:
            asset_id: The Asset ID to replace the Asset Metadata for
            metadata_size: The new Metadata byte size, must be larger than the existing
            payload: The Metadata payload (without Header). WARNING: Payload larger than args capacity
                     must be provided with arc89_extra_payload calls in the Group
            mbr_delta_payment: Payment of the MBR Delta amount (microALGO) for the larger Asset Metadata Box replace

        Returns:
            MBR Delta: tuple of (sign enum, amount in microALGO)
        """
        self._ensure_entry_budget()

        # Preconditions
        self._check_update_preconditions(asset_id, metadata_size.as_uint64())
        logged_assert(
            metadata_size.as_uint64() > self._get_metadata_size(asset_id),
            err.SMALLER_METADATA_SIZE,
        )
        logged_assert(
            mbr_delta_payment.receiver == Global.current_application_address,
            err.MBR_DELTA_RECEIVER_INVALID,
        )

        # Update Metadata Body
        mbr_i = Global.current_application_address.min_balance
        self._set_metadata_payload(asset_id, metadata_size.as_uint64(), payload)

        # Update Metadata Header
        self._update_header_excluding_flags_and_emit(asset_id)

        # Postconditions
        logged_assert(
            self._get_metadata_size(asset_id) == metadata_size.as_uint64(),
            err.METADATA_SIZE_MISMATCH,
        )

        mbr_delta_amount = Global.current_application_address.min_balance - mbr_i
        logged_assert(
            mbr_delta_payment.amount >= mbr_delta_amount,
            err.MBR_DELTA_AMOUNT_INVALID,
        )

        return abi.MbrDelta(
            sign=arc4.UInt8(enums.MBR_DELTA_POS), amount=mbr_delta_amount
        )

    @arc4.abimethod
    def arc89_replace_metadata_slice(
        self,
        *,
        asset_id: Asset,
        offset: arc4.UInt16,
        payload: Bytes,
    ) -> None:
        """
        Replace a slice of the Asset Metadata for an ASA with a payload of the same size,
        restricted to the ASA Manager Address.

        Args:
            asset_id: The Asset ID to replace the Asset Metadata slice for
            offset: The 0-based byte offset within the Metadata (body) bytes
            payload: The slice payload
        """
        self._ensure_entry_budget()

        # Preconditions
        self._check_update_preconditions(asset_id, self._get_metadata_size(asset_id))
        logged_assert(
            offset.as_uint64() + payload.length <= self._get_metadata_size(asset_id),
            err.EXCEEDS_METADATA_SIZE,
        )

        # Handle Not Idempotent
        existing_slice = self._get_slice(asset_id, offset.as_uint64(), payload.length)
        if payload != existing_slice:
            # Update Metadata Body
            self.asset_metadata.box(asset_id).replace(
                start_index=const.IDX_METADATA + offset.as_uint64(),
                value=payload,
            )

            # Update Metadata Header
            self._update_header_excluding_flags_and_emit(asset_id)

    @arc4.abimethod
    def arc89_migrate_metadata(
        self,
        *,
        asset_id: Asset,
        new_registry_id: UInt64,
    ) -> None:
        """
        Migrate the Asset Metadata for an ASA to a new ASA Metadata Registry version,
        restricted to the ASA Manager Address

        Args:
            asset_id: The Asset ID to migrate the Asset Metadata for
            new_registry_id: The Application ID of the new ASA Metadata Registry version
        """
        self._ensure_entry_budget()

        # Preconditions
        self._check_migrate_preconditions(asset_id)
        logged_assert(
            new_registry_id != Global.current_application_id.id,
            err.NEW_REGISTRY_ID_INVALID,
        )

        if new_registry_id != self._get_deprecated_by(asset_id):
            self._set_deprecated_by(asset_id, new_registry_id)
            self._set_revision(asset_id, self._next_revision())

            arc4.emit(
                abi.Arc89MetadataMigrated(
                    asset_id=asset_id.id,
                    round=Global.round,
                    timestamp=Global.latest_timestamp,
                    revision=self._get_revision(asset_id),
                    new_registry_id=self._get_deprecated_by(asset_id),
                )
            )

    @arc4.abimethod
    def arc89_delete_metadata(
        self,
        *,
        asset_id: Asset,
    ) -> abi.MbrDelta:
        """
        Delete Asset Metadata for an ASA, restricted to the ASA Manager Address (if the ASA still exists).

        Args:
            asset_id: The Asset ID to delete the Asset Metadata for

        Returns:
            MBR Delta: tuple of (sign enum, amount in microALGO)
        """
        self._ensure_entry_budget()

        # Preconditions
        logged_assert(self._metadata_exists(asset_id), err.ASSET_METADATA_NOT_EXIST)
        asa_exists = self._asa_exists(asset_id)
        if asa_exists:
            logged_assert(not self._is_immutable(asset_id), err.IMMUTABLE)
            logged_assert(self._is_asa_manager(asset_id), err.UNAUTHORIZED)

        # Delete Metadata and refund MBR
        revision = self._get_revision(asset_id)
        mbr_i = Global.current_application_address.min_balance
        del self.asset_metadata[asset_id]
        mbr_delta_amount = mbr_i - Global.current_application_address.min_balance
        itxn.Payment(receiver=Txn.sender, amount=mbr_delta_amount).submit()

        arc4.emit(
            abi.Arc89MetadataDeleted(
                asset_id=asset_id.id,
                round=Global.round,
                timestamp=Global.latest_timestamp,
                revision=revision,
                asa_exists=asa_exists,
            )
        )

        return abi.MbrDelta(
            sign=arc4.UInt8(enums.MBR_DELTA_NEG), amount=mbr_delta_amount
        )

    @arc4.abimethod
    def arc89_extra_payload(
        self,
        *,
        asset_id: Asset,
        payload: Bytes,
    ) -> None:
        """
        Concatenate extra payload to Asset Metadata head call methods (creation or replacement).

        Args:
            asset_id: The Asset ID to provide Metadata extra payload for
            payload: The Metadata extra payload to concatenate
        """
        # Preconditions
        logged_assert(Txn.group_index > 0, err.NO_PAYLOAD_HEAD_CALL)
        logged_assert(self._asa_exists(asset_id), err.ASA_NOT_EXIST)
        logged_assert(self._metadata_exists(asset_id), err.ASSET_METADATA_NOT_EXIST)
        logged_assert(self._is_asa_manager(asset_id), err.UNAUTHORIZED)
        previous = gtxn.Transaction(Txn.group_index - 1)
        logged_assert(
            self._is_head_call(asset_id, previous)
            or self._is_extra_payload_call(asset_id, previous),
            err.NO_PAYLOAD_HEAD_CALL,
        )

    @arc4.abimethod
    def arc89_set_reversible_flag(
        self,
        *,
        asset_id: Asset,
        flag: arc4.UInt8,
        value: bool,
    ) -> None:
        """
        Set a reversible Asset Metadata Flag, restricted to the ASA Manager Address

        Args:
            asset_id: The Asset ID to set the Metadata Flag for
            flag: The reversible flag index to set
            value: The flag value to set
        """
        self._ensure_entry_budget()

        # Preconditions
        self._check_set_flag_preconditions(asset_id)
        logged_assert(
            flag.as_uint64() <= flg.REV_FLG_RESERVED_7,
            err.FLAG_IDX_INVALID,
        )

        # Handle Not Idempotent
        existing_value = self._get_reversible_flag_value(asset_id, flag.as_uint64())
        if value != existing_value:
            # Set Reversible Flag
            self._set_reversible_flag_value(asset_id, flag.as_uint64(), value=value)

            # Update Metadata Header
            self._update_header_excluding_flags_and_emit(asset_id)

            # Postconditions
            if self._is_arc20_smart_asa(asset_id):
                logged_assert(
                    self._is_arc20_compliant(asset_id), err.ASA_NOT_ARC20_COMPLIANT
                )

    @arc4.abimethod
    def arc89_set_irreversible_flag(
        self,
        *,
        asset_id: Asset,
        flag: arc4.UInt8,
    ) -> None:
        """
        Set an irreversible Asset Metadata Flag, restricted to the ASA Manager Address

        Args:
            asset_id: The Asset ID to set the Metadata Flag for
            flag: The irreversible flag index to set. WARNING: must be in 2 ... 6
        """
        self._ensure_entry_budget()

        # Preconditions
        self._check_set_flag_preconditions(asset_id)
        logged_assert(
            flg.IRR_FLG_ARC54 <= flag.as_uint64() <= flg.IRR_FLG_RESERVED_6,
            err.FLAG_IDX_INVALID,
        )

        # Handle Not Idempotent
        already_set = self._get_irreversible_flag_value(asset_id, flag.as_uint64())
        if not already_set:
            # Set Irreversible Flag
            self._set_irreversible_flag_value(asset_id, flag.as_uint64())

            # Update Metadata Header
            self._update_header_excluding_flags_and_emit(asset_id)

            # Postconditions
            if self._is_arc54_burnable(asset_id):
                logged_assert(
                    self._is_arc54_compliant(asset_id),
                    err.ASA_NOT_ARC54_COMPLIANT,
                )

    @arc4.abimethod
    def arc89_set_immutable(
        self,
        *,
        asset_id: Asset,
    ) -> None:
        """
        Set Asset Metadata as immutable, restricted to the ASA Manager Address.

        Args:
            asset_id: The Asset ID to set immutable Asset Metadata for
        """
        self._ensure_entry_budget()

        # Preconditions
        self._check_set_flag_preconditions(asset_id)

        # Set Immutable Flag
        self._set_irreversible_flag_value(asset_id, UInt64(flg.IRR_FLG_IMMUTABLE))

        # Update Metadata Header
        self._update_header_excluding_flags_and_emit(asset_id)

    @arc4.abimethod(readonly=True)
    def arc89_get_metadata_registry_parameters(self) -> abi.RegistryParameters:
        """
        Return the ASA Metadata Registry parameters.

        Returns:
            Tuple of (ASSET_METADATA_BOX_KEY_SIZE, HEADER_SIZE, MAX_METADATA_SIZE,
            SHORT_METADATA_SIZE, PAGE_SIZE, FIRST_PAYLOAD_MAX_SIZE, EXTRA_PAYLOAD_MAX_SIZE,
            REPLACE_PAYLOAD_MAX_SIZE, FLAT_MBR, BYTE_MBR)
        """
        return abi.RegistryParameters(
            key_size=arc4.UInt8(const.ASSET_METADATA_BOX_KEY_SIZE),
            header_size=arc4.UInt16(const.HEADER_SIZE),
            max_metadata_size=arc4.UInt16(const.MAX_METADATA_SIZE),
            short_metadata_size=arc4.UInt16(const.SHORT_METADATA_SIZE),
            page_size=arc4.UInt16(const.PAGE_SIZE),
            first_payload_max_size=arc4.UInt16(const.FIRST_PAYLOAD_MAX_SIZE),
            extra_payload_max_size=arc4.UInt16(const.EXTRA_PAYLOAD_MAX_SIZE),
            replace_payload_max_size=arc4.UInt16(const.REPLACE_PAYLOAD_MAX_SIZE),
            flat_mbr=UInt64(const.FLAT_MBR),
            byte_mbr=UInt64(const.BYTE_MBR),
        )

    @arc4.abimethod(readonly=True)
    def arc89_get_metadata_partial_uri(self) -> String:
        """
        Return the Asset Metadata ARC-90 partial URI, without compliance fragment (optional)

        Returns:
            Asset Metadata ARC-90 partial URI, without compliance fragment
        """
        return String.from_bytes(
            arc90_box_query(Global.current_application_id.id, Bytes())
        )

    @arc4.abimethod(readonly=True)
    def arc89_get_metadata_mbr_delta(
        self,
        *,
        asset_id: Asset,
        new_metadata_size: arc4.UInt16,
    ) -> abi.MbrDelta:
        """
        Return the Asset Metadata Box MBR Delta for an ASA, given a new Asset Metadata byte size.
        If the Asset Metadata Box does not exist, the creation MBR Delta is returned.
        If new_metadata_size is DELETE_METADATA_SIZE (0xFFFF), the deletion MBR Delta is returned.

        Args:
            asset_id: The Asset ID to calculate the Asset Metadata MBR Delta for
            new_metadata_size: The new Asset Metadata byte size

        Returns:
            MBR Delta: tuple of (sign enum, amount in microALGO)
        """
        if new_metadata_size.as_uint64() == const.DELETE_METADATA_SIZE:
            if not self._metadata_exists(asset_id):
                return abi.MbrDelta(
                    sign=arc4.UInt8(enums.MBR_DELTA_NULL), amount=UInt64(0)
                )
            box_size = (
                const.ASSET_METADATA_BOX_KEY_SIZE
                + const.HEADER_SIZE
                + self._get_metadata_size(asset_id)
            )
            return abi.MbrDelta(
                sign=arc4.UInt8(enums.MBR_DELTA_NEG),
                amount=const.FLAT_MBR + const.BYTE_MBR * box_size,
            )

        # Preconditions
        logged_assert(
            new_metadata_size.as_uint64() <= const.MAX_METADATA_SIZE,
            err.EXCEEDS_MAX_METADATA_SIZE,
        )

        if self._metadata_exists(asset_id):
            metadata_size = self._get_metadata_size(asset_id)
            flat_mbr = UInt64(0)
            if new_metadata_size.as_uint64() == metadata_size:
                sign = UInt64(enums.MBR_DELTA_NULL)
                delta_size = UInt64(0)
            elif new_metadata_size.as_uint64() > metadata_size:
                sign = UInt64(enums.MBR_DELTA_POS)
                delta_size = new_metadata_size.as_uint64() - metadata_size
            else:
                sign = UInt64(enums.MBR_DELTA_NEG)
                delta_size = metadata_size - new_metadata_size.as_uint64()
        else:
            flat_mbr = UInt64(const.FLAT_MBR)
            sign = UInt64(enums.MBR_DELTA_POS)
            delta_size = (
                const.ASSET_METADATA_BOX_KEY_SIZE
                + const.HEADER_SIZE
                + new_metadata_size.as_uint64()
            )

        delta_amount = flat_mbr + const.BYTE_MBR * delta_size

        return abi.MbrDelta(sign=arc4.UInt8(sign), amount=delta_amount)

    @arc4.abimethod(readonly=True)
    def arc89_check_metadata_exists(
        self,
        *,
        asset_id: Asset,
    ) -> abi.MetadataExistence:
        """
        Checks whether the specified ASA exists and whether its associated Asset Metadata is available.

        Args:
            asset_id: The Asset ID to check the ASA and Asset Metadata existence for

        Returns:
            Tuple of (ASA exists, Asset Metadata exists)
        """
        return abi.MetadataExistence(
            asa_exists=self._asa_exists(asset_id),
            metadata_exists=self._metadata_exists(asset_id),
        )

    @arc4.abimethod(readonly=True)
    def arc89_is_metadata_immutable(
        self,
        *,
        asset_id: Asset,
    ) -> bool:
        """
        Return True if the Asset Metadata for an ASA is immutable, False otherwise.

        Args:
            asset_id: The Asset ID to check the Asset Metadata immutability for

        Returns:
            Asset Metadata for the ASA is immutable
        """
        # Preconditions
        self._check_existence_preconditions(asset_id)

        return self._is_immutable(asset_id) or asset_id.manager == Global.zero_address

    @arc4.abimethod(readonly=True)
    def arc89_is_metadata_short(
        self,
        *,
        asset_id: Asset,
    ) -> abi.MutableFlag:
        """
        Return True if Asset Metadata for an ASA is short (up to 4096 bytes), False otherwise.

        Args:
            asset_id: The Asset ID to check the Asset Metadata size classification for

        Returns:
            Tuple of (is short metadata, Metadata Revision)
        """
        # Preconditions
        self._check_existence_preconditions(asset_id)

        return abi.MutableFlag(
            flag=self._is_short(asset_id),
            revision=self._get_revision(asset_id),
        )

    @arc4.abimethod(readonly=True)
    def arc89_get_metadata_header(
        self,
        *,
        asset_id: Asset,
    ) -> abi.MetadataHeader:
        """
        Return the Asset Metadata Header for an ASA.

        Args:
            asset_id: The Asset ID to get the Asset Metadata Header for

        Returns:
            Asset Metadata Header: (Identifiers, Reversible Flags, Irreversible Flags,
            Hash, Revision, Deprecated By)
        """
        # Preconditions
        self._check_existence_preconditions(asset_id)

        return abi.MetadataHeader(
            identifiers=arc4.Byte.from_bytes(self._get_metadata_identifiers(asset_id)),
            reversible_flags=arc4.Byte.from_bytes(self._get_reversible_flags(asset_id)),
            irreversible_flags=arc4.Byte.from_bytes(
                self._get_irreversible_flags(asset_id)
            ),
            hash=abi.Hash(self._get_metadata_hash(asset_id)),
            revision=self._get_revision(asset_id),
            deprecated_by=self._get_deprecated_by(asset_id),
        )

    @arc4.abimethod(readonly=True)
    def arc89_get_metadata_pagination(
        self,
        *,
        asset_id: Asset,
    ) -> abi.Pagination:
        """Return the Asset Metadata pagination for an ASA.

        Args:
            asset_id: The Asset ID to get the Asset Metadata pagination for

        Returns:
            Tuple of (total metadata byte size, PAGE_SIZE, total number of pages,
            Metadata Revision, Deprecated By)
        """
        # Preconditions
        self._check_existence_preconditions(asset_id)

        return abi.Pagination(
            metadata_size=arc4.UInt16(self._get_metadata_size(asset_id)),
            page_size=arc4.UInt16(const.PAGE_SIZE),
            total_pages=arc4.UInt8(self._get_total_pages(asset_id)),
            revision=self._get_revision(asset_id),
            deprecated_by=self._get_deprecated_by(asset_id),
        )

    @arc4.abimethod(readonly=True)
    def arc89_get_metadata(
        self,
        *,
        asset_id: Asset,
        page: arc4.UInt8,
    ) -> abi.PaginatedMetadata:
        """
        Return paginated Asset Metadata (without Header) for an ASA.

        Args:
            asset_id: The Asset ID to get the Asset Metadata for
            page: The 0-based Metadata page number

        Returns:
            Tuple of (has next page, Metadata Revision, page content)
        """
        # Preconditions
        self._check_existence_preconditions(asset_id)
        total_pages = self._get_total_pages(asset_id)
        if total_pages > 0:
            logged_assert(page.as_uint64() < total_pages, err.PAGE_IDX_INVALID)
            has_next_page = page.as_uint64() < total_pages - 1
            page_content = self._get_metadata_page(asset_id, page.as_uint64())
        else:
            logged_assert(page.as_uint64() == 0, err.PAGE_IDX_INVALID)
            has_next_page = False
            page_content = Bytes()

        return abi.PaginatedMetadata(
            has_next_page=has_next_page,
            revision=self._get_revision(asset_id),
            page_content=page_content,
        )

    @arc4.abimethod(readonly=True)
    def arc89_get_metadata_slice(
        self,
        *,
        asset_id: Asset,
        offset: arc4.UInt16,
        size: arc4.UInt16,
    ) -> abi.MetadataSlice:
        """
        Return a slice of the Asset Metadata for an ASA.

        Args:
            asset_id: The Asset ID to get the Asset Metadata slice for
            offset: The 0-based byte offset within the Metadata (body) bytes
            size: The slice bytes size to return

        Returns:
            Asset Metadata slice (size limited to PAGE_SIZE)
        """
        # Preconditions
        self._check_existence_preconditions(asset_id)
        logged_assert(size.as_uint64() <= const.PAGE_SIZE, err.EXCEEDS_PAGE_SIZE)
        logged_assert(
            offset.as_uint64() + size.as_uint64() <= self._get_metadata_size(asset_id),
            err.EXCEEDS_METADATA_SIZE,
        )

        metadata_slice = self.asset_metadata.box(asset_id).extract(
            start_index=const.IDX_METADATA + offset.as_uint64(), length=size.as_uint64()
        )
        return abi.MetadataSlice(
            revision=self._get_revision(asset_id),
            content=metadata_slice,
        )

    @arc4.abimethod(readonly=True)
    def arc89_get_metadata_header_hash(
        self,
        *,
        asset_id: Asset,
    ) -> abi.HashRevision:
        """
        Return the Metadata Header Hash for an ASA.

        Args:
            asset_id: The Asset ID to get the Metadata Header Hash for

        Returns:
            Tuple of (Asset Metadata Header Hash, Metadata Revision)
        """
        # Preconditions
        self._check_existence_preconditions(asset_id)

        return abi.HashRevision(
            hash=abi.Hash(self._compute_header_hash(asset_id, UInt64(0))),
            revision=self._get_revision(asset_id),
        )

    @arc4.abimethod(readonly=True)
    def arc89_get_metadata_page_hash(
        self,
        *,
        asset_id: Asset,
        page: arc4.UInt8,
    ) -> abi.HashRevision:
        """
        Return the SHA512-256 of a Metadata page for an ASA.

        Args:
            asset_id: The Asset ID to get the Asset Metadata page hash for
            page: The 0-based Metadata page number

        Returns:
            Tuple of (SHA512-256 of the Metadata page, Metadata Revision)
        """
        # Preconditions
        self._check_existence_preconditions(asset_id)
        total_pages = self._get_total_pages(asset_id)
        if total_pages > 0:
            logged_assert(page.as_uint64() < total_pages, err.PAGE_IDX_INVALID)
        else:
            logged_err(err.EMPTY_METADATA)

        page_content = self._get_metadata_page(asset_id, page.as_uint64())
        page_hash = self._compute_page_hash(page.as_uint64(), page_content, UInt64(0))
        return abi.HashRevision(
            hash=abi.Hash(page_hash), revision=self._get_revision(asset_id)
        )

    @arc4.abimethod(readonly=True)
    def arc89_get_metadata_hash(
        self,
        *,
        asset_id: Asset,
    ) -> abi.HashRevision:
        """
        Return the Metadata Hash for an ASA.

        Args:
            asset_id: The Asset ID to get the Metadata Hash for

        Returns:
            Tuple of (Asset Metadata Hash, Metadata Revision)
        """
        # Preconditions
        self._check_existence_preconditions(asset_id)

        return abi.HashRevision(
            hash=abi.Hash(self._get_metadata_hash(asset_id)),
            revision=self._get_revision(asset_id),
        )

    @arc4.abimethod(readonly=True)
    def arc89_get_metadata_string_by_key(
        self,
        *,
        asset_id: Asset,
        key: String,
    ) -> String:
        """
        Return the UTF-8 string value for a top-level JSON key of type JSON String
        from short Metadata for an ASA; errors if the key does not exist or is not
        a JSON String

        Args:
            asset_id: The Asset ID to get the key value for
            key: The top level JSON key whose string value to fetch

        Returns:
            The string value from valid UTF-8 JSON Metadata (size limited to PAGE_SIZE)
        """
        # Preconditions
        self._check_existence_preconditions(asset_id)

        # Fetch key's value
        # ⚠️ WARNING: The following conditions cause AVM runtime error:
        # - The short Metadata is not a valid UTF-8 encoded JSON object
        # - The top-level key does not exist
        # - The top-level key's value is not a JSON String
        obj = self._get_short_metadata(asset_id)
        value = op.JsonRef.json_string(obj, key.bytes)

        # Postconditions
        logged_assert(value.length <= const.PAGE_SIZE, err.EXCEEDS_PAGE_SIZE)

        return String.from_bytes(value)

    @arc4.abimethod(readonly=True)
    def arc89_get_metadata_uint64_by_key(
        self,
        *,
        asset_id: Asset,
        key: String,
    ) -> UInt64:
        """
        Return the uint64 value for a top-level JSON key of type JSON Uint64 from
        short Metadata for an ASA; errors if the key does not exist or is not a JSON
        Uint64

        Args:
            asset_id: The Asset ID to get the key value for
            key: The top level JSON key whose uint64 value to fetch

        Returns:
            The uint64 value from valid UTF-8 JSON Metadata
        """
        # Preconditions
        self._check_existence_preconditions(asset_id)

        # Fetch key's value
        # ⚠️ WARNING: The following conditions cause AVM runtime error:
        # - The short Metadata is not a valid UTF-8 encoded JSON object
        # - The top-level key does not exist
        # - The top-level key's value is not a JSON Uint64
        obj = self._get_short_metadata(asset_id)
        value = op.JsonRef.json_uint64(obj, key.bytes)

        return value

    @arc4.abimethod(readonly=True)
    def arc89_get_metadata_object_by_key(
        self,
        *,
        asset_id: Asset,
        key: String,
    ) -> String:
        """
        Return the UTF-8 object value for a top-level JSON key of type JSON Object
        from short Metadata for an ASA; errors if the key does not exist or is not
        a JSON Object

        Args:
            asset_id: The Asset ID to get the key value for
            key: The top level JSON key whose object value to fetch

        Returns:
            The object value from valid UTF-8 JSON Metadata (size limited to PAGE_SIZE)
        """
        # Preconditions
        self._check_existence_preconditions(asset_id)

        # Fetch key's value
        # ⚠️ WARNING: The following conditions cause AVM runtime error:
        # - The short Metadata is not a valid UTF-8 encoded JSON object
        # - The top-level key does not exist
        # - The top-level key's value is not a JSON Object
        obj = self._get_short_metadata(asset_id)
        value = op.JsonRef.json_object(obj, key.bytes)

        # Postconditions
        logged_assert(value.length <= const.PAGE_SIZE, err.EXCEEDS_PAGE_SIZE)

        return String.from_bytes(value)

    @arc4.abimethod(readonly=True)
    def arc89_get_metadata_b64_bytes_by_key(
        self, *, asset_id: Asset, key: String, b64_encoding: arc4.UInt8
    ) -> Bytes:
        """
        Return the base64-decoded bytes for a top-level JSON key of type JSON String
        from short Metadata for an ASA; errors if the key does not exist, is not
        a JSON String, or is not valid base64 for the chosen encoding

        Args:
            asset_id: The Asset ID to get the key value for
            key: The top-level JSON key whose base64 string value to fetch and decode
            b64_encoding: base64 encoding enum: 0 = URLEncoding, 1 = StdEncoding

        Returns:
            The base64-decoded bytes from valid UTF-8 JSON Metadata (size limited to PAGE_SIZE)
        """
        # Preconditions
        self._check_existence_preconditions(asset_id)
        logged_assert(
            b64_encoding.as_uint64() <= enums.B64_STD_ENCODING, err.B64_ENCODING_INVALID
        )

        # Fetch key's value
        # ⚠️ WARNING: The following conditions cause AVM runtime error:
        # - The short Metadata is not a valid UTF-8 encoded JSON object
        # - The top-level key does not exist
        # - The top-level key's value is not a JSON String
        obj = self._get_short_metadata(asset_id)
        value = op.JsonRef.json_string(obj, key.bytes)

        # Decode value
        # ⚠️ WARNING: The following conditions cause AVM runtime error:
        # - The top-level key's value is not a valid base64-encoding string for
        # the chosen encoding.
        if b64_encoding.as_uint64() == enums.B64_URL_ENCODING:
            decoded_value = op.base64_decode(op.Base64.URLEncoding, value)
        else:
            decoded_value = op.base64_decode(op.Base64.StdEncoding, value)

        # Postconditions
        logged_assert(decoded_value.length <= const.PAGE_SIZE, err.EXCEEDS_PAGE_SIZE)

        return decoded_value

    @arc4.abimethod
    def extra_resources(self) -> None:
        """
        Non-normative placeholder method to acquire AVM extra resources.
        """
        pass

    @arc4.abimethod
    def withdraw_balance_excess(self) -> None:
        """
        Non-normative method to withdraw balance excess due to accidental deposits
        (it should never happen if deposits match exactly the required MBR. Deleted
        metadata MBR is not included in the excess, since it is immediately returned
        on delete).
        """
        excess_balance = (
            Global.current_application_address.balance
            - Global.current_application_address.min_balance
        )
        itxn.Payment(
            receiver=Global.creator_address,
            amount=excess_balance,
        ).submit()
