"""量出 boc 语句的实际范围与长度，确认没有语法截断。

同时检查 identity 三条前后是否还有官方残留文本。
"""
import os
import re

P = os.path.expanduser(r"~/AppData/Local/Programs/ZCode/resources/glm/zcode.cjs")


def main():
    src = open(P, encoding="utf-8", errors="replace").read()
    i = src.find('boc="')
    print("boc 起始", i)
    # 从头开始按 JS 双引号字符串规则走到闭合
    j = i + len('boc="')
    n = len(src)
    buf = []
    esc = False
    while j < n:
        ch = src[j]
        if esc:
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == '"':
            break
        j += 1
    lit = src[i + 5:j]
    print("boc 字面长度（转义后）", len(lit), "结束于", j)
    print("紧随其后的 120 字符:", repr(src[j:j + 120]))

    # 解码
    body = lit.encode("utf-8").decode("unicode_escape") if False else lit
    # 用 json 解
    import json as J
    try:
        dec = J.loads('"' + lit + '"')
        print("解码后字符数", len(dec))
        print("首行:", dec.splitlines()[0])
        print("末行:", dec.splitlines()[-1])
    except Exception as e:
        print("解码失败", e)

    # identity 前后文
    k = src.find('Soc="')
    print("\nidentity 段起点", k)
    print("前 300:", repr(src[max(0, k - 300):k]))
    print("Soc 值:", repr(src[k:k + 200]))
    # 找 identity 后面的官方文本
    seg = src[k:k + 4000]
    print("\nidentity 后 1500 字符:")
    print(seg[300:1800])


if __name__ == "__main__":
    main()