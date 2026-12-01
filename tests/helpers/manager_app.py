from algopy import Application, ARC4Contract, Asset, Bytes, UInt64, arc4, itxn, op

CREATE = "arc89_create_metadata(uint64,byte,byte,uint16,byte[],pay)(uint8,uint64)"
REPLACE = "arc89_replace_metadata(uint64,uint16,byte[])(uint8,uint64)"
EXTRA_PAYLOAD = "arc89_extra_payload(uint64,byte[])void"
DELETE = "arc89_delete_metadata(uint64)(uint8,uint64)"


class ManagerApp(ARC4Contract, avm_version=13):
    """
    Test-only Application acting as ASA Manager on the ASA Metadata Registry
    (compiled by the tests, not part of the build)
    """

    @arc4.abimethod
    def create_metadata(
        self,
        *,
        registry: Application,
        asset: Asset,
        mbr: UInt64,
        head: Bytes,
        extra: Bytes,
    ) -> None:
        itxn.submit_txns(
            itxn.Payment(receiver=registry.address, amount=mbr),
            itxn.ApplicationCall(
                app_id=registry,
                app_args=(
                    arc4.arc4_signature(CREATE),
                    asset.id,
                    arc4.Byte(0),
                    arc4.Byte(0),
                    arc4.UInt16(head.length + extra.length),
                    arc4.DynamicBytes(head),
                ),
            ),
            itxn.ApplicationCall(
                app_id=registry,
                app_args=(
                    arc4.arc4_signature(EXTRA_PAYLOAD),
                    asset.id,
                    arc4.DynamicBytes(extra),
                ),
            ),
        )

    @arc4.abimethod
    def replace_metadata(
        self, *, registry: Application, asset: Asset, head: Bytes, extra: Bytes
    ) -> None:
        itxn.submit_txns(
            itxn.ApplicationCall(
                app_id=registry,
                app_args=(
                    arc4.arc4_signature(REPLACE),
                    asset.id,
                    arc4.UInt16(head.length + extra.length),
                    arc4.DynamicBytes(head),
                ),
            ),
            itxn.ApplicationCall(
                app_id=registry,
                app_args=(
                    arc4.arc4_signature(EXTRA_PAYLOAD),
                    asset.id,
                    arc4.DynamicBytes(extra),
                ),
            ),
        )

    @arc4.abimethod
    def delete_metadata(self, *, registry: Application, asset: Asset) -> None:
        arc4.abi_call(DELETE, asset.id, app_id=registry)

    @arc4.abimethod
    def read_box(
        self, *, registry: Application, asset: Asset, offset: UInt64, size: UInt64
    ) -> Bytes:
        return op.AppBox.extract(registry, op.itob(asset.id), offset, size)

    @arc4.abimethod
    def write_box(self, *, registry: Application, asset: Asset) -> None:
        op.AppBox.replace(registry, op.itob(asset.id), 0, b"\x00")
