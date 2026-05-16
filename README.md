# sql-file-diff

通过对比本地与生产数据库的 SQL 导出文件，生成可直接执行的差异 SQL。**无需数据库连接，纯本地只读操作。**

Generates executable diff SQL by comparing local vs production SQL dump files. **No database connection required — fully local, read-only.**

---

## 中文说明

### 功能概述

| 模式 | 输入 | 输出 |
|------|------|------|
| `schema` | `CREATE TABLE` 导出文件 | 幂等 DDL（ALTER TABLE / CREATE TABLE IF NOT EXISTS） |
| `data` | `INSERT` 导出文件 | UPSERT（INSERT ... ON DUPLICATE KEY UPDATE）+ 可选 DELETE（注释形式） |
| `both` | 两者 | 两份输出文件 |

支持数据库：**MySQL**、**Doris**

### 快速开始

在项目根目录调用：

```
/sql-file-diff
```

跳过交互，直接指定参数：

```
/sql-file-diff mysql schema
/sql-file-diff mysql data
/sql-file-diff mysql both
```

### 目录结构

```
.db-diff/
├── mysql/
│   ├── prod/
│   │   ├── schema/   ← 生产库 CREATE TABLE 导出（*.sql）
│   │   └── data/     ← 生产库 INSERT 数据导出（*.sql）
│   └── local/
│       ├── schema/   ← 测试库 CREATE TABLE 导出（*.sql）
│       └── data/     ← 测试库 INSERT 数据导出（*.sql）
└── doris/
    ├── prod/
    │   └── schema/
    └── local/
        └── schema/
```

输出文件路径：`docs/sql/deploy/YYYYMMDD_{db_type}_{schema|data}_diff.sql`

### 如何导出 SQL 文件

使用项目根目录的 `export_db_sql.py`（在目标服务器上运行）：

```bash
pip install pymysql pyyaml

python3 export_db_sql.py prod    # 导出生产库 → .db-diff/mysql/prod/
python3 export_db_sql.py local   # 导出测试库 → .db-diff/mysql/local/
```

再通过 scp 拉到本地：

```bash
scp -r user@prod-server:/path/.db-diff/mysql/prod/  .db-diff/mysql/prod/
scp -r user@test-server:/path/.db-diff/mysql/local/ .db-diff/mysql/local/
```

### 输出说明

#### schema 模式（DDL）

所有生成语句均为**幂等**，可在已有生产库上安全重复执行：

| 变更类型 | 生成语句 | 说明 |
|---------|---------|------|
| local 有、prod 无的表 | `CREATE TABLE IF NOT EXISTS` | 直接执行 |
| 新增列 | `ALTER TABLE ... ADD COLUMN`（PREPARE 包装） | 已存在则跳过 |
| 列定义变更 | `ALTER TABLE ... MODIFY COLUMN`（PREPARE 包装） | 仅在列存在时执行 |
| 新增索引 | `ALTER TABLE ... ADD INDEX`（PREPARE 包装） | 已存在则跳过 |
| prod 有、local 无的索引 | `ALTER TABLE ... DROP INDEX` | 标记 **[HIGH RISK]**，需人工确认 |
| prod 有、local 无的列 | `ALTER TABLE ... DROP COLUMN` | 标记 **[HIGH RISK]**，需人工确认 |
| prod 有、local 无的表 | `DROP TABLE IF EXISTS` | 标记 **[HIGH RISK]**，需人工确认 |

#### data 模式（DML）

- **UPSERT**：将 local 文件中**所有行**生成为 `INSERT ... ON DUPLICATE KEY UPDATE`。若 prod 已有相同数据，执行不产生实际变更（幂等）。
- **DELETE**（可选）：仅输出 prod 有而 local 无的行，以注释形式输出，需人工解除注释后执行。

> **注意**：即使两边数据完全一致，data 模式也会为所有 local 行生成 UPSERT 语句——这是设计行为，执行这些语句是安全的。

