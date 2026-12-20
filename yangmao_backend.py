#!/usr/bin/env python3
"""Yangmao Deals backend: multi-source freebie/deal aggregation with value scoring."""
import json, os, re, time, threading, subprocess, html
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BLOCK = ["游戏","免费领取","epic","steam","抽奖","生成视频","视频额度","小模型","试用装","优惠券5元"]
BOOST = ["免费","额度","API","Claude","GPT","Gemini","VPS","服务器","会员","订阅","白嫖","公益站","签到","美元","$"]
DATA = Path(os.environ.get("YANGMAO_DATA", "./data.json"))
PORT = int(os.environ.get("YANGMAO_PORT", "18790"))
REFRESH_SECONDS = int(os.environ.get("YANGMAO_REFRESH", "600"))
state = {"updated": 0, "items": [], "sources": {}}

def score(title):
    t = title.lower()
    if any(b.lower() in t for b in BLOCK): return -1
    s = sum(10 for b in BOOST if b.lower() in t)
    m = re.search(r"\$(\d+)", title)
    if m: s += min(int(m.group(1)), 100)
    return s

def mk(title, url, source, published, sc=None):
    title = html.unescape(re.sub(r"\s+", " ", title or "")).strip()
    if not title or not url: return None
    if sc is None: sc = score(title)
    if sc < 0: return None
    return {"title": title[:200], "url": url, "source": source, "published": published,
            "score": sc, "grade": "必薅" if sc >= 60 else "值得" if sc >= 30 else "可看"}

def curl(url, timeout=25):
    return subprocess.check_output(["curl", "-sL", "--max-time", str(timeout),
                                    "-A", "Mozilla/5.0", url])

def fetch_rss(url, source, min_score=0, cap=20):
    items = []
    root = ET.fromstring(curl(url))
    for it in root.iter("item"):
        title = it.findtext("title") or ""
        sc = score(title)
        if sc < min_score: continue
        m = mk(title, it.findtext("link"), source, it.findtext("pubDate"), sc)
        if m: items.append(m)
    return items[:cap]

def fetch_ping4u():
    h = curl("https://ping4u.cc/deals").decode("utf-8", "ignore")
    seen, items = set(), []
    for url, title in re.findall(r'<a href="(/deals/[^"]+)">([^<]{6,120})', h):
        if url in seen: continue
        seen.add(url)
        pub = None
        mm = re.search(r"x-(\d{10,})", url)
        if mm:
            ts = ((int(mm.group(1)) >> 22) + 1288834974657) / 1000
            pub = time.strftime("%a, %d %b %Y %H:%M:%S +0800", time.localtime(ts))
        m = mk(title, "https://ping4u.cc" + url, "Ping4U", pub)
        if m: items.append(m)
    return items[:15]

def fetch_x():
    # X 原帖经 Ping4U 日报聚合 (每条对应一个 X 帖子, url 含 x-<snowflake>)
    h = curl("https://ping4u.cc/deals/daily", 40).decode("utf-8", "ignore")
    seen, items = set(), []
    for url, raw in re.findall(r'<a href="(/deals/x-[^"]+)"[^>]*>(.*?)</a>', h, re.S):
        title = html.unescape(re.sub(r"<[^>]+>", " ", raw))
        title = re.sub(r"\s+", " ", title).strip()
        if url in seen or len(title) < 8 or title == "阅读正文": continue
        seen.add(url)
        mm = re.search(r"x-(\d{10,})", url)
        pub = None
        if mm:
            ts = ((int(mm.group(1)) >> 22) + 1288834974657) / 1000
            if ts < time.time() - 3 * 86400: continue
            pub = time.strftime("%a, %d %b %Y %H:%M:%S +0800", time.localtime(ts))
        m = mk(title[:120], "https://ping4u.cc" + url, "X", pub)
        if m and m["score"] >= 20: items.append(m)
    items.sort(key=lambda x: -x["score"])
    return items[:15]

def fetch_v2ex():
    data = json.loads(curl("https://www.v2ex.com/api/topics/hot.json"))
    items = []
    for t in data:
        title = t.get("title", "")
        sc = score(title)
        if sc <= 0: continue
        pub = time.strftime("%a, %d %b %Y %H:%M:%S +0800", time.localtime(t.get("created", 0))) if t.get("created") else None
        m = mk(title, t.get("url"), "V2EX", pub, sc)
        if m: items.append(m)
    return items[:15]

def fetch_github_tokens():
    data = json.loads(curl("https://raw.githubusercontent.com/KJAI123/free-ai-tokens/main/deals.json", 40))
    cutoff = time.time() - 7 * 86400
    items = []
    for d in data:
        if d.get("verify_status") != "verified" or not d.get("published"): continue
        va = d.get("verified_at") or ""
        try:
            ts = time.mktime(time.strptime(va, "%Y-%m-%dT%H:%M:%SZ")) - time.timezone
        except Exception:
            continue
        if ts < cutoff: continue
        title = d.get("value") or d.get("provider") or ""
        m = mk(title, d.get("url"), "GitHub开源", va)
        if m: items.append(m)
    items.sort(key=lambda x: -x["score"])
    return items[:15]

