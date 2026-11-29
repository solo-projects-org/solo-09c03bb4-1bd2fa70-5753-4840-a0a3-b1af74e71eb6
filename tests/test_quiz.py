# -*- coding: utf-8 -*-
"""出题算法规则测试 + 出题/下载/快照隔离的端到端测试（标准库 unittest）。"""
import csv
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app, storage  # noqa: E402
from app.quiz import build_quiz  # noqa: E402


def snap(lines1, lines2, pairs, seg_specs):
    """seg_specs: [(seg_no, l1_lo, l1_hi, l2_lo, l2_hi, confirmed), ...]"""
    segments = [
        dict(seg_no=s[0], l1_lo=s[1], l1_hi=s[2], l2_lo=s[3], l2_hi=s[4],
             confirmed=s[5])
        for s in seg_specs
    ]
    return {"lines1": lines1, "lines2": lines2, "pairs": pairs, "segments": segments}


class QuizAlgorithmTests(unittest.TestCase):
    def test_basic_one_to_one_chain_uses_neighbor_only(self):
        l1 = [f"源{i}" for i in range(1, 5)]
        l2 = [f"译{i}" for i in range(1, 5)]
        pairs = [(1, 1), (2, 2), (3, 3), (4, 4)]
        specs = [(1, 1, 1, 1, 1, True), (2, 2, 2, 2, 2, True),
                 (3, 3, 3, 3, 3, True), (4, 4, 4, 4, 4, True)]
        result = build_quiz(snap(l1, l2, pairs, specs))
        self.assertEqual(result.stats["question_count"], 4)
        qs = result.questions
        # 端点源行只有一个邻居；中间源行在两个邻居里取行号更小的候选
        self.assertEqual((qs[0].distractor_l2_no, qs[0].distractor_seg_no), (2, 2))
        self.assertEqual(qs[1].distractor_l2_no, 1)
        self.assertEqual(qs[3].distractor_l2_no, 3)
        # 正例必须是直接对应行
        for q in qs:
            self.assertEqual(q.positive_l2_no, q.source_l1_no)
            self.assertNotEqual(q.positive_l2_no, q.distractor_l2_no)

    def test_unconfirmed_neighbor_blocks_that_side(self):
        l1 = [f"源{i}" for i in range(1, 4)]
        l2 = [f"译{i}" for i in range(1, 4)]
        pairs = [(1, 1), (2, 2), (3, 3)]
        # 段3 未确认：段2 的右侧紧邻不可用，只剩左邻居段1；
        # 端点段1 仍可从段2 取干扰，段3 整体不参与出题
        specs = [(1, 1, 1, 1, 1, True), (2, 2, 2, 2, 2, True),
                 (3, 3, 3, 3, 3, False)]
        result = build_quiz(snap(l1, l2, pairs, specs))
        self.assertEqual(result.stats["eligible_sources"], 2)
        self.assertEqual(result.stats["question_count"], 2)
        q2 = next(q for q in result.questions if q.source_l1_no == 2)
        self.assertEqual(q2.distractor_l2_no, 1)  # 右侧未确认，只能取左侧
        self.assertEqual(result.stats["sources_without_distractor"], 0)

        # 段2 也取消确认：已确认段只剩孤立的段1，没有任何相邻已确认段 -> 无题
        specs[1] = (2, 2, 2, 2, 2, False)
        blocked = build_quiz(snap(l1, l2, pairs, specs))
        self.assertEqual(blocked.stats["question_count"], 0)
        self.assertEqual(blocked.stats["sources_without_distractor"], 1)

        # 全部确认后三题都能出
        specs[1] = (2, 2, 2, 2, 2, True)
        specs[2] = (3, 3, 3, 3, 3, True)
        healed = build_quiz(snap(l1, l2, pairs, specs))
        # 两端点 + 中间共 3 个源、2 个不同干扰文字（译1/译2/译3 各被正例占用外，
        # 可用干扰文字只有译甲与译丙两类）-> 最大匹配 2 题
        self.assertEqual(healed.stats["question_count"], 2)
        self.assertEqual(healed.stats["unmatched_sources"], 1)

    def test_ineligible_source_degree_not_one(self):
        l1 = [f"源{i}" for i in range(1, 4)]
        l2 = [f"译{i}" for i in range(1, 5)]
        # 源行 2 有两条直接对应 -> 不能出题；源行 1、3 可以
        pairs = [(1, 1), (2, 2), (2, 3), (3, 4)]
        specs = [(1, 1, 1, 1, 1, True), (2, 2, 2, 2, 3, True),
                 (3, 3, 3, 4, 4, True)]
        result = build_quiz(snap(l1, l2, pairs, specs))
        self.assertEqual(result.stats["skipped_ineligible_degree"], 1)
        source_nos = {q.source_l1_no for q in result.questions}
        self.assertEqual(source_nos, {1, 3})

    def test_rule_pair_table_excludes_distractor_by_text_even_unconfirmed(self):
        # 第 7 行源文与第 4 行完全相同。被测源行 4 自身度数保持 1 且位于链中间；
        # 通过另一行（行号不同的同文源句）把 (源丁, 译戊) 写进对应表，
        # 译戊按文字就不能再作源行 4 的干扰——哪怕那条配对所在段未确认。
        l1 = ["源甲", "源乙", "源丙", "源丁", "源戊", "源己", "源丁"]
        l2 = ["译甲", "译乙", "译丙", "译丁", "译戊", "译己", "译庚"]
        base_pairs = [(1, 1), (2, 2), (3, 3), (4, 4), (5, 5), (6, 6), (7, 7)]
        all_confirmed = [(i, i, i, i, i, True) for i in range(1, 8)]

        # 先让段5 未确认：源4 的已确认邻居只有段3（译丙）
        specs = [list(s) for s in all_confirmed]
        specs[4][5] = False
        # 同文源句第 7 行另外配了译戊（第 5 行），段5 当前未确认
        pairs = base_pairs + [(7, 5)]
        result_c = build_quiz(snap(l1, l2, pairs, [tuple(s) for s in specs]))
        q4c = next(q for q in result_c.questions if q.source_l1_no == 4)
        self.assertEqual(q4c.distractor_text, "译丙")

        # 再确认段5：译戊虽进入相邻已确认段，但对应表已按文字配过 (源丁,译戊)
        # -> 排除，源4 的候选是译丙/译己，按行号仍取译丙
        specs[4][5] = True
        result_d = build_quiz(snap(l1, l2, pairs, [tuple(s) for s in specs]))
        q4 = next(q for q in result_d.questions if q.source_l1_no == 4)
        self.assertEqual(q4.distractor_text, "译丙")
        self.assertNotIn(
            "译戊",
            [q.distractor_text for q in result_d.questions if q.source_l1_no == 4],
        )

        # 行号不同也排除：第 8 行译文与第 5 行文字相同，配对改指向第 8 行，
        # 且第 8 行所在段未确认
        l2e = l2[:] + ["译戊"]
        pairs_e = base_pairs + [(7, 8)]
        specs_e = [tuple(s) for s in specs] + [(8, 8, 8, 8, 8, False)]
        result_e = build_quiz(snap(l1, l2e, pairs_e, specs_e))
        q4e = next(q for q in result_e.questions if q.source_l1_no == 4)
        self.assertNotEqual(q4e.distractor_text, "译戊")  # 同文即排除，与行号无关
        self.assertEqual(q4e.distractor_text, "译丙")

        # 反证：没有这条额外配对时，译戊对源4 是合法干扰（不会被按文字排除），
        # 这里直接检查配对表排除集合的差异：基线结果里源4 仍能正常出题，
        # 而加了配对后译戊绝不出现
        result_f = build_quiz(snap(l1, l2, base_pairs, [tuple(s) for s in specs]))
        q4f = next(q for q in result_f.questions if q.source_l1_no == 4)
        self.assertIsNotNone(q4f)
        # 基线中译戊至少是某个题的合法干扰（没有规则 3 的排除集合时可达）
        reachable = {q.distractor_text for q in result_f.questions}
        self.assertIn("译戊", reachable)

    def test_duplicate_source_text_only_one_question(self):
        l1 = ["同一句", "同一句", "源丙", "源丁", "源戊"]
        l2 = ["译甲", "译乙", "译丙", "译丁", "译戊"]
        pairs = [(1, 1), (2, 2), (3, 3), (4, 4), (5, 5)]
        specs = [(i, i, i, i, i, True) for i in range(1, 6)]
        result = build_quiz(snap(l1, l2, pairs, specs))
        self.assertEqual(result.stats["skipped_duplicate_source"], 1)
        # 合格源行为 1、3、4、5；但源1 位于端点，唯一邻居的译文（译乙）又是
        # 被跳过的源2 的正例，源1 没有任何候选 -> 实际配出 3 题
        self.assertEqual(result.stats["sources_without_distractor"], 1)
        self.assertEqual(result.stats["question_count"], 3)
        source_nos = [q.source_l1_no for q in result.questions]
        self.assertEqual(source_nos, [3, 4, 5])  # 同文源句只保留先出现的第 1 行

    def test_duplicate_distractor_text_used_once_and_max_matching(self):
        # 合并段含两个合格源行。其左侧紧邻段未确认、右侧只有一个单句邻居时，
        # 两个源行只能争用同一句干扰，最大匹配下合并段只能出 1 题；
        # 链尾再放足够多的段，避免其它源行因结构性 Hall 约束落选。
        l1 = ["源甲", "源乙", "源丙", "源丁", "源戊", "源己"]
        l2 = ["译甲", "译乙", "译丙", "译丁", "译戊", "译己"]
        # (2,3)(3,2) 交叉 -> 源2、源3 同属合并段，各自度数仍为 1
        pairs = [(1, 1), (2, 3), (3, 2), (4, 4), (5, 5), (6, 6)]
        specs = [
            (1, 1, 1, 1, 1, False),   # 未确认屏障：合并段左邻居不可用
            (2, 2, 3, 2, 3, True),    # 合并段（两个合格源行）
            (3, 4, 4, 4, 4, True),    # 合并段在已确认序列里的唯一邻居
            (4, 5, 5, 5, 5, True),
            (5, 6, 6, 6, 6, True),
        ]
        result = build_quiz(snap(l1, l2, pairs, specs))
        # 已确认序列为 [合并段, 段3, 段4, 段5]，合格源行共 5 条（源1 所在段未确认）
        self.assertEqual(result.stats["eligible_sources"], 5)
        # 合并段两个源行的候选都只有译丁 -> 1 条落选，其余源行均可配
        self.assertEqual(result.stats["unmatched_sources"], 1)
        self.assertEqual(result.stats["question_count"], 4)
        merged_qs = [q for q in result.questions if q.source_seg_no == 2]
        self.assertEqual(len(merged_qs), 1)  # 两题争一句干扰，合并段只出一题
        winner = merged_qs[0]
        self.assertEqual(winner.distractor_text, "译丁")  # 唯一可达干扰
        # 同文干扰在整套题里只出现一次
        distractor_texts = [q.distractor_text for q in result.questions]
        self.assertEqual(len(distractor_texts), len(set(distractor_texts)))

        # 屏障段确认后：合并段左侧打通到译甲，两个源行可分别取译甲/译丁，
        # 全部 6 个合格源行都能配上
        specs[0] = (1, 1, 1, 1, 1, True)
        healed = build_quiz(snap(l1, l2, pairs, specs))
        self.assertEqual(healed.stats["eligible_sources"], 6)
        self.assertEqual(healed.stats["question_count"], 6)
        self.assertEqual(healed.stats["unmatched_sources"], 0)
        self.assertEqual(
            len([q for q in healed.questions if q.source_seg_no == 2]), 2
        )

    def test_distractor_can_be_unpaired_line_inside_neighbor_range(self):
        l1 = ["源甲", "源乙"]
        l2 = ["译甲", "未参与对应的译文", "译乙"]
        # 段2 覆盖右 2-3 行，右2 不参与对应但按规则并入段文本，仍可作干扰
        pairs = [(1, 1), (2, 3)]
        specs = [(1, 1, 1, 1, 1, True), (2, 2, 2, 2, 3, True)]
        result = build_quiz(snap(l1, l2, pairs, specs))
        q1 = next(q for q in result.questions if q.source_l1_no == 1)
        # 候选含右2、右3，按行号取右2
        self.assertEqual(q1.distractor_l2_no, 2)
        self.assertEqual(q1.distractor_text, "未参与对应的译文")

    def test_deterministic_output(self):
        l1 = [f"源{i}" for i in range(1, 6)]
        l2 = [f"译{i}" for i in range(1, 6)]
        pairs = [(i, i) for i in range(1, 6)]
        specs = [(i, i, i, i, i, True) for i in range(1, 6)]
        payload = snap(l1, l2, pairs, specs)
        r1 = build_quiz(payload)
        r2 = build_quiz(payload)
        self.assertEqual(
            [(q.source_l1_no, q.distractor_l2_no) for q in r1.questions],
            [(q.source_l1_no, q.distractor_l2_no) for q in r2.questions],
        )


class QuizFlaskFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        self.app = create_app(self.db_path)
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def _load_sample(self):
        return self.client.post("/sample", follow_redirects=True)

    def _confirm(self, seg_id, fingerprint):
        return self.client.post(
            f"/segments/{seg_id}/confirm",
            data={"fingerprint": fingerprint},
            follow_redirects=True,
        )

    def _segments(self):
        conn = storage.get_db(self.db_path)
        try:
            return [dict(r) for r in storage.list_segments(conn)]
        finally:
            conn.close()

    def _quiz_sets(self):
        conn = storage.get_db(self.db_path)
        try:
            return [dict(r) for r in storage.list_quiz_sets(conn)]
        finally:
            conn.close()

    def test_sample_contention_scenario_and_csv(self):
        self._load_sample()
        segs = self._segments()
        self.assertEqual(len(segs), 9)
        # 交叉对应 (8,9)(9,8) 必须合并为同一段，且两个源行度数都为 1
        merged = next(s for s in segs if s["l1_lo"] == 8 and s["l1_hi"] == 9)
        self.assertEqual(merged["l2_lo"], 8)
        self.assertEqual(merged["l2_hi"], 9)
        barrier = next(s for s in segs if s["l1_lo"] == 7)

        # 场景 A：确认除屏障段（左7 所在段）外的全部段
        for seg in segs:
            if seg["id"] != barrier["id"]:
                self._confirm(seg["id"], seg["fingerprint"])

        resp = self.client.post("/quizzes", follow_redirects=False)
        self.assertEqual(resp.status_code, 302)
        set1_url = resp.headers["Location"]
        page = self.client.get(set1_url)
        self.assertEqual(page.status_code, 200)
        sets = self._quiz_sets()
        self.assertEqual(len(sets), 1)
        set1_id = sets[0]["id"]
        # 合并段的两道题争用唯一邻居的一句干扰 -> 整套 8 题，1 个源行落选
        self.assertEqual(sets[0]["question_count"], 8)
        self.assertIn("争用", page.text)  # 生成后跳转的套题页 flash 含争用统计

        # 详情页列出每个句子的行号；合并段中左 8 赢得争用、左 9 落选
        self.assertIn("左第 8 行", page.text)
        self.assertNotIn("左第 9 行", page.text)

        # 下载同一套题的 CSV
        csv_resp = self.client.get(f"/quizzes/{set1_id}/export.csv")
        self.assertEqual(csv_resp.status_code, 200)
        self.assertTrue(csv_resp.data.startswith(b"\xef\xbb\xbf"))
        rows = list(csv.reader(io.StringIO(csv_resp.data.decode("utf-8-sig"))))
        self.assertEqual(rows[0][0], "题号")
        self.assertEqual(len(rows), 9)  # 表头 + 8 题
        # 同文干扰最多用一次
        distractors = [r[6] for r in rows[1:]]
        self.assertEqual(len(distractors), len(set(distractors)))

        # 场景 B：补上屏障段确认后再次出题 -> 10 个合格源行全部配出
        self._confirm(barrier["id"], barrier["fingerprint"])
        resp2 = self.client.post("/quizzes", follow_redirects=False)
        self.assertEqual(resp2.status_code, 302)
        sets = self._quiz_sets()
        self.assertEqual(len(sets), 2)
        self.assertEqual(sets[0]["question_count"], 10)

        # 旧套题页面与 CSV 仍是原来那套（8 题）
        old_csv = self.client.get(f"/quizzes/{set1_id}/export.csv")
        old_rows = list(csv.reader(io.StringIO(old_csv.data.decode("utf-8-sig"))))
        self.assertEqual(len(old_rows), 9)
        old_page = self.client.get(set1_url)
        self.assertIn("共 8 题", old_page.text)

    def test_snapshot_frozen_after_edits(self):
        self._load_sample()
        segs = self._segments()
        for seg in segs:
            self._confirm(seg["id"], seg["fingerprint"])
        self.client.post("/quizzes", follow_redirects=False)
        before = self._quiz_sets()[0]

        # 改稿：整表替换对应关系，确认状态被清空、段重建
        resp = self.client.post(
            "/pairs",
            data={"pairs_text": "1, 1\n2, 2\n3, 3\n"},
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        after = self._quiz_sets()[0]
        # 套题记录与题目快照保持原样
        self.assertEqual(after["id"], before["id"])
        self.assertEqual(after["question_count"], before["question_count"])
        conn = storage.get_db(self.db_path)
        try:
            qrows = storage.list_quiz_questions(conn, before["id"])
        finally:
            conn.close()
        self.assertEqual(len(qrows), before["question_count"])
        self.assertTrue(all(q["source_text"] for q in qrows))

    def test_quiz_requires_confirmed_segments_and_failure_keeps_old_sets(self):
        self._load_sample()
        # 没有任何确认段：出题失败、不产生套题
        resp = self.client.post("/quizzes", follow_redirects=True)
        self.assertIn("还没有已确认片段", resp.text)
        self.assertEqual(self._quiz_sets(), [])

        # 先正常出一套
        segs = self._segments()
        self._confirm(segs[0]["id"], segs[0]["fingerprint"])
        # 只确认一个端点段时没有相邻已确认段 -> 0 题，失败且不写套题
        resp = self.client.post("/quizzes", follow_redirects=True)
        self.assertIn("未能配出任何题目", resp.text)
        self.assertEqual(self._quiz_sets(), [])

        for seg in segs[1:]:
            self._confirm(seg["id"], seg["fingerprint"])
        self.client.post("/quizzes", follow_redirects=False)
        self.assertEqual(len(self._quiz_sets()), 1)

        # 清空对应后再次尝试失败：旧套题保留可下载
        self.client.post(
            "/pairs", data={"pairs_text": "# empty"}, follow_redirects=True
        )
        resp = self.client.post("/quizzes", follow_redirects=True)
        self.assertIn("对应表为空", resp.text)
        sets = self._quiz_sets()
        self.assertEqual(len(sets), 1)
        old_id = sets[0]["id"]
        self.assertEqual(
            self.client.get(f"/quizzes/{old_id}/export.csv").status_code, 200
        )

    def test_confirm_all_and_quiz_404(self):
        self._load_sample()
        resp = self.client.post("/segments/confirm-all", follow_redirects=True)
        self.assertIn("一次性确认全部 9 个", resp.text)
        segs = self._segments()
        self.assertTrue(all(s["confirmed"] for s in segs))

        self.assertEqual(self.client.get("/quizzes/999").status_code, 404)
        self.assertEqual(self.client.get("/quizzes/999/export.csv").status_code, 404)

    def test_reset_clears_quiz_sets(self):
        self._load_sample()
        segs = self._segments()
        for seg in segs:
            self._confirm(seg["id"], seg["fingerprint"])
        self.client.post("/quizzes", follow_redirects=False)
        self.assertEqual(len(self._quiz_sets()), 1)
        self.client.post("/reset", follow_redirects=True)
        self.assertEqual(self._quiz_sets(), [])
        self.assertEqual(self.client.get("/quizzes/1").status_code, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
