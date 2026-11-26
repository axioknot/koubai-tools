#!/usr/bin/env python3
"""公売の収集JSON（物件スナップショット＋入札結果スナップショット）を
全期間分マージし、売却価額÷見積価額の倍率を集計する。

物件は公告が終わると一覧から消えるため、倍率の分析には過去の物件
スナップショットとの名寄せが要る。物件・結果とも全スナップショット
を読み、キーで重複を除いて最新の記録を正とする。

結合キー: （実施局署コード, 公売年度, 公告番号, 公売種別, 売却区分番号）

出力1（sales CSV）: 入札結果1件ごとの行。見積価額・売却価額・倍率・
財産種別・都道府県・開札日・名寄せ成否。
出力2（summary CSV）: 財産種別×都道府県、種別計、全体の3粒度で、
結果件数・売却成立件数・入札なし件数・倍率の中央値/平均/最小/最大。

使い方: python3 koubai_aggregate.py 入力ディレクトリ sales.csv summary.csv
出典: 国税庁 公売情報サイト（国税庁）をもとに作成
"""
import csv
import glob
import json
import os
import statistics
import sys


def load_snapshots(src_dir, pattern):
    out = []
    for path in sorted(glob.glob(os.path.join(src_dir, pattern))):
        with open(path, encoding="utf-8") as f:
            out.append((os.path.basename(path), json.load(f)))
    return out


def main(src_dir, sales_path, summary_path):
    properties = {}
    for fname, snap in load_snapshots(src_dir, "listings_*.json"):
        for p in snap.get("properties", []):
            key = (p.get("kyoku_no", ""), p.get("koubai_nendo", ""),
                   p.get("koubai_no", ""), p.get("koubai_kind", ""),
                   p.get("baikyaku_no_str", ""))
            if all(key):
                properties[key] = p

    groups = {}
    for fname, snap in load_snapshots(src_dir, "results_*.json"):
        for g in snap.get("groups", []):
            gkey = (g.get("kyoku_no", ""), g.get("koubai_nendo", ""),
                    g.get("koubai_no", ""), g.get("koubai_kind", ""))
            if gkey not in groups:
                groups[gkey] = {"header": g, "rows": {}}
            for r in g.get("rows", []):
                groups[gkey]["rows"][r.get("baikyaku_no", "")] = r

    sales = []
    for gkey, g in groups.items():
        h = g["header"]
        for bno, r in g["rows"].items():
            p = properties.get(gkey + (bno,))
            estimate = p.get("estimate_price") if p else None
            sold = r.get("sold_price") or 0
            ratio = ""
            if r.get("has_bid") and estimate:
                ratio = round(sold / estimate, 3)
            sales.append({
                "kyoku_no": gkey[0],
                "bureau": h.get("bureau", "") or (p.get("bureau", "") if p else ""),
                "koubai_nendo": gkey[1],
                "announcement_no": h.get("announcement_no", ""),
                "baikyaku_no": bno,
                "zaisan_type": (p.get("category_label", "") if p else "") or "不明",
                "prefecture": (p.get("prefecture", "") if p else "") or "不明",
                "chimoku": (p.get("chimoku", "") if p else ""),
                "estimate_price": estimate if estimate is not None else "",
                "sold_price": sold if r.get("has_bid") else 0,
                "ratio": ratio,
                "has_bid": 1 if r.get("has_bid") else 0,
                "opening_date": h.get("opening_date", ""),
                "matched_listing": 1 if p else 0,
            })
    sales.sort(key=lambda r: (r["opening_date"], r["kyoku_no"], r["baikyaku_no"]))

    sales_cols = ["kyoku_no", "bureau", "koubai_nendo", "announcement_no", "baikyaku_no",
                  "zaisan_type", "prefecture", "chimoku", "estimate_price", "sold_price",
                  "ratio", "has_bid", "opening_date", "matched_listing"]
    with open(sales_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=sales_cols)
        w.writeheader()
        for row in sales:
            w.writerow(row)

    def summarize(rows):
        sold_rows = [r for r in rows if r["has_bid"]]
        ratios = [r["ratio"] for r in sold_rows if r["ratio"] != ""]
        return {
            "n_results": len(rows),
            "n_sold": len(sold_rows),
            "n_no_bid": len(rows) - len(sold_rows),
            "ratio_median": round(statistics.median(ratios), 3) if ratios else "",
            "ratio_mean": round(statistics.mean(ratios), 3) if ratios else "",
            "ratio_min": min(ratios) if ratios else "",
            "ratio_max": max(ratios) if ratios else "",
        }

    summary = []
    by_tp = {}
    by_type = {}
    for r in sales:
        by_tp.setdefault((r["zaisan_type"], r["prefecture"]), []).append(r)
        by_type.setdefault(r["zaisan_type"], []).append(r)
    for (zt, pref), rows in sorted(by_tp.items()):
        s = summarize(rows)
        s.update({"group_type": "種別×地域", "zaisan_type": zt, "prefecture": pref})
        summary.append(s)
    for zt, rows in sorted(by_type.items()):
        s = summarize(rows)
        s.update({"group_type": "種別計", "zaisan_type": zt, "prefecture": ""})
        summary.append(s)
    s = summarize(sales)
    s.update({"group_type": "全体", "zaisan_type": "", "prefecture": ""})
    summary.append(s)

    sum_cols = ["group_type", "zaisan_type", "prefecture", "n_results", "n_sold",
                "n_no_bid", "ratio_median", "ratio_mean", "ratio_min", "ratio_max"]
    with open(summary_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=sum_cols)
        w.writeheader()
        for row in summary:
            w.writerow(row)

    matched = sum(r["matched_listing"] for r in sales)
    print(f"properties (all snapshots): {len(properties)}, result rows: {len(sales)}, "
          f"matched: {matched}, sold: {sum(r['has_bid'] for r in sales)}")
    print(f"-> {sales_path}")
    print(f"-> {summary_path}")

    # 追加集計: 財産種別ごとの見積価額の分布（全スナップショットの物件が母数）。
    # 売却結果と名寄せできなくても、掲載物件そのものの価格帯は読める。
    est_by_type = {}
    for p in properties.values():
        v = p.get("estimate_price")
        if isinstance(v, (int, float)) and v > 0:
            est_by_type.setdefault(p.get("category_label") or "不明", []).append(v)
    est_rows = []
    for zt, vals in sorted(est_by_type.items(), key=lambda kv: -len(kv[1])):
        if len(vals) >= 4:
            q1, med_q, q3 = statistics.quantiles(vals, n=4, method="inclusive")
        else:
            q1 = q3 = statistics.median(vals)
            med_q = q1
        est_rows.append({
            "zaisan_type": zt,
            "n_listings": len(vals),
            "estimate_median": int(round(med_q)),
            "estimate_q1": int(round(q1)),
            "estimate_q3": int(round(q3)),
            "estimate_min": int(min(vals)),
            "estimate_max": int(max(vals)),
        })
    if "ratio_summary" in summary_path:
        est_path = summary_path.replace("ratio_summary", "estimate_summary")
    else:
        est_path = os.path.splitext(summary_path)[0] + "_estimate_summary.csv"
    est_cols = ["zaisan_type", "n_listings", "estimate_median", "estimate_q1",
                "estimate_q3", "estimate_min", "estimate_max"]
    with open(est_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=est_cols)
        w.writeheader()
        for row in est_rows:
            w.writerow(row)
    print(f"estimate distribution: {sum(r['n_listings'] for r in est_rows)} listings "
          f"in {len(est_rows)} types -> {est_path}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3])
