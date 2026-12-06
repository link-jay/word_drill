#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""背单词终端小应用（题库：英语核心 50 词根词缀）

用法：
    python3 word_drill.py                 # 普通模式：duc / duct 这类变体一起出题
    python3 word_drill.py --split         # 拆分模式：每个变体单独出题（短写 -p）
    python3 word_drill.py --split -m 7    # 拆分模式 + 把「熟知」门槛改成 7 连对
    python3 word_drill.py -o root         # 只背词根（不掺前缀、后缀）
    python3 word_drill.py -o affix        # 只背前缀 + 后缀
    python3 word_drill.py -o prefix       # 只背前缀（-o suffix 则只背后缀）
    python3 word_drill.py -o affix -p     # 范围 + 拆分一起用（-o 与 -p 互不干扰，可任意组合）

    -o（范围）与 -p（拆分模式）是两个独立开关，不互斥，可以同时给：
        -o affix -p        -p -o affix        -op affix        --only affix --split
    以上几种写法等价；启动横幅里的「题库范围 / 出题模式」就是它们实际生效的结果。

按键（不用回车）：
    第一屏只出题面（词条），自测一下再按一个键：
        空格 / 任意键  显示释义（含义 + 例词），进入第二屏
        s  查看统计          v  切换「拆分模式」
        t  切换「题库范围」（全部 → 词根 → 前缀+后缀）      q  退出
        R  清空全部记忆记录（还要再按 y 确认）

    第二屏看过释义后判断自己认识与否：
        y  认识     -> 记一次 '#'（连对 +1）
        f  模糊     -> 记一次 '~'（连对 -1，不清零）
        n  不认识   -> 记一次 '*'（连对清零）
        s  查看统计          R  清空全部记忆记录（还要再按 y 确认）      q  退出

规则：
    * 记分只在「看过释义之后」的那一屏进行：先自测、再看答案、再评分，
      避免还没看到释义就先给自己打分
    * 记忆情况全部写进同目录下的 progress.json（自动生成，与题库分离，原子写入）
    * 清空记忆（启动参数 -r / 运行中按 R）会先把旧 progress.json 备份成
      progress.bak-年月日-时分秒.json，备份成功后才写入空记录；
      备份失败就放弃清空，绝不静默覆盖
    * 题库范围（-o 参数 / 运行中按 t）只决定「出哪些题」：全部 / 词根 / 前缀 + 后缀 /
      前缀 / 后缀，依据题库里每条的 type 字段。进度仍按词条 id 记录，换回别的范围时
      原来的记忆（连对、忘记次数、是否熟知）一条不少
    * 出现概率按记忆情况动态变化：

          权重 = (1 + 2*忘记 + 1*模糊 + 6*最近失误) / (1 + 连续记住)

      其中「最近失误」= 最近几次作答里忘记 / 模糊的加权分 × 时间衰减：
         - 越靠近现在的失误算得越重（往前逐次折半），最多回看最近 4 次作答
         - 忘记算 1 分，模糊算 0.5 分，记住算 0 分
         - 再乘时间衰减：距今 0 小时 = 1.0 倍，每过 12 小时折一半（半衰期）
      所以「刚忘的词」会立刻被顶到池子最前面，隔了几天没再错，加成自然消失，
      只剩累计次数（2*忘记）在起作用 —— 长短期两条腿。
    * 连续记住 N 次（默认 5，见 MASTER_STREAK / -m 参数）→ 标记为「熟知」，之后不再出现
    * 历史流水：'#' 记住 / '~' 模糊 / '*' 忘记
    * 拆分模式下各变体共用一条记忆记录（duc 与 duct 的作答都算在同一词根上），
      该词条的总出现概率不变（几个变体平分原来的权重）
    * 全程零反馈：评分后不打印任何提示（连对进度、清零、成为「熟知」都不提示），
      只做记录，所有结果统一放到结束小结里一次性反馈
