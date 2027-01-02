#!/usr/bin/env python3
"""정책 1차 자료 점검: 기사가 나오기 전에 법안·규정·의회 일정·보도자료를 먼저 잡는다.

사용: python3 tools/policy.py [--days 3] [--all]
  --days N : 최근 N일 자료만(기본 3)
  --all    : 이미 본 항목도 다시 표시

확인처(모두 API 키 불필요)
  - 美 하원 본회의 주간 법안(docs.house.gov billsthisweek, 이번 주·다음 주)
  - 美 상원 본회의 활동(senate.gov floor_activity)
  - Congress.gov API 최근 발의·갱신 법안(키는 환경의 네트워크 비밀값으로 프록시가 주입)
  - GovInfo 새 법안 원문 RSS(발의 법안 텍스트가 게시되면 표시)
  - Federal Register 사전공개(public inspection)·정식 게재(DOE·FERC·상무부 BIS/ITA·재무부 IRS·USTR·EPA)
  - 보도자료 목록: 하원 세입위·에너지상무위, 상원 재무위, 백악관 대통령 조치, USTR, DOE, 산업통상부
  - 업계 단체: NEMA, ACP(American Clean Power), FCHEA(수소·연료전지)
이미 본 항목은 data/policy_seen.json 에 저장해 다음 회차에 반복하지 않는다(사이트에는 표시되지 않음).
"""
import datetime as dt, html, json, os, re, subprocess, sys, urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEEN = os.path.join(ROOT, "data", "policy_seen.json")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"

EN = r"transformer|switchgear|electrical steel|\bgrid\b|transmission|permitting|\bFERC\b|45X|48C|45V|\bpower\b|electric|energy|solar|polysilicon|photovoltaic|hydrogen|fuel cell|refiner|petroleum|crude|gasoline|diesel|\boil\b|petrochemical|tariff|section 232|section 301|data center|critical mineral|battery|storage|utility|utilities|nuclear|natural gas|LNG"
KO = r"석유|정유|최고가격|유가|전력|변압기|송전|전력망|수소|연료전지|태양광|재생에너지|석유화학|나프타|관세|통상|에너지|발전|데이터센터|ESS"
EN_RE, KO_RE = re.compile(EN, re.I), re.compile(KO)
# 백악관 법안 서명·팩트시트는 법안명에 에너지 단어가 없을 수 있음(예: BAAJA 서명 팩트시트)
WH_RE = re.compile(EN + r"|Signed into Law|Signs .* (Act|Law)|Affordab|Permit|Tariff|Proclamation|Trade|Imports?|Copper|Steel|Aluminum", re.I)


FAILED = []  # 이번 실행에서 비어 돌아온 페이지(조용한 실패를 드러내기 위해 끝에 출력)


def get(url, t=25):
    # 접속이 간헐적으로 끊기는 사이트가 있어 3회까지 재시도
    for _ in range(5 if ".go.kr" in url else 3):  # 국내 정부 사이트는 접속이 자주 끊겨 재시도를 늘림
        r = subprocess.run(["curl", "-sL", "--max-time", str(t), "-A", UA, url], capture_output=True)
        out = r.stdout.decode("utf-8", "ignore")
        if len(out) > 200:
            return out
        # 결과가 0건인 정상 JSON 응답(예: 연방관보 {"count":0,"results":[]})은 짧아도 실패로 보지 않음
        s = out.strip()
        if s.startswith("{") and s.endswith("}") and '"error"' not in s:
            return out
    FAILED.append(url)
    return out


