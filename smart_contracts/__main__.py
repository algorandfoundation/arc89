import dataclasses
import importlib
import logging
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from shutil import rmtree

from algokit_utils.config import config
from dotenv import load_dotenv

AVM_VERSION = 12


# Set trace_all to True to capture all transactions, defaults to capturing traces only on failure
# Learn more about using AlgoKit AVM Debugger to debug your TEAL source codes and inspect various kinds of
# Algorand transactions in atomic groups -> https://github.com/algorandfoundation/algokit-avm-vscode-debugger
config.configure(debug=True, trace_all=False)

# Set up logging and load environment variables.
logging.basicConfig(
    level=logging.DEBUG, format="%(asctime)s %(levelname)-10s: %(message)s"
)
logger = logging.getLogger(__name__)
logger.info("Loading .env")
load_dotenv()

# Determine the root path based on this file's location.
root_path = Path(__file__).parent

# ----------------------- Contract Configuration ----------------------- #


@dataclasses.dataclass
class SmartContract:
    path: Path
    name: str
    deploy: Callable[[], None] | None = None


def import_contract(folder: Path) -> Path:
    """Imports the contract from a folder if it exists."""
    contract_path = folder / "contract.py"
    if contract_path.exists():
        return contract_path
    else:
        raise Exception(f"Contract not found in {folder}")


def import_deploy_if_exists(folder: Path) -> Callable[[], None] | None:
    """Imports the deploy function from a folder if it exists."""
    try:
        module_name = f"{folder.parent.name}.{folder.name}.deploy_config"
        deploy_module = importlib.import_module(module_name)
        return deploy_module.deploy  # type: ignore[no-any-return, misc]
    except ImportError:
        return None


def has_contract_file(directory: Path) -> bool:
    """Checks whether the directory contains a contract.py file."""
    return (directory / "contract.py").exists()


# Use the current directory (root_path) as the base for contract folders and exclude
# folders that start with '_' (internal helpers).
contracts: list[SmartContract] = [
    SmartContract(
        path=import_contract(folder),
        name=folder.name,
        deploy=import_deploy_if_exists(folder),
    )
    for folder in root_path.iterdir()
    if folder.is_dir() and has_contract_file(folder) and not folder.name.startswith("_")
]

# -------------------------- Build Logic -------------------------- #

deployment_extension = "py"


def _get_output_path(output_dir: Path, deployment_extension: str) -> Path:
    """Constructs the output path for the generated client file."""
    return output_dir / Path(
        "{contract_name}"
        + ("_client" if deployment_extension == "py" else "Client")
        + f".{deployment_extension}"
    )


