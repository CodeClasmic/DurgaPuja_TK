# FILE: contracts/pujo_dao_contract.py

import beaker
import pyteal as pt

# BoxMapping import may live in different modules depending on the beaker version; try fallbacks.
try:
    from beaker import BoxMapping
except Exception:
    try:
        from beaker import BoxMapping
    except Exception:
        # Fallback for environments (or static analysis) where beaker's BoxMapping cannot be resolved.
        # This assigns a permissive type so the module can still be loaded; replace with the real import
        # when deploying in an environment with beaker installed.
        from typing import Any
        BoxMapping = Any

# Define the structure for a proposal using an ABI Struct
class Proposal(pt.abi.NamedTuple):
    name: pt.abi.Field[pt.abi.String]
    start_time: pt.abi.Field[pt.abi.Uint64]
    end_time: pt.abi.Field[pt.abi.Uint64]
    for_votes: pt.abi.Field[pt.abi.Uint64]
    against_votes: pt.abi.Field[pt.abi.Uint64]
    executed: pt.abi.Field[pt.abi.Bool]
    recipient: pt.abi.Field[pt.abi.Address]
    amount: pt.abi.Field[pt.abi.Uint64]

# Define the application's global and local state
class PujoDAOState:
    admin = beaker.GlobalStateValue(
        stack_type=pt.TealType.bytes,
        descr="The address of the DAO administrator."
    )
    token_id = beaker.GlobalStateValue(
        stack_type=pt.TealType.uint64,
        descr="The ID of the PUJO governance token."
    )
    next_proposal_id = beaker.GlobalStateValue(
        stack_type=pt.TealType.uint64,
        descr="The ID for the next proposal to be created."
    )
    # Using BoxMapping for scalable proposal storage. Maps a proposal ID (Uint64) to a Proposal struct.
    proposals = BoxMapping(pt.abi.Uint64, Proposal)

class PujoDAOAccountState:
    pujo_tokens = beaker.LocalStateValue(
        stack_type=pt.TealType.uint64,
        descr="The user's balance of PUJO tokens."
    )
    # Using a Box per user to track their votes, avoiding local state size limits.
    voted_proposals = BoxMapping(pt.abi.Uint64, pt.abi.Bool)


app = beaker.Application("PujoDAO", state=PujoDAOState, account_state=PujoDAOAccountState)

# --- Application Lifecycle Methods ---

@app.create
def create(treasury_address: pt.abi.Address) -> pt.Expr:
    """Runs on creation to set up the DAO and mint the governance token."""
    return pt.Seq(
        app.state.admin.set(pt.Txn.sender()),
        app.state.next_proposal_id.set(pt.Int(1)),
        # Create the PUJO Governance Token
        pt.InnerTxnBuilder.Execute({
            pt.TxnField.type_enum: pt.TxnType.AssetConfig,
            pt.TxnField.config_asset_name: pt.Bytes("Pujo Governance Token"),
            pt.TxnField.config_asset_unit_name: pt.Bytes("PUJO"),
            pt.TxnField.config_asset_total: pt.Int(1_000_000_000_000_000),
            pt.TxnField.config_asset_manager: pt.Global.current_application_address(),
            pt.TxnField.config_asset_reserve: pt.Global.current_application_address(),
            pt.TxnField.fee: pt.Int(0),
        }),
        app.state.token_id.set(pt.InnerTxn.created_asset_id()),
    )

@app.opt_in
def opt_in() -> pt.Expr:
    """Allows a user to opt into the contract and the PUJO token."""
    return pt.Seq(
        # Initialize local state for the user
        app.account_state.pujo_tokens.set(pt.Int(0)),
        # Inner transaction for the user to opt-in to the PUJO token
        pt.InnerTxnBuilder.Execute({
            pt.TxnField.type_enum: pt.TxnType.AssetTransfer,
            pt.TxnField.xfer_asset: app.state.token_id,
            pt.TxnField.asset_receiver: pt.Txn.sender(),
            pt.TxnField.asset_amount: pt.Int(0),
            pt.TxnField.fee: pt.Int(0),
        })
    )

# --- DAO Functionality Methods ---

