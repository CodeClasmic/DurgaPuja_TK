# FILE: contracts/deploy.config.py

import algokit_utils
from algosdk.v2client.algod import AlgodClient
from algosdk.v2client.indexer import IndexerClient

def deploy(
    algod_client: AlgodClient,
    indexer_client: IndexerClient,
    app_spec: algokit_utils.ApplicationSpecification,
    deployer: algokit_utils.Account,
) -> None:
    """Deploys the PujoDAO contract."""
    app_client = algokit_utils.ApplicationClient(
        algod_client,
        app_spec,
        signer=deployer,
    )

    # Deploy the app, passing the deployer's address as the treasury
    app_client.create(
        treasury_address=deployer.address
    )
    print("🚀 PujoDAO deployed successfully!")
    print(f"App ID: {app_client.app_id}")
    
    created_token = app_client.get_global_state()["token_id"]
    print(f"💰 Minted 'Pujo Token' with Asset ID: {created_token}")
