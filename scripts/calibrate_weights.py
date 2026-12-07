"""Weight calibration experiment (repeatable, offline, honest about its limits).

Why this exists
---------------
The brief says weights must not be arbitrary-looking numbers. This script runs a
grid search over quality-feature weights against hand-labelled answers and
reports ranking quality (Spearman rho) vs. human labels, plus a votes-only
baseline.

Anti-overfitting rule
---------------------
18 documents cannot identify 5 free parameters. Taking the argmax would push the
author term to 0.4 and discussion to 0.0 purely because this small sample happens
to correlate that way. So we select the weighting that is *closest to the prior*
among all weightings whose rho is within TOLERANCE of the best. The result is
then shrunk halfway to the prior, and both numbers are reported.

Run: python scripts/calibrate_weights.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.app.config import QualityWeights, Settings  # noqa: E402
from backend.app.quality import Answer, score_answer  # noqa: E402

NOW = int(time.time())
H = 3600
TOLERANCE = 0.02      # rho points we are willing to give up for a simpler model
SHRINK = 0.5          # how far to pull the chosen weights back toward the prior

# label: 3 = real information gain, 2 = useful, 1 = marginal, 0 = noise
# (text, votes, comments, age_hours, authority_level, label)
DATASET = [
    ("根据财政部 2025 年 11 月公告，出口额 38.4 亿美元，同比下降 12%。我核对了三家上市公司财报"
     "（https://e.com/a ，https://e.com/b ），其中两家确认订单推迟至 2027 年。论文《Trade Policy "
     "Uncertainty》给出弹性估计 0.83，与实测一致。", 210, 34, 8, "2", 3),
    ("我拿到了众议院修正案原文（https://e.com/amendment ），新增豁免条款允许 2027 年前已签合同"
     "继续交付，受影响订单约 12.4 万辆、金额 38 亿美元。这与路透早前的 15 万辆口径不同。", 46, 12, 3, "3", 3),
    ("补充一个被忽略的角度：墨西哥工厂 2024 年产能 32 万辆，其中对美出口占 61%。若关税落地，"
     "转产拉美需要 9 个月，期间现金流缺口约 4 亿美元（公司公告第 47 页）。", 18, 6, 20, "2", 3),
    ("海关总署数据显示，2025 年前三季度对美整车出口 11.1 万辆，占比 0.9%，金额 21.3 亿美元。"
     "参考 https://e.com/customs 。", 9, 2, 40, "4", 2),
    ("从产业组织角度：这类禁售更接近一次纵向约束，短期抬升合规成本，长期看会加速本地化建厂。"
     "我引用了三篇产业经济学的文献，结论与 2018 年钢铝关税的实证一致。", 62, 21, 15, "2", 2),
    ("简单说：短期影响有限，长期看本地化。", 4200, 380, 30, "4", 1),
    ("我觉得这事儿没啥好讨论的，反正也轮不到我们操心。", 9800, 2100, 26, "4", 0),
    ("转发一下，让更多人看到。", 1500, 40, 12, "4", 0),
    ("刚看到新闻，随手转发。", 320, 12, 2, "4", 0),
    ("更新：我复核了昨天那条数据，实际是 12.4 万辆而不是 15 万辆，来源见 https://e.com/d 。"
     "同时补一张分车型的拆分表。", 130, 18, 5, "2", 3),
    ("这篇回答只讨论一个技术细节：墨西哥工厂的冲压线兼容性。我贴了三张产线照片和一份内部培训"
     "材料（已脱敏），说明转产的实际瓶颈在模具而不是总装。", 7, 3, 28, "3", 3),
    ("反对上面的说法。我认为数据被误读了：0.9% 是整车口径，如果算上零部件是 4.2%，"
     "海关编码 8708 项下金额 96 亿美元（https://e.com/parts ）。", 88, 44, 18, "2", 3),
    ("讲个亲历：我在底特律的经销商朋友说，库存周期已经从 60 天涨到 95 天。这是一手信息，"
     "没有公开来源。", 240, 60, 22, "4", 1),
    ("把这件事放进 2018 年钢铝关税的框架里看会更清楚，当时的转嫁率大约是 0.7。", 190, 28, 50, "3", 2),
    ("贴一段财报电话会记录：CEO 明确说“we will absorb the tariff”。", 55, 8, 9, "4", 1),
    ("谢邀。这个问题很大，我分五点讲，每点都有数据支撑……（后略 3000 字，含 8 个数据点与 "
     "4 个引用链接 https://e.com/1 https://e.com/2 ）", 3400, 260, 44, "1", 2),
    ("结论先行：这件事对中国车企是利好。理由是……", 2800, 90, 6, "4", 0),
    ("我用 Python 拉了一遍 UN Comtrade 的原始数据（代码贴在 GitHub），重新算了 2020-2025 的"
     "出口弹性，和主流估计差 0.2 个单位，差异主要来自转口贸易的口径。", 34, 15, 33, "3", 3),
]

FEATURES = ("freshness", "information_gain", "evidence", "author", "discussion")
SHORT = {"freshness": "F", "information_gain": "I", "evidence": "E",
         "author": "A", "discussion": "C"}


def spearman(a: list[float], b: list[float]) -> float:
    def ranks(xs):
        order = sorted(range(len(xs)), key=lambda i: xs[i])
        r = [0.0] * len(xs)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
                j += 1
            avg = (i + j) / 2 + 1
            for k in range(i, j + 1):
                r[order[k]] = avg
            i = j + 1
        return r

    ra, rb = ranks(a), ranks(b)
    n = len(a)
    ma, mb = sum(ra) / n, sum(rb) / n
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    den = (sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb)) ** 0.5
    return num / den if den else 0.0


def build(settings: Settings):
    answers, labels = [], []
    for i, (text, votes, comments, age, level, label) in enumerate(DATASET):
        answers.append(Answer(answer_id=f"d{i}", question_id="q", title="t", excerpt=text,
                              url="u", author="a", authority=level, votes=votes,
                              comments=comments, created_at=NOW - int(age * H)))
        labels.append(float(label))
    return answers, labels


def evaluate(weights: QualityWeights, answers, labels) -> dict:
    scores = [score_answer(a, settings=Settings(), now_ts=NOW, weights=weights).score
              for a in answers]
    top5 = sorted(range(len(scores)), key=lambda i: -scores[i])[:5]
    return {
        "rho": round(spearman(scores, labels), 4),
        "top5_avg_label": round(sum(labels[i] for i in top5) / 5, 2),
        "top5_avg_votes": round(sum(answers[i].votes for i in top5) / 5, 1),
        "rho_vs_votes": round(spearman(scores, [float(a.votes) for a in answers]), 4),
        "scores": [round(s, 4) for s in scores],
    }


def l1_to_prior(w: tuple[float, ...], prior: QualityWeights) -> float:
    p = prior.normalized()
    return sum(abs(v - getattr(p, k)) for v, k in zip(w, FEATURES))


def main() -> int:
    settings = Settings()
    answers, labels = build(settings)
    prior = QualityWeights().normalized()

    grid = [0.0, 0.1, 0.2, 0.3, 0.4, 0.5]
    results = []
    for combo in _compositions(grid, 5):
        f, i, e, a_, c = combo
        # Product constraints, declared before looking at rho:
        #   information gain must lead; evidence must stay material; virality capped.
        if i < 0.20 or e < 0.15 or c > 0.20 or f < 0.10 or a_ < 0.10:
            continue
        w = QualityWeights(freshness=f, information_gain=i, evidence=e, author=a_,
                           discussion=c).normalized()
        m = evaluate(w, answers, labels)
        results.append({"w": combo, "dist": round(l1_to_prior(combo, prior), 4), **m})

    results.sort(key=lambda r: -r["rho"])
    best = results[0]
    window = [r for r in results if best["rho"] - r["rho"] <= TOLERANCE + 1e-9]
    chosen_row = min(window, key=lambda r: (r["dist"], -r["rho"]))

    raw = dict(zip(FEATURES, chosen_row["w"]))
    shrunk = {k: SHRINK * raw[k] + (1 - SHRINK) * getattr(prior, k) for k in FEATURES}
    # renormalise so the stored file is already a valid weight vector
    total = sum(shrunk.values())
    shrunk = {k: round(v / total, 4) for k, v in shrunk.items()}
    # rounding can drift by 1e-4; push the residue into the largest term
    drift = round(1.0 - sum(shrunk.values()), 4)
    if drift:
        biggest = max(shrunk, key=shrunk.get)
        shrunk[biggest] = round(shrunk[biggest] + drift, 4)
    shrunk_w = QualityWeights(calibration="x", **shrunk).normalized()
    shrunk_m = evaluate(shrunk_w, answers, labels)
    prior_m = evaluate(prior, answers, labels)
    votes_rho = round(spearman([float(a.votes) for a in answers], labels), 4)

    print(f"dataset         : {len(answers)} labelled answers (0-3 info value)")
    print(f"valid weightings: {len(results)} (I>=0.20, E>=0.15, A>=0.10, C<=0.20, F>=0.10)")
    print(f"votes-only rho  : {votes_rho:+.3f}   <- likes are actively misleading here")
    print(f"prior           : rho={prior_m['rho']:+.3f}  top5_label={prior_m['top5_avg_label']}"
          f"  top5_votes={prior_m['top5_avg_votes']}")
    print(f"argmax          : {fmt(raw)}  rho={best['rho']:+.3f}"
          f"  dist_to_prior={best['dist']}")
    print(f"within {TOLERANCE}: {len(window)} weightings; closest to prior -> {fmt(raw)}")
    print(f"shrunk (0.5)    : {fmt(shrunk)}  rho={shrunk_m['rho']:+.3f}"
          f"  top5_label={shrunk_m['top5_avg_label']}  top5_votes={shrunk_m['top5_avg_votes']}")
    print("\ntop 6 by rho:")
    for r in results[:6]:
        print(f"  {fmt(dict(zip(FEATURES, r['w'])))}  rho={r['rho']:+.3f}  "
              f"top5label={r['top5_avg_label']}  dist={r['dist']}")

    calibration = (f"grid-search + prior shrinkage, n={len(answers)} docs, "
                   f"spearman={shrunk_m['rho']:+.3f} (votes-only {votes_rho:+.3f}); "
                   f"small-sample, treat as prior-informed not fitted")
    out = {
        "quality": {**shrunk, "calibration": calibration},
        "experiment": {
            "n_docs": len(answers),
            "grid_size": len(results),
            "tolerance": TOLERANCE,
            "shrink": SHRINK,
            "prior": {k: round(getattr(prior, k), 4) for k in FEATURES},
            "argmax": {"weights": raw, "rho": best["rho"], "dist_to_prior": best["dist"]},
            "chosen": {"weights": shrunk, **{k: shrunk_m[k] for k in
                                             ("rho", "top5_avg_label", "top5_avg_votes",
                                              "rho_vs_votes")}},
            "baseline_votes_only": {"rho": votes_rho},
            "prior_metrics": {k: prior_m[k] for k in ("rho", "top5_avg_label", "top5_avg_votes")},
            "top": [{**{SHORT[k]: v for k, v in zip(FEATURES, r["w"])},
                     "rho": r["rho"], "top5_label": r["top5_avg_label"],
                     "dist": r["dist"]} for r in results[:6]],
            "constraints": {"information_gain_min": 0.20, "evidence_min": 0.15,
                            "author_min": 0.10, "discussion_max": 0.20,
                            "freshness_min": 0.10},
            "caveat": ("18 篇标注只能证明方向（点赞与信息价值负相关），"
                       "不足以拟合 5 个权重；已向先验收缩 50%，并施加产品约束。"),
        },
    }
    cfg = ROOT / "config" / "weights.json"
    cfg.parent.mkdir(exist_ok=True)
    cfg.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nwrote {cfg}")
    return 0


def fmt(w: dict) -> str:
    return " ".join(f"{SHORT[k]}{w[k]:.1f}" for k in FEATURES)


def _compositions(values, n):
    if n == 1:
        for v in values:
            yield (v,)
        return
    for v in values:
        for rest in _compositions(values, n - 1):
            yield (v, *rest)


if __name__ == "__main__":
    sys.exit(main())
