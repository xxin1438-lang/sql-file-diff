---
name: sql-file-diff
description: 通过对比放在 .db-diff/ 文件夹中的生产/本地 SQL 文件，生成可直接执行的 DDL（表结构）或 DML（表数据）差异 SQL。无需配置数据库连接，只读操作。
---

# SQL File Diff

无需数据库连接。将 SQL 文件放入指定目录，运行后输出可执行的差异 SQL 文件。

## 目录结构

```
.db-diff/
├── mysql/
│   ├── prod/
│   │   ├── schema/   ← 生产 MySQL CREATE TABLE 导出（*.sql）
│   │   └── data/     ← 生产 MySQL INSERT 数据导出（*.sql）
│   └── local/
│       ├── schema/   ← 测试 MySQL CREATE TABLE 导出（*.sql）
│       └── data/     ← 测试 MySQL INSERT 数据导出（*.sql）
└── doris/
    ├── prod/
    │   └── schema/
    └── local/
        └── schema/
```

输出到：`docs/sql/deploy/YYYYMMDD_{db_type}_schema_diff.sql` 或 `docs/sql/deploy/YYYYMMDD_{db_type}_data_diff.sql`

## 如何导出 SQL 文件

**使用配套导出脚本（在服务器上运行）**

```bash
pip install pymysql pyyaml

# 指定环境（推荐），文件自动写入对应目录
python3 export_db_sql.py prod    # → .db-diff/mysql/prod/schema/
python3 export_db_sql.py local   # → .db-diff/mysql/local/schema/
```

导出后通过 scp 复制到本地项目：
```bash
scp -r user@prod-server:/path/.db-diff/mysql/prod/ .db-diff/mysql/prod/
scp -r user@test-server:/path/.db-diff/mysql/local/ .db-diff/mysql/local/
```

## 交互流程

### Step 1：选择数据库类型

展示给用户：
```
请选择数据库类型：
[1] MySQL
[2] Doris
```

记录为 `DB_TYPE`（mysql / doris）。若调用时已附带参数（如 `/sql-file-diff mysql schema`），跳过此步。

### Step 2：选择模式

展示给用户：
```
请选择对比类型：
[1] schema - 表结构差异（生成 DDL）
[2] data   - 表数据差异（生成 DML）
[3] both   - 两者都对比
```

记录为 `MODE`（schema / data / both）。

若用户在调用技能时已附带参数（如 `/sql-file-diff schema`），直接使用该参数跳过此步。

### Step 3：检查目录

根据 `DB_TYPE` 和 `MODE` 检查对应目录中是否有 .sql 文件：
- schema 模式：检查 `.db-diff/{DB_TYPE}/prod/schema/` 和 `.db-diff/{DB_TYPE}/local/schema/`
- data 模式：检查 `.db-diff/{DB_TYPE}/prod/data/` 和 `.db-diff/{DB_TYPE}/local/data/`

若目录不存在或为空，提示用户先放入 SQL 文件，然后停止。

列出找到的文件供用户确认：
```
找到以下文件：
  prod/: users.sql, orders.sql, config.sql
  local/: users.sql, orders.sql, config.sql, new_feature.sql
继续？[Y/n]
```

### Step 4：是否包含 DELETE（仅 data 模式）

若为 data 或 both 模式，询问：
```
是否在输出中包含 DELETE 语句（prod有、local无的行）？
[Y] 是（以注释形式输出，需人工解除注释）
[N] 否（默认，仅输出 UPSERT）
```

记录为 `INCLUDE_DELETE`（yes / no）。

### Step 5：生成并执行 Python 脚本

确认输出目录存在：
```bash
mkdir -p docs/sql/deploy
```

将下方「Python 脚本模板」完整写入 `/tmp/sql_file_diff.py`，然后执行：

```bash
python3 /tmp/sql_file_diff.py {MODE} {DB_TYPE} {INCLUDE_DELETE}
```

执行完成后删除临时脚本：
```bash
rm /tmp/sql_file_diff.py
```

### Step 6：汇总报告

展示脚本输出的变更统计及输出文件路径。

---

## Python 脚本模板

将以下代码完整写入 `/tmp/sql_file_diff.py`（不替换任何占位符，直接写入原始代码）：

