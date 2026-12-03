"""Regression tests for the SDK findings of the v1.1.0 review (offline)."""

from unittest.mock import Mock

import pytest
from algosdk.error import AlgodHTTPError
from algosdk.v2client.algod import AlgodClient

from asa_metadata_registry import (
    Arc90Uri,
    AsaMetadataRegistry,
    AsaMetadataRegistryRead,
    AsaNotFoundError,
    AssetMetadata,
    InvalidArc90UriError,
    MetadataEncodingError,
    RegistryConfig,
    RegistryResolutionError,
    WriteOptions,
)
from asa_metadata_registry import constants as const
from asa_metadata_registry.algod import AlgodBoxReader
from asa_metadata_registry.codec import b64_decode, b64url_encode
from asa_metadata_registry.read.box import AsaMetadataRegistryBoxRead, _b64_decode
from asa_metadata_registry.validation import decode_metadata_json

TESTNET_GH_URI = (
    f"algorand://gh:{b64url_encode(b64_decode(const.TESTNET_GH_B64))}"
    "/app/778764613?box=AAAAAAAAMDk"
)


def _algod(genesis_hash_b64: str) -> Mock:
    algod = Mock(spec=AlgodClient)
    algod.suggested_params.return_value = Mock(gh=genesis_hash_b64)
    return algod


class TestNetwork:
    def test_for_network_rejects_another_network(self) -> None:
        with pytest.raises(RegistryResolutionError, match="not 'testnet'"):
            AsaMetadataRegistry.for_network(
                "testnet", algod=_algod(const.MAINNET_GH_B64)
            )
        registry = AsaMetadataRegistry.for_network(
            "testnet", algod=_algod(const.TESTNET_GH_B64)
        )
        assert registry.config.app_id == 778764613

    def test_arc90_uri_derives_the_netauth(self) -> None:
        registry = AsaMetadataRegistry.from_algod(
            algod=_algod(const.TESTNET_GH_B64), app_id=778764613
        )
        uri = registry.arc90_uri(asset_id=12345).to_uri()
        assert uri == "algorand://net:testnet/app/778764613?box=AAAAAAAAMDk"

    def test_app_client_only_knows_its_network(self) -> None:
        """Without algod, the reader takes the network from the app client, as the facade."""
        app_client = Mock(app_id=778764613)
        app_client.algorand.client.algod = _algod(const.TESTNET_GH_B64)
        registry = AsaMetadataRegistry(
            config=RegistryConfig(app_id=778764613), app_client=app_client
        )
        uri = registry.arc90_uri(asset_id=12345)
        assert uri.netauth == "net:testnet"
        assert registry.read.resolve_arc90_uri(asset_id=12345) == uri
        # A URI of another network is not trusted, even naming the same registry
        with pytest.raises(RegistryResolutionError, match="connected network"):
            registry.read.resolve_arc90_uri(
                metadata_uri="algorand://net:betanet/app/778764613?box=AAAAAAAAMDk"
            )

    def test_equivalent_gh_netauth_is_accepted(self) -> None:
        reader = AsaMetadataRegistryRead(
            app_id=778764613,
            netauth="net:testnet",
            algod=AlgodBoxReader(_algod(const.TESTNET_GH_B64)),
        )
        assert reader.resolve_arc90_uri(metadata_uri=TESTNET_GH_URI).app_id == 778764613
        with pytest.raises(RegistryResolutionError):
            reader.resolve_arc90_uri(
                metadata_uri="algorand://app/778764613?box=AAAAAAAAMDk"
            )

    def test_trusted_versions_reach_the_reader(self) -> None:
        registry = AsaMetadataRegistry(
            config=RegistryConfig(app_id=1, trusted_versions=(2,))
        )
        assert registry.read.trusted_versions == (2,)

    def test_constructors_take_trusted_versions(self) -> None:
        algod = _algod(const.TESTNET_GH_B64)
        by_algod = AsaMetadataRegistry.from_algod(
            algod=algod, app_id=1, trusted_versions=(2,)
        )
        by_network = AsaMetadataRegistry.for_network(
            "testnet", algod=algod, trusted_versions=(2,)
        )
        assert by_algod.read.trusted_versions == (2,)
        assert by_network.read.trusted_versions == (2,)


class TestAlgodErrors:
    @pytest.mark.parametrize("code,not_found", [(404, True), (500, False)])
    def test_status_code_decides(self, code: int, *, not_found: bool) -> None:
        algod = Mock(spec=AlgodClient)
        algod.application_box_by_name.side_effect = AlgodHTTPError(
            "upstream not found in pool", code
        )
        reader = AlgodBoxReader(algod)
        if not_found:
            assert reader.try_get_metadata_box(app_id=1, asset_id=2) is None
        else:
            with pytest.raises(AlgodHTTPError):
                reader.try_get_metadata_box(app_id=1, asset_id=2)


