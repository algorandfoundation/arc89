import os
import subprocess
import sys
from pathlib import Path

import pytest
from algokit_utils import (
    AlgoAmount,
    AlgorandClient,
    AppClient,
    AppClientMethodCallParams,
    AssetCreateParams,
    LogicError,
    PaymentParams,
    SendAppTransactionResult,
    SigningAccount,
)

from asa_metadata_registry import AssetMetadata, MetadataBody, MetadataFlags
from asa_metadata_registry import constants as const
from asa_metadata_registry.generated.asa_metadata_registry_client import (
    Arc89CheckMetadataExistsArgs,
    AsaMetadataRegistryClient,
)
from smart_contracts.asa_metadata_registry import errors as err
from tests.helpers.utils import get_metadata_from_state

MANAGER_APP = Path(__file__).parent.parent / "helpers" / "manager_app.py"
FEE = AlgoAmount(micro_algo=30_000)  # covers inner transactions and args surcharge

# Head call payload and extra payload
SMALL = (b'{"name":', b'"Manager App"}')
LARGE = (b"x" * const.FIRST_PAYLOAD_MAX_SIZE, b"x" * const.EXTRA_PAYLOAD_MAX_SIZE)


@pytest.fixture(scope="session")
def manager_app_spec(tmp_path_factory: pytest.TempPathFactory) -> str:
    out_dir = tmp_path_factory.mktemp("manager_app")
    subprocess.run(
        [sys.executable, "-m", "puyapy", str(MANAGER_APP), f"--out-dir={out_dir}"],
        env=os.environ | {"VIRTUAL_ENV": sys.prefix},  # where puyapy finds algopy
        check=True,
    )
    return (out_dir / "ManagerApp.arc56.json").read_text()


@pytest.fixture(scope="function")
def manager_app(
    algorand_client: AlgorandClient,
    asset_manager: SigningAccount,
    manager_app_spec: str,
) -> AppClient:
    # A foreign App: not created by the registry creator
    factory = algorand_client.client.get_app_factory(
        app_spec=manager_app_spec, default_sender=asset_manager.address
    )
    client, _ = factory.send.bare.create()
    algorand_client.send.payment(
        PaymentParams(
            sender=asset_manager.address,
            receiver=client.app_address,
            amount=AlgoAmount(algo=5),
        )
    )
    return client


@pytest.fixture(scope="function")
def managed_asa(
    algorand_client: AlgorandClient,
    asset_manager: SigningAccount,
    manager_app: AppClient,
) -> int:
    return algorand_client.send.asset_create(
        AssetCreateParams(
            sender=asset_manager.address, total=42, manager=manager_app.app_address
        )
    ).asset_id


def _call(
    app: AppClient, method: str, args: list[object]
) -> SendAppTransactionResult[object]:
    return app.send.call(
        AppClientMethodCallParams(method=method, args=args, static_fee=FEE)
    )


def _balance(app: AppClient) -> int:
    return app.algorand.account.get_information(app.app_address).amount.micro_algo


def _create_metadata(
    registry: AsaMetadataRegistryClient,
    app: AppClient,
    asset_id: int,
    payload: tuple[bytes, bytes] = SMALL,
) -> tuple[AssetMetadata, SendAppTransactionResult[object]]:
    head, extra = payload
    metadata = AssetMetadata(
        asset_id=asset_id,
        body=MetadataBody(head + extra),
        flags=MetadataFlags.empty(),
        deprecated_by=0,
    )
    mbr = metadata.get_mbr_delta(old_size=None).amount
    result = _call(
        app, "create_metadata", [registry.app_id, asset_id, mbr, head, extra]
    )
    return metadata, result


@pytest.mark.parametrize(
    "payload, budget_itxns", [(SMALL, False), (LARGE, True)], ids=["small", "large"]
)
def test_create_metadata(
    asa_metadata_registry_client: AsaMetadataRegistryClient,
    manager_app: AppClient,
    managed_asa: int,
    payload: tuple[bytes, bytes],
    *,
    budget_itxns: bool,
) -> None:
    balance = _balance(manager_app)
    metadata, result = _create_metadata(
        asa_metadata_registry_client, manager_app, managed_asa, payload
    )

    created = get_metadata_from_state(asa_metadata_registry_client, managed_asa)
    assert created.body.raw_bytes == metadata.body.raw_bytes
    assert created.header.metadata_hash == metadata.compute_metadata_hash()
    mbr = metadata.get_mbr_delta(old_size=None).amount
    assert _balance(manager_app) == balance - mbr
    # The head call follows the MBR payment in the inner group
    head_call = result.confirmation["inner-txns"][1]
    assert ("inner-txns" in head_call) == budget_itxns


def test_replace_metadata_refund(
    asa_metadata_registry_client: AsaMetadataRegistryClient,
    manager_app: AppClient,
    managed_asa: int,
) -> None:
    metadata, _ = _create_metadata(
        asa_metadata_registry_client, manager_app, managed_asa
    )
    balance = _balance(manager_app)

    _call(
        manager_app,
        "replace_metadata",
        [asa_metadata_registry_client.app_id, managed_asa, b"{", b"}"],
    )

    replaced = get_metadata_from_state(asa_metadata_registry_client, managed_asa)
    assert replaced.body.raw_bytes == b"{}"
    refund = const.BYTE_MBR * (metadata.body.size - replaced.body.size)
    assert _balance(manager_app) == balance + refund


def test_delete_metadata_refund(
    asa_metadata_registry_client: AsaMetadataRegistryClient,
    manager_app: AppClient,
    managed_asa: int,
) -> None:
    balance = _balance(manager_app)
    _create_metadata(asa_metadata_registry_client, manager_app, managed_asa)

    _call(
        manager_app,
        "delete_metadata",
        [asa_metadata_registry_client.app_id, managed_asa],
    )

    existence = asa_metadata_registry_client.send.arc89_check_metadata_exists(
        args=Arc89CheckMetadataExistsArgs(asset_id=managed_asa),
    ).abi_return
    assert existence is not None
    assert not existence.metadata_exists
    assert _balance(manager_app) == balance


def test_fail_unauthorized(
    asa_metadata_registry_client: AsaMetadataRegistryClient,
    manager_app: AppClient,
    arc_89_asa: int,
) -> None:
    # The ASA Manager is an account, not the App
    with pytest.raises(LogicError, match=err.UNAUTHORIZED):
        _create_metadata(asa_metadata_registry_client, manager_app, arc_89_asa)


def test_foreign_box_read(
    asa_metadata_registry_client: AsaMetadataRegistryClient,
    manager_app: AppClient,
    mutable_short_metadata: AssetMetadata,
) -> None:
    asset_id = mutable_short_metadata.asset_id
    box = asa_metadata_registry_client.state.box.asset_metadata.get_value(asset_id)
    assert box is not None

    read = _call(
        manager_app,
        "read_box",
        [asa_metadata_registry_client.app_id, asset_id, 0, len(box)],
    ).abi_return
    assert read == list(box)


def test_fail_foreign_box_write(
    asa_metadata_registry_client: AsaMetadataRegistryClient,
    manager_app: AppClient,
    mutable_short_metadata: AssetMetadata,
) -> None:
    with pytest.raises(LogicError, match="may not write box"):
        _call(
            manager_app,
            "write_box",
            [asa_metadata_registry_client.app_id, mutable_short_metadata.asset_id],
        )
