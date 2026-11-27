"""分類字典（§12）：科目 + 內容類型推斷。

`content_type` 對「只搵治療」呢類查詢好有用，唔好省。
"""
from __future__ import annotations

import re

# ── 科目（§12） ───────────────────────────────────────────────────────
SUBJECTS: list[str] = [
    "cardiology", "respiratory", "gastroenterology", "nephrology", "endocrinology",
    "haematology", "oncology", "infectious-disease", "neurology", "rheumatology",
    "dermatology", "psychiatry", "obstetrics-gynaecology", "paediatrics", "surgery",
    "orthopaedics", "emergency-medicine", "anaesthesiology", "radiology", "pathology",
    "pharmacology", "public-health", "general",
]

# 科目關鍵詞（中英對照）→ 用嚟由書名／內容推斷科目
SUBJECT_HINTS: dict[str, list[str]] = {
    "cardiology": ["cardio", "heart", "心臟", "心脏", "心血管", "心衰竭", "heart failure", "ecg", "arrhythm"],
    "respiratory": ["respirat", "lung", "pulmonary", "呼吸", "肺", "asthma", "copd", "肺炎"],
    "gastroenterology": ["gastro", "hepat", "liver", "消化", "胃", "腸", "肝", "ibd"],
    "nephrology": ["nephro", "renal", "kidney", "腎", "肾", "透析", "dialysis"],
    "endocrinology": ["endocrin", "diabet", "thyroid", "內分泌", "内分泌", "糖尿", "甲狀腺", "甲亢"],
    "haematology": ["haemat", "hemat", "blood", "血液", "血癌", "anaemia", "貧血"],
    "oncology": ["onco", "cancer", "tumour", "tumor", "腫瘤", "肿瘤", "癌", "化療"],
    "infectious-disease": ["infect", "microbio", "sepsis", "感染", "傳染", "传染病", "抗生素", "antimicrob"],
    "neurology": ["neuro", "brain", "stroke", "神經", "神经", "腦", "中风", "中風", "癲癇"],
    "rheumatology": ["rheum", "arthrit", "lupus", "風濕", "风湿", "關節"],
    "dermatology": ["dermat", "skin", "皮膚", "皮肤", "濕疹", "湿疹"],
    "psychiatry": ["psychiat", "mental", "精神", "抑鬱", "抑郁", "焦慮", "psychosis"],
    "obstetrics-gynaecology": ["obstet", "gynaec", "gynec", "pregnan", "婦產", "妇产", "產科", "產科", "pregnancy"],
    "paediatrics": ["paediatr", "pediatr", "child", "兒科", "儿科", "neonat", "新生兒"],
    "surgery": ["surg", "外科", "手術", "手术", "operative"],
    "orthopaedics": ["orthopaed", "orthoped", "骨科", "骨折", "fracture", "關節置換"],
    "emergency-medicine": ["emergency", "急症", "急诊", "急救", "resuscitat", "triage"],
    "anaesthesiology": ["anaesthes", "anesthes", "麻醉", "intubat", "airway"],
    "radiology": ["radiol", "imaging", "放射", "影像", "x-ray", "ct scan", "mri", "ultrasound"],
    "pathology": ["patholog", "病理", "histolog", "切片"],
    "pharmacology": ["pharmac", "drug", "藥理", "药理", "藥物", "药物", "dosage"],
    "public-health": ["public health", "epidemi", "公共衛生", "公共卫生", "流行病學", "screening"],
}


def guess_subject(*texts: str) -> str | None:
    """由書名／作者等文字推斷科目。推斷唔到回 None（唔好亂填 general）。"""
    blob = " ".join(t for t in texts if t).lower()
    if not blob.strip():
        return None
    best, best_score = None, 0
    for subject, hints in SUBJECT_HINTS.items():
        score = sum(1 for h in hints if h.lower() in blob)
        if score > best_score:
            best, best_score = subject, score
    return best


# ── 內容類型（§12） ────────────────────────────────────────────────────
CONTENT_TYPE_RULES: list[tuple[str, list[str]]] = [
    ("dosage", ["dosage", "dose", "dosing", "劑量", "剂量", "用藥", "用药"]),
    ("staging", ["staging", "classification", "grading", "分期", "分級", "分级", "分類", "tnm"]),
    ("pathophysiology", ["pathophysiolog", "mechanism", "病理生理", "發病機", "发病机", "機轉"]),
    ("epidemiology", ["epidemiolog", "incidence", "prevalence", "流行病學", "流行病学", "發病率"]),
    ("diagnosis", ["diagnosis", "diagnostic", "investigation", "workup", "assessment",
                   "診斷", "诊断", "檢查", "检查", "評估"]),
    ("treatment", ["treatment", "management", "therapy", "therapeutic", "intervention",
                   "治療", "治疗", "處理", "处理", "處置"]),
    ("complications", ["complication", "併發症", "并发症", "後遺"]),
    ("prognosis", ["prognosis", "prognostic", "outcome", "預後", "预后"]),
    ("prevention", ["prevention", "preventive", "prophylaxis", "screening", "vaccin",
                    "預防", "预防", "篩查", "筛查", "疫苗"]),
    ("presentation", ["clinical manifestation", "symptom", "sign", "presentation",
                      "臨床表現", "临床表现", "症狀", "症状", "病徵"]),
    ("definition", ["definition", "overview", "introduction", "定義", "定义", "概述", "簡介"]),
]


def guess_content_type(title: str | None) -> str | None:
    """由節標題推斷內容類型。推斷唔到回 None。"""
    if not title:
        return None
    low = title.lower()
    for ctype, keywords in CONTENT_TYPE_RULES:
        if any(k in low for k in keywords):
            return ctype
    return None


# ── 章節標題層級判斷（parser 用） ───────────────────────────────────────
CHAPTER_RE = re.compile(
    r"^\s*(?:第\s*[0-9一二三四五六七八九十百零兩两]+\s*[章節节篇部]|"
    r"chapter\s+[0-9ivxlcdm]+|part\s+[0-9ivxlcdm]+)\b",
    re.I)


def looks_like_chapter(title: str) -> bool:
    return bool(CHAPTER_RE.match(title or ""))


# ── 空殼節判斷（陷阱 32） ───────────────────────────────────────────────
# ⚠️ REFERENCES / CHAPTER OUTLINE 呢類節冇實質內容，但長度夠長會佔好多 chunk。
#    實測：中文查詢「甲狀腺結節惡性特徵」嘅 top-3 有 2 條係 `~~REFERENCES~~`。
#    索引時跳過（唔切塊），但 section row 照寫 —— read_section 仲用得到。
SHELL_TITLE_RE = re.compile(
    r"^(?:references|bibliography|further reading|suggested readings?|"
    r"chapter outline|table of contents|contents|"
    r"index|abbreviations|glossary|credits|acknowledg(?:e)?ments)\b",
    re.I)

_MD_DECOR_RE = re.compile(r"[*_~`]+")


def is_shell_section(title: str | None) -> bool:
    """係唔係空殼節（索引時應該跳過）。"""
    return bool(SHELL_TITLE_RE.match(_MD_DECOR_RE.sub("", title or "").strip()))