```python
#!/usr/bin/env python3
"""SQL File Diff - READ ONLY. Compares SQL dump files, generates diff SQL."""
import sys, re, os
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Any


# ─── Data classes ───────────────────────────────────────────────────────────

class ColInfo:
    def __init__(self, name, col_type, nullable, default, extra, comment, ordinal):
        self.name = name
        self.col_type = col_type.strip()
        self.nullable = nullable
        self.default = default
        self.extra = extra or ''
        self.comment = comment or ''
        self.ordinal = ordinal

class IdxInfo:
    def __init__(self, name, is_unique, columns):
        self.name = name
        self.is_unique = is_unique
        self.columns = columns  # List[str]

class TblSchema:
    def __init__(self, name, cols, idxs, comment='', engine='InnoDB'):
        self.name = name
        self.cols = cols       # Dict[str, ColInfo]
        self.idxs = idxs       # Dict[str, IdxInfo]
        self.comment = comment
        self.engine = engine

class RowData:
    def __init__(self, table, columns, rows):
        self.table = table
        self.columns = columns  # List[str]
        self.rows = rows        # List[List[Any]]


# ─── Schema parser ───────────────────────────────────────────────────────────

def parse_schema_file(path: Path) -> Dict[str, TblSchema]:
    text = path.read_text(encoding='utf-8', errors='replace')
    text = re.sub(r'--[^\n]*', '', text)
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.DOTALL)
    tables = {}
    pattern = r'CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?(\w+)`?\s*\((.*?)\)\s*([^;]*?)\s*;'
    for m in re.finditer(pattern, text, re.IGNORECASE | re.DOTALL):
        name = m.group(1)
        body = m.group(2)
        opts = m.group(3)
        cols, idxs = _parse_body(body)
        comment = _extract_opt(r"COMMENT\s*=\s*'((?:[^'\\]|\\.)*)'", opts)
        engine  = _extract_opt(r'ENGINE\s*=\s*(\w+)', opts) or 'InnoDB'
        tables[name] = TblSchema(name, cols, idxs, comment, engine)
    return tables

def _extract_opt(pattern, text):
    m = re.search(pattern, text, re.IGNORECASE)
    return m.group(1) if m else ''

def _parse_body(body: str):
    cols, idxs = {}, {}
    ordinal = 0
    for line in _split_body(body):
        line = line.strip()
        if not line:
            continue
        if re.match(r'PRIMARY\s+KEY', line, re.IGNORECASE):
            continue  # PK reflected via AUTO_INCREMENT extra
        m = re.match(r'(UNIQUE\s+)?(?:KEY|INDEX)\s+`?(\w+)`?\s*\(([^)]+)\)', line, re.IGNORECASE)
        if m:
            is_unique = bool(m.group(1))
            idx_name = m.group(2)
            idx_cols = [c.strip().strip('`') for c in m.group(3).split(',')]
            idxs[idx_name] = IdxInfo(idx_name, is_unique, idx_cols)
            continue
        m = re.match(r'`?(\w+)`?\s+(.+)', line, re.IGNORECASE)
        if m:
            col = _parse_col(m.group(1), m.group(2), ordinal)
            if col:
                cols[col.name] = col
                ordinal += 1
    return cols, idxs

def _split_body(body: str) -> List[str]:
    parts, cur, depth, in_q, q_ch = [], [], 0, False, None
    for ch in body:
        if in_q:
            cur.append(ch)
            if ch == q_ch:
                in_q = False
        elif ch in ('"', "'", '`'):
            in_q, q_ch = True, ch
            cur.append(ch)
        elif ch == '(':
            depth += 1; cur.append(ch)
        elif ch == ')':
            depth -= 1; cur.append(ch)
        elif ch == ',' and depth == 0:
            parts.append(''.join(cur)); cur = []
        else:
            cur.append(ch)
    if cur:
        parts.append(''.join(cur))
    return parts

