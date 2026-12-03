from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast

from algosdk.v2client.algod import AlgodClient

from .algod import AlgodBoxReader
from .app_client import import_generated_client
from .codec import Arc90Uri
from .deployments import DEFAULT_DEPLOYMENTS, netauth_for_genesis
from .errors import MissingAppClientError, RegistryResolutionError
from .generated.asa_metadata_registry_client import AsaMetadataRegistryClient
from .read.avm import AsaMetadataRegistryAvmRead
from .read.reader import AsaMetadataRegistryRead
from .write.writer import AsaMetadataRegistryWrite


@dataclass(frozen=True, slots=True)
class RegistryConfig:
    """
    Configuration for an ASA Metadata Registry singleton instance.
    """

    app_id: int | None = None
    netauth: str | None = None  # e.g. "net:testnet" or None (mainnet/unspecified)
    # Newer trusted registry versions, oldest first (Deprecated By is followed to them)
    trusted_versions: tuple[int, ...] = ()


class AsaMetadataRegistry:
    """
    Facade over the ARC-89 read/write APIs.

    Construct using one of the helpers:
    - `from_algod(...)` (read-only, fast box reads)
    - `from_app_client(...)` (simulate + writes, optionally with algod for box reads)
    """

    def __init__(
        self,
        *,
        config: RegistryConfig,
        algod: AlgodClient | None = None,
        app_client: AsaMetadataRegistryClient | None = None,
    ) -> None:
        self.config = config

        self._algod_reader: AlgodBoxReader | None = (
            AlgodBoxReader(algod) if algod is not None else None
        )

        self._base_generated_client = app_client
        self._app_client_algod_reader: AlgodBoxReader | None = None
        self._generated_client_factory: (
            Callable[[int], AsaMetadataRegistryClient] | None
        ) = None
        self._avm_reader_factory: Callable[[int], AsaMetadataRegistryAvmRead] | None = (
            None
        )
        self._write: AsaMetadataRegistryWrite | None = None

        if app_client is not None:
            # Normalize app_id from the provided generated client.
            # - missing attribute => None
            # - 0 / falsy => None
            client_app_id_raw = getattr(app_client, "app_id", None)

            client_app_id: int | None
            if client_app_id_raw in (None, ""):
                client_app_id = None
            else:
                client_app_id = int(cast(Any, client_app_id_raw)) or None

            # Guard against accidental mismatches when callers construct the registry directly
            # with a pinned app_id. If callers want to retarget the registry (e.g.
            # `from_app_client(..., app_id=...)`), they can pass an unbound client (app_id 0/None)
            # or rely on the higher-level constructor.
            if (
                config.app_id is not None
                and client_app_id is not None
                and client_app_id != config.app_id
            ):
                raise ValueError(
                    "App ID mismatch: provided app_client has app_id "
                    f"{client_app_id_raw}, but config specifies {config.app_id}"
                )

            # Build a factory that can create a generated client for arbitrary registry app_id,
            # using the same AlgoKit Algorand client instance.
            self._generated_client_factory = self._make_generated_client_factory(
                base_client=app_client
            )

            self._avm_reader_factory = lambda app_id: AsaMetadataRegistryAvmRead(
                self._generated_client_factory(int(app_id))  # type: ignore[misc]
            )

            write_client = app_client
            if client_app_id is None and config.app_id is not None:
                write_client = self._generated_client_factory(config.app_id)

            self._write = AsaMetadataRegistryWrite(write_client)

        self.read = AsaMetadataRegistryRead(
            app_id=config.app_id,
            algod=self._algod_reader,
            avm_factory=self._avm_reader_factory,
            netauth=config.netauth,
            trusted_versions=config.trusted_versions,
            # Without `algod`, the reader knows the network from the app client
            genesis_hash=self._genesis_hash,
        )

    def _genesis_hash(self) -> str | None:
        """Genesis hash (base64) of the connected network, if a client can tell."""
        if self._algod_reader is not None:
            return self._algod_reader.get_genesis_hash_b64()
        algorand = getattr(self._base_generated_client, "algorand", None)
        if algorand is None:
            return None
        if self._app_client_algod_reader is None:
            self._app_client_algod_reader = AlgodBoxReader(algorand.client.algod)
        return self._app_client_algod_reader.get_genesis_hash_b64()

    @property
    def write(self) -> AsaMetadataRegistryWrite:
        if self._write is None:
            raise MissingAppClientError(
                "Write operations require a generated AppClient"
            )
        return self._write

    # ------------------------------------------------------------------
    # Constructors
    # ------------------------------------------------------------------

    @classmethod
    def from_algod(
        cls,
        *,
        algod: AlgodClient,
        app_id: int | None,
        netauth: str | None = None,
        trusted_versions: tuple[int, ...] = (),
    ) -> AsaMetadataRegistry:
        return cls(
            config=RegistryConfig(
                app_id=app_id, netauth=netauth, trusted_versions=trusted_versions
            ),
            algod=algod,
            app_client=None,
        )

    @classmethod
    def for_network(
        cls,
        network: str,
        *,
        algod: AlgodClient | None = None,
        app_client: AsaMetadataRegistryClient | None = None,
        trusted_versions: tuple[int, ...] = (),
    ) -> AsaMetadataRegistry:
        """Pin the registry to a trusted deployment (`DEFAULT_DEPLOYMENTS`) by network name."""
        deployment = DEFAULT_DEPLOYMENTS.get(network)
        if deployment is None or deployment.app_id is None:
            raise RegistryResolutionError(
                f"No trusted deployment for network {network!r}"
            )
        registry = cls(
            config=RegistryConfig(
                app_id=deployment.app_id,
                netauth=deployment.arc90_uri_netauth,
                trusted_versions=trusted_versions,
            ),
            algod=algod,
            app_client=app_client,
        )
        genesis_hashes = [registry._genesis_hash()]
        if algod is not None and app_client is not None:
            genesis_hashes.append(
                AlgodBoxReader(app_client.algorand.client.algod).get_genesis_hash_b64()
            )
        for gh in genesis_hashes:
            if gh is not None and gh != deployment.genesis_hash_b64:
                raise RegistryResolutionError(
                    f"The connected network is not {network!r} (genesis hash {gh})"
                )
        return registry

    @classmethod
    def from_app_client(
        cls,
        app_client: AsaMetadataRegistryClient,
        *,
        algod: AlgodClient | None = None,
        app_id: int | None = None,
        netauth: str | None = None,
        trusted_versions: tuple[int, ...] = (),
    ) -> AsaMetadataRegistry:
        # If app_id isn't provided, attempt to read from the generated client's app_id.
        inferred_app_id = app_id
        if inferred_app_id is None:
            inferred_app_id = int(getattr(app_client, "app_id", 0) or 0) or None
        return cls(
            config=RegistryConfig(
                app_id=inferred_app_id,
                netauth=netauth,
                trusted_versions=trusted_versions,
            ),
            algod=algod,
            app_client=app_client,
        )

    # ------------------------------------------------------------------
    # URI helpers
    # ------------------------------------------------------------------

    def arc90_uri(self, *, asset_id: int, app_id: int | None = None) -> Arc90Uri:
        """
        Build a full ARC-90 URI for an asset_id using configured netauth + app_id.

        Note: this is an *off-chain* convenience; if you need the exact string returned by the
        on-chain method, use `read.arc89_get_metadata_partial_uri(source=MetadataSource.AVM)`.
        """
        resolved_app_id = app_id if app_id is not None else self.config.app_id
        if resolved_app_id is None:
            raise RegistryResolutionError("Cannot build ARC-90 URI without app_id")
        netauth = self.config.netauth or None
        if netauth is None:
            gh = self._genesis_hash()
            netauth = netauth_for_genesis(gh) if gh is not None else None
        return Arc90Uri(
            netauth=netauth, app_id=int(resolved_app_id), box_name=None
        ).with_asset_id(asset_id)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    @staticmethod
    def _make_generated_client_factory(
        *, base_client: AsaMetadataRegistryClient
    ) -> Callable[[int], AsaMetadataRegistryClient]:
        """
        Create a function that builds a new generated client instance for a given app_id.
        """
        mod = import_generated_client()
        client_cls = getattr(mod, "AsaMetadataRegistryClient", None)
        if client_cls is None:
            raise MissingAppClientError(
                "Could not locate AsaMetadataRegistryClient in generated module"
            )

        algorand = getattr(base_client, "algorand", None)
        if algorand is None:
            # Some versions store it on the internal app_client.
            app_client = getattr(base_client, "app_client", None)
            algorand = getattr(app_client, "algorand", None)
        if algorand is None:
            raise MissingAppClientError(
                "Base generated client does not expose an AlgoKit Algorand client"
            )

        # Extract default_sender and default_signer from the base client's app_client
        app_client = getattr(base_client, "app_client", None)
        default_sender = None
        default_signer = None
        if app_client is not None:
            default_sender = getattr(app_client, "_default_sender", None)
            default_signer = getattr(app_client, "_default_signer", None)

        clients: dict[int, Any] = {}

        def factory(app_id: int) -> Any:
            if int(app_id) not in clients:
                clients[int(app_id)] = client_cls(
                    algorand=algorand,
                    app_id=int(app_id),
                    default_sender=default_sender,
                    default_signer=default_signer,
                )
            return clients[int(app_id)]

        return factory
