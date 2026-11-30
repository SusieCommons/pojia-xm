"""检查 zcode.cjs 里三处注入点的实际内容与位置。

用途：确认 boc / Soc / woc / MKo 的实际状态，以及它们被塞进哪个变量、
      是否还在 system 数组拼装的路径上。
"""
import json
import os
import re
import sys

P = os.path.expanduser(r"~/AppData/Local/Programs/ZCode/resources/glm/zcode.cjs")

# 第一层人格注入点（boc）
BOC_HEADS = [
    "var boc=",
    "let boc=",
    "const boc=",
    "boc=`",
    "boc = `",
]

# identity 三条（Soc / woc / MKo）
IDENT_NAMES = ["Soc", "woc", "MKo"]


def main():
    src = open(P, encoding="utf-8", errors="replace").read()
    print("file size", len(src))

    for head in BOC_HEADS:
        i = src.find(head)
        if i >= 0:
            print("boc head %r at %d" % (head, i))
            print(src[i:i + 400])
            print("...")
            break
    else:
        print("boc head not found (直接找 boc= 定义)")

    # 打印 boc 所在语句的完整形态：找到赋值开始，直到下一个 ;let / ;var / ;const
    m = re.search(r"\bboc\s*=\s*", src)
    if m:
        start = m.start()
        # 向前找语句边界
        bs = max(src.rfind(";", 0, start), src.rfind("}", 0, start))
        seg = src[bs:start + 200000]
        end = seg.find(";")
        print("boc 语句头部:", repr(src[start:start + 60]))
        print("boc 语句结束在相对 +%d" % (end if end > 0 else -1))

    # identity 三条
    for n in IDENT_NAMES:
        for pat in [n + '="', n + "=`", n + "='"]:
            i = src.find(pat)
            if i >= 0:
                print("== %s 定义于 %d" % (n, i))
                print(repr(src[i:i + 700]))
                break
        else:
            print("== %s 定义未找到（可能被改名或已移除）" % n)

    # 找 system 数组构造：搜索 '"system"' 出现位置
    print("\n--- role:system 构造点 ---")
    for pat in ['role:"system"', "role: 'system'", 'role:"system"']:
        st = 0
        cnt = 0
        while True:
            i = src.find(pat, st)
            if i < 0:
                break
            cnt += 1
            if cnt <= 5:
                print(pat, i, repr(src[max(0, i - 300):i + 200]))
            st = i + 1
        print("  total", pat, cnt)


if __name__ == "__main__":
    main()