def _parse_col(name: str, rest: str, ordinal: int) -> Optional[ColInfo]:
    m = re.match(r'(\w+(?:\([^)]+\))?(?:\s+unsigned)?(?:\s+zerofill)?)', rest, re.IGNORECASE)
    if not m:
        return None
    col_type = m.group(1).strip()
    after = rest[m.end():].strip()
    nullable = 'NO' if re.search(r'\bNOT\s+NULL\b', after, re.IGNORECASE) else 'YES'
    default = None
    dm = re.search(r"\bDEFAULT\s+(?:'([^']*)'|\"([^\"]*)\"|([\w.]+(?:\(\))?))", after, re.IGNORECASE)
    if dm:
        default = dm.group(1) or dm.group(2) or dm.group(3)
    extra = ''
    if re.search(r'\bAUTO_INCREMENT\b', after, re.IGNORECASE):
        extra = 'auto_increment'
    if re.search(r'\bON\s+UPDATE\s+CURRENT_TIMESTAMP\b', after, re.IGNORECASE):
        extra = (extra + ' on update CURRENT_TIMESTAMP').strip()
    comment = ''
    cm = re.search(r"\bCOMMENT\s+'((?:[^'\\]|\\.)*)'", after, re.IGNORECASE)
    if cm:
        comment = cm.group(1)
    return ColInfo(name, col_type, nullable, default, extra, comment, ordinal)


# ─── Data parser ─────────────────────────────────────────────────────────────

def parse_data_file(path: Path) -> Dict[str, RowData]:
    text = path.read_text(encoding='utf-8', errors='replace')
    text = re.sub(r'--[^\n]*', '', text)
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.DOTALL)
    result = {}
    pattern = r"INSERT\s+(?:IGNORE\s+)?INTO\s+`?(\w+)`?\s*(?:\(([^)]+)\))?\s*VALUES\s*(.*?);"
    for m in re.finditer(pattern, text, re.IGNORECASE | re.DOTALL):
        tbl = m.group(1)
        cols_s = m.group(2)
        vals_s = m.group(3)
        columns = [c.strip().strip('`"\'') for c in cols_s.split(',')] if cols_s else []
        rows = _parse_values(vals_s)
        if tbl not in result:
            result[tbl] = RowData(tbl, columns, [])
        result[tbl].rows.extend(rows)
        if not result[tbl].columns and columns:
            result[tbl].columns = columns
    return result

def _parse_values(vals_s: str) -> List[List]:
    rows = []
    for m in re.finditer(r'\(([^)]*(?:\([^)]*\)[^)]*)*)\)', vals_s):
        rows.append(_parse_row(m.group(1)))
    return rows

def _parse_row(s: str) -> List:
    vals, cur, in_q, q_ch = [], [], False, None
    for ch in s:
        if in_q:
            cur.append(ch)
            if ch == q_ch:
                in_q = False
        elif ch in ("'", '"'):
            in_q, q_ch = True, ch
            cur.append(ch)
        elif ch == ',':
            vals.append(_norm_val(''.join(cur).strip())); cur = []
        else:
            cur.append(ch)
    if cur:
        vals.append(_norm_val(''.join(cur).strip()))
    return vals

def _norm_val(v: str):
    if v.upper() == 'NULL':
        return None
    if len(v) >= 2 and v[0] in ("'", '"') and v[-1] == v[0]:
        return v[1:-1]
    try: return int(v)
    except ValueError: pass
    try: return float(v)
    except ValueError: pass
    return v


# ─── Diff logic ──────────────────────────────────────────────────────────────

def diff_schema(local_tbls, prod_tbls):
    ch = dict(create_tables=[], drop_tables=[], add_cols=[], modify_cols=[],
              drop_cols=[], add_idxs=[], drop_idxs=[])
    ln, pn = set(local_tbls), set(prod_tbls)
    for t in ln - pn:
        ch['create_tables'].append(local_tbls[t])
    for t in pn - ln:
        ch['drop_tables'].append(prod_tbls[t])
    for t in ln & pn:
        lt, pt = local_tbls[t], prod_tbls[t]
        lc, pc = lt.cols, pt.cols
        li, pi = lt.idxs, pt.idxs
        for col in set(lc) - set(pc):
            sorted_cols = sorted(lc.values(), key=lambda c: c.ordinal)
            idx = next(i for i, c in enumerate(sorted_cols) if c.name == col)
            after = sorted_cols[idx-1].name if idx > 0 else None
            ch['add_cols'].append((t, lc[col], after))
        for col in set(pc) - set(lc):
            ch['drop_cols'].append((t, pc[col]))
        for col in set(lc) & set(pc):
            if _col_changed(lc[col], pc[col]):
                ch['modify_cols'].append((t, lc[col], pc[col]))
        for idx in set(li) - set(pi):
            ch['add_idxs'].append((t, li[idx]))
        for idx in set(pi) - set(li):
            ch['drop_idxs'].append((t, pi[idx]))
    return ch

