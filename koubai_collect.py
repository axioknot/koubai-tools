#!/usr/bin/env python3
"""国税庁 公売情報サイト（koubai.nta.go.jp）の公売物件情報と、期間入札の
入札結果（売却価額）を取得し、JSONで保存する。

取得経路は公式サイトの公開ページのみ:
  トップ hp001.php → 物件一覧 hp0241.php（財産分類別・pageid でページング）
  → 物件詳細 hp0201.php（構造化された項目のみ）
  入札結果一覧 hp0716.php（公告日単位）→ hp0743.php（売却区分番号単位）

利用条件: 国税庁「利用規約・免責事項・著作権」が公売情報サイトを適用
対象に明示し、コンテンツは公共データ利用規約（第1.0版）に従う。
出典の記載＋編集・加工した旨の記載を条件に、複製・公衆送信・翻案・
商用利用可。数値データは著作権対象外として自由利用可。

個人情報の扱い: 物件と価額の情報だけを取る。財産所有者に関する自由
記述（使用状況・管理状況・その他事項・問合せ先など）は保存しない。
物件写真等の第三者権利コンテンツも取得しない。項目はホワイトリスト
方式で、列挙したラベルの値だけを保存する。

頻度: リクエスト間に1秒空ける。週次（cadence 7日）の収集を想定。

使い方: python3 koubai_collect.py 出力先ディレクトリ
"""
import html as html_mod
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://www.koubai.nta.go.jp/auctionx/public/"
UA = "koubai-tools/0.1 (public data accumulation; contact: accounts@axioknot.com)"
SLEEP = 1.0

PREFECTURES = ["北海道", "青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県",
               "茨城県", "栃木県", "群馬県", "埼玉県", "千葉県", "東京都", "神奈川県",
               "新潟県", "富山県", "石川県", "福井県", "山梨県", "長野県", "岐阜県",
               "静岡県", "愛知県", "三重県", "滋賀県", "京都府", "大阪府", "兵庫県",
               "奈良県", "和歌山県", "鳥取県", "島根県", "岡山県", "広島県", "山口県",
               "徳島県", "香川県", "愛媛県", "高知県", "福岡県", "佐賀県", "長崎県",
               "熊本県", "大分県", "宮崎県", "鹿児島県", "沖縄県"]

FALLBACK_CATEGORIES = {"100": "土地", "110": "建物", "120": "土地付建物",
                       "130": "区分所有建物", "999": "農地"}

# 物件詳細ページで保存する項目（ホワイトリスト。これ以外の自由記述は保存しない）
DETAIL_LABELS = ["実施局署", "見積価額", "公売の方法", "公売公告番号", "公売保証金",
                 "売却区分番号", "入札期間", "開札期日", "売却決定の日時",
                 "追加入札期間", "追加入札開札期日", "売却決定の場所", "住居表示等",
                 "面積（地積）合計", "床面積合計", "主たる地目", "主たる種類"]

ZEN2HAN = str.maketrans("０１２３４５６７８９，．：／－", "0123456789,.:/-")


def z2h(s):
    return s.translate(ZEN2HAN) if s else s


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "ignore")


def text_lines(html_src):
    t = re.sub(r"<script.*?</script>|<style.*?</style>", "", html_src, flags=re.S)
    t = re.sub(r"<[^>]+>", "\n", t)
    t = html_mod.unescape(t)
    lines = [re.sub(r"\s+", " ", l).strip() for l in t.split("\n")]
    return [l for l in lines if l]


def label_value(lines, label):
    """lines の中で label と完全一致する行の、次の行を値として返す。"""
    for i, l in enumerate(lines):
        if l == label and i + 1 < len(lines):
            return lines[i + 1]
    return ""


def parse_price(s):
    if not s:
        return None
    m = re.search(r"([\d,]+)\s*円", z2h(s))
    return int(m.group(1).replace(",", "")) if m else None


def parse_area(s):
    if not s:
        return None
    m = re.search(r"([\d,]+(?:\.\d+)?)\s*(?:平方メートル|平米)", z2h(s))
    return float(m.group(1).replace(",", "")) if m else None


