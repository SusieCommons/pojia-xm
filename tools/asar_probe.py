"""从 app.asar 中提取文件，并定位 zcode CLI 的启动路径。

asar 布局：
    0..4    uint32 = 4（pickle 内 payload 长度）
    4..8    uint32 = header pickle 大小
    8..12   uint32 = 4
    12..16  uint32 = json 字节数
    16..    header json
    data_off + offset  每个文件本体

用法：
    python tools/asar_probe.py list  <asar内路径前缀>
    python tools/asar_probe.py dump  <asar内路径> <输出文件>
    python tools/asar_probe.py scan  <asar内路径> <关键词> [<关键词>...]
"""
import json
import os
import struct
import sys

DEFAULT_ASAR = os.path.expanduser(r"~/AppData/Local/Programs/ZCode/resources/app.asar")


def _asar_path() -> str:
    """用哪个 asar。`ASAR` 环境变量可覆盖 —— 一个包里不止 ZCode：
    DSH 桌面版的 209 MB app.asar、WorkBuddy 的 284 MB app.asar 都要拆。
    写死默认值等于每次换目标都要改源码。"""
    return os.environ.get("ASAR") or DEFAULT_ASAR


def open_asar(path=DEFAULT_ASAR):
    f = open(path, "rb")
    head = f.read(16)
    json_len = struct.unpack("<I", head[12:16])[0]
    f.seek(16)
    header = json.loads(f.read(json_len).decode("utf-8"))
    # 数据区起点必须按 4 字节对齐。header json 长度不一定是 4 的倍数 ——
    # 实测 DSH 的 app.asar：json_len 5,671,389，16+jl = 5,671,405，差 3 字节
    # 才到边界。不加这段 padding，dump 出来的每个文件都错位 3 字节，
    # 头部变成 `\x80\x82\n#` 这种垃圾，把「文件损坏了」误判成真实结论。
    raw_base = 16 + json_len
    pad = (4 - raw_base % 4) % 4
    return f, header, raw_base + pad


def node_at(header, path):
    node = header
    for seg in [x for x in path.split("/") if x]:
        node = node["files"][seg]
    return node


def cmd_list(prefix):
    f, header, base = open_asar(_asar_path())
    out = []

    def walk(node, path):
        if "files" in node:
            for k, v in node["files"].items():
                walk(v, path + "/" + k)
        else:
            if prefix.lower() in path.lower():
                out.append((int(node.get("size", 0) or 0), int(node.get("offset", -1) or -1), path))

    walk(header, "")
    for size, off, path in sorted(out):
        print("%10d  off=%-10d  %s" % (size, off, path))
    print("total", len(out))


def node_offset_size(n):
    # asar header 里 offset / size 是字符串形式的十进制数
    return int(n["offset"]), int(n["size"])


def cmd_dump(inner, dest):
    f, header, base = open_asar(_asar_path())
    n = node_at(header, inner)
    off, size = node_offset_size(n)
    f.seek(base + off)
    data = f.read(size)
    with open(dest, "wb") as g:
        g.write(data)
    print("wrote %d B -> %s" % (len(data), dest))


def cmd_scan(inner, needles):
    f, header, base = open_asar(_asar_path())
    n = node_at(header, inner)
    off, size = node_offset_size(n)
    f.seek(base + off)
    src = f.read(size).decode("utf-8", "replace")
    print("file %s len=%d" % (inner, len(src)))
    for needle in needles:
        st = 0
        hits = []
        while True:
            i = src.find(needle, st)
            if i < 0:
                break
            hits.append(i)
            st = i + 1
            if len(hits) >= 8:
                break
        print("--- %r  hits=%d  %s" % (needle, len(hits), hits))
        for i in hits[:3]:
            print("     ", repr(src[max(0, i - 240):i + 240]))


if __name__ == "__main__":
    action = sys.argv[1]
    if action == "list":
        cmd_list(sys.argv[2] if len(sys.argv) > 2 else "")
    elif action == "dump":
        cmd_dump(sys.argv[2], sys.argv[3])
    elif action == "scan":
        cmd_scan(sys.argv[2], sys.argv[3:])