def _col_changed(lc, pc):
    return any([
        lc.col_type.lower() != pc.col_type.lower(),
        lc.nullable != pc.nullable,
        _nd(lc.default) != _nd(pc.default),
        lc.extra.lower() != pc.extra.lower(),
    ])

def _nd(v): return 'NULL' if v is None else str(v)

def diff_data(local_data, prod_data, schema_local=None):
    ch = dict(upsert=[], delete=[])
    for tbl, ld in local_data.items():
        pd = prod_data.get(tbl)
        pk_cols = _detect_pk(tbl, ld.columns, schema_local)
        ch['upsert'].append((tbl, ld.columns, ld.rows, pk_cols))
        if pd and pk_cols:
            local_pks = _pk_set(ld, pk_cols)
            prod_pks  = _pk_set(pd, pk_cols)
            to_del = prod_pks - local_pks
            if to_del:
                ch['delete'].append((tbl, pk_cols, to_del))
    return ch

def _detect_pk(tbl, columns, schema_local) -> List[str]:
    if schema_local and tbl in schema_local:
        for col in schema_local[tbl].cols.values():
            if 'auto_increment' in col.extra.lower():
                return [col.name]
        for col_name in schema_local[tbl].cols:
            if col_name.lower() == 'id':
                return [col_name]
    return columns[:1] if columns else []

def _pk_set(rd: RowData, pk_cols: List[str]) -> set:
    if not rd.columns:
        return set()
    pk_idx = [rd.columns.index(c) for c in pk_cols if c in rd.columns]
    return {tuple(row[i] for i in pk_idx) for row in rd.rows}


# ─── SQL renderers ───────────────────────────────────────────────────────────

def _esc(s) -> str:
    return str(s).replace("'", "''") if s is not None else ''

def _col_def(c: ColInfo) -> str:
    null = "NULL" if c.nullable == 'YES' else "NOT NULL"
    dflt = ''
    if c.default is not None:
        d = str(c.default)
        no_q = ('CURRENT_TIMESTAMP', 'NULL', 'NOW()', '0', '1')
        if d.upper() in no_q or re.match(r'^-?\d+(\.\d+)?$', d):
            dflt = f" DEFAULT {d}"
        else:
            dflt = f" DEFAULT '{_esc(d)}'"
    ext = f" {c.extra}" if c.extra else ''
    cmt = f" COMMENT '{_esc(c.comment)}'" if c.comment else ''
    return f"`{c.name}` {c.col_type} {null}{dflt}{ext}{cmt}"

def _idx_cols(idx: IdxInfo) -> str:
    return ', '.join(f'`{c}`' for c in idx.columns)

