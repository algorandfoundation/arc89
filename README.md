[![Ask DeepWiki](https://deepwiki.com/badge.svg)](https://deepwiki.com/algorandfoundation/arc89)

# ARC-89: ASA Metadata Registry

The ASA Metadata Registry reference implementation implements the [ARC-89 specification](https://github.com/algorandfoundation/ARCs/blob/main/ARCs/arc-0089.md)
in Algorand Python and provides a Python SDK.

## Examples

Use the [Jupyter Notebook](./notebooks) and interact with the SDK examples!

> An _experimental_ repository [DeepWiki](https://deepwiki.com/algorandfoundation/arc89)
> can be used as additional documentation.

## ASA Metadata Registry Reference Implementation

The Algorand Python reference implementation produces the [ARC-56 App Spec](https://github.com/algorandfoundation/arc89/blob/main/smart_contracts/artifacts/asa_metadata_registry/AsaMetadataRegistry.arc56.json),
which can be used by AlgoKit to generate the App Client in Python or TypeScript:

```shell
algokit generate client -l [python|typescript]
```

## ASA Metadata Registry Python SDK

A typed Python SDK for interacting with the ASA Metadata Registry singleton application.

It supports:

- **Box reconstruction (Algod)**: fetch and parse the asset metadata box directly (fast; 1 request).
- **AVM parity (simulate)**: call ARC-4 getters via `simulate()` for smart-contract-parity results.
- **Write module**: create / replace / delete metadata and manage flags, automatically chunking payloads.

> The SDK wraps the AlgoKit **generated App Client** (ARC-56) for simulation and
> writes, so the AppClient can be regenerated without rewriting the rest of the SDK.

### Install

```bash
pip install asa-metadata-registry
```

### Quick start

The following examples use the TestNet deployment of the ASA Metadata Registry and
assume `CALLER_MNEMONIC` environment variable is available in `.env.testnet` for
the AVM interactions.

#### Algod read

```python
import os
from pathlib import Path
from dotenv import load_dotenv

from algokit_utils import AlgorandClient
from asa_metadata_registry import DEFAULT_DEPLOYMENTS, AsaMetadataRegistry, MetadataSource

project_root = Path("/your/path/to/arc89")
load_dotenv(dotenv_path=project_root / ".env.testnet")

algorand_client = AlgorandClient.testnet()
testnet_deployment = DEFAULT_DEPLOYMENTS["testnet"]
asset_id = int(os.environ["ARC3_NFT_ID"])

registry = AsaMetadataRegistry.from_algod(
    algod=algorand_client.client.algod,
    app_id=testnet_deployment.app_id
)

record = registry.read.get_asset_metadata(asset_id=asset_id, source=MetadataSource.BOX)
print(record.header.metadata_hash.hex())
print(record.json.get("name"))
```

#### AVM-parity read (simulate)

```python
import os
from pathlib import Path
from dotenv import load_dotenv

from algokit_utils import AlgorandClient
from asa_metadata_registry import DEFAULT_DEPLOYMENTS, AsaMetadataRegistry
from asa_metadata_registry.generated.asa_metadata_registry_client import AsaMetadataRegistryClient

project_root = Path("/your/path/to/arc89")
load_dotenv(dotenv_path=project_root / ".env.testnet")

algorand_client = AlgorandClient.testnet()
testnet_deployment = DEFAULT_DEPLOYMENTS["testnet"]
caller = algorand_client.account.from_environment(name="CALLER")
asset_id = int(os.environ["ARC3_NFT_ID"])

testnet_app_client = algorand_client.client.get_typed_app_client_by_id(
    AsaMetadataRegistryClient,
    app_id=testnet_deployment.app_id,
    default_sender=caller.address,
    default_signer=caller.signer,
)
registry = AsaMetadataRegistry.from_app_client(testnet_app_client)

header = registry.read.avm().arc89_get_metadata_header(asset_id=asset_id)
page0 = registry.read.avm().arc89_get_metadata(asset_id=asset_id, page=0)

print(header)
print(page0.page_content)
```

#### Write (create metadata)

```python
from pathlib import Path
from dotenv import load_dotenv

from algokit_utils import AlgorandClient, AssetCreateParams
from asa_metadata_registry import (
    DEFAULT_DEPLOYMENTS,
    Arc90Uri,
    AsaMetadataRegistry,
    AssetMetadata,
    IrreversibleFlags,
    MetadataFlags,
    ReversibleFlags,
)
from asa_metadata_registry.generated.asa_metadata_registry_client import AsaMetadataRegistryClient

project_root = Path("/your/path/to/arc89")
load_dotenv(dotenv_path=project_root / ".env.testnet")

algorand_client = AlgorandClient.testnet()
testnet_deployment = DEFAULT_DEPLOYMENTS["testnet"]
caller = algorand_client.account.from_environment(name="CALLER")

testnet_app_client = algorand_client.client.get_typed_app_client_by_id(
    AsaMetadataRegistryClient,
    app_id=testnet_deployment.app_id,
    default_sender=caller.address,
    default_signer=caller.signer,
)
registry = AsaMetadataRegistry.from_app_client(testnet_app_client)

arc89_partial_uri = Arc90Uri(
        netauth=testnet_deployment.arc90_uri_netauth,
        app_id=testnet_app_client.app_id,
        box_name=None,
    ).to_uri()

asset_id = algorand_client.send.asset_create(
  params=AssetCreateParams(
    sender=caller.address,
    total=1,
    asset_name="Dante Alighieri",
    unit_name="DANTE",
    url=arc89_partial_uri,
    decimals=0,
    manager=caller.address,
    )
).asset_id

metadata = AssetMetadata.from_json(
    asset_id=asset_id,
    json_obj={"name": "Dante", "description": "Sommo Poeta"},
    flags=MetadataFlags(
        reversible=ReversibleFlags.empty(),
        irreversible=IrreversibleFlags(arc89_native=True),
    ),
)

mbr_delta = registry.write.create_metadata(asset_manager=caller, metadata=metadata)
print(mbr_delta)
```

#### From a smart contract

The AVM client lets an Algorand Python contract call the registry with an inner
transaction. It is a separate package, `asa_metadata_registry_avm`, so the contract
does not import the off-chain SDK; it needs `algorand-python`, which the SDK does not
install:

```python
from algopy import Application, ARC4Contract, UInt64, arc4

from asa_metadata_registry_avm import AsaMetadataRegistry


class AvmCaller(ARC4Contract):
    @arc4.abimethod
    def is_metadata_short(self, registry: Application, asset_id: UInt64) -> bool:
        result, _txn = arc4.abi_call(
            AsaMetadataRegistry.arc89_is_metadata_short,
            arc4.UInt64(asset_id),
            app_id=registry,
        )
        return result.flag.native
```
