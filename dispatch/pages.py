from dataclasses import asdict

from catalog.common import NotFound, record_id
from dispatch.handover import open_handoff
from dispatch.http import View, esc, field, form, link, select, table
from dispatch.lookup import get_receipt
from edition.snapshots import get_snapshot
from mountgroup.groups import handoff_group_view
from mountgroup.pages import seats_table_html


def show_handoff_form(db, fields):
    raw_id = fields.get('edition_id')
    if raw_id:
        edition_id = record_id(raw_id)
        edition = get_snapshot(db, edition_id)
        if edition is None:
            raise NotFound(f'未知正式号：{edition_id}')
        controls = field('edition_id', '', edition.id, hidden=True)
        controls += select('replica_id', '实物编号', ((key, f'{key} · {back}')
                           for key, back in sorted(edition.replicas.items())))
        title = f'按正式版 {edition.id} 交出实物'
    else:
        edition_id = None
        controls = field('edition_id', '正式发行号') + field('replica_id', '实物编号')
        title = '备件交接'
    body = form('/handoffs', controls, '确认交出')
    body += form('/handoffs', field('id', '交接号'), '按号查单', method='get')
    return View(title, {'edition_id': edition_id}, body)


def submit_handoff(db, fields):
    ticket = open_handoff(db, fields.get('edition_id'), fields.get('replica_id'))
    return render_receipt(get_receipt(db, ticket.id), status=201)


def show_receipt(db, handoff_id):
    receipt = get_receipt(db, handoff_id)
    group = handoff_group_view(db, handoff_id)
    return render_receipt(receipt, group=group)


def _group_block(group):
    possible = ', '.join(group['possible_base_ids']) or '无'
    determined = group['base_id'] if group['base_id'] is not None else '未能确认'
    rehandoff = '可以按原入口再交' if group['can_rehandoff'] else '组内限制中，暂不能再交'
    group_link = link(f"/mount-groups/{group['group_id']}", '进入原组')
    body = f'<h2>失标组 {group["group_id"]}</h2>'
    body += (f'<p>可能原座：{esc(possible)} · 认定原座：{esc(str(determined))} · '
             f'再交资格：{esc(rehandoff)} · {group_link}</p>')
    body += seats_table_html(group['seats'])
    return body


def render_receipt(receipt, status=200, group=None):
    ticket = receipt.ticket
    labels = {'pending': '未装', 'mounted': '在展', 'removed': '已撤'}
    body = f'<p>实物 {esc(ticket.replica_id)} · 背标 {esc(ticket.back)} · {labels[receipt.state]}</p>'
    body += link(f'/editions/{ticket.edition_id}', f'原正式版 {ticket.edition_id}')
    data = asdict(receipt)
    if group is not None:
        data.update(group)
        body += _group_block(group)
    elif receipt.installation:
        installation = receipt.installation
        body += table(('实装号', '底座', '实际槽标', '垫片'),
                      [(installation.id, installation.base_id, installation.slot, installation.pad_id)])
        if receipt.removal:
            body += table(('撤装号', '撤装原因'), [(receipt.removal.id, receipt.removal.reason)])
        else:
            body += link('/removals', '办理撤装', installation_id=installation.id)
    else:
        body += f'<p>{link("/mounts", "前往展台", handoff_id=ticket.id)}</p>'
    return View(f'交接 {ticket.id}', data, body, status)