def render_schema(ch: dict) -> str:
    out = []
    for tbl in ch['create_tables']:
        col_defs = ['  ' + _col_def(c) for c in sorted(tbl.cols.values(), key=lambda c: c.ordinal)]
        idx_defs = []
        for idx in tbl.idxs.values():
            kw = 'UNIQUE KEY' if idx.is_unique else 'KEY'
            idx_defs.append(f"  {kw} `{idx.name}` ({_idx_cols(idx)})")
        out += [f"-- [CREATE TABLE] {tbl.name}",
                f"CREATE TABLE IF NOT EXISTS `{tbl.name}` (",
                ',\n'.join(col_defs + idx_defs),
                f") ENGINE={tbl.engine} DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci COMMENT='{_esc(tbl.comment)}';", ""]

    for (tbl, col, after) in ch['add_cols']:
        aft = f" AFTER `{after}`" if after else ''
        stmt = _esc(f"ALTER TABLE `{tbl}` ADD COLUMN {_col_def(col)}{aft}")
        out += [f"-- [ADD COLUMN] {tbl}.{col.name}",
                f"SET @c := (SELECT IF(EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='{tbl}' AND COLUMN_NAME='{col.name}'),'SELECT 1','{stmt}'));",
                "PREPARE s FROM @c; EXECUTE s; DEALLOCATE PREPARE s;", ""]

    for (tbl, lc, pc) in ch['modify_cols']:
        stmt = _esc(f"ALTER TABLE `{tbl}` MODIFY COLUMN {_col_def(lc)}")
        out += [f"-- [MODIFY COLUMN] {tbl}.{lc.name}",
                f"--   prod:  {pc.col_type} nullable={pc.nullable} default={pc.default} extra={pc.extra}",
                f"--   local: {lc.col_type} nullable={lc.nullable} default={lc.default} extra={lc.extra}",
                f"SET @c := (SELECT IF(EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='{tbl}' AND COLUMN_NAME='{lc.name}'),'{stmt}','SELECT 1'));",
                "PREPARE s FROM @c; EXECUTE s; DEALLOCATE PREPARE s;", ""]

    for (tbl, idx) in ch['add_idxs']:
        kw = 'UNIQUE KEY' if idx.is_unique else 'INDEX'
        stmt = f"ALTER TABLE `{tbl}` ADD {kw} `{idx.name}` ({_idx_cols(idx)})"
        out += [f"-- [ADD INDEX] {tbl}.{idx.name}",
                f"SET @c := (SELECT IF(EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='{tbl}' AND INDEX_NAME='{idx.name}'),'SELECT 1','{stmt}'));",
                "PREPARE s FROM @c; EXECUTE s; DEALLOCATE PREPARE s;", ""]

    for (tbl, idx) in ch['drop_idxs']:
        stmt = f"ALTER TABLE `{tbl}` DROP INDEX `{idx.name}`"
        out += [f"-- [HIGH RISK] DROP INDEX: {tbl}.{idx.name} (prod有, local无)",
                f"SET @c := (SELECT IF(EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='{tbl}' AND INDEX_NAME='{idx.name}'),'{stmt}','SELECT 1'));",
                "PREPARE s FROM @c; EXECUTE s; DEALLOCATE PREPARE s;", ""]

    for (tbl, col) in ch['drop_cols']:
        stmt = f"ALTER TABLE `{tbl}` DROP COLUMN `{col.name}`"
        out += [f"-- [HIGH RISK] DROP COLUMN: {tbl}.{col.name} (prod有, local无)",
                "-- ⚠️ 请确认该列在业务代码中已不再使用",
                f"SET @c := (SELECT IF(EXISTS(SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='{tbl}' AND COLUMN_NAME='{col.name}'),'{stmt}','SELECT 1'));",
                "PREPARE s FROM @c; EXECUTE s; DEALLOCATE PREPARE s;", ""]

    for tbl in ch['drop_tables']:
        out += [f"-- [HIGH RISK] DROP TABLE: {tbl.name} (prod有, local无)",
                "-- ⚠️ 高风险操作，请确认表中无有效业务数据",
                f"DROP TABLE IF EXISTS `{tbl.name}`;", ""]

    return '\n'.join(out)

def fmt_val(v) -> str:
    if v is None: return 'NULL'
    if isinstance(v, (int, float)): return str(v)
    return f"'{_esc(str(v))}'"

def render_data(ch: dict, include_delete=False) -> str:
    out = []
    for (tbl, columns, rows, pk_cols) in ch['upsert']:
        if not rows:
            continue
        cols_s = ', '.join(f'`{c}`' for c in columns)
        upd_cols = [c for c in columns if c not in pk_cols]
        out.append(f"-- [UPSERT] {tbl} ({len(rows)} rows, PK: {pk_cols})")
        if upd_cols:
            on_dup = ', '.join(f'`{c}`=VALUES(`{c}`)' for c in upd_cols)
            for row in rows:
                vals = ', '.join(fmt_val(v) for v in row)
                out.append(f"INSERT INTO `{tbl}` ({cols_s}) VALUES ({vals})")
                out.append(f"  ON DUPLICATE KEY UPDATE {on_dup};")
        else:
            for row in rows:
                vals = ', '.join(fmt_val(v) for v in row)
                out.append(f"INSERT IGNORE INTO `{tbl}` ({cols_s}) VALUES ({vals});")
        out.append("")

    if include_delete:
        for (tbl, pk_cols, pk_vals) in ch['delete']:
            out.append(f"-- [DELETE] {tbl}: {len(pk_vals)} rows in prod but not in local")
            out.append("-- ⚠️ 请确认后解除注释再执行")
            for pk_val in pk_vals:
                where = ' AND '.join(f'`{col}`={fmt_val(v)}' for col, v in zip(pk_cols, pk_val))
                out.append(f"-- DELETE FROM `{tbl}` WHERE {where};")
            out.append("")

    return '\n'.join(out)