def clean(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def monday(d):
    return d - dt.timedelta(days=d.weekday())


def house_floor(_days):
    out = []
    today = dt.date.today()
    for m in (monday(today), monday(today) + dt.timedelta(days=7)):
        k = m.strftime("%Y%m%d")
        t = get(f"https://docs.house.gov/billsthisweek/{k}/{k}.xml")
        for num, title in re.findall(r"<legis-num>([^<]+)</legis-num>\s*<floor-text>([^<]+)", t):
            title = clean(title)
            # 주간 상정 법안은 기념·명명 법안만 빼고 전부 보여 준다(법안명에 에너지 단어가 없을 수 있음, 예: BAAJA)
            if not re.search(r"Post Office|Gold Medal|Commemorative|Memorial|Medical Center|Library|designate the facility|Providing for consideration", title, re.I):
                star = "★ " if EN_RE.search(title) or re.search(r"Affordab|Permit|Jobs Act|Tax|Infrastructure|Manufactur|Supply Chain|China", title, re.I) else ""
                out.append(("美 하원 본회의(" + m.strftime("%m/%d") + " 주)", f"{star}{clean(num)} {title}", f"https://docs.house.gov/floor/Default.aspx?date={m.isoformat()}"))
    return out


def senate_floor(_days):
    t = get("https://www.senate.gov/legislative/LIS/floor_activity/floor_activity.xml")
    out = []
    for item in re.findall(r"<(?:activity|item)[^>]*>(.*?)</(?:activity|item)>", t, re.S)[:80]:
        s = clean(item)
        if EN_RE.search(s):
            out.append(("美 상원 본회의", s[:220], "https://www.senate.gov/legislative/floor_activity_pail.htm"))
    return out


def govinfo_bills(days):
    t = get("https://www.govinfo.gov/rss/bills.xml")
    out = []
    lim = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) - dt.timedelta(days=days + 4)  # GPO 게시는 발의보다 늦다
    for title, link, pub in re.findall(r"<item>.*?<title>(.*?)</title>.*?<link>(.*?)</link>.*?<pubDate>(.*?)</pubDate>", t, re.S):
        title = clean(title).replace("\xa0", " ")
        try:
            when = dt.datetime.strptime(pub.strip()[:25], "%a, %d %b %Y %H:%M:%S")
        except ValueError:
            when = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
        if when >= lim and EN_RE.search(title):
            out.append(("GovInfo 새 법안 원문", title, clean(link)))
    return out


def congress_bills(days):
    """Congress.gov API: 최근 갱신된 법안 중 에너지 관련 제목(발의 직후 포착). 키는 프록시가 헤더로 넣어 줌(없으면 건너뜀)."""
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).strftime("%Y-%m-%dT00:00:00Z")
    out = []
    for offset in (0, 250):
        t = get(f"https://api.congress.gov/v3/bill?format=json&limit=250&offset={offset}&sort=updateDate+desc&fromDateTime={since}")
        try:
            j = json.loads(t)
        except ValueError:
            break
        if "error" in j:
            out.append(("Congress.gov", "API 키가 없거나 올바르지 않아 건너뜀(" + j["error"].get("code", "") + ")", "https://api.congress.gov/sign-up/"))
            break
        bills = j.get("bills", [])
        for b in bills:
            title = b.get("title", "")
            if EN_RE.search(title):
                act = (b.get("latestAction") or {})
                num = f"{b.get('type','')}.{b.get('number','')}"
                url = f"https://www.congress.gov/bill/{b.get('congress')}th-congress/{'house' if b.get('originChamber')=='House' else 'senate'}-bill/{b.get('number')}"
                out.append(("Congress.gov 법안", f"{num} {title} — {act.get('actionDate','')} {act.get('text','')[:120]}", url))
        if len(bills) < 250:
            break
    return out


def fr_public_inspection(days):
    """연방관보 사전공개(정식 게재 2~5일 전): 시행 세칙·관세 조치가 기사보다 먼저 나오는 곳."""
    out = []
    for k in range(min(days, 4) + 1):
        day = (dt.date.today() - dt.timedelta(days=k)).isoformat()
        t = get("https://www.federalregister.gov/api/v1/public-inspection-documents.json?conditions%5Bavailable_on%5D=" + day)
        try:
            res = json.loads(t).get("results", [])
        except ValueError:
            continue
        for d in res:
            ags = " ".join(a.get("name", "") for a in d.get("agencies", []))
            title = d.get("title", "")
            if not re.search(r"Energy|Industry and Security|International Trade|Trade Representative|Internal Revenue|Environmental Protection|Executive Office", ags):
                continue
            if re.search(r"transformer|switchgear|electrical steel|grid|transmission|45X|48C|45V|solar|polysilicon|hydrogen|fuel cell|petroleum|refin|tariff|232|301|Harmonized Tariff|Proclamation|critical mineral|battery|interconnection|data center", title, re.I):
                out.append((f"연방관보 사전공개({day}) · {ags[:60]}", title, d.get("html_url") or d.get("pdf_url", "")))
    return out


