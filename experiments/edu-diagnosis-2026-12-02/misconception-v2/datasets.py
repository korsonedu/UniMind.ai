"""Gold labels and inputs for the fixed Eedi split and Chinese numeric check."""

import csv
import io
from collections import defaultdict
from hashlib import sha256
from itertools import combinations
from pathlib import Path
from typing import Optional
from zipfile import ZipFile

from contracts import Case, DiagnosisInput, MisconceptionEntry


CHOICES = "ABCD"
SEED = "unimind-eedi-20261201"
DEFAULT_EEDI_SOURCE = Path.home() / "Downloads" / "eedi-mining-misconceptions-in-mathematics.zip"
DATASET_SHA256 = {
    "train.csv": "31fbea4fdb250fc67a8254aba0764100e89db71a43ea74d2f123ef1c95545187",
    "misconception_mapping.csv": "2b2fd9c031084b11fe486435c823452e5ef1a8edc1fa47ab7fa676ffe141a507",
}


def _read_tables(source: Path) -> dict[str, list[dict[str, str]]]:
    if source.is_dir():
        raw_tables = {name: (source / name).read_bytes() for name in DATASET_SHA256}
    else:
        with ZipFile(source) as archive:
            raw_tables = {name: archive.read(name) for name in DATASET_SHA256}
    tables = {}
    for name, raw in raw_tables.items():
        actual = sha256(raw).hexdigest()
        if actual != DATASET_SHA256[name]:
            raise ValueError(f"Eedi {name} SHA-256 differs from the fixed benchmark: {actual}")
        tables[name] = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline="")))
    return tables


def _sort_key(question_id: int) -> bytes:
    return sha256(f"{SEED}:{question_id}".encode()).digest()