"""

import argparse
import json
import os
import random
import re
import shutil
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
WORDS_FILE = BASE_DIR / "words.json"
PROGRESS_FILE = BASE_DIR / "progress.json"
MASTER_STREAK = 5          # 连续记住几次算「熟知」（可用 -m 覆盖）
BAR = "─" * 50

# ---- 题库范围：只背词根 / 只背前缀后缀（依据 words.json 里的 type 字段）----
CATEGORY_NAMES = {
    "all":    "全部（词根 + 前缀 + 后缀）",
    "root":   "只看词根",
    "affix":  "只看前缀 + 后缀",
    "prefix": "只看前缀",
    "suffix": "只看后缀",
}
CATEGORY_TYPES = {         # 范围 -> 允许出现的 type，空元组表示不限
    "all":    (),
    "root":   ("词根",),
    "affix":  ("前缀", "后缀"),
    "prefix": ("前缀",),
    "suffix": ("后缀",),
}
CATEGORY_ALIASES = {       # 命令行 / 手输都可以，大小写与中英文混用都认
    "all": "all", "全部": "all",
    "root": "root", "roots": "root", "词根": "root",
    "affix": "affix", "affixes": "affix", "词缀": "affix", "前缀后缀": "affix",
    "prefix": "prefix", "prefixes": "prefix", "前缀": "prefix",
    "suffix": "suffix", "suffixes": "suffix", "后缀": "suffix",
}
# 运行中按 t 在这几种范围之间循环；更细的「只看前缀 / 只看后缀」用 -o 参数选
CATEGORY_CYCLE = ("all", "root", "affix")

# ---- 权重参数（想调轻重改这里就行）----------------------------------------
FORGET_W = 2.0             # 累计忘记一次的长期贡献
FUZZY_W = 1.0              # 累计模糊一次的长期贡献
SLIP_W = 6.0               # 「最近失误」的最大加成（刚忘完那一刻拿满）
SLIP_TAU_HOURS = 12.0      # 最近失误的半衰期：每过这么久，加成减半
SLIP_SPAN = 4              # 最近失误最多回看最近几次作答

RECORD_TEMPLATE = {
    "streak": 0,        # 当前连续记住次数
    "seen": 0,          # 被抽到次数
    "remember": 0,      # 记住总次数（#）
    "fuzzy": 0,         # 模糊总次数（~）
    "forget": 0,        # 忘记总次数（*）
    "history": "",      # 记忆流水，例如 "##~*##"
    "mastered": False,  # 是否已熟知
    "last": "",         # 最后一次作答时间
}

TIME_FMT = "%Y-%m-%d %H:%M:%S"

# 变体拆分：'duc / duct'、'ad-（ac- / af- / at- 等）'
SPLIT_RE = re.compile(r"\s*/\s*")
PAREN_RE = re.compile(r"[（(]([^）)]*)[）)]")


# ---------------------------------------------------------------- 题库范围
def normalize_category(text):
    """把用户输入的范围写法统一成内部 key，认不出就抛 ValueError。"""
    key = CATEGORY_ALIASES.get(str(text).strip().lower())
    if key is None:
        raise ValueError(text)
    return key


def category_arg(text):
    """给 argparse 用的 -o 取值校验：认得出就返回内部 key，认不出就报清楚的错。"""
    try:
        return normalize_category(text)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"不支持的范围 {text!r}（可用 all / root / affix / prefix / suffix，"
            f"或中文 全部 / 词根 / 词缀 / 前缀后缀 / 前缀 / 后缀）"
        )


def next_category(category):
    """按 t 键时的循环顺序：全部 → 词根 → 前缀+后缀 → 全部……"""
    try:
        idx = CATEGORY_CYCLE.index(category)
    except ValueError:
        return CATEGORY_CYCLE[0]
    return CATEGORY_CYCLE[(idx + 1) % len(CATEGORY_CYCLE)]


def filter_words(words, category):
    """只保留当前范围内的词条；范围是 all（或未知）时原样返回。"""
    types = CATEGORY_TYPES.get(category, ())
    if not types:
        return list(words)
    return [w for w in words if w.get("type") in types]


# ---------------------------------------------------------------- 数据读写
def load_words():
    with open(WORDS_FILE, encoding="utf-8") as f:
        return json.load(f)


def load_progress():
    if not PROGRESS_FILE.exists():
        return {}
    try:
        with open(PROGRESS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        print("！progress.json 读取失败，已按空记录重新开始（旧文件未被删除）")
        return {}


def save_progress(progress):
    tmp = PROGRESS_FILE.with_name(PROGRESS_FILE.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(progress, f, ensure_ascii=False, indent=2, sort_keys=True)
    os.replace(tmp, PROGRESS_FILE)      # 原子替换，中途退出不会写坏记忆文件


def reset_progress(progress):
    """清空全部记忆记录，返回备份文件路径（没有旧文件时返回 None）。

    先备份、再清空：备份过程中出错会直接抛 OSError，
    此时 progress 与磁盘上的旧文件都保持原样，不会出现「备份没了、记录也没了」。
    """
    backup = None
    if PROGRESS_FILE.exists():
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = PROGRESS_FILE.with_name(f"{PROGRESS_FILE.stem}.bak-{stamp}.json")
        shutil.copy2(PROGRESS_FILE, backup)     # 备份失败 -> 抛 OSError，下面不会执行
    progress.clear()
    save_progress(progress)                     # 写入空记录 {}
    return backup


def get_rec(progress, wid):
    """取出某个单词的记忆记录，缺字段自动补齐（老进度文件没有 fuzzy 会自动补 0）。"""
    rec = progress.get(str(wid))
    if not isinstance(rec, dict):
        rec = {}
        progress[str(wid)] = rec
    for key, default in RECORD_TEMPLATE.items():
        rec.setdefault(key, default)
    return rec


# ---------------------------------------------------------------- 变体拆分
def split_variants(word):
    """把一条词条拆成单个变体，如 'duc / duct' -> ['duc', 'duct']。拆不开就原样返回。"""
    text = word.strip()
    chunks = [PAREN_RE.sub(" ", text)] + PAREN_RE.findall(text)
    tokens = []
    for chunk in chunks:
        for tok in SPLIT_RE.split(chunk):
            tok = re.sub(r"等$", "", tok.strip()).strip()
            if tok and tok not in tokens:
                tokens.append(tok)
    return tokens if len(tokens) > 1 else [text]


# ---------------------------------------------------------------- 概率抽取
def slip_score(rec):
    """最近几次作答里的失误分：忘记 1 分、模糊 0.5 分，往前每退一次折半。"""
    score = 0.0
    for k, ch in enumerate(reversed(rec["history"][-SLIP_SPAN:])):
        if ch == "*":
            score += 0.5 ** k
        elif ch == "~":
            score += 0.5 * (0.5 ** k)
    return score


def recency(rec, now=None):
    """时间衰减：刚答完 ≈ 1.0，每过 SLIP_TAU_HOURS 小时折一半。"""
    last = rec.get("last") or ""
    if not last:
        return 0.0
    try:
        t = time.mktime(time.strptime(last, TIME_FMT))
    except (ValueError, OverflowError):
        return 0.0
    now = time.time() if now is None else now
    hours = (now - t) / 3600.0
    if hours <= 0:
        return 1.0
    return 0.5 ** (hours / SLIP_TAU_HOURS)


def weight(rec, now=None):
    """忘得多、模糊多、连对少、且最近刚错过 -> 权重大 -> 更容易出现。

    长期项：忘记 +FORGET_W、模糊 +FUZZY_W、记住 +0（模糊正好夹在「认识」和「忘记」之间）。
    短期项：最近失误 × SLIP_W × 时间衰减，刚忘完那一刻吃满加成，之后按半衰期消退。
    """
    base = 1.0 + FORGET_W * rec["forget"] + FUZZY_W * rec["fuzzy"]
    recent = SLIP_W * slip_score(rec) * recency(rec, now)
    return (base + recent) / (1.0 + rec["streak"])


def build_pool(words, progress, split, category="all"):
    """构造待抽池：元素为 (词条, 本次要显示的文本)。拆分模式下同一词条按变体数平分权重。

    category 决定池子里只放哪类词条（全部 / 词根 / 前缀+后缀 / 前缀 / 后缀）。
    """
    pool = []
    now = time.time()                   # 一次算准，避免同一轮里出现不同时间基准
    for w in filter_words(words, category):
        rec = get_rec(progress, w["id"])
        if rec["mastered"]:
            continue
        labels = split_variants(w["word"]) if split else [w["word"]]
        w_each = weight(rec, now) / len(labels)
        for lab in labels:
            pool.append((w, lab, w_each))
    return pool


def pick_word(pool):
    if not pool:
        return None
    weights = [item[2] for item in pool]
    w, lab, _ = random.choices(pool, weights=weights, k=1)[0]
    return w, lab


# ---------------------------------------------------------------- 键盘输入
def read_key():
    """读一个按键，无需回车；非终端环境退化为读一行。"""
    try:
        if sys.stdin.isatty():
            import termios
            import tty

            fd = sys.stdin.fileno()
            old = termios.tcgetattr(fd)
            try:
                tty.setcbreak(fd)
                return sys.stdin.read(1)
            finally:
                termios.tcsetattr(fd, termios.TCSADRAIN, old)
    except Exception:
        pass
    line = sys.stdin.readline()
    return line[:1] if line else "q"


def ask(prompt):
    sys.stdout.write(prompt)
    sys.stdout.flush()
    return read_key()


# ---------------------------------------------------------------- 清空记忆
def do_reset(progress, session):
    """运行中清空记忆：二次确认 + 备份 + 把本次小结也清零。返回是否真的清空了。"""
    ans = ask("  确认清空全部记忆记录？[y]确认 / 其它键=取消 > ").lower()
    if ans != "y":
        print("  已取消，记忆记录未做任何改动。")
        return False
    try:
        backup = reset_progress(progress)
    except OSError as e:
        print(f"  ！清空失败（备份出错，记忆记录保持原样）：{e}")
        return False

    # 本次小结也归零，避免把清空之前的作答算进结束小结
    session["remember"] = 0
    session["fuzzy"] = 0
    session["forget"] = 0
    session["new_mastered"] = []

    print("  已清空全部记忆记录，从头开始背。")
    if backup:
        print(f"  旧记录已备份为：{backup}")
    return True


# ---------------------------------------------------------------- 显示
def show_word(w, label):
    print()
    print(BAR)
    shown = label if label else w["word"]
    print(f"  [{w['type']}]  {shown}")
    print(BAR)


def reveal(w, label):
    print()                     # 提示行结束后先换行，含义另起一行输出
    if label and label != w["word"]:
        print(f"  所属词条：{w['word']}")
    print(f"  含义：{w['meaning']}")
    print("  例词：")
    for e in w["examples"]:
        print(f"    · {e}")
    print(BAR)


def print_stats(words, progress, split, category="all"):
    scope = filter_words(words, category)
    total = len(scope)
    mastered, studying, untouched = [], [], []
    total_r = total_fz = total_f = 0
    for w in scope:
        rec = get_rec(progress, w["id"])
        total_r += rec["remember"]
        total_fz += rec["fuzzy"]
        total_f += rec["forget"]
        if rec["mastered"]:
            mastered.append(w)
        elif rec["seen"]:
            studying.append((w, rec))
        else:
            untouched.append(w)

    answered = total_r + total_fz + total_f
    acc = (total_r / answered * 100) if answered else 0.0
    fzr = (total_fz / answered * 100) if answered else 0.0

    print()
    print(BAR)
    print(f"  记忆统计（{'拆分' if split else '合并'}模式 · {CATEGORY_NAMES.get(category, '全部')}）")
    print(BAR)
    print(f"  当前范围词条      ：{total} 条（全库 {len(words)} 条）")
    print(f"  熟知(≥{MASTER_STREAK}连对)：{len(mastered)} / {total}")
    print(f"  学习中            ：{len(studying)}")
    print(f"  还没见过          ：{len(untouched)}")
    print(f"  答题总数          ：{answered}  (记住 {total_r} / 模糊 {total_fz} / 忘记 {total_f})")
    print(f"  正确率            ：{acc:.1f}%   模糊率：{fzr:.1f}%")

    if studying:
        now = time.time()
        weakest = sorted(studying, key=lambda x: -weight(x[1], now))[:5]
        print("\n  最需要加强（按出题权重，含最近失误加成）：")
        for w, rec in weakest:
            slip = slip_score(rec) * recency(rec, now)
            mark = "  ← 最近错过" if slip > 0.05 else ""
            print(
                f"    {w['word']:<22} 权重 {weight(rec, now):>6.2f} | "
                f"忘 {rec['forget']} / 模糊 {rec['fuzzy']} / 连对 {rec['streak']}{mark}"
            )

    if mastered:
        print("\n  已熟知：")
        names = [w["word"] for w in mastered]
        for i in range(0, len(names), 3):
            print("    " + "  ".join(f"{n:<22}" for n in names[i:i + 3]))
    print(BAR)


def print_session_summary(session):
    """本次运行的小结：过程一律不提示，答案集中在这里一次性反馈。"""
    n = session["remember"] + session["fuzzy"] + session["forget"]
    print()
    print(BAR)
    if n == 0:
        print("  本次小结：没有作答记录")
        print(BAR)
        return

    acc = session["remember"] / n * 100
    print(f"  本次小结：作答 {n} 题  "
          f"(记住 {session['remember']} / 模糊 {session['fuzzy']} / 忘记 {session['forget']})")
    print(f"  本次正确率：{acc:.1f}%")

    if session["new_mastered"]:
        names = session["new_mastered"]
        print(f"\n  本次新「熟知」{len(names)} 条（连对满 {MASTER_STREAK}）：")
        for i in range(0, len(names), 3):
            print("    " + "  ".join(f"{x:<22}" for x in names[i:i + 3]))
    print(BAR)


def finish(words, progress, split, session, category="all"):
    """统一的收尾：统计 + 本次小结 + 文件位置。所有退出路径都走这里。"""
    print_stats(words, progress, split, category)
    print_session_summary(session)
    print(f"  记录文件：{PROGRESS_FILE}")


# ---------------------------------------------------------------- 主流程
VALUE_SHORT_OPTS = ("-o", "-m")      # 后面要跟一个取值的短选项
FLAG_SHORT_OPTS = ("-p", "-r")       # 只当开关用的短选项


def expand_short_bundles(argv):
    """把 -op / -po 这类合写的短选项拆开，让 -o 与 -p 怎么写都能同时生效。

    只有「- 后面全是已知短选项字母」的 token 才会被拆（-oroot 这种「选项 + 紧跟取值」
    的写法保持原样，仍交给 argparse 自己处理）。拆开后开关排前面、要取值的排后面，
    这样紧跟其后的那个参数正好落在需要取值的选项上。
    """
    known = FLAG_SHORT_OPTS + VALUE_SHORT_OPTS
    out = []
    for tok in argv:
        if tok == "--":
            out.append(tok)
            out.extend(argv[argv.index(tok) + 1:])
            break
        body = tok[1:]
        if (tok.startswith("-") and not tok.startswith("--") and len(body) > 1
                and all("-" + ch in known for ch in body)):
            flags = ["-" + ch for ch in body if "-" + ch in FLAG_SHORT_OPTS]
            vals = ["-" + ch for ch in body if "-" + ch in VALUE_SHORT_OPTS]
            out.extend(flags + vals)
        else:
            out.append(tok)
    return out


def parse_args(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(
        description="背单词 · 核心 50 词根词缀",
        allow_abbrev=False,        # 只认完整写法，免得 -p / -o 被当成别的选项缩写
    )
    ap.add_argument("-p", "--split", dest="split", action="store_true",
                    help="拆分模式：duc / duct 这类变体分开出题（运行中按 v 也可切换）；"
                         "可与 -o 同时使用")
    ap.add_argument("-o", "--only", dest="only", default="all", metavar="范围",
                    type=category_arg,
                    help="只背哪一类：all=全部（默认）/ root=只看词根 / affix=只看前缀+后缀 / "
                         "prefix=只看前缀 / suffix=只看后缀（运行中按 t 也可切换）；"
                         "可与 -p 同时使用")
    ap.add_argument("-m", "--master", type=int, default=MASTER_STREAK,
                    help=f"连续记住几次算「熟知」（默认 {MASTER_STREAK}）")
    ap.add_argument("-r", "--reset", action="store_true",
                    help="启动时清空全部记忆记录，从头再背（旧记录自动备份）")
    return ap.parse_args(expand_short_bundles(argv))


def main(argv=None):
    args = parse_args(argv)
    global MASTER_STREAK
    if args.master >= 1:
        MASTER_STREAK = args.master

    category = args.only        # 已在 parse_args 里校验并归一化（认不出会直接报错退出）
    split = args.split

    try:
        words = load_words()
    except (OSError, json.JSONDecodeError) as e:
        print(f"题库 words.json 读取失败：{e}")
        return 1

    progress = load_progress()

    # ---- 启动即清空（-r / --reset）：先备份再清空，失败则退出，不改动任何记录
    reset_backup = None
    if args.reset:
        try:
            reset_backup = reset_progress(progress)
        except OSError as e:
            print(f"！清空记忆失败（备份出错，记忆记录保持原样）：{e}")
            return 1

    scope = filter_words(words, category)
    mastered_count = sum(1 for w in scope if get_rec(progress, w["id"])["mastered"])

    print(BAR)
    print("  背单词 · 核心 50 词根词缀")
    print(f"  题库 {len(scope)} / {len(words)} 条 · 已熟知 {mastered_count} 条 · "
          f"连续记住 {MASTER_STREAK} 次即熟知")
    print(f"  题库范围：{CATEGORY_NAMES[category]}")
    print(f"  出题模式：{'拆分（每个变体单独出题）' if split else '合并（duc / duct 一起出）'}")
    print("  （-o 与 -p 互不干扰：上面两行就是它们实际生效的结果）")
    print("  流程：先看词自测 → 按空格/任意键看释义 → 再判断认识与否")
    print("  第一屏：空格=看释义  s=统计  v=切换拆分模式  t=切换题库范围  R=清空记忆  q=退出")
    print("  第二屏：y=认识  f=模糊  n=不认识  s=统计  R=清空记忆  q=退出")
    print("  （无需回车；作答过程中不给任何提示，结果见结束小结）")
    print(f"  记忆文件：{PROGRESS_FILE}")
    if args.reset:
        print("  记忆：已清空，从头开始背")
        if reset_backup:
            print(f"  旧记录：已备份为 {reset_backup}")
    print(BAR)

    # 本次运行的记录（只用于结束小结，过程中不显示）
    session = {"remember": 0, "fuzzy": 0, "forget": 0, "new_mastered": []}

    try:
        while True:
            # ---- 抽题：当前范围内抽不出词时给提示，而不是直接结束程序
            while True:
                pool = build_pool(words, progress, split, category)
                picked = pick_word(pool)
                if picked is not None:
                    break
                if category == "all":
                    print("\n  全部词条都已「熟知」，收工！")
                    break
                print(f"\n  当前范围（{CATEGORY_NAMES[category]}）已经没有待背的词条了。")
                raw = ask("  [t]切回「全部」继续  [q]退出 > ")
                if raw.lower() == "q":
                    print("\n  再见，进度已保存。")
                    finish(words, progress, split, session, category)
                    return 0
                category = "all"
                print(f"  题库范围切换为：{CATEGORY_NAMES[category]}")
            if picked is None:
                break

            word, label = picked
            rec = get_rec(progress, word["id"])
            show_word(word, label)

            # ---- 第一屏：只给题面，等一个键才揭示释义（自测用）
            redraw = False
            while True:
                raw = ask("  空格/任意键=看释义  [s]统计 [v]模式 [t]范围 [R]清空 [q]退出 > ")
                key = raw.lower()

                if key == "q":
                    print("\n  再见，进度已保存。")
                    finish(words, progress, split, session, category)
                    return 0
                if key == "s":
                    print_stats(words, progress, split, category)
                    print("\n  继续看这道题：")
                    show_word(word, label)
                    continue
                if key == "v":
                    split = not split
                    print(f"  出题模式切换为：{'拆分（每个变体单独出题）' if split else '合并（一起出）'}")
                    redraw = True
                    break
                if key == "t":
                    category = next_category(category)
                    print(f"  题库范围切换为：{CATEGORY_NAMES[category]}")
                    redraw = True
                    break
                if raw == "R":                 # 大写 R 才触发，避免误按
                    if do_reset(progress, session):
                        redraw = True          # 记忆已清空，重新抽一道题
                        break
                    show_word(word, label)     # 取消了就重画题面，继续这道题
                    continue
                break                     # 其它任意键（空格 / 回车等）→ 揭示释义

            if redraw:
                continue

            reveal(word, label)

            # ---- 第二屏：看过释义之后再判断认识与否，此时才计分
            restart = False
            while True:
                raw = ask("  认识吗？[y]认识 [f]模糊 [n]不认识 [s]统计 [R]清空 [q]退出 > ")
                key = raw.lower()

                if key in ("y", "f", "n"):
                    rec["seen"] += 1
                    rec["last"] = time.strftime(TIME_FMT)
                    break
                if key == "q":
                    print("\n  再见，进度已保存。")
                    finish(words, progress, split, session, category)
                    return 0
                if key == "s":
                    print_stats(words, progress, split, category)
                    print("\n  继续看这道题：")
                    show_word(word, label)
                    reveal(word, label)
                    continue
                if raw == "R":                 # 大写 R 才触发，避免误按
                    if do_reset(progress, session):
                        restart = True         # 记忆已清空，本题作废，回外层重新抽题
                        break
                    show_word(word, label)     # 取消了就把这道题重画一遍
                    reveal(word, label)
                    continue
                print("  （请输入 y / f / n / s / R / q）")

            if restart:
                continue

            # ---- 计分：全过程静默，只在 session 里记账，结束小结统一反馈
            if key == "y":
                rec["remember"] += 1
                rec["history"] += "#"
                rec["streak"] += 1
                session["remember"] += 1
                if rec["streak"] >= MASTER_STREAK and not rec["mastered"]:
                    rec["mastered"] = True
                    session["new_mastered"].append(label or word["word"])
            elif key == "f":
                rec["fuzzy"] += 1
                rec["history"] += "~"
                rec["streak"] = max(0, rec["streak"] - 1)
                session["fuzzy"] += 1
            else:
                rec["forget"] += 1
                rec["history"] += "*"
                rec["streak"] = 0      # 连对清零，同样静默
                session["forget"] += 1

            save_progress(progress)
            # 不打印任何提示，也不等待「按任意键继续」，直接进入下一个

    except (KeyboardInterrupt, EOFError):
        print("\n\n  已中断，进度已保存。")

    finish(words, progress, split, session, category)
    return 0


if __name__ == "__main__":
    sys.exit(main())