AGENCIES = ["energy-department", "federal-energy-regulatory-commission", "industry-and-security-bureau",
            "international-trade-administration", "internal-revenue-service", "trade-representative-office-of-united-states",
            "environmental-protection-agency"]


def federal_register(days):
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    q = [("order", "newest"), ("per_page", "100"), ("conditions[publication_date][gte]", since)] + [("conditions[agencies][]", a) for a in AGENCIES]
    t = get("https://www.federalregister.gov/api/v1/documents.json?" + urllib.parse.urlencode(q))
    out = []
    try:
        for d in json.loads(t).get("results", []):
            title = d.get("title", "")
            if re.search(r"transformer|switchgear|electrical steel|grid|transmission|45X|48C|45V|solar|polysilicon|hydrogen|fuel cell|petroleum|refin|tariff|232|301|critical mineral|battery|interconnection|reliability|data center", title, re.I):
                ag = ", ".join(a.get("name", "") for a in d.get("agencies", [])[:2])
                out.append((f"Federal Register · {d.get('type','')} · {ag}", f"{d.get('publication_date','')} {title}", d.get("html_url", "")))
    except ValueError:
        pass
    return out


PAGES = [
    ("하원 세입위(조세)", "https://waysandmeans.house.gov/news/", EN_RE),
    ("하원 에너지상무위", "https://energycommerce.house.gov/news/", EN_RE),
    ("상원 재무위", "https://www.finance.senate.gov/chairmans-news", EN_RE),
    # 232조 포고문 제목은 'Adjust Imports of Copper'처럼 에너지 단어가 없어 WH_RE로 거름(12/31 구리 관세 사례)
    ("백악관 대통령 조치", "https://www.whitehouse.gov/presidential-actions/", WH_RE),
    ("백악관 팩트시트", "https://www.whitehouse.gov/fact-sheets/", WH_RE),
    ("백악관 법안 서명", "https://www.whitehouse.gov/briefings-statements/", WH_RE),
    ("USTR 보도자료", "https://ustr.gov/about-us/policy-offices/press-office/press-releases", EN_RE),
    ("美 에너지부(DOE)", "https://www.energy.gov/newsroom", EN_RE),
    ("NEMA(전기제조업협회)", "https://www.nema.org/news", EN_RE),
    ("ACP(American Clean Power)", "https://cleanpower.org/news/", EN_RE),
    ("FCHEA(수소·연료전지)", "https://www.fchea.org/in-the-news", EN_RE),
    # motie.go.kr은 이 환경에서 접속이 거의 안 되고 motir.go.kr(새 도메인)은 열림
    ("산업통상부 보도자료", "https://www.motir.go.kr/kor/article/ATCL3f49a5a8c", KO_RE),
    # 고시 개정 '행정예고'는 시행 전 의견수렴 단계라 기사보다 먼저 나옴(12/21 최고가격 고시 개정안 사례)
    ("산업통상부 행정예고", "https://www.motir.go.kr/kor/article/ATCLa6723dc7b", KO_RE),
    ("산업통상부 고시·공고", "https://www.motir.go.kr/kor/article/ATCL0c554f816", KO_RE),
]


# 복수형(/articles/ 등)도 기사 주소로 인정: DOE 보도자료가 /articles/라 그동안 전부 누락됐음
ITEM_RE = re.compile(r"/(20\d\d|news|press(-releases?)?|media|statements?|briefings?|articles?|releases?|fact-sheets?|presidential-actions|blogs?|posts?|in-the-news)/|ATCL|bbs|view|seq=", re.I)
NAV_RE = re.compile(r"/(topics|priorities|learning-center|issue-areas|facts|resources|about-us/?$)|careerwebsite|makeitelectric", re.I)


