"""失标组页面：成组实装表单、组详情、组内撤装与补报。"""
from catalog.common import NotFound, record_id
from dispatch.http import View, esc, field, form, link, table, textarea
from mountgroup.groups import (create_mount_group, remove_group_seat,
                               report_seat_evidence, build_group_detail)


def _read_group_id(value):
    try:
        return record_id(value)
    except ValueError as error:
        raise NotFound('找不到该失标组') from error


def _ids(values):
    return ', '.join(str(value) for value in values)


def seats_table_html(seats):
    rows = []
    for seat in seats:
        if seat['observed_handoff_id'] is None:
            observed = '未报'
        else:
            observed = str(seat['observed_handoff_id'])
        determined = seat['handoff_id'] if seat['handoff_id'] is not None else '未能确认'
        if seat['removal'] is None:
            removal = '在展'
        else:
            removal = f"已撤：{seat['removal']['reason']}"
        rows.append((
            seat['base_id'], seat['slot'], seat['pad_id'], _ids(seat['candidates']),
            observed, _ids(seat['possible_handoff_ids']), determined, removal,
        ))
    return table(('原底座', '实际槽标', '实用垫片', '原始到货候选', '补报实读',
                  '可能交接号', '认定原号', '撤装'), rows)


def handoffs_table_html(handoffs):
    rows = []
    for item in handoffs:
        determined = item['base_id'] if item['base_id'] is not None else '未能确认'
        rehandoff = '可以再交' if item['can_rehandoff'] else '组内限制中'
        rows.append((
            item['handoff_id'], item['replica_id'], item['edition_id'],
            _ids(item['possible_base_ids']), determined, rehandoff,
        ))
    return table(('原交接号', '复制件', '原发行', '可能原座', '认定原座', '再交资格'), rows)


def handoff_links_html(handoffs):
    anchors = ' '.join(link(f"/handoffs/{item['handoff_id']}", f"原交接 {item['handoff_id']}")
                       for item in handoffs)
    editions = ' '.join(link(f"/editions/{item['edition_id']}", f"原发行 {item['edition_id']}")
                        for item in handoffs)
    return f'<p>查各原交接：{anchors}</p><p>查原发行：{editions}</p>'


def group_tables_html(detail):
    body = f'<p>失标组号 {detail["id"]} · 展次 {esc(detail["exhibition"])} · '
    body += link(f'/mount-groups/{detail["id"]}', '固定组详情') + '</p>'
    body += '<h2>座席与归属</h2>' + seats_table_html(detail['seats'])
    body += '<h2>原交接与再交资格</h2>' + handoffs_table_html(detail['handoffs'])
    body += handoff_links_html(detail['handoffs'])
    return body


def _action_forms(detail):
    group_id = detail['id']
    body = '<h2>按原底座撤装</h2>'
    for seat in detail['seats']:
        base_id = seat['base_id']
        if seat['removal'] is not None:
            body += f'<p>底座 {esc(base_id)} 已撤装：{esc(seat["removal"]["reason"])}</p>'
            continue
        controls = field('base_id', '', base_id, hidden=True)
        controls += field('reason', f'{base_id} 撤装原因')
        body += form(f'/mount-groups/{group_id}/removals', controls, f'从 {base_id} 撤装并释放底座')

    body += '<h2>补报原座实读</h2>'
    for seat in detail['seats']:
        base_id = seat['base_id']
        current = seat['observed_handoff_id'] or ''
        controls = field('base_id', '', base_id, hidden=True)
        controls += field('handoff_id', f'{base_id} 实读原交接号', current)
        body += form(f'/mount-groups/{group_id}/evidence', controls, f'补报 {base_id} 实读')
    return body


def render_group_detail(detail, status=200, notice=None, with_forms=True):
    body = ''
    if notice:
        body += f'<p role="status">{esc(notice)}</p>'
    body += group_tables_html(detail)
    if with_forms:
        body += _action_forms(detail)
    return View(f'失标组 {detail["id"]}', dict(detail), body, status)


def show_group_detail(db, group_id, status=200, notice=None):
    detail = build_group_detail(db, group_id)
    return render_group_detail(detail, status, notice)


def show_mount_groups(db, fields):
    raw_id = fields.get('id')
    if raw_id:
        return show_group_detail(db, _read_group_id(raw_id))
    controls = field('handoff_ids', '原交接号（逗号分隔，两至六个）')
    controls += textarea('seats', '每座一行：底座,垫片,候选号|候选号')
    body = '<p>领取同展次的两至六张未装原交接，按到货证据成组实装。' \
           '例：座位两行填 <code>U1,X,1|2</code> 与 <code>U2,X,1|2</code>。</p>'
    body += form('/mount-groups', controls, '成组实装')
    body += form('/mount-groups', field('id', '组号'), '按组号查阅', method='get')
    groups = [row[0] for row in db.execute('SELECT id FROM mount_groups ORDER BY id')]
    if groups:
        body += '<h2>已有失标组</h2><p>' + ' '.join(
            link(f'/mount-groups/{group_id}', f'组 {group_id}') for group_id in groups) + '</p>'
    return View('失标组实装', {'groups': groups}, body)


def submit_mount_group(db, fields):
    detail = create_mount_group(db, fields)
    return render_group_detail(detail, 201, f'成组实装整组生效，组号 {detail["id"]}')


def submit_group_removal(db, group_id, fields):
    detail = remove_group_seat(db, group_id, fields.get('base_id'), fields.get('reason'))
    return render_group_detail(detail, 201, f'已从原座 {fields.get("base_id")} 撤装并当即释放底座')


def submit_group_evidence(db, group_id, fields):
    detail = report_seat_evidence(db, group_id, fields.get('base_id'), fields.get('handoff_id'))
    return render_group_detail(detail, 200, '补报已收窄本组归属与再交结论')
