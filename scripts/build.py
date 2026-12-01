#!/usr/bin/env python3
"""
Quarto教材の漢字に自動ルビを付けてからHTML/PDFをビルドする簡易スクリプト。

使い方:
  python scripts/build.py html
  python scripts/build.py pdf
  python scripts/build.py all

原稿は src/ 以下に置き、このスクリプトは _build_src/ に変換済みコピーを作ります。
原稿ファイル自体は変更しません。
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

try:
    from sudachipy import Dictionary, SplitMode
except ImportError:
    print("SudachiPyがありません。先に pip install -r requirements.txt を実行してください。")
    raise SystemExit(1)

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "_build_src"
IGNORE_DIRS = {".git", ".quarto", "_site", "docs", "_build_src", "__pycache__"}
KANJI_RE = re.compile(r"[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF]")
FENCE_RE = re.compile(r"^(\s*)(```|~~~)")
COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
INLINE_CODE_RE = re.compile(r"`+[^`]*`+")

import os

SKIP_RUBY = os.environ.get("SKIP_RUBY", "").lower() in ("1", "true", "yes")

def to_hiragana(text: str) -> str:
    chars = []
    for ch in text:
        code = ord(ch)
        if 0x30A1 <= code <= 0x30F6:
            chars.append(chr(code - 0x60))
        else:
            chars.append(ch)
    return "".join(chars)


def load_overrides(path: Path) -> dict[str, str]:
    # TSV形式: 表記<TAB>よみ。YAML依存を避け、編集しやすくする。
    overrides = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) >= 2:
                overrides[parts[0]] = parts[1]
    return overrides


def ruby_token(token_text: str, reading: str) -> str:
    if SKIP_RUBY:
      return token_text
    # PandocのBracketed Span記法。LuaフィルターがHTML/LaTeXへ変換する。
    escaped_reading = reading.replace('"', "&quot;")
    return f'[{token_text}]{{.ruby data-reading="{escaped_reading}"}}'


TRAILING_KANA_RE = re.compile(r"[\u3040-\u309F\u30A0-\u30FFー]+$")


def split_kanji_and_tail(surface: str, reading: str) -> tuple[str, str, str]:
    """
    表面形から末尾の連続する仮名・長音を取り除き、ルビ対象・ルビ・末尾を返す。
    例: ("介護サービス", "かいごさーびす") -> ("介護", "かいご", "サービス")
        ("食べる", "たべる") -> ("食", "た", "べる")
    """
    m = TRAILING_KANA_RE.search(surface)
    if not m:
        return surface, reading, ""

    tail = m.group(0)
    head = surface[: m.start()]

    # 全体が仮名だけ、または先頭に漢字がない場合は元のまま
    if not head or not KANJI_RE.search(head):
        return surface, reading, ""

    # 読みの末尾が tail と一致しているならその分を削る
    hira_tail = to_hiragana(tail)
    ruby_text = reading
    if reading.endswith(tail):
        ruby_text = reading[: -len(tail)]
    elif reading.endswith(hira_tail):
        ruby_text = reading[: -len(hira_tail)]
    elif len(reading) > len(tail):
        # 長音や表記ゆれで完全一致しない場合でも、末尾の仮名長さを目安に削る
        ruby_text = reading[: -len(tail)]

    if not ruby_text:
        return surface, reading, ""

    return head, ruby_text, tail


def annotate_segment(text: str, tokenizer, overrides: dict[str, str]) -> str:
    out = []
    # SplitMode.A（短単位）を使うと複合語での送り仮名ズレを減らしやすい
    for m in tokenizer.tokenize(text, SplitMode.A):
        surface = m.surface()
        if not KANJI_RE.search(surface):
            out.append(surface)
            continue

        override = overrides.get(surface)
        if override is not None:
            out.append(ruby_token(surface, override))
            continue


        raw = m.reading_form()
        if raw and raw != "*":
            hira_reading = to_hiragana(raw)
            target, ruby_text, tail = split_kanji_and_tail(surface, hira_reading)
            out.append(ruby_token(target, ruby_text) + tail)
        else:
            # 読みが取得できない語は原文のまま残す。後で一覧確認できる。
            out.append(surface)
            print(f"読み未取得: {surface}", file=sys.stderr)
    return "".join(out)


FILL_BLANK_RE = re.compile(r"\[\[.*?\]\]")

HEADING_RE = re.compile(r"^\s{0,3}#{1,6}(\s|$)")

EXISTING_RUBY_RE = re.compile(r"\[[^\]]+\]\{\.ruby[^}]*\}")


def protect_and_annotate_line(
    line: str, tokenizer, overrides: dict[str, str]
) -> str:
    # 見出し行（# 〜 ######）はルビ処理対象外
    if HEADING_RE.match(line):
        return line

    protected: list[str] = []

    def hold(match: re.Match) -> str:
        protected.append(match.group(0))
        return f"QZPROTECTED{len(protected) - 1}XZ"

    # HTMLコメント、インラインコード、[[...]] 穴埋め、既存の {.ruby ...} を保護
    line = COMMENT_RE.sub(hold, line)
    line = INLINE_CODE_RE.sub(hold, line)
    line = FILL_BLANK_RE.sub(hold, line)
    line = EXISTING_RUBY_RE.sub(hold, line)

    # MarkdownリンクのURL・画像パスは処理しないため、リンク先を一時退避
    link_targets: list[str] = []

    def hold_target(match: re.Match) -> str:
        link_targets.append(match.group(0))
        return f"QZTARGET{len(link_targets) - 1}XZ"

    line = re.sub(r"\]\([^)]+\)", lambda m: "]" + hold_target(m), line)

    # Sudachi で自動ルビ付与
    line = annotate_segment(line, tokenizer, overrides)

    # 退避した要素を復元
    for i, value in enumerate(link_targets):
        line = line.replace(f"QZTARGET{i}XZ", value)
    for i, value in enumerate(protected):
        line = line.replace(f"QZPROTECTED{i}XZ", value)

    return line


def process_qmd(source: Path, destination: Path, tokenizer, overrides: dict[str, str]):
    text = source.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    result = []
    in_fence = False
    fence_marker = None

    # YAML front matterは原則そのままにする。
    frontmatter = bool(lines and lines[0].strip() == "---")
    for idx, line in enumerate(lines):
        if frontmatter:
            result.append(line)
            if idx > 0 and line.strip() == "---":
                frontmatter = False
            continue

        fence = FENCE_RE.match(line)
        if fence:
            marker = fence.group(2)
            if not in_fence:
                in_fence, fence_marker = True, marker
            elif marker == fence_marker:
                in_fence, fence_marker = False, None
            result.append(line)
            continue

        if in_fence:
            result.append(line)
        else:
            result.append(protect_and_annotate_line(line, tokenizer, overrides))

    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("".join(result), encoding="utf-8")


def copy_project_files():
    if BUILD.exists():
        shutil.rmtree(BUILD)
    BUILD.mkdir(parents=True)
    for path in ROOT.rglob("*"):
        if any(part in IGNORE_DIRS for part in path.parts):
            continue
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if rel.parts[0] in {"scripts", "dictionaries"}:
            continue
        if path.suffix.lower() == ".qmd":
            continue
        dest = BUILD / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("format", choices=["html", "pdf", "all"], nargs="?", default="html")
    args = parser.parse_args()

    tokenizer = Dictionary().create()
    overrides = load_overrides(ROOT / "dictionaries" / "reading_overrides.tsv")

    copy_project_files()
    for source in ROOT.rglob("*.qmd"):
        if any(part in IGNORE_DIRS for part in source.parts):
            continue
        rel = source.relative_to(ROOT)
        process_qmd(source, BUILD / rel, tokenizer, overrides)

    formats = ["html", "pdf"] if args.format == "all" else [args.format]
    for fmt in formats:
        cmd = ["quarto", "render", "--to", fmt]
        print("実行:", " ".join(cmd))
        subprocess.run(cmd, cwd=BUILD, check=True)


if __name__ == "__main__":
    main()
