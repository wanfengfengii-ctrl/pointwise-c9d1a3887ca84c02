"""失标组与原交接之间的低层关联查询。

本模块不依赖站点内其他业务模块，避免实装模块反向依赖失标组服务时产生循环导入。
表由 ``mountgroup.groups.init_group_tables`` 统一建立。
"""


def find_group_id_for_handoff(db, handoff_id):
    row = db.execute(
        'SELECT group_id FROM mount_group_handoffs WHERE handoff_id = ?',
        (handoff_id,),
    ).fetchone()
    return row[0] if row else None


def is_group_handoff(db, handoff_id):
    return find_group_id_for_handoff(db, handoff_id) is not None
