import json
from dataclasses import asdict, dataclass

from audit.reconcile import reconcile_exhibition
from catalog.common import NotFound, identifier, transaction
from mountgroup.groups import list_group_details_for_exhibition
from proof.drafts import exhibition_exists


@dataclass(frozen=True)
class CloseoutSnapshot:
    id: int
    exhibition: str
    categories: dict
    mount_groups: list | None = None


def init_closeout_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS closeouts (
        id INTEGER PRIMARY KEY, exhibition TEXT NOT NULL REFERENCES exhibitions(id),
        payload TEXT NOT NULL)''')


def create_closeout(db, exhibition):
    identifier(exhibition, '核对展次')
    with transaction(db):
        if not exhibition_exists(db, exhibition):
            raise NotFound(f'未知展次：{exhibition}')
        categories = asdict(reconcile_exhibition(db, exhibition))
        mount_groups = list_group_details_for_exhibition(db, exhibition)
        frozen_groups = mount_groups or None
        payload = {'categories': categories}
        if frozen_groups is not None:
            payload['mount_groups'] = mount_groups
        result = db.execute('INSERT INTO closeouts(exhibition, payload) VALUES (?, ?)',
                            (exhibition, json.dumps(payload, ensure_ascii=False)))
        return CloseoutSnapshot(result.lastrowid, exhibition, categories, frozen_groups)


def get_closeout_snapshot(db, closeout_id):
    row = db.execute('SELECT id, exhibition, payload FROM closeouts WHERE id = ?', (closeout_id,)).fetchone()
    if row is None:
        return None
    stored = json.loads(row[2])
    # 兼容最初版本直接存放 categories 的旧载荷。
    if isinstance(stored, dict) and 'categories' in stored:
        categories = stored['categories']
        mount_groups = stored.get('mount_groups')
    else:
        categories = stored
        mount_groups = None
    return CloseoutSnapshot(row[0], row[1], categories, mount_groups)