def build(
    output_dir: Path,
    contract_path: Path,
    client_output_dir: Path | None = None,
    avm_client_output_dir: Path | None = None,
) -> Path:
    """
    Builds the contract by exporting (compiling) its source and generating a client.
    If the output directory already exists, it is cleared.

    Args:
        output_dir: Directory where contract artifacts will be saved
        contract_path: Path to the contract.py file
        client_output_dir: Optional directory where the generated client will be saved.
                          If None, client is saved to output_dir.
        avm_client_output_dir: Optional directory where the generated AVM client will be
                          saved. If None, it is saved with the client.
    """
    output_dir = output_dir.resolve()
    if output_dir.exists():
        rmtree(output_dir)
    output_dir.mkdir(exist_ok=True, parents=True)

    # Prepare client output directory if specified
    if client_output_dir is not None:
        client_output_dir = client_output_dir.resolve()
        # Only create the directory if it doesn't exist, don't remove it
        client_output_dir.mkdir(exist_ok=True, parents=True)
        # Remove the specific client file that will be regenerated
        client_file_path = _get_output_path(client_output_dir, deployment_extension)
        if client_file_path.exists():
            client_file_path.unlink()

    logger.info(f"Exporting {contract_path} to {output_dir}")

    build_result = subprocess.run(
        [
            "algokit",
            "--no-color",
            "compile",
            "python",
            str(contract_path.resolve()),
            f"--out-dir={output_dir}",
            "--output-source-map",
            f"--target-avm-version={AVM_VERSION}",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )

    if build_result.stdout:
        print(build_result.stdout)

    if build_result.returncode:
        raise Exception(f"Could not build contract:\n{build_result.stdout}")

    # Look for arc56.json files and generate the client based on them.
    app_spec_file_names: list[str] = [
        file.name for file in output_dir.glob("*.arc56.json")
    ]

    client_file: str | None = None
    if not app_spec_file_names:
        logger.warning(
            "No '*.arc56.json' file found (likely a logic signature being compiled). Skipping client generation."
        )
    else:
        # Determine where to save the client
        target_dir = client_output_dir if client_output_dir is not None else output_dir

        # Generate Python App Clients (off-chain)
        for file_name in app_spec_file_names:
            logger.info(f"Generating App Client (off-chain) for {file_name}")

            client_file = file_name
            print(file_name)
            generate_result = subprocess.run(
                [
                    "algokit",
                    "generate",
                    "client",
                    str(output_dir),
                    "--output",
                    str(_get_output_path(target_dir, deployment_extension)),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )

            if generate_result.stdout:
                print(generate_result.stdout)

            if generate_result.returncode:
                if "No such command" in generate_result.stdout:
                    raise Exception(
                        "Could not generate typed client, requires AlgoKit 2.0.0 or later. Please update AlgoKit"
                    )
                else:
                    raise Exception(
                        f"Could not generate typed client:\n{generate_result.stdout}"
                    )

        # Generate Python AVM Clients (on-chain)
        avm_target_dir = avm_client_output_dir or target_dir
        for file_name in app_spec_file_names:
            logger.info(f"Generating AVM Client (on-chain) for {file_name}")

            puyapy_result = subprocess.run(
                [
                    "puyapy-clientgen",
                    str(output_dir / file_name),
                    "--out-dir",
                    str(avm_target_dir),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )

            if puyapy_result.stdout:
                print(puyapy_result.stdout)

            if puyapy_result.returncode:
                raise Exception(
                    f"Could not generate client with puyapy-clientgen:\n{puyapy_result.stdout}"
                )

            # Apply naming convention: {contract_name}_avm_client.py
            contract_name = file_name.removesuffix(".arc56.json")
            generated_file = avm_target_dir / f"client_{contract_name}.py"

            # Convert PascalCase to snake_case
            snake_case_name = re.sub(r"(?<!^)(?=[A-Z])", "_", contract_name).lower()
            desired_file = avm_target_dir / f"{snake_case_name}_avm_client.py"

            if not generated_file.exists():
                raise FileNotFoundError(
                    f"Expected generated AVM client '{generated_file.name}' was not created by puyapy-clientgen"
                )

            if desired_file.exists():
                desired_file.unlink()

            generated_file.rename(desired_file)
            logger.info(f"Renamed AVM client to {desired_file.name}")
    if client_file:
        return output_dir / client_file
    return output_dir


# --------------------------- Main Logic --------------------------- #


def main(action: str, contract_name: str | None = None) -> None:
    """Main entry point to build and/or deploy smart contracts."""
    artifact_path = root_path / "artifacts"
    # Define the client output directory
    client_output_path = (
        root_path.parent / "src" / "asa_metadata_registry" / "generated"
    )
    # A top-level package: contracts can't import the AVM client through the SDK
    avm_client_output_path = root_path.parent / "src" / "asa_metadata_registry_avm"

    # Filter contracts based on an optional specific contract name.
    filtered_contracts = [
        contract
        for contract in contracts
        if contract_name is None or contract.name == contract_name
    ]

    match action:
        case "build":
            for contract in filtered_contracts:
                logger.info(f"Building app at {contract.path}")
                build(
                    artifact_path / contract.name,
                    contract.path,
                    client_output_path,
                    avm_client_output_path,
                )
        case "deploy":
            for contract in filtered_contracts:
                output_dir = artifact_path / contract.name
                app_spec_file_name = next(
                    (
                        file.name
                        for file in output_dir.iterdir()
                        if file.is_file() and file.suffixes == [".arc56", ".json"]
                    ),
                    None,
                )
                if app_spec_file_name is None:
                    raise Exception("Could not deploy app, .arc56.json file not found")
                if contract.deploy:
                    logger.info(f"Deploying app {contract.name}")
                    contract.deploy()
        case "all":
            for contract in filtered_contracts:
                logger.info(f"Building app at {contract.path}")
                build(
                    artifact_path / contract.name,
                    contract.path,
                    client_output_path,
                    avm_client_output_path,
                )
                if contract.deploy:
                    logger.info(f"Deploying {contract.name}")
                    contract.deploy()
        case _:
            logger.error(f"Unknown action: {action}")


if __name__ == "__main__":
    if len(sys.argv) > 2:
        main(sys.argv[1], sys.argv[2])
    elif len(sys.argv) > 1:
        main(sys.argv[1])
    else:
        main("all")