def pages(_days):
    out = []
    for label, url, rx in PAGES:
        t = get(url)
        seen = set()
        for href, text in re.findall(r'<a[^>]+href="([^"#]+)"[^>]*>(.*?)</a>', t, re.S):
            s = clean(text)
            if not ITEM_RE.search(href) or NAV_RE.search(href):
                continue
            if not (20 <= len(s) <= 220) or s in seen or not rx.search(s):
                continue
            seen.add(s)
            out.append((label, s, urllib.parse.urljoin(url, html.unescape(href))))
            if len(seen) >= 8:
                break
    return out


# 정부 원문 직행: 구글 뉴스의 site: 검색으로 정부 사이트 게시물을 수집.
# 국내 정부 사이트는 이 환경에서 직접 접속이 자주 막혀(motie·me·korea.kr) 이 경로가 사실상 유일한 1차 출처 감시.
# 12/23 美 에너지부 BPS 규제안은 이 경로로 12/22 07:15(KST)에 보였음(블룸버그 보도보다 하루 이상 앞섬).
GOV_FEEDS = [
    # (라벨, 검색어, 언어)
    # korea.kr은 전 부처 글이 하루 100건 넘게 올라와 site:korea.kr 한 번으로는 에너지 보도자료가 결과 한도 밖으로 밀림
    # (12/27 석탄발전 로드맵·12/29 분산특구·원전 차액계약 등 seen 기록 없음) → 주제어로 나눠 검색
    ("정책브리핑(정부 보도자료)", "site:korea.kr", "ko"),
    ("정책브리핑 · 전력·재생", "site:korea.kr 전력 OR 재생에너지 OR 전력망 OR 발전소 OR 발전사업", "ko"),
    ("정책브리핑 · 석유·화학", "site:korea.kr 석유 OR 최고가격 OR 석유화학 OR 나프타", "ko"),
    ("정책브리핑 · 수소·통상", "site:korea.kr 수소 OR 통상 OR 태양광 OR 관세 부과", "ko"),
    ("산업통상부", "site:motir.go.kr OR site:motie.go.kr", "ko"),
    ("기후에너지환경부", "site:mcee.go.kr OR site:me.go.kr", "ko"),
    ("기획재정부", "site:moef.go.kr", "ko"),
    ("공정거래위원회", "site:ftc.go.kr", "ko"),
    ("한전·전력거래소·에너지공단", "site:kepco.co.kr OR site:kpx.or.kr OR site:energy.or.kr", "ko"),
    ("국회(의안·보도)", "site:assembly.go.kr OR site:likms.assembly.go.kr", "ko"),
    ("美 에너지부(DOE)", "site:energy.gov", "en"),
    ("美 FERC", "site:ferc.gov", "en"),
    ("美 상무부·BIS·ITA", "site:commerce.gov OR site:bis.gov OR site:bis.doc.gov OR site:trade.gov", "en"),
    ("美 국제무역위(ITC)", "site:usitc.gov", "en"),
    ("美 USTR", "site:ustr.gov", "en"),
    ("美 백악관", "site:whitehouse.gov", "en"),
    ("美 재무부·IRS", "site:treasury.gov OR site:irs.gov", "en"),
    ("美 EPA", "site:epa.gov", "en"),
    ("美 관세국경보호청(CBP)", "site:cbp.gov", "en"),
    # EU 집행위 의견수렴·규정 초안(12/22 그린수소 위임규정 개정 초안을 12/28 기사로야 잡은 사례)
    ("EU 집행위(에너지)", "site:energy.ec.europa.eu OR site:ec.europa.eu/commission/presscorner", "en"),
]
GOV_NOISE = re.compile(r"Site Details|교육시스템|사이버지점|요금조회|채용|합격자|면접|기간제|입찰공고|모집공고|용역|예방정비계획|에너지대전|인사|부고|Careers?|Job|Webinar Registration|Privacy|Accessibility|Financial Statements|Lifespan|Small Business Research", re.I)
# 정부 사이트는 거의 모든 글에 energy가 들어가므로 영문은 더 좁은 정책 단어로 거름
GOV_EN_RE = re.compile(r"transformer|switchgear|\bgrid\b|bulk-power|power system|transmission|interconnection|tariff|section 232|section 301|antidumping|countervailing|safeguard|solar|polysilicon|photovoltaic|hydrogen|fuel cell|refiner|petroleum|crude|gasoline|diesel|data center|Defense Production Act|executive order|proposed rule|final rule|prohibit|foreign|import|battery|critical mineral|45X|48C|45V|FEOC|prohibited foreign", re.I)


