"""失标组的成组实装、按原座撤装、补报实读与归属推导。

外部契约见 UNMARKED-MOUNTS.md。本模块只负责业务与存储，HTML 在
``mountgroup.pages``，HTTP 路由在 ``dispatch.site``。
"""
from catalog.bases import get_base
from catalog.common import Conflict, NotFound, identifier, record_id, transaction
from catalog.pads import get_pad
from catalog.replicas import get_replica
from dispatch.tickets import close_handoff_if_open, get_handoff
from edition.snapshots import get_snapshot
from mount.install import find_installation_for_handoff
from mount.occupancy import claim_base, get_occupancy, release_base
from mount.remove import find_removal_for_installation
from mountgroup.links import find_group_id_for_handoff
from mountgroup.matching import compatible_permutations, derive_possibilities


class GroupConflict(Conflict):
    pass


def init_group_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS mount_groups (
        id INTEGER PRIMARY KEY,
        exhibition TEXT NOT NULL REFERENCES exhibitions(id))''')
    db.execute('''CREATE TABLE IF NOT EXISTS mount_group_handoffs (
        group_id INTEGER NOT NULL REFERENCES mount_groups(id),
        position INTEGER NOT NULL,
        handoff_id INTEGER NOT NULL UNIQUE REFERENCES handoffs(id),
        PRIMARY KEY (group_id, position))''')
    db.execute('''CREATE TABLE IF NOT EXISTS mount_group_seats (
        group_id INTEGER NOT NULL REFERENCES mount_groups(id),
        position INTEGER NOT NULL,
        base_id TEXT NOT NULL REFERENCES bases(id),
        slot TEXT NOT NULL,
        pad_id TEXT NOT NULL REFERENCES pads(id),
        installation_id INTEGER NOT NULL UNIQUE REFERENCES installations(id),
        observed_handoff_id INTEGER REFERENCES handoffs(id),
        PRIMARY KEY (group_id, position),
        UNIQUE (group_id, base_id))''')
    db.execute('''CREATE TABLE IF NOT EXISTS mount_group_candidates (
        group_id INTEGER NOT NULL REFERENCES mount_groups(id),
        position INTEGER NOT NULL,
        ordinal INTEGER NOT NULL,
        handoff_id INTEGER NOT NULL REFERENCES handoffs(id),
        PRIMARY KEY (group_id, position, ordinal),
        UNIQUE (group_id, position, handoff_id))''')
    db.execute('CREATE INDEX IF NOT EXISTS mount_groups_by_exhibition ON mount_groups(exhibition, id)')


# ---------------------------------------------------------------------------
# 请求解析（只做格式校验，失败为 422）
# ---------------------------------------------------------------------------

def _is_form(fields):
    return isinstance(fields.get('handoff_ids'), str)


def _parse_id_list_text(raw):
    if not isinstance(raw, str):
        raise ValueError('handoff_ids 须为逗号分隔的交接号')
    tokens = [part.strip() for part in raw.split(',')]
    if not tokens or any(not token for token in tokens):
        raise ValueError('handoff_ids 须为两至六个逗号分隔的正整数交接号')
    return [record_id(token) for token in tokens]


def _parse_candidate_text(raw):
    tokens = [part.strip() for part in str(raw).split('|')]
    if not tokens or any(not token for token in tokens):
        raise ValueError('每座须给出非空、无重复的候选交接号')
    candidates = [record_id(token) for token in tokens]
    if len(candidates) != len(set(candidates)):
        raise ValueError('同一座的候选交接号不得重复')
    return candidates


def _parse_form_seats(raw):
    if not isinstance(raw, str):
        raise ValueError('seats 须每座一行：底座,垫片,候选号|候选号')
    seats = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        columns = [column.strip() for column in line.split(',')]
        if len(columns) != 3 or any(not column for column in columns):
            raise ValueError('每座写成 底座,垫片,候选号|候选号')
        base_id, pad_id, candidate_text = columns
        seats.append({
            'base_id': identifier(base_id, '底座编号'),
            'pad_id': identifier(pad_id, '垫片编号'),
            'candidates': _parse_candidate_text(candidate_text),
        })
    return seats


def _parse_json_seats(raw):
    if not isinstance(raw, list):
        raise ValueError('seats 须为与 handoff_ids 等长的数组')
    seats = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError('每个座位须为含 base_id、pad_id、candidates 的对象')
        candidates_raw = item.get('candidates')
        if not isinstance(candidates_raw, list) or not candidates_raw:
            raise ValueError('每座须给出非空 candidates 数组')
        candidates = [record_id(value) for value in candidates_raw]
        if len(candidates) != len(set(candidates)):
            raise ValueError('同一座的候选交接号不得重复')
        seats.append({
            'base_id': identifier(item.get('base_id'), '底座编号'),
            'pad_id': identifier(item.get('pad_id'), '垫片编号'),
            'candidates': candidates,
        })
    return seats


def parse_group_request(fields):
    if not isinstance(fields, dict):
        raise ValueError('请求字段须构成一个对象')
    if _is_form(fields):
        handoff_ids = _parse_id_list_text(fields.get('handoff_ids', ''))
        seats = _parse_form_seats(fields.get('seats'))
    else:
        raw_ids = fields.get('handoff_ids')
        if not isinstance(raw_ids, list):
            raise ValueError('handoff_ids 须为两至六个正整数交接号数组')
        handoff_ids = [record_id(value) for value in raw_ids]
        seats = _parse_json_seats(fields.get('seats'))
    if not 2 <= len(handoff_ids) <= 6:
        raise ValueError('失标组须含两至六张不同的原交接单')
    if len(handoff_ids) != len(set(handoff_ids)):
        raise ValueError('handoff_ids 不得重号')
    if len(seats) != len(handoff_ids):
        raise ValueError('seats 数量须与 handoff_ids 相等')
    base_ids = [seat['base_id'] for seat in seats]
    if len(base_ids) != len(set(base_ids)):
        raise ValueError('同一失标组内底座不得重号')
    listed = set(handoff_ids)
    for seat in seats:
        if any(candidate not in listed for candidate in seat['candidates']):
            raise ValueError('候选交接号必须出自本组 handoff_ids')
    return handoff_ids, seats


# ---------------------------------------------------------------------------
# 垫片资格（沿用普通实装的原发行规则）
# ---------------------------------------------------------------------------

def pad_options_for(db, ticket, slot):
    snapshot = get_snapshot(db, ticket.edition_id)
    if snapshot is None:
        return []
    options = []
    for pad_id in snapshot.allowed_pads(ticket.back, slot):
        pad = get_pad(db, pad_id)
        if pad is not None and pad.active:
            options.append(pad.id)
    return options


# ---------------------------------------------------------------------------
# 组详情读模型（同时用于 JSON、HTML、班末冻结与原单扩展）
# ---------------------------------------------------------------------------

def _load_group_row(db, group_id):
    return db.execute('SELECT id, exhibition FROM mount_groups WHERE id = ?', (group_id,)).fetchone()


def get_group_or_404(db, group_id):
    row = _load_group_row(db, group_id)
    if row is None:
        raise NotFound(f'未知失标组：{group_id}')
    return row


def build_group_detail(db, group_id):
    group_id = record_id(group_id)
    with transaction(db, write=False):
        row = _load_group_row(db, group_id)
        if row is None:
            raise NotFound(f'未知失标组：{group_id}')
        group_id, exhibition = row
        handoff_ids = [value for (value,) in db.execute(
            'SELECT handoff_id FROM mount_group_handoffs WHERE group_id = ? ORDER BY position',
            (group_id,))]
        seat_rows = db.execute('''SELECT position, base_id, slot, pad_id, installation_id,
                                         observed_handoff_id
                                  FROM mount_group_seats WHERE group_id = ? ORDER BY position''',
                               (group_id,)).fetchall()
        base_ids = []
        candidate_lists = []
        observations = {}
        raw_seats = []
        for position, base_id, slot, pad_id, installation_id, observed in seat_rows:
            candidates = [value for (value,) in db.execute(
                'SELECT handoff_id FROM mount_group_candidates WHERE group_id = ? AND position = ? '
                'ORDER BY ordinal', (group_id, position))]
            removal = find_removal_for_installation(db, installation_id)
            base_ids.append(base_id)
            candidate_lists.append(candidates)
            if observed is not None:
                observations[position] = observed
            raw_seats.append({
                'position': position,
                'base_id': base_id,
                'slot': slot,
                'pad_id': pad_id,
                'candidates': candidates,
                'observed_handoff_id': observed,
                'installation_id': installation_id,
                'removal': {'reason': removal.reason} if removal is not None else None,
            })

        permutations_ = compatible_permutations(handoff_ids, candidate_lists, observations)
        seat_possible, possible_bases = derive_possibilities(handoff_ids, base_ids, permutations_)
        removed_bases = {seat['base_id']: seat['removal'] is not None for seat in raw_seats}

        seats = []
        for index, seat in enumerate(raw_seats):
            possible = seat_possible[index]
            seats.append({
                'base_id': seat['base_id'],
                'slot': seat['slot'],
                'pad_id': seat['pad_id'],
                'candidates': list(seat['candidates']),
                'observed_handoff_id': seat['observed_handoff_id'],
                'possible_handoff_ids': possible,
                'handoff_id': possible[0] if len(possible) == 1 else None,
                'removal': seat['removal'],
            })

        handoffs = []
        for handoff_id in handoff_ids:
            ticket = get_handoff(db, handoff_id)
            bases = possible_bases.get(handoff_id, [])
            can_rehandoff = bool(bases) and all(removed_bases[base_id] for base_id in bases)
            handoffs.append({
                'handoff_id': handoff_id,
                'replica_id': ticket.replica_id,
                'edition_id': ticket.edition_id,
                'possible_base_ids': bases,
                'base_id': bases[0] if len(bases) == 1 else None,
                'can_rehandoff': can_rehandoff,
            })

        return {'id': group_id, 'exhibition': exhibition, 'seats': seats, 'handoffs': handoffs}


def sync_rehandoff_permissions(db, detail):
    """所有可能原座均已撤下的旧单立即结束在途状态，释放备件开单。"""
    for item in detail['handoffs']:
        if item['can_rehandoff']:
            close_handoff_if_open(db, item['handoff_id'])


def list_group_details_for_exhibition(db, exhibition):
    ids = [value for (value,) in db.execute(
        'SELECT id FROM mount_groups WHERE exhibition = ? ORDER BY id', (exhibition,))]
    return [build_group_detail(db, group_id) for group_id in ids]


def handoff_group_view(db, handoff_id):
    group_id = find_group_id_for_handoff(db, handoff_id)
    if group_id is None:
        return None
    detail = build_group_detail(db, group_id)
    item = next(row for row in detail['handoffs'] if row['handoff_id'] == handoff_id)
    return {
        'group_id': group_id,
        'possible_base_ids': item['possible_base_ids'],
        'base_id': item['base_id'],
        'can_rehandoff': item['can_rehandoff'],
        'seats': detail['seats'],
    }


# ---------------------------------------------------------------------------
# 成组实装
# ---------------------------------------------------------------------------

def create_mount_group(db, fields):
    handoff_ids, seats = parse_group_request(fields)
    with transaction(db):
        tickets = []
        for handoff_id in handoff_ids:
            ticket = get_handoff(db, handoff_id)
            if ticket is None:
                raise NotFound(f'有效格式但找不到原交接：{handoff_id}')
            tickets.append(ticket)

        exhibitions = {ticket.exhibition for ticket in tickets}
        if len(exhibitions) != 1:
            raise GroupConflict('成组交接必须同属一个展次')

        tickets_by_id = {ticket.id: ticket for ticket in tickets}
        for ticket in tickets:
            if find_group_id_for_handoff(db, ticket.id) is not None:
                raise GroupConflict(f'交接已编入失标组：{ticket.id}')
            if ticket.ended or find_installation_for_handoff(db, ticket.id) is not None:
                raise GroupConflict(f'交接已实装，不能作为未装原单成组：{ticket.id}')

        resolved_seats = []
        for seat in seats:
            base = get_base(db, seat['base_id'])
            if base is None:
                raise NotFound(f'有效格式但找不到底座：{seat["base_id"]}')
            if not base.active:
                raise GroupConflict(f'底座已停用：{base.id}')
            pad = get_pad(db, seat['pad_id'])
            if pad is None:
                raise NotFound(f'有效格式但找不到垫片：{seat["pad_id"]}')
            if not pad.active:
                raise GroupConflict(f'垫片已停用：{pad.id}')
            if get_occupancy(db, base.id) is not None:
                raise GroupConflict(f'底座已被占用：{base.id}')
            resolved_seats.append((seat, base, pad))

        for ticket in tickets:
            replica = get_replica(db, ticket.replica_id)
            if replica is None or not replica.active:
                raise GroupConflict(f'复制件当前不可用：{ticket.replica_id}')

        candidate_lists = [seat['candidates'] for seat in seats]
        permutations_ = compatible_permutations(handoff_ids, candidate_lists)
        if not permutations_:
            raise GroupConflict('到货证据给不出任何整组一一对应')

        # 垫片资格不能用于排除候选：先按原发行规则计算每件在每座的资格矩阵，
        # 再要求每一种证据相容对应里的所有实用片都合格。
        qualifies = {}
        for handoff_id in handoff_ids:
            ticket = tickets_by_id[handoff_id]
            for index, (_, base, pad) in enumerate(resolved_seats):
                options = pad_options_for(db, ticket, base.slot)
                qualifies[(handoff_id, index)] = pad.id in options
        for perm in permutations_:
            assignment = {resolved_seats[index][1].id: handoff_id
                          for index, handoff_id in enumerate(perm)}
            for index, handoff_id in enumerate(perm):
                if not qualifies[(handoff_id, index)]:
                    base = resolved_seats[index][1]
                    pad = resolved_seats[index][2]
                    raise GroupConflict(
                        f'相容对应 {assignment} 下，底座 {base.id} 的实用垫片 {pad.id} '
                        '不合原发行规则，整组配装不合格')

        exhibition = next(iter(exhibitions))
        group_id = db.execute(
            'INSERT INTO mount_groups(exhibition) VALUES (?)', (exhibition,)).lastrowid
        for position, handoff_id in enumerate(handoff_ids):
            db.execute('INSERT INTO mount_group_handoffs(group_id, position, handoff_id) '
                       'VALUES (?, ?, ?)', (group_id, position, handoff_id))

        for position, (seat, base, pad) in enumerate(resolved_seats):
            installation_id = db.execute(
                'INSERT INTO installations(handoff_id, base_id, slot, pad_id) '
                'VALUES (NULL, ?, ?, ?)', (base.id, base.slot, pad.id)).lastrowid
            db.execute('''INSERT INTO mount_group_seats
                          (group_id, position, base_id, slot, pad_id, installation_id)
                          VALUES (?, ?, ?, ?, ?, ?)''',
                       (group_id, position, base.id, base.slot, pad.id, installation_id))
            # 占位与实装在同一事务生效；冲突时整组回滚。
            claim_base(db, base.id, installation_id)
            for ordinal, handoff_id in enumerate(seat['candidates']):
                db.execute('''INSERT INTO mount_group_candidates
                              (group_id, position, ordinal, handoff_id)
                              VALUES (?, ?, ?, ?)''',
                           (group_id, position, ordinal, handoff_id))

        detail = build_group_detail(db, group_id)
        sync_rehandoff_permissions(db, detail)
        return detail


# ---------------------------------------------------------------------------
# 按原底座撤装
# ---------------------------------------------------------------------------

def remove_group_seat(db, group_id, base_id, reason):
    group_id = record_id(group_id)
    identifier(base_id, '底座编号')
    with transaction(db):
        get_group_or_404(db, group_id)
        seat = db.execute(
            'SELECT position, installation_id FROM mount_group_seats '
            'WHERE group_id = ? AND base_id = ?', (group_id, base_id)).fetchone()
        if seat is None:
            raise NotFound(f'组内未知原座：{base_id}')
        position, installation_id = seat
        already_removed = find_removal_for_installation(db, installation_id) is not None
        if already_removed or get_occupancy(db, base_id) != installation_id:
            raise GroupConflict(f'该原座已撤装或不在展，不能重复撤装：{base_id}')
        # 与普通撤装一致：状态冲突先于原因格式判定。
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 1000:
            raise ValueError('填写至多 1000 字的撤装原因')
        reason = reason.strip()
        db.execute('INSERT INTO removals(installation_id, reason) VALUES (?, ?)',
                   (installation_id, reason))
        release_base(db, base_id, installation_id)
        detail = build_group_detail(db, group_id)
        sync_rehandoff_permissions(db, detail)
        return detail


# ---------------------------------------------------------------------------
# 补报原座实读
# ---------------------------------------------------------------------------

def report_seat_evidence(db, group_id, base_id, handoff_id):
    group_id = record_id(group_id)
    identifier(base_id, '底座编号')
    handoff_id = record_id(handoff_id)
    with transaction(db):
        get_group_or_404(db, group_id)
        seat = db.execute(
            'SELECT position, observed_handoff_id FROM mount_group_seats '
            'WHERE group_id = ? AND base_id = ?', (group_id, base_id)).fetchone()
        if seat is None:
            raise NotFound(f'组内未知原座：{base_id}')
        position, previous = seat

        ticket = get_handoff(db, handoff_id)
        if ticket is None:
            raise NotFound(f'有效格式但找不到原交接：{handoff_id}')
        # 交接真实存在但不是本组原单时，它落不进任何整组对应，按矛盾补报 409，
        # 与“记录不存在 404”相区别（沿用版本存在、实物未列入版本的区分）。

        handoff_ids = [value for (value,) in db.execute(
            'SELECT handoff_id FROM mount_group_handoffs WHERE group_id = ? ORDER BY position',
            (group_id,))]
        candidate_lists = [
            [value for (value,) in db.execute(
                'SELECT handoff_id FROM mount_group_candidates '
                'WHERE group_id = ? AND position = ? ORDER BY ordinal',
                (group_id, pos))]
            for (pos,) in db.execute(
                'SELECT position FROM mount_group_seats WHERE group_id = ? ORDER BY position',
                (group_id,))
        ]
        observations = {
            pos: observed for pos, observed in db.execute(
                'SELECT position, observed_handoff_id FROM mount_group_seats '
                'WHERE group_id = ? AND observed_handoff_id IS NOT NULL', (group_id,))
        }
        observations[position] = handoff_id
        if not compatible_permutations(handoff_ids, candidate_lists, observations):
            if previous is not None and previous != handoff_id:
                raise GroupConflict(
                    f'补报 {base_id} 为交接 {handoff_id} 与已收实读 {previous} 矛盾')
            raise GroupConflict(f'补报 {base_id} 为交接 {handoff_id} 后无整组对应，证据矛盾')

        db.execute('UPDATE mount_group_seats SET observed_handoff_id = ? '
                   'WHERE group_id = ? AND position = ?',
                   (handoff_id, group_id, position))
        detail = build_group_detail(db, group_id)
        sync_rehandoff_permissions(db, detail)
        return detail