### 高风险操作

`DROP TABLE`、`DROP COLUMN`、`DROP INDEX` 均标记为 `[HIGH RISK]`，生成后需人工审查确认业务代码不再依赖相关结构，再手动执行。

---

## English

### Overview

| Mode | Input | Output |
|------|-------|--------|
| `schema` | `CREATE TABLE` dump files | Idempotent DDL (ALTER TABLE / CREATE TABLE IF NOT EXISTS) |
| `data` | `INSERT` dump files | UPSERT (INSERT ... ON DUPLICATE KEY UPDATE) + optional commented DELETE |
| `both` | Both | Two output files |

Supported databases: **MySQL**, **Doris**

### Quick Start

Invoke from the project root:

```
/sql-file-diff
```

Skip interactive prompts by passing arguments directly:

```
/sql-file-diff mysql schema
/sql-file-diff mysql data
/sql-file-diff mysql both
```

### Directory Layout

```
.db-diff/
├── mysql/
│   ├── prod/
│   │   ├── schema/   ← Production CREATE TABLE dumps (*.sql)
│   │   └── data/     ← Production INSERT data dumps (*.sql)
│   └── local/
│       ├── schema/   ← Local/test CREATE TABLE dumps (*.sql)
│       └── data/     ← Local/test INSERT data dumps (*.sql)
└── doris/
    ├── prod/
    │   └── schema/
    └── local/
        └── schema/
```

Output: `docs/sql/deploy/YYYYMMDD_{db_type}_{schema|data}_diff.sql`

### Exporting SQL Files

Use the bundled `export_db_sql.py` script (run on the target server):

```bash
pip install pymysql pyyaml

python3 export_db_sql.py prod    # exports prod → .db-diff/mysql/prod/
python3 export_db_sql.py local   # exports local → .db-diff/mysql/local/
```

Then copy to your local machine:

```bash
scp -r user@prod-server:/path/.db-diff/mysql/prod/  .db-diff/mysql/prod/
scp -r user@test-server:/path/.db-diff/mysql/local/ .db-diff/mysql/local/
```

### Output Reference

#### schema mode (DDL)

All generated statements are **idempotent** and safe to re-run against an existing production database:

| Change type | Generated SQL | Notes |
|-------------|--------------|-------|
| Table in local, not in prod | `CREATE TABLE IF NOT EXISTS` | Safe to run directly |
| New column | `ALTER TABLE ... ADD COLUMN` (PREPARE-wrapped) | Skipped if column already exists |
| Column definition changed | `ALTER TABLE ... MODIFY COLUMN` (PREPARE-wrapped) | Only runs if column exists |
| New index | `ALTER TABLE ... ADD INDEX` (PREPARE-wrapped) | Skipped if index already exists |
| Index in prod, not in local | `ALTER TABLE ... DROP INDEX` | Marked **[HIGH RISK]** — review before running |
| Column in prod, not in local | `ALTER TABLE ... DROP COLUMN` | Marked **[HIGH RISK]** — review before running |
| Table in prod, not in local | `DROP TABLE IF EXISTS` | Marked **[HIGH RISK]** — review before running |

#### data mode (DML)

- **UPSERT**: Every row in the local dump is emitted as `INSERT ... ON DUPLICATE KEY UPDATE`. If prod already has identical data, execution produces no net change (idempotent).
- **DELETE** (optional): Rows present in prod but absent in local are output as commented-out `DELETE` statements, requiring manual review before execution.

> **Note**: Even when both sides are identical, the data mode generates UPSERT statements for all local rows — this is by design and safe to execute.

### High-Risk Operations

`DROP TABLE`, `DROP COLUMN`, and `DROP INDEX` are all marked `[HIGH RISK]` in the output. Before running them, confirm that no application code still references the affected structures.

### Prerequisites

- Python 3.7+
- No third-party libraries required for the diff script itself
- `pymysql` and `pyyaml` required only for `export_db_sql.py`
