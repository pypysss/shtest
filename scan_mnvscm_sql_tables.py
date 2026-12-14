#!/usr/bin/env python3
"""Scan all mnvscm* projects for .sql files and extract referenced database tables."""

from __future__ import annotations

import argparse
import csv
import os
import re
from collections import defaultdict
from pathlib import Path

SKIP_DIRS = {
    ".git",
    ".svn",
    ".hg",
    ".idea",
    ".vscode",
    "node_modules",
    "target",
    "build",
    "dist",
    "__pycache__",
    ".venv",
    "venv",
}

SQL_KEYWORDS = {
    "select", "from", "where", "join", "inner", "left", "right", "full", "outer",
    "cross", "on", "using", "group", "order", "by", "having", "limit", "offset",
    "union", "all", "distinct", "as", "and", "or", "not", "in", "is", "null",
    "true", "false", "case", "when", "then", "else", "end", "exists", "between",
    "like", "ilike", "into", "values", "set", "update", "delete", "insert",
    "overwrite", "table", "view", "index", "database", "schema", "if", "create",
    "replace", "temporary", "temp", "external", "alter", "drop", "truncate",
    "merge", "with", "recursive", "lateral", "unnest", "dual", "only", "fetch",
    "next", "rows", "row", "top", "percent", "partition", "cluster", "distribute",
    "sort", "window", "over", "qualify", "returning", "conflict", "do", "nothing",
    "cascade", "restrict", "default", "primary", "key", "foreign", "references",
    "constraint", "check", "unique", "comment", "stored", "location", "tblproperties",
}

IDENT_PART = r'(?:`[^`]+`|"[^"]+"|\[[^\]]+\]|[A-Za-z_][\w$]*)'
QUALIFIED_TABLE = rf'({IDENT_PART}(?:\s*\.\s*{IDENT_PART}){{0,2}})'

SINGLE_TABLE_PATTERNS = [
    re.compile(rf'\bjoin\s+{QUALIFIED_TABLE}', re.IGNORECASE),
    re.compile(rf'\binsert\s+(?:ignore\s+)?into\s+(?:table\s+)?{QUALIFIED_TABLE}', re.IGNORECASE),
    re.compile(rf'\binsert\s+overwrite\s+(?:table\s+)?{QUALIFIED_TABLE}', re.IGNORECASE),
    re.compile(rf'\bupdate\s+(?:low_priority\s+)?(?:ignore\s+)?(?:only\s+)?{QUALIFIED_TABLE}', re.IGNORECASE),
    re.compile(rf'\bdelete\s+from\s+(?:only\s+)?{QUALIFIED_TABLE}', re.IGNORECASE),
    re.compile(rf'\bmerge\s+into\s+{QUALIFIED_TABLE}', re.IGNORECASE),
    re.compile(rf'\busing\s+{QUALIFIED_TABLE}', re.IGNORECASE),
    re.compile(
        rf'\bcreate\s+(?:or\s+replace\s+)?(?:(?:global|local)\s+)?(?:temp(?:orary)?\s+)?(?:external\s+)?table\s+(?:if\s+not\s+exists\s+)?{QUALIFIED_TABLE}',
        re.IGNORECASE,
    ),
    re.compile(rf'\balter\s+table\s+(?:if\s+exists\s+)?(?:only\s+)?{QUALIFIED_TABLE}', re.IGNORECASE),
    re.compile(rf'\bdrop\s+table\s+(?:if\s+exists\s+)?{QUALIFIED_TABLE}', re.IGNORECASE),
    re.compile(rf'\btruncate\s+(?:table\s+)?{QUALIFIED_TABLE}', re.IGNORECASE),
]

CTE_START_RE = re.compile(r'\bwith\s+(?:recursive\s+)?', re.IGNORECASE)
CTE_NAME_RE = re.compile(rf'\s*({IDENT_PART})\s*(?:\([^)]*\))?\s+as\s*\(', re.IGNORECASE)
FROM_RE = re.compile(r'\bfrom\s+', re.IGNORECASE)


