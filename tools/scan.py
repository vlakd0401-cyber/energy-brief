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
    # 경쟁사 수주·투자 공시는 기사가 신년사·시황 기사에 묻혀 키워드 검색으로 안 잡힐 수 있어 dart_sweep()로 따로 확인
    # (12/31 두산퓨얼셀 삼천리이에스 310억×3건 누락 사례)
    "경쟁사": ["효성중공업", "LS일렉트릭", "S-OIL", "한화큐셀", "두산퓨얼셀"],
    "업황·정책": ["정제마진", "변압기 수출", "변압기 관세", "태양광 FEOC", "수소발전 입찰", "청정수소 입찰", "재생에너지 계약시장",
              # 국내 송변전 인허가·특별법 이슈(12/8 동서울변환소 주민투표 부결 누락 사례)
              "변환소 증설", "HVDC 송전",
              # 국내 변압기 수급·한전 발주(12/21~25 한전 154kV 변압기 일괄발주 대량 유찰 누락 사례)
              "한전 변압기"],
    # 미리 정한 키워드에 없는 새 정책·규제를 잡기 위한 넓은 주제 검색(정책·규제 단어가 든 기사만 출력)
    # (12/23 美 에너지부 외국산 전력설비 규제안 누락 사례)
    "주제 스윕(새 정책·규제)": ["미국 에너지부", "미 에너지부 전력망", "전력기기 규제", "변압기 수입", "전력망 장비", "전력기기 관세",
                         "태양광 관세", "태양광 정책", "연료전지 정책", "수소 정책", "정유 규제", "석유화학 규제",
                         "기후에너지환경부 전력", "산업통상부 에너지", "전기요금", "전력시장 개편"],
}
POLICY = re.compile(r"규제|규칙|규정|제안|행정명령|금지|제한|허가|관세|232|301|제재|법안|입법|시행|고시|공고|입찰|보조금|세액공제|발표|개편|조사|의견수렴|가이드라인|정책")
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


TITLES = {}  # 기사 URL → 검색 결과의 제목(발췌문 제외)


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
            if is_title:
                TITLES[u] = re.sub(r"\s*새 창 열림$", "", txt)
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
# 외신·해외 업계지는 영문 사명으로만 나옴(12/30~31 TipRanks·Transformer Magazine HD현대일렉트릭 기사 누락 사례)
OWN_EN_Q = ['"HD Hyundai Electric"', '"Hyundai Oilbank"', '"HD Hyundai Energy Solutions"', '"HD Hyundai Hydrogen"', '"HD Hyundai Chemical"', '"H&L Advanced"']
OWN_EN = re.compile(r"HD Hyundai Electric|Hyundai Electric|Oilbank|HD Hyundai Energy Solutions?|HD Hyundai Hydrogen|HD Hyundai Chemical|H&L Advanced|HD Hyundai", re.I)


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
    # 외신 자사 언급: 영어 구글 뉴스(해외 매체 우선 수집 대상, AUTOMATION.md 4-2)
    intl = {}
    for q in OWN_EN_Q:
        for title, link, src, w in _rss("https://news.google.com/rss/search?hl=en-US&gl=US&ceid=US:en&q=" + urllib.parse.quote(q) + f"%20when:{when}d", since):
            core = re.sub(r"\s+-\s+[^-]+$", "", title)
            if OWN_EN.search(core) and core not in intl:
                intl[core] = (src, link, w)
        time.sleep(1)
    print(f"\n=== 외신 자사 언급(영문 구글 뉴스, {len(intl)}건) ===")
    print("    ※ 국내 매체 영문판(Korea Herald·Businesskorea 등)은 intl: false")
    for core, (src, link, w) in list(intl.items())[:25]:
        print(f"    [{w}] {core[:100]} ({src or '매체 미상'})\n      {link}")
    # 외신 정책 헤드라인: 영어 구글 뉴스에서 정책·규제 단어가 든 제목만(국문 기사보다 하루 빠른 경우가 많음)
    en = {}
    EN_Q = ["Department of Energy grid equipment", "transformer import ban", "bulk-power system", "grid equipment foreign",
            "transformer tariff", "polysilicon tariff", "solar tariff Commerce", "fuel cell data center", "FERC rule transmission",
            "refinery policy", "Section 232 battery"]
    EN_POL = re.compile(r"rule|ban|restrict|tariff|order|propos|bill|law|investigat|Section|FERC|DOE|Energy Department|Commerce|sanction|duty|duties|guidance", re.I)
    for q in EN_Q:
        for title, link, src, w in _rss("https://news.google.com/rss/search?hl=en-US&gl=US&ceid=US:en&q=" + urllib.parse.quote(q) + f"%20when:{when}d", since):
            core = re.sub(r"\s+-\s+[^-]+$", "", title)
            if EN_POL.search(core) and core not in en:
                en[core] = (src, link, w)
        time.sleep(1)
    print(f"\n=== 외신 정책 헤드라인(영문 구글 뉴스, {len(en)}건 중 최대 15건) ===")
    for core, (src, link, w) in list(en.items())[:15]:
        print(f"    [{w}] {core[:100]} ({src or '매체 미상'})\n      {link}")
    print(f"\n=== 교차 점검: 구글·빙 뉴스에만 있는 자사 기사 ({len(found)}건) ===")
    print("    ※ 표시 시각은 참고용. 싣기 전 반드시 원문 기사의 발행(입력) 시각을 직접 확인하고, 기간 밖이면 제외")
    rows = sorted(found.items(), key=lambda r: 0 if PRIORITY.search(r[0]) else 1)
    for core, (src, link, when_) in rows[:25]:
        print(f"    [{when_}] {core[:90]} ({src or '매체 미상'})\n      {link}")