@app.external
def donate(payment: pt.abi.PaymentTransaction) -> pt.Expr:
    """Accepts ALGO donations and distributes PUJO tokens in return."""
    return pt.Seq(
        # Validate the payment transaction
        pt.Assert(payment.get().receiver() == pt.Global.current_application_address()),
        # Calculate tokens to send (1 ALGO = 10 PUJO)
        tokens_to_send := payment.get().amount() // 100_000,
        # Send PUJO tokens to the donor
        pt.InnerTxnBuilder.Execute({
            pt.TxnField.type_enum: pt.TxnType.AssetTransfer,
            pt.TxnField.xfer_asset: app.state.token_id,
            pt.TxnField.asset_receiver: payment.get().sender(),
            pt.TxnField.asset_amount: tokens_to_send,
            pt.TxnField.fee: pt.Int(0),
        }),
        # Update the user's token balance in their local state
        app.account_state.pujo_tokens[payment.get().sender()].set(
            app.account_state.pujo_tokens[payment.get().sender()] + tokens_to_send
        )
    )

@app.external(authorize=beaker.Authorize.only_creator())
def create_proposal(name: pt.abi.String, start_offset: pt.abi.Uint64, length: pt.abi.Uint64, recipient: pt.abi.Address, amount: pt.abi.Uint64) -> pt.Expr:
    """Creates a new proposal, callable only by the admin."""
    proposal_id = app.state.next_proposal_id.get()
    start_time = pt.Global.latest_timestamp() + start_offset.get()
    end_time = start_time + length.get()

    # Create a new Proposal struct instance
    new_proposal = Proposal()
    return pt.Seq(
        new_proposal.set(name, start_time, end_time, pt.Int(0), pt.Int(0), pt.const(False), recipient, amount),
        # Save the new proposal into the BoxMapping
        app.state.proposals[proposal_id].set(new_proposal),
        # Increment the proposal ID counter
        app.state.next_proposal_id.set(proposal_id + pt.Int(1))
    )

@app.external
def vote(proposal_id: pt.abi.Uint64, in_favor: pt.abi.Bool) -> pt.Expr:
    """Allows users with PUJO tokens to vote on a proposal."""
    voter_address = pt.Txn.sender()
    voter_tokens = app.account_state.pujo_tokens[voter_address].get()
    
    return pt.Seq(
        # Assert user has tokens to vote with
        pt.Assert(voter_tokens > pt.Int(0)),
        # Assert user hasn't voted on this proposal before
        pt.Assert(app.account_state.voted_proposals[proposal_id].exists() == pt.Int(0)),
        # Get the proposal from Box storage
        (proposal := Proposal()).decode(app.state.proposals[proposal_id].get()),
        # Assert voting period is active
        pt.Assert(pt.Global.latest_timestamp() >= proposal.start_time),
        pt.Assert(pt.Global.latest_timestamp() <= proposal.end_time),
        # Update vote counts
        pt.If(in_favor.get())
        .Then(proposal.for_votes.set(proposal.for_votes.get() + voter_tokens))
        .Else(proposal.against_votes.set(proposal.against_votes.get() + voter_tokens)),
        # Save the updated proposal back to the Box
        app.state.proposals[proposal_id].set(proposal),
        # Mark that the user has voted on this proposal
        app.account_state.voted_proposals[proposal_id].set(pt.const(True)),
    )

@app.external
def execute_proposal(proposal_id: pt.abi.Uint64) -> pt.Expr:
    """Executes a passed proposal, sending funds from the treasury."""
    return pt.Seq(
        (proposal := Proposal()).decode(app.state.proposals[proposal_id].get()),
        # Assert voting is over
        pt.Assert(pt.Global.latest_timestamp() > proposal.end_time),
        # Assert proposal has not been executed yet
        pt.Assert(proposal.executed.get() == pt.const(False)),
        # Assert the 'for' votes are greater than 'against' votes
        pt.Assert(proposal.for_votes.get() > proposal.against_votes.get()),
        # Pay the recipient from the app's treasury account
        pt.InnerTxnBuilder.Execute({
            pt.TxnField.type_enum: pt.TxnType.Payment,
            pt.TxnField.receiver: proposal.recipient.get(),
            pt.TxnField.amount: proposal.amount.get(),
            pt.TxnField.fee: pt.Int(0),
        }),
        # Mark proposal as executed
        proposal.executed.set(pt.const(True)),
        app.state.proposals[proposal_id].set(proposal),
    )

# --- Read-Only Methods ---

@app.external(read_only=True)
def get_proposal(proposal_id: pt.abi.Uint64, *, output: Proposal) -> pt.Expr:
    """A helper method to read proposal data."""
    return app.state.proposals[proposal_id].store_into(output)
