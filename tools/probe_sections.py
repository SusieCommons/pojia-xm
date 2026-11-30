"""定位 system 数组三段内容各自的来源 section。

请求体观察：
    system[0] 35 chars   "You are ZCode, an interactive agent"
    system[1] 1229       "You are an agent working with the user toward their goals"
    system[2] 4721       "Write code that reads like the surrounding code"

本脚本在 zcode.cjs 里找 cli_prefix / identity / harness 这些 injectionTarget 的实际拼装点，
确认 boc 到底喂给哪一段，以及 system 数组的最终构造顺序。
"""
import os
import re

P = os.path.expanduser(r"~/AppData/Local/Programs/ZCode/resources/glm/zcode.cjs")


def ctx(src, i, before=260, after=420):
    return repr(src[max(0, i - before):i + after])


def main():
    src = open(P, encoding="utf-8", errors="replace").read()
    print("size", len(src))

    for needle in [
        'cli_prefix',
        'injectionTarget:"system"',
        'buildCliPrefixSection',
        'u7e',
        'You are ZCode',
        'interactive agent',
        '"# Harness"',
        'identity:',
    ]:
        st = 0
        hits = []
        while True:
            i = src.find(needle, st)
            if i < 0:
                break
            hits.append(i)
            st = i + 1
            if len(hits) >= 10:
                break
        print("\n===== %r  hits=%d" % (needle, len(hits)))
        for i in hits[:4]:
            print("  @", i, ctx(src, i))


if __name__ == "__main__":
    main()