DART_CORPS = ["에이치디현대오일뱅크", "HD현대일렉트릭", "HD현대에너지솔루션", "효성중공업", "엘에스일렉트릭", "두산퓨얼셀",
              "S-Oil", "한화솔루션", "SK이노베이션", "롯데케미칼"]
DART_KEY = re.compile(r"공급계약|신규시설|시설투자|타법인주식|합병|분할|양수|양도|유상증자|소송|영업정지|잠정|신용|생산중단|과징금|자율공시")


def dart_sweep(days):
    """자사·경쟁사 DART 주요 공시(수주·투자·소송·잠정실적). 이미 실린 rcpNo는 제외."""
    try:
        import dart
    except Exception as e:
        print(f"\n=== DART 공시: 모듈 불러오기 실패({e}) ===")
        return
    start = (datetime.date.today() - datetime.timedelta(days=days + 1)).strftime("%Y%m%d")
    known = " ".join((ROOT / "data" / f).read_text() for f in ("issues.json", "coverage.json", "orders.json", "capex.json") if (ROOT / "data" / f).exists())
    print(f"\n=== DART 주요 공시(자사·경쟁사, {start}~) ===")
    for corp in DART_CORPS:
        try:
            rows = dart._list(corp, "", start)
        except Exception:
            print(f"- [{corp}] 조회 실패")
            continue
        for rcp, line in rows:
            if DART_KEY.search(line) and rcp not in known:
                print(f"    {line[:100]}\n      https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcp}")
        time.sleep(0.5)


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
            if group.startswith("주제"):
                rows = [r for r in rows if POLICY.search(r[1])]
            if not rows:
                continue
            # 신용등급·수주·제재 등 핵심 사안을 앞에 두고, 자사는 개수 제한 없이 출력
            rows.sort(key=lambda r: 0 if PRIORITY.search(r[1]) else 1)
            print(f"- [{q}]")
            for u, x in (rows if own else rows[:6]):
                printed.add(u)
                print(f"    {x[:90]}\n      {u}")
    dart_sweep(days)
    if "--no-cross" not in sys.argv:
        crosscheck(days)


if __name__ == "__main__":
    main()
