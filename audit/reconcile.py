from dataclasses import dataclass

from catalog.common import transaction
from dispatch.lookup import HandoffReceipt, build_receipt
from dispatch.tickets import list_exhibition_handoffs
from mountgroup.links import find_group_id_for_handoff


@dataclass(frozen=True)
class Reconciliation:
    pending: list[HandoffReceipt]
    mounted: list[HandoffReceipt]
    removed: list[HandoffReceipt]


def reconcile_exhibition(db, exhibition):
    categories = {'pending': [], 'mounted': [], 'removed': []}
    with transaction(db, write=False):
        for ticket in list_exhibition_handoffs(db, exhibition):
            # 失标组原单由核对回执的 mount_groups 记载，categories 只列普通明标单。
            if find_group_id_for_handoff(db, ticket.id) is not None:
                continue
            receipt = build_receipt(db, ticket)
            categories[receipt.state].append(receipt)
    return Reconciliation(**categories)