def load_eedi(source: Optional[Path] = None) -> tuple[list[MisconceptionEntry], list[Case], list[Case]]:
    """Return the catalog, full holdout, and first 40 eligible holdout questions."""
    tables = _read_tables(Path(source) if source is not None else DEFAULT_EEDI_SOURCE)
    catalog = [
        MisconceptionEntry(id=str(entry_id), text=text)
        for entry_id, text in sorted(
            (int(row["MisconceptionId"]), row["MisconceptionName"].strip())
            for row in tables["misconception_mapping.csv"]
        )
    ]
    catalog_ids = {entry.id for entry in catalog}
    if len(catalog_ids) != 2587 or len(catalog) != 2587 or any(not entry.text for entry in catalog):
        raise ValueError("Expected 2,587 distinct, nonempty official Eedi misconceptions")

    train = tables["train.csv"]
    questions = {int(row["QuestionId"]): row for row in train}
    if len(questions) != len(train):
        raise ValueError("Expected unique Eedi QuestionId values")
    holdout = sorted(questions, key=_sort_key)[:len(questions) // 5]

    groups = defaultdict(list)
    for question_id in holdout:
        row = questions[question_id]
        correct = row["CorrectAnswer"].strip()
        if correct not in tuple(CHOICES):
            raise ValueError(f"Invalid correct option for Eedi QuestionId {question_id}: {correct!r}")
        options = {choice: row[f"Answer{choice}Text"] for choice in CHOICES}
        for option in CHOICES:
            raw_label = row[f"Misconception{option}Id"].strip()
            if not raw_label:
                continue
            gold_id = str(int(raw_label.removesuffix(".0")))
            key = f"{question_id}_{option}"
            if option == correct or gold_id not in catalog_ids:
                raise ValueError(f"Invalid gold label {gold_id!r} on Eedi case {key}")
            item = DiagnosisInput(
                subject=row["SubjectName"],
                construct=row["ConstructName"],
                question=row["QuestionText"],
                images=[],
                options=options,
                correct_answer=correct,
                student_answer=option,
                catalog=catalog,
            )
            groups[question_id].append(
                Case(key=key, question_id=str(question_id), option=option, gold_id=gold_id, item=item)
            )

    full = [case for question_id in sorted(holdout) for case in groups[question_id]]
    different_gold_pairs = sum(
        left.gold_id != right.gold_id
        for group in groups.values()
        for left, right in combinations(group, 2)
    )
    if (len(holdout), len(full), different_gold_pairs) != (373, 887, 569):
        raise ValueError(
            f"Unexpected fixed Eedi holdout: {len(holdout)} questions, "
            f"{len(full)} cases, {different_gold_pairs} different-gold pairs"
        )

    dev_ids = [qid for qid in holdout if len({case.gold_id for case in groups[qid]}) >= 2][:40]
    if len(dev_ids) != 40:
        raise ValueError(f"Expected 40 Dev questions with different golds, found {len(dev_ids)}")
    dev = [case for question_id in dev_ids for case in groups[question_id]]
    return catalog, full, dev


def load_chinese() -> tuple[list[MisconceptionEntry], list[Case]]:
    """Return the fixed 20-entry catalog and the original numeric-only contrast."""
    catalog = [MisconceptionEntry(id=entry_id, text=text) for entry_id, text in _CHINESE_CATALOG]
    options = {"A": "3/2", "B": "5/2", "C": "2/3", "D": "1/2"}
    question_id = "chinese-fraction"
    cases = []
    for option, gold_id in (("B", "gen_order_of_operations"), ("C", "gen_fraction_add_denom")):
        item = DiagnosisInput(
            subject="通用数学",
            construct="分数混合运算",
            question="下面哪项给出算式 1/2 + 1/3 × 3 的正确结果？",
            images=[],
            options=options,
            correct_answer="A",
            student_answer=option,
            catalog=catalog,
        )
        cases.append(
            Case(
                key=f"{question_id}_{option}",
                question_id=question_id,
                option=option,
                gold_id=gold_id,
                item=item,
            )
        )
    return catalog, cases


# Snapshot of CORE_SUBJECT_MISCONCEPTIONS from the original UniMind catalog.
# Keeping the ID and description pairs here makes the benchmark independent of production imports.
_CHINESE_CATALOG = (
    ("fin_cashflow_t0_discount", "把第0期初始现金流误当成第1期进行折现，或在NPV计算中遗漏期初投入的负号"),
    ("fin_duration_convexity_sign", "混淆麦考利久期与修正久期，或忽略利率上升时债券价格下跌的反向关系与凸性二阶项"),
    ("fin_capm_beta_risk", "混淆系统性风险(β)与总风险(标准差σ)，在CAPM中错误使用标准差替代贝塔系数"),
    ("fin_wacc_tax_shield", "计算WACC加权平均资本成本时忘记对债务成本乘以(1-T)税盾，或误用账面价值替代市场价值权重"),
    ("fin_mm_leverage_value", "混淆无税MM定理与有税MM定理，错误认为财务杠杆在无税条件下能提升公司总价值"),
    ("fin_money_multiplier", "计算货币乘数时遗漏超额准备金率或现金漏损率，误用简单存款乘数1/rd"),
    ("fin_ppp_irp_parity", "混淆购买力平价(PPP)与利率平价(IRP)的升贴水方向，把高利率货币误判为远期升水"),
    ("math_domain_neglected", "求解函数单调性、极值或对数/分式方程时忽略定义域限制，导致增根或区间错误"),
    ("math_derivative_extremum", "误把导数为零(f'(x0)=0)当成极值点的充分条件，未检验左右两侧导数变号"),
    ("math_inequality_sign_flip", "不等式两边同乘或同除负数时忘记改变不等号方向，或未对含参系数分类讨论正负"),
    ("math_sequence_n1_check", "由前n项和Sn求通项an=Sn-S(n-1)时忘记单独验证n=1的情况"),
    ("math_probability_independence", "混淆互斥事件与相互独立事件，误将P(A∪B)=P(A)+P(B)用于非互斥事件或误用乘法公式"),
    ("math_vector_angle_projection", "混淆向量数量积正负与夹角钝锐角关系，漏掉反向共线(180°)或同向共线(0°)的边界情形"),
    ("phys_force_motion_aristotle", "误以为物体维持匀速直线运动需要外力作用，或混淆速度方向与加速度/合外力方向"),
    ("phys_friction_direction_max", "误把动摩擦因数直接用于静摩擦力计算，或误认为摩擦力方向总与物体运动方向相反"),
    ("phys_conservation_condition", "忽略动量守恒或机械能守恒的适用条件，在有外力做功或非弹性碰撞时误套守恒公式"),
    ("phys_em_lenz_direction", "应用楞次定律或左手/右手定则时混淆磁场方向与磁通量变化方向，导致感应电流或安培力方向反向"),
    ("gen_order_of_operations", "违反四则运算优先级(先乘除后加减/括号优先)，按从左到右顺序直接计算"),
    ("gen_fraction_add_denom", "分数相加减时未先通分，直接把分子与分子、分母与分母分别相加"),
    ("gen_sign_distribution", "去括号或移项时漏改负号，或展开(a+b)^2时遗漏交叉项2ab"),
)
