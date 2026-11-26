"""整组一一对应的枚举与可能归属推导。

对应只由到货候选和补报实读决定；垫片资格不参与候选排除，
而是在服务层对**每一种**相容对应逐一核验实用垫片。
"""
from itertools import permutations


def compatible_permutations(handoff_ids, candidates, observations=None):
    """返回所有与证据相容的整组一一对应。

    ``handoff_ids`` 为互不相同的原交接号（长度 2 至 6）。
    ``candidates[i]`` 是第 i 座的原始到货候选号列表。
    ``observations`` 为 ``{座序号: 实读交接号或 None}``。

    结果的每个元组 ``perm`` 满足 ``perm[i]`` 为第 i 座对应的交接号，
    且元组是 ``handoff_ids`` 的一个排列（天然一一对应）。
    """
    observations = observations or {}
    allowed = []
    for index, seat_candidates in enumerate(candidates):
        possible = set(seat_candidates)
        observed = observations.get(index)
        if observed is not None:
            possible &= {observed}
        allowed.append(possible)
    return [
        perm for perm in permutations(tuple(handoff_ids))
        if all(perm[i] in allowed[i] for i in range(len(handoff_ids)))
    ]


def derive_possibilities(handoff_ids, base_ids, permutations_):
    """从相容对应推导每座的可能交接号与每件的可能原座。"""
    seat_handoffs = [set() for _ in base_ids]
    handoff_bases = {handoff_id: set() for handoff_id in handoff_ids}
    for perm in permutations_:
        for seat_index, handoff_id in enumerate(perm):
            seat_handoffs[seat_index].add(handoff_id)
            handoff_bases[handoff_id].add(base_ids[seat_index])
    seat_possible = [sorted(values) for values in seat_handoffs]
    possible_bases = {
        handoff_id: sorted(bases)
        for handoff_id, bases in handoff_bases.items()
    }
    return seat_possible, possible_bases
