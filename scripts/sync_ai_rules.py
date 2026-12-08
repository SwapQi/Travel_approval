"""把 .cursor/rules/*.mdc 汇总成 docs/AI规则汇编.md，供不支持 .cursor/rules 的 AI 工具阅读。

用法（在仓库根目录）：python3 scripts/sync_ai_rules.py
修改了 .cursor/rules 里的任何文件后都要运行一次，并把生成的文档一起提交。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RULES = sorted((ROOT / ".cursor" / "rules").glob("*.mdc"))
OUT = ROOT / "docs" / "AI规则汇编.md"


def split(text: str):
    meta, body = {}, text
    if text.startswith("---"):
        _, head, body = text.split("---", 2)
        for line in head.strip().splitlines():
            key, _, value = line.partition(":")
            meta[key.strip()] = value.strip()
    return meta, body.strip()


parts = [
    "# AI 规则汇编\n",
    "> 本文件由 `scripts/sync_ai_rules.py` 从 `.cursor/rules/` 自动生成，**请勿手改**。",
    "> 使用 Cursor 的人不需要读它；使用其他 AI 工具时，请按你正在修改的文件，对照每一节的「适用于」。\n",
]
for path in RULES:
    meta, body = split(path.read_text(encoding="utf-8"))
    parts.append(f"## {path.stem}\n")
    parts.append(f"- 适用于：`{meta.get('globs', '全部文件')}`")
    parts.append(f"- 说明：{meta.get('description', '')}\n")
    parts.append(body + "\n")

OUT.write_text("\n".join(parts), encoding="utf-8")
print(f"已生成 {OUT.relative_to(ROOT)}，共 {len(RULES)} 份规则")
