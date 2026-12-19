#!/usr/bin/env python3
"""필수 키워드 점검: 회차마다 놓치기 쉬운 자사·후속 이슈를 네이버 뉴스(최신순)에서 훑습니다.

  python3 tools/scan.py            # 최근 1일
  python3 tools/scan.py --days 3   # 월요일 08시 회차 등 주말 포함

이미 issues.json·coverage.json에 실린 URL은 빼고, 키워드 묶음별로 제목(또는 본문 발췌)과 URL을 출력합니다.
여기 나온 기사도 실을 때는 원문을 열어 발행 시각과 내용을 확인합니다(AUTOMATION.md 4-0).
"""
import datetime, email.utils, json, re, sys, html, time, urllib.request, urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEYWORDS = {
    "자사(반드시 확인)": ["HD현대오일뱅크", "현대오일뱅크", "H&L어드밴스드", "HD현대케미칼", "HD현대일렉트릭",
                     "HD현대에너지솔루션", "HD하이드로젠", "컨비온", "HD현대 에너지"],
    "후속 팔로우업": ["최고가격제 손실보전", "최고가격제 정산", "정유 담합", "정유사 공정위", "담합 재판 정유",
                 "석유화학 사업재편", "NCC 감축"],
    "경쟁사": ["효성중공업", "LS일렉트릭", "S-OIL", "한화큐셀", "두산퓨얼셀"],
    "업황·정책": ["정제마진", "변압기 수출", "변압기 관세", "태양광 FEOC", "수소발전 입찰", "청정수소 입찰", "재생에너지 계약시장",
              # 국내 송변전 인허가·특별법 이슈(12/8 동서울변환소 주민투표 부결 누락 사례)
              "변환소 증설", "HVDC 송전"],
}
HEAVY_OWN = {"HD현대오일뱅크", "HD현대일렉트릭"}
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


PRIORITY = re.compile(r"신용등급|등급전망|신평|수주|계약|공급|선정|투자 유치|투자유치|과징금|제재|소송|판결|기소|사고|누출|화재|파업|증설|인수|합병|실적|영업이익|목표주가|IPO|상장")


MORE_RE = re.compile(r'https:\\/\\/s\.search\.naver\.com\\/p\\/newssearch\\/\d+\\/api\\/tab\\/more\?[^"]+')


def _get(url):
    for _ in range(3):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20).read().decode("utf-8", "ignore")
        except Exception:
            time.sleep(3)
    return None


def _links(t, out):
    for m in re.finditer(r'<a\b([^>]*)href="(https?://[^"]+)"([^>]*)>(.*?)</a>', t, re.S):
        u = html.unescape(m.group(2))
        is_title = '".tit"' in m.group(1) + m.group(3)  # 검색 결과의 기사 제목 링크
        host = urllib.parse.urlparse(u).netloc
        # 호스트만 검사: 언론사 원문 링크에 utm_source=naver가 붙어 있어 URL 전체로 거르면 기사가 빠짐
        if "naver" in host or "pstatic" in host:
            continue
        if not is_title and not re.search(r"\d{5,}|articleView|/article/|/view/|/20\d\d/\d\d/\d\d/", u):
            continue
        txt = html.unescape(re.sub(r"<[^>]+>", "", m.group(4))).strip()
        if txt:
            ALL_TEXT.append(txt)
        if len(txt) > len(out.get(u, "")):
            out[u] = txt


def search(q, days, pages=1):
    """네이버 뉴스 최신순 검색. pages>1이면 무한스크롤용 more API로 다음 페이지(10건씩)를 이어 받음."""
    url = ("https://search.naver.com/search.naver?where=news&sort=1&nso=so:dd,p:%dd&query=" % days) + urllib.parse.quote(q)
    out = {}
    for attempt in range(3):
        t = _get(url)
        if t is None:
            return None
        _links(t, out)
        # 결과 링크가 0개인데 '검색결과가 없습니다'도 없으면 차단·빈 응답 → 재시도, 끝까지 비면 실패로 보고
        # (12/11 'HD현대에너지솔루션'이 빈 응답으로 조용히 빠져 자사 기사를 놓친 사례)
        if out or "검색결과가 없습니다" in t:
            break
        time.sleep(4 * (attempt + 1))
    else:
        return None
    m = MORE_RE.search(t)
    nxt = json.loads('"' + m.group(0) + '"') if m else None
    for _ in range(pages - 1):
        if not nxt:
            break
        time.sleep(1)
        r = _get(nxt)
        try:
            d = json.loads(r)
        except Exception:
            break
        for c in d.get("collection") or []:
            _links(c.get("html", ""), out)
        nxt = d.get("url")
    return out


ALL_TEXT = []  # 네이버에서 본 제목·발췌(교차 점검 비교용)
OWN_NAMES = re.compile(r"오일뱅크|H&L어드밴스드|HD현대케미칼|HD현대일렉트릭|현대일렉트릭|HD현대에너지솔루션|HD하이드로젠|컨비온")


def _bigrams(x):
    x = re.sub(r"[^0-9A-Za-z가-힣]", "", re.sub(r"<[^>]+>", "", x))
    return {x[i:i + 2] for i in range(len(x) - 1)}


