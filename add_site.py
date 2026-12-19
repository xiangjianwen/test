#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
add_site.py — 海阔视界 hikermovie 添加站点辅助工具

用途：输入一个影视站 URL，自动探测其结构（卡片容器 / 海报字段 / 分类 slug /
搜索参数 / 选集容器 / 播放类型），打印诊断报告，并生成可粘贴进
hikermovie.json / hikermovie.js 的代码骨架。

仅做"探测 + 生成骨架"，不修改任何规则文件；生成结果需人工核对后粘贴。
零依赖，仅用 Python 标准库。

用法：
    python3 add_site.py https://www.4567dyy.com --name 4567影视 --keyword 斗罗
    python3 add_site.py https://example.com --out snippet.txt
"""

import argparse
import json
import re
import sys
import gzip
import io
import urllib.parse
import urllib.request
import socket

UA = ("Mozilla/5.0 (Linux; Android 10) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36")
TIMEOUT = 25


# --------------------------------------------------------------------------
# 网络
# --------------------------------------------------------------------------
def fetch(url, referer=None):
    """抓取页面，返回 (html, final_url, status)。出错返回 ('', url, 0)。"""
    headers = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Accept-Encoding": "identity",
    }
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            raw = resp.read()
            if resp.headers.get("Content-Encoding") == "gzip":
                raw = gzip.GzipFile(fileobj=io.BytesIO(raw)).read()
            charset = resp.headers.get_content_charset() or "utf-8"
            m = re.search(rb'charset=["\']?([\w-]+)', raw[:2000])
            if m:
                charset = m.group(1).decode("ascii", "ignore")
            try:
                html = raw.decode(charset, "ignore")
            except LookupError:
                html = raw.decode("utf-8", "ignore")
            return html, resp.geturl(), resp.status
    except Exception as e:  # noqa: BLE001
        print(f"  [抓取失败] {url} -> {e}", file=sys.stderr)
        return "", url, 0


def absurl(base, href):
    return urllib.parse.urljoin(base if base.endswith("/") else base + "/", href)


# --------------------------------------------------------------------------
# 模板签名库：识别卡片容器 / 图片字段
# --------------------------------------------------------------------------
# 每项: (容器选择器, 用于探测的class子串, 图片选择器, 图片属性, 备注)
CARD_SIGNATURES = [
    (".stui-vodlist__box", "stui-vodlist__box", ".stui-vodlist__thumb", "data-original", "stui/maccms"),
    (".movie-card", "movie-card", "img", "data-src", "奈菲类"),
    (".video-grid .item", "video-grid", ".item img", "src", "天堂类"),
    (".module-item", "module-item", ".module-item-pic img", "data-src", "苹果cms module"),
    (".hl-list-item", "hl-list-item", ".hl-item-pic img", "data-src", "hl模板"),
    (".myui-vodlist__box", "myui-vodlist__box", ".myui-vodlist__thumb", "data-original", "myui模板"),
    (".public-list-box", "public-list-box", "img", "data-src", "public-list"),
    (".stui-vodlist__media li", "stui-vodlist__media", ".stui-vodlist__thumb", "data-original", "stui搜索结果"),
]


def find_detail_link(home):
    """从首页找真正的详情页链接（排除分类 /show/、/type/）。"""
    for pat in (r'href="(/vod/\d+\.html)"',
                r'href="(/(?:detail|movie|video|v)/[^"]+?\.html)"',
                r'href="(/play/[^"]+?\.html)"'):
        m = re.search(pat, home)
        if m:
            return m.group(1)
    return None

PLAYLIST_SIGNATURES = [
    (".stui-content__playlist", "stui-content__playlist", ".stui-pannel-box:has(.stui-content__playlist)&&h3.title"),
    (".stui-play__list", "stui-play__list", ".play-tab&&li"),
    (".myui-content__list", "myui-content__list", ".myui-panel__head"),
    (".hl-plays-list", "hl-plays-list", ".hl-plays-from&&a"),
    (".episode-list", "episode-list", ".source-title"),
    (".paly_list_btn", "paly_list_btn", ""),
]


def detect_card(html):
    """返回匹配到的卡片签名 dict，未命中返回 None。"""
    for container, probe, img_sel, img_attr, note in CARD_SIGNATURES:
        if probe in html:
            return {"container": container, "probe": probe,
                    "img_sel": img_sel, "img_attr": img_attr, "note": note}
    return None


def detect_categories(html, base):
    """从首页导航里猜分类链接，返回 [(文本, slug, 完整url)]。过滤榜单/公告，slug 去重。"""
    out, seen_slug = [], set()
    skip = re.compile(r'榜|公告|头条|更多|排行|留言|关于')
    for m in re.finditer(r'<a[^>]*href="([^"]+)"[^>]*>([^<]{1,12})</a>', html):
        href, text = m.group(1), m.group(2).strip()
        if not text or skip.search(text):
            continue
        mm = re.search(r'/(?:show|type|vodshow|vodtype)/([^/.-]+)', href)
        if mm:
            slug = mm.group(1)
            if slug not in seen_slug:
                seen_slug.add(slug)
                out.append((text, slug, absurl(base, href)))
    return out


def detect_search(html, base):
    """找搜索表单，返回 (action_url, 参数名) 或 None。"""
    for form in re.findall(r'<form[^>]*>.*?</form>', html, re.S):
        if re.search(r'type="search"|name="(wd|s|keyword|searchword|q)"|搜索', form):
            action = re.search(r'action="([^"]*)"', form)
            name = re.search(r'name="(wd|s|keyword|searchword|q)"', form)
            act = absurl(base, action.group(1)) if action else base
            return act, (name.group(1) if name else "wd")
    return None


def detect_playlist(html):
    for sel, probe, tab in PLAYLIST_SIGNATURES:
        if probe in html:
            return {"container": sel, "probe": probe, "tab": tab}
    return None


def detect_play_type(html):
    """判断播放页类型。"""
    if re.search(r'var\s+player_[A-Za-z0-9]+\s*=\s*\{', html):
        enc = re.search(r'"encrypt"\s*:\s*(\d)', html)
        return {"type": "maccms_js", "encrypt": enc.group(1) if enc else "0",
                "desc": "var player_xxxx={...} JSON，取 url 字段"}
    m = re.search(r'(https?://[^\s"\'\\]+\.m3u8[^\s"\'\\]*)', html)
    if m:
        return {"type": "direct_m3u8", "sample": m.group(1), "desc": "页面内嵌 m3u8 直链"}
    if re.search(r'<iframe[^>]+src=', html):
        src = re.search(r'<iframe[^>]+src="([^"]+)"', html)
        return {"type": "iframe", "sample": src.group(1) if src else "", "desc": "iframe 嵌套，需追真实地址"}
    if "build_play_url" in html or "wasm" in html.lower():
        return {"type": "signed_api", "desc": "疑似 JS/WASM 签名接口，需逆向"}
    return {"type": "unknown", "desc": "未识别，需人工分析播放页"}


# --------------------------------------------------------------------------
# 代码骨架生成
# --------------------------------------------------------------------------
def domain_key(url):
    """取域名中可作为正则标识的一段，如 www.4567dyy.com -> 4567dyy。"""
    host = urllib.parse.urlparse(url).netloc or url
    host = host.replace("www.", "")
    return host.split(".")[0]


def gen_json(name, url, cats, ico):
    vt = "&".join(c[0] for c in cats) or "电影&电视剧&综艺&动漫"
    vh = "&".join(c[1] for c in cats) or "1&2&3&4"
    return json.dumps({
        "title": name, "vodtype": vt, "vodhref": vh,
        "ico": ico or (url.rstrip("/") + "/favicon.ico"), "url": url.rstrip("/"),
    }, ensure_ascii=False, indent=4)


def gen_js(key, card, playlist, play, search):
    L = []
    L.append(f"// ===== 站点标识正则: /{key}/ =====\n")
    L.append("// ---- hikhmerj(): 分类 URL（按实际规律修改）----")
    L.append(f"  }} else if (/{key}/.test(spl)) {{")
    L.append("      var url = spl + '/show/' + clsu[i] + '--------fypage---.html';")
    L.append("  }")
    if card:
        L.append("\n// ---- 列表提取（hikhmerj 首页 / clsrule 分类，二选一或都加）----")
        L.append(f"  if (/{key}/.test(MY_URL) && /{card['probe']}/.test(html)) {{")
        L.append(f"      var list = pdfa(html, 'body&&{card['container']}');")
        L.append("  }")
        L.append("\n// ---- 图片 ----")
        L.append(f"  if (/{key}/.test(MY_URL)) {{")
        L.append(f"      var img = pdfh(list[i], '{card['img_sel']}&&{card['img_attr']}');")
        L.append("      if (img == '/') img = '';  // 清洗占位，走无图卡片")
        L.append("  }")
    if search:
        act, param = search
        path = urllib.parse.urlparse(act).path or "/"
        L.append("\n// ---- hiksearch(): 搜索 URL ----")
        L.append(f"  }} else if (/{key}/.test(url)) {{")
        L.append(f"      url = url + '{path}?{param}=' + spl[2];")
        L.append("  }")
    if playlist:
        L.append("\n// ---- omerj(): 详情选集（tabs 与 conts 数量需一致）----")
        L.append(f"  }} else if (/{key}/.test(omdomin) && /{playlist['probe']}/.test(html)) {{")
        if playlist["tab"]:
            L.append(f"      var tabs  = pdfa(html, 'body&&{playlist['tab']}');")
        L.append(f"      var conts = pdfa(html, 'body&&{playlist['container']}');")
        L.append("  }")
    L.append("\n// ---- omlazy(): 播放解析 ----")
    if play and play["type"] == "maccms_js":
        L.append(f"  }} else if (/{key}/.test(myurl)) {{")
        L.append("      var phtml = fetch(srcurl, { headers: { \"User-Agent\": MOBILE_UA, \"Referer\": myurl } });")
        L.append("      var m = phtml.match(/var\\s+player_[A-Za-z0-9]+\\s*=\\s*(\\{[\\s\\S]*?\\})\\s*;?\\s*<\\/script>/);")
        L.append("      if (!m) return 'toast://播放页解析失败';")
        L.append("      var data = JSON.parse(m[1]);")
        L.append("      var u = data.url || '';")
        L.append("      if (data.encrypt == 1) u = unescape(u);")
        L.append("      else if (data.encrypt == 2) u = unescape(base64Decode(u));")
        L.append("      if (/^https?:/.test(u)) return singlepush(u + '#isVideo=true#');")
        L.append("      return 'toast://未获取到播放地址';")
        L.append("  }")
    elif play and play["type"] == "direct_m3u8":
        L.append(f"  }} else if (/{key}/.test(myurl)) {{")
        L.append("      var phtml = fetch(srcurl, { headers: { \"User-Agent\": MOBILE_UA, \"Referer\": myurl } });")
        L.append("      var m = phtml.match(/(https?:\\/\\/[^\\s\"'\\\\]+\\.m3u8[^\\s\"'\\\\]*)/);")
        L.append("      if (m) return singlepush(m[1] + '#isVideo=true#');")
        L.append("      return 'toast://未获取到播放地址';")
        L.append("  }")
    else:
        L.append(f"  // 播放类型: {play['type'] if play else '未知'} —— 需人工按文档第4节处理")
    return "\n".join(L)


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="海阔 hikermovie 添加站点辅助")
    ap.add_argument("url", help="站点根地址，如 https://www.4567dyy.com")
    ap.add_argument("--name", default="", help="站点显示名")
    ap.add_argument("--keyword", default="斗罗", help="用于测试搜索的关键词")
    ap.add_argument("--ico", default="", help="站点图标 URL")
    ap.add_argument("--out", default="", help="把生成的代码骨架写入文件")
    args = ap.parse_args()

    base = args.url.rstrip("/")
    name = args.name or domain_key(base)
    key = domain_key(base)

    print("=" * 60)
    print(f"目标站点: {base}   标识: {key}   名称: {name}")
    print("=" * 60)

    print("\n[1/5] 抓取首页 ...")
    home, final, st = fetch(base + "/")
    print(f"  HTTP {st}  大小 {len(home)}")
    if not home:
        print("首页抓取失败，终止。")
        return
    if "SafeLine" in home or "sl-session" in home or "Protected By" in home:
        print("  ⚠ 检测到 SafeLine/雷池 WAF：规则层 fetch 会被 403，参考文档 WAF 章节。")

    card = detect_card(home)
    if card:
        cnt = home.count(card["probe"])
        print(f"  卡片容器: {card['container']}  (模板:{card['note']}, 出现 {cnt} 次)")
        print(f"  海报字段: {card['img_sel']} && {card['img_attr']}")
    else:
        print("  未识别卡片容器，首页 class TOP：")
        from collections import Counter
        for c, n in Counter(re.findall(r'class="([^"]+)"', home)).most_common(12):
            print(f"    {n:>4}  {c}")

    print("\n[2/5] 探测分类 ...")
    cats = detect_categories(home, base)
    for text, slug, u in cats[:8]:
        print(f"  {text}  ->  slug={slug}   {u}")
    if not cats:
        print("  未自动识别分类，请手动点分类页确认 URL 规律。")

    print("\n[3/5] 探测搜索 ...")
    search = detect_search(home, base)
    if search:
        act, param = search
        kw = urllib.parse.quote(args.keyword)
        sep = "&" if "?" in act else "?"
        surl = f"{act}{sep}{param}={kw}"
        sh, _, sst = fetch(surl)
        print(f"  搜索地址: {surl}  HTTP {sst}")
        sc = detect_card(sh)
        if sc:
            print(f"  搜索结果容器: {sc['container']} (出现 {sh.count(sc['probe'])} 次)")
        else:
            print("  搜索结果结构未识别，可能用了不同卡片 class。")
    else:
        print("  未找到搜索表单，请手动确认搜索 URL。")

    print("\n[4/5] 探测详情 + 选集 ...")
    playlist = None
    play = None
    detail_link = find_detail_link(home)
    if detail_link:
        durl = absurl(base, detail_link)
        dh, _, dst = fetch(durl)
        print(f"  详情页: {durl}  HTTP {dst}")
        playlist = detect_playlist(dh)
        if playlist:
            print(f"  选集容器: {playlist['container']}  线路名选择器: {playlist['tab'] or '(无)'}")
        pl = re.search(r'href="(/play/[^"]+?\.html)"', dh)
        if pl:
            purl = absurl(base, pl.group(1))
            ph, _, pst = fetch(purl)
            print(f"\n[5/5] 播放页: {purl}  HTTP {pst}")
            play = detect_play_type(ph)
            print(f"  播放类型: {play['type']}  —— {play['desc']}")
            if play.get("sample"):
                print(f"  示例: {play['sample'][:80]}")
        else:
            print("  详情页未找到 /play/ 链接，播放地址可能在详情页本身。")
            play = detect_play_type(dh)
            print(f"  播放类型: {play['type']}  —— {play['desc']}")
    else:
        print("  未找到详情页链接，请手动提供一个详情/播放页 URL。")

    # 生成代码骨架
    print("\n" + "=" * 60)
    print("生成的代码骨架（核对后粘贴）")
    print("=" * 60)
    js = gen_json(name, base, cats, args.ico)
    snippet = "// hikermovie.json -> data[0].list[] 追加：\n" + js + "\n\n"
    snippet += gen_js(key, card, playlist, play, search)
    print(snippet)

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(snippet)
        print(f"\n已写入: {args.out}")

    print("\n下一步：按 docs/添加站点指南.md 核对并粘贴，然后语法校验 + 实测 + 部署。")


if __name__ == "__main__":
    socket.setdefaulttimeout(TIMEOUT)
    main()
