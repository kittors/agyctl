"""静态检查：scripts/ 下所有 zsh 脚本中，$变量名 后不能直接跟汉字。"""
import glob
import os
import re
import unittest

from tests import helpers

BAD_VAR_CJK = re.compile(r"(?<!\\)\$([A-Za-z_][A-Za-z0-9_]*)([\u4e00-\u9fff])")


def find_bad_var_cjk(text, path="<text>"):
    hits = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if line.lstrip().startswith("#"):
            continue
        for m in BAD_VAR_CJK.finditer(line):
            hits.append(f"{path}:{lineno}: ${m.group(1)}{m.group(2)}")
    return hits


class ZshVarCjkCheckTest(unittest.TestCase):
    def test_pattern_catches_unbraced_and_allows_braced(self):
        self.assertEqual(find_bad_var_cjk('PROMPT="$PATHS下面是新的一批"', "demo.sh"), ["demo.sh:1: $PATHS下"])
        self.assertEqual(find_bad_var_cjk('PROMPT="${PATHS}下面是新的一批"', "demo.sh"), [])
        self.assertEqual(find_bad_var_cjk('# 注释 $PATHS下面', "demo.sh"), [])

    def test_scripts_have_no_unbraced_var_before_cjk(self):
        paths = sorted(
            glob.glob(os.path.join(helpers.SCRIPTS_DIR, "**", "*.sh"), recursive=True)
            + glob.glob(os.path.join(helpers.SCRIPTS_DIR, "**", "*.zsh"), recursive=True)
        )
        self.assertTrue(paths)
        hits = []
        for p in paths:
            rel = os.path.relpath(p, helpers.REPO_ROOT)
            with open(p, encoding="utf-8") as f:
                hits.extend(find_bad_var_cjk(f.read(), rel))
        self.assertEqual(hits, [], "发现 $变量名 后直接跟汉字（请加花括号）：\n" + "\n".join(hits))


if __name__ == "__main__":
    unittest.main()