def fetch_welfare():
    h = curl("https://wynx1123.github.io/ai-welfare-hub/").decode("utf-8", "ignore")
    gen = re.search(r'"generatedAt":"([^"]+)"', h)
    published = gen.group(1) if gen else None
    items = []
    for chunk in h.split('{"id":"')[1:]:
        name = re.search(r'"name":"([^"]+)"', chunk)
        signup = re.search(r'"signupUrl":"([^"]+)"', chunk)
        hl = re.search(r'"highlights":\["([^"]+)"', chunk)
        if not (name and signup and hl): continue
        title = f"{name.group(1)} 公益站：{hl.group(1)}"
        if "$" not in title: continue
        m = mk(title, signup.group(1), "AI公益站导航", published)
        if m: items.append(m)
    items.sort(key=lambda x: -x["score"])
    return items[:10]

def fetch_vpslu():
    return fetch_rss("https://vpslu.com/feed.xml", "VPS录", 0, 15)

def fetch_openrouter():
    data = json.loads(curl("https://openrouter.ai/api/v1/models", 40)).get("data", [])
    cutoff = time.time() - 14 * 86400
    items = []
    for m in data:
        pr = m.get("pricing") or {}
        try:
            if float(pr.get("prompt", 1)) != 0 or float(pr.get("completion", 1)) != 0: continue
        except Exception:
            continue
        created = m.get("created") or 0
        if created < cutoff: continue
        pub = time.strftime("%a, %d %b %Y %H:%M:%S +0800", time.localtime(created))
        title = f"OpenRouter 免费模型：{m.get('name') or m.get('id')}（{m.get('id')}）免费 API 调用"
        it = mk(title, "https://openrouter.ai/" + (m.get("id") or ""), "OpenRouter", pub, 40)
        if it: items.append(it)
    items.sort(key=lambda x: x["published"], reverse=True)
    return items[:10]

def fetch_github_atom(repo, source):
    root = ET.fromstring(curl(f"https://github.com/{repo}/commits.atom", 30))
    ns = {"a": "http://www.w3.org/2005/Atom"}
    cutoff = time.time() - 7 * 86400
    items = []
    for e in root.findall("a:entry", ns):
        title = (e.findtext("a:title", "", ns) or "").strip()
        upd = e.findtext("a:updated", "", ns) or ""
        link = e.find("a:link", ns)
        url = link.get("href") if link is not None else f"https://github.com/{repo}"
        try:
            ts = time.mktime(time.strptime(upd, "%Y-%m-%dT%H:%M:%SZ")) - time.timezone
        except Exception:
            continue
        if ts < cutoff: continue
        pub = time.strftime("%a, %d %b %Y %H:%M:%S +0800", time.localtime(ts))
        it = mk(f"{source}更新：{title}", url, source, pub, 25)
        if it: items.append(it)
        if len(items) >= 3: break
    return items


FETCHERS = [
    ("LINUX DO福利区", lambda: fetch_rss("https://linux.do/c/welfare/36.rss", "LINUX DO福利区", 0, 25)),
    ("Ping4U", fetch_ping4u),
    ("X", fetch_x),
    ("V2EX", fetch_v2ex),
    ("NodeSeek", lambda: fetch_rss("https://rss.nodeseek.com/", "NodeSeek", 10, 15)),
    ("GitHub开源", fetch_github_tokens),
    ("AI公益站导航", fetch_welfare),
    ("VPS录", fetch_vpslu),
    ("OpenRouter", fetch_openrouter),
    ("薅羊毛情报站", lambda: fetch_github_atom("jiuyuan233/wool-gathering", "薅羊毛情报站")),
    ("白嫖雷达", lambda: fetch_github_atom("ZiChuanLan/freebie-radar", "白嫖雷达")),
    ("AI免费额度数据集", lambda: fetch_github_atom("KJAI123/free-ai-tokens", "AI免费额度数据集")),
    ("免费API中转导航", lambda: fetch_github_atom("liumowan/Free-API", "免费API中转导航")),
    ("永久免费LLM API", lambda: fetch_github_atom("mnfst/awesome-free-llm-apis", "永久免费LLM API")),
    ("云服务免费层", lambda: fetch_github_atom("ripienaar/free-for-dev", "云服务免费层")),
]

def refresh():
    while True:
        items, sources = [], {}
        for name, fn in FETCHERS:
            try:
                got = fn()
                sources[name] = len(got)
                items += got
            except Exception as e:
                sources[name] = f"err: {e}"[:120]
                print(name, "err", e, flush=True)
        seen, dedup = set(), []
        for it in sorted(items, key=lambda x: -x["score"]):
            if it["url"] in seen: continue
            seen.add(it["url"]); dedup.append(it)
        state.update(updated=int(time.time()), items=dedup[:80], sources=sources)
        DATA.parent.mkdir(parents=True, exist_ok=True)
        tmp = DATA.with_suffix(".tmp"); tmp.write_text(json.dumps(state, ensure_ascii=False)); tmp.replace(DATA)
        print("refreshed", len(dedup), sources, flush=True)
        time.sleep(REFRESH_SECONDS)

class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.split("?")[0] not in ("/api/deals", "/"):
            self.send_response(404); self.end_headers(); return
        body = json.dumps(state, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass

if __name__ == "__main__":
    threading.Thread(target=refresh, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
