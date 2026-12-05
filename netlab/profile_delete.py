"""Preview, confirm and durably clean up exclusively owned profile data."""
from contextlib import closing
import re
import shutil

from storage import interrupted_cutoff

from backup import create_backup, fingerprint, report_path, validate_database
from history import display_bytes


def deletion_plan(store, conn, profile_id):
    profile = conn.execute("SELECT current_revision FROM profiles WHERE id=?", (profile_id,)).fetchone()
    if not profile:
        raise ValueError("档案已经移除。")
    rows = conn.execute(
        "SELECT r.id, r.report, r.status, r.start_utc FROM runs r "
        "JOIN config_versions c ON c.id=r.revision WHERE c.profile_id=?", (profile_id,))
    runs = []
    files = {}
    for run in rows:
        runs.append(tuple(run))
        name = run["report"]
        if name and re.fullmatch(r"[0-9a-f]{32}", run["id"]) and re.fullmatch(
                rf"reports/quick/\d{{4}}-\d{{2}}-\d{{2}}/\d{{6}}-line[0-9a-f]{{8}}-{run['id']}\.html", name):
            path = report_path(store.root, name)
            shared = conn.execute("SELECT 1 FROM runs WHERE report=? COLLATE NOCASE AND id<>?",
                                  (name, run["id"])).fetchone()
            if not shared and path.is_file() and not path.is_symlink() and path.resolve() == path:
                files[name] = fingerprint(path)
    return profile[0], sorted(runs), files


def remove_profile(store, profile_id, expected, *, permanent=False):
    with closing(store.connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        revision = conn.execute("SELECT current_revision FROM profiles WHERE id=?", (profile_id,)).fetchone()
        if not revision or revision[0] != expected[0]:
            raise ValueError("档案已变化，请重新预览。")
        if permanent:
            if expected != deletion_plan(store, conn, profile_id):
                raise ValueError("档案历史已变化，请重新预览。")
            if any(status == "running" and started >= interrupted_cutoff()
                   for _, _, status, started in expected[1]):
                raise ValueError("这个档案仍在使用，结束快测后再删除。")
        conn.execute("DELETE FROM app_state WHERE (key='selected_profile' AND value=?) OR key IN (?,?)",
                     (profile_id, "favorite:" + profile_id, "common_ingress:" + profile_id))
        conn.execute("DELETE FROM profiles WHERE id=?", (profile_id,))
        if permanent:
            for run_id, *_ in expected[1]:
                conn.execute("DELETE FROM app_state WHERE key=?", ("exclude:" + run_id,))
                conn.execute("DELETE FROM samples WHERE run_id=?", (run_id,))
                conn.execute("DELETE FROM runs WHERE id=?", (run_id,))
            unused = ("SELECT id FROM config_versions c WHERE profile_id=? "
                      "AND NOT EXISTS (SELECT 1 FROM profiles p WHERE p.current_revision=c.id) "
                      "AND NOT EXISTS (SELECT 1 FROM runs r WHERE r.revision=c.id)")
            conn.execute("DELETE FROM revision_index WHERE revision IN (" + unused + ")", (profile_id,))
            conn.execute("DELETE FROM config_versions WHERE id IN (" + unused + ")", (profile_id,))
            conn.executemany("INSERT OR IGNORE INTO app_state VALUES (?, ?)",
                             (("remove_report:" + name, evidence["sha256"]) for name, evidence in expected[2].items()))
        validate_database(conn)
    return clean_reports(store)


def clean_reports(store):
    remaining = 0
    with closing(store.connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        pending = conn.execute("SELECT key, value FROM app_state WHERE key LIKE 'remove_report:%'").fetchall()
        for key, digest in pending:
            name = key.removeprefix("remove_report:")
            try:
                path = report_path(store.root, name)
                shared = conn.execute("SELECT 1 FROM runs WHERE report=? COLLATE NOCASE", (name,)).fetchone()
                if (not shared and path.exists() and not path.is_symlink()
                        and path.resolve() == path and fingerprint(path)["sha256"] == digest):
                    path.unlink()
            except (OSError, ValueError):
                remaining += 1
                continue
            conn.execute("DELETE FROM app_state WHERE key=?", (key,))
    return remaining


def compact_database(store, *, details=False):
    with closing(store.connect()) as conn:
        conn.execute("PRAGMA busy_timeout = 1000")
        before = store.db.stat().st_size
        if shutil.disk_usage(store.db.parent).free < 2 * before:
            raise ValueError("剩余空间不足，未整理数据库。")
        validate_database(conn)
        conn.execute("VACUUM")
        validate_database(conn)
    after = store.db.stat().st_size
    released = max(0, before - after)
    return {"before_bytes": before, "after_bytes": after, "bytes": released} if details else released


def delete_screen(store, ui, profile):
    with closing(store.connect()) as conn:
        plan = deletion_plan(store, conn, profile["id"])
    name = profile["settings"]["name"]
    ui.screen("删除档案")
    ui.field("档案", name)
    ui.field("关联运行", len(plan[1]))
    ui.field("关联报告", sum(bool(row[1]) for row in plan[1]))
    ui.field("可确认独占的报告", len(plan[2]))
    ui.field("预计释放报告空间", display_bytes(sum(file["size"] for file in plan[2].values())))
    ui.write("删除历史会更新后续基线。SQLite 可复用已释放页，可另选空间整理。", indent=2)
    choice = ui.menu({"1": "仅移除档案入口", "2": "删除专属历史和可确认的报告", "0": "取消"})
    if choice == "0":
        return "已取消。"
    ui.screen("再次确认删除")
    ui.field("档案", name)
    ui.field("操作范围", "专属历史和报告" if choice == "2" else "仅档案入口，历史继续可读")
    if choice == "2":
        ui.write("私人备份含完整历史，可在独立目录恢复。", indent=2)
    options = {"1": "确认移除", "0": "取消"}
    if choice == "2":
        options = {"b": "备份后永久删除", "2": "确认永久删除", "0": "取消"}
    confirmation = ui.menu(options)
    if confirmation == "0":
        return "已取消。"
    archive = create_backup(store.root, store.db) if confirmation == "b" else None
    remaining = remove_profile(store, profile["id"], plan, permanent=choice == "2")
    note = "已删除专属历史。" if choice == "2" else "档案入口已移除，历史仍可查看。"
    if archive:
        note += f" 私人备份 {archive.name}"
    if remaining:
        note += " 有报告待清理，可在工具与设置中重试。"
    return note
