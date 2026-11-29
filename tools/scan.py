#!/usr/bin/env python3
"""필수 키워드 점검: 회차마다 놓치기 쉬운 자사·후속 이슈를 네이버 뉴스(최신순)에서 훑습니다.

  python3 tools/scan.py            # 최근 1일
  python3 tools/scan.py --days 3   # 월요일 08시 회차 등 주말 포함

이미 issues.json·coverage.json에 실린 URL은 빼고, 키워드 묶음별로 제목(또는 본문 발췌)과 URL을 출력합니다.
여기 나온 기사도 실을 때는 원문을 열어 발행 시각과 내용을 확인합니다(AUTOMATION.md 4-0).
"""
import json, re, sys, html, time, urllib.request, urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEYWORDS = {
    "자사·자회사(반드시 확인, 컨비온=HD하이드로젠 핀란드 자회사)": ["HD현대오일뱅크", "현대오일뱅크", "H&L어드밴스드", "HD현대케미칼", "HD현대일렉트릭",
                     "HD현대에너지솔루션", "HD하이드로젠", "컨비온", "HD현대 에너지"],
    "후속 팔로우업": ["최고가격제 손실보전", "최고가격제 정산", "정유 담합", "정유사 공정위", "담합 재판 정유",
                 "석유화학 사업재편", "NCC 감축"],
    "경쟁사": ["효성중공업", "LS일렉트릭", "S-OIL", "한화큐셀", "두산퓨얼셀"],
    "업황·정책": ["정제마진", "변압기 수출", "변압기 관세", "태양광 FEOC", "수소발전 입찰", "청정수소 입찰", "재생에너지 계약시장"],
}
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


def known_urls():
    s = set()
    for f in ["issues.json", "coverage.json"]:
        try:
            for line in (ROOT / "data" / f).read_text().splitlines():
                for u in re.findall(r'"url":\s*"([^"]+)"', line):
                    s.add(u.split("?")[0].rstrip("/"))
        except FileNotFoundError:
            pass
    return s


def search(q, days):
    url = ("https://search.naver.com/search.naver?where=news&sort=1&nso=so:dd,p:%dd&query=" % days) + urllib.parse.quote(q)
    for _ in range(3):
        try:
            t = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20).read().decode("utf-8", "ignore")
            break
        except Exception:
            time.sleep(3)
    else:
        return None
    out = {}
    for m in re.finditer(r'<a\b[^>]*href="(https?://[^"]+)"[^>]*>(.*?)</a>', t, re.S):
        u = html.unescape(m.group(1))
        if "naver" in u or "pstatic" in u or not re.search(r"\d{5,}|articleView|/article/|/view/", u):
            continue
        txt = html.unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
        if len(txt) > len(out.get(u, "")):
            out[u] = txt
    return out


def main():
    days = int(sys.argv[sys.argv.index("--days") + 1]) if "--days" in sys.argv else 1
    seen = known_urls()
    printed = set()
    for group, kws in KEYWORDS.items():
        print(f"\n=== {group} (최근 {days}일) ===")
        for q in kws:
            res = search(q, days)
            time.sleep(1.5)
            if res is None:
                print(f"- [{q}] 검색 실패(나중에 다시 확인)")
                continue
            rows = [(u, x) for u, x in res.items() if u.split("?")[0].rstrip("/") not in seen and u not in printed]
            if not rows:
                continue
            print(f"- [{q}]")
            for u, x in rows[:6]:
                printed.add(u)
                print(f"    {x[:90]}\n      {u}")


if __name__ == "__main__":
    main()
