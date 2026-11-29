# -*- coding: utf-8 -*-
"""内置样例：同一段节目的中文 / 英文定稿字幕。

样例刻意覆盖出题相关场景：
- 大部分为一对一对应（第 1~7、10 段）；
- 交叉对应 (8↔9, 9↔8) 使两个连通分量顺序反转，被迫合并为同一段，
  该段内的两个源行（左 8、左 9）都恰有一条直接对应，都是合格源行；
- 出题争用演示：确认时若跳过第 7 段（保持未确认），已确认段被切成两截，
  合并段（第 8 段）在已确认序列里的唯一邻居是第 9 段，
  于是左 8、左 9 两道题只能争用第 9 段右侧那句译文作干扰，
  最大匹配下只有一题能配上，另一题落选；之后再确认第 7 段重新出题，
  两题都能配上（旧套题仍保留、仍可下载）。
"""

SAMPLE_L1 = """大家好，欢迎收听本期城市夜谈。
今晚我们聊聊老街的故事。
这条街有上百年历史。
它藏着几代人的回忆。
老茶馆早上五点就开门。
熟客们总坐同一个位置。
后来街道改造，老街陆续搬走。
新招牌挂了起来。
旧招牌却留了下来。
感谢收听，我们下期再见。"""

SAMPLE_L2 = """Hi everyone, welcome to City Night Talk.
Tonight, stories of the old street.
This street is over a hundred years old.
It holds the memories of several generations.
The old teahouse opens at five in the morning.
The regulars keep the same seats.
Later, the old street gradually moved away.
The old signboard was kept behind.
A new signboard was put up.
Thanks for listening. See you next time."""

SAMPLE_PAIRS = """# 每行一对行号：左侧行号  右侧行号（支持逗号、制表符、冒号、箭头、空格分隔）
1, 1
2, 2
3, 3
4, 4
5, 5
6, 6
7, 7
8, 9
9, 8
10, 10"""


def sample_payload() -> dict:
    return {"l1_text": SAMPLE_L1, "l2_text": SAMPLE_L2, "pairs_text": SAMPLE_PAIRS}
