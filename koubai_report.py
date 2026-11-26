#!/usr/bin/env python3
"""公売の集計CSVから可視化HTMLと通知文を作る。

売却価額÷見積価額の倍率の分布（棒グラフ）と、財産種別ごとの倍率
中央値の表で構成する。倍率は「公売では見積価額の何割で売れたか」
を示し、入札額の判断材料になる。

公共データ利用規約（第1.0版）に従い、出典と加工の明示をHTML末尾と
通知文に入れる。

使い方: python3 koubai_report.py sales.csv summary.csv 出力.html 通知文.txt
出典: 国税庁 公売情報サイト（国税庁）をもとに作成
"""
import csv
import html
import json
import os
import sys
import time
import urllib.request
from collections import OrderedDict

SOURCE = "出典: 国税庁 公売情報サイト（国税庁）をもとに作成"
PROCESSED = ("このコンテンツは、国税庁公売情報サイトに掲載された公売物件情報と"
             "入札結果をもとに、Axioknot にて集計・加工して作成されたものです。")
COLOR = "#3b6ea5"
BUCKETS = ["0.5未満", "0.5〜0.8", "0.8〜1.0", "1.0〜1.5", "1.5〜2.0", "2.0以上"]


def bucket_of(ratio):
    if ratio < 0.5:
        return "0.5未満"
    if ratio < 0.8:
        return "0.5〜0.8"
    if ratio < 1.0:
        return "0.8〜1.0"
    if ratio < 1.5:
        return "1.0〜1.5"
    if ratio < 2.0:
        return "1.5〜2.0"
    return "2.0以上"


def load_sales(path):
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            row["ratio"] = float(row["ratio"]) if row["ratio"] != "" else None
            row["has_bid"] = int(row["has_bid"])
            row["matched_listing"] = int(row.get("matched_listing") or 0)
            rows.append(row)
    return rows