def gov_feeds(days):
    import email.utils
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=max(1, days))
    out = []
    for label, q, lang in GOV_FEEDS:
        base = ("https://news.google.com/rss/search?hl=ko&gl=KR&ceid=KR:ko&q=" if lang == "ko"
                else "https://news.google.com/rss/search?hl=en-US&gl=US&ceid=US:en&q=")
        t = get(base + urllib.parse.quote(f"{q} when:{max(1, days)}d"))
        rx = KO_RE if lang == "ko" else GOV_EN_RE
        titles = set()
        for it in re.findall(r"<item>(.*?)</item>", t, re.S):
            ti = re.search(r"<title>(.*?)</title>", it, re.S)
            li = re.search(r"<link>(.*?)</link>", it, re.S)
            pd = re.search(r"<pubDate>(.*?)</pubDate>", it, re.S)
            if not ti:
                continue
            title = re.sub(r"\s+-\s+[^-]+$", "", clean(ti.group(1)))  # 끝의 ' - 기관명' 제거
            when = ""
            if pd:
                try:
                    d = email.utils.parsedate_to_datetime(pd.group(1).strip())
                    if d < since:
                        continue
                    when = d.astimezone(dt.timezone(dt.timedelta(hours=9))).strftime("%m/%d %H:%M KST ")
                except Exception:
                    pass
            if len(title) < 12 or title in titles or GOV_NOISE.search(title) or not rx.search(title):
                continue
            titles.add(title)
            if len(titles) > 10:  # 기관당 최대 10건
                break
            out.append((f"정부 원문 · {label}", when + title, clean(li.group(1)) if li else ""))
    return out


def main():
    days = 3
    if "--days" in sys.argv:
        days = int(sys.argv[sys.argv.index("--days") + 1])
    show_all = "--all" in sys.argv
    try:
        seen = set(json.load(open(SEEN)))
    except Exception:
        seen = set()
    new_seen = set(seen)
    for name, fn in [("의회 일정", house_floor), ("의회 일정", senate_floor), ("새 법안", congress_bills), ("새 법안", govinfo_bills),
                     ("규정·고시", fr_public_inspection), ("규정·고시", federal_register), ("보도자료·업계", pages), ("정부 원문(구글 site: 검색)", gov_feeds)]:
        try:
            rows = fn(days)
        except Exception as e:
            print(f"!! {name} 실패: {e}")
            continue
        fresh = [r for r in rows if show_all or (r[0] + "|" + r[1]) not in seen]
        if fresh:
            print(f"\n=== {name} ===")
            for src, title, url in fresh:
                print(f"- [{src}] {title}\n    {url}")
        for r in rows:
            if not r[1].startswith("API 키"):
                new_seen.add(r[0] + "|" + r[1])
    json.dump(sorted(new_seen)[-3000:], open(SEEN, "w"), ensure_ascii=False, indent=0)
    if FAILED:
        print("\n=== 접속 실패(이번 회차 미확인, 해당 기관 소식은 네이버·구글 뉴스로 보완) ===")
        for u in sorted(set(FAILED)):
            print(f"- {u}")


if __name__ == "__main__":
    main()
