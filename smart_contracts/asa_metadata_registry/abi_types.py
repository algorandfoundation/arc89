from typing import Literal, TypeAlias

from algopy import Bytes, FixedBytes, Struct, UInt64, arc4

# Type Aliases (called as constructors: `type` aliases are not callable)
MicroAlgo: TypeAlias = UInt64  # noqa: UP040
Timestamp: TypeAlias = UInt64  # noqa: UP040
Hash: TypeAlias = FixedBytes[Literal[32]]  # noqa: UP040


class MetadataHeader(Struct, kw_only=True):
    """Asset Metadata Header"""

    identifiers: arc4.Byte
    reversible_flags: arc4.Byte
    irreversible_flags: arc4.Byte
    hash: Hash
    revision: UInt64
    deprecated_by: UInt64


class MbrDelta(Struct, kw_only=True):
    """
    The variation of the ASA Metadata Registry Application Account MBR due to the
    creation, update, or deletion of the Asset Metadata Box.
    """

    sign: arc4.UInt8  # Enum: null (0), positive (1), or negative (255)
    amount: MicroAlgo  # MBR amount expressed in microALGO


class MutableFlag(Struct, kw_only=True):
    """Mutable Metadata Identifier or Flag"""

    flag: bool
    revision: UInt64


class HashRevision(Struct, kw_only=True):
    """Asset Metadata hash with the Metadata Revision"""

    hash: Hash
    revision: UInt64


class MetadataExistence(Struct, kw_only=True):
    """Metadata Existence"""

    asa_exists: bool
    metadata_exists: bool


class Pagination(Struct, kw_only=True):
    """Asset Metadata Pagination"""

    metadata_size: arc4.UInt16
    page_size: arc4.UInt16
    total_pages: arc4.UInt8
    revision: UInt64
    deprecated_by: UInt64


class PaginatedMetadata(Struct, kw_only=True):
    """Paginated Asset Metadata"""

    has_next_page: bool
    revision: UInt64
    page_content: Bytes


class MetadataSlice(Struct, kw_only=True):
    """Asset Metadata Slice"""

    revision: UInt64
    content: Bytes


class RegistryParameters(Struct, kw_only=True):
    """ASA Metadata Registry Parameters"""

    key_size: arc4.UInt8
    header_size: arc4.UInt16
    max_metadata_size: arc4.UInt16
    short_metadata_size: arc4.UInt16
    page_size: arc4.UInt16
    first_payload_max_size: arc4.UInt16
    extra_payload_max_size: arc4.UInt16
    replace_payload_max_size: arc4.UInt16
    flat_mbr: UInt64
    byte_mbr: UInt64


# ARC-28 Events
class Arc89MetadataUpdated(Struct, kw_only=True):
    """Event emitted when Asset Metadata is created or updated"""

    asset_id: UInt64
    round: UInt64
    timestamp: Timestamp
    revision: UInt64
    reversible_flags: arc4.Byte
    irreversible_flags: arc4.Byte
    is_short: bool
    hash: Hash


class Arc89MetadataMigrated(Struct, kw_only=True):
    """Event emitted when Asset Metadata has been migrated to a new ASA Metadata Registry version"""

    asset_id: UInt64
    new_registry_id: UInt64
    round: UInt64
    timestamp: Timestamp
    revision: UInt64


class Arc89MetadataDeleted(Struct, kw_only=True):
    """Event emitted when Asset Metadata is deleted"""

    asset_id: UInt64
    round: UInt64
    timestamp: Timestamp
    revision: UInt64
    asa_exists: bool
