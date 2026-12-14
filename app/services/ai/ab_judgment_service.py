"""策略 A/B 判定自动化（P3-T3）：对照组 vs 实验组的统计判定与放量建议。

判定口径（§7 效果度量）：
- 样本门槛：每组反馈样本 < MIN_SAMPLE_PER_ARM 时一律 insufficient_data——
  两个比例的差异在样本不足时噪声远大于信号，任何「看起来有效」都不可信；
- 差值置信区间：uplift = 实验组正反馈率 - 对照组正反馈率，按两比例差的正态
  近似给 95% CI（se = sqrt(p1(1-p1)/n1 + p2(1-p2)/n2)）；
- 判定规则：CI 下界 ≥ 5pp → effective（架构文档的有效阈值）；CI 下界 > 0 但
  未达 5pp → promising（继续观察）；CI 上界 < 0 → worse；其余 → no_effect_yet。

纯函数、无 IO：输入是看板已经算出的两臂比例与样本量，输出可直接进 API。
"""
from __future__ import annotations

from typing import Any, Optional

#: 每组最少反馈样本。30 是比例差异检验的常用下限，低于它 CI 宽到没有判读价值。
MIN_SAMPLE_PER_ARM = 30

#: 架构文档定的有效阈值：实验组显著高于对照组 ≥5pp 才算注入有效。
EFFECTIVE_UPLIFT = 0.05

#: 95% 置信水平的 z 值。
_Z_95 = 1.96

#: 判定 → 中文文案（API 直接可用）。
VERDICT_LABELS = {
    "effective": "注入有效（95% CI 下界 ≥ 5pp）",
    "promising": "方向积极但未达 5pp 阈值，继续积累",
    "no_effect_yet": "尚无统计显著效果，先查经验提炼质量",
    "worse": "实验组显著低于对照组，建议排查注入内容",
    "insufficient_data": "样本不足，判定待积累",
}

#: 判定 → 运营建议。
RECOMMENDATIONS = {
    "effective": "scale_up",
    "promising": "keep_testing",
    "no_effect_yet": "keep_testing_and_check_quality",
    "worse": "investigate_and_consider_rollback",
    "insufficient_data": "accumulate_samples",
}


def judge_ab(
    *,
    treatment_rate: Optional[float],
    control_rate: Optional[float],
    treatment_n: int,
    control_n: int,
    min_sample: int = MIN_SAMPLE_PER_ARM,
    effective_uplift: float = EFFECTIVE_UPLIFT,
) -> dict[str, Any]:
    """A/B 判定（纯函数）：两臂比例 + 样本量 → 判定、CI、建议。

    任一臂无比例（无反馈样本）时直接 insufficient_data——「没有反馈」本身就是
    样本不足，而不是「效果为零」。
    """
    treatment_n = max(0, int(treatment_n or 0))
    control_n = max(0, int(control_n or 0))

    if (
        treatment_rate is None
        or control_rate is None
        or treatment_n < min_sample
        or control_n < min_sample
    ):
        return {
            "verdict": "insufficient_data",
            "verdict_label": VERDICT_LABELS["insufficient_data"],
            "recommendation": RECOMMENDATIONS["insufficient_data"],
            "needed_per_arm": max(0, min_sample - min(treatment_n, control_n)),
            "treatment_n": treatment_n,
            "control_n": control_n,
            "uplift": None,
            "ci_lower": None,
            "ci_upper": None,
            "min_sample": min_sample,
        }

    uplift = treatment_rate - control_rate
    import math

    se = math.sqrt(
        treatment_rate * (1 - treatment_rate) / treatment_n
        + control_rate * (1 - control_rate) / control_n
    )
    ci_lower = round(uplift - _Z_95 * se, 4)
    ci_upper = round(uplift + _Z_95 * se, 4)

    if ci_lower >= effective_uplift:
        verdict = "effective"
    elif ci_lower > 0:
        verdict = "promising"
    elif ci_upper < 0:
        verdict = "worse"
    else:
        verdict = "no_effect_yet"

    return {
        "verdict": verdict,
        "verdict_label": VERDICT_LABELS[verdict],
        "recommendation": RECOMMENDATIONS[verdict],
        "needed_per_arm": 0,
        "treatment_n": treatment_n,
        "control_n": control_n,
        "uplift": round(uplift, 4),
        "ci_lower": ci_lower,
        "ci_upper": ci_upper,
        "min_sample": min_sample,
    }