def load_summary(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def load_estimates(summary_path):
    """summary と同名の estimate_summary CSV（種別ごとの見積価額の分布）があれば読む。"""
    if "ratio_summary" in summary_path:
        est_path = summary_path.replace("ratio_summary", "estimate_summary")
    else:
        est_path = os.path.splitext(summary_path)[0] + "_estimate_summary.csv"
    if not os.path.exists(est_path):
        return []
    with open(est_path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def fmt_yen(v):
    return "%s円" % format(int(v), ",")


def svg_bars(counts):
    w, h, pad = 960, 300, 44
    top = max(counts.values()) if counts else 1
    bw = (w - pad * 2) / len(BUCKETS)
    parts = ['<svg viewBox="0 0 %d %d" xmlns="http://www.w3.org/2000/svg" role="img">' % (w, h)]
    parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#8A877C"/>' % (pad, h - pad, w - pad, h - pad))
    for i, b in enumerate(BUCKETS):
        v = counts.get(b, 0)
        x = pad + i * bw
        bh = (h - pad * 2) * v / top if top else 0
        y = h - pad - bh
        parts.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s"><title>%s: %s件</title></rect>'
                     % (x + 1, y, bw - 2, bh, COLOR, b, format(v, ",")))
        parts.append('<text x="%.1f" y="%.1f" font-size="13" text-anchor="middle" fill="#1C1C1C">%s</text>'
                     % (x + bw / 2, y - 6, format(v, ",")))
        parts.append('<text x="%.1f" y="%d" font-size="12" text-anchor="middle" fill="#55534E">%s</text>'
                     % (x + bw / 2, h - pad + 16, b))
    parts.append("</svg>")
    return "".join(parts)


def render_page(title, kicker, h1, lede, body, foot):
    """共通レポートテンプレート（analysis-hub）でページを組み立てる。

    テンプレートが見つからない環境（パーツ単体での利用）では、
    最小限の埋め込み様式にフォールバックする。
    """
    here = os.path.dirname(os.path.abspath(__file__))
    tpl_path = os.path.join(here, "..", "analysis-hub", "report_template.html")
    try:
        with open(tpl_path, encoding="utf-8") as f:
            tpl = f.read()
    except OSError:
        tpl = None
    if tpl is None:
        return ("<!DOCTYPE html>\n<html lang=\"ja\"><head><meta charset=\"utf-8\">"
                "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
                "<title>%s</title></head><body><h1>%s</h1>%s%s<footer>%s</footer></body></html>"
                % (title, h1, lede, body, foot))
    page = tpl
    for key, val in (("{{TITLE}}", title), ("{{KICKER}}", kicker), ("{{H1}}", h1),
                     ("{{LEDE}}", lede), ("{{BODY}}", body), ("{{FOOT}}", foot)):
        page = page.replace(key, val)
    return page


def section(no, label, title, inner):
    return ('<section class="sec"><div class="sec-head">'
            '<span class="sec-no">%s</span><span class="sec-label">%s</span><h2>%s</h2>'
            '</div>%s</section>' % (no, label, title, inner))


def fmt_ratio(v):
    return "%.3f" % float(v) if v not in ("", None) else "—"


def main(sales_csv, summary_csv, html_out, notify_out):
    sales = load_sales(sales_csv)
    summary = load_summary(summary_csv)
    estimates = load_estimates(summary_csv)
    today = time.strftime("%Y-%m-%d")
    sold = [r for r in sales if r["has_bid"]]
    matched = sum(r["matched_listing"] for r in sales)
    overall = next((r for r in summary if r["group_type"] == "全体"), None)
    median_all = overall["ratio_median"] if overall else ""

    if not sales:
        notify_text = "\n".join([
            "【公売・入札結果のまとめ】",
            "集計日: %s" % today,
            "集計データがまだありません。収集の実行が前提です。",
            SOURCE,
        ])
        body = '<section class="sec"><p>集計データがまだありません。</p></section>'
        foot = "<p>%s</p><p>%s</p>" % (SOURCE, PROCESSED)
        html_doc = render_page("公売の売却倍率まとめ", "PUBLIC AUCTION / SOLD RATIO",
                               "公売の売却倍率まとめ", "", body, foot)
        with open(html_out, "w", encoding="utf-8") as f:
            f.write(html_doc)
        with open(notify_out, "w", encoding="utf-8") as f:
            f.write(notify_text + "\n")
        print(notify_text)
        return

    lines = ["【公売・入札結果のまとめ】",
             "集計日: %s" % today,
             "入札結果: %s件（売却成立 %s件／入札なし %s件）"
             % (format(len(sales), ","), format(len(sold), ","), format(len(sales) - len(sold), ","))]
    if median_all != "":
        lines.append("売却価額÷見積価額の倍率（中央値）: %s" % fmt_ratio(median_all))
    if matched == 0:
        lines.append("名寄せ状況: 入札結果 %s件のうち、収集済みの物件情報と名寄せできたのは 0件。"
                     "倍率は今後の蓄積（物件の掲載→後日の結果公表）で付き始めます。" % format(len(sales), ","))
    else:
        lines.append("名寄せ状況: 入札結果 %s件のうち %s件を物件情報と名寄せ済み。"
                     % (format(len(sales), ","), format(matched, ",")))
    type_rows = [r for r in summary if r["group_type"] == "種別計" and r["ratio_median"] != ""]
    for r in sorted(type_rows, key=lambda x: -int(x["n_sold"]))[:5]:
        lines.append("・%s: 倍率中央値 %s（売却成立 %s件）"
                     % (r["zaisan_type"], fmt_ratio(r["ratio_median"]), r["n_sold"]))
    lines.append(SOURCE)
    notify_text = "\n".join(lines)

    counts = OrderedDict((b, 0) for b in BUCKETS)
    for r in sold:
        if r["ratio"] is not None:
            counts[bucket_of(r["ratio"])] += 1
    chart = '<div class="chart">%s</div>' % svg_bars(counts)

    trs = []
    for r in sorted(type_rows, key=lambda x: -int(x["n_sold"])):
        trs.append("<tr><td>%s</td><td>%s件</td><td>%s件</td><td>%s件</td><td>%s</td><td>%s</td></tr>" % (
            html.escape(r["zaisan_type"]), format(int(r["n_results"]), ","),
            format(int(r["n_sold"]), ","), format(int(r["n_no_bid"]), ","),
            fmt_ratio(r["ratio_median"]), fmt_ratio(r["ratio_mean"])))
    table = ('<div class="table-wrap"><table class="data"><thead><tr>'
             "<th>財産種別</th><th>結果件数</th><th>売却成立</th><th>入札なし</th>"
             "<th>倍率中央値</th><th>倍率平均</th>"
             "</tr></thead><tbody>%s</tbody></table></div>" % "".join(trs))
    if not trs:
        table = "<p>倍率を出せる売却成立の結果がまだありません。</p>"

    if median_all != "":
        lede = ('<p class="lede">入札結果 %s件のうち売却成立は %s件。'
                "倍率（売却価額÷見積価額）の中央値は %s です。</p>"
                % (format(len(sales), ","), format(len(sold), ","), fmt_ratio(median_all)))
    else:
        lede = ('<p class="lede">入札結果 %s件のうち売却成立は %s件。'
                "倍率は、収集済みの物件情報と名寄せできた結果がまだ %s件のため未算出です。"
                "週次の蓄積で「掲載中の物件→後日の結果」がつながると付き始めます。</p>"
                % (format(len(sales), ","), format(len(sold), ","), format(matched, ",")))
    body = (section("01", "RATIO", "倍率の分布（売却成立分）", chart)
            + section("02", "DATA", "財産種別ごとの倍率", table))

    if estimates:
        etrs = []
        for r in estimates:
            etrs.append("<tr><td>%s</td><td>%s件</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                html.escape(r["zaisan_type"]), format(int(r["n_listings"]), ","),
                fmt_yen(r["estimate_median"]), fmt_yen(r["estimate_q1"]), fmt_yen(r["estimate_q3"]),
                fmt_yen(r["estimate_min"]), fmt_yen(r["estimate_max"])))
        est_table = ('<div class="table-wrap"><table class="data"><thead><tr>'
                     "<th>財産種別</th><th>物件数</th><th>中央値</th><th>第1四分位</th>"
                     "<th>第3四分位</th><th>最小</th><th>最大</th>"
                     "</tr></thead><tbody>%s</tbody></table></div>" % "".join(etrs))
        est_note = ('<p class="note">母数は収集済みスナップショットの物件 %s件（見積価額のあるもの）。'
                    '売却結果との名寄せを待たずに読める、掲載物件そのものの価格帯です。</p>'
                    % format(sum(int(r["n_listings"]) for r in estimates), ","))
        body += section("03", "ESTIMATE", "種別ごとの見積価額の分布", est_table + est_note)

    foot = "<p>%s</p><p>%s</p>" % (SOURCE, PROCESSED)
    html_doc = render_page("公売の売却倍率まとめ", "PUBLIC AUCTION / SOLD RATIO",
                           "公売の売却倍率まとめ", lede, body, foot)
    with open(html_out, "w", encoding="utf-8") as f:
        f.write(html_doc)
    with open(notify_out, "w", encoding="utf-8") as f:
        f.write(notify_text + "\n")
    print(notify_text)

    url = os.environ.get("DISCORD_WEBHOOK_URL")
    if url:
        req = urllib.request.Request(url, data=json.dumps({"content": notify_text}).encode(),
                                     headers={"Content-Type": "application/json",
                                              "User-Agent": "koubai-tools/0.1"})
        urllib.request.urlopen(req, timeout=30)
        print("notified: discord webhook")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4])
