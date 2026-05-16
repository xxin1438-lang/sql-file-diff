#!/usr/bin/env python3
"""
DB SQL Exporter
在目标服务器上运行，将表结构 / 表数据导出到 .db-diff/{mysql,doris}/{prod,local}/{schema,data}/
供 sql-file-diff 工具对比生成上线 SQL，解决上线时遗漏 SQL 的问题。

用法:
  ./export_db_sql.py prod    # 在生产服务器上运行
  ./export_db_sql.py local   # 在测试服务器上运行

  首次运行后连接参数自动保存至 .db-diff-export.yaml，后续无需重复录入。

依赖: pip install pymysql pyyaml
"""

import sys, re, getpass, yaml
from pathlib import Path
from datetime import datetime
from typing import Any, Dict, List

try:
    import pymysql
except ImportError:
    print("❌ 缺少依赖: pip install pymysql pyyaml")
    sys.exit(1)

# ─── 配置 ──────────────────────────────────────────────────────────────────

CONF_FILE  = Path('.db-diff-export.yaml')
BATCH_SIZE = 500    # 每条 INSERT 包含的最大行数
LARGE_ROWS = 5000   # 超过此行数时提示确认

SKIP_DBS = {
    'information_schema', 'performance_schema', 'mysql', 'sys',
    '_statistics_', 'doris_audit_db__',
}

# ─── 终端交互 ──────────────────────────────────────────────────────────────

def choose(title: str, options: List[str], multi: bool = False) -> Any:
    print(f"\n{title}")
    for i, opt in enumerate(options, 1):
        print(f"  [{i}] {opt}")
    while True:
        raw = input("请输入序号: ").strip()
        if multi:
            try:
                idxs = [int(x.strip()) - 1 for x in raw.split(',')]
                if all(0 <= i < len(options) for i in idxs):
                    return [options[i] for i in idxs]
            except ValueError:
                pass
            print("  格式：1 或 1,3,5")
        else:
            try:
                idx = int(raw) - 1
                if 0 <= idx < len(options):
                    return options[idx]
            except ValueError:
                pass
            print("  请输入有效序号")

def yn(msg: str, default: bool = False) -> bool:
    hint = "[Y/n]" if default else "[y/N]"
    ans = input(f"{msg} {hint}: ").strip().lower()
    return (ans in ('y', 'yes')) if ans else default

# ─── 配置文件 ──────────────────────────────────────────────────────────────

def load_conf() -> dict:
    if CONF_FILE.exists():
        return yaml.safe_load(CONF_FILE.read_text(encoding='utf-8')) or {}
    return {}

def save_conf(conf: dict):
    CONF_FILE.write_text(
        yaml.dump(conf, allow_unicode=True, default_flow_style=False),
        encoding='utf-8',
    )
    # 自动加入 .gitignore（含密码，不应提交）
    gi = Path('.gitignore')
    entry = '.db-diff-export.yaml\n'
    if gi.exists():
        if '.db-diff-export.yaml' not in gi.read_text():
            with gi.open('a') as f:
                f.write(entry)
    else:
        gi.write_text(entry)
    print(f"  ✅ 配置已保存 → {CONF_FILE}")

# ─── 连接参数 ──────────────────────────────────────────────────────────────