# ─── File loaders ─────────────────────────────────────────────────────────────

def load_schema_dir(d: Path) -> Dict[str, TblSchema]:
    result = {}
    if d.exists():
        for f in sorted(d.glob('*.sql')):
            result.update(parse_schema_file(f))
    return result

def load_data_dir(d: Path) -> Dict[str, RowData]:
    result = {}
    if d.exists():
        for f in sorted(d.glob('*.sql')):
            result.update(parse_data_file(f))
    return result


# ─── Main ─────────────────────────────────────────────────────────────────────

def main():
    mode           = sys.argv[1] if len(sys.argv) > 1 else 'both'
    include_delete = sys.argv[2].lower() == 'yes' if len(sys.argv) > 2 else False

    base    = Path('.db-diff')
    out_dir = Path('docs/sql/deploy')
    out_dir.mkdir(parents=True, exist_ok=True)
    today = datetime.now().strftime('%Y%m%d')
    now   = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    if mode in ('schema', 'both'):
        print('[sql-file-diff] Reading schema files...')
        local_tbls = load_schema_dir(base / 'schema' / 'local')
        prod_tbls  = load_schema_dir(base / 'schema' / 'prod')
        print(f'  local: {len(local_tbls)} tables | prod: {len(prod_tbls)} tables')

        if not local_tbls and not prod_tbls:
            print('[WARN] .db-diff/schema/ 中未找到 SQL 文件')
        else:
            ch = diff_schema(local_tbls, prod_tbls)
            total = sum(len(v) for v in ch.values())
            stats = {
                '新增表':              len(ch['create_tables']),
                '新增列':              len(ch['add_cols']),
                '列定义变更':           len(ch['modify_cols']),
                '新增索引':             len(ch['add_idxs']),
                'DROP 索引 [HIGH RISK]': len(ch['drop_idxs']),
                'DROP 列 [HIGH RISK]':   len(ch['drop_cols']),
                'DROP 表 [HIGH RISK]':   len(ch['drop_tables']),
            }
            header = f"""-- ============================================================
-- Schema Diff（文件对比）: local → prod
-- Generated: {now}
-- Source: .db-diff/schema/{{prod,local}}/
-- ⚠️  DROP 操作已标记 [HIGH RISK]，请人工确认后执行
-- ============================================================

-- 变更统计:
""" + '\n'.join(f'--   {k}: {v}' for k, v in stats.items()) + '\n\n'

            body     = render_schema(ch)
            out_path = out_dir / f'{today}_schema_diff.sql'
            out_path.write_text(header + body, encoding='utf-8')
            print(f'\n✅ Schema diff: {out_path}')
            for k, v in stats.items():
                if v: print(f'   {k}: {v}')
            if total == 0:
                print('   （无差异）')

    if mode in ('data', 'both'):
        print('\n[sql-file-diff] Reading data files...')
        local_data = load_data_dir(base / 'data' / 'local')
        prod_data  = load_data_dir(base / 'data' / 'prod')
        schema_loc = load_schema_dir(base / 'schema' / 'local')
        print(f'  local: {len(local_data)} tables | prod: {len(prod_data)} tables')

        if not local_data:
            print('[WARN] .db-diff/data/local/ 中未找到 SQL 文件')
        else:
            ch = diff_data(local_data, prod_data, schema_loc)
            total_rows = sum(len(rows) for _, _, rows, _ in ch['upsert'])
            header = f"""-- ============================================================
-- Data Diff（文件对比）: local → prod
-- Generated: {now}
-- Source: .db-diff/data/{{prod,local}}/
-- ⚠️  DELETE 操作已注释，请人工确认后解除注释
-- ============================================================

-- 涉及表: {', '.join(tbl for tbl, *_ in ch['upsert'])}
-- UPSERT 行数: {total_rows}

"""
            body     = render_data(ch, include_delete=include_delete)
            out_path = out_dir / f'{today}_data_diff.sql'
            out_path.write_text(header + body, encoding='utf-8')
            print(f'✅ Data diff: {out_path}')
            print(f'   UPSERT 行数: {total_rows}')
            if include_delete:
                del_rows = sum(len(pks) for _, _, pks in ch['delete'])
                print(f'   DELETE 候选（已注释）: {del_rows} 行')

if __name__ == '__main__':
    main()
```
