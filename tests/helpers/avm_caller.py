from algopy import Application, ARC4Contract, UInt64, arc4

from asa_metadata_registry_avm import AsaMetadataRegistry


class AvmCaller(ARC4Contract):
    """Test-only: compiled by the tests, as in the README example"""

    @arc4.abimethod
    def is_metadata_short(self, registry: Application, asset_id: UInt64) -> bool:
        result, _txn = arc4.abi_call(
            AsaMetadataRegistry.arc89_is_metadata_short,
            arc4.UInt64(asset_id),
            app_id=registry,
        )
        return result.flag.native
