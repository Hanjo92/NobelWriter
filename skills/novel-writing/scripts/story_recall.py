#!/usr/bin/env python3
"""Find chapter-bounded story evidence in a selected NobelWriter workspace."""
import argparse
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
import unicodedata
from typing import Optional, Tuple


@dataclass
class Passage:
    kind: str
    path: str
    lines: tuple
    text: str
    start: int = 0
    due: Optional[Tuple[int, int]] = None
    origin: Optional[Tuple[int, int]] = None


def tokens(text):
    for word in re.findall(r"[가-힣]+|[a-z0-9]+|[一-鿿]+", unicodedata.normalize("NFKC", text).lower()):
        yield word
        if len(word) > 2 and not word.isascii():
            yield from (word[i:i + 2] for i in range(len(word) - 1))


def manuscript(path):
    text = path.read_text(encoding="utf-8-sig")
    newlines = [i for i, char in enumerate(text) if char == "\n"]
    for start in range(0, len(text), 300):
        raw = text[start:start + 400]
        excerpt = raw.strip()
        if excerpt:
            first = start + len(raw) - len(raw.lstrip())
            last = first + len(excerpt) - 1
            lines = (1 + bisect_right(newlines, first), 1 + bisect_right(newlines, last))
            yield Passage("원고", str(path), lines, excerpt, first)
        if start + 400 >= len(text):
            break


# Accept unambiguous chapter labels in the existing four-column ledger tables.
# Arc labels and free-form dates need a person or agent to interpret them.
def chapter_range(value):
    value = value.strip().lower()
    match = re.fullmatch(r"ch\s*(\d+)(?:\s*[~–-]\s*(?:ch\s*)?(\d+))?", value)
    if not match:
        match = re.fullmatch(r"(\d+)\s*(?:화\s*)?(?:[~–-]\s*(\d+)\s*)?화", value)
    if match:
        left, right = int(match[1]), int(match[2] or match[1])
        if 0 < left <= right:
            return left, right


HEADERS = {
    "continuity": ("Range", "Fact", "Status", "Source"),
    "knowledge-state": ("Character", "Knows", "Since", "Notes"),
    "payoff-tracker": ("Setup", "Introduced", "Expected Return", "Status"),
}

# Longer forms come first so ch003-005 and 3~5화 stay single ranges.
DATE = re.compile(r"ch\s*\d+(?:\s*[~–-]\s*(?:ch\s*)?\d+)?|\d+\s*(?:화?\s*[~–-]\s*\d+\s*)?화", re.I)

def ledger_rows(path, kind, through, window, gaps):
    in_table = False
    skipped = 0
    for line_no, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if not line.startswith("|"):
            in_table = False
            if not line.startswith("#"):
                skipped += 1
            continue
        cells = [s.strip() for s in re.split(r"(?<!\\)\|", line.strip("|"))]
        if tuple(cells) == HEADERS[kind] or (kind == "continuity" and cells == ["화", "요약", "상태", "Source"]):
            in_table = True
            continue
        if all(re.fullmatch(r":?-+:?", c) for c in cells):
            continue
        if not in_table or len(cells) != 4:
            skipped += 1
            continue
        a, b, c, _ = cells
        anchor = {"continuity": a, "knowledge-state": c, "payoff-tracker": b}[kind]
        origin = chapter_range(anchor)
        if not origin:
            skipped += 1
            continue
        if origin[1] > through:
            continue
        # Only project the dated fact / setup. Later notes, status and planned
        # reveal text can share this same row in long-running projects.
        due = None
        if kind == "payoff-tracker":
            for date in DATE.findall(c):
                scheduled = chapter_range(date)
                if scheduled and scheduled[0] <= window[1] and scheduled[1] >= window[0]:
                    due = scheduled
                    break
        if kind == "knowledge-state":
            excerpt = f"{anchor} · {a} · {b}"
        else:
            excerpt = f"{anchor} · {b if kind == 'continuity' else a}"
        if any(int(n) > through for date in DATE.findall(excerpt) for n in re.findall(r"\d+", date)):
            skipped += 1
            continue
        yield Passage(kind, str(path), (line_no, line_no), excerpt, due=due, origin=origin)
    if skipped:
        gaps.append(f"{path}: 자동 판독 범위 밖 {skipped}행")


def ranked(passages, query):
    terms = set(tokens(query))
    # Only query-term postings are needed for a single in-memory lookup.
    df = Counter()
    candidates = []
    total_length = 0
    for p in passages:
        counts = Counter(tokens(p.text))
        length = sum(counts.values())
        total_length += length
        hits = {term: counts[term] for term in sorted(terms.intersection(counts))}
        df.update(hits.keys())
        if hits or p.due:
            candidates.append((p, length, hits))
    count = len(passages)
    mean = total_length / max(1, count) or 1
    scored = []
    for p, length, hits in candidates:
        norm = 1.2 * (0.25 + 0.75 * length / mean)
        score = sum(math.log1p((count - df[t] + 0.5) / (df[t] + 0.5)) * (2.2 * tf / (tf + norm))
                    for t, tf in hits.items())
        scored.append((p, score))
    return sorted(scored, key=lambda item: (not item[0].due, -item[1], item[0].path, item[0].start, item[0].lines))


