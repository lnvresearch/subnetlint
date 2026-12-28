"""Calls a subnet's own code that sets weights, unchanged, with made-up scores: three miners get 3, 2 and 1 parts.

Run by run.py, under ``subnetlint dry-run``. Nothing of the subnets' code is copied here; it is loaded from their repository at a fixed
commit (SUBNET_CODE). What stands in for the rest of their validator (its database, its scoring) is made here and is as small as their
function allows. Subnet 4 needs no starter, its program is run as it is.
"""
import asyncio
import logging
import os
import sys
from types import SimpleNamespace as Fake

CODE, NODE, NETUID = os.environ["SUBNET_CODE"], os.environ["NODE"], int(os.environ["SUBNET"])
UIDS, SCORES = [1, 2, 3], [3.0, 2.0, 1.0]


def path(*parts):
    for p in parts:
        sys.path.insert(0, os.path.join(CODE, *p.split("/")))


def wallet():
    import bittensor as bt
    return bt.Wallet(name="throwaway", hotkey="throwaway", path=os.environ["WALLETS"])


def subnet_80():
    path("")
    import bittensor as bt
    import validator
    uids = ["miner-%d" % u for u in range(5)]
    validator.set_weights_on_chain(bt.Subtensor(NODE), wallet(), NETUID, {uids[u]: s for u, s in zip(UIDS, SCORES)}, uids)


def subnet_1():
    path("shared/common/src", "src/validator/src")
    os.environ.update(BITTENSOR="True", NETUID=str(NETUID), NETWORK=NODE)
    from validator.bt_utils import get_subtensor
    from validator.validator import Validator
    client = get_subtensor()
    me = Fake(wallet=wallet(), subtensor=client, metagraph=Fake(n=5, uids=list(range(5)), netuid=NETUID))
    asyncio.run(Validator.set_weights(me, dict(zip(UIDS, SCORES))))


def subnet_5():
    path("")
    import bittensor as bt
    import numpy as np
    from rlvr.neurons import decentralized
    keys = ["miner-%d" % u for u in range(5)]
    meta = Fake(hotkeys=keys, coldkeys=keys, uids=list(range(5)), validator_permit=[False] * 5, owner_hotkey=None)
    scores = np.array([0.0, 0.5, 1 / 3, 1 / 6, 0.0])
    engine = Fake(histories={1: [1.0] * 100_000}, get_weights=lambda n, blocked=None: scores)
    decentralized._submit_local_weights(Fake(metagraph=meta, subtensor=bt.Subtensor(NODE), wallet=wallet()), engine, Fake(netuid=NETUID))


def subnet_6():
    path("")
    import bittensor as bt
    import numpy as np
    from neurons.validator.tasks.set_weights import SetWeights
    from neurons.validator.version import __spec_version__

    async def go():
        async with bt.AsyncSubtensor(NODE) as client:
            me = Fake(netuid=NETUID, spec_version=__spec_version__, chain_client=client, wallet=wallet(), logger=logging.getLogger("subnet"), last_set_weights_at=0)
            await SetWeights.subtensor_set_weights(me, np.array(UIDS), np.array(SCORES))
    asyncio.run(go())


def subnet_8():
    path("")
    import bittensor as bt
    from shared_objects.subtensor_ops.subtensor_ops import SubtensorOpsManager
    me = Fake(subtensor=bt.Subtensor(NODE), round_robin_enabled=False, round_robin_networks=[])
    print(SubtensorOpsManager._set_weights_with_retry(me, NETUID, wallet(), UIDS, SCORES, 0))


def subnet_10():
    path("")
    import bittensor as bt
    from chain.weights import set_weights
    me = Fake(uid=0, validator_permit=True)
    set_weights(bt.Subtensor(NODE), wallet(), Fake(by_hotkey=lambda key: me), netuid=NETUID, uids=UIDS, weights=SCORES)


def subnet_11():
    path("")
    import bittensor as bt
    from trajectoryrl.base.validator import TrajectoryValidator
    me = Fake(subtensor=bt.Subtensor(NODE), wallet=wallet(), config=Fake(netuid=NETUID))
    asyncio.run(TrajectoryValidator._do_set_weights(me, UIDS, SCORES))


globals()["subnet_%d" % NETUID]()
print("the subnet's code came back without setting weights")
