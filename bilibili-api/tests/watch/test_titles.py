from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from bilibili_api.watch.config import load_config
from bilibili_api.watch.models import ParsedTitle, WatchSample
from bilibili_api.watch.titles import parse_episode

# real uploads of 晓月の诗 (mid 3493112693394137): title, part, page, videos => (name, episode) or None
CASES = [
    ("〖桃源暗鬼 第二季〗第11话", "〖桃源暗鬼 第二季〗第11话", 1, 1, ("桃源暗鬼 第二季", 11)),
    (
        "第10话〖极致软弱千金小姐，不小心答应了精明未婚夫的赌局〗",
        "",
        1,
        1,
        ("极致软弱千金小姐，不小心答应了精明未婚夫的赌局", 10),
    ),
    ("【4K超清/全12话】濒临堕落的魔法师和最强的灾厄一起冲入魔法世界", "1-12", 1, 1, None),
    ("【1080P修复】双生萝莉 全13话（萝莉科幻特摄片）", "", 5, 13, ("双生萝莉", 5)),
    ("【1080P修复】双生萝莉 全13话（萝莉科幻特摄片）", "", 1, 1, None),
    ("【4K超清】超改：比鲁斯 01-09话", "", 1, 1, None),
    ("【4K超清】超改：比鲁斯 01-09话", "", 3, 9, ("超改：比鲁斯", 3)),
    ("【4K超清】恶女不才 1-11话全集", "", 4, 11, ("恶女不才", 4)),
    ("【4K超清】FX战士久留美 第11话", "", 1, 1, ("FX战士久留美", 11)),
    ("【4K超清】转生成为魔剑 第二季 第11话", "", 1, 1, ("转生成为魔剑 第二季", 11)),
    (
        "【4K超清/第10话】乱世千金倪亚‧利斯顿转生为娇弱千金的弑神武人华丽无双录",
        "",
        1,
        1,
        ("乱世千金倪亚‧利斯顿转生为娇弱千金的弑神武人华丽无双录", 10),
    ),
    ("【4K超清】赌股求败 1-10话", "10", 10, 10, ("赌股求败", 10)),
    ("【4K超清】某暗部的少女共栖 第9话 (上)", "", 1, 1, ("某暗部的少女共栖", 9)),
    ("谁能绷住1-10集超长合集", "", 1, 1, None),
]


def sample(title: str, part: str, page: int, videos: int) -> WatchSample:
    return WatchSample("BV1", page, page, part, title, "晓月の诗", "archive", 1400, 1700, videos, 0)


class TitleTests(unittest.TestCase):
    def test_real_uploader_titles(self) -> None:
        config = load_config()
        for title, part, page, videos, expected in CASES:
            with self.subTest(title=title, page=page, videos=videos):
                want = ParsedTitle(*expected) if expected else None
                self.assertEqual(parse_episode(sample(title, part, page, videos), config), want)


if __name__ == "__main__":
    unittest.main()