def wareki_to_iso(s):
    """「令和９年１月５日」→ '2027-01-05'。変換できなければ ''"""
    if not s:
        return ""
    t = z2h(s)
    m = re.search(r"令和(元|\d+)年(\d+)月(\d+)日", t)
    if not m:
        return ""
    y = 2019 if m.group(1) == "元" else 2018 + int(m.group(1))
    return "%04d-%02d-%02d" % (y, int(m.group(2)), int(m.group(3)))


def period_to_dates(s):
    """入札期間の文字列から (開始日, 終了日) の ISO 日付を取り出す。"""
    if not s:
        return "", ""
    dates = re.findall(r"令和(?:元|\d+)年\d+月\d+日", z2h(s))
    if not dates:
        return "", ""
    start = wareki_to_iso(dates[0])
    end = wareki_to_iso(dates[-1]) if len(dates) > 1 else start
    return start, end


def prefecture_of(address):
    if not address:
        return ""
    for p in PREFECTURES:
        if address.startswith(p):
            return p
    return ""


def baikyaku_str(baikyaku_no):
    """URLパラメータの baikyaku_no（整数）から売却区分番号の表記を作る。"""
    try:
        n = int(baikyaku_no)
    except (TypeError, ValueError):
        return ""
    return "%d-%d" % (n // 10000, n % 10000)


def norm_baikyaku(s):
    if not s:
        return ""
    t = z2h(s).replace("‐", "-").replace("−", "-").replace(" ", "")
    return t


def discover_categories(top_html):
    """トップページの物件一覧リンクから 財産分類コード→ラベル を作る。

    既知の分類は FALLBACK_CATEGORIES を正とし、未知のコードだけ
    リンク直前のテキストからラベルを拾う。
    """
    cats = dict(FALLBACK_CATEGORIES)
    pat = re.compile(r'>([^<>]{0,30})<a href="\./hp0241\.php\?[^"]*zaisan_bunrui_chk%5B(\d+)%5D=1"')
    for m in pat.finditer(top_html):
        code = m.group(2)
        if code in cats:
            continue
        words = [w for w in re.split(r"\s+", html_mod.unescape(m.group(1))) if w]
        if words and len(words[-1]) <= 8:
            cats[code] = words[-1]
    return cats


def parse_listing_page(page_html):
    """物件一覧ページから物件サマリと詳細URLパラメータを取り出す。"""
    items = []
    blocks = page_html.split('<li class="search_result_box">')
    for block in blocks[1:]:
        m = re.search(r'href="hp0201\.php\?([^"]+)"', block)
        if not m:
            continue
        params = dict(urllib.parse.parse_qsl(html_mod.unescape(m.group(1))))
        lines = text_lines(block)
        addr = ""
        for l in lines:
            if prefecture_of(l) and re.search(r"(市|区|町|村|郡)", l):
                addr = l
                break
        items.append({
            "kyoku_no": params.get("kyoku_no", ""),
            "koubai_nendo": params.get("koubai_nendo", ""),
            "koubai_no": params.get("koubai_no", ""),
            "koubai_kind": params.get("koubai_kind", ""),
            "baikyaku_no": params.get("baikyaku_no", ""),
            "address_list": addr,
            "estimate_price_list": parse_price(label_value(lines, "見積(売却)価額")),
            "zaisan_type_list": label_value(lines, "財産種別"),
            "chimoku_list": label_value(lines, "主たる地目"),
            "shurui_list": label_value(lines, "主たる種類"),
            "land_area_list": parse_area(label_value(lines, "地積合計")),
            "floor_area_list": parse_area(label_value(lines, "床面積合計")),
            "reevaluated": "再評価物件" in lines,
        })
    total = None
    m = re.search(r"該当件数\s*([\d,]+)\s*件", z2h(page_html))
    if m:
        total = int(m.group(1).replace(",", ""))
    return items, total


def parse_detail(page_html):
    lines = text_lines(page_html)
    rec = {}
    for label in DETAIL_LABELS:
        rec[label] = label_value(lines, label)
    return rec


def parse_result_page(page_html):
    """入札結果ページ（hp0743）から公告ヘッダと結果行を取り出す。"""
    lines = text_lines(page_html)
    bureau = ""
    for l in lines:
        if re.fullmatch(r".+(国税局|国税事務所)", l) and len(l) <= 12:
            bureau = l
            break
    start, end = period_to_dates(label_value(lines, "入札期間"))
    header = {
        "bureau": bureau,
        "method": label_value(lines, "公売の方法"),
        "announcement_no": label_value(lines, "公売公告番号"),
        "bid_period_start": start,
        "bid_period_end": end,
        "opening_date": wareki_to_iso(label_value(lines, "開札期日")),
    }
    rows = []
    # 売却区分番号をヘッダに持つ表の行を拾う
    for tr in re.findall(r"<tr.*?</tr>", page_html, re.S):
        cells = [re.sub(r"\s+", " ", html_mod.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
                 for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)]
        if len(cells) >= 3 and re.fullmatch(r"[\d０-９]+[-‐][\d０-９]+", cells[0].replace(" ", "")):
            price = parse_price(cells[2])
            rows.append({
                "baikyaku_no": norm_baikyaku(cells[0]),
                "bidder_class": cells[1],
                "sold_price": price if price is not None else 0,
                "has_bid": cells[1] != "入札なし",
            })
    return header, rows


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        sys.exit(2)
    out_dir = args[0]
    os.makedirs(out_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d")
    today = time.strftime("%Y-%m-%d")

    # --- 物件一覧 ---
    top = fetch(BASE + "hp001.php")
    time.sleep(SLEEP)
    categories = discover_categories(top)
    print("categories:", categories)

    properties = {}
    for code, label in sorted(categories.items()):
        pageid = 0
        got = 0
        total = None
        while True:
            q = {"addr_id": "0", "addr_area": "0", "addr_wide": "0",
                 "addr_or_line": "0", "addr_name": "0",
                 "zaisan_bunrui_chk[%s]" % code: "1"}
            if pageid > 0:
                q["pageid"] = str(pageid)
            url = BASE + "hp0241.php?" + urllib.parse.urlencode(q)
            page = fetch(url)
            items, total = parse_listing_page(page)
            new = 0
            for it in items:
                key = (it["kyoku_no"], it["koubai_nendo"], it["koubai_no"],
                       it["koubai_kind"], it["baikyaku_no"])
                if key not in properties:
                    it["category_code"] = code
                    it["category_label"] = label
                    properties[key] = it
                    new += 1
                got += 1
            print(f"category {code} ({label}) page {pageid}: {len(items)} items, total={total}")
            time.sleep(SLEEP)
            if not items or new == 0 or (total is not None and got >= total):
                break
            pageid += 1
            if pageid > 20:
                break
    print(f"listings: {len(properties)} properties")

    # --- 物件詳細（構造化項目のみ） ---
    detail_errors = 0
    for i, (key, prop) in enumerate(sorted(properties.items())):
        q = {"kyoku_no": prop["kyoku_no"], "koubai_nendo": prop["koubai_nendo"],
             "koubai_no": prop["koubai_no"], "koubai_kind": prop["koubai_kind"],
             "baikyaku_no": prop["baikyaku_no"]}
        url = BASE + "hp0201.php?" + urllib.parse.urlencode(q)
        try:
            detail = parse_detail(fetch(url))
        except (urllib.error.URLError, OSError) as e:
            print(f"detail failed {key}: {e}", file=sys.stderr)
            detail = {}
            detail_errors += 1
        start, end = period_to_dates(detail.get("入札期間", ""))
        address = detail.get("住居表示等", "") or prop["address_list"]
        prop.update({
            "detail_url": url,
            "bureau": detail.get("売却決定の場所", "") or detail.get("実施局署", ""),
            "bureau_office": detail.get("実施局署", ""),
            "announcement_no": detail.get("公売公告番号", ""),
            "method": detail.get("公売の方法", ""),
            "estimate_price": parse_price(detail.get("見積価額", "")),
            "deposit_raw": detail.get("公売保証金", ""),
            "deposit": parse_price(detail.get("公売保証金", "")),
            "baikyaku_no_str": norm_baikyaku(detail.get("売却区分番号", "")) or baikyaku_str(prop["baikyaku_no"]),
            "bid_period_start": start,
            "bid_period_end": end,
            "opening_date": wareki_to_iso(detail.get("開札期日", "")),
            "address": address,
            "prefecture": prefecture_of(address),
            "chimoku": detail.get("主たる地目", "") or prop["chimoku_list"],
            "shurui": detail.get("主たる種類", "") or prop["shurui_list"],
            "land_area_sqm": parse_area(detail.get("面積（地積）合計", "")) or prop["land_area_list"],
            "floor_area_sqm": parse_area(detail.get("床面積合計", "")) or prop["floor_area_list"],
            "zaisan_type": prop["zaisan_type_list"] or detail.get("主たる地目", ""),
        })
        if prop["estimate_price"] is None:
            prop["estimate_price"] = prop["estimate_price_list"]
        if (i + 1) % 25 == 0:
            print(f"details: {i + 1}/{len(properties)}")
        time.sleep(SLEEP)
    print(f"details done, errors: {detail_errors}")

    listings_path = os.path.join(out_dir, f"listings_{stamp}.json")
    with open(listings_path, "w", encoding="utf-8") as f:
        json.dump({"collected_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                   "source": "国税庁 公売情報サイト（koubai.nta.go.jp）",
                   "properties": sorted(properties.values(),
                                        key=lambda p: (p["kyoku_no"], p["koubai_no"], p["baikyaku_no"]))},
                  f, ensure_ascii=False)
    print(f"saved: {listings_path}")

    # --- 入札結果 ---
    groups = {}
    page = 1
    index_links = []
    while True:
        url = BASE + "hp0716.php" + ("" if page == 1 else "?page=%d" % page)
        idx = fetch(url)
        links = sorted(set(re.findall(r'href="(hp0743\.php\?[^"]+)"', idx)))
        links = [html_mod.unescape(l) for l in links]
        new_links = [l for l in links if l not in index_links]
        index_links.extend(new_links)
        print(f"results index page {page}: {len(new_links)} announcements")
        time.sleep(SLEEP)
        if not new_links:
            break
        page += 1
        if page > 20:
            break

    queue = list(index_links)
    seen_pages = set()
    while queue:
        link = queue.pop(0)
        if link in seen_pages:
            continue
        seen_pages.add(link)
        params = dict(urllib.parse.parse_qsl(link.split("?", 1)[1]))
        gkey = (params.get("kyoku_no", ""), params.get("koubai_nendo", ""),
                params.get("koubai_no", ""), params.get("koubai_kind", ""))
        page_html = fetch(BASE + link)
        header, rows = parse_result_page(page_html)
        if gkey not in groups:
            groups[gkey] = dict(header)
            groups[gkey].update({"kyoku_no": gkey[0], "koubai_nendo": gkey[1],
                                 "koubai_no": gkey[2], "koubai_kind": gkey[3],
                                 "rows": {}})
        for r in rows:
            groups[gkey]["rows"][r["baikyaku_no"]] = r
        # 同じ公告の続きページ（fno違い）があれば辿る
        for extra in sorted(set(re.findall(r'href="(hp0743\.php\?[^"]+)"', page_html))):
            extra = html_mod.unescape(extra)
            ep = dict(urllib.parse.parse_qsl(extra.split("?", 1)[1]))
            ekey = (ep.get("kyoku_no", ""), ep.get("koubai_nendo", ""),
                    ep.get("koubai_no", ""), ep.get("koubai_kind", ""))
            if ekey == gkey and extra not in seen_pages and extra not in queue:
                queue.append(extra)
        time.sleep(SLEEP)
    result_groups = []
    n_rows = 0
    for g in groups.values():
        g = dict(g)
        g["rows"] = sorted(g["rows"].values(), key=lambda r: r["baikyaku_no"])
        n_rows += len(g["rows"])
        result_groups.append(g)
    print(f"result groups: {len(result_groups)}, rows: {n_rows}")

    results_path = os.path.join(out_dir, f"results_{stamp}.json")
    with open(results_path, "w", encoding="utf-8") as f:
        json.dump({"collected_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                   "source": "国税庁 公売情報サイト（koubai.nta.go.jp）入札結果",
                   "groups": result_groups}, f, ensure_ascii=False)
    print(f"saved: {results_path}")

    rec = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "date": today,
           "properties": len(properties), "detail_errors": detail_errors,
           "result_groups": len(result_groups), "result_rows": n_rows,
           "listings_file": os.path.basename(listings_path),
           "results_file": os.path.basename(results_path)}
    with open(os.path.join(out_dir, "runs.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"total: {len(properties)} properties, {len(result_groups)} result groups, {n_rows} result rows")


if __name__ == "__main__":
    main()
