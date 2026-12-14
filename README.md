# mnvscm 工程 SQL 涉及数据表扫描工具

本工具用于扫描本地目录下所有以 `mnvscm` 开头的工程中的 `.sql` 文件，自动提取其中涉及的数据库表名，并生成汇总与明细报告。脚本零第三方依赖，仅需 Python 3.9 及以上版本即可运行。

## 功能特点

- **只扫描 `.sql` 文件**：自动遍历指定根目录下所有以 `mnvscm` 开头的工程文件夹，递归查找 `.sql` 文件（忽略 `.git`、`target`、`build`、`dist`、`node_modules` 等目录）。
- **准确提取表名**：自动过滤 `--`、`#`、`/* ... */` 注释、单引号字符串内容，以及 `WITH ... AS (...)` CTE 临时表别名，避免误报。
- **支持常见 SQL 语法**：覆盖 `FROM`（含逗号多表）、`JOIN`、`INSERT INTO / OVERWRITE`、`UPDATE`、`DELETE FROM`、`MERGE INTO`、`CREATE / ALTER / DROP / TRUNCATE TABLE`。
- **兼容多种命名与编码**：支持 `库名.表名`、反引号/双引号/方括号标识符，自动兼容 UTF-8、GB18030、GBK 等文件编码。

## 快速开始

### 1. 拉取仓库到本地

先克隆 `pypysss/shtest` 仓库到本地并进入 `shtest` 目录。

### 2. 运行扫描脚本

将 `--root` 指定为存放所有 `mnvscm` 开头工程的上级目录：

```bash
python3 scan_mnvscm_sql_tables.py --root /你的工程根目录 --prefix mnvscm --output-dir ./output
```

Windows PowerShell 示例：

```powershell
python scan_mnvscm_sql_tables.py --root D:\workspace --prefix mnvscm --output-dir .\output
```

## 参数说明

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `--root` | `.` | 存放所有 `mnvscm*` 工程的上级目录路径 |
| `--prefix` | `mnvscm` | 工程目录名前缀 |
| `--output-dir` | `output` | 扫描结果输出目录 |
| `--ignore-case` | 关闭 | 加上此参数后，匹配工程前缀时忽略大小写 |

## 输出文件说明

脚本运行完成后，会在 `--output-dir` 目录下生成 3 份报告文件：

1. `mnvscm_sql_tables_summary.csv`：按数据表去重汇总（包含表名、涉及工程数、涉及 SQL 文件数、所属工程、SQL 文件列表）。
2. `mnvscm_sql_tables_detail.csv`：完整明细表（每行记录：工程名、SQL 相对路径、涉及表名）。
3. `mnvscm_sql_tables_report.md`：可读性更强的 Markdown 报告，分别按“数据表”和“工程”两个维度汇总。
