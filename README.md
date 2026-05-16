# sql-file-diff

通过对比本地与生产数据库的 SQL 导出文件，生成可直接执行的差异 SQL。**无需数据库连接，纯本地只读操作。**

Generates executable diff SQL by comparing local vs production SQL dump files. **No database connection required — fully local, read-only.**

---

## 解决什么问题 / What Problem It Solves

**服务上线时忘记执行 SQL 是最常见的上线事故之一。** 开发过程中新建了表、加了字段、插入了配置数据，但上线清单里漏掉了其中某条——等到线上报错才发现。

这个工具的目标是：**每次上线前，把测试库和生产库的结构/数据差异自动列出来**，生成可直接执行的 DDL/DML，让上线 SQL 不再靠人脑记忆。

---

**One of the most common deployment incidents is forgetting to run SQL migrations.** New tables, added columns, or seed data rows get lost between development and production.

This tool's goal: **before every deployment, automatically surface the diff between your test and production databases**, generating ready-to-run DDL/DML so deployment SQL is never left to memory.

---

## 中文说明

### 功能概述

| 模式 | 输入 | 输出 |
|------|------|------|
| `schema` | `CREATE TABLE` 导出文件 | 幂等 DDL（ALTER TABLE / CREATE TABLE IF NOT EXISTS） |
| `data` | `INSERT` 导出文件 | UPSERT（INSERT ... ON DUPLICATE KEY UPDATE）+ 可选 DELETE（注释形式） |
| `both` | 两者 | 两份输出文件 |

支持数据库：**MySQL**、**Doris**

### 标准上线流程

```
测试服务器                    生产服务器                    本地开发机
    │                             │                             │
    │  ./export_db_sql.py local   │  ./export_db_sql.py prod   │
    │  → .db-diff/mysql/local/   │  → .db-diff/mysql/prod/    │
    │                             │                             │
    └─────────── scp ─────────────┴──────────── scp ───────────▶│
                                                                 │
                                                          /sql-file-diff
                                                                 │
                                                  docs/sql/deploy/YYYYMMDD_*.sql
```

### 第一步：在服务器上导出 SQL

`export_db_sql.py` 需要放在各服务器的项目目录中运行。

**在生产服务器上：**
```bash
./export_db_sql.py prod
```

**在测试服务器上：**
```bash
./export_db_sql.py local
```

> 首次运行会提示输入数据库连接参数，并保存到 `.db-diff-export.yaml`（自动加入 `.gitignore`）。后续运行直接复用，无需重复录入。
>
> 环境标识（`prod` / `local`）也会保存，下次运行同一台服务器时可省略参数。

导出文件自动写入：
- `.db-diff/mysql/prod/schema/` 或 `.db-diff/mysql/prod/data/`
- `.db-diff/mysql/local/schema/` 或 `.db-diff/mysql/local/data/`

### 第二步：将文件同步到本地

```bash
scp -r user@prod-server:/path/to/project/.db-diff/mysql/prod/  .db-diff/mysql/prod/
scp -r user@test-server:/path/to/project/.db-diff/mysql/local/ .db-diff/mysql/local/
```

### 第三步：生成差异 SQL

```
/sql-file-diff
```

按提示选择数据库类型和对比模式，输出文件写入 `docs/sql/deploy/`。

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

- **UPSERT**：将 local 文件中的所有行生成为 `INSERT ... ON DUPLICATE KEY UPDATE`，幂等执行。即使两边数据已一致，执行也不产生副作用。
- **DELETE**（可选）：prod 有而 local 无的行以注释形式输出，需人工解除注释后执行。

### 高风险操作

`DROP TABLE`、`DROP COLUMN`、`DROP INDEX` 均标记为 `[HIGH RISK]`，生成后需人工确认业务代码不再依赖相关结构，再手动执行。

---

## English

### Overview

| Mode | Input | Output |
|------|-------|--------|
| `schema` | `CREATE TABLE` dump files | Idempotent DDL (ALTER TABLE / CREATE TABLE IF NOT EXISTS) |
| `data` | `INSERT` dump files | UPSERT (INSERT ... ON DUPLICATE KEY UPDATE) + optional commented DELETE |
| `both` | Both | Two output files |

Supported databases: **MySQL**, **Doris**

### Standard Deployment Workflow

**Step 1 — Export from servers**

Run `export_db_sql.py` on each server. The script connects to the local database and writes SQL files to `.db-diff/`.

On the production server:
```bash
./export_db_sql.py prod
```

On the test/staging server:
```bash
./export_db_sql.py local
```

> Connection parameters are saved to `.db-diff-export.yaml` on first run (auto-added to `.gitignore`). The `env` label is also saved — subsequent runs on the same server can omit the argument.

**Step 2 — Sync files to your local machine**

```bash
scp -r user@prod-server:/path/to/project/.db-diff/mysql/prod/  .db-diff/mysql/prod/
scp -r user@test-server:/path/to/project/.db-diff/mysql/local/ .db-diff/mysql/local/
```

**Step 3 — Generate diff SQL**

```
/sql-file-diff
```

Follow the prompts. Output is written to `docs/sql/deploy/YYYYMMDD_{db_type}_{schema|data}_diff.sql`.

### Output Reference

#### schema mode (DDL)

All generated statements are **idempotent** — safe to re-run against an existing production database:

| Change type | Generated SQL | Notes |
|-------------|--------------|-------|
| Table in local, not in prod | `CREATE TABLE IF NOT EXISTS` | Run directly |
| New column | `ALTER TABLE ... ADD COLUMN` (PREPARE-wrapped) | Skipped if column already exists |
| Column definition changed | `ALTER TABLE ... MODIFY COLUMN` (PREPARE-wrapped) | Only runs if column exists |
| New index | `ALTER TABLE ... ADD INDEX` (PREPARE-wrapped) | Skipped if index already exists |
| Index in prod, not in local | `ALTER TABLE ... DROP INDEX` | Marked **[HIGH RISK]** |
| Column in prod, not in local | `ALTER TABLE ... DROP COLUMN` | Marked **[HIGH RISK]** |
| Table in prod, not in local | `DROP TABLE IF EXISTS` | Marked **[HIGH RISK]** |

#### data mode (DML)

- **UPSERT**: Every local row is emitted as `INSERT ... ON DUPLICATE KEY UPDATE`. Idempotent — safe even when prod already matches local.
- **DELETE** (optional): Rows in prod but absent in local are output as commented-out `DELETE` statements for manual review.

### High-Risk Operations

`DROP TABLE`, `DROP COLUMN`, and `DROP INDEX` are marked `[HIGH RISK]`. Confirm no application code references the affected structures before running them.

### Prerequisites

- Python 3.7+
- `pymysql` and `pyyaml`: required for `export_db_sql.py` only (`pip install pymysql pyyaml`)
- No dependencies for the diff step itself