def strip_comments_and_strings(sql: str) -> str:
    """Remove SQL comments and replace string literals with empty quotes."""
    out: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if ch == "-" and nxt == "-":
            i += 2
            while i < n and sql[i] != "\n":
                i += 1
            out.append(" ")
        elif ch == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (sql[i] == "*" and sql[i + 1] == "/"):
                i += 1
            i += 2
            out.append(" ")
        elif ch == "#":
            i += 1
            while i < n and sql[i] != "\n":
                i += 1
            out.append(" ")
        elif ch == "'":
            i += 1
            while i < n:
                if sql[i] == "\\" and i + 1 < n:
                    i += 2
                elif sql[i] == "'" and i + 1 < n and sql[i + 1] == "'":
                    i += 2
                elif sql[i] == "'":
                    i += 1
                    break
                else:
                    i += 1
            out.append("''")
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def clean_table_name(raw: str) -> str | None:
    """Normalize a qualified table identifier and filter out keywords."""
    parts = [p.strip().strip("`\"[]") for p in raw.split(".")]
    if not parts or any(not p for p in parts):
        return None
    if parts[-1].lower() in SQL_KEYWORDS or parts[0].lower() in SQL_KEYWORDS:
        return None
    return ".".join(parts).lower()


def extract_cte_names(cleaned_sql: str) -> set[str]:
    """Collect CTE alias names defined in WITH clauses so they are not reported as real tables."""
    ctes: set[str] = set()
    for m in CTE_START_RE.finditer(cleaned_sql):
        pos = m.end()
        while pos < len(cleaned_sql):
            cm = CTE_NAME_RE.match(cleaned_sql, pos)
            if not cm:
                break
            name = clean_table_name(cm.group(1))
            if name:
                ctes.add(name)
            depth = 1
            i = cm.end()
            while i < len(cleaned_sql) and depth > 0:
                if cleaned_sql[i] == "(":
                    depth += 1
                elif cleaned_sql[i] == ")":
                    depth -= 1
                i += 1
            pos = i
            while pos < len(cleaned_sql) and cleaned_sql[pos].isspace():
                pos += 1
            if pos < len(cleaned_sql) and cleaned_sql[pos] == ",":
                pos += 1
            else:
                break
    return ctes


def extract_from_clause_tables(cleaned_sql: str) -> set[str]:
    """Extract tables from FROM clauses, including comma-separated table lists."""
    tables: set[str] = set()
    stop_re = re.compile(
        r'\b(?:where|join|inner|left|right|full|outer|cross|group|order|having|limit|offset|union|except|intersect|window|qualify|set|values|on|using)\b|;|\)',
        re.IGNORECASE,
    )
    for m in FROM_RE.finditer(cleaned_sql):
        rest = cleaned_sql[m.end():]
        if rest.lstrip().startswith("("):
            continue
        stop = stop_re.search(rest)
        segment = rest[: stop.start()] if stop else rest
        for chunk in segment.split(","):
            cm = re.match(rf'^\s*{QUALIFIED_TABLE}', chunk)
            if cm:
                name = clean_table_name(cm.group(1))
                if name:
                    tables.add(name)
    return tables


def extract_tables_from_sql(sql_text: str) -> set[str]:
    """Extract all referenced real table names from SQL text."""
    cleaned = strip_comments_and_strings(sql_text)
    ctes = extract_cte_names(cleaned)
    found: set[str] = set()

    for pat in SINGLE_TABLE_PATTERNS:
        for m in pat.finditer(cleaned):
            name = clean_table_name(m.group(1))
            if name:
                found.add(name)

    found.update(extract_from_clause_tables(cleaned))
    return {t for t in found if t not in ctes}


def read_text_with_fallback(path: Path) -> str:
    """Read SQL file with common encodings."""
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk", "latin-1"):
        try:
            return path.read_text(encoding=enc)
        except UnicodeDecodeError:
            continue
    return path.read_text(encoding="utf-8", errors="ignore")


def find_project_dirs(root: Path, prefix: str, ignore_case: bool) -> list[Path]:
    """Find directories under root whose names start with prefix."""
    projects: list[Path] = []
    prefix_cmp = prefix.lower() if ignore_case else prefix
    for entry in sorted(root.iterdir()):
        if not entry.is_dir() or entry.name in SKIP_DIRS:
            continue
        name_cmp = entry.name.lower() if ignore_case else entry.name
        if name_cmp.startswith(prefix_cmp):
            projects.append(entry)
    return projects


