# -*- coding: utf-8 -*-
"""双语检索题出题算法（纯函数，不接触数据库与 Flask）。

输入是出题时点的整份工作区快照（两侧字幕、当前对应表、各段确认状态），
输出是在该快照上一次性配出的题目与统计信息。

出题规则（对应需求）：
1. 只能从「已确认片段」出题；源行在对应表中恰有一条直接对应（度数为 1），
   对应的译文行作为正例。
2. 干扰译文取自与该段「前后紧邻且已确认」的片段：紧邻片段未确认则该侧无候选，
   不会跨过它去找更远的段；候选为相邻段右侧行号范围内的任意一行译文。
3. 若当前对应表已把「同样文字的源文」与「同样文字的干扰译文」配过对
   （按文字比对，行号是否相同、所在段是否确认均不影响），该干扰不能使用。
4. 文字相同的源句最多出一题；文字相同的干扰译文在整套题里最多用一次。
5. 在以上约束下配出数量最多的题（源题与干扰译文的二分图最大基数匹配）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Sequence, Set, Tuple


@dataclass
class QuizQuestion:
    """一道配好的检索题；全部文本均为出题时点快照，后续改稿不影响。"""

    seq: int
    source_seg_no: int
    source_l1_no: int
    source_text: str
    positive_l2_no: int
    positive_text: str
    distractor_seg_no: int
    distractor_l2_no: int
    distractor_text: str


@dataclass
class _Candidate:
    """一条干扰候选（同文多行时保留最小行号作代表）。"""

    text: str
    l2_no: int
    seg_no: int


@dataclass
class _Source:
    """一个合格源行及其全部干扰候选。"""

    l1_no: int
    text: str
    seg_no: int
    positive_l2_no: int
    positive_text: str
    candidates: List[_Candidate]


@dataclass
class QuizBuildResult:
    questions: List[QuizQuestion] = field(default_factory=list)
    stats: Dict[str, int] = field(default_factory=dict)
    reasons: List[str] = field(default_factory=list)


def build_quiz(snapshot: dict) -> QuizBuildResult:
    """根据快照构建一套检索题。

    snapshot 结构：
    {
        "lines1": [str, ...],    # 左侧（源语言）字幕，下标 0 对应第 1 行
        "lines2": [str, ...],    # 右侧（译文）字幕
        "pairs":  [(a, b), ...], # 当前对应表（1 起行号）
        "segments": [            # 分段，按 seg_no 升序
            {"seg_no", "l1_lo", "l1_hi", "l2_lo", "l2_hi", "confirmed": bool},
        ],
    }
    """
    lines1: Sequence[str] = snapshot["lines1"]
    lines2: Sequence[str] = snapshot["lines2"]
    pairs: Sequence[Tuple[int, int]] = snapshot["pairs"]
    segments: Sequence[dict] = snapshot["segments"]

    # ---- 对应表索引 -----------------------------------------------------
    l1_degree: Dict[int, int] = {}
    l1_to_l2: Dict[int, int] = {}
    # 按文字记录对应表已配过的 (源文, 干扰译文) 组合：行号不同、段未确认也算
    paired_texts: Set[Tuple[str, str]] = set()
    for a, b in pairs:
        l1_degree[a] = l1_degree.get(a, 0) + 1
        l1_to_l2[a] = b
        paired_texts.add((lines1[a - 1], lines2[b - 1]))

    # ---- 已确认段（保持段号顺序），紧邻关系只在已确认段之间成立 ----------
    confirmed = [seg for seg in segments if seg.get("confirmed")]
    confirmed_index = {seg["seg_no"]: i for i, seg in enumerate(confirmed)}

    # 每个右侧行号归属的已确认段（段的右侧区间互不重叠）
    # 注：相邻关系直接由已确认段序列的位置决定，该映射预留给后续扩展使用

    # ---- 收集合格源行 ---------------------------------------------------
    seen_source_texts: Set[str] = set()
    sources: List[_Source] = []
    n_dup_source = 0          # 因源文文字重复而跳过的源行数
    n_ineligible_degree = 0   # 直接对应不是恰好一条的源行数
    n_no_distractor = 0       # 没有任何可用干扰的合格源行数

    for seg in confirmed:
        neighbor_segs = _neighbor_segments(confirmed, confirmed_index[seg["seg_no"]])
        for a in range(seg["l1_lo"], seg["l1_hi"] + 1):
            if l1_degree.get(a, 0) != 1:
                n_ineligible_degree += 1
                continue
            source_text = lines1[a - 1]
            if source_text in seen_source_texts:
                # 文字相同的源句最多出一题（先按行号出现者保留）
                n_dup_source += 1
                continue
            seen_source_texts.add(source_text)

            positive_l2 = l1_to_l2[a]
            candidates = _collect_candidates(
                neighbor_segs, source_text, lines2, paired_texts
            )
            if not candidates:
                n_no_distractor += 1
            sources.append(
                _Source(
                    l1_no=a,
                    text=source_text,
                    seg_no=seg["seg_no"],
                    positive_l2_no=positive_l2,
                    positive_text=lines2[positive_l2 - 1],
                    candidates=candidates,
                )
            )

    # ---- 源题 ↔ 干扰译文 二分图最大匹配 ---------------------------------
    # 右侧节点是「干扰译文文字」：文字相同的干扰译文整套题只能用一次。
    distractor_texts: List[str] = []
    distractor_index: Dict[str, int] = {}
    adjacency: List[List[int]] = []
    for src in sources:
        ids: List[int] = []
        for cand in src.candidates:
            d_id = distractor_index.get(cand.text)
            if d_id is None:
                d_id = len(distractor_texts)
                distractor_index[cand.text] = d_id
                distractor_texts.append(cand.text)
            ids.append(d_id)
        adjacency.append(ids)

    assignment = _maximum_matching(adjacency)

    # ---- 物化题目（按源行行号排序编号）----------------------------------
    questions: List[QuizQuestion] = []
    n_unmatched = 0
    for s_id, src in enumerate(sources):
        d_id = assignment.get(s_id)
        if d_id is None:
            n_unmatched += 1
            continue
        chosen_text = distractor_texts[d_id]
        chosen = next(cand for cand in src.candidates if cand.text == chosen_text)
        questions.append(
            QuizQuestion(
                seq=0,  # 下方统一编号
                source_seg_no=src.seg_no,
                source_l1_no=src.l1_no,
                source_text=src.text,
                positive_l2_no=src.positive_l2_no,
                positive_text=src.positive_text,
                distractor_seg_no=chosen.seg_no,
                distractor_l2_no=chosen.l2_no,
                distractor_text=chosen.text,
            )
        )
    questions.sort(key=lambda q: q.source_l1_no)
    for i, q in enumerate(questions, start=1):
        q.seq = i

    stats = {
        "segment_total": len(segments),
        "segment_confirmed": len(confirmed),
        "eligible_sources": len(sources),
        "skipped_duplicate_source": n_dup_source,
        "skipped_ineligible_degree": n_ineligible_degree,
        "sources_without_distractor": n_no_distractor,
        "unmatched_sources": n_unmatched,
        "question_count": len(questions),
    }
    return QuizBuildResult(questions=questions, stats=stats, reasons=[])


def _neighbor_segments(confirmed: Sequence[dict], index: int) -> List[dict]:
    """已确认段序列中位置 index 的前后紧邻段（未确认段已被排除，不会跨越）。"""
    out: List[dict] = []
    if index > 0:
        out.append(confirmed[index - 1])
    if index + 1 < len(confirmed):
        out.append(confirmed[index + 1])
    return out


def _collect_candidates(
    neighbor_segs: Sequence[dict],
    source_text: str,
    lines2: Sequence[str],
    paired_texts: Set[Tuple[str, str]],
) -> List[_Candidate]:
    """汇总相邻已确认段右侧范围内可用的干扰译文（按文字去重）。"""
    by_text: Dict[str, _Candidate] = {}
    for nseg in neighbor_segs:
        for b in range(nseg["l2_lo"], nseg["l2_hi"] + 1):
            text = lines2[b - 1]
            # 规则 3：对应表已按文字把该源文与该译文配过对 -> 不可作干扰
            if (source_text, text) in paired_texts:
                continue
            existing = by_text.get(text)
            if existing is None or b < existing.l2_no:
                by_text[text] = _Candidate(
                    text=text, l2_no=b, seg_no=nseg["seg_no"]
                )
    # 候选稳定按译文行号排序，保证匹配结果可复现
    return sorted(by_text.values(), key=lambda c: c.l2_no)


def _maximum_matching(adjacency: Sequence[Sequence[int]]) -> Dict[int, int]:
    """Kuhn 增广路求二分图最大基数匹配，返回 {源节点 id: 干扰节点 id}。

    源节点按给定顺序、每个源的候选边按 adjacency 中的顺序尝试，
    顺序固定因此同一输入的配题结果完全可复现。
    """
    match_right: Dict[int, int] = {}

    def augment(s_id: int, seen: Set[int]) -> bool:
        for d_id in adjacency[s_id]:
            if d_id in seen:
                continue
            seen.add(d_id)
            owner = match_right.get(d_id)
            if owner is None or augment(owner, seen):
                match_right[d_id] = s_id
                return True
        return False

    for s_id in range(len(adjacency)):
        augment(s_id, set())

    return {s_id: d_id for d_id, s_id in match_right.items()}
