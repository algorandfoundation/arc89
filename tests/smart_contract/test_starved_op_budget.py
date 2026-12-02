"""Write calls complete from the least opcode budget a previous call can leave."""

from collections.abc import Callable

import pytest
from algokit_utils import (
    AlgoAmount,
    AppCallParams,
    AppCreateParams,
    AssetCreateParams,
    CommonAppCallParams,
    PaymentParams,
    SigningAccount,
)
from algosdk.transaction import OnComplete

from asa_metadata_registry import AssetMetadata, MetadataBody, MetadataFlags
from asa_metadata_registry import constants as const
from asa_metadata_registry.generated.asa_metadata_registry_client import (
    AsaMetadataRegistryClient,
    AsaMetadataRegistryComposer,
)
from asa_metadata_registry.write.writer import AsaMetadataRegistryWrite

# Burns the pooled opcode budget down to ApplicationArgs[0] (less up to 10)
BURNER = """#pragma version 13
txn ApplicationID
bz end
loop:
global OpcodeBudget
txna ApplicationArgs 0
btoi
>
bnz loop
end:
int 1
"""
BUDGET_STEP = 5  # the burner loop cost

ARC3_ARC20 = {"asset_name": "Thing", "default_frozen": True}
ARC3_URL = "https://example.com/metadata.json#arc3"
REV_ARC20 = 0x01
IRR_ARC3 = 0x01
IRR_NATIVE = 0x02
IRR_IMMUTABLE = 0x80


@pytest.mark.parametrize(
    "case",
    [
        "replace_smaller",  # last Page Hash guard, MBR refund
        "replace_empty",  # Header Hash guard, MBR refund
        "create_empty",  # Header Hash guard, ASA checks
        "create_page",  # last Page Hash guard, ASA checks
        "create_am_max",  # no hash guard, eight calls
        "create_native",  # Asset URL guard
        "delete",  # entry guard only
    ],
)
def test_starved_pool(
    asset_manager: SigningAccount,
    asa_metadata_registry_client: AsaMetadataRegistryClient,
    arc89_partial_uri: str,
    case: str,
) -> None:
    client = asa_metadata_registry_client
    algorand = client.algorand
    sender = asset_manager.address
    no_fee = AlgoAmount(micro_algo=0)
    burner = algorand.send.app_create(
        AppCreateParams(
            sender=sender,
            approval_program=BURNER,
            clear_state_program="#pragma version 13\nint 1",
        )
    ).app_id

    def asa(url: str = "", am: bytes | None = None) -> int:
        return algorand.send.asset_create(
            AssetCreateParams(
                sender=sender,
                total=1,
                manager=sender,
                clawback=sender,
                url=url,
                metadata_hash=am,
                **ARC3_ARC20,
            )
        ).asset_id

    def record(size: int) -> int:
        asset_id = asa()
        AsaMetadataRegistryWrite(client=client).create_metadata(
            asset_manager=asset_manager,
            metadata=AssetMetadata(
                asset_id=asset_id,
                body=MetadataBody(b"x" * size),
                flags=MetadataFlags.empty(),
                deprecated_by=0,
            ),
            validate_arc3=False,
        )
        return asset_id

    max_mbr = const.FLAT_MBR + const.BYTE_MBR * (
        const.ASSET_METADATA_BOX_KEY_SIZE + const.MAX_BOX_SIZE
    )

    def params() -> CommonAppCallParams:
        return CommonAppCallParams(sender=sender, static_fee=no_fee)

    def create(
        composer: AsaMetadataRegistryComposer, asset_id: int, size: int, irr: int
    ) -> None:
        # Distinct chunks, or the extra payload calls would be the same transaction
        body = MetadataBody(bytes(i % 251 for i in range(size)))
        chunks = body.chunked_payload()
        mbr_payment = algorand.create_transaction.payment(
            PaymentParams(
                sender=sender,
                receiver=client.app_address,
                amount=AlgoAmount(micro_algo=max_mbr),
                static_fee=no_fee,
            )
        )
        composer.arc89_create_metadata(
            args=(asset_id, REV_ARC20, irr, size, chunks[0], mbr_payment),
            params=params(),
        )
        for chunk in chunks[1:]:
            composer.arc89_extra_payload(args=(asset_id, chunk), params=params())

    calls: Callable[[AsaMetadataRegistryComposer], object]
    if case == "replace_smaller":
        asset_id = record(const.PAGE_SIZE)
        calls = lambda c: c.arc89_replace_metadata(  # noqa: E731
            args=(asset_id, const.PAGE_SIZE - 1, b"y" * (const.PAGE_SIZE - 1)),
            params=params(),
        )
    elif case == "replace_empty":
        asset_id = record(const.PAGE_SIZE)
        calls = lambda c: c.arc89_replace_metadata(  # noqa: E731
            args=(asset_id, 0, b""), params=params()
        )
    elif case == "create_empty":
        asset_id = asa(ARC3_URL)
        calls = lambda c: create(c, asset_id, 0, IRR_ARC3)  # noqa: E731
    elif case == "create_page":
        asset_id = asa(ARC3_URL)
        calls = lambda c: create(c, asset_id, const.PAGE_SIZE, IRR_ARC3)  # noqa: E731
    elif case == "create_am_max":
        asset_id = asa(ARC3_URL, am=bytes([1]) * 32)
        calls = lambda c: create(  # noqa: E731
            c, asset_id, const.MAX_METADATA_SIZE, IRR_ARC3 | IRR_IMMUTABLE
        )
    elif case == "create_native":
        asset_id = asa(arc89_partial_uri + "#arc3")
        calls = lambda c: create(c, asset_id, 0, IRR_ARC3 | IRR_NATIVE)  # noqa: E731
    else:
        asset_id = record(const.PAGE_SIZE)
        calls = lambda c: c.arc89_delete_metadata(  # noqa: E731
            args=(asset_id,), params=params()
        )

    def group(budget: int) -> AsaMetadataRegistryComposer:
        composer = client.new_group()
        composer.composer().add_app_call(
            AppCallParams(
                sender=sender,
                app_id=burner,
                on_complete=OnComplete.NoOpOC,
                args=[budget.to_bytes(8, "big")],
                static_fee=AlgoAmount(micro_algo=100_000),
            )
        )
        calls(composer)
        return composer

    # A previous call leaves GROUP_TAIL_OP_BUDGET_PER_TXN for each transaction after it
    txns = len(group(0).composer().build().transactions) - 1
    least = const.GROUP_TAIL_OP_BUDGET_PER_TXN * txns
    for budget in range(least, least + const.APP_CALL_OP_BUDGET, BUDGET_STEP):
        group(budget + 2 * BUDGET_STEP).simulate(
            allow_unnamed_resources=True, skip_signatures=True
        )
