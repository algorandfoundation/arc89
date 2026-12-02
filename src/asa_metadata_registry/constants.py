"""ASA Metadata Registry SDK constants."""

from typing import Final

# ---------------------------------------------------------------------------
# Algorand constants
# ---------------------------------------------------------------------------
MAINNET_GH_B64: Final[str] = "wGHE2Pwdvd7S12BL5FaOP20EGYesN73ktiC1qzkkit8="
TESTNET_GH_B64: Final[str] = "SGO1GKSzyE7IEPItTxCByw9x8FmnrCDexi9/cOUJOiI="


# ---------------------------------------------------------------------------
# AVM constants
# ---------------------------------------------------------------------------
MAX_GROUP_SIZE: Final[int] = 16  # SDK only

MAX_BOX_SIZE: Final[int] = 32768
MAX_STK_SIZE: Final[int] = 4096
MAX_ARG_SIZE: Final[int] = 4096
MAX_LOG_SIZE: Final[int] = 1024

FLAT_MBR: Final[int] = 2500  # microALGO
BYTE_MBR: Final[int] = 400  # microALGO
ACCOUNT_MBR: Final[int] = 100_000  # microALGO

APP_CALL_OP_BUDGET: Final[int] = 700


# ---------------------------------------------------------------------------
# ARC-2 constants
# ---------------------------------------------------------------------------

ARC2_ARC_NUMBER: Final[bytes] = b"arc89"
ARC2_DATA_FORMAT_JSON: Final[bytes] = b":j"

# ---------------------------------------------------------------------------
# ARC-3 constants
# ---------------------------------------------------------------------------
ARC3_NAME: Final[bytes] = b"arc3"
ARC3_NAME_SUFFIX: Final[bytes] = b"@arc3"
ARC3_URL_SUFFIX: Final[bytes] = b"#arc3"
ARC3_HASH_AM_PREFIX: Final[bytes] = b"arc0003/am"
ARC3_HASH_AMJ_PREFIX: Final[bytes] = b"arc0003/amj"
ARC3_PROPERTIES_KEY_ARC20: Final[str] = "arc-20"
ARC3_PROPERTIES_KEY_ARC62: Final[str] = "arc-62"
ARC3_PROPERTIES_KEYS: Final[tuple[str, str]] = (
    ARC3_PROPERTIES_KEY_ARC20,
    ARC3_PROPERTIES_KEY_ARC62,
)  # SDK only


# ---------------------------------------------------------------------------
# ARC-4 constants
# ---------------------------------------------------------------------------
# ABI Types Byte Sizes
BOOL_SIZE: Final[int] = 1

UINT8_SIZE: Final[int] = 1
UINT16_SIZE: Final[int] = 2
UINT32_SIZE: Final[int] = 4
UINT64_SIZE: Final[int] = 8

BYTE_SIZE: Final[int] = 1
BYTES32_SIZE: Final[int] = 32

# ARC-4 ABI Encoding
ARC4_METHOD_SELECTOR_ARG: Final[int] = 0
ARC4_METHOD_SELECTOR_SIZE: Final[int] = 4
ARC4_RETURN_PREFIX_SIZE: Final[int] = 4
ARC4_DYNAMIC_LENGTH_SIZE: Final[int] = 2


# ---------------------------------------------------------------------------
# ARC-90 constants
# ---------------------------------------------------------------------------
# ARC-90 URI Structure:
#   algorand://<netauth>/app/<app_id>?box=<base64url_box_name>#<fragment>
#
# Examples:
#   - TestNet:  algorand://net:testnet/app/772968354?box=AAAAAAAAAAE#arc89
#   - LocalNet: algorand://net:localnet/app/1002?box=AAAAAAAAA-w#arc3
#   - MainNet:  algorand://app/123456789?box=AAAAAAAAAAE#arc89

ARC90_URI_SCHEME_NAME: Final[bytes] = b"algorand"
ARC90_URI_APP_PATH_NAME: Final[bytes] = b"app"
ARC90_URI_BOX_QUERY_NAME: Final[bytes] = b"box"

ARC90_URI_PATH_SEP: Final[bytes] = b"/"
ARC90_URI_FRAGMENT_SEP: Final[bytes] = b"#"

ARC90_URI_SCHEME: Final[bytes] = ARC90_URI_SCHEME_NAME + b"://"
ARC90_URI_APP_PATH: Final[bytes] = ARC90_URI_APP_PATH_NAME + ARC90_URI_PATH_SEP
ARC90_URI_BOX_QUERY: Final[bytes] = b"?" + ARC90_URI_BOX_QUERY_NAME + b"="


# ---------------------------------------------------------------------------
# ARC-89 constants
# ---------------------------------------------------------------------------
# Opcode Budgets
HEADER_HASH_OP_BUDGET: Final[int] = 110
PAGE_HASH_OP_BUDGET: Final[int] = 230
ASA_URL_CHECK_OP_BUDGET: Final[int] = 400
# Reserved by the head call for each remaining Group txn (>= arc89_extra_payload cost)
GROUP_TAIL_OP_BUDGET_PER_TXN: Final[int] = 150
# From the entry of a write call to its first budget guard (or to its end)
ENTRY_OP_BUDGET: Final[int] = 250
# From the last hash guard to the next guard (or to the end of the call), on top of
# PAGE_HASH_OP_BUDGET (and of HEADER_HASH_OP_BUDGET, if the Metadata is empty)
UPDATE_END_OP_BUDGET: Final[int] = 30
CREATE_END_OP_BUDGET: Final[int] = 160
EMPTY_METADATA_END_OP_BUDGET: Final[int] = 160
# From the ASA Metadata Hash copy to the next guard (or to the end of the call)
AM_CREATE_END_OP_BUDGET: Final[int] = 250