def chapter_files(series, through, extra_finals):
    finals = Path("drafts/원고")
    chapters = {}
    for path in sorted(finals.glob("*.md")):
        match = re.fullmatch(re.escape(series) + r"-ch(\d+)\.md", path.name)
        if match and 0 < int(match[1]) <= through:
            n = int(match[1])
            if n in chapters:
                raise ValueError(f"{n}화 원고 중복: {chapters[n]} / {path}")
            chapters[n] = path
    for span, filename in extra_finals:
        bounds = chapter_range(span)
        path = Path(filename)
        if not bounds or bounds[1] > through:
            raise ValueError(f"원고 범위가 검색 경계를 벗어났거나 모호합니다: {span}")
        if path.parent != finals or path.suffix != ".md":
            raise ValueError(f"원고 폴더의 인계 파일을 지정하세요: {path}")
        standard = re.fullmatch(r"(.+)-ch(\d+)\.md", path.name)
        if standard:
            actual = int(standard[2])
            if standard[1] != series or bounds != (actual, actual):
                raise ValueError(f"화별 원고의 작품 또는 화 번호 불일치: {path}")
            if path in chapters.values():
                continue
        numbers = range(bounds[0], bounds[1] + 1)
        if path in chapters.values() or any(n in chapters for n in numbers):
            raise ValueError(f"여러 원고가 같은 화를 가리킵니다: {span}")
        chapters.update(dict.fromkeys(numbers, path))
    return chapters


def retrieve(args):
    root = Path.cwd()
    project = Path("projects") / args.series
    if not project.is_dir() or project.resolve() != root / project:
        raise ValueError(f"선택한 작품 런타임을 찾을 수 없음: {project}")
    through = args.chapter if args.mode == "qa" else args.chapter - 1
    gaps, passages = [], []
    chapters = chapter_files(args.series, through, args.final)
    for path in dict.fromkeys(chapters.values()):
        if path.is_symlink() or not path.resolve().is_relative_to(root / "drafts/원고"):
            raise ValueError(f"작품 원고 경로를 확인하세요: {path}")
        passages.extend(manuscript(path))
    if len(chapters) < through:
        gaps.append(f"1~{through}화 중 {len(chapters)}화의 원고 확인. 다른 파일명은 인계 경로에서 확인")
    for kind in HEADERS:
        path = project / "ledger" / (kind + ".md")
        if path.is_file() and path.resolve().is_relative_to(project.resolve()):
            passages.extend(ledger_rows(path, kind, through, (args.chapter, args.end or args.chapter), gaps))
        else:
            gaps.append(f"{path}: 장부를 확인할 수 없음")

    results = ranked(passages, args.query)
    # Reserve the best manuscript hit alongside due/ledger leads, then fill
    # in rank order. Never use score as a measure of narrative certainty.
    first_final = next((item for item in results if item[0].kind == "원고"), None)
    if first_final:
        results.remove(first_final)
        results.insert(0, first_final)
    evidence = []
    used, omitted = 0, 0
    for p, score in results:
        if len(evidence) >= args.limit:
            omitted += 1
            continue
        item = dict(kind=p.kind, path=p.path, lines=p.lines, excerpt=p.text, score=round(score, 3))
        if p.origin:
            item["source_finals"] = list(dict.fromkeys(str(chapters[n]) for n in sorted(chapters)
                                                       if p.origin[0] <= n <= p.origin[1]))
        if p.due:
            item["return_window"] = p.due
        cost = len(json.dumps(item, ensure_ascii=False))
        if used + cost > args.max_chars:
            omitted += 1
            continue
        evidence.append(item)
        used += cost
    if not any(item["kind"] == "원고" for item in evidence):
        gaps.append("원고 발췌 없음. 원문 경로, 별칭 또는 검색 분량 확인")
    return dict(series=args.series, chapter=args.chapter, through=through, evidence=evidence,
                budget=dict(max_chars=args.max_chars, evidence_chars=used, omitted=omitted), gaps=gaps)


def positive(value):
    value = int(value)
    if value < 1:
        raise argparse.ArgumentTypeError("양의 정수를 입력하세요")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--series", required=True, help="projects/ 아래 선택한 작품 폴더명")
    parser.add_argument("--mode", required=True, choices=("plan", "draft", "qa"))
    parser.add_argument("--chapter", type=positive, required=True)
    parser.add_argument("--end", type=positive, help="기획할 배치의 마지막 화. 과거 원고 검색 경계는 첫 화 기준")
    parser.add_argument("--final", nargs=2, action="append", default=[], metavar=("RANGE", "PATH"),
                        help="인계에서 작품과 화 범위를 확인한 비표준 이름의 원고 (예: ch1-3 drafts/원고/opening.md)")
    parser.add_argument("--query", required=True)
    parser.add_argument("--limit", type=positive, default=8)
    parser.add_argument("--max-chars", type=positive, default=4400, help="evidence 항목의 합산 JSON 문자 예산")
    args = parser.parse_args()
    if args.end and (args.mode != "plan" or args.end < args.chapter):
        parser.error("--end는 기획할 배치의 끝 화여야 합니다")
    if args.series in (".", "..", "_template") or Path(args.series).name != args.series or not args.series:
        parser.error("선택한 작품의 폴더명만 입력하세요")
    if not list(tokens(args.query)):
        parser.error("인물, 사물, 사건 등 검색할 단어를 입력하세요")
    try:
        pack = retrieve(args)
    except (OSError, ValueError) as error:
        parser.exit(2, f"{error}\n")
    print(json.dumps(pack, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
