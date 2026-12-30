"""보도자료 확산 추적: 배포 후 어느 매체가 어떤 제목으로 실었는지 모은다.

사용:
  python3 -B tools/spread.py "HD현대일렉트릭 변압기" --days 2
  python3 -B tools/spread.py "HD현대일렉트릭" --days 2 --ref "보도자료 제목" --json
  python3 -B tools/spread.py --auto --days 2      # 자사명별로 같은 날 4곳 이상 비슷한 제목 묶음을 찾아 보여줌

--ref를 주면 그 제목과 비슷한(바이그램 겹침 0.35 이상) 기사만 남긴다.
"""
import argparse
import json
import re
import sys
import urllib.parse
from collections import Counter

sys.path.insert(0, __file__.rsplit("/", 1)[0])
import scan  # noqa: E402

PRESS = {
    "yna.co.kr": "연합뉴스", "news1.kr": "뉴스1", "newsis.com": "뉴시스", "hankyung.com": "한국경제", "mk.co.kr": "매일경제",
    "sedaily.com": "서울경제", "edaily.co.kr": "이데일리", "mt.co.kr": "머니투데이", "asiae.co.kr": "아시아경제", "fnnews.com": "파이낸셜뉴스",
    "heraldcorp.com": "헤럴드경제", "chosun.com": "조선일보", "biz.chosun.com": "조선비즈", "joongang.co.kr": "중앙일보", "donga.com": "동아일보",
    "hani.co.kr": "한겨레", "khan.co.kr": "경향신문", "kmib.co.kr": "국민일보", "seoul.co.kr": "서울신문", "munhwa.com": "문화일보",
    "hankookilbo.com": "한국일보", "segye.com": "세계일보", "etnews.com": "전자신문", "dt.co.kr": "디지털타임스", "ajunews.com": "아주경제",
    "newspim.com": "뉴스핌", "inews24.com": "아이뉴스24", "zdnet.co.kr": "지디넷코리아", "bizwatch.co.kr": "비즈니스워치", "thebell.co.kr": "더벨",
    "electimes.com": "전기신문", "ekn.kr": "에너지경제", "e2news.com": "이투뉴스", "todayenergy.kr": "투데이에너지", "energy-news.co.kr": "에너지신문",
    "gasnews.com": "가스신문", "solartodaymag.com": "솔라투데이", "chemlocus.com": "화학저널", "ytn.co.kr": "YTN", "sbs.co.kr": "SBS",
    "kbs.co.kr": "KBS", "imbc.com": "MBC", "jtbc.co.kr": "JTBC", "mbn.co.kr": "MBN", "sbsbiz.co.kr": "SBS Biz", "wowtv.co.kr": "한국경제TV",
    "businesspost.co.kr": "비즈니스포스트", "ddaily.co.kr": "디지털데일리", "ebn.co.kr": "EBN", "newsway.co.kr": "뉴스웨이", "dailian.co.kr": "데일리안",
    "nocutnews.co.kr": "노컷뉴스", "pressian.com": "프레시안", "mediapen.com": "미디어펜", "viva100.com": "브릿지경제", "metroseoul.co.kr": "메트로신문",
    "sisajournal-e.com": "시사저널e", "ceoscoredaily.com": "CEO스코어데일리", "g-enews.com": "글로벌이코노믹", "kukinews.com": "쿠키뉴스",
}


def press(u):
    h = urllib.parse.urlparse(u).netloc.lower().removeprefix("www.").removeprefix("m.")
    for k, v in PRESS.items():
        if h == k or h.endswith("." + k):
            return v
    return h


def sim(a, b):
    x, y = scan._bigrams(a), scan._bigrams(b)
    return len(x & y) / max(1, min(len(x), len(y)))


def collect(q, days, ref=None):
    res = scan.search(q, days, pages=5) or {}
    rows = []
    seen = set()
    for u, t in res.items():
        t = scan.TITLES.get(u, t)
        p = press(u)
        if ref and sim(t, ref) < 0.35:
            continue
        if (p, t) in seen:
            continue
        seen.add((p, t))
        rows.append({"source": p, "title": t, "url": u})
    return rows


def summarize(rows, ref=None):
    base = ref or (Counter(r["title"] for r in rows).most_common(1)[0][0] if rows else "")
    for r in rows:
        r["note"] = "제목 그대로" if sim(r["title"], base) >= 0.8 else "제목 변형"
    same = sum(r["note"] == "제목 그대로" for r in rows)
    return {"ref": base, "outlets": len({r["source"] for r in rows}), "same": same, "changed": len(rows) - same, "rows": rows}


def auto(days):
    names = ["HD현대오일뱅크", "H&L어드밴스드", "HD현대케미칼", "HD현대일렉트릭", "HD현대에너지솔루션", "HD하이드로젠"]
    found = []
    for n in names:
        res = scan.search(n, days, pages=5) or {}
        items = [(u, scan.TITLES[u]) for u in res if u in scan.TITLES and n.replace("HD", "") in scan.TITLES[u]]
        clusters = []
        for u, t in items:
            for c in clusters:
                if sim(t, c[0][1]) >= 0.45:
                    c.append((u, t))
                    break
            else:
                clusters.append([(u, t)])
        for c in clusters:
            srcs = {press(u) for u, _ in c}
            if len(srcs) >= 4:
                rows = [{"source": press(u), "title": t, "url": u} for u, t in c]
                found.append({"company": n, **summarize(rows)})
    return found


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("q", nargs="?")
    ap.add_argument("--days", type=int, default=2)
    ap.add_argument("--ref")
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    out = auto(a.days) if a.auto else [summarize(collect(a.q, a.days, a.ref), a.ref)]
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return
    for s in out:
        print(f"\n=== {s.get('company', a.q)} · 대표 제목: {s['ref'][:70]}")
        print(f"매체 {s['outlets']}곳 · 제목 그대로 {s['same']} · 제목 변형 {s['changed']}")
        for r in s["rows"]:
            print(f"- [{r['note']}] {r['source']} | {r['title'][:80]} | {r['url']}")


if __name__ == "__main__":
    main()