# (bool,uint64,byte[]), ABI tuple are encoded a head(...) || tail(...)
ARC89_GET_METADATA_RETURN_FIXED_SIZE: Final[int] = (
    ARC4_RETURN_PREFIX_SIZE
    + BOOL_SIZE
    + UINT64_SIZE
    + ARC4_DYNAMIC_LENGTH_SIZE  # head
    + ARC4_DYNAMIC_LENGTH_SIZE  # tail
)

# Method Signatures Argument Indexes

# arc89_extra_payload(asset_id, payload)
ARC89_EXTRA_PAYLOAD_ARG_ASSET_ID: Final[int] = 1
ARC89_EXTRA_PAYLOAD_ARG_PAYLOAD: Final[int] = 2
ARC89_HEAD_CALL_ARG_ASSET_ID: Final[int] = 1

# Pagination
# Fixed length arguments occupy separate ApplicationArgs entries. They count toward
# the 16,384-byte aggregate limit but do not reduce the payload entry's 4,096-byte
# capacity; only the byte[] length prefix does.
FIRST_PAYLOAD_MAX_SIZE: Final[int] = MAX_ARG_SIZE - ARC4_DYNAMIC_LENGTH_SIZE
EXTRA_PAYLOAD_MAX_SIZE: Final[int] = MAX_ARG_SIZE - ARC4_DYNAMIC_LENGTH_SIZE
REPLACE_PAYLOAD_MAX_SIZE: Final[int] = MAX_ARG_SIZE - ARC4_DYNAMIC_LENGTH_SIZE
PAGE_SIZE: Final[int] = MAX_LOG_SIZE - ARC89_GET_METADATA_RETURN_FIXED_SIZE

# Asset Metadata Box
ASSET_METADATA_BOX_KEY_SIZE: Final[int] = UINT64_SIZE

# Asset Metadata Box Header
METADATA_IDENTIFIERS_SIZE: Final[int] = BYTE_SIZE
REVERSIBLE_FLAGS_SIZE: Final[int] = BYTE_SIZE
IRREVERSIBLE_FLAGS_SIZE: Final[int] = BYTE_SIZE
METADATA_HASH_SIZE: Final[int] = BYTES32_SIZE
REVISION_SIZE: Final[int] = UINT64_SIZE
DEPRECATED_BY_SIZE: Final[int] = UINT64_SIZE
HEADER_SIZE: Final[int] = (
    METADATA_IDENTIFIERS_SIZE
    + REVERSIBLE_FLAGS_SIZE
    + IRREVERSIBLE_FLAGS_SIZE
    + METADATA_HASH_SIZE
    + REVISION_SIZE
    + DEPRECATED_BY_SIZE
)

IDX_METADATA_IDENTIFIERS: Final[int] = 0
IDX_REVERSIBLE_FLAGS: Final[int] = IDX_METADATA_IDENTIFIERS + METADATA_IDENTIFIERS_SIZE
IDX_IRREVERSIBLE_FLAGS: Final[int] = IDX_REVERSIBLE_FLAGS + REVERSIBLE_FLAGS_SIZE
IDX_METADATA_HASH: Final[int] = IDX_IRREVERSIBLE_FLAGS + IRREVERSIBLE_FLAGS_SIZE
IDX_REVISION: Final[int] = IDX_METADATA_HASH + METADATA_HASH_SIZE
IDX_DEPRECATED_BY: Final[int] = IDX_REVISION + REVISION_SIZE

# AVM setbit/getbit opcodes bit offset (index 0 is the leftmost bit of the leftmost byte)
BIT_RIGHTMOST_IDENTIFIER: Final[int] = 8 * METADATA_IDENTIFIERS_SIZE - 1
BIT_RIGHTMOST_REV_FLAG: Final[int] = 8 * REVERSIBLE_FLAGS_SIZE - 1
BIT_RIGHTMOST_IRR_FLAG: Final[int] = 8 * IRREVERSIBLE_FLAGS_SIZE - 1

# Asset Metadata Box Body
IDX_METADATA: Final[int] = IDX_DEPRECATED_BY + DEPRECATED_BY_SIZE
MAX_METADATA_SIZE: Final[int] = MAX_BOX_SIZE - HEADER_SIZE
MAX_PAGES: Final[int] = (MAX_METADATA_SIZE + PAGE_SIZE - 1) // PAGE_SIZE
SHORT_METADATA_SIZE: Final[int] = MAX_STK_SIZE
# Sentinel `new_metadata_size` for the deletion MBR Delta quote (never a valid size)
DELETE_METADATA_SIZE: Final[int] = 0xFFFF

# Domain Separators
HASH_DOMAIN_HEADER: Final[bytes] = b"arc0089/header"
HASH_DOMAIN_PAGE: Final[bytes] = b"arc0089/page"
HASH_DOMAIN_METADATA: Final[bytes] = b"arc0089/am"