class TestJson:
    def test_deep_nesting_is_an_encoding_error(self) -> None:
        body = b'{"a":' + b"[" * 5000 + b"]" * 5000 + b"}"
        with pytest.raises(MetadataEncodingError, match="nested too deeply"):
            decode_metadata_json(body)

    def test_signed_zero_is_not_an_integer(self) -> None:
        obj = decode_metadata_json(b'{"a":-0,"b":0,"c":-1}')
        assert isinstance(obj["a"], float)
        assert obj["b"] == 0 and isinstance(obj["b"], int)
        assert obj["c"] == -1


class TestBase64AsTheAvm:
    @pytest.mark.parametrize(
        "value,url,expected",
        [
            ("AQ==", False, b"\x01"),
            ("AQ", False, b"\x01"),
            ("AQID\nBAUG", False, b"\x01\x02\x03\x04\x05\x06"),
            ("f_________8", True, bytes([0x7F]) + b"\xff" * 7),
        ],
    )
    def test_accepted(self, value: str, expected: bytes, *, url: bool) -> None:
        assert _b64_decode(value, url=url) == expected

    @pytest.mark.parametrize(
        "value,url",
        [("AR==", False), ("AQ===", True), ("AQ=", False), ("f/////////8", True)],
    )
    def test_rejected(self, value: str, *, url: bool) -> None:
        with pytest.raises(ValueError):
            _b64_decode(value, url=url)


class TestUriGrammar:
    @pytest.mark.parametrize(
        "uri",
        [
            "algorand://net:testnet/app/778764613\n?box=AAAAAAAAMDk",
            "algorand://net:testnet\n/app/778764613?box=AAAAAAAAMDk",
            "algorand://app/" + "1" * 5000 + "?box=AAAAAAAAMDk",
        ],
    )
    def test_rejected(self, uri: str) -> None:
        with pytest.raises(InvalidArc90UriError):
            Arc90Uri.parse(uri)

    def test_trailing_newline_fragment_is_ignored(self) -> None:
        uri = Arc90Uri.parse("algorand://app/1?box=AAAAAAAAMDk#arc3\n")
        assert uri.compliance.arcs == ()

    def test_scheme_is_case_insensitive(self) -> None:
        assert Arc90Uri.parse("ALGORAND://app/1?box=AAAAAAAAMDk").app_id == 1


class TestModelsAndOptions:
    def test_from_bytes_copies_the_buffer(self) -> None:
        buffer = bytearray(b'{"name":"good"}')
        metadata = AssetMetadata.from_bytes(asset_id=1, metadata_bytes=buffer)
        buffer[9:13] = b"evil"
        assert metadata.body.raw_bytes == b'{"name":"good"}'

    @pytest.mark.parametrize(
        "field", ["extra_resources", "fee_padding_txns", "fee_pool"]
    )
    def test_write_options_reject_negative_values(self, field: str) -> None:
        with pytest.raises(ValueError):
            WriteOptions(**{field: -1})


class TestLeftovers:
    def test_genesis_hash_is_fetched_once(self) -> None:
        algod = _algod(const.TESTNET_GH_B64)
        reader = AlgodBoxReader(algod)
        assert reader.get_genesis_hash_b64() == reader.get_genesis_hash_b64()
        assert algod.suggested_params.call_count == 1

    def test_empty_netauth_is_mainnet(self) -> None:
        reader = AsaMetadataRegistryRead(app_id=7, netauth="")
        uri = reader.resolve_arc90_uri(metadata_uri="algorand://app/7?box=AAAAAAAAMDk")
        assert uri.netauth is None

    @pytest.mark.parametrize("literal", [b"1E400", b"9" * 400])
    def test_number_out_of_range_is_an_encoding_error(self, literal: bytes) -> None:
        with pytest.raises(MetadataEncodingError, match="out of range"):
            decode_metadata_json(b'{"a":' + literal + b"}")

    def test_box_getter_requires_the_asa(self) -> None:
        algod = Mock(spec=AlgodClient)
        algod.asset_info.side_effect = AlgodHTTPError("asset does not exist", 404)
        box = AsaMetadataRegistryBoxRead(
            algod=AlgodBoxReader(algod), app_id=1, params=Mock()
        )
        with pytest.raises(AsaNotFoundError):
            box.arc89_get_metadata_header(asset_id=2)
        algod.application_box_by_name.assert_not_called()
