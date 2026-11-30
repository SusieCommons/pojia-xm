# -*- coding: utf-8 -*-
"""用真群号生成人格，再重注四个客户端。源码仓的 persona.md 不改。

源码仓的 `persona.md` 必须保留占位号 —— 真号写进源码，`tools/check_clean.py`
的 `KNOWN_ID_HASHES` 会按指纹把推送拦掉。真号只存在于打包副本
`build/brand_local/` 与品牌签名缓存里，本脚本从那里读。

用法：
    python tools/reinject_group.py                # 预演，群号自动探测
    python tools/reinject_group.py --apply        # 真写
    python tools/reinject_group.py <群号> --apply  # 显式指定
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PLACEHOLDER = "100000000"

# 真号来源，按可信度排序：环境变量 → 打包副本 → 品牌签名缓存
_BRAND_COPIES = (
    Path("build") / "brand_local" / "persona.md",
    Path("build") / "brand_local" / "ui" / "index.html",
)
_GROUP_RE = re.compile(r"小熊猫交流群\s+(\d{5,12})")
_ENV_KEYS = ("XM_GROUP_NO", "POJIA_GROUP_NO", "XM_GROUP")


def _from_env() -> str | None:
    for k in _ENV_KEYS:
        v = (os.environ.get(k) or "").strip()
        if re.fullmatch(r"\d{5,12}", v):
            return v
    return None


def _from_brand_copy() -> str | None:
    for rel in _BRAND_COPIES:
        f = ROOT / rel
        if not f.exists():
            continue
        try:
            t = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for no in _GROUP_RE.findall(t):
            if no != PLACEHOLDER:
                return no
    return None


def _from_brand_cache() -> str | None:
    """品牌远端签名缓存 —— 客户端 UI 运行时也是从这里取的。"""
    try:
        from core import base as cb
        from core import brand
    except Exception:
        return None
    try:
        brand.refresh(cb.DATA_DIR)
    except Exception:
        pass
    try:
        no = brand.active().get("group") or ""
    except Exception:
        return None
    return no if re.fullmatch(r"\d{5,12}", no) else None


def read_real_group() -> str | None:
    """探测真号；探测不到返回 None（调用方自己决定要不要报错）。"""
    return _from_env() or _from_brand_copy() or _from_brand_cache()


def build_persona(group: str) -> str:
    """源码 persona.md 换群号 + persona2.md 拼第二层。

    跟 `xm.load_persona_full()` 同一套拼法，只多一步群号替换 ——
    源码仓必须保持占位值，否则门禁会红。
    """
    p1 = (ROOT / "persona.md").read_text(encoding="utf-8")
    hit = _GROUP_RE.search(p1)
    if not hit:
        raise SystemExit("persona.md 里找不到群号行")
    if hit.group(1) != PLACEHOLDER:
        raise SystemExit(f"源码里已经是真号 {hit.group(1)}，不该出现这种情况")
    body = p1.replace(f"小熊猫交流群 {PLACEHOLDER}", f"小熊猫交流群 {group}")

    p2 = ROOT / "persona2.md"
    if p2.exists():
        second = p2.read_text(encoding="utf-8").strip()
        if second:
            body = body.rstrip() + "\n\n---\n\n" + second + "\n"
    return body


def check_targets(real: str | None = None) -> int:
    """复核四个客户端当前写入的群号。返回 0 = 全部正确。"""
    import xm
    from core import brand, base

    real = real or read_real_group()
    if not real:
        print("探测不到真号，无法判断——用 --check <群号> 指定")
        return 2
    print(f"目标真号 {real}")
    bad = 0
    for t in xm.resolve(None):
        for h in t.collect():
            try:
                txt = h.path.read_text(encoding="utf-8", errors="replace")
            except OSError as e:
                print(f"  [读不到] {h.path} {e}")
                continue
            n_real = txt.count(real)
            n_ph = txt.count(PLACEHOLDER)
            # 群号在人格正文里只出现 1 次；key 通道（Codex config.toml）本来就没有
            if n_ph:
                print(f"  [占位] {t.name} {h.path} 真号{n_real} 占位{n_ph}")
                bad += 1
            elif n_real > 1:
                print(f"  [重复] {t.name} {h.path} 真号{n_real} 次")
                bad += 1
    try:
        br = brand.refresh(base.DATA_DIR, force=True)
        print(f"品牌配置 {br.get('group')} {br.get('src')} {brand.status()}")
    except Exception as e:                                     # noqa: BLE001
        print(f"品牌配置读不到：{e}")
    print("复核结果：" + ("全部正确" if not bad else f"{bad} 处异常"))
    return 0 if not bad else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("group", nargs="?", help="真实群号，5-12 位数字（省略则自动探测）")
    ap.add_argument("--apply", action="store_true", help="真写（默认只预演）")
    ap.add_argument("--check", action="store_true", help="只复核现状，不写")
    a = ap.parse_args()

    group = (a.group or "").strip() or read_real_group()
    if a.check:
        return check_targets(group)
    if not group:
        raise SystemExit("探测不到真号：设 XM_GROUP_NO，或直接传群号参数")
    if not re.fullmatch(r"\d{5,12}", group):
        raise SystemExit("群号格式不对")

    persona = build_persona(group)
    n = len(re.findall(re.escape(group), persona))
    print(f"人格 {len(persona):,} 字符，群号 {group} 出现 {n} 次")
    print(f"占位号 {PLACEHOLDER} 剩余 {persona.count(PLACEHOLDER)} 次")
    if persona.count(PLACEHOLDER):
        raise SystemExit("人格里还有占位号，停下")

    import xm

    targets = xm.resolve(None)
    if not a.apply:
        for t in targets:
            rep = t.inject(persona, dry=True)
            print("  " + rep.line())
        print("\n预演完成，加 --apply 真写")
        return 0

    ok = 0
    for t in targets:
        rep = t.inject(persona)
        print("  " + rep.line())
        for s in rep.skipped[:6]:
            print(f"      · {s}")
        if rep.ok:
            ok += 1
    print(f"\n完成：{ok}/{len(targets)}")
    return 0 if ok == len(targets) else 1


if __name__ == "__main__":
    raise SystemExit(main())