def scan_projects(root: Path, prefix: str, ignore_case: bool) -> list[tuple[str, str, str]]:
    """Return sorted (project_name, relative_sql_path, table_name) tuples."""
    records: set[tuple[str, str, str]] = set()
    for proj in find_project_dirs(root, prefix, ignore_case):
        for dirpath, dirnames, filenames in os.walk(proj):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for fname in filenames:
                if not fname.lower().endswith(".sql"):
                    continue
                fpath = Path(dirpath) / fname
                rel_path = fpath.relative_to(proj).as_posix()
                sql_text = read_text_with_fallback(fpath)
                for table in extract_tables_from_sql(sql_text):
                    records.add((proj.name, rel_path, table))
    return sorted(records)


def write_reports(records: list[tuple[str, str, str]], output_dir: Path, prefix: str) -> None:
    """Write detail CSV, summary CSV, and Markdown report."""
    output_dir.mkdir(parents=True, exist_ok=True)

    detail_csv = output_dir / f"{prefix}_sql_tables_detail.csv"
    with detail_csv.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["project", "sql_file", "table_name"])
        writer.writerows(records)

    table_projects: dict[str, set[str]] = defaultdict(set)
    table_files: dict[str, set[str]] = defaultdict(set)
    project_tables: dict[str, set[str]] = defaultdict(set)

    for proj, rel_path, table in records:
        table_projects[table].add(proj)
        table_files[table].add(f"{proj}/{rel_path}")
        project_tables[proj].add(table)

    summary_csv = output_dir / f"{prefix}_sql_tables_summary.csv"
    with summary_csv.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["table_name", "project_count", "file_count", "projects", "sql_files"])
        for table in sorted(table_projects):
            projs = sorted(table_projects[table])
            files = sorted(table_files[table])
            writer.writerow([table, len(projs), len(files), "; ".join(projs), "; ".join(files)])

    report_md = output_dir / f"{prefix}_sql_tables_report.md"
    lines = [
        f"# `{prefix}*` 工程 SQL 涉及数据表清单",
        "",
        f"- 扫描到涉及 SQL 的工程数：**{len(project_tables)}**",
        f"- 去重后的数据表总数：**{len(table_projects)}**",
        f"- 关联记录总数（工程-文件-表）：**{len(records)}**",
        "",
        "## 按数据表汇总",
        "",
        "| 数据表 | 涉及工程数 | 涉及 SQL 文件数 | 所属工程 |",
        "| --- | ---: | ---: | --- |",
    ]
    for table in sorted(table_projects):
        projs = ", ".join(sorted(table_projects[table]))
        lines.append(f"| `{table}` | {len(table_projects[table])} | {len(table_files[table])} | {projs} |")

    lines.extend(["", "## 按工程汇总", ""])
    for proj in sorted(project_tables):
        tables = sorted(project_tables[proj])
        lines.append(f"### {proj}（{len(tables)} 张表）")
        lines.append("")
        for t in tables:
            lines.append(f"- `{t}`")
        lines.append("")

    report_md.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="扫描指定目录下所有以 mnvscm 开头的工程中的 .sql 文件，提取涉及的数据表。"
    )
    parser.add_argument("--root", default=".", help="包含各工程目录的根路径（默认当前目录）")
    parser.add_argument("--prefix", default="mnvscm", help="工程目录名前缀（默认 mnvscm）")
    parser.add_argument("--output-dir", default="output", help="结果输出目录（默认 ./output）")
    parser.add_argument("--ignore-case", action="store_true", help="工程前缀匹配时忽略大小写")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    output_dir = Path(args.output_dir).resolve()

    projects = find_project_dirs(root, args.prefix, args.ignore_case)
    if not projects:
        print(f"未在 {root} 下找到以 '{args.prefix}' 开头的工程目录。")
        return

    records = scan_projects(root, args.prefix, args.ignore_case)
    write_reports(records, output_dir, args.prefix)

    unique_tables = sorted({r[2] for r in records})
    print(f"已扫描工程数: {len(projects)}")
    print(f"提取到去重数据表数: {len(unique_tables)}")
    print(f"结果已输出至: {output_dir}")
    for t in unique_tables:
        print(f"  - {t}")


if __name__ == "__main__":
    main()