def _known_titles():
    out = []
    for f in ["issues.json", "coverage.json"]:
        try:
            for line in (ROOT / "data" / f).read_text().splitlines():
                out += re.findall(r'"title":\s*"((?:[^"\\]|\\.)*)"', line)
        except FileNotFoundError:
            pass
    return out


def _rss(url, since=None):
    t = _get(url)
    if not t:
        return []
    items = []
    for it in re.findall(r"<item>(.*?)</item>", t, re.S):
        ti = re.search(r"<title>(.*?)</title>", it, re.S)
        li = re.search(r"<link>(.*?)</link>", it, re.S)
        src = re.search(r"<source[^>]*>(.*?)</source>", it, re.S)
        pd = re.search(r"<pubDate>(.*?)</pubDate>", it, re.S)
        when = "발행일 미상"
        if pd:
            try:
                dt = email.utils.parsedate_to_datetime(pd.group(1).strip())
                if since and dt.timestamp() < since:
                    continue
                kst = dt.astimezone(datetime.timezone(datetime.timedelta(hours=9)))
                when = kst.strftime("%m/%d %H:%M KST") + (" 빙 수집시각·부정확" if "bing.com" in url else "")
            except Exception:
                pass
        if li:
            lk = html.unescape(li.group(1)).strip()
            m = re.search(r"[?&]url=([^&]+)", lk)
            if "bing.com" in lk and m:
                li = urllib.parse.unquote(m.group(1))
            else:
                li = lk
        if ti:
            title = html.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", ti.group(1))).strip()
            items.append((title, li or "", html.unescape(src.group(1)) if src else "", when))
    return items


def crosscheck(days):
    """구글·빙 뉴스에서 자사 기사를 따로 모아, 네이버 스캔과 기존 데이터 어디에도 없는 제목만 출력."""
    when = max(1, days + 1)
    since = time.time() - when * 86400
    pool = [_bigrams(x) for x in ALL_TEXT + _known_titles()]
    found = {}
    for q in KEYWORDS["자사(반드시 확인)"]:
        qq = urllib.parse.quote(q)
        for title, link, src, when_ in (_rss(f"https://news.google.com/rss/search?hl=ko&gl=KR&ceid=KR:ko&q={qq}%20when:{when}d", since)
                                 + _rss(f"https://www.bing.com/news/search?format=rss&setlang=ko&cc=KR&q={qq}", since)):
            core = re.sub(r"\s+-\s+[^-]+$", "", title)  # 구글 제목 끝의 ' - 매체명' 제거
            if not OWN_NAMES.search(core):  # 제목에 자사명이 있는 기사만
                continue
            b = _bigrams(core)
            if not b or core in found:
                continue
            if any(len(b & k) / len(b) >= 0.5 for k in pool if k):
                continue
            found[core] = (src or "", link, when_)
            time.sleep(0.3)
        time.sleep(1)
    print(f"\n=== 교차 점검: 구글·빙 뉴스에만 있는 자사 기사 ({len(found)}건) ===")
    print("    ※ 표시 시각은 참고용. 싣기 전 반드시 원문 기사의 발행(입력) 시각을 직접 확인하고, 기간 밖이면 제외")
    rows = sorted(found.items(), key=lambda r: 0 if PRIORITY.search(r[0]) else 1)
    for core, (src, link, when_) in rows[:25]:
        print(f"    [{when_}] {core[:90]} ({src or '매체 미상'})\n      {link}")


def main():
    if "--days" in sys.argv:
        days = int(sys.argv[sys.argv.index("--days") + 1])
    else:
        # 월요일(KST)은 주말 기사까지 자동 포함(12/13 토요일 블로터 HD현대일렉트릭 기사 누락 사례)
        kst = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9)))
        days = 3 if kst.weekday() == 0 else 1
    seen = known_urls()
    printed = set()
    for group, kws in KEYWORDS.items():
        print(f"\n=== {group} (최근 {days}일) ===")
        for q in kws:
            own = group.startswith("자사")
            # 자사는 최대 5페이지(약 50건), 기사량이 많은 핵심 자사는 8페이지(12/16 한스경제 오일뱅크 기사 페이지 한도 누락 사례),
            # 나머지는 2페이지까지
            res = search(q, days, (8 if q in HEAVY_OWN else 5) if own else 2)
            time.sleep(1.5)
            if res is None:
                print(f"- [{q}] 검색 실패(나중에 다시 확인)")
                continue
            rows = [(u, x) for u, x in res.items() if u.split("?")[0].rstrip("/") not in seen and u not in printed]
            if not rows:
                continue
            # 신용등급·수주·제재 등 핵심 사안을 앞에 두고, 자사는 개수 제한 없이 출력
            rows.sort(key=lambda r: 0 if PRIORITY.search(r[1]) else 1)
            print(f"- [{q}]")
            for u, x in (rows if own else rows[:6]):
                printed.add(u)
                print(f"    {x[:90]}\n      {u}")
    if "--no-cross" not in sys.argv:
        crosscheck(days)


if __name__ == "__main__":
    main()