def get_params(conf: dict, db_type: str) -> dict:
    saved = conf.get(db_type)

    # 旧格式检测：值是 dict 但没有 host 字段（如 {prod: {...}, local: {...}}）
    if saved and (not isinstance(saved, dict) or 'host' not in saved):
        print(f"  ⚠️  检测到旧格式配置，已忽略，请重新录入")
        saved = None

    if saved:
        print(f"\n已保存的 {db_type} 配置:")
        print(f"  host={saved['host']}  port={saved['port']}  user={saved['user']}"
              f"  password={'***' if saved.get('password') else '（未保存）'}")
        if yn("使用此配置？", default=True):
            p = dict(saved)
            if not p.get('password'):
                p['password'] = getpass.getpass("请输入密码: ")
            return p

    default_port = '3306' if db_type == 'mysql' else '9030'

    print(f"\n请输入 {db_type.upper()} 连接参数:")
    host = input(f"  Host: ").strip()
    port = input(f"  Port [{default_port}]: ").strip() or default_port
    user = input(f"  User [root]: ").strip() or 'root'
    pwd  = getpass.getpass("  Password: ")

    params = {'host': host, 'port': int(port), 'user': user, 'password': pwd}

    # 测试连接
    print("  测试连接...", end=' ', flush=True)
    try:
        _make_conn(params).close()
        print("✅")
    except Exception as e:
        print(f"❌\n  {e}")
        sys.exit(1)

    # 保存配置
    if yn("保存连接参数？", default=True):
        save_pwd = yn("  一并保存密码（明文存储）？", default=False)
        to_save = {'host': host, 'port': int(port), 'user': user,
                   'password': pwd if save_pwd else ''}
        conf[db_type] = to_save
        save_conf(conf)

    return params

def _make_conn(params: dict) -> 'pymysql.Connection':
    return pymysql.connect(
        host=str(params['host']),
        port=int(params['port']),
        user=str(params['user']),
        password=str(params.get('password', '')),
        charset='utf8mb4',
        connect_timeout=10,
    )

# ─── DB 查询 ──────────────────────────────────────────────────────────────

def list_databases(conn) -> List[str]:
    with conn.cursor() as c:
        c.execute("SHOW DATABASES")
        return [r[0] for r in c.fetchall() if r[0] not in SKIP_DBS]

def list_tables(conn, db: str) -> List[str]:
    with conn.cursor() as c:
        c.execute(f"SHOW TABLES FROM `{db}`")
        return [r[0] for r in c.fetchall()]

def get_create_table(conn, db: str, table: str) -> str:
    with conn.cursor() as c:
        c.execute(f"SHOW CREATE TABLE `{db}`.`{table}`")
        row = c.fetchone()
        return row[1] if row else ''

def get_columns(conn, db: str, table: str) -> List[str]:
    with conn.cursor() as c:
        c.execute(
            "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
            "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s ORDER BY ORDINAL_POSITION",
            (db, table),
        )
        return [r[0] for r in c.fetchall()]

def count_rows(conn, db: str, table: str) -> int:
    with conn.cursor() as c:
        c.execute(f"SELECT COUNT(*) FROM `{db}`.`{table}`")
        return c.fetchone()[0]

# ─── 导出 ─────────────────────────────────────────────────────────────────

def export_schema(conn, db: str, tables: List[str], out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    parts = [
        f"-- Source  : {db}\n"
        f"-- Exported: {now}\n"
        f"-- Tables  : {', '.join(tables)}\n",
    ]
    for tbl in tables:
        print(f"  schema → {tbl}", end=' ', flush=True)
        ddl = get_create_table(conn, db, tbl)
        if not ddl:
            print("⚠️ 跳过")
            continue
        ddl = re.sub(r'\s+AUTO_INCREMENT=\d+', '', ddl)
        parts.append(f"\n-- ──── {tbl} ────\n{ddl};\n")
        print("✅")

    out_file = out_dir / f"{db}_schema.sql"
    out_file.write_text('\n'.join(parts), encoding='utf-8')
    print(f"  文件 → {out_file}")

def _fmt(v) -> str:
    if v is None:
        return 'NULL'
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, bytes):
        return f"0x{v.hex()}"
    s = str(v).replace('\\', '\\\\').replace("'", "\\'")\
               .replace('\n', '\\n').replace('\r', '\\r')
    return f"'{s}'"

def export_data(conn, db: str, table: str, out_dir: Path, limit: int = 0):
    out_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    columns = get_columns(conn, db, table)
    cols_str = ', '.join(f'`{c}`' for c in columns)

    with conn.cursor() as c:
        sql = f"SELECT * FROM `{db}`.`{table}`"
        if limit:
            sql += f" LIMIT {limit}"
        c.execute(sql)
        rows = c.fetchall()

    if not rows:
        print(f"  data  → {table}  （0 行，跳过）")
        return

    lines = [
        f"-- Source  : {db}.{table}\n"
        f"-- Exported: {now}\n"
        f"-- Rows    : {len(rows)}\n",
    ]
    for i in range(0, len(rows), BATCH_SIZE):
        batch = rows[i:i + BATCH_SIZE]
        val_parts = ['(' + ', '.join(_fmt(v) for v in row) + ')' for row in batch]
        lines.append(f"INSERT INTO `{table}` ({cols_str}) VALUES\n"
                     + ',\n'.join(val_parts) + ';\n')

    out_file = out_dir / f"{table}_data.sql"
    out_file.write_text('\n'.join(lines), encoding='utf-8')
    print(f"  data  → {table}  {len(rows)} 行  → {out_file}")

# ─── 主流程 ───────────────────────────────────────────────────────────────

def main():
    conf = load_conf()

    # 环境：命令行参数 > 已保存配置 > 报错退出
    if len(sys.argv) > 1 and sys.argv[1] in ('prod', 'local'):
        env = sys.argv[1]
        conf['env'] = env
        save_conf(conf)
    elif conf.get('env') in ('prod', 'local'):
        env = conf['env']
    else:
        print("用法: ./export_db_sql.py prod   （在生产服务器上运行）")
        print("      ./export_db_sql.py local  （在测试服务器上运行）")
        sys.exit(1)

    print(f"环境: {env}")

    # 1. 数据库类型
    db_type = choose("请选择数据库类型:", ['MySQL', 'Doris']).lower()

    # 2. 获取连接参数（读取已保存或交互式录入）
    params = get_params(conf, db_type)

    # 3. 建立连接
    print(f"\n连接 {db_type.upper()} ...", end=' ', flush=True)
    try:
        conn = _make_conn(params)
        print("✅")
    except Exception as e:
        print(f"❌\n{e}")
        sys.exit(1)

    # 4. 选择数据库
    databases = list_databases(conn)
    if not databases:
        print("❌ 未发现可用数据库")
        sys.exit(1)
    db = choose("请选择数据库:", databases)

    # 5. 选择表范围
    tables = list_tables(conn, db)
    print(f"\n  {db} 共 {len(tables)} 张表")
    scope = choose("请选择表范围:", ['[A] 全部表', '[B] 手动指定'])
    all_tables = '[A]' in scope

    if all_tables:
        selected = tables
    else:
        selected = choose(
            "请选择表（多个用逗号分隔序号，如 1,3,5）:",
            tables,
            multi=True,
        )

    # 6. 导出类型
    if all_tables:
        export_type = 'schema'
        print("  💡 选择全部表时仅支持导出表结构（schema）")
    else:
        et_label = choose(
            "请选择导出类型:",
            ['schema（仅表结构）', 'data（仅表数据）', 'both（表结构 + 数据）'],
        )
        if '仅表结构' in et_label:
            export_type = 'schema'
        elif '仅表数据' in et_label:
            export_type = 'data'
        else:
            export_type = 'both'

    # 7. 执行导出，路径：.db-diff/{db_type}/{env}/{schema|data}/
    base = Path('.db-diff') / db_type / env
    print()

    if export_type in ('schema', 'both'):
        export_schema(conn, db, selected, base / 'schema')

    if export_type in ('data', 'both'):
        for tbl in selected:
            cnt = count_rows(conn, db, tbl)
            limit = 0
            if cnt > LARGE_ROWS:
                print(f"  ⚠️  {tbl} 共 {cnt} 行")
                raw = input("     LIMIT 行数（直接回车 = 全部）: ").strip()
                limit = int(raw) if raw.isdigit() else 0
            export_data(conn, db, tbl, base / 'data', limit=limit)

    conn.close()
    print(f"\n🎉 完成！文件保存在 {base.resolve()}/")

if __name__ == '__main__':
    main()


