import json
import os
import random
import threading
import time
from datetime import datetime, timedelta, timezone

import streamlit as stㅁimport json
import os
import random
import threading
import time
from datetime import datetime, timedelta, timezone

import streamlit as st

st.set_page_config(page_title="랜덤 눈싸움", page_icon="❄️")

s = st.session_state

BASE_MY_HP = 20          # 내 기본 최대 HP

# ---------------------------------------------------------------- 눈덩이 목록
# 눈덩이 하나 = {"v": 수치, "t": 종류}
#   t: "snow"(눈덩이) / "ice"(얼음덩이) / "giant"(거대 눈덩이, 회피 불가)
#      / "giant_ice"(거대 얼음덩이, 회피 불가): v = 피해
# 종류별 피해 목록과 레벨별 중요도 일정
#   일정: [(이 레벨부터, (각 피해의 중요도)), ...]  가장 최근에 시작된 칸을 사용
#   첫 칸보다 낮은 레벨에서는 등장하지 않음. 등장 확률 = 중요도 / 등장 가능한 것들의 중요도 합
BALL_GROUPS = {
    "snow": ([1, 3, 5, 9], [
        (1, (5, 13, 13, 9)),
        (40, (2, 3, 3, 2)),
        (50, (0, 0, 0, 0)),
    ]),
    "ice": ([13, 15, 17], [
        (6, (5, 3, 2)),
        (20, (10, 8, 7)),
        (60, (8, 6, 6)),
        (70, (7, 4, 4)),
        (80, (5, 3, 2)),
        (90, (3, 1, 1)),
        (100, (0, 0, 0)),
    ]),
    "giant": ([26, 30, 34], [     # 거대 눈덩이 = 얼음덩이 피해 x 2
        (15, (5, 3, 2)),
        (30, (10, 8, 7)),
    ]),
    "giant_ice": ([52, 60, 68], [  # 거대 얼음덩이 = 거대 눈덩이 피해 x 2
        (50, (5, 3, 2)),
    ]),
}
GIANT_MULT = 2              # 거대 눈덩이 피해 = 대응하는 얼음덩이 피해 x GIANT_MULT


def ice_bonus(level):
    """레벨 10 이후 얼음덩이 추가 피해 (누적).
    레벨이 1 오를 때마다 (그전 레벨 // 10)만큼 더해짐
    → 11~20레벨: +1씩, 21~30레벨: +2씩, 31~40레벨: +3씩 ..."""
    return sum((lv - 1) // 10 for lv in range(11, level + 1))


def draw_ball():
    """현재 레벨에서 등장 가능한 것 중 중요도에 비례해 하나 뽑음"""
    pool, weights = [], []
    for t, (values, schedule) in BALL_GROUPS.items():
        now = [w for lv, w in schedule if s.level >= lv]
        if not now:
            continue                          # 아직 등장 전
        for v, w in zip(values, now[-1]):
            if w > 0:
                pool.append((t, v))
                weights.append(w)
    t, v = random.choices(pool, weights=weights)[0]
    if t == "ice":
        v += ice_bonus(s.level)
    elif t == "giant":                       # 얼음덩이 피해가 오르면 같이 오름
        v += ice_bonus(s.level) * GIANT_MULT
    elif t == "giant_ice":                   # 거대 눈덩이의 2배
        v += ice_bonus(s.level) * GIANT_MULT * 2
    return {"v": v, "t": t}


# ---------------------------------------------------------------- 능력 목록
# kind: passive(상시) / shuffle(섞기 전) / pre(고르기 전) / post(던지기 전)
# eff(lv): 보유 단계(lv)별 효과 수치. lv 1 = 처음 얻음, lv 2 = 1번 강화 ...
# desc: 능력 설명 ({v} = 현재 효과 수치)
# up_name / up: 이미 가진 능력을 다시 얻을 때(강화) 보여줄 이름과 설명
#               ({a} = 지금 수치, {b} = 강화 후 수치, {ro} = 로/으로)
#               up이 없는 능력(상시 능력)은 같은 설명 그대로, 효과만 더해짐
STAMINA_HP = 20             # 체력 훈련: 얻을 때마다 최대 체력 증가량
SACRIFICE_HP = 2            # 피의 희생: 1번 쓸 때마다 잃는 체력
FAST_LOG = 0.25             # 스킬의 무게·피의 희생 로그 간격 (보통의 1/4)
HALF_LOG = 0.5              # 시작 비용·저주의 여한·대기 오염 로그 간격 (보통의 1/2)


def farm_gold(lv=None):
    """파밍으로 얻는 골드: 0.5n^2 + 10n + 100 (n = 지금 레벨) x 파밍 강화 · 탐욕 · 빈곤"""
    n = s.get("level", 1)
    g = (0.5 * n * n + 10 * n + 100) * (100 + eff("farming", lv)) / 100
    g *= 1 + rcount("goldpick")           # 황금 곡괭이: 1개마다 +100%
    return with_greed(g)

ABILITIES = {
    "padding": dict(
        name="패딩 착용", icon="🧥", kind="post", cd=2,
        eff=lambda lv: 5 * lv,                        # 5 → 10 → 15 ...
        desc="사용시 다음 눈덩이로부터\n받는 피해가 {v} 감소합니다",
        up_name="패딩 강화",
        up="패딩 착용의 받는 피해 감소량이 {a}→{b}{ro} 증가합니다"),
    "pebble": dict(
        name="자갈돌 첨가", icon="🪨", kind="passive", cd=0,
        eff=lambda lv: 1 * lv * (1 + rcount("sand")),   # 모래 1개마다 증가량 +100%
        desc="나의 눈덩이의\n데미지가 {v} 증가합니다"),
    "rock": dict(
        name="짱돌 첨가", icon="🗿", kind="post", cd=4,
        eff=lambda lv: 5 * lv,
        desc="사용시 다음 나의 눈덩이의\n데미지가 {v} 증가합니다",
        up_name="짱돌 강화",
        up="짱돌 첨가의 피해 증가량이 {a}→{b}{ro} 증가합니다"),
    "agile": dict(
        name="민첩 훈련", icon="🤸", kind="passive", cd=0,
        eff=lambda lv: agile_gain() * lv,             # 20% → 40% → ... (민첩 망토면 더, 100% 위는 반응속도 저하를 메우는 몫)
        desc="상대방의 눈덩이를\n{v}% 확률로 피합니다"),
    "roll": dict(
        name="구르기", icon="🌀", kind="post", cd=4,
        eff=lambda lv: min(80 + 20 * (lv - 1), 100),  # 80% → 100%
        desc="사용시 다음 상대방의 눈덩이를 {v}% 확률로 피합니다",
        up_name="구르기 강화",
        up="구르기의 회피 확률이 {a}%→{b}%로 증가합니다"),
    "radar": dict(
        name="감지 레이더", icon="🔍", kind="pre", cd=4,
        eff=lambda lv: min(50 * (lv - 1), 100),      # 다른 눈덩이도 알려줄 확률(%): 0 → 50 → 100
        desc="사용시 선택한 눈덩이 1개의\n데미지 정보를 알려줍니다",
        up_name="감지 레이더 강화",
        up="감지 레이더의 추가 정보 확률이 {a}%→{b}%로 증가합니다"),
    "ambi": dict(
        name="양손잡이", icon="🙌", kind="pre", cd=7,
        eff=lambda lv: 40 * (lv - 1),                 # 사용한 턴 내 눈덩이 피해 증가율(%): 0 → 40 → 80
        desc="사용시 눈덩이를\n2개 골라 던집니다",
        up_name="양손잡이 강화",
        up="양손잡이의 피해 증가량이\n+{a}%→+{b}%로 증가합니다"),
    "trap": dict(
        name="가시 함정", icon="🌵", kind="pre", cd=3,
        eff=lambda lv: 8 * lv,                        # 8 → 16 → 24 ...
        desc="사용시 눈덩이를 고르고\n그 눈덩이를 상대가 고르면\n상대가 {v} 피해를 입습니다",
        up_name="가시 함정 강화",
        up="가시 함정의 피해량이\n{a}→{b}{ro} 증가합니다"),
    "stamina": dict(
        name="체력 훈련", icon="💪", kind="passive", cd=0,
        eff=lambda lv: stamina_gain() * lv,           # 1단계마다 최대 체력 +20 (덤벨이 있으면 더)
        desc="나의 최대 체력이\n{v} 증가합니다"),
    "regen": dict(
        name="재생력", icon="🌱", kind="passive", cd=0,
        eff=lambda lv: 1 * lv * (1 + rcount("sprout")),   # 자연의 새싹 1개마다 회복량 +100%
        desc="눈을 고른 후\n체력을 {v} 회복합니다"),
    "ignite": dict(
        name="점화", icon="🔥", kind="shuffle", cd=2,
        eff=lambda lv: 3 * lv,                        # 3 → 6 → 9 ...
        desc="사용시 지정한\n눈덩이를 없애고\n상대방에게 피해를 {v} 줍니다",
        up_name="점화 강화",
        up="점화의 피해량이 {a}→{b}{ro} 증가합니다"),
    "reflect": dict(
        name="반사", icon="🪞", kind="post", cd=8,
        eff=lambda lv: 5 * (lv - 1),                  # 반사된 눈덩이 추가 피해 +5씩
        desc="사용시 적의 눈덩이를\n반사합니다",
        up_name="반사 강화",
        up="반사된 눈덩이의 추가 피해량이 +{a}→+{b}{ro} 증가합니다"),
    "swap": dict(
        name="교체", icon="🔄", kind="post", cd=4,
        eff=lambda lv: 3 * (lv - 1),                  # 교체된 눈덩이 추가 피해 +3씩
        desc="사용시 나의 눈덩이를\n아무도 고르지 않은\n눈덩이로 바꿉니다",
        up_name="교체 강화",
        up="교체된 눈덩이의 추가 피해량이 +{a}→+{b}{ro} 증가합니다"),
    "fishbread": dict(
        name="붕어빵", icon="🐟", kind="post", cd=5,
        eff=lambda lv: 8 * lv,                        # 8 → 16 → 24 ...
        desc="사용시 체력을 {v} 회복합니다",
        up_name="붕어빵 강화",
        up="붕어빵의 체력 회복량이 {a}→{b}{ro} 증가합니다"),
    "greed": dict(
        name="탐욕", icon="🤑", kind="passive", cd=0,
        eff=lambda lv: 20 * lv,                       # 골드 획득량 증가율(%): 20 → 40 → ...
        desc="골드 획득량이\n{v}% 증가합니다"),
    "precision": dict(
        name="정밀 훈련", icon="🎯", kind="passive", cd=0,
        eff=lambda lv: int(20 * (1 + 0.5 * rcount("target")) + 0.5) * lv,   # 20 → 40 ... (과녁이면 더)
        desc="치명타 확률이 {v}% 증가합니다\n초과된 확률은 치명타\n피해 증가로 전환됩니다"),
    "focus": dict(
        name="집중 사격", icon="🔭", kind="post", cd=4,
        eff=lambda lv: min(60 + 40 * (lv - 1), 100),  # 이번 눈덩이 치명타 확률(%): 60 → 100
        desc="사용시 이번 눈덩이의\n치명타 확률이 {v}% 증가합니다",
        up_name="집중 사격 강화",
        up="집중 사격의 치명타 확률\n증가량이 {a}%→{b}%로 증가합니다"),
    "sacrifice": dict(
        name="피의 희생", icon="🫀", kind="post", cd=0,        # 쿨타임 0: 한 턴에 몇 번이든 사용
        eff=lambda lv: 50 * lv,                       # 1번 쓸 때마다 이번 눈덩이 피해 +50% (강화: +100%)
        desc="사용시 체력을 2 잃습니다\n이번 눈덩이의 피해량이 {v}% 늘어납니다",
        up_name="피의 희생 강화",
        up="피의 희생의\n피해량 증가량 {a}%→{b}%"),
    "bloodlust": dict(
        name="살기의 축복", icon="🗡️", kind="post", cd=4,
        eff=lambda lv: 100 * lv,                      # 치명타가 나면 피해 +100% (강화: +200%)
        desc="사용시 이번 눈덩이가\n치명타 발생시\n피해가 {v}% 증가합니다",
        up_name="살기의 축복 강화",
        up="살기의 축복의\n피해량 증가량 {a}%→{b}%"),
    "farming": dict(
        name="파밍", icon="🌾", kind="post", cd=2,
        eff=lambda lv: 50 * (lv - 1),                 # 골드 추가 획득률(%): 0 → 50 → 100 ...
        desc="사용시 턴을 스킵하고\n{v}만큼의 골드를 얻습니다\n매 라운드마다 이 골드량이 증가합니다",
        up_name="파밍 강화",
        up="파밍으로 얻는 골드량이\n50% 증가합니다"),
    "bless": dict(
        name="눈의 축복", icon="✨", kind="shuffle", cd=4,
        eff=lambda lv: 100 * lv,                      # 효과 증가율(%)
        desc="사용시 모든 눈덩이들의\n효과가 {v}% 증가합니다",
        up_name="눈의 축복 강화",
        up="눈의 축복의 강화 효과가\n{a}%→{b}%로 증가합니다"),
    "freeze": dict(
        name="빙결", icon="🧊", kind="pre", cd=5,
        eff=lambda lv: 50 * (lv - 1),                 # 이번 턴 상대가 받는 피해 증가율(%): 0 → 50 → 100
        desc="사용시 상대방이 이번 턴에\n눈덩이를 고르지 않습니다",
        up_name="빙결 강화",
        up="빙결의 피해 증가량이\n+{a}%→+{b}%로 증가합니다"),
    "frost": dict(
        name="동결", icon="💠", kind="shuffle", cd=4,
        eff=lambda lv: 150 * lv,                      # 선택한 눈덩이 피해 증가율(%): 150 → 300 → 450
        desc="사용시 선택한 눈덩이 하나의\n피해를 {v}% 증가시킵니다",
        up_name="동결 강화",
        up="동결의 피해 증가량이\n{a}%→{b}%로 증가합니다"),
    "merge": dict(
        name="눈덩이 결합", icon="🔗", kind="shuffle", cd=2,
        eff=lambda lv: 50 * (lv - 1),                 # 결합된 눈덩이 피해 증가율(%): 0 → 50 → 100 ...
        desc="사용시 두 눈덩이를\n하나의 눈덩이로 합치고\n새 눈덩이를 뽑습니다",
        up_name="눈덩이 결합 강화",
        up="결합된 눈덩이의\n피해 증가량이 +{a}%→+{b}%로\n증가합니다"),
}


# 강화하면 '추가 피해'가 붙는 능력: 설명에 쓰는 말
BONUS_LABEL = {"merge": "결합된 눈덩이의 피해",
               "reflect": "반사된 눈덩이의 피해량",
               "swap": "교체된 눈덩이의 피해량"}


def josa_ro(n):
    """숫자 뒤 조사: 끝자리가 0(영/십/백), 3(삼), 6(육)이면 '으로', 나머지는 '로'"""
    return "으로" if n % 10 in (0, 3, 6) else "로"


def lv_of(k):
    """보유 단계. 없으면 0 (저주 '브레인 스모그'로 이번 레벨 동안 낮아진 만큼 빼고, 1레벨까지)"""
    lv = s.ab_lv.get(k, 0)
    down = s.get("lv_down", {}).get(k, 0)
    if s.get("injured") and ABILITIES[k]["kind"] != "passive":   # 저주 '부상': 첫 턴 사용 능력 레벨 감소
        down += ccount("injury")
    return max(1, lv - down) if lv and down else lv


def eff(k, lv=None):
    lv = lv_of(k) if lv is None else lv
    return ABILITIES[k]["eff"](lv) if lv > 0 else 0


def cd_of(k):
    """쿨타임 (신속 곡괭이: 파밍 -1 / 신속 양손잡이: -2 / 신속의 불꽃: 점화 -1, 최소 1)"""
    cd = ABILITIES[k]["cd"]
    if k == "farming" and rcount("swiftpick"):
        cd = max(1, cd - 1)
    if k == "ambi" and rcount("ambiswift"):     # 신속 양손잡이
        cd = max(1, cd - 2)
    if k == "ignite" and rcount("igniteswift"):  # 신속의 불꽃
        cd = max(1, cd - 1)
    return cd


def desc_of(k, lv=None):
    """현재 보유 단계 기준 설명"""
    current = lv is None                  # 지금 내 능력 설명(사이드바·게임 카드)인지
    lv = max(lv_of(k) if lv is None else lv, 1)
    a = ABILITIES[k]
    if k == "radar":
        p = eff(k, lv)
        return a["desc"] + (f"\n({p}% 확률로 다른 하나의\n눈덩이 정보도 알려줍니다)" if p else "")
    if k == "freeze":
        p = eff(k, lv)
        return a["desc"] + (f"\n(상대가 받는 피해 +{p}%)" if p else "")
    if k in BONUS_LABEL:
        p = eff(k, lv)
        unit = "%" if k == "merge" else ""
        # 설명 끝의 추가 피해 표시는 짧게 (강화 카드 문구는 BONUS_LABEL 그대로)
        label = {"merge": "눈덩이의 피해", "reflect": "눈덩이의 피해량"}.get(k, BONUS_LABEL[k])
        return a["desc"] + (f"\n({label} +{p}{unit})" if p else "")
    if k == "ambi":
        p = eff(k, lv)
        return a["desc"] + (f"\n(눈덩이 피해 +{p}%)" if p else "")
    if k == "farming":                    # 지금 레벨에서 얻을 골드를 그대로 보여줌
        return a["desc"].format(v=f"{farm_gold(lv):,}")
    if k == "agile":                      # 보유 단계 설명은 반응속도 저하를 뺀 실제 확률 (0~100%)
        v = eff(k, lv)
        if current:
            v -= SLOW_P * ccount("slow")
        return a["desc"].format(v=min(max(v, 0), 100))
    return a["desc"].format(v=eff(k, lv))


def up_desc_of(k, lv=None, step=1):
    """이미 가진 능력을 다시 얻을 때(강화) 설명. lv: 지금 단계 (없으면 보유 단계)
    step: 몇 단계 오르는지 (골드 강화를 쓰면 2)"""
    lv = lv_of(k) if lv is None else lv
    a_, b_ = eff(k, lv), eff(k, lv + step)
    if k == "radar" and a_ == 0:
        return f"감지 레이더 사용시\n{b_}% 확률로 다른 하나의\n눈덩이 정보도 알려줍니다"
    if k == "ambi" and a_ == 0:
        return f"양손잡이 능력 사용 후\n눈덩이의 피해량 +{b_}% 증가"
    if k == "freeze" and a_ == 0:
        return f"빙결 사용시 상대방이\n받는 피해 +{b_}% 증가"
    if k in BONUS_LABEL and a_ == 0:
        return f"{BONUS_LABEL[k]} +{b_}{'%' if k == 'merge' else ''}"
    return ABILITIES[k]["up"].format(a=a_, b=b_, ro=josa_ro(b_))


def agile_dodge():
    """민첩 훈련으로 피하는 확률(%) (100%까지)"""
    return min(eff("agile"), 100)


def is_maxed(k):
    """더 강화해도 효과가 그대로면 최대 단계 (확률 100%, 쿨타임 1 등)"""
    lv = lv_of(k)
    if k == "agile":                      # 반응속도 저하로 깎인 만큼은 다시 채울 수 있음
        return lv > 0 and eff(k, lv) - SLOW_P * ccount("slow") >= 100
    return lv > 0 and eff(k, lv + 1) == eff(k, lv)


# 화면 표시용: 상시 능력은 [상시], 나머지(섞기 전·고르기 전·던지기 전)는 모두 [사용 능력]
KIND_LABEL = {"passive": "상시", "shuffle": "사용 능력", "pre": "사용 능력", "post": "사용 능력"}
USE_KIND_MAX = 3        # 사용 능력(섞기 전 / 고르기 전 / 던지기 전)은 종류별 최대 3가지까지 보유

# 능력 등장 중요도 (등장 확률 = 중요도 / 후보 전체 중요도 합)
# 등장 조건을 못 채운 능력(최대 강화, 종류별 3가지 초과, 등장 레벨 조건)은 0
WEIGHT_PASSIVE = 5      # 상시 능력 (가졌든 안 가졌든)
WEIGHT_USE = 2          # 아직 고르지 않은 사용 능력
WEIGHT_OWNED = 6        # 이미 고른 사용 능력 (강화)
# 등장 레벨 조건 (이 레벨을 클리어한 보상부터 등장, 그 전은 중요도 0)
KIND_FROM_LEVEL = {"pre": 4, "shuffle": 7}          # 고르기 전 / 섞기 전
ABILITY_FROM_LEVEL = {"swap": 8, "precision": 10, "focus": 10}   # 교체, 치명타 관련
ONLY_KIND_AT_LEVEL = {1: "passive", 2: "post"}      # 1레벨 보상은 상시만, 2레벨 보상은 던지기 전만
CRIT_MULT = 2                                       # 치명타 피해 배율
ENDLESS_ONLY = {"greed"}                            # 무한모드부터 등장하는 능력


def unlocked(k):
    """지금 레벨의 보상으로 나올 수 있는 능력인지"""
    kind = ABILITIES[k]["kind"]
    only = ONLY_KIND_AT_LEVEL.get(s.level)
    if only and kind != only:
        return False
    if s.level < KIND_FROM_LEVEL.get(kind, 0):
        return False
    if k in ENDLESS_ONLY and not s.get("endless"):     # 무한모드부터 등장
        return False
    return s.level >= ABILITY_FROM_LEVEL.get(k, 0)


def kind_tag(k):
    """[상시] 또는 [섞기 전/고르기 전/던지기 전 · 쿨타임]"""
    a = ABILITIES[k]
    label = KIND_LABEL[a["kind"]]
    if a["kind"] == "passive":
        return label
    return f"{label} · 쿨타임 X" if cd_of(k) < 0 else f"{label} · 쿨타임 {cd_of(k)}라운드"


FINAL_LEVEL = 5    # 이 레벨을 깨면 "클리어!" → 무한모드 도전 여부를 물어봄
OPP_HP = [8, 10, 14, 18, 24, 30, 36, 44, 52, 60]   # 레벨 1~10 상대 HP


def is_classic():
    """클래식 모드 게임인지 (저주·골드·상점·유물 없음, 골드가 생기기 전의 적 체력)"""
    return bool(s.get("classic"))


def classic_opp_hp(level):
    """클래식 모드 적 체력 (골드 시스템이 생기기 직전 버전)
    1~10은 표대로, 그 뒤는 레벨 n → n+1에서 n만큼 증가 / 20~29: x2 / 30부터 5레벨마다 2배"""
    if level <= len(OPP_HP):
        return OPP_HP[level - 1]
    hp = OPP_HP[-1] + sum(range(len(OPP_HP), level))
    if level >= 30:
        hp *= 4 * 2 ** ((level - 30) // 5)
    elif level >= 20:
        hp *= 2
    return hp


def opp_max_hp(level):
    if is_classic():
        return classic_opp_hp(level)
    # 레벨 1~10은 표대로, 그 뒤(무한모드)는 레벨 n → n+1에서 n만큼 증가
    # (10→11: +10, 11→12: +11, 12→13: +12 ...)
    return base_opp_hp(level) * (1 + 2 * ccount("bulk"))   # 저주 '거대화': 1개마다 +200%


HP_STEP_PLUS = 5         # 듀얼 모드 체력 증가량: 10라운드마다 n의 배수 +1, 더하는 값 +5 (2n+5 → 3n+10 → 4n+15 ...)


def base_opp_hp(level):
    if level <= len(OPP_HP):
        return OPP_HP[level - 1]
    # 11라운드부터 레벨 n → n+1 증가량 (듀얼 모드, 10라운드마다 한 단계씩 커짐)
    # 11~20: 2n+5 / 21~30: 3n+10 / 31~40: 4n+15 / ... → t = n // 10 일 때 (t+1)n + 5t
    hp = OPP_HP[-1] + sum((n // 10 + 1) * n + HP_STEP_PLUS * (n // 10) for n in range(len(OPP_HP), level))
    return int(hp * hp_mult(level) * tier_growth(level) + 0.5)


def tier_growth(level):
    """10~49 구간의 매 레벨 추가 증가 (복리): 10~19 +1% / 20~29 +2% / 30~39 +3% / 40~49 +4%
    (50부터는 hp_mult의 매 레벨 +5%가 이어받음)"""
    m = 1.0
    for start, rate in ((10, 0.01), (20, 0.02), (30, 0.03), (40, 0.04)):
        if level >= start:
            m *= (1 + rate) ** (min(level, start + 9) - start + 1)
    return m


def hp_mult(level):
    """적 체력 배율
    20~29: x2 / 30~49: 5레벨마다 2배 / 50~89: 4레벨마다 2배 / 90~99: 2레벨마다 2배 / 100~: 매 레벨 2배
    + 50~: 매 레벨 5%씩 더 / 70~89: 10%씩 더 / 90~99: 20%씩 더 / 100~: 30%씩 더 (모두 복리)"""
    if level < 20:
        return 1
    if level < 30:
        return 2
    if level < 50:
        return 4 * 2 ** ((level - 30) // 5)          # 30: x4 → 45~49: x32
    # 2배가 되는 횟수: 50부터 4레벨마다(54 ... 86) → 90부터 2레벨마다(90, 92 ... 98) → 100부터 매 레벨
    d = (min(level, 89) - 50) // 4                   # 50~89 (89까지 9번)
    if level >= 90:
        d += (min(level, 99) - 90) // 2 + 1          # 90~99 (99까지 5번 더)
    if level >= 100:
        d += level - 99                              # 100~ (매 레벨)
    m = 64 * 2 ** d
    if level >= 70:
        m *= 1.1 ** (min(level, 89) - 69)            # 70~89: 매 레벨 +10%
    if level >= 90:
        m *= 1.2 ** (min(level, 99) - 89)            # 90~99: 매 레벨 +20%
    if level >= 100:
        m *= 1.3 ** (level - 99)                     # 100~: 매 레벨 +30%
    m *= 1.05 ** (level - 49)                        # 50~: 매 레벨 +5% (위 증가와 따로 곱해짐)
    return m


# ---------------------------------------------------------------- 유물 / 상점 (레벨 10, 20, 30 ... 클리어마다 상점)
SHOP_EVERY = 10                 # 이 레벨의 배수를 클리어할 때마다 상점이 찾아옴
SHOP_REROLL_BASE, SHOP_REROLL_UP = 500, 1.5   # 상점 리롤: 500골드, 쓸 때마다 50%씩 비싸짐
RELIC_PRICE_UP = 2              # 같은 유물은 살 때마다 가격 2배 (+100%)
GRADES = {   # 등급: (중요도, 테두리 색)
    "일반": (32, "#9e9e9e"), "희귀": (16, "#43a047"), "영웅": (8, "#8e24aa"),
    "전설": (4, "#fbc02d"), "신화": (2, "#fb8c00"),
}
RELICS = {
    "dumbbell": {"name": "덤벨", "icon": "🏋️‍♂️", "grade": "일반", "price": 4000, "stack": True,
                 "desc": "체력 훈련의 최대 체력\n증가량이 50% 증가합니다"},
    "cloak":    {"name": "민첩 망토", "icon": "🧣", "grade": "일반", "price": 6000, "stack": True,
                 "desc": "민첩 훈련의 회피 확률\n증가량이 50% 증가합니다"},
    "sprout":   {"name": "자연의 새싹", "icon": "🌿", "grade": "일반", "price": 5000, "stack": True,
                 "desc": "재생력의 체력\n회복량이 100% 증가합니다"},
    "gloves":   {"name": "얼음 여왕의 장갑", "icon": "🧤", "grade": "신화", "price": 50000, "stack": False,
                 "desc": "적을 빙결시키고\n양손잡이를 사용하면\n모든 눈덩이를 선택합니다"},
    "gpouch":   {"name": "도박꾼의 주머니", "icon": "👝", "grade": "영웅", "price": 12000, "stack": True,
                 "desc": "랜덤 훈련을 선택시\n10000골드를 얻습니다"},
    "gheart":   {"name": "도박꾼의 심장", "icon": "💗", "grade": "신화", "price": 80000, "stack": False,
                 "desc": "사망시 50% 확률로\n절반의 체력으로 부활합니다"},
    "gdice":    {"name": "도박꾼의 사기 주사위", "icon": "🎰", "grade": "전설", "price": 20000, "stack": True,
                 "desc": "랜덤 훈련이\n1개 더 능력을 제공합니다"},
    "purifier": {"name": "정화자의 장갑", "icon": "🧼", "grade": "전설", "price": 30000, "stack": False,
                 "desc": "5라운드마다 무작위\n저주 하나를 정화합니다"},
    "greedpouch": {"name": "탐욕의 주머니", "icon": "💰", "grade": "희귀", "price": 5000, "stack": True,
                   "desc": "탐욕을 선택시 4000골드를 얻습니다"},
    "target":   {"name": "과녁", "icon": "🎯", "grade": "일반", "price": 6000, "stack": True,
                 "desc": "정밀 훈련의 치명타 확률\n증가량이 50% 증가합니다"},
    "magnifier": {"name": "돋보기", "icon": "🔎", "grade": "영웅", "price": 15000, "stack": True, "max": 2,
                  "desc": "눈덩이를 섞을시 50% 확률로\n눈덩이 하나의 데미지\n정보를 공개합니다"},
    "perfcloak": {"name": "퍼포먼스 망토", "icon": "🎭", "grade": "일반", "price": 2000, "stack": True,
                  "desc": "회피 성공시\n500골드를 얻습니다"},
    "goldpick": {"name": "황금 곡괭이", "icon": "⛏️", "grade": "희귀", "price": 10000, "stack": True,
                 "desc": "파밍의 골드 획득량이\n100% 증폭됩니다"},
    "swiftpick": {"name": "신속 곡괭이", "icon": "⚒️", "grade": "영웅", "price": 20000, "stack": False,
                  "desc": "파밍의 쿨타임이\n1 감소합니다"},
    "gtemper":  {"name": "도박꾼의 장갑", "icon": "🃏", "grade": "희귀", "price": 6000, "stack": True,
                 "desc": "랜덤 훈련의\n등장 확률을 증가시킵니다"},
    "sand":     {"name": "모래", "icon": "⏳", "grade": "일반", "price": 4000, "stack": True,
                 "desc": "자갈돌 첨가의 피해량\n증가량이 100% 증가합니다"},
    "farmrest": {"name": "농부의 쉼터", "icon": "🛖", "grade": "전설", "price": 60000, "stack": True,
                 "desc": "파밍시 체력을 5 회복하고\n최대체력을 1 얻습니다"},
    "giantsword": {"name": "거인학살자의 검", "icon": "🗡️", "grade": "신화", "price": 120000, "stack": False,
                   "desc": "라운드 시작시\n적과 나의 체력 차이의\n40%만큼 피해를 줍니다"},
    "padding2": {"name": "2겹 패딩", "icon": "🥼", "grade": "영웅", "price": 12000, "stack": False,
                 "desc": "패딩 착용의\n데미지 감소량만큼\n보호막을 얻습니다"},
    "padleather": {"name": "패딩 가죽", "icon": "🟫", "grade": "전설", "price": 25000, "stack": False,
                   "desc": "패딩 착용시\n상대방의 피해량 -50%"},
    "padbounce": {"name": "탄력 패딩", "icon": "🎈", "grade": "신화", "price": 60000, "stack": False,
                  "desc": "패딩 착용으로\n감소시킨 피해만큼\n상대방에게 피해를 줍니다"},
    "rocksplit": {"name": "분열 짱돌", "icon": "✂️", "grade": "영웅", "price": 12000, "stack": False,
                  "desc": "짱돌 첨가 사용 후\n다음 두 개의 눈덩이에도\n짱돌 첨가의 20% 효과가\n적용됩니다"},
    "rocksmash": {"name": "강타 짱돌", "icon": "💥", "grade": "전설", "price": 32000, "stack": False,
                  "desc": "짱돌 첨가된 눈덩이가\n상대방의 잃은 체력의\n10%만큼의 추가피해를 줍니다"},
    "rockgiant": {"name": "거대 짱돌", "icon": "⛰️", "grade": "신화", "price": 70000, "stack": False,
                  "desc": "짱돌 첨가된 눈덩이가\n상대방의 최대 체력의\n40%만큼의 추가피해를 줍니다"},
    "rollatk":  {"name": "공격 구르기", "icon": "🤾", "grade": "영웅", "price": 12000, "stack": False,
                 "desc": "구르기 사용시\n다음 나의 눈덩이의\n피해가 20% 증가합니다"},
    "rollchain": {"name": "연속 구르기", "icon": "🔁", "grade": "전설", "price": 30000, "stack": False,
                  "desc": "구르기로 회피 성공시\n구르기의 쿨타임이\n2 감소합니다"},
    "rolltac":  {"name": "전술 구르기", "icon": "🎖️", "grade": "신화", "price": 80000, "stack": False,
                 "desc": "구르기 사용시\n거대 눈덩이를\n회피할 수 있습니다\n(거대 얼음덩이는 회피 불가)"},
    "radarswift": {"name": "신속 레이더", "icon": "⚡", "grade": "영웅", "price": 15000, "stack": False,
             "desc": "감지 레이더가\n조사한 눈덩이의 수만큼\n쿨타임이 감소합니다"},
    "radaramp": {"name": "증폭 레이더", "icon": "📡", "grade": "전설", "price": 20000, "stack": False,
             "desc": "감지 레이더가\n조사한 눈덩이의 피해량이\n20% 증가합니다"},
    "radarclean": {"name": "해체 레이더", "icon": "🧹", "grade": "신화", "price": 40000, "stack": False,
             "desc": "감지 레이더가\n조사한 눈덩이의\n부정적 효과를 제거합니다"},
    "ambiswift": {"name": "신속 양손잡이", "icon": "🤹", "grade": "영웅", "price": 12000, "stack": False,
             "desc": "양손잡이의 쿨타임이\n2 감소합니다"},
    "ambicurse": {"name": "저주 양손잡이", "icon": "🪬", "grade": "전설", "price": 25000, "stack": False,
             "desc": "양손잡이로 고르지 않은\n눈덩이의 피해량이\n50% 감소합니다"},
    "ambismash": {"name": "강타 양손잡이", "icon": "👊", "grade": "신화", "price": 80000, "stack": False,
             "desc": "양손잡이로 던진 눈덩이가\n각각 최대체력의 10%만큼의\n추가피해를 줍니다"},
    "trapbleed": {"name": "출혈 가시", "icon": "🩸", "grade": "영웅", "price": 14000, "stack": False,
             "desc": "가시 함정이 발동시\n같은 데미지를 다음 2턴간\n턴 시작시 줍니다"},
    "trapchain": {"name": "연쇄 가시", "icon": "⛓️", "grade": "전설", "price": 35000, "stack": False,
             "desc": "가시 함정이 발동시\n쿨타임이 2 감소합니다"},
    "trapsmash": {"name": "강타 가시", "icon": "🌵", "grade": "신화", "price": 80000, "stack": False,
             "desc": "가시 함정이\n최대 체력의 10%만큼의\n추가피해를 줍니다"},
    "igniteswift": {"name": "신속의 불꽃", "icon": "🕯️", "grade": "영웅", "price": 12000, "stack": False,
             "desc": "점화의 쿨타임이\n1 감소합니다"},
    "igniteburn": {"name": "소각의 불꽃", "icon": "🔥", "grade": "전설", "price": 28000, "stack": False,
             "desc": "점화 사용시\n같은 데미지를 다음 2턴간\n턴 시작시 줍니다"},
    "ignitesear": {"name": "작열의 불꽃", "icon": "☄️", "grade": "신화", "price": 70000, "stack": False,
             "desc": "점화가 잃은 체력의\n10%만큼의\n추가피해를 줍니다"},
    "mirroramp": {"name": "증폭의 거울", "icon": "🔆", "grade": "영웅", "price": 15000, "stack": False,
             "desc": "반사된 눈덩이의\n피해량이 20% 증가합니다"},
    "glassshard": {"name": "유리 조각", "icon": "🔷", "grade": "전설", "price": 30000, "stack": False,
             "desc": "반사를 사용하지 않아도\n받은 피해량의 10%만큼\n반사합니다"},
    "mirrorgrudge": {"name": "원한의 거울", "icon": "🪞", "grade": "신화", "price": 130000, "stack": False,
             "desc": "반사된 눈덩이가\n나의 눈덩이의 피해량만큼\n데미지가 증가합니다"},
}
# 유물이 강화하는 능력: 그 능력을 가지고 있으면 상점에 나올 중요도 +50%
RELIC_AB = {"dumbbell": "stamina", "cloak": "agile", "sprout": "regen", "target": "precision",
            "goldpick": "farming", "swiftpick": "farming", "greedpouch": "greed", "sand": "pebble",
            "farmrest": "farming", "padding2": "padding", "padleather": "padding", "padbounce": "padding",
            "rocksplit": "rock", "rocksmash": "rock", "rockgiant": "rock",
            "rollatk": "roll", "rollchain": "roll", "rolltac": "roll",
            "radarswift": "radar", "radaramp": "radar", "radarclean": "radar", "ambiswift": "ambi", "ambicurse": "ambi", "ambismash": "ambi", "trapbleed": "trap", "trapchain": "trap", "trapsmash": "trap", "igniteswift": "ignite", "igniteburn": "ignite", "ignitesear": "ignite", "mirroramp": "reflect", "glassshard": "reflect", "mirrorgrudge": "reflect",
            "gloves": ("freeze", "ambi")}       # 콜라보 고유 유물: 두 능력을 모두 가져야 함
RELIC_AB_BONUS = 0.5            # 관련 능력이 있으면 중요도 +50%
FARMREST_HEAL, FARMREST_MAX = 5, 1   # 농부의 쉼터: 파밍시 회복 / 최대 체력 (1개마다)
GIANTSWORD_RATE = 0.4           # 거인학살자의 검: 라운드 시작시 체력 차이의 40%
PADLEATHER_RATE = 0.5           # 패딩 가죽: 패딩 착용시 상대 피해 -50%
ROCKSPLIT_RATE, ROCKSPLIT_N = 0.2, 2   # 분열 짱돌: 다음 눈덩이 2개에 짱돌 20%
ROCKSMASH_RATE = 0.1            # 강타 짱돌: 상대가 잃은 체력의 10% 추가피해
ROCKGIANT_RATE = 0.4            # 거대 짱돌: 상대 최대 체력의 40% 추가피해
ROLLATK_RATE = 20               # 공격 구르기: 구르기 사용시 내 눈덩이 피해 +20%
ROLLCHAIN_CD = 2                # 연속 구르기: 회피 성공시 구르기 쿨타임 -2
RADARAMP_RATE = 20              # 증폭 레이더: 조사한 눈덩이 피해 +20%
AMBICURSE_RATE = 0.5            # 저주 양손잡이: 고르지 않은 눈덩이 피해 -50%
SMASH_MAX_RATE = 0.1            # 강타 양손잡이·강타 가시: 상대 최대 체력의 10% 추가피해
TRAPCHAIN_CD = 2                # 연쇄 가시: 발동시 가시 함정 쿨타임 -2
DOT_TURNS = 2                   # 출혈 가시·소각의 불꽃: 다음 2턴 턴 시작마다 같은 피해
IGNITESEAR_RATE = 0.1           # 작열의 불꽃: 상대가 잃은 체력의 10% 추가피해
MIRRORAMP_RATE = 20             # 증폭의 거울: 반사 피해 +20%
GLASS_RATE = 0.1                # 유리 조각: 받은 피해의 10% 반사


def relic_ab_owned(k):
    """유물이 강화하는 능력을 모두 가지고 있는지 (콜라보는 두 능력 모두)"""
    ab = RELIC_AB.get(k)
    if not ab:
        return False
    return all(a in s.abilities for a in ((ab,) if isinstance(ab, str) else ab))
GPOUCH_GOLD = 10000             # 도박꾼의 주머니: 랜덤 훈련 고를 때 골드 (1개마다)
GHEART_P = 0.5                  # 도박꾼의 심장: 부활 확률
PURIFIER_EVERY = 5              # 정화자의 장갑: 5라운드(레벨)마다 저주 하나 정화
GREEDPOUCH_GOLD = 4000          # 탐욕의 주머니: 탐욕을 고를 때 골드 (1개마다)
MAGNIFIER_P = 0.5               # 돋보기: 섞을 때 1개마다 50% 확률로 눈덩이 하나 정보 공개
PERFCLOAK_GOLD = 500            # 퍼포먼스 망토: 회피 성공 시 골드 (1개마다)


def rcount(k):
    """가진 유물 수 (없으면 0, 클래식 모드는 유물 없음)"""
    return 0 if is_classic() else s.get("relics", {}).get(k, 0)


def relic_price(k):
    """유물 가격: 기본 가격 x 2^(이미 산 개수) x 바가지"""
    return int(RELICS[k]["price"] * RELIC_PRICE_UP ** rcount(k) * price_mult() + 0.5)


def shop_reroll_cost():
    return int(SHOP_REROLL_BASE * SHOP_REROLL_UP ** s.get("shop_reroll_n", 0) * price_mult() + 0.5)


def pick_relics(n):
    """상점 유물 n개 뽑기 (중복 불가 유물은 이미 가졌으면 제외, 중복 가능 유물은 가졌으면 중요도 절반)
    관련 능력(RELIC_AB)을 가지고 있으면 중요도 +50%"""
    pool = [k for k, r in RELICS.items()
            if (r["stack"] and rcount(k) < r.get("max", 10 ** 9)) or not rcount(k)]
    out = []
    while pool and len(out) < n:
        w = [GRADES[RELICS[k]["grade"]][0] * (0.5 if rcount(k) else 1)
             * (1 + RELIC_AB_BONUS if relic_ab_owned(k) else 1) for k in pool]
        k = random.choices(pool, weights=w)[0]
        out.append(k)
        pool.remove(k)
    return out


def next_shop_level(level):
    """다음 상점이 오는 레벨 (처음엔 10, 상점이 올 때마다 10 + 상점 사보타지 x2 라운드 뒤)"""
    return s.get("next_shop") or -(-level // SHOP_EVERY) * SHOP_EVERY


def stamina_gain():
    """체력 훈련 1단계의 최대 체력 증가량 (덤벨 1개마다 +50%)"""
    return int(STAMINA_HP * (1 + 0.5 * rcount("dumbbell")) + 0.5)


def agile_gain():
    """민첩 훈련 1단계의 회피 확률(%) (민첩 망토 1개마다 +50%)"""
    return int(20 * (1 + 0.5 * rcount("cloak")) + 0.5)


def random_count():
    """랜덤 훈련으로 얻는 능력 수 (도박꾼의 사기 주사위 1개마다 +1)"""
    return RANDOM_COUNT + rcount("gdice")


def relic_card(k, price_txt=None):
    """유물 카드: [유물 / 등급 / n골드], 테두리는 등급 색"""
    r = RELICS[k]
    color = GRADES[r["grade"]][1]
    tag = f"유물 / {r['grade']}" + (f" / {price_txt}" if price_txt else "")
    return (f'<div class="ab-card relic" style="border-color:{color};">'
            f'<div class="icon">{r["icon"]}</div><div class="name">{r["name"]}</div>'
            f'<div class="tag" style="color:{color};">[{tag}]</div>'
            f'<div class="desc">{r["desc"].replace(chr(10), "<br>")}</div></div>')


def buy_relic(k):
    """유물 구매: 덤벨은 이미 얻은 체력 훈련 몫까지 늘려줌"""
    before = stamina_gain()
    if k == "purifier":
        s.purifier_n = 0                  # 산 다음 라운드부터 5라운드를 셈
    s.relics[k] = rcount(k) + 1
    if k == "dumbbell" and lv_of("stamina"):
        up = (stamina_gain() - before) * s.ab_lv.get("stamina", 0)
        s.my_max += up
        s.my_hp += up


# ---------------------------------------------------------------- 저주 (레벨 10, 20, 30 ... 클리어마다 하나 선택)
CURSE_FIRST = 10            # 첫 저주: 레벨 10 클리어
# 저주 레벨: 10, 20, 25, 30, 34, 38, 42, 46, 50, 52, 54, 56, 58, 60, 61, 62, 63 ...
# (간격: 10 → 5 두 번 → 4 다섯 번 → 2 다섯 번 → 그 뒤로는 매 레벨)
CURSE_GAPS = [10, 5, 5, 4, 4, 4, 4, 4, 2, 2, 2, 2, 2]


def is_curse_level(level):
    """이 레벨을 클리어하면 저주를 고르는지"""
    return next_curse_level(level) == level


def next_curse_level(level):
    """이 레벨 이상에서 처음으로 저주를 고르는 레벨"""
    lv, i = CURSE_FIRST, 0
    while lv < level:
        lv += CURSE_GAPS[i] if i < len(CURSE_GAPS) else 1
        i += 1
    return lv
CURSES = {
    "miss":    {"name": "실명", "icon": "🥴", "stack": True,
                "desc": "20% 확률로\n적을 맞히지 못합니다"},
    "cold":    {"name": "저체온증", "icon": "🥶", "stack": False,
                "desc": "눈보라가 오면\n나의 피해가 40% 감소합니다"},
    "burden":  {"name": "부담감", "icon": "😰", "stack": False,
                "desc": "나의 체력이 50% 이상일 때\n회복량이 50% 감소합니다"},
    "shield":  {"name": "생체보호막", "icon": "🛡️", "stack": False,
                "desc": "상대방은 한 번에\n최대체력의 80%보다 많이\n체력을 잃을 수 없습니다"},
    "vital":   {"name": "활력 저하", "icon": "😮‍💨", "stack": False,
                "desc": "적 처치 후\n잃은 체력의 50%만\n회복합니다"},
    "weight":  {"name": "스킬의 무게", "icon": "🏋️", "stack": True,
                "desc": "스킬을 쓸 때마다\n체력을 1 잃습니다"},
    "smog":    {"name": "대기 오염", "icon": "🏭", "stack": True,
                "desc": "턴 시작시\n체력을 2 잃습니다"},
    "shock":   {"name": "충격", "icon": "⚡", "stack": True,
                "desc": "체력을 잃을시\n최대 체력을 1 잃습니다"},
    "cost":    {"name": "시작 비용", "icon": "💸", "stack": True,
                "desc": "매 라운드 시작시\n체력을 8 잃습니다"},
    "stormup": {"name": "눈보라의 축복", "icon": "🌪️", "stack": True,
                "desc": "적이 얻는\n눈보라의 효과 +200%"},
    "pile":    {"name": "눈더미", "icon": "⛄", "stack": False,
                "desc": "상대방이 처음 받는\n피해가 80% 감소합니다"},
    "holes":   {"name": "구멍 뚫린 주머니", "icon": "🕳️", "stack": True,
                "desc": "매 턴 시작시\n골드를 1% 잃습니다"},
    "pricey":  {"name": "바가지", "icon": "🏷️", "stack": True,
                "desc": "모든 상품의\n가격이 50% 증가합니다"},
    "grudge":  {"name": "원한", "icon": "😠", "stack": True,
                "desc": "적을 처치시\n최대 체력을 1 잃습니다"},
    "blood":   {"name": "피의 돈", "icon": "🩸", "stack": True,
                "desc": "골드 사용시\n최대 체력을 2 잃습니다"},
    "guilt":   {"name": "죄책감", "icon": "😔", "stack": True,
                "desc": "체력을 잃지 않고 승리시\n최대체력을 2 잃습니다"},
    "tense":   {"name": "긴장", "icon": "😬", "stack": True,
                "desc": "치명타 확률이\n60% 감소합니다"},
    "slow":    {"name": "반응속도 저하", "icon": "🐢", "stack": True,
                "desc": "회피 확률이\n60% 감소합니다"},
    "weather": {"name": "기상 악화", "icon": "🌩️", "stack": True, "max": 2,
                "desc": "라운드 시작시 50% 확률로\n눈보라가 즉시 시작합니다"},
    "limit":   {"name": "제약", "icon": "🔒", "stack": False,
                "desc": "한 턴에 최대 4개의\n스킬만 사용 가능합니다"},
    "demolish": {"name": "철거", "icon": "🏚️", "stack": True,
                 "desc": "가장 높은 레벨의 스킬을\n1레벨로 초기화합니다\n정화시 복구됩니다"},
    "deathtrap": {"name": "죽음의 덫", "icon": "☠️", "stack": True,
                  "desc": "첫 턴 눈덩이 하나에\n덫이 설치됩니다\n그 눈덩이를 고를시\n체력을 20 잃습니다"},
    "cursed":  {"name": "저주 강화", "icon": "🔮", "stack": True,
                "desc": "저주를 선택할시\n최대 체력이 2 감소합니다"},
    "linger":  {"name": "저주의 여한", "icon": "👻", "stack": True,
                "desc": "저주를 받은 후\n다음 라운드는 시작시\n체력을 16 잃습니다"},
    "jam":     {"name": "정화 방해", "icon": "🌀", "stack": False,
                "desc": "정화 능력의 효과가\n랜덤으로 변경됩니다"},
    "lightning": {"name": "번개", "icon": "⛈️", "stack": True,
                  "desc": "눈보라가 올 때\n체력을 12 잃습니다"},
    "heavysnow": {"name": "폭설", "icon": "🌨️", "stack": True,
                  "desc": "눈보라가 올 때\n매 턴 체력을 4 잃습니다"},
    "bulk":    {"name": "거대화", "icon": "🗻", "stack": True,
                "desc": "적의 최대체력이 200% 증가합니다"},
    "oppregen": {"name": "무한 활력", "icon": "♾️", "stack": True,
                 "desc": "매 턴 시작시\n적이 최대 체력의\n5%만큼 회복합니다"},
    "confuse": {"name": "정신 착란", "icon": "😵‍💫", "stack": True,
                "desc": "눈덩이를 고를시\n20% 확률로 다른 눈덩이로 고릅니다"},
    "breath":  {"name": "호흡 곤란", "icon": "🫁", "stack": True,
                "desc": "한 턴마다 능력을\n2개 사용한 후부터\n능력 사용시 최대체력을 1 잃습니다"},
    "dawnfog": {"name": "새벽 안개", "icon": "🌫️", "stack": False,
                "desc": "첫 턴의 경우\n모든 눈덩이의 데미지 정보를\n알 수 없습니다"},
    "brainsmog": {"name": "브레인 스모그", "icon": "🧠", "stack": True,
                  "desc": "능력 사용시\n다른 사용 능력의 레벨이\n이번 라운드 동안\n1 감소합니다"},
    "armor":   {"name": "방어 무장", "icon": "🪖", "stack": True,
                "desc": "첫 턴의 경우\n적이 최대체력의 300%만큼\n보호막을 얻습니다"},
    "suddenfog": {"name": "돌발안개", "icon": "🌁", "stack": True, "max": 4,
                  "desc": "턴 시작시\n25% 확률로 눈덩이 하나의\n데미지 정보를 알 수 없습니다"},
    "snipe":   {"name": "헤더 저격", "icon": "🎯", "stack": True, "max": 2,
                "desc": "턴 시작시 50% 확률로\n가장 높은 레벨의\n사용 능력을 쓸 수 없습니다"},
    "halluc":  {"name": "환각", "icon": "🍄", "stack": False,
                "desc": "눈덩이를 고를시 50% 확률로\n상대방과 내가 고른 눈덩이의\n데미지 정보를\n반대로 알게 됩니다"},
    "poverty": {"name": "빈곤", "icon": "🪙", "stack": True,
                "desc": "얻는 골드량이\n60% 감소합니다"},
    "aftermath": {"name": "저주의 여파", "icon": "💢", "stack": True,
                  "desc": "저주 선택 후\n무작위 사용 능력의\n레벨이 1 감소합니다"},
    "oblivion": {"name": "망각", "icon": "🫥", "stack": True, "max": 3,
                 "desc": "저주 선택지 중 하나가\n미지의 저주가 됩니다"},
    "unknown": {"name": "미지의 저주", "icon": "❓", "stack": True, "instant": True,
                "desc": "무작위 저주 하나를 얻습니다"},
    "halfhp":  {"name": "부담감", "icon": "😥", "stack": True,
                "desc": "매 라운드마다 처음으로\n체력이 절반 이하가 되면\n체력을 12 잃습니다"},
    "witch":   {"name": "마녀의 장난", "icon": "🧙", "stack": True, "instant": True,
                "desc": "무작위 저주 하나를 얻습니다\n다음 저주 선택지가 모두\n미지의 저주가 됩니다"},
    "plating": {"name": "갑옷 무장", "icon": "🛡️", "stack": True,
                "desc": "매 턴 시작시 적이\n최대체력의 20%만큼의\n보호막을 얻습니다"},
    "bleed":   {"name": "출혈", "icon": "🩸", "stack": True,
                "desc": "체력을 잃을시 이번 라운드 동안\n체력을 잃을 때\n체력을 1 더 잃습니다"},
    "injury":  {"name": "부상", "icon": "🤕", "stack": True,
                "desc": "첫 턴에는 모든 사용능력의\n레벨이 일시적으로\n1 감소합니다"},
    "reviveblock": {"name": "부활 차단", "icon": "🚫", "stack": True,
                    "desc": "다음 첫 부활시\n체력을 모두 잃습니다"},
    "revenge": {"name": "복수심", "icon": "😤", "stack": True,
                "desc": "적의 눈덩이의 데미지가\n적이 받은 피해의\n10%만큼 증가합니다"},
    "enlighten": {"name": "눈보라의 계몽", "icon": "🌬️", "stack": True,
                  "desc": "눈보라가 찾아올시\n적의 눈덩이의 데미지가\n나의 눈덩이의 데미지만큼\n증가합니다"},
    "evade":   {"name": "회피", "icon": "💨", "stack": True,
                "desc": "적이 나의 눈덩이를\n20% 확률로 회피합니다"},
    "shopslam": {"name": "상점 강타", "icon": "🔨", "stack": True,
                 "desc": "상점이 올 때\n최대체력을 5 잃습니다"},
    "wheel":   {"name": "상점 사보타지", "icon": "🛞", "stack": True,
                "desc": "매번 상점이 2라운드 더\n늦게 도착합니다"},
    "firststrike": {"name": "선제 타격", "icon": "⚔️", "stack": True,
                    "desc": "20% 확률로\n적이 먼저 던집니다"},
    "concussion": {"name": "뇌진탕", "icon": "💫", "stack": True,
                   "desc": "라운드 시작시\n무작위 사용능력 2개의\n쿨타임이 1 증가합니다"},
}

# 중복된 저주의 설명: 능력처럼 겹친 뒤의 효과로 보여줌 (설명 속 숫자를 개수만큼 바꿈)
# 저주: (1개일 때 문구, 바꿀 문구 틀({v} 자리에 숫자), 개수 → 숫자)
CURSE_STACK_TEXT = {
    "miss":    ("20% 확률로", "{v} 확률로", lambda n: f"{round((1 - 0.8 ** n) * 100)}%"),
    "weight":  ("체력을 1 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{n}"),
    "smog":    ("체력을 2 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{2 * n}"),
    "shock":   ("최대 체력을 1 잃습니다", "최대 체력을 {v} 잃습니다", lambda n: f"{n}"),
    "cost":    ("체력을 8 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{8 * n}"),
    "stormup": ("효과 +200%", "효과 {v}", lambda n: f"+{200 * n}%"),
    "holes":   ("골드를 1% 잃습니다", "골드를 {v} 잃습니다", lambda n: f"{n}%"),
    "pricey":  ("가격이 50% 증가합니다", "가격이 {v} 증가합니다", lambda n: f"{50 * n}%"),
    "grudge":  ("최대 체력을 1 잃습니다", "최대 체력을 {v} 잃습니다", lambda n: f"{n}"),
    "blood":   ("최대 체력을 2 잃습니다", "최대 체력을 {v} 잃습니다", lambda n: f"{2 * n}"),
    "guilt":   ("최대체력을 2 잃습니다", "최대체력을 {v} 잃습니다", lambda n: f"{2 * n}"),
    "tense":   ("60% 감소합니다", "{v} 감소합니다", lambda n: f"{60 * n}%"),
    "slow":    ("60% 감소합니다", "{v} 감소합니다", lambda n: f"{60 * n}%"),
    "weather": ("50% 확률로\n눈보라가 즉시 시작합니다", "50% 확률로 {v}번\n눈보라가 한 단계씩\n즉시 시작합니다",
                lambda n: f"{n}"),
    "deathtrap": ("체력을 20 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{20 * n}"),
    "cursed":  ("최대 체력이 2 감소합니다", "최대 체력이 {v} 감소합니다", lambda n: f"{2 * n}"),
    "linger":  ("체력을 16 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{16 * n}"),
    "lightning": ("체력을 12 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{12 * n}"),
    "heavysnow": ("체력을 4 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{4 * n}"),
    "bulk":    ("200% 증가합니다", "{v} 증가합니다", lambda n: f"{200 * n}%"),
    "oppregen": ("5%만큼", "{v}만큼", lambda n: f"{5 * n}%"),
    "confuse": ("20% 확률로", "{v} 확률로", lambda n: f"{round((1 - 0.8 ** n) * 100)}%"),
    "breath":  ("최대체력을 1 잃습니다", "최대체력을 {v} 잃습니다", lambda n: f"{n}"),
    "brainsmog": ("동안\n1 감소합니다", "동안\n{v} 감소합니다", lambda n: f"{n}"),
    "armor":   ("300%만큼", "{v}만큼", lambda n: f"{300 * n}%"),
    "suddenfog": ("25% 확률로", "25% 확률로 {v}번", lambda n: f"{n}"),
    "snipe":   ("50% 확률로", "50% 확률로 {v}번", lambda n: f"{n}"),
    "poverty": ("60% 감소합니다", "{v} 감소합니다", lambda n: f"{60 * n}%"),
    "aftermath": ("레벨이 1 감소합니다", "레벨이 {v} 감소합니다", lambda n: f"{n}"),
    "oblivion": ("중 하나가", "중 {v}개가", lambda n: f"{n}"),
    "halfhp":  ("체력을 12 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{12 * n}"),
    "plating": ("20%만큼의", "{v}만큼의", lambda n: f"{20 * n}%"),
    "bleed":   ("체력을 1 더 잃습니다", "체력을 {v} 더 잃습니다", lambda n: f"{n}"),
    "injury":  ("\n1 감소합니다", "\n{v} 감소합니다", lambda n: f"{n}"),
    "reviveblock": ("다음 첫 부활시", "다음 {v}번의 부활시", lambda n: f"{n}"),
    "revenge": ("10%만큼", "{v}만큼", lambda n: f"{10 * n}%"),
    "enlighten": ("데미지만큼\n", "데미지의 {v}만큼\n", lambda n: f"{n}배"),
    "evade":   ("20% 확률로", "{v} 확률로", lambda n: f"{round((1 - 0.8 ** n) * 100)}%"),
    "shopslam": ("최대체력을 5 잃습니다", "최대체력을 {v} 잃습니다", lambda n: f"{5 * n}"),
    "wheel":   ("2라운드 더", "{v}라운드 더", lambda n: f"{2 * n}"),
    "firststrike": ("20% 확률로", "{v} 확률로", lambda n: f"{round((1 - 0.8 ** n) * 100)}%"),
    "concussion": ("쿨타임이 1 증가합니다", "쿨타임이 {v} 증가합니다", lambda n: f"{n}"),
}


def curse_desc(k, n=1, before=0):
    """저주 설명 (n개를 가졌을 때의 효과)
    before: 지금 가진 개수 (주면 '120%→180%'처럼 바뀌는 양을 보여줌)"""
    d = CURSES[k]["desc"]
    if k in CURSE_STACK_TEXT and (n > 1 or before):
        old, tpl, val = CURSE_STACK_TEXT[k]
        v = f"{val(before)}→{val(n)}" if before else val(n)
        d = d.replace(old, tpl.format(v=v))
    return d
MISS_P = 0.2                # 실명 1개당 빗나갈 확률 (여러 개면 각각 따로 판정)
COLD_MULT = 0.6             # 저체온증: 눈보라 중 내 피해 x0.6
BURDEN_LINE = 0.5           # 부담감: 체력이 최대의 50% 이상이면
BURDEN_MULT = 0.5           # 회복량 x0.5
SHIELD_CAP = 0.8            # 생체보호막: 한 번에 최대체력의 80%까지만
VITAL_RATE = 0.5            # 활력 저하: 잃은 체력의 50%만 회복
WEIGHT_HP = 1               # 스킬의 무게: 능력 사용 1번에 잃는 체력
SMOG_HP = 2                 # 대기 오염: 턴 시작마다 잃는 체력
SHOCK_MAX = 1               # 충격: 체력을 잃을 때마다 줄어드는 최대 체력
COST_HP = 8                 # 시작 비용: 레벨(라운드) 시작마다 잃는 체력
PILE_MULT = 0.2             # 눈더미: 상대가 처음 받는 피해 x0.2
HOLES_RATE = 0.01           # 구멍 뚫린 주머니: 턴 시작마다 골드 1% 잃음
PRICEY_UP = 0.5             # 바가지: 가격 +50%
GRUDGE_MAX = 1              # 원한: 적 처치마다 최대 체력 -1
BLOOD_MAX = 2               # 피의 돈: 골드 사용마다 최대 체력 -2
GUILT_MAX = 2               # 죄책감: 체력을 잃지 않고 이기면 최대 체력 -2
TENSE_P = 60                # 긴장: 치명타 확률 -60%p
SLOW_P = 60                 # 반응속도 저하: 회피 확률 -60%p
WEATHER_P = 0.5             # 기상 악화: 라운드(레벨) 시작마다 50% 확률로 눈보라 한 단계 (2개면 2단계까지)
DEATHTRAP_HP = 20           # 죽음의 덫: 덫이 있는 눈덩이를 고르면 잃는 체력 (1개마다)
OPPREGEN_RATE = 0.05        # 무한 활력: 턴 시작마다 적이 최대 체력의 5% 회복 (1개마다)
CONFUSE_P = 0.2             # 정신 착란: 다른 눈덩이로 바뀔 확률 (1개마다 따로 판정)
BREATH_FREE = 2             # 호흡 곤란: 한 턴에 이만큼 쓴 뒤부터
BREATH_MAX = 1              # 호흡 곤란: 능력 사용마다 최대 체력 -1 (1개마다)
ARMOR_RATE = 3.0            # 방어 무장: 첫 턴 적 보호막 = 최대 체력의 300% (1개마다)
SUDDENFOG_P = 0.25          # 돌발안개: 1개마다 25% 확률로 눈덩이 하나 정보 숨김
SNIPE_P = 0.5               # 헤더 저격: 1개마다 50% 확률로 가장 높은 레벨의 사용 능력 봉인
HALLUC_P = 0.5              # 환각: 50% 확률로 내 눈덩이·상대 눈덩이 정보가 뒤바뀌어 보임
POVERTY_RATE = 0.6          # 빈곤: 골드 획득량 -60% (1개마다)
HALFHP_LOSS = 12            # 부담감(절반): 라운드에서 처음 체력이 절반 이하가 되면 잃는 체력 (1개마다)
PLATING_RATE = 0.2          # 갑옷 무장: 턴 시작마다 적 보호막 = 최대 체력의 20% (1개마다)
BLEED_HP = 1                # 출혈: 이번 라운드에 체력을 잃은 뒤로 잃을 때마다 +1 (1개마다)
REVENGE_RATE = 0.1          # 복수심: 적 눈덩이 피해 + 적이 받은 피해의 10% (1개마다)
EVADE_P = 0.2               # 회피: 적이 내 눈덩이를 피할 확률 (1개마다 따로 판정)
SHOPSLAM_MAX = 5            # 상점 강타: 상점이 올 때 최대 체력 -5 (1개마다)
WHEEL_DELAY = 2             # 상점 사보타지: 상점이 2라운드씩 늦게 옴 (1개마다)
FIRSTSTRIKE_P = 0.2         # 선제 타격: 적이 먼저 던질 확률 (1개마다 따로 판정)
CONCUSSION_N = 2            # 뇌진탕: 라운드 시작마다 사용 능력 2개 쿨타임 +1 (1개마다)
STORMUP_RATE = 2            # 눈보라의 축복: 적이 얻는 눈보라 효과 +200% (1개마다)
LIGHTNING_HP = 12           # 번개: 눈보라가 올 때 잃는 체력 (1개마다)
HEAVYSNOW_HP = 4            # 폭설: 눈보라 중 매 턴 잃는 체력 (1개마다)
LINGER_HP = 16              # 저주의 여한: 저주를 받은 다음 라운드 시작 때 잃는 체력 (1개마다)
CURSED_MAX = 2              # 저주 강화: 저주를 고를 때마다 최대 체력 -2 (1개마다)
LIMIT_USES = 4              # 제약: 한 턴에 쓸 수 있는 능력 수 (섞기 전·고르기 전·던지기 전 합쳐서)


def demolish():
    """저주 '철거': 가장 높은 레벨의 능력을 1레벨로 (같으면 무작위). 안내 문구를 돌려줌"""
    top = max((lv_of(k) for k in s.abilities), default=0)
    s.demolished = s.get("demolished") or []      # 정화로 되돌릴 수 있게 기록 (철거 1개마다 하나)
    if top <= 1:
        s.demolished.append(None)
        return "🏚️ 철거! 2레벨 이상인 능력이 없어 아무 일도 일어나지 않았어요"
    k = random.choice([k for k in s.abilities if lv_of(k) == top])
    if k == "stamina":                    # 체력 훈련: 늘었던 최대 체력도 되돌림
        lose_max_hp(stamina_gain() * (top - 1))
    s.ab_lv[k] = 1
    s.demolished.append((k, top))
    a = ABILITIES[k]
    return f"🏚️ 철거! {a['icon']} {a['name']}{josa_i(a['name'])} {top}레벨에서 1레벨로 초기화됐어요"


def remove_curse(k):
    """저주 하나 없애기 (정화). 철거를 없애면 초기화됐던 능력을 원래 레벨로 되돌림. 덧붙일 안내를 돌려줌"""
    if s.curses.get(k, 0) > 1:
        s.curses[k] -= 1
    else:
        s.curses.pop(k, None)
    if k != "demolish" or not s.get("demolished"):
        return ""
    rec = s.demolished.pop()
    if not rec or rec[0] not in s.abilities:
        return ""
    ab, old = rec
    now = lv_of(ab)
    if old <= now:
        return ""
    if ab == "stamina":                   # 체력 훈련: 줄었던 최대 체력도 다시
        s.my_max += stamina_gain() * (old - now)
        s.my_hp += stamina_gain() * (old - now)
    s.ab_lv[ab] = old
    a = ABILITIES[ab]
    return f" · {a['icon']} {a['name']} {old}레벨로 복구"


def josa_i(word):
    """받침이 있으면 '이', 없으면 '가'"""
    ch = word[-1]
    return "이" if "가" <= ch <= "힣" and (ord(ch) - 0xAC00) % 28 else "가"


def limit_reached():
    """저주 '제약': 이번 턴에 이미 최대 개수만큼 능력을 썼는지"""
    return ccount("limit") > 0 and s.get("turn_uses", 0) >= LIMIT_USES


def lose_max_hp(n):
    """최대 체력 감소 (0까지, 넘친 체력은 잘라냄). 실제로 줄어든 양을 돌려줌
    0이 되면 다음 라운드(레벨)나 턴이 시작될 때 쓰러짐"""
    n = min(n, s.my_max)
    if n <= 0:
        return 0
    s.my_max -= n
    s.my_hp = min(s.my_hp, s.my_max)
    return n


def lose_gold_holes(p):
    """저주 '구멍 뚫린 주머니': 턴 시작마다 골드 1%씩 (여러 개면 개수만큼)"""
    n = int(s.get("gold", 0) * HOLES_RATE * ccount("holes"))
    if n > 0:
        s.gold -= n
        p.step(f"🕳️ 구멍 뚫린 주머니! 골드 {n:,} 잃음", pause=0.5)


def ccount(k):
    """가진 저주 수 (없으면 0, 클래식 모드는 저주 없음)"""
    return 0 if is_classic() else s.get("curses", {}).get(k, 0)


CURSE_WEIGHT_NEW = 5        # 아직 없는 저주의 등장 중요도
CURSE_WEIGHT_OWNED = 2      # 이미 가진 저주(중복)의 등장 중요도


def make_curse_offer():
    """저주 선택지 3개 (마녀의 장난: 모두 미지의 저주 / 망각: 1개마다 하나씩 미지의 저주)"""
    if s.get("witch_next"):
        s.witch_next = False
        return ["unknown"] * 3
    offer = pick_curses(3)
    for _ in range(ccount("oblivion")):
        idx = [i for i, k in enumerate(offer) if k != "unknown"]
        if idx:
            offer[random.choice(idx)] = "unknown"
    return offer


def take_curse(k):
    """저주 하나 받기 (선택·미지의 저주·마녀의 장난 공통). 안내 문구 목록을 돌려줌"""
    msgs = []
    c = CURSES[k]
    if k in ("unknown", "witch"):         # 즉시형: 무작위 저주를 얻음 (이 저주 자체는 남지 않음)
        got = pick_curses(1, exclude_instant=True)
        if got:
            g = CURSES[got[0]]
            msgs.append(f"{c['icon']} {c['name']}! {g['icon']} {g['name']} 저주를 얻었어요")
            msgs += take_curse(got[0])
        if k == "witch":
            s.witch_next = True           # 다음 저주 선택지는 모두 미지의 저주
            msgs.append("🧙 다음 저주 선택지는 모두 미지의 저주예요")
        return msgs
    s.curses[k] = s.curses.get(k, 0) + 1
    if k == "demolish":                   # 철거: 고르는 즉시 효과
        msgs.append(demolish())
    if k == "wheel" and s.get("next_shop"):   # 상점 사보타지: 다음 상점도 2라운드 늦게
        s.next_shop += WHEEL_DELAY
    held = ccount("cursed") - (1 if k == "cursed" else 0)   # 이번에 고른 저주 강화는 빼고
    if held:                              # 저주 강화: 저주를 고를 때마다 최대 체력 감소
        lost = lose_max_hp(CURSED_MAX * held)
        if lost:
            msgs.append(f"🔮 저주 강화! 최대 체력 -{lost}")
    for _ in range(ccount("aftermath")):  # 저주의 여파: 무작위 사용 능력 레벨 -1 (1개마다)
        cand = [a for a in s.abilities if ABILITIES[a]["kind"] != "passive" and s.ab_lv.get(a, 0) > 1]
        if cand:
            a = random.choice(cand)
            s.ab_lv[a] -= 1
            ab = ABILITIES[a]
            msgs.append(f"💢 저주의 여파! {ab['icon']} {ab['name']} 레벨 {s.ab_lv[a] + 1}→{s.ab_lv[a]}")
    s.linger_pending = True               # 저주의 여한: 다음 라운드 시작 때
    return msgs


def pick_curses(n, exclude_instant=False):
    """저주 n개 뽑기 (한 번만 가질 수 있는 저주는 이미 가졌으면 제외)
    중요도: 아직 없는 저주 5, 이미 가진 저주(중복) 2"""
    pool = [k for k, c in CURSES.items()
            if ((c["stack"] and ccount(k) < c.get("max", 10 ** 9)) or not ccount(k))
            and not (exclude_instant and c.get("instant"))]
    out = []
    while pool and len(out) < n:
        k = random.choices(pool, weights=[CURSE_WEIGHT_OWNED if ccount(x) else CURSE_WEIGHT_NEW
                                          for x in pool])[0]
        out.append(k)
        pool.remove(k)
    return out


def curse_hit(n):
    """상대에게 주는 피해에 저주 적용 → (최종 피해, 저주 배율, 저주가 적용됐는지)
    저체온증(눈보라 중 x0.6) → 눈더미(이번 레벨 첫 피해 x0.2) → 생체보호막(최대체력 80%까지)"""
    if n <= 0:
        return n, 1, False
    m = 1.0
    if ccount("cold") and storm_stage():
        m *= COLD_MULT
    if ccount("pile") and not s.get("pile_used"):
        m *= PILE_MULT
        s.pile_used = True
    out = int(n * m + 0.5) if m != 1 else n
    capped = False
    cap = int(opp_max_hp(s.level) * SHIELD_CAP)
    if ccount("shield") and out > cap:
        out, capped = cap, True
    return out, m, (m != 1 or capped)


def hit_tail(label_parts, mult, total):
    """'저주 & 치명타! 1.2배 피해! 총 피해 n' 모양의 뒷부분"""
    label = " & ".join(label_parts) + "!"
    times = f" {mult:g}배 피해!" if round(mult, 2) != 1 else ""
    return f"{label}{times} 총 피해 {total}"


def curse_heal(n, hp_now):
    """부담감: 체력이 50% 이상이면 회복량 절반 → (회복량, 저주 적용 여부)"""
    if ccount("burden") and hp_now >= s.my_max * BURDEN_LINE:
        return int(n * BURDEN_MULT + 0.5), True
    return n, False


def turn_start_curses(p, first):
    """턴 시작 저주: 새벽 안개(첫 턴)·돌발안개·헤더 저격·무한 활력·방어 무장(첫 턴)"""
    if first and ccount("dawnfog"):                       # 새벽 안개: 첫 턴 모든 눈덩이 정보 숨김
        for b in s.balls:
            b["fog"] = True
        p.step("🌫️ 새벽 안개! 눈덩이의 피해를 알 수 없어요", pause=0.8)
    hidden = 0
    for _ in range(ccount("suddenfog")):                  # 돌발안개: 1개마다 25%로 하나씩 숨김
        clear = [b for b in s.balls if not b.get("fog")]
        if clear and random.random() < SUDDENFOG_P:
            random.choice(clear)["fog"] = True
            hidden += 1
    if hidden:
        p.step(f"🌁 돌발안개! 눈덩이 {hidden}개의 피해를 알 수 없어요", pause=0.8)
    for _ in range(ccount("snipe")):                      # 헤더 저격: 가장 높은 레벨의 사용 능력 봉인
        cand = [i for i, k in enumerate(s.abilities)
                if ABILITIES[k]["kind"] != "passive" and i not in s.sniped]
        if cand and random.random() < SNIPE_P:
            top = max(lv_of(s.abilities[i]) for i in cand)
            i = random.choice([i for i in cand if lv_of(s.abilities[i]) == top])
            s.sniped.add(i)
            a = ABILITIES[s.abilities[i]]
            p.step(f"🎯 헤더 저격! {a['icon']} {a['name']} 이번 턴 사용 불가", pause=0.8)
    if first and ccount("armor"):                         # 방어 무장: 첫 턴 적 보호막
        s.opp_shield = int(opp_max_hp(s.level) * ARMOR_RATE * ccount("armor"))
        p.step(f"🪖 방어 무장! 상대 보호막 +{s.opp_shield:,}", pause=0.8)
    if ccount("plating"):                                 # 갑옷 무장: 매 턴 적 보호막 (방어 무장에 더해짐)
        n = int(opp_max_hp(s.level) * PLATING_RATE * ccount("plating"))
        s.opp_shield = s.get("opp_shield", 0) + n
        p.sh["opp"] += n
        p.step(f"🛡️ 갑옷 무장! 상대 보호막 +{n:,}", pause=0.6)
    if not first and ccount("oppregen"):                  # 무한 활력: 적 회복
        n = int(opp_max_hp(s.level) * OPPREGEN_RATE * ccount("oppregen") + 0.5)
        before = p.hp["opp"]
        p.step(f"♾️ 무한 활력! 상대 체력 {n:,} 회복", opp=n, pause=0.6)
        if p.hp["opp"] == before:                         # 이미 가득이면 로그 생략
            p.steps.pop()


def maxhp_zero_death(p):
    """최대 체력이 0이면 (라운드·턴 시작 때) 바로 쓰러짐"""
    if p.my_max <= 0 and not any(st_.get("do") == "lose" for st_ in s.queue + p.steps):
        p.step("💀 최대 체력이 0이 되어 쓰러졌어요!", pause=0.6)
        p.do("lose")
        return True
    return False


def curse_hp_loss(p, msg_icon, name, n, speed=1.0):
    """저주로 체력을 잃는 단계 추가 (죽으면 패배). speed: 로그 간격 배율 (0.25면 4배 빠르게)"""
    if n <= 0 or p.dead("my"):
        return
    p.step(f"{msg_icon} {name}! 체력 {n} 잃음", my=-n, pause=0.5, fx="hurt", speed=speed)
    if p.dead("my"):
        p.do("lose")


DRAIN_TIME = 0.3   # 체력 변화량이 HP에 다 반영되는 데 걸리는 기준 시간(초). 변화량이 클수록 빠르게



# ---------------------------------------------------------------- 상태 관리
def new_round():
    s.balls = [draw_ball() for _ in range(3)]   # 이번 라운드 눈덩이 3개
    s.phase = "show"                      # show -> pick -> throw
    s.my_idxs = []
    s.ai_idx = None
    s.mode = None                         # None / ignite / merge / detect / double / trap
    s.sel = []                            # 결합·양손잡이에서 고른 눈덩이들
    s.mode_idx = None                     # 지금 쓰는 능력(보유 슬롯 번호)
    s.detected = []
    s.radar_found = []                    # 감지 레이더로 조사한 눈덩이 (증폭·해체 레이더)
    s.radar_msg = None                    # 감지 레이더 강화로 추가 정보를 얻었을 때 안내
    s.trap_idx = None                     # 가시 함정을 설치한 눈덩이 번호
    s.swap_from = None                    # 교체 전 내 눈덩이 번호 (교체 취소용)
    s.ambi_used = False                   # 이번 턴에 양손잡이를 썼는지
    s.throw_pending = False               # 던지기를 눌렀는지 (두 번 눌러도 한 번만 던짐)
    s.active = set()                      # 이번 라운드에 켜 둔 '던지기 전' 능력(보유 슬롯 번호)
    s.turn_uses = 0                       # 저주 '제약': 이번 턴에 쓴 능력 수
    s.sac_n = 0                           # 피의 희생: 이번 턴에 쓴 횟수
    s.sniped = set()                      # 저주 '헤더 저격': 이번 턴 못 쓰는 능력
    s.halluc_on = False                   # 저주 '환각': 이번 턴 정보가 뒤바뀌어 보이는지
    s.confused = False                    # 저주 '정신 착란'이 이번 턴에 발동했는지


def start_level(level):
    prev_hp = s.get("my_hp", 0) + s.get("my_delta", 0)
    s.level = level
    s.turn = 1                            # 이 레벨에서 몇 번째 턴인지 (눈보라 판정용)
    s.pile_used = False                   # 저주 '눈더미': 이번 레벨 상대가 처음 받는 피해인지
    s.my_shield = s.opp_shield = 0        # 보호막
    s.lv_down = {}                        # 저주 '브레인 스모그': 이번 레벨 동안 낮아진 능력 레벨
    s.hp_lost_lv = False                  # 저주 '죄책감': 이번 레벨에 체력을 잃었는지
    s.bleed_on = False                    # 저주 '출혈': 이번 라운드에 체력을 잃었는지
    s.halfhp_used = False                 # 저주 '부담감'(절반): 이번 라운드에 발동했는지
    s.opp_taken = 0                       # 저주 '복수심': 이번 라운드에 적이 받은 피해
    s.injured = ccount("injury") > 0      # 저주 '부상': 첫 턴만
    s.dots = []                           # 출혈 가시·소각의 불꽃: 다음 턴들에 줄 피해
    s.slam_msg = None
    s.curse_msg = None
    # 저주 '기상 악화': 1개마다 50% 확률로 눈보라가 한 단계씩 바로 시작 (최대 2단계)
    s.storm_forced = sum(random.random() < WEATHER_P for _ in range(min(ccount("weather"), 2)))
    s.grudge_msg = s.shop_msg = None
    if level > 1 and ccount("vital"):     # 저주 '활력 저하': 잃은 체력의 50%만 회복
        prev_hp = min(max(prev_hp, 1), s.my_max)
        s.my_hp = min(s.my_max, prev_hp + int((s.my_max - prev_hp) * VITAL_RATE + 0.5))
    else:
        s.my_hp = s.my_max
    s.opp_hp = opp_max_hp(level)
    s.my_delta = 0                        # 나의 체력 변화량 (아직 HP에 반영 안 된 양, +회복 / -피해)
    s.opp_delta = 0                       # 상대의 체력 변화량
    s.queue = []                          # 순서대로 보여줄 로그와 체력 변화 (점화·함정·던지기 등)
    s.head_msg = None                     # 지금 제목 자리에 보여줄 로그
    s.cd = [0] * len(s.abilities)         # 능력마다 쿨타임 (레벨 시작 시 초기화)
    new_round()
    if ccount("deathtrap"):               # 저주 '죽음의 덫': 첫 턴 눈덩이 하나에 덫 (어디인지는 안 보임)
        random.choice(s.balls)["dtrap"] = True
    if level > 1:                         # 저주: 시작 비용(레벨 시작) → 대기 오염(턴 시작)
        p = Plan()
        if maxhp_zero_death(p):
            s.queue += p.steps
            return
        if rcount("purifier"):                    # 정화자의 장갑: 5라운드마다 무작위 저주 하나 정화
            s.purifier_n = s.get("purifier_n", 0) + 1
            if s.purifier_n >= PURIFIER_EVERY:   # 5번째 라운드마다 (그때 저주가 없으면 그냥 넘어감)
                s.purifier_n = 0
            if s.purifier_n == 0 and s.curses:
                ck = random.choice(list(s.curses))
                cu = CURSES[ck]
                extra = remove_curse(ck)
                p.step(f"🧼 정화자의 장갑! {cu['icon']} {cu['name']} 저주를 정화했어요{extra}", pause=1.0)
        if ccount("concussion"):              # 뇌진탕: 무작위 사용 능력 2개 쿨타임 +1 (1개마다)
            use = [i for i, k in enumerate(s.abilities) if ABILITIES[k]["kind"] != "passive"]
            hit = random.sample(use, min(CONCUSSION_N, len(use)))
            for i in hit:
                s.cd[i] += ccount("concussion")
            if hit:
                names = ", ".join(f"{ABILITIES[s.abilities[i]]['icon']} {ABILITIES[s.abilities[i]]['name']}" for i in hit)
                p.step(f"💫 뇌진탕! {names} 쿨타임 +{ccount('concussion')}", pause=0.8)
        if s.injured:
            p.step(f"🤕 부상! 이번 턴 사용 능력 레벨 -{ccount('injury')}", pause=0.8)
        if ccount("deathtrap"):
            p.step("☠️ 죽음의 덫! 눈덩이 하나에 덫이 숨겨져 있어요", pause=1.0, speed=HALF_LOG)
        if s.storm_forced:
            p.step("🌩️ 기상 악화! 눈보라가 바로 시작돼요" + (" (2단계)" if s.storm_forced == 2 else ""),
                   pause=1.0)
            curse_hp_loss(p, "⛈️", "번개", LIGHTNING_HP * ccount("lightning"))
        if s.get("linger_pending"):           # 저주의 여한: 저주를 받은 다음 라운드
            s.linger_pending = False
            curse_hp_loss(p, "👻", "저주의 여한", LINGER_HP * ccount("linger"), speed=HALF_LOG)
        curse_hp_loss(p, "💸", "시작 비용", COST_HP * ccount("cost"), speed=HALF_LOG)
        curse_hp_loss(p, "🏭", "대기 오염", SMOG_HP * ccount("smog"), speed=HALF_LOG)
        if s.storm_forced:                    # 폭설: 눈보라 중인 턴
            curse_hp_loss(p, "🌨️", "폭설", HEAVYSNOW_HP * ccount("heavysnow"))
        if not p.dead("my") and rcount("giantsword"):   # 거인학살자의 검: 체력 차이의 40%
            n = int(abs(p.hp["opp"] - p.hp["my"]) * GIANTSWORD_RATE)
            if n:
                n2, cm, cursed = curse_hit(n)
                p.step(f"🗡️ 거인학살자의 검! 상대 피해 {n2:,}", opp=-n2, pause=0.8, fx="me")
                if p.dead("opp"):
                    p.do("clear")
                    s.queue += p.steps
                    return
        if not p.dead("my"):
            lose_gold_holes(p)
            turn_start_curses(p, first=True)
        s.queue += p.steps


def reset_game():
    s.abilities = []                      # 보유 능력 (종류별 1칸, 중복 없음)
    s.ab_lv = {}                          # 능력별 보유 단계 (1 = 처음 얻음, 2 = 1번 강화 ...)
    s.my_max = BASE_MY_HP
    s.endless = False                     # 무한모드 진행 중인지
    s.balloons_done = False               # 이번 판에서 최고기록 풍선을 이미 띄웠는지
    s.over_reason = "lose"                # 게임이 끝난 이유: lose(쓰러짐) / quit(포기)
    s.rec_step = "ask"                    # 기록 등록: ask(물어봄) / name(닉네임 입력) / done / skip
    s.my_record = None                    # 방금 등록한 기록
    s.confirm_quit = False
    s.quit_cleared = None                 # 무한모드 질문에서 포기했을 때 클리어 레벨
    s.giant_tip = None                    # 거대 눈덩이 첫 등장 안내를 보여준 턴 (레벨, 턴)
    s.curses = {}                         # 가진 저주 {저주: 개수}
    s.demolished = []                     # 철거로 초기화된 능력 기록 (능력, 원래 레벨)
    s.gold, s.gold_gain = 0, 0            # 골드 (무한모드부터 사용)
    s.reroll_n, s.boost_n = 0, 0          # 리롤·강화를 한 횟수 (비용이 계속 오름, 한 판 동안 유지)
    s.creroll_n, s.cskip_n = 0, 0         # 저주 리롤·저주 스킵을 한 횟수
    s.relics = {}                         # 가진 유물 {유물: 개수}
    s.shop_reroll_n = 0                   # 상점 리롤 횟수 (비용이 계속 오름)
    s.shop_pending, s.shop_offer, s.shop_bought = False, [], []
    s.next_shop = SHOP_EVERY              # 다음 상점 레벨 (상점 사보타지로 늦어짐)
    s.split_left, s.split_val = 0, 0      # 분열 짱돌: 남은 눈덩이 수 / 추가 피해
    s.witch_next = False                  # 마녀의 장난: 다음 저주 선택지가 모두 미지의 저주
    s.offer_boost = False
    s.curse_offer = []
    s.run_best = 0                        # 이번 판에서 리더보드 1등 기록을 넘은 레벨
    start_level(1)


def use_ability(idx):
    # 사용한 뒤 N라운드 동안 쓸 수 없음 (라운드가 끝날 때마다 1씩 감소)
    s.cd[idx] = max(0, cd_of(s.abilities[idx]))    # 사용 직후 남은 쿨타임 = 적힌 쿨타임
    s.turn_uses = s.get("turn_uses", 0) + 1           # 저주 '제약'용
    add_pop(ABILITIES[s.abilities[idx]]["icon"])      # 장면 가운데에 능력 이모티콘 이펙트
    p = Plan()
    if ccount("weight"):                              # 저주: 스킬의 무게
        curse_hp_loss(p, "🏋️", "스킬의 무게", WEIGHT_HP * ccount("weight"), speed=FAST_LOG)
    if ccount("breath") and s.turn_uses > BREATH_FREE:   # 저주: 호흡 곤란 (3번째 능력부터)
        lost = lose_max_hp(BREATH_MAX * ccount("breath"))
        if lost:
            p.step(f"🫁 호흡 곤란! 최대 체력 -{lost}", pause=0.5, fx="hurt")
    if ccount("brainsmog"):                           # 저주: 브레인 스모그 (다른 사용 능력 레벨 ↓)
        others = [k for j, k in enumerate(s.abilities)
                  if j != idx and ABILITIES[k]["kind"] != "passive" and lv_of(k) > 1]
        for k in others:
            s.lv_down[k] = s.lv_down.get(k, 0) + ccount("brainsmog")
        if others:
            p.step(f"🧠 브레인 스모그! 다른 사용 능력 레벨 -{ccount('brainsmog')}", pause=0.5)
    s.queue += p.steps


POP_TIME = 1.0          # 이모티콘 이펙트 길이(초)
DEATH_TIME = 1.4        # 사망 모션(해골) 길이(초)


def add_pop(icon):
    """장면 가운데에 능력 이모티콘을 띄움 (여러 개면 겹쳐서)"""
    s.fx_icons = [p for p in s.get("fx_icons", []) if time.time() - p[1] < POP_TIME]
    s.fx_icons.append((icon, time.time()))


def cancel_mode():
    s.mode = None
    s.mode_idx = None
    s.sel = []


# 눈보라: 한 레벨에서 승부가 길어지면 모든 눈덩이(나·상대) 피해 증가
STORM_TURN_1 = 5            # 이 턴 수만큼 승부가 안 나면 다음 턴부터 +5
STORM_TURN_2 = 10           # 이 턴 수만큼 승부가 안 나면 다음 턴부터 +5 그리고 2배
STORM_PLUS = 5
STORM_MULT = 2


def storm_stage():
    """0: 없음 / 1: +5 / 2: +5 그리고 2배"""
    done = s.turn - 1                         # 이미 끝난 턴 수
    base = 2 if done >= STORM_TURN_2 else 1 if done >= STORM_TURN_1 else 0
    return max(base, s.get("storm_forced", 0))  # 저주 '기상 악화'로 바로 시작한 단계


def storm_val(v, opp=False):
    """눈보라가 적용된 눈덩이 피해 (예: 1 → 6 → 12)
    opp: 상대가 던지는 눈덩이 (저주 '눈보라의 축복' 1개마다 눈보라 효과 +100%)"""
    st_ = storm_stage()
    boost = 1 + (STORMUP_RATE * ccount("stormup") if opp else 0)   # 눈보라의 축복: 1개마다 +200%
    if st_ >= 1:
        v += STORM_PLUS * boost
    if st_ >= 2:
        v *= 1 + (STORM_MULT - 1) * boost
    return v


def end_round():
    s.my_shield = s.opp_shield = 0            # 턴이 끝나면 보호막은 모두 사라짐
    s.injured = False                         # 저주 '부상'은 첫 턴만
    s.cd = [max(0, c - 1) for c in s.cd]
    before = storm_stage()
    s.turn += 1
    new_round()
    after = storm_stage()
    if after != before:                       # 눈보라 시작 / 강해짐 알림
        msg = (f"🌨️ 눈보라! 눈덩이 피해 +{STORM_PLUS}" if after == 1
               else f"🌨️ 눈보라! 눈덩이 피해 +{STORM_PLUS} 그리고 {STORM_MULT}배!")
        s.queue.append({"msg": msg, "my": 0, "opp": 0, "pause": 1.2})
    p = Plan()                                # 저주: 대기 오염·구멍 뚫린 주머니 (턴 시작마다)
    if maxhp_zero_death(p):
        s.queue += p.steps
        return
    if before == 0 and after >= 1:            # 저주 '번개': 눈보라가 올 때
        curse_hp_loss(p, "⛈️", "번개", LIGHTNING_HP * ccount("lightning"))
    curse_hp_loss(p, "🏭", "대기 오염", SMOG_HP * ccount("smog"), speed=HALF_LOG)
    if after >= 1:                            # 저주 '폭설': 눈보라 중 매 턴
        curse_hp_loss(p, "🌨️", "폭설", HEAVYSNOW_HP * ccount("heavysnow"))
    if not p.dead("my") and dot_tick(p):      # 출혈 가시·소각의 불꽃
        s.queue += p.steps
        return
    if not p.dead("my"):
        lose_gold_holes(p)
        turn_start_curses(p, first=False)
    s.queue += p.steps


def dot_tick(p):
    """출혈 가시·소각의 불꽃: 턴 시작마다 남은 피해를 줌. 상대가 쓰러지면 True"""
    keep = []
    for d in s.get("dots", []):
        p.step(f"{d['icon']} {d['name']}! 상대 피해 {d['n']:,}", opp=-d["n"], pause=0.4, fx="zap")
        if d["left"] > 1:
            keep.append({**d, "left": d["left"] - 1})
        if p.dead("opp"):
            s.dots = []
            p.do("clear")
            return True
    s.dots = keep
    return False


def add_dot(icon, name, n):
    """다음 2턴 동안 턴 시작에 같은 피해"""
    if n > 0:
        s.dots = s.get("dots", []) + [{"icon": icon, "name": name, "n": n, "left": DOT_TURNS}]


CLASSIC_EXCLUDE = {"greed", "farming"}            # 클래식 모드에는 나오지 않는 능력 (골드 관련)


def clear_level():
    s.lv_down = {}                                     # 브레인 스모그는 이번 레벨까지만
    s.gold_gain = 0 if is_classic() else gold_reward(s.level)   # 적 처치 보상 골드 (클래식은 없음)
    s.gold = s.get("gold", 0) + s.gold_gain
    s.offer_boost = False                              # 이번 선택지를 골드로 강화했는지
    s.shop_msg = None
    msgs = []
    lost = lose_max_hp(GRUDGE_MAX * ccount("grudge"))  # 저주 '원한': 처치하면 최대 체력 감소
    if lost:
        msgs.append(f"😠 원한! 최대 체력 -{lost}")
    if ccount("guilt") and not s.get("hp_lost_lv"):    # 저주 '죄책감': 체력을 안 잃고 이기면
        lost = lose_max_hp(GUILT_MAX * ccount("guilt"))
        if lost:
            msgs.append(f"😔 죄책감! 최대 체력 -{lost}")
    s.grudge_msg = " · ".join(msgs) or None
    # 마지막 레벨을 처음 깼으면 클리어 화면, 아니면 바로 능력 선택
    s.phase = "victory" if s.level == FINAL_LEVEL and not s.endless else "clear"
    # 최고기록: 리더보드 1등 기록 (이번 판에서 넘었으면 이번 판 기록)
    best = record_best()
    s.new_record = s.endless and best is not None and s.level > best
    if s.new_record:
        s.run_best = s.level
    s.offer = pick_offer(3)                            # 능력 3가지 중 하나 선택
    # 레벨 10, 20, 30 ... 클리어: 능력을 고르기 전에 저주부터 하나 고름
    # 레벨 10, 20, 30 ... 클리어: 상점 (저주가 있으면 저주를 고른 다음, 능력 선택 전)
    s.shop_pending = s.phase == "clear" and s.level >= next_shop_level(s.level) and not is_classic()
    if s.shop_pending:
        s.next_shop = s.level + SHOP_EVERY + WHEEL_DELAY * ccount("wheel")   # 다음 상점 (상점 사보타지면 늦게)
        lost = lose_max_hp(SHOPSLAM_MAX * ccount("shopslam"))   # 상점 강타
        if lost:
            s.slam_msg = f"🔨 상점 강타! 최대 체력 -{lost}"
        s.shop_offer = pick_relics(3)
        s.shop_bought = []                             # 이번 진열에서 이미 산 유물 (리롤하면 초기화)
        s.phase = "shop"
    if s.phase in ("clear", "shop") and is_curse_level(s.level) and not is_classic():
        s.curse_offer = make_curse_offer()
        if s.curse_offer:
            s.phase = "curse"


def can_offer(k):
    if is_maxed(k):                                    # 최대로 강화된 능력은 제외
        return False
    a = ABILITIES[k]
    kind = a["kind"]
    if lv_of(k) and kind != "passive" and "up" not in a:   # 강화가 없는 사용 능력(붕어빵)
        return False
    if lv_of(k) or kind == "passive":
        return True
    # 새 사용 능력: 같은 종류(섞기 전/고르기 전/던지기 전)를 이미 3가지 가졌으면 제외
    return sum(ABILITIES[h]["kind"] == kind for h in s.abilities) < USE_KIND_MAX


def weight_of(k):
    if not can_offer(k):
        return 0
    if not unlocked(k):
        return 0
    if ABILITIES[k]["kind"] == "passive":
        return WEIGHT_PASSIVE
    return WEIGHT_OWNED if lv_of(k) else WEIGHT_USE


# 특별 보상: 랜덤 훈련! (능력이 아니라 선택지로만 등장, 고르면 무작위 능력 2가지를 얻음)
RANDOM_KEY = "random"
RANDOM_FROM_LEVEL = 10      # 이 레벨 클리어 보상부터 등장
RANDOM_COUNT = 2            # 얻는 능력 수
WEIGHT_RANDOM = 4           # 선택지 등장 중요도
# 특별 보상: 벼락부자(골드), 정화(저주 하나 제거). 랜덤 훈련과 같은 레벨부터 등장
RICH_KEY, PURIFY_KEY = "rich", "purify"
SPECIAL_WEIGHT = {RANDOM_KEY: WEIGHT_RANDOM, RICH_KEY: 2, PURIFY_KEY: 1}
SPECIALS = {
    RANDOM_KEY: {"icon": "🎲", "name": "랜덤 훈련!", "desc": f"무작위 능력을\n{RANDOM_COUNT}가지 얻습니다"},
    RICH_KEY:   {"icon": "💰", "name": "벼락부자", "desc": "n^2 +100n + 2500 골드를 얻습니다\n(여기서 n은 이번에 클리어한 라운드)"},
    PURIFY_KEY: {"icon": "🕊️", "name": "정화", "desc": "내가 가진\n저주 하나를 제거합니다"},
}


def rich_gold(level):
    """벼락부자: n^2 + 100n + 2500 골드 (n = 이번에 클리어한 레벨, 탐욕이 있으면 증가)"""
    return with_greed(level ** 2 + 100 * level + 2500)


def special_weight(k):
    """특별 보상 중요도 (도박꾼의 장갑 1개마다 랜덤 훈련 +1)"""
    return SPECIAL_WEIGHT[k] + (rcount("gtemper") if k == RANDOM_KEY else 0)


def special_desc(k):
    """선택 화면 카드 설명 (벼락부자는 이번에 받을 골드를 바로 보여줌)"""
    if k == RICH_KEY:
        return f"{rich_gold(s.level):,} 골드를\n얻습니다"
    if k == RANDOM_KEY:                   # 도박꾼의 사기 주사위만큼 늘어난 개수
        return f"무작위 능력을\n{random_count()}가지 얻습니다"
    return SPECIALS[k]["desc"]


def pick_offer(n, allow_random=True, owned_use_only=False):
    """중요도에 비례한 확률로 서로 다른 능력 n개를 뽑음
    owned_use_only: 사용 능력은 이미 가진 것(강화)만 (랜덤 훈련용, 상시 능력은 그대로 가능)"""
    pool = [k for k in ABILITIES if can_offer(k) and weight_of(k) > 0
            and not (owned_use_only and ABILITIES[k]["kind"] != "passive" and not lv_of(k))
            and not (is_classic() and k in CLASSIC_EXCLUDE)]
    if allow_random and s.level >= RANDOM_FROM_LEVEL:
        if pool:
            pool.append(RANDOM_KEY)
        if not is_classic():                      # 클래식: 골드·저주가 없으니 벼락부자·정화도 없음
            pool.append(RICH_KEY)
            if s.get("curses"):                   # 가진 저주가 없으면 정화는 안 나옴
                pool.append(PURIFY_KEY)
    out = []
    while pool and len(out) < n:
        k = random.choices(pool, weights=[special_weight(x) if x in SPECIAL_WEIGHT else weight_of(x)
                                          for x in pool])[0]
        out.append(k)
        pool.remove(k)
    return out


# ---------------------------------------------------------------- 골드
REROLL_BASE, REROLL_UP = 100, 1.20     # 리롤: 100골드에서 한 번 할 때마다 20%씩 비싸짐
BOOST_BASE, BOOST_UP = 500, 1.50       # 강화: 500골드에서 한 번 할 때마다 50%씩 비싸짐
CREROLL_BASE, CREROLL_UP = 1000, 1.50  # 저주 리롤: 1000골드에서 한 번 할 때마다 50%씩 비싸짐
CSKIP_BASE, CSKIP_UP = 10000, 2.00     # 저주 스킵: 10000골드에서 한 번 할 때마다 100%씩 비싸짐 (2배)


def with_greed(g):
    """탐욕: 골드 획득량 증가 (소수점 반올림)"""
    poor = max(0.0, 1 - POVERTY_RATE * ccount("poverty"))   # 저주 '빈곤': 1개마다 -60%
    return int(g * (100 + eff("greed")) / 100 * poor + 0.5)


def gold_reward(level):
    """레벨 n을 클리어하면 받는 골드 (탐욕·빈곤 반영)
    무한모드 전: (n-1)^2 + 100 / 무한모드부터: n^2 + 5n + 200"""
    if s.get("endless"):
        return with_greed(level ** 2 + 5 * level + 200)
    return with_greed((level - 1) ** 2 + 100)


def price_mult():
    """저주 '바가지': 1개마다 가격 +50%"""
    return 1 + PRICEY_UP * ccount("pricey")


def reroll_cost():
    return int(REROLL_BASE * REROLL_UP ** s.get("reroll_n", 0) * price_mult() + 0.5)


def boost_cost():
    return int(BOOST_BASE * BOOST_UP ** s.get("boost_n", 0) * price_mult() + 0.5)


def curse_reroll_cost():
    return int(CREROLL_BASE * CREROLL_UP ** s.get("creroll_n", 0) * price_mult() + 0.5)


def curse_skip_cost():
    return int(CSKIP_BASE * CSKIP_UP ** s.get("cskip_n", 0) * price_mult() + 0.5)


def spend_gold(n):
    """골드 사용 (저주 '피의 돈': 쓸 때마다 최대 체력 감소)"""
    s.gold -= n
    lost = lose_max_hp(BLOOD_MAX * ccount("blood"))
    s.shop_msg = f"🩸 피의 돈! 최대 체력 -{lost}" if lost else None
    return lost


def boostable(k):
    """강화로 효과가 2배가 되는 선택지인지 (처음 얻는 사용 능력은 제외)"""
    if k in SPECIALS:                     # 특별 보상(랜덤 훈련·벼락부자·정화)은 강화되지 않음
        return False
    return ABILITIES[k]["kind"] == "passive" or lv_of(k) > 0


def gain_boosted(k):
    """강화된 선택지: 증가 효과 2배 = 두 단계 얻기 (더 강해지지 않으면 한 단계에서 멈춤)"""
    name = gain(k)
    if boostable(k) and not is_maxed(k):
        gain(k)
    return name


def gain(k):
    """능력 하나 얻기 (이미 있으면 강화). 얻은 이름을 돌려줌"""
    a = ABILITIES[k]
    if k in s.ab_lv:
        s.ab_lv[k] += 1
        name = a.get("up_name", a["name"])
    else:
        s.abilities.append(k)
        s.ab_lv[k] = 1
        name = a["name"]
    if k == "stamina":
        s.my_max += stamina_gain()
    return f"{a['icon']} {name}"


# 이전 버전 세션이면 새로 시작
NEED_KEYS = ["level", "ab_lv", "endless", "sel", "swap_from", "throw_pending", "queue", "my_delta"]
if "best" not in s:
    s.best = 0                            # (예전 버전 값, 지금은 리더보드 1등 기록을 최고기록으로 씀)
    s.new_record = False
if "rec_step" not in s:
    s.rec_step, s.over_reason, s.my_record, s.confirm_quit = "ask", "lose", None, False
    s.quit_cleared = None
if "fx_icons" not in s:
    s.fx_icons = []
if "ambi_used" not in s:
    s.ambi_used = False
if "classic" not in s:
    s.classic, s.menu_classic = False, False   # 클래식 모드 게임인지 / 처음 화면에서 고른 모드
if "relics" not in s:
    s.relics, s.shop_reroll_n, s.shop_pending, s.shop_offer, s.shop_bought = {}, 0, False, [], []
if "lv_down" not in s:
    s.lv_down, s.my_shield, s.opp_shield = {}, 0, 0
    s.sniped, s.halluc_on, s.confused = set(), False, False
if "gold" not in s:
    s.gold, s.gold_gain, s.reroll_n, s.boost_n, s.offer_boost = 0, 0, 0, 0, False
if "curses" not in s:
    s.curses, s.curse_offer, s.pile_used = {}, [], False
if "turn" not in s:
    s.turn = 1                            # 하던 게임은 그대로 두고 턴 수만 새로 셈
if any(key not in s for key in NEED_KEYS) or (s.balls and not isinstance(s.balls[0], dict)):
    reset_game()
# 없어진 능력·눈덩이 정리 (쿠키 드롭, 쿠키)
if any(k not in ABILITIES for k in s.abilities):
    keep = [i for i, k in enumerate(s.abilities) if k in ABILITIES]
    s.cd = [s.cd[i] for i in keep]
    s.abilities = [s.abilities[i] for i in keep]
    s.ab_lv = {k: v for k, v in s.ab_lv.items() if k in ABILITIES}
    s.active, s.mode, s.mode_idx, s.sel = set(), None, None, []
if any(b["t"] == "cookie" for b in s.balls):
    s.balls = [draw_ball() if b["t"] == "cookie" else b for b in s.balls]

# ---------------------------------------------------------------- 리더보드 (기록 저장)
# 저장 위치 2가지 (자동 선택)
#   1) 구글 스프레드시트: .streamlit/secrets.toml 에 [gcp_service_account] 와 [leaderboard] sheet_id 가 있으면 사용
#      (requirements.txt 에 gspread 추가 필요). 앱을 다시 배포해도 기록이 유지됨
#   2) 그 외: 앱 폴더의 leaderboard.json 파일 (설정 없이 바로 동작, 대신 서버가 재시작·재배포되면 지워질 수 있음)
BOARD_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "leaderboard.json")
BOARD_HEADER = ["닉네임", "클리어 레벨", "무한모드", "날짜", "모드"]
NAME_MAX = 20
KST = timezone(timedelta(hours=9))


BOARD_TTL = 90                            # 기록을 다시 불러오는 간격(초)
NEW_BOARD_FROM = "2026-12-24 14:00"       # '모드' 칸이 없는 예전 기록: 이 시각 이후는 듀얼, 그 전은 클래식
DUAL, CLASSIC = "듀얼", "클래식"


def row_mode(r):
    """기록의 모드 (예전 기록은 등록 시각으로 판단)"""
    m = r.get("모드", "")
    if m in (DUAL, CLASSIC):
        return m
    return DUAL if r.get("날짜", "") >= NEW_BOARD_FROM else CLASSIC


def split_board(rows):
    """기록을 (듀얼 리더보드, 클래식 리더보드)로 나눔"""
    return ([r for r in rows if row_mode(r) == DUAL], [r for r in rows if row_mode(r) == CLASSIC])


def board_of(rows, mode):
    """한 모드의 기록만"""
    return [r for r in rows if row_mode(r) == mode]


def game_mode():
    """지금 게임(또는 처음 화면에서 고른) 모드"""
    on_title = s.get("screen", "title") != "game"
    return CLASSIC if (s.get("menu_classic") if on_title else s.get("classic")) else DUAL


def _sheet_conf():
    """구글 시트 설정 (키 정보, 시트 ID). 설정이 없으면 None"""
    try:
        if "gcp_service_account" not in st.secrets or "leaderboard" not in st.secrets:
            return None
        return dict(st.secrets["gcp_service_account"]), st.secrets["leaderboard"]["sheet_id"]
    except Exception:                     # secrets.toml 자체가 없을 때
        return None


@st.cache_resource(show_spinner=False)
def _store():
    """서버 전체가 함께 쓰는 리더보드 보관함 (시트 연결은 한 번만 하고, 기록은 여기 저장해 둠)"""
    return {"ws": None, "rows": None, "t": 0.0, "tried": 0.0, "busy": False, "err": None,
            "lock": threading.Lock()}


def _sheet(conf):
    """구글 시트 워크시트 (처음 한 번만 로그인·연결하고 그 뒤로는 재사용)"""
    box = _store()
    if box["ws"] is None:
        import gspread                    # 구글 시트를 쓸 때만 필요
        gc = gspread.service_account_from_dict(
            conf[0], scopes=["https://www.googleapis.com/auth/spreadsheets"])
        ws = gc.open_by_key(conf[1]).sheet1
        head = ws.row_values(1)
        if not head:                      # 빈 시트면 머리글 줄부터
            ws.append_row(BOARD_HEADER)
        elif "모드" not in head:          # 예전 시트: '모드' 칸 머리글 추가
            ws.update_cell(1, len(head) + 1, "모드")
        box["ws"] = ws
    return box["ws"]


def _fetch_rows(conf):
    """시트(또는 파일)에서 기록을 읽어 정리. st 함수를 쓰지 않아서 백그라운드에서도 실행 가능"""
    if conf is not None:
        rows = _sheet(conf).get_all_records()
    else:
        try:
            with open(BOARD_FILE, encoding="utf-8") as f:
                rows = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            rows = []
    out = []
    for r in rows:
        try:
            out.append({"닉네임": str(r["닉네임"]), "클리어 레벨": int(r["클리어 레벨"]),
                        "무한모드": str(r.get("무한모드", "")), "날짜": str(r.get("날짜", "")),
                        "모드": str(r.get("모드", ""))})
        except (KeyError, ValueError, TypeError):
            continue                      # 형식이 틀린 줄은 건너뜀
    return out


def _refresh(conf):
    box = _store()
    box["tried"] = time.time()
    try:
        rows = _fetch_rows(conf)
        with box["lock"]:
            box["rows"], box["t"], box["err"] = rows, time.time(), None
    except Exception as e:
        box["err"] = e
        box["ws"] = None                  # 연결이 끊겼을 수 있으니 다음에 다시 연결
        if box["rows"] is None:
            raise
    finally:
        box["busy"] = False


def load_board(wait=True):
    """기록 목록: [{"닉네임", "클리어 레벨", "무한모드", "날짜"}, ...]
    wait=False: 게임 화면용. 가지고 있는 기록을 바로 돌려주고, 오래됐으면 뒤에서 몰래 새로 불러옴
    (구글 시트를 기다리느라 게임이 멈추지 않게). 아직 하나도 없으면 None"""
    box = _store()
    fresh = box["rows"] is not None and time.time() - box["t"] < BOARD_TTL
    if fresh:
        return list(box["rows"])
    if not wait and box["err"] is not None and time.time() - box["tried"] < BOARD_TTL:
        return list(box["rows"]) if box["rows"] is not None else None   # 실패 직후엔 잠시 쉼
    conf = _sheet_conf()
    if wait:
        if box["busy"] and box["rows"] is not None:
            return list(box["rows"])      # 이미 뒤에서 불러오는 중이면 기다리지 않음
        box["busy"] = True
        _refresh(conf)
        return list(box["rows"] or [])
    if not box["busy"]:
        box["busy"] = True
        threading.Thread(target=_refresh, args=(conf,), daemon=True).start()
    return list(box["rows"]) if box["rows"] is not None else None


def clean_name(name):
    """닉네임 정리: 앞뒤 공백·줄바꿈 제거, 20자 제한, 시트 수식으로 읽히지 않게"""
    name = " ".join(name.split())[:NAME_MAX]
    if name[:1] in ("=", "+", "-", "@"):
        name = "'" + name[:NAME_MAX - 1]
    return name


def board_error(e):
    """구글 시트 오류를 원인과 해결 방법이 보이는 문장으로"""
    name = type(e).__name__
    detail = str(e).strip()
    cause = e.__cause__ or e.__context__   # gspread는 403을 내용 없는 PermissionError로 감싸요
    if cause is not None and str(cause).strip():
        detail = (detail + " " + str(cause).strip()).strip()
    if name == "SpreadsheetNotFound":
        hint = ("시트를 찾지 못했어요. Secrets의 sheet_id가 시트 주소의 /d/ 와 /edit 사이 글자와 "
                "똑같은지, 그 시트를 서비스 계정 이메일과 '편집자'로 공유했는지 확인해 주세요.")
    elif "has not been used" in detail or "SERVICE_DISABLED" in detail or "it is disabled" in detail:
        hint = ("Google Sheets API가 꺼져 있어요. Google Cloud 콘솔에서 이 프로젝트의 "
                "'Google Sheets API'를 '사용'으로 켠 뒤 몇 분 기다렸다가 다시 시도해 주세요.")
    elif "not supported for this document" in detail:
        hint = ("이 파일은 엑셀(.xlsx) 파일이라 쓸 수 없어요. 구글 드라이브에서 '새로 만들기 → "
                "Google 스프레드시트'로 만든 시트를 써 주세요.")
    elif name == "PermissionError" or "PERMISSION_DENIED" in detail or "403" in detail:
        hint = "권한이 없어요. 시트를 서비스 계정 이메일과 '편집자'로 공유했는지 확인해 주세요."
    elif name == "ModuleNotFoundError":
        hint = "gspread가 설치되지 않았어요. requirements.txt에 gspread>=6 줄이 있는지 확인해 주세요."
    elif "private key" in detail.lower() or "PEM" in detail or "deserialize" in detail:
        hint = "Secrets의 private_key 값이 잘못 붙여 넣어졌어요. 줄바꿈(\\n)까지 그대로 들어갔는지 확인해 주세요."
    else:
        hint = "아래 오류 내용을 알려 주세요."
    return f"{hint}\n\n오류 내용: {name}" + (f" — {detail[:400]}" if detail else "")


def save_record(name, level, endless):
    entry = {"닉네임": name, "클리어 레벨": level, "무한모드": "O" if endless else "",
             "날짜": datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
             "모드": CLASSIC if is_classic() else DUAL}
    conf = _sheet_conf()
    box = _store()
    if conf is not None:
        try:
            _sheet(conf).append_row([entry[h] for h in BOARD_HEADER], value_input_option="RAW")
        except Exception:
            box["ws"] = None              # 연결이 오래돼 끊겼으면 한 번 다시 연결해서 시도
            _sheet(conf).append_row([entry[h] for h in BOARD_HEADER], value_input_option="RAW")
    else:
        rows = _fetch_rows(None)
        rows.append(entry)
        with open(BOARD_FILE, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, indent=1)
    # 다시 불러오지 않고 가지고 있는 목록에 바로 추가 (리더보드에 곧바로 보이게)
    with box["lock"]:
        if box["rows"] is not None:
            box["rows"] = box["rows"] + [entry]
        else:
            box["t"] = 0.0
    return entry


def ranked(rows):
    """클리어 레벨 높은 순, 같으면 먼저 등록한 순"""
    return sorted(rows, key=lambda r: (-r["클리어 레벨"], r["날짜"]))


def show_board(mode, mine=None, top=50):
    """리더보드 표 (mode: 듀얼 / 클래식). mine: 방금 등록한 기록 (순위를 따로 알려줌)"""
    try:
        rows = ranked(board_of(load_board(), mode))
    except Exception as e:
        st.error("기록을 불러오지 못했어요. " + board_error(e))
        return
    if mine is not None:
        rank = next((i + 1 for i, r in enumerate(rows)
                     if r["닉네임"] == mine["닉네임"] and r["날짜"] == mine["날짜"]
                     and r["클리어 레벨"] == mine["클리어 레벨"]), None)
        if rank:
            st.success(f"🏅 {mine['닉네임']} 님은 {mode} 리더보드 전체 {len(rows)}명 중 {rank}위예요!")
    if not rows:
        st.info("아직 등록된 기록이 없어요. 첫 기록의 주인공이 되어 보세요!")
        return
    medal = {1: "🥇", 2: "🥈", 3: "🥉"}
    table = [{"순위": f"{medal.get(i, '')} {i}".strip(), "닉네임": r["닉네임"],
              "클리어 레벨": r["클리어 레벨"],
              "클리어 여부": "✅ 클리어" if r["클리어 레벨"] >= FINAL_LEVEL else "-",
              "무한모드": r["무한모드"], "날짜": r["날짜"]}
             for i, r in enumerate(rows[:top], start=1)]
    # 50위까지 표 안에서 스크롤하지 않고 한 번에 보이도록 높이를 줄 수에 맞춤
    st.dataframe(table, hide_index=True, use_container_width=True, height=38 + 35 * len(table) + 14)


SIDE_BOARD_CSS = """
<style>
.lb-side { position: fixed; top: 5.5rem; right: 1.5rem; width: 12.5rem; z-index: 50;
    padding: 0.8rem 0.9rem 0.6rem; border-radius: 14px;
    background: rgba(120, 170, 220, 0.10); border: 1px solid rgba(120, 170, 220, 0.45);
    backdrop-filter: blur(4px); font-size: 0.9rem;
    max-height: calc(100vh - 7rem); overflow-y: auto; }
.lb-side h4 { margin: 0 0 0.5rem; padding: 0; font-size: 1.05rem; }
.lb-side table { width: 100%; border-collapse: collapse; }
.lb-side table, .lb-side tr, .lb-side td { border: none !important; background: transparent !important; }
.lb-side td { padding: 0.28rem 0.2rem; border-top: 1px solid rgba(128, 128, 128, 0.18) !important;
    white-space: nowrap; }
.lb-side td.r { width: 2.1rem; text-align: center; }
.lb-side td.n { max-width: 5.6rem; overflow: hidden; text-overflow: ellipsis; }
.lb-side td.l { text-align: right; font-weight: 600; }
.lb-side .empty { opacity: 0.7; font-size: 0.85rem; }
/* 오른쪽 빈 공간이 충분한 넓은 화면에서만 보여줌 (게임 화면을 가리지 않게) */
@media (max-width: 1499px) { .lb-side { display: none; } }
</style>
"""


def side_board(top=50):
    """게임 화면 오른쪽 빈 공간에 고정되는 작은 리더보드 (50위까지, 길면 패널 안에서 스크롤)"""
    from html import escape
    try:
        rows = load_board(wait=False)         # 기다리지 않음: 게임이 멈추지 않게
    except Exception:
        return                                # 불러오지 못하면 조용히 생략 (게임 진행이 우선)
    medal = {1: "🥇", 2: "🥈", 3: "🥉"}

    def panel(part, cls, title):
        if part is None:
            inner = '<div class="empty">기록을 불러오는 중…</div>'
        elif part:
            body = "".join(
                f'<tr><td class="r">{medal.get(i, i)}</td>'
                f'<td class="n" title="{escape(r["닉네임"])}">{escape(r["닉네임"])}</td>'
                f'<td class="l">{"✅ " if r["클리어 레벨"] >= FINAL_LEVEL else ""}'
                f'Lv.{r["클리어 레벨"]}{" ♾️" if r["무한모드"] else ""}</td></tr>'
                for i, r in enumerate(ranked(part)[:top], start=1))
            inner = f"<table>{body}</table>"
        else:
            inner = '<div class="empty">아직 등록된 기록이 없어요.</div>'
        return f'<div class="lb-side {cls}"><h4>🏆 {title}</h4>{inner}</div>'

    mode = game_mode()                        # 게임 중에는 지금 모드의 리더보드만
    mine = board_of(rows, mode) if rows is not None else None
    st.markdown(SIDE_BOARD_CSS + panel(mine, "new", f"{mode} 리더보드"), unsafe_allow_html=True)


def record_best():
    """최고기록 = 리더보드 1등의 클리어 레벨 (이번 판에서 이미 넘었으면 이번 판 기록)
    리더보드를 아직 불러오지 못했으면 None"""
    try:
        rows = load_board(wait=False)
    except Exception:
        rows = None
    run = s.get("run_best", 0)
    if rows is None:
        return run or None
    top = max((r["클리어 레벨"] for r in board_of(rows, game_mode())), default=0)   # 지금 모드 리더보드 1등
    return max(top, run)


def gold_note():
    """클리어 메시지 뒤에 붙는 골드 보상 문구 (+ 원한으로 줄어든 최대 체력)"""
    out = f" 💰 +{s.gold_gain:,}골드" if s.get("gold_gain") else ""
    if s.get("grudge_msg"):
        out += f" · {s.grudge_msg}"
    return out


GOLD_CSS = """
<style>
/* 왼쪽 칸: 골드 → (무한모드) 저주, 위아래로 */
.left-col { position: fixed; top: 5.5rem; left: calc(300px + 1.2rem); width: 13rem; z-index: 50;
    display: flex; flex-direction: column; gap: 0.6rem; }
[data-testid="stAppViewContainer"]:has([data-testid="stSidebar"][data-collapsed="true"]) .left-col {
    left: 1.5rem; }
.gold-side { padding: 0.8rem 0.9rem; border-radius: 14px; background: rgba(255, 193, 7, 0.12);
    border: 1px solid rgba(255, 179, 0, 0.55); backdrop-filter: blur(4px); }
.curse-side { padding: 0.8rem 0.9rem; border-radius: 14px; background: rgba(106, 27, 154, 0.08);
    border: 1px solid rgba(106, 27, 154, 0.40); backdrop-filter: blur(4px); }
.shop-side { padding: 0.8rem 0.9rem; border-radius: 14px; background: rgba(0, 150, 136, 0.08);
    border: 1px solid rgba(0, 150, 136, 0.40); backdrop-filter: blur(4px); }
.shop-side h4 { margin: 0 0 0.35rem; padding: 0; font-size: 1.05rem; color: #2e6b66; }
.shop-side div { font-size: 0.9rem; font-weight: 700; color: #4f9a93; line-height: 1.6; white-space: nowrap; }
.curse-side h4 { margin: 0 0 0.35rem; padding: 0; font-size: 1.05rem; color: #6a4a8a; }
.curse-side div { font-size: 0.9rem; font-weight: 700; color: #8a68b0; line-height: 1.6; white-space: nowrap; }
.gold-side h4 { margin: 0 0 0.3rem; padding: 0; font-size: 1.05rem; }
.gold-side .amt { font-size: 1.6rem; font-weight: 900; color: #b26a00; line-height: 1.2; }
.gold-side .note { font-size: 0.78rem; opacity: 0.75; margin-top: 0.3rem; }
.gold-inline { display: none; font-weight: 800; color: #b26a00; }
/* 좁은 화면: 왼쪽 패널 대신 제목 아래에 한 줄로 */
@media (max-width: 1499px) { .left-col { display: none; } .gold-inline { display: block; } }
</style>
"""


def gold_panel():
    """게임 화면 왼쪽 빈 공간에 고정되는 나의 골드"""
    if is_classic():                          # 클래식 모드: 골드·저주·상점 칸 없음
        return
    curse_html, curse_inline = "", ""
    if s.endless:                             # 무한모드: 골드 아래 저주 칸 (가진 저주 수, 다음 저주까지)
        lv = s.level + (1 if s.phase in ("clear", "curse", "purify", "victory", "shop") else 0)   # 지금 싸우는(다음) 레벨
        left = next_curse_level(lv) - lv + 1
        n = sum(s.get("curses", {}).values())
        nxt = "이번 라운드 처치시 저주" if left == 1 else f"다음 저주까지 {left}라운드"
        curse_html = (f'<div class="curse-side"><h4>😈 저주</h4>'
                      f'<div>현재 저주의 개수 : {n}</div><div>{nxt}</div></div>')
        curse_inline = f" · 😈 저주 {n}개 · {nxt}"
        shop_left = next_shop_level(lv) - lv + 1           # 1이면 이번 라운드 처치시 상점
        curse_html += (f'<div class="shop-side"><h4>🛒 상점</h4>'
                       f'<div>상점 등장까지 {shop_left}라운드 남음</div></div>')
        curse_inline += f" · 🛒 상점 등장까지 {shop_left}라운드 남음"
    st.markdown(GOLD_CSS + f'<div class="left-col"><div class="gold-side"><h4>💰 나의 골드</h4>'
                f'<div class="amt">{s.gold:,}</div></div>{curse_html}</div>'
                f'<div class="gold-inline">💰 나의 골드: {s.gold:,}{curse_inline}</div>',
                unsafe_allow_html=True)


def board_screen():
    st.markdown(TITLE_CSS, unsafe_allow_html=True)
    st.markdown('<div class="tt-title" style="font-size:3rem;text-align:left">🏆 리더보드</div>',
                unsafe_allow_html=True)
    st.caption("클리어한 레벨이 높은 순서예요. 같으면 먼저 등록한 기록이 위에 있어요.")
    first = game_mode()
    for mode in (first, CLASSIC if first == DUAL else DUAL):    # 고른 모드 먼저
        st.subheader(f"🏆 {mode} 리더보드")
        show_board(mode)


# ---------------------------------------------------------------- 시작 화면
TITLE_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Black+Han+Sans&display=swap');
.tt-hero { text-align: center; padding: 8px 0 4px; word-break: keep-all; }
.tt-eyebrow { font-size: 1rem; font-weight: 700; letter-spacing: 0.18em; color: #12263F; }
.tt-title { font-family: 'Black Han Sans', sans-serif; font-size: 5.2rem; line-height: 1.1;
            color: #1565C0; margin: 4px 0; }
.tt-tag { font-size: 1.6rem; font-weight: 800; color: #1E88E5; }
.tt-balls { display: flex; justify-content: center; align-items: flex-end; gap: 22px; margin: 28px 0 34px; }
.tt-ball { width: 150px; height: 165px; box-sizing: border-box; border-radius: 18px; border: 6px solid;
           background: #fff; display: flex; flex-direction: column; align-items: center;
           justify-content: center; gap: 6px; }
.tt-ball .n { font-family: 'Black Han Sans', sans-serif; font-size: 4.2rem; line-height: 1; color: #12263F; }
.tt-ball .l { font-size: 0.9rem; font-weight: 700; }
.tt-steps { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; margin: 22px 0 6px;
            word-break: keep-all; }
.tt-step { background: #EAF3FA; border-radius: 16px; padding: 18px 18px 20px; }
.tt-step .num { width: 38px; height: 38px; border-radius: 50%; background: #12263F; color: #fff;
                font-family: 'Black Han Sans', sans-serif; font-size: 1.3rem; display: flex;
                align-items: center; justify-content: center; }
.tt-step .h { font-size: 1.35rem; font-weight: 900; color: #12263F; margin: 10px 0 4px; }
.tt-step .d { font-size: 0.98rem; line-height: 1.55; color: #2E4560; }
.tt-best { text-align: center; font-size: 1.15rem; font-weight: 800; color: #12263F;
           background: #FFF8E1; border-radius: 14px; padding: 14px; margin: 10px 0 4px; }
[class*="st-key-bigbtn_"] button { height: 60px; border-radius: 8px; }
[class*="st-key-bigbtn_"] button p { font-size: 1.25rem; font-weight: 800; }
@media (max-width: 640px) {
  .tt-title { font-size: 3.4rem; }
  .tt-steps { grid-template-columns: minmax(0, 1fr); }
  .tt-ball { width: 100px; height: 120px; }
  .tt-ball .n { font-size: 3rem; }
}
</style>
"""


def title_screen():
    """게임 시작 전 첫 화면"""
    st.markdown(TITLE_CSS, unsafe_allow_html=True)
    st.markdown(
        '<div class="tt-hero">'
        '<div class="tt-eyebrow">운과 기억력의 한 판 승부</div>'
        + ('<div class="tt-title" style="font-size:4.2rem">랜덤 눈싸움 : 클래식</div>' if s.get("menu_classic")
           else '<div class="tt-title">랜덤 눈싸움</div>') +
        '<div class="tt-tag">섞고, 고르고, 던져라!</div>'
        '<div class="tt-balls">'
        '<div class="tt-ball" style="border-color:#E53935;transform:rotate(-4deg)">'
        '<div class="n">9</div><div class="l" style="color:#C62828">내가 고른 눈덩이</div></div>'
        '<div class="tt-ball" style="border-color:#90A4AE;background:#F4F8FB;height:185px">'
        '<div class="n" style="color:#90A4AE">?</div><div class="l" style="color:#546E7A">피해는 비밀!</div></div>'
        '<div class="tt-ball" style="border-color:#1E88E5;transform:rotate(4deg)">'
        '<div class="n">5</div><div class="l" style="color:#1565C0">상대가 고른 눈덩이</div></div>'
        '</div></div>',
        unsafe_allow_html=True,
    )

    if record_best():
        st.markdown(f'<div class="tt-best">🏆 최고기록 갱신에 도전해보세요!</div>',
                    unsafe_allow_html=True)

    # 게임 시작: 항상 레벨 1부터 새로 시작 (고른 모드로)
    classic = bool(s.get("menu_classic"))
    if st.button("🎮 게임 시작 : 클래식" if classic else "🎮 게임 시작 : 듀얼", key="bigbtn_start",
                 use_container_width=True, type="primary"):
        s.classic = classic
        reset_game()
        s.screen = "game"
        st.rerun()
    # 모드 전환: 듀얼(저주·골드·상점·유물) ↔ 클래식(골드가 생기기 전 버전)
    if st.button("🔁 듀얼 모드로 전환" if classic else "🔁 클래식 모드로 전환", key="bigbtn_mode",
                 use_container_width=True):
        s.menu_classic = not classic
        st.rerun()

    st.markdown(
        '<div class="tt-steps">'
        '<div class="tt-step"><div class="num">1</div><div class="h">섞기</div>'
        '<div class="d">눈덩이 3개의 피해량을<br>잘 봐 두고 섞어요</div></div>'
        '<div class="tt-step"><div class="num">2</div><div class="h">고르기</div>'
        '<div class="d">섞인 눈덩이 중 하나를 골라요<br>남은 건 상대의 몫!</div></div>'
        '<div class="tt-step"><div class="num">3</div><div class="h">던지기</div>'
        '<div class="d">상대 HP를 먼저 0으로 만들면<br>레벨 클리어!</div></div>'
        '</div>',
        unsafe_allow_html=True,
    )
    st.caption(f"레벨을 깰 때마다 능력을 하나씩 얻어요. 레벨 {FINAL_LEVEL}를 클리어하면 무한모드에 도전할 수 있어요.")


# ---------------------------------------------------------------- 능력 도감
DEX_CSS = """
<style>
.dx-head { font-family: 'Black Han Sans', sans-serif; font-size: 3rem; color: #1565C0; margin: 0 0 4px; }
.dx-sub { color: #546E7A; font-weight: 600; margin-bottom: 18px; }
.dx-sec { font-size: 1.5rem; font-weight: 900; color: #12263F; margin: 26px 0 12px; }
/* 게임 화면과 같은 크기: 본문 폭에서 한 줄에 3장, 카드 모양도 게임 카드(ab-card)와 같게 */
.dx-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px;
           word-break: keep-all; }
.dx-card { min-height: 250px; box-sizing: border-box; border-radius: 14px; border: 5px solid #b0bec5;
           background: #fff; padding: 12px; text-align: center; display: flex; flex-direction: column;
           align-items: center; justify-content: center; }
.dx-card.still { min-height: 210px; }
.dx-card.passive { border-color: #43a047; } .dx-card.passive .tag { color: #43a047; }
.dx-card.act { border-color: #fb8c00; } .dx-card.act .tag { color: #fb8c00; }
.dx-card.rnd { border-color: #fbc02d; background: #fffde7; } .dx-card.rnd .tag { color: #f9a825; }
.dx-card.upg { border-color: #8e24aa; background: #f3e5f5; } .dx-card.upg .tag { color: #8e24aa; }
.dx-card.ready { border-color: #43a047; } .dx-card.ready .tag { color: #43a047; }
.dx-card.curse { border-color: #4a148c; background: #ede7f6; } .dx-card.curse .tag { color: #c62828; }
.dx-card .icon { font-size: 2.6rem; line-height: 1.1; }
.dx-card .name { font-size: 1.4rem; font-weight: 800; color: #000; margin-top: 6px; }
.dx-card .tag { font-size: 0.95rem; font-weight: 700; margin: 4px 0 8px; }
.dx-card .desc { font-size: 1rem; font-weight: 600; color: #000; }
.dx-card .up { width: 100%; box-sizing: border-box; margin-top: 10px; padding: 6px 8px; border-radius: 10px;
               background: #E8F5E9; color: #1B5E20; font-size: 0.85rem; font-weight: 600; line-height: 1.45; }
.dx-card .up b { display: block; }
.dx-lbl { font-size: 0.85rem; font-weight: 800; color: #546E7A; text-align: center; margin-bottom: 6px; }
.dx-cast { margin-bottom: 18px; }
@media (max-width: 640px) { .dx-grid { grid-template-columns: minmax(0, 1fr); } }
</style>
"""


def _br(t):
    return t.replace("\n", "<br>")


def _dx(cls, icon, name, tag, desc, extra=""):
    return (f'<div class="dx-card {cls}"><div class="icon">{icon}</div>'
            f'<div class="name">{name}</div><div class="tag">[{tag}]</div>'
            f'<div class="desc">{_br(desc)}</div>{extra}</div>')


def dex_relic(k):
    """도감 유물 카드 (테두리 = 등급 색)"""
    r = RELICS[k]
    color = GRADES[r["grade"]][1]
    return (f'<div class="dx-card" style="border-color:{color};"><div class="icon">{r["icon"]}</div>'
            f'<div class="name">{r["name"]}</div>'
            f'<div class="tag" style="color:{color};">[유물 / {r["grade"]} / {r["price"]:,}골드]</div>'
            f'<div class="desc">{_br(r["desc"])}</div></div>')


def dex_card(k):
    """처음 얻을 때 카드 (상시 능력은 '다시 얻으면' 안내 포함)"""
    a = ABILITIES[k]
    if a["kind"] == "passive":
        return _dx("passive", a["icon"], a["name"], kind_tag(k), desc_of(k, 1),
                   '<div class="up"><b>다시 얻으면</b>효과가 더해져요</div>')
    return _dx("act", a["icon"], a["name"], kind_tag(k), desc_of(k, 1))


def dex_up_card(k):
    """강화 카드 (이미 가진 능력을 다시 얻을 때 나오는 보라색 카드)"""
    a = ABILITIES[k]
    return _dx("upg", a["icon"], a["up_name"], "강화", up_desc_of(k, 1))


def dex_cast_pair(k):
    """시전 모습: 게임 중 능력 카드 강화 전 → 강화 카드 → 1단계 강화 후 (한 줄에 3장)"""
    a = ABILITIES[k]
    card = lambda lv: _dx("ready still", a["icon"], a["name"], "클릭으로 사용 가능", desc_of(k, lv))
    return ('<div class="dx-grid dx-cast">'
            f'<div><div class="dx-lbl">강화 전</div>{card(1)}</div>'
            f'<div><div class="dx-lbl">강화 카드</div>{dex_up_card(k)}</div>'
            f'<div><div class="dx-lbl">1단계 강화 후</div>{card(2)}</div>'
            '</div>')


def dex_screen():
    """모든 능력의 설명을 보여주는 도감"""
    st.markdown(TITLE_CSS + DEX_CSS, unsafe_allow_html=True)
    st.markdown('<div class="dx-head">📖 능력 도감</div>'
                '<div class="dx-sub">레벨을 클리어하면 이 중에서 능력을 하나 고를 수 있어요</div>',
                unsafe_allow_html=True)
    passive = [k for k in ABILITIES if ABILITIES[k]["kind"] == "passive"]
    use = [k for k in ABILITIES if ABILITIES[k]["kind"] != "passive"]
    rnd = "".join(_dx("rnd", sp["icon"], sp["name"], "특별", sp["desc"]) for sp in SPECIALS.values())
    st.markdown(
        f'<div class="dx-sec">상시 능력 ({len(passive)})</div>'
        f'<div class="dx-grid">{"".join(dex_card(k) for k in passive)}</div>'
        f'<div class="dx-sec">사용 능력 ({len(use)})</div>'
        f'<div class="dx-grid">{"".join(dex_card(k) for k in use)}</div>'
        f'<div class="dx-sec">사용 능력 강화</div>'
        f'<div class="dx-grid">{"".join(dex_up_card(k) for k in use if "up" in ABILITIES[k])}</div>'
        f'<div class="dx-sec">특별</div><div class="dx-grid">{rnd}</div>'
        f'<div class="dx-sec">저주 ({len(CURSES)})</div>'
        f'<div class="dx-sub">레벨 10, 20, 25, 30, 34 ...을 클리어할 때마다 저주를 하나 골라야 해요</div>'
        f'<div class="dx-grid">{"".join(_dx("curse", c["icon"], c["name"], "저주", curse_desc(k)) for k, c in CURSES.items())}</div>'
        f'<div class="dx-sec">유물 ({len(RELICS)})</div>'
        f'<div class="dx-sub">레벨 10, 20, 30 ...을 클리어할 때마다 상점에서 골드로 살 수 있어요</div>'
        f'<div class="dx-grid">{"".join(dex_relic(k) for k in sorted(RELICS, key=lambda x: (list(GRADES).index(RELICS[x]["grade"]), RELICS[x]["price"])))}</div>'
        f'<div class="dx-sec">시전 모습</div>'
        f'<div class="dx-sub">게임 중 사용 능력 카드가 강화 전과 1단계 강화 후에 어떻게 보이는지 보여줘요</div>'
        f'{"".join(dex_cast_pair(k) for k in use)}'
        f'{dex_unique_relics()}',
        unsafe_allow_html=True,
    )


def dex_unique_relics():
    """도감 맨 아래: 사용 능력별 고유 유물 → 콜라보 고유 유물 (두 능력이 모두 있어야 발동)"""
    order = lambda ks: sorted(ks, key=lambda x: (list(GRADES).index(RELICS[x]["grade"]), RELICS[x]["price"]))
    html = ('<div class="dx-sec">고유 유물</div>'
            '<div class="dx-sub">각 사용 능력을 강화하는 유물이에요. 그 능력을 가지고 있으면 상점에 더 잘 나와요</div>')
    for ab, a in ABILITIES.items():
        if a["kind"] == "passive":
            continue
        ks = [k for k, v in RELIC_AB.items() if v == ab]
        if ks:
            html += (f'<div class="dx-sub" style="font-weight:800;margin-top:10px;">{a["icon"]} {a["name"]}</div>'
                     f'<div class="dx-grid">{"".join(dex_relic(k) for k in order(ks))}</div>')
    collab = [k for k, v in RELIC_AB.items() if not isinstance(v, str)]
    if collab:
        html += ('<div class="dx-sec">콜라보 고유 유물</div>'
                 '<div class="dx-sub">두 개의 사용 능력을 모두 가지고 있어야 발동하는 유물이에요</div>')
        for k in order(collab):
            names = " + ".join(f'{ABILITIES[x]["icon"]} {ABILITIES[x]["name"]}' for x in RELIC_AB[k])
            html += (f'<div class="dx-sub" style="font-weight:800;margin-top:10px;">{names}</div>'
                     f'<div class="dx-grid">{dex_relic(k)}</div>')
    return html


if "screen" not in s:
    s.screen = "title"                    # 처음 접속하면 시작 화면부터
if s.screen in ("title", "dex", "board"):
    with st.sidebar:                      # 시작 화면 사이드 탭: 처음 화면 / 능력 도감 / 리더보드
        if st.button("🏠 처음 화면", key="side_title", use_container_width=True,
                     disabled=s.screen == "title"):
            s.screen = "title"
            st.rerun()
        if st.button("📖 능력 도감", key="side_dex", use_container_width=True,
                     disabled=s.screen == "dex"):
            s.screen = "dex"
            st.rerun()
        if st.button("🏆 리더보드", key="side_board", use_container_width=True,
                     disabled=s.screen == "board"):
            s.screen = "board"
            st.rerun()
    if s.screen == "title":
        title_screen()
    elif s.screen == "dex":
        dex_screen()
    else:
        board_screen()
    st.stop()

# ---------------------------------------------------------------- 화면 상단
st.title("❄️ 랜덤 눈싸움" + (" : 클래식" if is_classic() else ""))
st.caption(f"레벨 {s.level}" + (" · ♾️ 무한모드" if s.endless else "")
           + (f" · 🏆 최고기록 레벨 {record_best()}" if record_best() else ""))
side_board()                                  # 오른쪽 빈 공간 리더보드
gold_panel()                                  # 왼쪽 빈 공간 나의 골드

with st.sidebar:
    if st.button("🏠 처음 화면", key="go_title", use_container_width=True):
        s.screen = "title"                # 처음 화면으로 (다시 시작하면 레벨 1부터)
        st.rerun()
    if s.phase != "lose":                 # 포기: 한 번 더 물어본 뒤 기록 등록 화면으로
        if not s.get("confirm_quit"):
            if st.button("🏳️ 포기", key="quit", use_container_width=True):
                s.confirm_quit = True
                st.rerun()
        else:
            st.warning("정말 포기할까요?")
            q1, q2 = st.columns(2)
            if q1.button("포기", key="quit_yes", use_container_width=True, type="primary"):
                s.confirm_quit = False
                s.queue, s.my_delta, s.opp_delta, s.head_msg = [], 0, 0, None
                s.over_reason = "quit"
                if s.phase in ("clear", "victory", "curse", "purify", "shop"):   # 방금 깬 레벨까지 클리어로 인정
                    s.quit_cleared = s.level
                s.phase = "lose"
                st.rerun()
            if q2.button("계속", key="quit_no", use_container_width=True):
                s.confirm_quit = False
                st.rerun()
    st.header("내 능력")
    st.caption("이미 가진 능력을 다시 얻으면 강화돼요.")
    if not s.abilities:
        st.write("아직 능력이 없어요.")
    for idx, k in enumerate(s.abilities):
        a = ABILITIES[k]
        lv = lv_of(k)
        badge = ""
        if lv > 1:
            badge = f" `강화 {lv - 1}`" if "up" in a else f" `x{lv}`"
        tag = f" `{KIND_LABEL[a['kind']]}`"
        line = f"{a['icon']} **{a['name']}**{badge}{tag}  \n{desc_of(k).replace(chr(10), ' ')}"
        if a["kind"] != "passive":
            line += ("  \n쿨타임 X · 클릭으로 사용 가능" if cd_of(k) < 0 else
                     f"  \n쿨타임 {cd_of(k)}라운드" + (
                         f" · 남은 {s.cd[idx]}라운드" if s.cd[idx] else " · 클릭으로 사용 가능"))
        st.markdown(line)
    if s.get("relics"):
        st.header("내 유물")
        for k, n in s.relics.items():
            r = RELICS[k]
            st.markdown(f"{r['icon']} **{r['name']}**{f' `x{n}`' if n > 1 else ''} `{r['grade']}`  \n"
                        f"{r['desc'].replace(chr(10), ' ')}")
    if s.curses:
        st.header("내 저주")
        for k, n in s.curses.items():
            c = CURSES[k]
            st.markdown(f"{c['icon']} **{c['name']}**{f' `x{n}`' if n > 1 else ''} `저주`  \n"
                        f"{curse_desc(k, n).replace(chr(10), ' ')}")

CARD_CSS = """
<style>
.sb-card {
    height: 150px; border-radius: 14px; border: 5px solid #b0bec5;
    background: #eceff1; display: flex; flex-direction: column;
    align-items: center; justify-content: center; position: relative;
}
.sb-card .big { font-size: 2.6rem; font-weight: 800; line-height: 1.1; color: #000; }
.sb-card .tag { font-size: 0.95rem; font-weight: 700; margin-top: 4px; }
.sb-card.flip { animation: sbflip 0.8s ease; background: #fff; }
.sb-card.still { animation: none; }
.sb-card.mine { border-color: #e53935; }
.sb-card.mine .tag { color: #e53935; }
.sb-card.opp { border-color: #1e88e5; }
.sb-card.opp .tag { color: #1e88e5; }
.sb-card.rest .tag { color: #78909c; }
.sb-card.show .tag { color: #78909c; }
/* 이번 라운드의 눈덩이: 얼음덩이는 하늘색, 거대 눈덩이는 보라색 테두리 */
.sb-card.show.ice { border-color: #4fc3f7; } .sb-card.show.ice .tag { color: #039be5; }
.sb-card.show.giant { border-color: #8e24aa; } .sb-card.show.giant .tag { color: #8e24aa; }
.sb-card.show.giant_ice { border-color: #0D47A1; } .sb-card.show.giant_ice .tag { color: #0D47A1; }
.sb-card.show.sel { border-color: #fb8c00; background: #fff3e0; }
.ab-card {
    min-height: 250px; border-radius: 14px; border: 5px solid #b0bec5;
    background: #fff; display: flex; flex-direction: column;
    align-items: center; justify-content: center; text-align: center;
    padding: 12px; animation: sbflip 0.8s ease; margin-bottom: 8px;
}
.ab-card .icon { font-size: 2.6rem; line-height: 1.1; }
.ab-card .name { font-size: 1.4rem; font-weight: 800; color: #000; margin-top: 6px; }
.ab-card .tag { font-size: 0.95rem; font-weight: 700; margin: 4px 0 8px; }
.ab-card .desc { font-size: 1rem; font-weight: 600; color: #000; }
.ab-card .own { font-size: 0.85rem; font-weight: 700; color: #78909c; margin-top: 8px; }
.ab-card.passive { border-color: #43a047; } .ab-card.passive .tag { color: #43a047; }
.ab-card.act { border-color: #fb8c00; } .ab-card.act .tag { color: #fb8c00; }
.ab-card.upg { border-color: #8e24aa; background: #f3e5f5; }
.ab-card.upg .tag { color: #8e24aa; }
.ab-card.rnd { border-color: #fbc02d; background: #fffde7; }
.ab-card.rnd .tag { color: #f9a825; }
.ab-card.dim { opacity: 0.45; }
.ab-card .boost { font-size: 0.9rem; font-weight: 800; color: #e65100; margin-top: 8px;
                  padding: 2px 10px; border-radius: 999px; background: #fff3e0; }
.ab-card.curse { border-color: #4a148c; background: #ede7f6; } .ab-card.curse .tag { color: #c62828; }
.ab-card.curse .own { color: #4a148c; }
/* 사용 가능: 초록 / 적용중: 진한 초록 / 쿨타임: 회색 */
.ab-card.s-ready { border-color: #43a047; } .ab-card.s-ready .tag { color: #43a047; }
.ab-card.s-active { border-color: #1b5e20; background: #e8f5e9; }
.ab-card.s-active .tag { color: #1b5e20; }
.ab-card.s-cool { border-color: #b0bec5; } .ab-card.s-cool .tag { color: #78909c; }
.ab-card.s-off { border-color: #e53935; } .ab-card.s-off .tag { color: #e53935; }
/* 카드 전체가 버튼: 투명한 버튼을 카드 위에 덮어 씌움
   (Streamlit이 버튼 영역을 fit-content 폭으로 잡아서 강제로 카드 크기에 맞춤) */
:is([class*="st-key-abcard_"], [class*="st-key-ballcard_"]) { position: relative; gap: 0; }
:is([class*="st-key-abcard_"], [class*="st-key-ballcard_"]) [data-testid="stElementContainer"]:has(button) {
    position: absolute !important; inset: 0 !important; margin: 0 !important;
    width: 100% !important; height: 100% !important; max-width: none !important;
    z-index: 2;
}
:is([class*="st-key-abcard_"], [class*="st-key-ballcard_"]) [data-testid="stButton"],
:is([class*="st-key-abcard_"], [class*="st-key-ballcard_"]) button {
    width: 100% !important; height: 100% !important; min-height: 0 !important;
}
:is([class*="st-key-abcard_"], [class*="st-key-ballcard_"]) button { opacity: 0; cursor: pointer; }
:is([class*="st-key-abcard_"], [class*="st-key-ballcard_"]) button:disabled { cursor: default; }
:is([class*="st-key-abcard_"], [class*="st-key-ballcard_"]):has(button:not(:disabled)):hover
    :is(.ab-card, .sb-card) { transform: translateY(-3px); transition: transform 0.15s; }
.ab-card.still { animation: none; min-height: 210px; }
/* 섞기 / 던지기: 가로로 긴 직사각형 버튼 */
[class*="st-key-bigbtn_"] button {
    height: 60px; border-radius: 8px;
}
[class*="st-key-bigbtn_"] button p { font-size: 1.25rem; font-weight: 800; }
@keyframes sbflip {
    0%   { transform: rotateY(90deg) scale(0.9); }
    100% { transform: rotateY(0deg) scale(1); }
}
</style>
"""
st.markdown(CARD_CSS, unsafe_allow_html=True)


def ball_text(b):
    """카드 가운데 숫자 (저주 '새벽 안개'·'돌발안개'로 숨겨진 눈덩이는 ?)"""
    return "?" if b.get("fog") else str(b["v"])


def ball_name(b, i):
    if b["t"] == "ice":
        return "얼음덩이"
    if b["t"] == "giant":
        return "거대 눈덩이"
    if b["t"] == "giant_ice":
        return "거대 얼음덩이"
    return f"눈덩이 {i + 1}"


def card_html(i, value=None, who=None, tag=None, extra_cls=""):
    """value가 있으면 뒤집힌(숫자 공개) 카드, who는 'mine' / 'opp' / 'rest' / 'show'"""
    if value is None:
        return (f'<div class="sb-card"><div class="big">❄️</div>'
                f'<div class="tag">눈덩이 {i + 1}</div></div>')
    tag = tag or {"mine": "내가 고른 눈덩이", "opp": "상대가 고른 눈덩이",
                  "show": f"눈덩이 {i + 1}"}.get(who, "아무도 안 고른 눈덩이")
    return (f'<div class="sb-card flip {who} {extra_cls}"><div class="big">{value}</div>'
            f'<div class="tag">{tag}</div></div>')


def _card(cls, icon, name, tag, desc, extra=""):
    return (f'<div class="ab-card {cls}"><div class="icon">{icon}</div>'
            f'<div class="name">{name}</div>'
            f'<div class="tag">[{tag}]</div>'
            f'<div class="desc">{desc.replace(chr(10), "<br>")}</div>{extra}</div>')


def offer_card(k):
    # 레벨 클리어 후 선택 화면 카드: 처음 얻는 능력 / 이미 가진 능력(강화) / 랜덤 훈련
    # 골드로 강화한 선택지는 증가 효과 2배 (처음 얻는 사용 능력은 그대로)
    boost = s.get("offer_boost") and boostable(k)
    mark = '<div class="boost">✨ 효과 2배</div>' if boost else ""
    st_ = 2 if boost else 1
    if k in SPECIALS:
        sp = SPECIALS[k]
        return _card("rnd", sp["icon"], sp["name"], "특별", special_desc(k))
    a = ABILITIES[k]
    cls = "passive" if a["kind"] == "passive" else "act"
    owned = lv_of(k)
    if not owned:                                  # 처음 얻는 능력
        return _card(cls, a["icon"], a["name"], kind_tag(k), desc_of(k, st_), mark)
    if "up" in a:                                  # 강화
        return _card("upg", a["icon"], a["up_name"], "강화", up_desc_of(k, step=st_), mark)
    # 상시 능력: 같은 설명, 효과만 더해짐
    return _card(cls, a["icon"], a["name"], kind_tag(k), desc_of(k, st_), mark)


def curse_card(k):
    """저주 선택 카드"""
    c = CURSES[k]
    if c.get("instant"):                  # 미지의 저주·마녀의 장난: 가질 수 없으니 기본 설명
        return _card("curse", c["icon"], c["name"], "저주", c["desc"])
    return _card("curse", c["icon"], c["name"], "저주", curse_desc(k, ccount(k) + 1, ccount(k)))   # 이미 가졌으면 '전→후' 효과


def use_card(k, state, cd_left):
    """state: 'active'(적용중) / 'ready'(사용 가능) / 'cool'(쿨타임 중) / 'off'(사용 불가)"""
    a = ABILITIES[k]
    tag = {"active": "적용중 · 다시 누르면 취소", "ready": "클릭으로 사용 가능",
           "cool": f"남은 쿨타임 : {cd_left}", "off": "사용 불가"}[state]
    if k == "sacrifice" and s.get("sac_n"):       # 피의 희생: 이번 턴에 쓴 횟수와 늘어난 피해
        tag = f"{s.sac_n}회 사용 · 피해 +{s.sac_n * eff(k)}% · 더 누르면 추가"
    return _card(f"act s-{state} still", a["icon"], a["name"], tag, desc_of(k))


def ability_use_cards(idxs, lock_others=False, blocked=(), frozen=False):
    """능력 카드를 그린다. 카드 자체를 누르면 사용 / 적용중이면 취소.
    lock_others: 적용중이 아닌 카드는 누를 수 없게 함
    blocked: 지금 상황에서 쓸 수 없는 능력(보유 슬롯 번호). 눌린 능력의 번호를 돌려준다."""
    clicked = None
    if s.get("sniped"):                   # 저주 '헤더 저격': 이번 턴 봉인된 능력
        blocked = set(blocked) | (set(s.sniped) & set(idxs))
    if ccount("limit"):                   # 저주 '제약': 이번 턴 사용 수 안내, 다 쓰면 나머지는 사용 불가
        st.caption(f"🔒 제약: 이번 턴에 쓴 능력 {s.get('turn_uses', 0)}/{LIMIT_USES}")
        if limit_reached():
            blocked = set(blocked) | {i for i in idxs if i not in s.active and i != s.mode_idx}
    for row in range(0, len(idxs), 3):
        cols = st.columns(3)
        for c, idx in zip(cols, idxs[row:row + 3]):
            k = s.abilities[idx]
            used = idx in s.active or idx == s.mode_idx   # 선택 중인 능력도 적용중으로 표시
            ready = s.cd[idx] == 0 and not used
            if used:
                state = "active"
            elif not ready:
                state = "cool"
            else:                                         # 쓸 수 있는 차례지만 지금 상황에서 불가
                state = "off" if idx in blocked else "ready"
            with c.container(key=f"abcard_{idx}"):
                st.markdown(use_card(k, state, s.cd[idx]), unsafe_allow_html=True)
                clickable = not frozen and (used or (ready and not lock_others and idx not in blocked))
                if st.button(" ", key=f"use_{idx}", disabled=not clickable):
                    clicked = idx
    return clicked


def rest_idx():
    """아무도 고르지 않은 눈덩이 번호 (없으면 None)"""
    rest = [j for j in range(len(s.balls)) if j not in s.my_idxs and j != s.ai_idx]
    return rest[0] if rest else None


def toggle_post(clicked):
    """'던지기 전' 능력 켜기/끄기 (끄면 쿨타임도 되돌림)"""
    k = s.abilities[clicked]
    if clicked in s.active:
        s.active.discard(clicked)
        s.cd[clicked] = 0
        s.turn_uses = max(0, s.get("turn_uses", 0) - 1)   # 취소하면 사용 횟수도 되돌림
        if k == "swap":                       # 교체 취소: 원래 눈덩이로
            s.my_idxs = [s.swap_from]
            s.swap_from = None
    else:
        s.active.add(clicked)
        use_ability(clicked)
        if k == "swap":                       # 아무도 안 고른 눈덩이와 바꿈
            s.swap_from = s.my_idxs[0]
            s.my_idxs = [rest_idx()]


def bless_mult():
    """눈의 축복을 켜 뒀으면 눈덩이 수치 배율"""
    on = any(s.abilities[i] == "bless" for i in s.active)
    return 1 + eff("bless") // 100 if on else 1


def on_shuffle():
    """섞기 버튼: 섞기 화면일 때 한 번만 동작 (여러 번 눌러도 효과 없음)"""
    if s.phase != "show" or s.mode is not None:
        return
    m = bless_mult()
    if m > 1:                                     # 축복을 눈덩이에 확정 반영
        s.balls = [{**b, "v": b["v"] * m} for b in s.balls]          # 덫 표시는 그대로
        s.active = {i for i in s.active if s.abilities[i] != "bless"}
    random.shuffle(s.balls)
    s.phase = "pick"
    found = []
    for _ in range(rcount("magnifier")):          # 돋보기: 1개마다 50% 확률로 눈덩이 하나 공개
        hidden = [j for j in range(len(s.balls)) if j not in s.detected]
        if hidden and random.random() < MAGNIFIER_P:
            j = random.choice(hidden)
            s.detected.append(j)
            found.append(str(j + 1))
    if found:
        s.radar_msg = f"🔎 돋보기! 눈덩이 {', '.join(found)}의 정보를 알아냈어요."


def on_throw():
    """던지기 버튼: 던지기 화면에서 한 번만 접수 (여러 번 눌러도 효과 없음)"""
    if s.phase == "throw" and not s.throw_pending:
        s.throw_pending = True
        s.queue += resolve_throw()                # 결과를 바로 계산해서 순서대로 쌓아 둠


hp_ph = st.empty()
scene_ph = st.empty()                     # HP 아래 눈싸움 장면 (나 vs 상대)

SCENE_CSS = """
<style>
.sc { position: relative; height: 150px; margin: 4px 0 6px; border-radius: 16px; overflow: hidden;
      background: linear-gradient(#EAF3FA, #EAF3FA 62%, #FFFFFF 62%); }
.sc.s1 { background: linear-gradient(#C9DCEC, #C9DCEC 62%, #EEF4F9 62%); }
.sc.s2 { background: linear-gradient(#9FB8CF, #9FB8CF 62%, #DCE6EF 62%); }
.sc .flake { position: absolute; top: -10px; border-radius: 50%; background: #fff; z-index: 0;
             box-shadow: 0 0 0 1px rgba(144,164,174,0.35); animation-timing-function: linear;
             animation-iteration-count: infinite; }
.sc .f0 { animation-name: sc-fall0; } .sc .f1 { animation-name: sc-fall1; } .sc .f2 { animation-name: sc-fall2; }
@keyframes sc-fall0 { to { transform: translate(8px, 170px); } }
@keyframes sc-fall1 { to { transform: translate(220px, 170px); } }
@keyframes sc-fall2 { to { transform: translate(520px, 170px); } }
.sc .who, .sc .ball, .sc .pop { z-index: 1; }
.sc .who { position: absolute; top: 34px; width: 74px; height: 74px; border-radius: 50%;
           display: flex; align-items: center; justify-content: center; color: #fff;
           font-weight: 900; font-size: 1.05rem; box-shadow: 0 6px 0 rgba(18,38,63,0.12); }
.sc .me { left: 8%; background: #E53935; animation: sc-bob 1.6s ease-in-out infinite; }
.sc .op { right: 8%; background: #1E88E5; animation: sc-bob 1.6s ease-in-out 0.8s infinite; }
/* 빙결: 상대가 네모난 하늘색 얼음 안에 갇힘, 위아래로 흔들리는 동작 멈춤 (맞으면 얼음째 흔들림) */
.sc .op.frozen { animation: none; }
.sc .op .ice { position: absolute; inset: -12px; border-radius: 10px; border: 3px solid #4FC3F7;
               background: rgba(179, 229, 252, 0.55);
               box-shadow: inset 6px 6px 0 rgba(255, 255, 255, 0.55), 0 4px 0 rgba(18, 38, 63, 0.10); }
.sc .ball { position: absolute; top: 52px; width: 26px; height: 26px; opacity: 0; }
.sc .ball i { display: block; width: 26px; height: 26px; border-radius: 50%; background: #fff;
              border: 3px solid #90A4AE; box-sizing: border-box; }
.sc .to-op { animation: sc-to-op 0.5s linear forwards; }
.sc .to-me { animation: sc-to-me 0.5s linear forwards; }
.sc .ball i { animation: sc-arc 0.5s ease-in-out; }
/* 던지는 눈덩이 모양: 얼음은 하늘색, 거대는 큰 원 (작은 원 = 지금 눈덩이 크기 26px) */
.sc .ball.ice i, .sc .ball.giant_ice i { background: #B3E5FC; border-color: #4FC3F7; }
.sc .ball.giant, .sc .ball.giant_ice { top: 43px; width: 44px; height: 44px; }
.sc .ball.giant i, .sc .ball.giant_ice i { width: 44px; height: 44px; border-width: 4px; }
.sc .late, .sc .late i { animation-delay: 0.5s; }
.sc .op.hit { animation: sc-shake 0.4s 0.45s; }
.sc .me.hit { animation: sc-shake 0.4s 0.45s; }
.sc .me.hop { animation: sc-hop 0.5s 0.15s; }
.sc .me.heal, .sc .op.heal { animation: sc-heal 0.8s; }
.sc .op.zap, .sc .me.zap { animation: sc-shake 0.4s; }
.sc .ball.over { top: 6px; }
.sc .op.hit.late { animation: sc-shake 0.4s 0.95s; }
/* 양손잡이: 눈덩이 2개가 차례로 날아가고, 상대는 두 번 맞음 */
.sc .ball.second { margin-top: 14px; }
.sc .second, .sc .second i { animation-delay: 0.25s; }
.sc .op.hit2 { animation: sc-shake 0.3s 0.45s, sc-shake 0.3s 0.75s; }
@keyframes sc-bob { 50% { transform: translateY(-6px); } }
@keyframes sc-to-op { 0% { left: calc(8% + 70px); opacity: 1; } 96% { opacity: 1; }
                      100% { left: calc(92% - 96px); opacity: 0; } }
@keyframes sc-to-me { 0% { left: calc(92% - 96px); opacity: 1; } 96% { opacity: 1; }
                      100% { left: calc(8% + 70px); opacity: 0; } }
@keyframes sc-arc { 50% { transform: translateY(-46px); } }
@keyframes sc-shake { 20% { transform: translateX(-9px); } 40% { transform: translateX(9px); }
                      60% { transform: translateX(-6px); } 80% { transform: translateX(6px); } }
@keyframes sc-hop { 50% { transform: translateY(-34px); } }
@keyframes sc-heal { 50% { box-shadow: 0 0 0 12px rgba(67,160,71,0.35); } }
.sc .skull { position: absolute; top: 42px; font-size: 38px; line-height: 1; opacity: 0; z-index: 3;
             transform: translateX(-50%); animation: sc-skull 1.4s ease-out forwards; pointer-events: none;
             }
.sc .skull.sk-me { left: calc(8% + 37px); } .sc .skull.sk-op { left: calc(92% - 37px); }
@keyframes sc-skull { 0% { opacity: 1; transform: translateX(-50%) scale(0.6); }
                      25% { opacity: 1; transform: translateX(-50%) translateY(-6px) scale(1.1); }
                      100% { opacity: 0; transform: translateX(-50%) translateY(-14px) scale(2.4); } }
.sc .pop { position: absolute; left: 50%; top: 50%; font-size: 39px; line-height: 1; opacity: 0;
           transform: translate(-50%, -50%); animation: sc-pop 1s ease-out forwards; pointer-events: none; }
@keyframes sc-pop { 0% { opacity: 1; transform: translate(-50%, -50%) scale(0.6); }
                    25% { opacity: 1; transform: translate(-50%, -50%) scale(1.1); }
                    100% { opacity: 0; transform: translate(-50%, -50%) scale(2.6); } }
@media (prefers-reduced-motion: reduce) { .sc * { animation: none !important; } .sc .ball, .sc .pop, .sc .flake, .sc .skull { display: none; } }
</style>
"""


def draw_scene(fx=None, ball="snow"):
    """나(빨강) vs 상대(파랑) 눈싸움 장면. fx: 이번에 보여줄 동작
    me: 내가 던져 맞힘 / opp: 상대가 던져 맞음 / dodge: 상대 눈덩이 피함 / reflect: 반사
    zap: 상대가 능력 피해(점화·함정) / heal: 내가 회복"""
    me_cls = {"opp": "hit", "dodge": "hop", "heal": "heal", "hurt": "zap"}.get(fx, "")
    op_cls = {"me": "hit", "me2": "hit2", "reflect": "hit", "zap": "zap"}.get(fx, "")
    frozen = (s.phase in ("show", "pick", "throw")
              and any(s.abilities[i] == "freeze" for i in s.active))   # 빙결이 켜져 있는 동안
    if frozen:
        op_cls += " frozen"
    # ball: 던지는 눈덩이 종류 (snow / ice / giant / giant_ice) → 크기·색
    b = ball or "snow"
    b1, _, b2 = b.partition("|")              # 양손잡이: "snow|ice"처럼 두 개
    balls = {
        "me2": (f'<div class="ball {b1} to-op"><i></i></div>'
                f'<div class="ball {b2 or b1} to-op second"><i></i></div>'),
        "me": f'<div class="ball {b} to-op"><i></i></div>',
        # 빗나감(저주 '적중률 감소'): 상대 위로 날아가 맞지 않음
        "miss": (f'<div class="ball {b1} to-op over"><i></i></div>'
                 + (f'<div class="ball {b2} to-op over second"><i></i></div>' if b2 else "")),
        "opp": f'<div class="ball {b} to-me"><i></i></div>',
        "dodge": f'<div class="ball {b} to-me"><i></i></div>',
        "reflect": f'<div class="ball {b} to-me"><i></i></div><div class="ball {b} to-op late"><i></i></div>',
    }.get(fx, "")
    if fx == "reflect":
        op_cls = "hit late"
    # 방금 사용한 능력이 있으면 가운데에 이모티콘이 커지며 사라지는 이펙트 (한 번만)
    # 이모티콘 이펙트: 화면이 다시 그려져도 시작한 시점부터 이어서 재생 (끝난 건 지움)
    now = time.time()
    s.fx_icons = [p for p in s.get("fx_icons", []) if now - p[1] < POP_TIME]
    for icon, t0 in s.fx_icons:
        balls += f'<div class="pop" style="animation-delay: -{now - t0:.2f}s">{icon}</div>'
    ice = '<span class="ice"></span>' if frozen else ""
    # 사망 모션: 죽은 쪽 위에 해골이 떠서 커지며 사라짐 (화면이 다시 그려져도 이어서 재생)
    death = s.get("death")
    if death and now - death[1] < DEATH_TIME:
        balls += (f'<div class="skull sk-{death[0]}" style="animation-delay: -{now - death[1]:.2f}s">'
                  '💀</div>')
    # 내리는 눈: 평소엔 약하게, 눈보라 1·2단계엔 더 많이, 바람에 왼쪽→오른쪽으로
    stage = storm_stage() if s.phase in ("show", "pick", "throw") else 0
    # (눈 개수, 떨어지는 시간 배율, 왼쪽에서 시작하는 범위%, 눈 크기들)
    count, speed, start, sizes = {0: (14, 1.0, 0, (3, 4, 4, 5, 6)),
                                  1: (60, 0.45, -40, (3, 4, 5, 5, 6)),
                                  2: (120, 0.25, -80, (4, 5, 5, 6, 7))}[stage]
    rng = random.Random(7)                    # 같은 자리에 같은 눈 (화면이 다시 그려져도 이어서 내림)
    flakes = ""
    for _ in range(count):
        size = rng.choice(sizes)
        dur = rng.uniform(4.0, 7.0) * speed
        delay = -((now + rng.uniform(0, 10)) % dur)    # 지금 시각 기준으로 이어서 재생
        left = rng.uniform(start, 100)          # 바람이 셀수록 왼쪽 밖에서부터 날아 들어옴
        flakes += (f'<i class="flake f{stage}" style="left:{left:.1f}%;width:{size}px;height:{size}px;'
                   f'animation-duration:{dur:.2f}s;animation-delay:{delay:.2f}s"></i>')
    # 매번 내용이 조금씩 달라야 같은 동작이 이어져도 애니메이션이 다시 재생됨
    scene_ph.markdown(
        f'{SCENE_CSS}<div class="sc s{stage}" data-n="{time.time()}">{flakes}'
        f'<div class="who me {me_cls}">나</div>'
        f'<div class="who op {op_cls}">상대{ice}</div>{balls}</div>',
        unsafe_allow_html=True,
    )


def hp_row(label, hp, max_hp, color, track, shield=0):
    pct = max(hp, 0) / max(max_hp, 1) * 100
    sh = f' <span style="color:#455a64;">+ 🛡️ {shield:,}</span>' if shield > 0 else ""
    return (
        '<div style="display:flex;align-items:center;margin-bottom:10px;">'
        f'<div style="width:90px;font-weight:700;font-size:1.05rem;color:{color};">{label}</div>'
        f'<div style="flex:1;position:relative;height:34px;border-radius:17px;background:{track};overflow:hidden;">'
        f'<div style="width:{pct}%;height:100%;background:{color};transition:width 0.2s;"></div>'
        '<div style="position:absolute;inset:0;display:flex;align-items:center;'
        'justify-content:center;font-weight:800;font-size:1.15rem;color:#000;">'
        f'{max(hp, 0):,} / {max_hp:,}{sh}</div></div></div>'
    )


def draw_hp():
    # 첫째 줄: 내 HP(빨강), 둘째 줄: 상대 HP(파랑)
    hp_ph.markdown(
        hp_row("내 HP", s.my_hp, s.my_max, "#e53935", "#ffcdd2", s.get("my_shield", 0))
        + hp_row("상대 HP", s.opp_hp, opp_max_hp(s.level), "#1e88e5", "#bbdefb", s.get("opp_shield", 0)),
        unsafe_allow_html=True,
    )


def max_of(who):
    return s.my_max if who == "my" else opp_max_hp(s.level)


def logical_hp(who):
    """실제 체력 = 화면의 HP + 체력 변화량 + 아직 순서를 기다리는 변화"""
    queued = sum(step.get(who, 0) for step in s.queue)
    return s[f"{who}_hp"] + s[f"{who}_delta"] + queued


class Plan:
    """체력 변화와 로그를 순서대로 계획 (실제 체력 기준으로 0~최대 범위 안에서만 변화)"""

    def __init__(self):
        self.hp = {"my": logical_hp("my"), "opp": logical_hp("opp")}
        self.steps = []
        self.my_max = max(0, s.my_max + sum(st_.get("mx", 0) for st_ in s.queue))
        # 보호막: 체력보다 먼저 깎임 (최대 체력과 상관없이 쌓이고, 턴이 끝나면 모두 사라짐)
        self.sh = {w: s.get(f"{w}_shield", 0) + sum(st_.get(f"{w}_sh", 0) for st_ in s.queue)
                   for w in ("my", "opp")}

    def step(self, msg, my=0, opp=0, pause=0.4, fx=None, ball="snow", speed=1.0):
        ch, shc = {}, {}
        if opp < 0 and ccount("revenge"):         # 복수심: 적이 받은 피해 기록 (보호막에 막힌 것 포함)
            s.opp_taken = s.get("opp_taken", 0) + (-opp)
        if my < 0 and ccount("bleed") and s.get("bleed_on"):   # 출혈: 이번 라운드에 이미 체력을 잃었으면 더
            my -= BLEED_HP * ccount("bleed")
            msg = f"{msg} · 🩸 출혈 +{BLEED_HP * ccount('bleed')}"
        before_my = self.hp["my"]
        for who, n in (("my", my), ("opp", opp)):
            shc[who] = 0
            if n < 0 and self.sh[who] > 0:        # 보호막이 먼저 막음
                absorb = min(-n, self.sh[who])
                self.sh[who] -= absorb
                shc[who] = -absorb
                n += absorb
            top = self.my_max if who == "my" else max_of(who)
            new = min(max(self.hp[who] + n, 0), top)
            ch[who] = new - self.hp[who]
            self.hp[who] = new
        mx = 0
        if ch["my"] < 0:
            s.hp_lost_lv = True                   # 저주 '죄책감' 판정: 이번 레벨에 체력을 잃었음
        if ch["my"] < 0 and ccount("shock") and self.my_max > 0:   # 저주 '충격': 최대 체력 감소
            mx = -min(SHOCK_MAX * ccount("shock"), self.my_max)
            self.my_max += mx
            self.hp["my"] = min(self.hp["my"], self.my_max)
            msg = f"{msg} · ⚡ 최대 체력 {mx}"
        self.steps.append({"msg": msg, "my": ch["my"], "opp": ch["opp"], "pause": pause, "fx": fx,
                           "ball": ball, "mx": mx, "my_sh": shc["my"], "opp_sh": shc["opp"],
                           "speed": speed})
        if ch["my"] < 0 and ccount("bleed"):
            s.bleed_on = True                     # 출혈 시작 (이번 라운드 동안)
        # 부담감(절반): 이번 라운드에 처음으로 체력이 절반 이하가 되면 더 잃음
        if (ch["my"] < 0 and ccount("halfhp") and not s.get("halfhp_used") and self.hp["my"] > 0
                and before_my > self.my_max / 2 >= self.hp["my"]):
            s.halfhp_used = True
            n = HALFHP_LOSS * ccount("halfhp")
            self.step(f"😥 부담감! 체력 {n} 잃음", my=-n, pause=0.4, fx="hurt", speed=0.5)

    def do(self, what):                       # "end" / "clear" / "lose"
        self.steps.append({"do": what})

    def dead(self, who):
        return self.hp[who] <= 0


BIG_DRAIN = 100          # 변화량이 이 값 이상이면 여러 칸씩 한 번에 반영 (큰 피해를 빨리)
BIG_DRAIN_FRAMES = 30    # 그때 화면을 몇 번에 나눠 그릴지


def animate(speed=1.0):
    """체력 변화량을 현재 HP에 반영. 변화량이 클수록 빠르게.
    100 미만: 1씩 (약 DRAIN_TIME초), 100 이상: 여러 칸씩 BIG_DRAIN_FRAMES번에 (화면을 덜 그려서 더 빠름)"""
    big = max(abs(s.my_delta), abs(s.opp_delta))
    if big == 0:
        return
    frames = big if big < BIG_DRAIN else BIG_DRAIN_FRAMES
    chunk = {who: max(1, -(-abs(s[f"{who}_delta"]) // frames)) for who in ("my", "opp")}
    interval = DRAIN_TIME * speed / frames     # speed 0.25: 4배 빠르게 (스킬의 무게·피의 희생)
    while s.my_delta or s.opp_delta:
        for who in ("my", "opp"):
            d = s[f"{who}_delta"]
            if d:
                step = min(abs(d), chunk[who]) * (1 if d > 0 else -1)
                s[f"{who}_hp"] += step
                s[f"{who}_delta"] -= step
                if s[f"{who}_hp"] <= 0:           # HP가 0이 된 순간 바로 사망 모션
                    start_death("me" if who == "my" else "op")
        draw_hp()
        time.sleep(interval)


def start_death(who):
    """사망 모션 시작 (이미 재생 중이면 다시 시작하지 않음)"""
    d = s.get("death")
    if d and d[0] == who and time.time() - d[1] < DEATH_TIME:
        return
    s.death = (who, time.time())
    draw_scene()


def run_queue(head, default):
    """쌓아 둔 로그·체력 변화를 순서대로 처리 (버튼을 눌러 화면이 다시 그려져도 이어서 진행)"""
    animate()                                 # 끊겼던 변화가 있으면 마저 반영
    while s.queue:
        st_ = s.queue.pop(0)
        if "do" in st_:
            s.head_msg = None
            if st_["do"] == "end":
                end_round()
            elif st_["do"] == "clear":
                start_death("op")                 # 사망 모션: 상대 위에 해골 (이미 시작했으면 그대로)
                clear_level()
            elif (rv := bool(rcount("gheart") and s.my_max > 0 and not s.get("revived_now")
                             and random.random() < GHEART_P)) and ccount("reviveblock"):   # 저주 '부활 차단': 부활 실패
                s.curses["reviveblock"] -= 1      # 한 번 막으면 사라짐
                if not s.curses["reviveblock"]:
                    del s.curses["reviveblock"]
                head.subheader("🚫 부활 차단! 부활하지 못했어요")
                time.sleep(1.2)
                start_death("me")
                s.over_reason = "lose"
                s.phase = "lose"
            elif rv:                              # 도박꾼의 심장: 50% 확률로 절반 체력으로 부활
                s.queue = [x for x in s.queue if "do" not in x or x["do"] != "lose"]
                s.my_delta = 0
                s.my_hp = max(1, s.my_max // 2)
                s.death = None                    # 해골 모션 취소
                s.revived_now = True
                draw_hp()
                draw_scene("heal")
                head.subheader("💗 도박꾼의 심장! 절반의 체력으로 부활했어요")
                s.head_msg = "💗 도박꾼의 심장! 절반의 체력으로 부활했어요"
                time.sleep(1.2)
                s.revived_now = False
                if s.phase == "throw" and s.throw_pending:   # 던지는 도중 쓰러졌으면 그 턴은 끝
                    end_round()
                    st.rerun()
                continue
            else:
                start_death("me")                 # 사망 모션: 내 위에 해골
                s.over_reason = "lose"
                s.phase = "lose"
            st.rerun()
        s.my_delta += st_["my"]
        s.opp_delta += st_["opp"]
        s.my_shield = max(0, s.get("my_shield", 0) + st_.get("my_sh", 0))    # 보호막이 막은 만큼 줄어듦
        s.opp_shield = max(0, s.get("opp_shield", 0) + st_.get("opp_sh", 0))
        if st_.get("mx"):                         # 저주 '충격': 최대 체력이 줄어듦
            s.my_max = max(0, s.my_max + st_["mx"])
        s.head_msg = st_["msg"]
        head.subheader(st_["msg"])
        fx = st_.get("fx")
        if fx:
            draw_scene(fx, st_.get("ball"))   # 눈덩이가 날아가는 동안 기다렸다가 HP 반영
            time.sleep({"me": 0.5, "me2": 0.75, "miss": 0.6, "opp": 0.5, "dodge": 0.5,
                        "reflect": 1.0}.get(fx, 0.25) * st_.get("speed", 1.0))
        else:
            time.sleep(0.25 * st_.get("speed", 1.0))
        animate(st_.get("speed", 1.0))
        if s.my_hp > s.my_max:                    # 최대 체력이 줄어 넘친 체력은 잘라냄
            s.my_hp = s.my_max
            draw_hp()
        time.sleep(st_["pause"] * st_.get("speed", 1.0))
    if s.head_msg:
        s.head_msg = None
        head.subheader(default)


def compute_throw():
    """던지기 화면의 피해 계산 (화면 표시와 실제 던지기에 같이 사용)"""
    c = {}
    act = {s.abilities[i] for i in s.active}
    c["act"] = act
    pebble = eff("pebble")                                     # 상시
    rock = eff("rock") if "rock" in act else 0                 # 첫 번째 눈덩이에만
    padding = eff("padding") if "padding" in act else 0
    reflect = "reflect" in act
    swap_bonus = eff("swap") if s.swap_from is not None else 0   # 교체된 눈덩이 추가 피해
    c["padding"], c["reflect"] = padding, reflect
    # 분열 짱돌: 짱돌을 쓰면 그 뒤 눈덩이 2개에 짱돌 20% (이번에 짱돌을 쓰면 새로 2개)
    if rcount("rocksplit") and rock:
        split_n, split_v = ROCKSPLIT_N, int(rock * ROCKSPLIT_RATE + 0.5)
    else:
        split_n, split_v = s.get("split_left", 0), s.get("split_val", 0)
    split_used = 0

    # 내 눈덩이: 추가/감소량은 합쳐서 하나로 표시 (예: 9+6)
    my_text, my_final, my_base = {}, [], []
    first = True
    for i in s.my_idxs:
        b = s.balls[i]
        base = b["v"]
        # 양손잡이 강화: 사용한 턴에는 눈덩이의 기본 피해 자체가 늘어남 (예: 9 → 11, + 로 따로 표시하지 않음)
        if s.ambi_used and eff("ambi"):
            base = int(base * (100 + eff("ambi")) / 100 + 0.5)
        if rcount("radaramp") and i in s.get("radar_found", []):   # 증폭 레이더
            base = int(base * (100 + RADARAMP_RATE) / 100 + 0.5)
        # 눈보라 → 그 위에 자갈돌·짱돌·교체 추가 피해 (표시는 합쳐서 하나: 1+11)
        plus = storm_val(base) - base + pebble + (rock if first else 0) + swap_bonus
        if not (rock and first) and split_used < split_n and split_v:   # 분열 짱돌
            plus += split_v
            split_used += 1
        if s.get("sac_n"):                    # 피의 희생: 쓴 횟수만큼 피해 증가
            plus = int((base + plus) * (100 + eff("sacrifice") * s.sac_n) / 100 + 0.5) - base
        if "roll" in act and rcount("rollatk"):   # 공격 구르기: 구르기 사용시 피해 +20%
            plus = int((base + plus) * (100 + ROLLATK_RATE) / 100 + 0.5) - base
        first = False
        my_base.append(base)
        my_final.append(base + plus)
        my_text[i] = f"{base}+{plus}" if plus else f"{base}"
    c["split"] = (split_n - split_used, split_v)  # 던진 뒤 남는 분열 짱돌
    # 추가피해 (배율·치명타·빙결의 영향을 받지 않고 마지막에 더해짐): 강타 짱돌·거대 짱돌
    bonus = 0
    if s.ambi_used and rcount("ambismash") and my_final:   # 강타 양손잡이: 던진 눈덩이마다
        bonus += int(opp_max_hp(s.level) * SMASH_MAX_RATE) * len(my_final)
    if rock and my_final:
        if rcount("rocksmash"):
            bonus += int((opp_max_hp(s.level) - logical_hp("opp")) * ROCKSMASH_RATE)
        if rcount("rockgiant"):
            bonus += int(opp_max_hp(s.level) * ROCKGIANT_RATE)
    c["bonus"] = bonus
    if bonus and s.my_idxs:                   # 화면 표시: 추가피해는 첫 눈덩이에 +로 함께
        i0 = s.my_idxs[0]
        b0, f0 = my_base[0], my_final[0]
        my_text[i0] = f"{b0}+{f0 - b0 + bonus}"
    c["my_text"], c["my_final"], c["my_base"] = my_text, my_final, my_base
    c["total"] = sum(my_final)
    # 치명타 확률: 정밀 훈련(상시) + 집중 사격(이번 눈덩이)
    # 100%를 넘은 확률은 치명타 피해 배율로 전환 (예: 120% → 확률 100% + 피해 2.2배)
    raw = eff("precision") + (eff("focus") if "focus" in act else 0)
    raw = max(0, raw - TENSE_P * ccount("tense"))              # 저주 '긴장'
    c["tense"] = ccount("tense") > 0
    c["crit_p"] = min(raw, 100) / 100
    c["crit_mult"] = CRIT_MULT + max(raw - 100, 0) / 100
    # 빙결 강화: 상대가 받는 피해 배율 (치명타 배율과 곱해서 적용)
    c["freeze_mult"] = (100 + eff("freeze")) / 100 if "freeze" in act else 1

    ai_b = s.balls[s.ai_idx] if s.ai_idx is not None else None
    ai_attack = ai_b is not None
    ai_final, ai_text = 0, ""
    if ai_attack:
        av = ai_b["v"]
        if s.ambi_used and rcount("ambicurse") and s.ai_idx not in s.my_idxs:   # 저주 양손잡이
            av = int(av * (1 - AMBICURSE_RATE) + 0.5)
        sv = storm_val(av, opp=True)             # 눈보라 적용 (저주 '눈보라의 축복'이면 더 강함)
        sv0 = sv
        if ccount("revenge"):                     # 복수심: 적이 이번 라운드에 받은 피해의 10%만큼 (1개마다)
            sv += int(s.get("opp_taken", 0) * REVENGE_RATE * ccount("revenge") + 0.5)
        if ccount("enlighten") and storm_stage():  # 눈보라의 계몽: 눈보라 중 나의 눈덩이 피해만큼 (1개마다)
            sv += c["total"] * ccount("enlighten")
        if padding and rcount("padleather"):      # 패딩 가죽: 패딩 착용시 상대 피해 -50% (그다음 감소량)
            sv = int(sv * (1 - PADLEATHER_RATE) + 0.5)
        ai_final = max(0, sv - padding)
        c["pad_saved"] = sv0 - ai_final if padding else 0   # 패딩 착용으로 줄인 피해 (탄력 패딩)
        if padding:
            ai_text = str(ai_final)               # 패딩 착용 시 계산된 값으로 표시 (예: 9 → 5, 3 → 0)
        elif sv != ai_b["v"]:
            ai_text = f"{ai_b['v']}+{sv - ai_b['v']}"   # 눈보라: 3 → 3+5 → 3+13
        else:
            ai_text = str(ai_b["v"])
        # 반사 피해: 눈보라 + 반사 강화 + 원한의 거울(내 눈덩이 피해) → 증폭의 거울 +20%
        rn = storm_val(av) + eff("reflect") + (c["total"] if rcount("mirrorgrudge") else 0)
        if rcount("mirroramp"):
            rn = int(rn * (100 + MIRRORAMP_RATE) / 100 + 0.5)
        c["reflect_n"] = rn
        if reflect and rn != ai_b["v"]:           # 반사: 추가 피해를 + 형태로 표시
            ai_text = f"{ai_b['v']}+{rn - ai_b['v']}"
    c["ai_b"], c["ai_attack"], c["ai_final"], c["ai_text"] = ai_b, ai_attack, ai_final, ai_text

    agile_p = agile_dodge() / 100             # 민첩 훈련 (100%까지)
    roll_p = eff("roll") / 100 if "roll" in act else 0
    c["ai_giant"] = ai_attack and ai_b["t"] in ("giant", "giant_ice")   # 회피 불가
    if c["ai_giant"] and ai_b["t"] == "giant" and roll_p and rcount("rolltac"):
        c["ai_giant"] = False                 # 전술 구르기: 구르기로 거대 눈덩이도 회피 (거대 얼음덩이는 불가)
    # 거대 눈덩이는 회피 불가
    # 저주 '반응속도 저하': 회피 확률 -60%p (민첩 훈련이 100%를 넘은 만큼 메워짐)
    over = max(0, eff("agile") - 100) / 100
    dodge = 1 - (1 - agile_p) * (1 - roll_p) + over - SLOW_P * ccount("slow") / 100
    c["dodge_p"] = 0 if c["ai_giant"] else min(max(dodge, 0), 1)
    return c


def resolve_throw(skip_me=False):
    """던지기 결과를 계산해서 로그·체력 변화 순서를 만듦
    skip_me: 파밍으로 턴을 건너뛸 때 — 나는 던지지 않고 상대만 고른 눈덩이를 던짐"""
    c = compute_throw()
    if skip_me:
        c["my_final"], c["total"] = [], 0
    p = Plan()
    my_ts = [s.balls[i]["t"] for i in s.my_idxs]
    miss_p = 1 - (1 - MISS_P) ** ccount("miss")              # 저주 '실명' (각각 20%)
    evade_p = 1 - (1 - EVADE_P) ** ccount("evade")           # 저주 '회피' (각각 20%)
    first_p = 1 - (1 - FIRSTSTRIKE_P) ** ccount("firststrike")   # 저주 '선제 타격' (각각 20%)
    if c["padding"] and rcount("padding2"):      # 2겹 패딩: 패딩 감소량만큼 보호막
        s.my_shield = s.get("my_shield", 0) + c["padding"]
        p.sh["my"] += c["padding"]
        p.step(f"🥼 2겹 패딩! 나의 보호막 +{c['padding']:,}", pause=0.4)

    def my_part():
        """나의 눈덩이 (상대가 쓰러지면 True)"""
        if not c["my_final"]:
            return False
        if rcount("rocksplit"):               # 분열 짱돌: 던질 때 남은 개수 갱신
            s.split_left, s.split_val = c["split"]
        if random.random() < miss_p:
            p.step("나의 눈덩이! 저주! 빗나갔어요! 총 피해 0", pause=0.8, fx="miss", ball="|".join(my_ts[:2]))
            return False
        if random.random() < evade_p:
            p.step("💨 회피! 상대가 나의 눈덩이를 피했어요! 총 피해 0", pause=0.8, fx="miss",
                   ball="|".join(my_ts[:2]))
            return False
        total = c["total"]
        crit = random.random() < c["crit_p"]                 # 치명타: 2배 (+ 초과 확률만큼)
        fz = c["freeze_mult"] > 1                            # 빙결 강화: 받는 피해 증가
        # 배율은 곱해서 적용 (예: 치명타 2배 x 빙결 1.5배 = 3배), 소수점은 반올림
        m = round((c["crit_mult"] if crit else 1) * c["freeze_mult"], 2)
        if crit and "bloodlust" in c["act"]:                  # 살기의 축복: 치명타면 피해 더 증가
            m = round(m * (100 + eff("bloodlust")) / 100, 2)
        if m != 1:
            total = int(total * m + 0.5)
        total += c["bonus"]                                  # 추가피해: 배율 뒤에 그대로 더함
        total, cm, cursed = curse_hit(total)                 # 저주로 줄어드는 피해
        if cursed:
            parts = ["저주"] + (["치명타"] if crit else []) + (["빙결"] if fz else [])
            msg = "나의 눈덩이! " + hit_tail(parts, m * cm, total)
        elif crit or fz:
            label = "빙결 & 치명타!" if crit and fz else "빙결!" if fz else "치명타!"
            msg = f"나의 눈덩이! {label} {m:g}배 피해! 총 피해 {total}"
        else:
            # 보정(+/-)이 있거나 2개를 던졌으면 합계를 "총 피해"로 알려줌
            my_mod = len(c["my_final"]) > 1 or total != sum(c["my_base"])
            msg = f"내 눈덩이! {'총 피해' if my_mod else '피해'} {total}"
        if c["bonus"]:
            msg += f" (추가피해 {c['bonus']:,} 포함)"
        if len(my_ts) > 1:                                 # 양손잡이: 눈덩이 2개를 차례로 던짐
            p.step(msg, opp=-total, fx="me2", ball="|".join(my_ts[:2]))
        else:
            p.step(msg, opp=-total, fx="me", ball=my_ts[0])
        if p.dead("opp"):
            p.do("clear")
            return True
        return False

    def opp_part():
        """상대의 눈덩이 (누군가 쓰러지면 True)"""
        ai_b = c["ai_b"]
        if c["ai_attack"] and c["reflect"]:
            # 반사: 상대 눈덩이를 그대로 상대에게 (강화 시 추가 피해)
            n = c["reflect_n"]
            n2, cm, cursed = curse_hit(n)
            msg = (f"🪞 반사! " + hit_tail(["저주"], cm, n2) if cursed
                   else f"🪞 반사! 상대 {'총 피해' if n != ai_b['v'] else '피해'} {n}")
            p.step(msg, opp=-n2, fx="reflect", ball=ai_b["t"])
            if p.dead("opp"):
                p.do("clear")
                return True
        elif c["ai_attack"]:
            if random.random() < c["dodge_p"]:
                p.step("🌀 상대방의 눈덩이 회피!", pause=0.8, fx="dodge", ball=ai_b["t"])
                if "roll" in c["act"] and rcount("rollchain"):   # 연속 구르기: 쿨타임 -2
                    ri = s.abilities.index("roll")
                    if s.cd[ri]:
                        s.cd[ri] = max(0, s.cd[ri] - ROLLCHAIN_CD)
                        p.step(f"🔁 연속 구르기! 구르기 쿨타임 -{ROLLCHAIN_CD}", pause=0.4)
                if rcount("perfcloak"):                   # 퍼포먼스 망토: 회피하면 골드
                    g = with_greed(PERFCLOAK_GOLD * rcount("perfcloak"))
                    s.gold = s.get("gold", 0) + g
                    p.step(f"🎭 퍼포먼스 망토! +{g:,}골드", pause=0.4)
            else:
                n = c["ai_final"]
                p.step(f"상대의 눈덩이! {'총 피해' if n != ai_b['v'] else '피해'} {n}",
                       my=-n, pause=0.8 if n == 0 else 0.4, fx="opp", ball=ai_b["t"])
                if p.dead("my"):
                    p.do("lose")
                    return True
                g_n = int(n * GLASS_RATE) * rcount("glassshard")
                if g_n:                               # 유리 조각: 받은 피해의 10% 반사
                    n2, cm, cursed = curse_hit(g_n)
                    p.step(f"🔷 유리 조각! 상대 피해 {n2:,}", opp=-n2, pause=0.4, fx="reflect", ball=ai_b["t"])
                    if p.dead("opp"):
                        p.do("clear")
                        return True
                saved = c.get("pad_saved", 0)
                if saved and rcount("padbounce"):     # 탄력 패딩: 줄인 피해만큼 상대에게
                    n2, cm, cursed = curse_hit(saved)
                    p.step(f"🎈 탄력 패딩! 상대 피해 {n2:,}", opp=-n2, pause=0.4, fx="reflect", ball=ai_b["t"])
                    if p.dead("opp"):
                        p.do("clear")
                        return True
        return False

    if c["ai_attack"] and random.random() < first_p:       # 선제 타격: 상대가 먼저 던짐
        p.step("⚔️ 선제 타격! 상대가 먼저 던져요", pause=0.6)
        if opp_part() or my_part():
            return p.steps
    elif my_part() or opp_part():
        return p.steps
    p.do("end")
    return p.steps


draw_hp()
draw_scene()                              # 게임을 시작한 뒤에는 능력 선택·무한모드·패배 화면에서도 계속
st.divider()

# 능력 선택 결과(랜덤 훈련·벼락부자·정화): 다음 레벨 첫 화면에서 한 번만, 눈보라 알림과 같은 자리
if s.get("gain_msg"):
    st.success(s.gain_msg)
    s.gain_msg = None

# 눈보라: 레벨을 클리어하기 전까지 알림을 계속 띄워 둠 (장면 아래, "레벨 클리어!"와 같은 자리)
if s.phase in ("show", "pick", "throw") and storm_stage():
    _b = 1 + ccount("stormup")
    st.warning(f"눈보라! 눈덩이 피해 +{STORM_PLUS}"
               + (f" 그리고 {STORM_MULT}배!" if storm_stage() == 2 else "")
               + (f" (상대 눈덩이 +{STORM_PLUS * _b}" + (f" 그리고 {1 + (STORM_MULT - 1) * _b}배" if storm_stage() == 2 else "")
                  + ")" if _b > 1 else ""), icon="🌨️")

# 거대 눈덩이가 이번 판에서 처음 나온 턴에만: 피할 수 없다는 안내 (눈보라 알림과 같은 자리)
if s.phase in ("show", "pick", "throw") and any(b["t"] in ("giant", "giant_ice") for b in s.balls):
    if s.get("giant_tip") is None:
        s.giant_tip = (s.level, s.turn)
    if s.giant_tip == (s.level, s.turn):
        st.warning("거대 눈덩이 등장! 거대 눈덩이는 피할 수 없어요", icon="⚠️")

# ---------------------------------------------------------------- 레벨 클리어: 능력 선택
if s.phase == "victory":
    st.success(f"🏆 클리어! 레벨 {FINAL_LEVEL}까지 모두 이겼어요!" + gold_note())
    st.subheader("무한모드에 도전할까요?")
    st.write(f"지금 가진 능력을 그대로 가지고 레벨 {FINAL_LEVEL + 1}부터 계속 싸워요. "
             "상대 HP는 레벨이 오를수록 점점 더 많이 늘어나요.")
    c1, c2 = st.columns(2)
    if c1.button("♾️ 무한모드 도전", key="bigbtn_endless", use_container_width=True):
        s.endless = True
        s.offer = pick_offer(3)           # 무한모드 전용 능력(탐욕)도 나올 수 있게 다시 뽑음
        s.phase = "clear"                 # 평소처럼 능력을 하나 고른 뒤 레벨 11 시작
        st.rerun()
    if c2.button("🏳️ 포기하기", key="bigbtn_restart", use_container_width=True):
        s.queue, s.my_delta, s.opp_delta, s.head_msg = [], 0, 0, None
        s.over_reason = "quit"
        s.quit_cleared = FINAL_LEVEL      # 마지막 레벨까지 모두 깬 상태에서 포기
        s.phase = "lose"                  # 기록 등록 화면으로
        st.rerun()
    st.stop()

if s.phase == "curse":
    st.success(f"🎉 레벨 {s.level} 클리어!" + gold_note())
    st.subheader("저주를 하나 고르세요 (3가지 중 1)")
    cols = st.columns(3)
    for slot, (c, k) in enumerate(zip(cols, s.curse_offer)):
        c.markdown(curse_card(k), unsafe_allow_html=True)
        if c.button("선택", key=f"cu_{k}" if s.curse_offer.count(k) == 1 else f"cu_{k}_{slot}",
                    use_container_width=True):
            s.curse_msg = "  \n".join(take_curse(k)) or None
            s.curse_offer = []
            s.phase = "shop" if s.get("shop_pending") else "clear"   # 이어서 상점 → 능력 선택
            st.rerun()
    st.write("")
    st.markdown(f"**💰 보유 골드: {s.gold:,}골드**")
    if s.get("shop_msg"):
        st.warning(s.shop_msg)
    cr, cs = curse_reroll_cost(), curse_skip_cost()
    if st.button(f"🔄 저주 리롤 ({cr:,}골드)", key="bigbtn_curse_reroll", use_container_width=True,
                 disabled=s.gold < cr):
        spend_gold(cr)
        s.creroll_n = s.get("creroll_n", 0) + 1   # 다음 저주 리롤은 50% 더 비쌈
        s.curse_offer = make_curse_offer()        # 저주 선택지 3개를 새로
        st.rerun()
    if st.button(f"⏭️ 저주 스킵 ({cs:,}골드)", key="bigbtn_curse_skip", use_container_width=True,
                 disabled=s.gold < cs):
        spend_gold(cs)
        s.cskip_n = s.get("cskip_n", 0) + 1       # 다음 저주 스킵은 100% 더 비쌈 (2배)
        s.curse_offer = []
        s.phase = "shop" if s.get("shop_pending") else "clear"       # 저주 없이 상점 → 능력 선택으로
        st.rerun()
    if s.endless:
        if st.button("🏳️ 포기하기", key="bigbtn_curse_quit", use_container_width=True):
            s.queue, s.my_delta, s.opp_delta, s.head_msg = [], 0, 0, None
            s.over_reason = "quit"
            s.quit_cleared = s.level              # 방금 깬 레벨까지 클리어
            s.confirm_quit = False
            s.phase = "lose"
            st.rerun()
    st.stop()

if s.phase == "shop":
    st.success("🛒 상점이 찾아왔어요!")
    if s.get("slam_msg"):
        st.error(s.slam_msg)
    if s.get("shop_msg"):
        st.warning(s.shop_msg)
    st.subheader("유물을 구매하세요")
    cols = st.columns(3)
    for slot, (c, k) in enumerate(zip(cols, s.shop_offer)):
        price = relic_price(k)
        bought = slot in s.shop_bought
        c.markdown(relic_card(k, f"{price:,}골드" if not bought else "구매 완료"), unsafe_allow_html=True)
        if c.button("구매 완료" if bought else f"{price:,}골드 구매", key=f"buy_{slot}_{k}",
                    use_container_width=True, disabled=bought or s.gold < price):
            spend_gold(price)
            buy_relic(k)
            s.shop_bought.append(slot)            # 한 진열에서 한 상품은 한 번만
            r = RELICS[k]
            s.gain_msg = f"🛒 {r['icon']} {r['name']} 구매!"
            st.rerun()
    st.write("")
    st.markdown(f"**💰 보유 골드: {s.gold:,}골드**")
    rc = shop_reroll_cost()
    if st.button(f"🔄 상점 리롤 ({rc:,}골드)", key="bigbtn_shop_reroll", use_container_width=True,
                 disabled=s.gold < rc):
        spend_gold(rc)
        s.shop_reroll_n = s.get("shop_reroll_n", 0) + 1   # 다음 상점 리롤은 50% 더 비쌈 (초기화 안 됨)
        s.shop_offer = pick_relics(3)
        s.shop_bought = []
        st.rerun()
    if st.button("🚪 떠나기", key="bigbtn_shop_leave", use_container_width=True):
        s.shop_pending = False
        s.shop_msg = None
        s.phase = "clear"                         # 능력 선택으로
        st.rerun()
    if s.endless:
        if st.button("🏳️ 포기하기", key="bigbtn_shop_quit", use_container_width=True):
            s.queue, s.my_delta, s.opp_delta, s.head_msg = [], 0, 0, None
            s.over_reason = "quit"
            s.quit_cleared = s.level              # 방금 깬 레벨까지 클리어
            s.confirm_quit = False
            s.phase = "lose"
            st.rerun()
    st.stop()

if s.phase == "purify":
    st.subheader("🕊️ 정화: 없앨 저주를 하나 고르세요")
    owned = list(s.curses.items())
    for row in range(0, len(owned), 3):
        cols = st.columns(3)
        for c, (k, n) in zip(cols, owned[row:row + 3]):
            cu = CURSES[k]
            c.markdown(_card("curse", cu["icon"], cu["name"] + (f" x{n}" if n > 1 else ""), "저주", curse_desc(k, n)),
                       unsafe_allow_html=True)
            if c.button("제거", key=f"pu_{k}", use_container_width=True):
                extra = remove_curse(k)
                s.gain_msg = f"🕊️ 정화! {cu['icon']} {cu['name']} 저주를 없앴어요{extra}"
                start_level(s.level + 1)
                st.rerun()
    if not owned:                              # 혹시 저주가 없으면 그냥 다음 레벨
        start_level(s.level + 1)
        st.rerun()
    st.stop()

if s.phase == "clear":
    if s.new_record:
        if not s.get("balloons_done"):        # 풍선은 한 판에 한 번만
            st.balloons()
            s.balloons_done = True
        st.success(f"🏆 최고기록 갱신! 무한모드 레벨 {s.level} 클리어!" + gold_note())
        s.new_record = False                  # 한 번만 축하
    else:
        st.success(f"🎉 레벨 {s.level} 클리어!" + gold_note())
    if s.get("curse_msg"):
        st.warning(s.curse_msg)
    st.subheader("능력을 하나 고르세요 (3가지 중 1)")
    cols = st.columns(3)
    for c, k in zip(cols, s.offer):
        c.markdown(offer_card(k), unsafe_allow_html=True)
        if c.button("선택", key=f"ab_{k}", use_container_width=True):
            if k == RANDOM_KEY:
                # 랜덤 훈련: 하나씩 뽑아서 얻음 (얻을 때마다 종류별 제한·강화 상태를 다시 반영)
                got = []
                for _ in range(random_count()):       # 도박꾼의 사기 주사위: 1개마다 +1
                    pick = pick_offer(1, allow_random=False, owned_use_only=True)
                    if pick:
                        got.append(gain(pick[0]))     # 골드 강화를 해도 2배가 되지 않음
                s.gain_msg = "🎲 랜덤 훈련! 얻은 능력: " + ", ".join(got) if got else None
                if rcount("gpouch"):                  # 도박꾼의 주머니: 골드
                    g = with_greed(GPOUCH_GOLD * rcount("gpouch"))
                    s.gold += g
                    s.gain_msg = (s.gain_msg or "🎲 랜덤 훈련!") + f" · 👝 도박꾼의 주머니 +{g:,}골드"
            elif k == RICH_KEY:
                g = rich_gold(s.level)
                s.gold += g
                s.gain_msg = f"💰 벼락부자! +{g:,}골드"
            elif k == PURIFY_KEY and ccount("jam"):   # 저주 '정화 방해': 없어질 저주가 무작위
                ck = random.choice(list(s.curses))
                cu = CURSES[ck]
                extra = remove_curse(ck)
                s.gain_msg = f"🕊️ 정화! 🌀 정화 방해로 무작위 저주가 사라졌어요: {cu['icon']} {cu['name']}{extra}"
            elif k == PURIFY_KEY:
                s.offer_boost = False
                s.phase = "purify"            # 없앨 저주를 고르는 화면으로
                st.rerun()
            elif s.offer_boost:
                gain_boosted(k)               # 골드 강화: 증가 효과 2배
            else:
                gain(k)                       # 이미 가진 능력이면 강화
            if k == "greed" and rcount("greedpouch"):  # 탐욕의 주머니: 탐욕을 고르면 골드
                g = with_greed(GREEDPOUCH_GOLD * rcount("greedpouch"))
                s.gold += g
                s.gain_msg = f"💰 탐욕의 주머니! +{g:,}골드"
            s.offer_boost = False
            start_level(s.level + 1)
            st.rerun()
    if s.endless and not is_classic():        # 무한모드(듀얼): 골드로 리롤·강화
        st.write("")
        st.markdown(f"**💰 보유 골드: {s.gold:,}골드**")
        if s.get("shop_msg"):
            st.warning(s.shop_msg)
        rc, bc = reroll_cost(), boost_cost()
        if st.button(f"🔄 리롤 ({rc:,}골드)", key="bigbtn_reroll", use_container_width=True,
                     disabled=s.gold < rc):
            spend_gold(rc)
            s.reroll_n += 1                   # 다음 리롤은 20% 더 비쌈
            s.offer = pick_offer(3)           # 선택지 3개를 새로 (강화했으면 새 선택지도 강화된 채로)
            st.rerun()
        if s.offer_boost:                     # 강화 취소: 낸 골드를 돌려받고 가격도 원래대로
            if st.button(f"↩️ 강화 취소 (+{s.get('boost_paid', 0):,}골드)", key="bigbtn_boost",
                         use_container_width=True):
                s.gold += s.get("boost_paid", 0)
                s.boost_n = max(0, s.boost_n - 1)
                if s.get("boost_blood"):      # 피의 돈으로 줄었던 최대 체력도 되돌림
                    s.my_max += s.boost_blood
                s.offer_boost, s.boost_paid, s.boost_blood, s.shop_msg = False, 0, 0, None
                st.rerun()
        else:
            can_boost = any(boostable(k) for k in s.offer)
            if st.button(f"✨ 강화 ({bc:,}골드)", key="bigbtn_boost",
                         use_container_width=True, disabled=s.gold < bc or not can_boost):
                s.boost_blood = spend_gold(bc)
                s.boost_paid = bc
                s.boost_n += 1                # 다음 강화는 50% 더 비쌈
                s.offer_boost = True
                st.rerun()
    if s.endless:                             # 무한모드: 여기서 끝낼 수 있음 (클래식도)
        if is_classic():
            st.write("")
        if st.button("🏳️ 포기하기", key="bigbtn_clear_quit", use_container_width=True):
            s.queue, s.my_delta, s.opp_delta, s.head_msg = [], 0, 0, None
            s.over_reason = "quit"
            s.quit_cleared = s.level          # 방금 깬 레벨까지 클리어
            s.confirm_quit = False
            s.phase = "lose"                  # 기록 등록 화면으로
            st.rerun()
    st.stop()

if s.phase == "lose":
    # 지금 레벨은 못 깼으니 그 전 레벨까지 클리어 (무한모드 질문에서 포기했으면 마지막 레벨)
    cleared = s.get("quit_cleared") or s.level - 1
    if s.get("over_reason") == "quit":
        st.warning(f"🏳️ 포기했어요. 레벨 {cleared}까지 클리어!")
    else:
        st.error("💀 최대 체력이 0이 되어 쓰러졌어요... 능력을 모두 잃었어요." if s.my_max <= 0
                 else "💀 눈덩이에 맞아 쓰러졌어요... 능력을 모두 잃었어요.")
    if record_best():
        st.info("🏆 최고기록 갱신에 도전해보세요!")

    step = s.get("rec_step", "ask")
    if step == "ask":
        # 무한모드 도전 화면처럼: 기록을 등록할지 물어봄
        st.subheader("기록을 등록하시겠습니까?")
        st.write(f"이번 기록: **레벨 {cleared} 클리어**" + (" · ♾️ 무한모드" if s.endless else ""))
        c1, c2 = st.columns(2)
        if c1.button("📝 기록 등록", key="bigbtn_rec_yes", use_container_width=True, type="primary"):
            s.rec_step = "name"
            st.rerun()
        if c2.button("등록 안 함", key="bigbtn_rec_no", use_container_width=True):
            s.rec_step = "skip"
            st.rerun()
        st.stop()

    if step == "name":
        st.subheader("닉네임을 입력하세요")
        with st.form("rec_form"):
            name = st.text_input(f"닉네임 (최대 {NAME_MAX}자)", max_chars=NAME_MAX,
                                 placeholder="리더보드에 보일 이름")
            ok = st.form_submit_button("등록", type="primary", use_container_width=True)
        if ok:
            name = clean_name(name)
            if not name:
                st.error("닉네임을 입력해 주세요.")
            else:
                try:
                    s.my_record = save_record(name, cleared, s.endless)
                    s.rec_step = "done"
                    st.rerun()
                except Exception as e:
                    st.error("기록을 저장하지 못했어요. " + board_error(e))
        if st.button("취소", key="rec_cancel"):
            s.rec_step = "ask"
            st.rerun()
        st.stop()

    # 등록했거나(done) 안 하기로 한 뒤(skip): 리더보드 + 다시 시작
    # 순서: 이번 게임 모드 리더보드 → 다시 시작 / 처음 화면 버튼 (다른 모드 리더보드는 안 보임)
    mode = game_mode()
    st.subheader(f"🏆 {mode} 리더보드")
    show_board(mode, mine=s.my_record if step == "done" else None)
    c1, c2 = st.columns(2)
    if c1.button("🔄 레벨 1부터 다시 시작", key="bigbtn_retry", use_container_width=True):
        reset_game()
        st.rerun()
    if c2.button("🏠 처음 화면으로", key="bigbtn_home", use_container_width=True):
        s.screen = "title"
        st.rerun()
    st.stop()

# ---------------------------------------------------------------- 1단계: 눈덩이 보여주기 (+ 섞기 전 능력)
if s.phase == "show":
    # 눈의 축복: 켜 두면 섞을 때 모든 눈덩이 수치가 (1 + 증가율) 배가 됨
    mult = bless_mult()
    bless_on = mult > 1

    def shown(b):
        return {**b, "v": b["v"] * mult}

    HEAD_DEFAULT = "이번 라운드의 눈덩이"
    head_ph = st.empty()
    head_ph.subheader(s.head_msg or HEAD_DEFAULT)

    if s.mode == "ignite":
        st.info("🔥 없앨 눈덩이를 하나 선택하세요.")
    elif s.mode == "merge":
        st.info(f"🔗 합칠 눈덩이를 두 개 고르세요. ({len(s.sel)}/2)")
    elif s.mode == "frost":
        st.info(f"💠 피해를 {eff('frost')}% 늘릴 눈덩이를 하나 선택하세요.")

    cols = st.columns(3)
    for i, b in enumerate(s.balls):
        with cols[i].container(key=f"ballcard_{i}"):
            cls = f"{b['t']} still" + (" sel" if i in s.sel else "")
            name = ("✨ " if bless_on else "") + ball_name(shown(b), i)
            st.markdown(card_html(i, ball_text(shown(b)), "show", name, cls),
                        unsafe_allow_html=True)
            if s.mode == "ignite":
                can = True
            elif s.mode == "merge":
                can = i not in s.sel
            elif s.mode == "frost":
                can = True
            else:
                can = False
            if st.button(" ", key=f"ballbtn_{i}", disabled=not can):
                if s.mode == "ignite":
                    s.balls.pop(i)
                    use_ability(s.mode_idx)
                    cancel_mode()
                    p = Plan()                        # 점화: 상대에게 즉시 피해
                    if not p.dead("my"):              # 스킬의 무게로 쓰러졌으면 생략
                        n0 = eff("ignite")
                        if rcount("ignitesear"):      # 작열의 불꽃: 상대가 잃은 체력의 10% 추가피해
                            n0 += int((opp_max_hp(s.level) - p.hp["opp"]) * IGNITESEAR_RATE)
                        n, cm, cursed = curse_hit(n0)
                        p.step("🔥 점화! " + hit_tail(["저주"], cm, n) if cursed
                               else f"🔥 점화! 상대 피해 {n}", opp=-n, pause=0.6, fx="zap")
                        if p.dead("opp"):
                            p.do("clear")
                        elif rcount("igniteburn"):    # 소각의 불꽃: 다음 2턴 같은 피해
                            add_dot("🔥", "소각의 불꽃", n)
                        s.queue += p.steps
                elif s.mode == "frost":
                    # 동결: 고른 눈덩이 피해 x (1 + 증가율), 소수점은 반올림
                    # 눈덩이·얼음덩이 → 얼음덩이, 거대 눈덩이·거대 얼음덩이 → 거대 얼음덩이
                    b = s.balls[i]
                    t = "giant_ice" if b["t"] in ("giant", "giant_ice") else "ice"
                    s.balls[i] = {**b, "v": int(b["v"] * (100 + eff("frost")) / 100 + 0.5), "t": t}
                    use_ability(s.mode_idx)
                    cancel_mode()
                else:
                    s.sel.append(i)
                    if len(s.sel) == 2:
                        a_, b_ = (s.balls[j] for j in s.sel)
                        kinds = (a_["t"], b_["t"])
                        # 두 눈덩이 피해의 합 x (1 + 증가율), 소수점은 반올림
                        total_v = (a_["v"] + b_["v"]) * (100 + eff("merge")) / 100
                        merged = {"v": int(total_v + 0.5),
                                  "t": "giant_ice" if "giant_ice" in kinds
                                  else "giant" if "giant" in kinds
                                  else "ice" if "ice" in kinds else "snow"}
                        if a_.get("dtrap") or b_.get("dtrap"):   # 덫 눈덩이를 합치면 덫도 따라감
                            merged["dtrap"] = True
                        if a_.get("fog") or b_.get("fog"):       # 안개도 따라감
                            merged["fog"] = True
                        first = min(s.sel)
                        rest = [x for j, x in enumerate(s.balls) if j not in s.sel]
                        rest.insert(first, merged)
                        s.balls = rest + [draw_ball()]    # 새 눈덩이 하나 뽑기
                        use_ability(s.mode_idx)
                        cancel_mode()
                st.rerun()

    st.button("🔀 섞기!", key="bigbtn_shuffle", use_container_width=True,
              disabled=s.mode is not None, on_click=on_shuffle)

    # 섞기 버튼 아래에 '섞기 전' 능력 카드 (적용중인 카드를 다시 누르면 취소)
    shuf = [i for i, k in enumerate(s.abilities) if ABILITIES[k]["kind"] == "shuffle"]
    if shuf:
        st.markdown("**능력**")
        snow_cnt = len(s.balls)
        blocked = {i for i in shuf
                   if (s.abilities[i] == "ignite" and len(s.balls) < 3)
                   or (s.abilities[i] == "merge" and snow_cnt < 2)}
        clicked = ability_use_cards(shuf, lock_others=s.mode is not None, blocked=blocked)
        if clicked is not None:
            if s.abilities[clicked] == "bless":
                toggle_post(clicked)                  # 켜기/끄기 (끄면 쿨타임 되돌림)
            elif clicked == s.mode_idx:
                cancel_mode()
            else:
                s.mode_idx = clicked
                s.sel = []
                s.mode = s.abilities[clicked]        # "ignite" / "merge" / "frost"
            st.rerun()


# ---------------------------------------------------------------- 2단계: 고르기
elif s.phase == "pick":
    n_balls = len(s.balls)
    HEAD_DEFAULT = "눈덩이를 하나 고르세요"
    head_ph = st.empty()
    head_ph.subheader(s.head_msg or HEAD_DEFAULT)
    st.markdown(
        "<style>.st-key-ballrow button {height: 150px; font-size: 1.4rem; "
        "font-weight: 700; border-radius: 14px;} "
        ".st-key-ballrow button p {font-size: 1.4rem; font-weight: 700; line-height: 1.5;}</style>",
        unsafe_allow_html=True,
    )

    if s.mode == "detect":
        st.info("🔍 데미지를 확인할 눈덩이를 하나 선택하세요.")
    elif s.mode == "double":
        st.info(f"🙌 던질 눈덩이를 두 개 고르세요. ({len(s.sel)}/2)")
    elif s.mode == "trap":
        st.info("🌵 가시 함정을 설치할 눈덩이를 하나 선택하세요.")
    if s.trap_idx is not None:
        st.caption(f"🌵 눈덩이 {s.trap_idx + 1}에 가시 함정이 설치돼 있어요. 이 눈덩이는 내가 고를 수 없어요.")
    if s.radar_msg:
        st.success(s.radar_msg)

    def go_throw():
        """던지기 화면 시작 때 바로 처리할 일(가시 함정)을 쌓아 둠"""
        # 눈을 고르자마자: 가시 함정 → 재생력 회복
        p = Plan()
        if p.dead("my"):                      # 스킬의 무게로 쓰러졌으면 생략
            s.phase = "throw"
            return
        if s.get("confused"):
            p.step("😵‍💫 정신 착란! 다른 눈덩이를 골랐어요", pause=0.8)
        if any(s.balls[i].get("dtrap") for i in s.my_idxs):   # 저주 '죽음의 덫'
            for i in s.my_idxs:
                s.balls[i].pop("dtrap", None)
            curse_hp_loss(p, "☠️", "죽음의 덫", DEATHTRAP_HP * ccount("deathtrap"), speed=HALF_LOG)
            if p.dead("my"):
                s.queue += p.steps
                s.phase = "throw"
                return
        if s.trap_idx is not None and s.ai_idx == s.trap_idx:
            n0 = eff("trap")
            if rcount("trapsmash"):                   # 강타 가시: 최대 체력의 10% 추가피해
                n0 += int(opp_max_hp(s.level) * SMASH_MAX_RATE)
            n, cm, cursed = curse_hit(n0)
            p.step("🌵 가시 함정 발동! " + hit_tail(["저주"], cm, n) if cursed
                   else f"🌵 가시 함정 발동! 상대 피해 {n}", opp=-n, pause=0.5, fx="zap")
            if rcount("trapbleed"):                   # 출혈 가시: 다음 2턴 같은 피해
                add_dot("🩸", "출혈 가시", n)
            if rcount("trapchain") and "trap" in s.abilities:   # 연쇄 가시: 쿨타임 -2
                ti = s.abilities.index("trap")
                if s.cd[ti]:
                    s.cd[ti] = max(0, s.cd[ti] - TRAPCHAIN_CD)
                    p.step(f"⛓️ 연쇄 가시! 가시 함정 쿨타임 -{TRAPCHAIN_CD}", pause=0.4)
            if p.dead("opp"):
                p.do("clear")
                s.queue += p.steps
                s.phase = "throw"
                return
        # 재생력 (체력이 가득이면 생략)
        regen = eff("regen") if p.hp["my"] < p.my_max else 0
        if regen:
            regen, cursed = curse_heal(regen, p.hp["my"])   # 저주 '부담감'
            p.step(f"🌱 재생력! {'저주! ' if cursed else ''}체력 {regen} 회복", my=regen, fx="heal")
        s.queue += p.steps
        s.phase = "throw"

    def label_of(i):
        label = f"❄️ 눈덩이 {i + 1}"
        if i in s.detected:
            # 감지 레이더로 조사한 눈덩이: 종류와 피해를 두 줄로
            b = s.balls[i]
            kind = {"ice": "얼음덩이", "giant": "거대 눈덩이",
                    "giant_ice": "거대 얼음덩이"}.get(b["t"], "눈덩이")
            label = f"❄️ {kind}  \n피해 {b['v']}" + (" ☠️" if b.get("dtrap") else "")
        if i in s.sel:
            label += " ✅"
        if i == s.trap_idx:
            label += " 🌵"
        return label

    with st.container(key="ballrow"):
        cols = st.columns(3)
        for i in range(n_balls):
            if s.mode == "detect":
                off = i in s.detected
            elif s.mode == "trap":
                off = False
            else:                                 # 내 눈덩이 고르기: 함정 눈덩이는 못 고름
                off = i in s.sel or i == s.trap_idx
            if cols[i].button(label_of(i), key=f"pick{i}", use_container_width=True, disabled=off):
                if s.mode == "detect":
                    s.detected.append(i)
                    found = [i]
                    use_ability(s.mode_idx)
                    # 감지 레이더 강화: 확률적으로 다른 눈덩이 하나도 공개
                    others = [j for j in range(n_balls) if j not in s.detected]
                    if others and random.random() < eff("radar") / 100:
                        j = random.choice(others)
                        s.detected.append(j)
                        found.append(j)
                        s.radar_msg = f"🔍 감지 레이더 강화! 눈덩이 {j + 1}의 정보도 알아냈어요."
                    s.radar_found = s.get("radar_found", []) + found
                    extra = []
                    if rcount("radarswift"):              # 신속 레이더: 조사한 수만큼 쿨타임 감소
                        s.cd[s.mode_idx] = max(0, s.cd[s.mode_idx] - len(found))
                        extra.append(f"⚡ 신속 레이더! 쿨타임 -{len(found)}")
                    if rcount("radarclean"):              # 해체 레이더: 덫·안개 제거
                        bad = [j for j in found if s.balls[j].get("dtrap") or s.balls[j].get("fog")]
                        for j in bad:
                            s.balls[j].pop("dtrap", None)
                            s.balls[j].pop("fog", None)
                        if bad:
                            extra.append("🧹 해체 레이더! 눈덩이 " + ", ".join(str(j + 1) for j in bad)
                                         + "의 부정적 효과를 없앴어요")
                    if rcount("radaramp"):
                        extra.append("📡 증폭 레이더! 조사한 눈덩이 피해 +20%")
                    if extra:
                        s.radar_msg = "  \n".join(([s.radar_msg] if s.get("radar_msg") else []) + extra)
                    cancel_mode()
                elif s.mode == "trap":
                    s.trap_idx = i
                    use_ability(s.mode_idx)
                    cancel_mode()
                else:
                    if s.mode == "double":
                        s.sel.append(i)
                        frozen_now = any(s.abilities[j] == "freeze" for j in s.active)
                        if rcount("gloves") and frozen_now:   # 얼음 여왕의 장갑: 모든 눈덩이를 고름
                            s.sel = list(range(n_balls))
                        if len(s.sel) < 2:
                            st.rerun()
                        use_ability(s.mode_idx)
                        s.ambi_used = True            # 양손잡이 강화 피해 증가용
                        s.my_idxs = list(s.sel)
                    else:
                        s.my_idxs = [i]
                    # 저주 '정신 착란': 고른 눈덩이가 확률로 다른 눈덩이로 바뀜 (1개마다 20%씩 따로 판정)
                    conf_p = 1 - (1 - CONFUSE_P) ** ccount("confuse")
                    for n_, mi in enumerate(list(s.my_idxs)):
                        other = [j for j in range(n_balls)
                                 if j not in s.my_idxs and j != s.trap_idx]
                        if other and random.random() < conf_p:
                            s.my_idxs[n_] = random.choice(other)
                            s.confused = True
                    rest = [j for j in range(n_balls) if j not in s.my_idxs]
                    frozen = any(s.abilities[j] == "freeze" for j in s.active)
                    s.ai_idx = random.choice(rest) if rest and not frozen else None   # 빙결: 상대는 안 고름
                    # 저주 '환각': 50% 확률로 내 눈덩이와 상대 눈덩이의 피해 정보가 뒤바뀌어 보임
                    s.halluc_on = (ccount("halluc") > 0 and s.ai_idx is not None
                                   and random.random() < HALLUC_P)
                    cancel_mode()
                    go_throw()
                st.rerun()

    # 눈덩이 선택 아래에 능력 카드 (적용중인 카드를 다시 누르면 취소)
    pre = [i for i, k in enumerate(s.abilities) if ABILITIES[k]["kind"] == "pre"]
    if pre:
        st.markdown("**능력**")
        blocked = {i for i in pre
                   if (s.abilities[i] == "radar" and len(s.detected) == n_balls)
                   or (s.abilities[i] == "trap" and s.trap_idx is not None)
                   or (s.abilities[i] == "trap" and any(s.abilities[j] == "freeze" for j in s.active))
                   or (s.abilities[i] == "ambi" and n_balls < 3)}
        clicked = ability_use_cards(pre, lock_others=s.mode is not None, blocked=blocked)
        if clicked is not None:
            if s.abilities[clicked] == "freeze":
                toggle_post(clicked)                  # 빙결: 바로 켜기/끄기 (끄면 쿨타임 되돌림)
            elif clicked == s.mode_idx:               # 취소
                cancel_mode()
            else:
                k = s.abilities[clicked]
                s.mode_idx = clicked
                s.sel = []
                s.mode = {"radar": "detect", "ambi": "double", "trap": "trap"}[k]
            st.rerun()

# ---------------------------------------------------------------- 3단계: 능력 사용 + 던지기
elif s.phase == "throw":
    c = compute_throw()
    act, reflect = c["act"], c["reflect"]
    my_text, my_final = c["my_text"], c["my_final"]
    ai_text, ai_attack, ai_giant = c["ai_text"], c["ai_attack"], c["ai_giant"]

    # 제목 자리: 던지기 전에는 "준비 완료!", 던지는 동안에는 가장 최근 로그로 바뀜
    HEAD_DEFAULT = "준비 완료!"
    head_ph = st.empty()
    head_ph.subheader(s.head_msg or HEAD_DEFAULT)
    # 던지기를 누르기 전: 안개로 숨겨진 눈덩이는 ?, 환각이면 내 눈덩이·상대 눈덩이 정보가 뒤바뀌어 보임
    if not s.throw_pending:
        def hide(i, txt):
            return "?" if s.balls[i].get("fog") else txt
        if s.get("halluc_on") and s.my_idxs:
            mi = s.my_idxs[0]
            my_text = dict(my_text) if isinstance(my_text, dict) else list(my_text)
            my_text[mi], ai_text = ai_text, my_text[mi]
            my_text[mi], ai_text = hide(s.ai_idx, my_text[mi]), hide(mi, ai_text)
        else:
            my_text = dict(my_text) if isinstance(my_text, dict) else list(my_text)
            for mi in s.my_idxs:
                my_text[mi] = hide(mi, my_text[mi])
            if s.ai_idx is not None:
                ai_text = hide(s.ai_idx, ai_text)
    cols = st.columns(3)
    for i, b in enumerate(s.balls):
        if i in s.my_idxs:
            swapped = "내가 고른 눈덩이 · 🔄 교체" if s.swap_from is not None else None
            cols[i].markdown(card_html(i, my_text[i], "mine", swapped), unsafe_allow_html=True)
        elif i == s.ai_idx:
            tag = "상대가 고른 눈덩이"
            if i == s.trap_idx:
                tag += " · 🌵 함정!"
            if reflect:
                tag += " · 🪞 반사"
            cols[i].markdown(card_html(i, ai_text, "opp", tag), unsafe_allow_html=True)
        else:
            cols[i].markdown(card_html(i, ball_text(b) if not s.throw_pending else str(b["v"]), "rest"),
                             unsafe_allow_html=True)

    # 눈덩이와 능력 사이에 던지기 버튼
    # 한 번 누르면 바로 잠김 → 연출 중에 다시 눌러도 두 번 던지지 않음
    st.button("🎯 던지기!", key="bigbtn_throw", use_container_width=True,
              disabled=s.throw_pending, on_click=on_throw)

    # 던지기 버튼 아래에 능력 카드 (적용중인 카드를 다시 누르면 취소)
    post = [i for i, k in enumerate(s.abilities) if ABILITIES[k]["kind"] == "post"]
    if post:
        st.markdown("**능력**")
        # 교체: 내 눈덩이 1개 + 남은 눈덩이가 있을 때만
        r = rest_idx()
        can_swap = len(s.my_idxs) == 1 and r is not None
        # 상대가 던질 눈덩이가 없으면 패딩 착용·구르기·반사 불가
        blocked = {i for i in post
                   if (s.abilities[i] in ("padding", "roll") and not ai_attack)
                   or (s.abilities[i] == "roll" and ai_giant
                       and not (rcount("rolltac") and c["ai_b"]["t"] == "giant"))
                   or (s.abilities[i] == "rock" and not my_final)
                   or (s.abilities[i] == "reflect" and not ai_attack)
                   or (s.abilities[i] == "swap" and not can_swap)
                   or (s.abilities[i] == "fishbread" and logical_hp("my") >= s.my_max)
                   # 패딩 착용과 반사는 함께 쓸 수 없음
                   or (s.abilities[i] == "padding" and "reflect" in act)
                   or (s.abilities[i] == "reflect" and "padding" in act)
                   or (s.abilities[i] == "focus" and not my_final)}
        clicked = ability_use_cards(post, blocked=blocked, frozen=s.throw_pending)
        if clicked is not None:
            if s.abilities[clicked] == "farming":     # 파밍: 골드를 얻고 이번 턴은 던지지 않고 넘어감
                g = farm_gold()
                use_ability(clicked)
                s.gold = s.get("gold", 0) + g
                s.throw_pending = True                # 던지기 잠금
                if rcount("farmrest"):                # 농부의 쉼터: 최대 체력 +1 (회복은 아래에서)
                    s.my_max += FARMREST_MAX * rcount("farmrest")
                p = Plan()
                if not p.dead("my"):
                    p.step(f"🌾 파밍! +{g:,}골드 · 나는 이번 턴에 던지지 않아요", pause=1.0)
                    if rcount("farmrest"):
                        h, _ = curse_heal(FARMREST_HEAL * rcount("farmrest"), p.hp["my"])
                        p.step(f"🛖 농부의 쉼터! 최대 체력 +{FARMREST_MAX * rcount('farmrest')} · 체력 {h} 회복",
                               my=h, pause=0.6, fx="heal")
                    s.queue += p.steps
                    s.queue += resolve_throw(skip_me=True)   # 상대는 고른 눈덩이를 그대로 던짐
                else:
                    s.queue += p.steps
            elif s.abilities[clicked] == "sacrifice":   # 피의 희생: 체력을 내고 피해 증가 (몇 번이든)
                use_ability(clicked)
                s.sac_n = s.get("sac_n", 0) + 1
                p = Plan()
                if not p.dead("my"):
                    p.step(f"🫀 피의 희생! 체력 {SACRIFICE_HP} 잃음 · 이번 눈덩이 피해 +{s.sac_n * eff('sacrifice')}%",
                           my=-SACRIFICE_HP, pause=0.4, fx="hurt", speed=FAST_LOG)
                    if p.dead("my"):
                        p.do("lose")
                    s.queue += p.steps
            elif s.abilities[clicked] == "fishbread":   # 붕어빵: 바로 회복 (취소 없음)
                use_ability(clicked)
                p = Plan()
                if not p.dead("my"):                  # 스킬의 무게로 쓰러졌으면 회복 없음
                    n, cursed = curse_heal(eff("fishbread"), p.hp["my"])   # 저주 '부담감'
                    p.step(f"🐟 붕어빵! {'저주! ' if cursed else ''}체력 {n} 회복", my=n, fx="heal")
                    s.queue += p.steps
            else:
                toggle_post(clicked)
            st.rerun()


# ---------------------------------------------------------------- 체력 변화 처리
# 화면을 다 그린 뒤, 쌓아 둔 로그와 체력 변화량을 순서대로 HP에 반영
# (도중에 버튼을 눌러도 변화량이 저장돼 있어서 다음 화면에서 이어서 반영됨)
# 잔상 방지: Streamlit은 지난 화면에만 있던 요소(예: 이전 능력 카드)를 스크립트가 끝날 때까지
# 흐리게 남겨 둠. 연출(time.sleep) 동안 스크립트가 계속 실행되므로 그 사이에 잔상이 보임
# → 연출하는 동안만 지난 화면의 요소(data-stale)를 숨기고, 끝나면 숨김을 해제
# 깜빡임 방지: 연출 도중 다른 버튼을 누르면 이번 실행이 끊겨 숨김 해제가 안 될 수 있음.
#   그대로 두면 다음 실행 첫 순간에는 화면 전체가 '지난 화면'이라 통째로 사라짐(깜빡임).
#   그래서 숨김 규칙은 표시용 요소(.ghost-guard)가 '이번 실행에서 새로 그려진 상태'일 때만 적용되게 함.
#   새 실행이 시작되면 이 요소도 지난 화면이 되므로 규칙이 저절로 꺼짐.
stale_ph = st.empty()
if s.queue or s.my_delta or s.opp_delta:
    stale_ph.markdown(
        '<span class="ghost-guard"></span><style>'
        '[data-testid="stMain"]:has([data-stale="false"] .ghost-guard) [data-stale="true"]'
        ' { display: none !important; }</style>',
        unsafe_allow_html=True)
try:
    run_queue(head_ph, HEAD_DEFAULT)
finally:
    stale_ph.empty()

st.set_page_config(page_title="랜덤 눈싸움", page_icon="❄️")

s = st.session_state

BASE_MY_HP = 20          # 내 기본 최대 HP

# ---------------------------------------------------------------- 눈덩이 목록
# 눈덩이 하나 = {"v": 수치, "t": 종류}
#   t: "snow"(눈덩이) / "ice"(얼음덩이) / "giant"(거대 눈덩이, 회피 불가)
#      / "giant_ice"(거대 얼음덩이, 회피 불가): v = 피해
# 종류별 피해 목록과 레벨별 중요도 일정
#   일정: [(이 레벨부터, (각 피해의 중요도)), ...]  가장 최근에 시작된 칸을 사용
#   첫 칸보다 낮은 레벨에서는 등장하지 않음. 등장 확률 = 중요도 / 등장 가능한 것들의 중요도 합
BALL_GROUPS = {
    "snow": ([1, 3, 5, 9], [
        (1, (5, 13, 13, 9)),
        (40, (2, 3, 3, 2)),
        (50, (0, 0, 0, 0)),
    ]),
    "ice": ([13, 15, 17], [
        (6, (5, 3, 2)),
        (20, (10, 8, 7)),
        (60, (8, 6, 6)),
        (70, (7, 4, 4)),
        (80, (5, 3, 2)),
        (90, (3, 1, 1)),
        (100, (0, 0, 0)),
    ]),
    "giant": ([26, 30, 34], [     # 거대 눈덩이 = 얼음덩이 피해 x 2
        (15, (5, 3, 2)),
        (30, (10, 8, 7)),
    ]),
    "giant_ice": ([52, 60, 68], [  # 거대 얼음덩이 = 거대 눈덩이 피해 x 2
        (50, (5, 3, 2)),
    ]),
}
GIANT_MULT = 2              # 거대 눈덩이 피해 = 대응하는 얼음덩이 피해 x GIANT_MULT


def ice_bonus(level):
    """레벨 10 이후 얼음덩이 추가 피해 (누적).
    레벨이 1 오를 때마다 (그전 레벨 // 10)만큼 더해짐
    → 11~20레벨: +1씩, 21~30레벨: +2씩, 31~40레벨: +3씩 ..."""
    return sum((lv - 1) // 10 for lv in range(11, level + 1))


def draw_ball():
    """현재 레벨에서 등장 가능한 것 중 중요도에 비례해 하나 뽑음"""
    pool, weights = [], []
    for t, (values, schedule) in BALL_GROUPS.items():
        now = [w for lv, w in schedule if s.level >= lv]
        if not now:
            continue                          # 아직 등장 전
        for v, w in zip(values, now[-1]):
            if w > 0:
                pool.append((t, v))
                weights.append(w)
    t, v = random.choices(pool, weights=weights)[0]
    if t == "ice":
        v += ice_bonus(s.level)
    elif t == "giant":                       # 얼음덩이 피해가 오르면 같이 오름
        v += ice_bonus(s.level) * GIANT_MULT
    elif t == "giant_ice":                   # 거대 눈덩이의 2배
        v += ice_bonus(s.level) * GIANT_MULT * 2
    return {"v": v, "t": t}


# ---------------------------------------------------------------- 능력 목록
# kind: passive(상시) / shuffle(섞기 전) / pre(고르기 전) / post(던지기 전)
# eff(lv): 보유 단계(lv)별 효과 수치. lv 1 = 처음 얻음, lv 2 = 1번 강화 ...
# desc: 능력 설명 ({v} = 현재 효과 수치)
# up_name / up: 이미 가진 능력을 다시 얻을 때(강화) 보여줄 이름과 설명
#               ({a} = 지금 수치, {b} = 강화 후 수치, {ro} = 로/으로)
#               up이 없는 능력(상시 능력)은 같은 설명 그대로, 효과만 더해짐
STAMINA_HP = 20             # 체력 훈련: 얻을 때마다 최대 체력 증가량
SACRIFICE_HP = 2            # 피의 희생: 1번 쓸 때마다 잃는 체력
FAST_LOG = 0.25             # 스킬의 무게·피의 희생 로그 간격 (보통의 1/4)
HALF_LOG = 0.5              # 시작 비용·저주의 여한·대기 오염 로그 간격 (보통의 1/2)


def farm_gold(lv=None):
    """파밍으로 얻는 골드: 0.5n^2 + 10n + 100 (n = 지금 레벨) x 파밍 강화 · 탐욕 · 빈곤"""
    n = s.get("level", 1)
    g = (0.5 * n * n + 10 * n + 100) * (100 + eff("farming", lv)) / 100
    g *= 1 + rcount("goldpick")           # 황금 곡괭이: 1개마다 +100%
    return with_greed(g)

ABILITIES = {
    "padding": dict(
        name="패딩 착용", icon="🧥", kind="post", cd=2,
        eff=lambda lv: 5 * lv,                        # 5 → 10 → 15 ...
        desc="사용시 다음 눈덩이로부터\n받는 피해가 {v} 감소합니다",
        up_name="패딩 강화",
        up="패딩 착용의 받는 피해 감소량이 {a}→{b}{ro} 증가합니다"),
    "pebble": dict(
        name="자갈돌 첨가", icon="🪨", kind="passive", cd=0,
        eff=lambda lv: 1 * lv * (1 + rcount("sand")),   # 모래 1개마다 증가량 +100%
        desc="나의 눈덩이의\n데미지가 {v} 증가합니다"),
    "rock": dict(
        name="짱돌 첨가", icon="🗿", kind="post", cd=4,
        eff=lambda lv: 5 * lv,
        desc="사용시 다음 나의 눈덩이의\n데미지가 {v} 증가합니다",
        up_name="짱돌 강화",
        up="짱돌 첨가의 피해 증가량이 {a}→{b}{ro} 증가합니다"),
    "agile": dict(
        name="민첩 훈련", icon="🤸", kind="passive", cd=0,
        eff=lambda lv: agile_gain() * lv,             # 20% → 40% → ... (민첩 망토면 더, 100% 위는 반응속도 저하를 메우는 몫)
        desc="상대방의 눈덩이를\n{v}% 확률로 피합니다"),
    "roll": dict(
        name="구르기", icon="🌀", kind="post", cd=4,
        eff=lambda lv: min(80 + 20 * (lv - 1), 100),  # 80% → 100%
        desc="사용시 다음 상대방의 눈덩이를 {v}% 확률로 피합니다",
        up_name="구르기 강화",
        up="구르기의 회피 확률이 {a}%→{b}%로 증가합니다"),
    "radar": dict(
        name="감지 레이더", icon="🔍", kind="pre", cd=4,
        eff=lambda lv: min(50 * (lv - 1), 100),      # 다른 눈덩이도 알려줄 확률(%): 0 → 50 → 100
        desc="사용시 선택한 눈덩이 1개의\n데미지 정보를 알려줍니다",
        up_name="감지 레이더 강화",
        up="감지 레이더의 추가 정보 확률이 {a}%→{b}%로 증가합니다"),
    "ambi": dict(
        name="양손잡이", icon="🙌", kind="pre", cd=7,
        eff=lambda lv: 40 * (lv - 1),                 # 사용한 턴 내 눈덩이 피해 증가율(%): 0 → 40 → 80
        desc="사용시 눈덩이를\n2개 골라 던집니다",
        up_name="양손잡이 강화",
        up="양손잡이의 피해 증가량이\n+{a}%→+{b}%로 증가합니다"),
    "trap": dict(
        name="가시 함정", icon="🌵", kind="pre", cd=3,
        eff=lambda lv: 8 * lv,                        # 8 → 16 → 24 ...
        desc="사용시 눈덩이를 고르고\n그 눈덩이를 상대가 고르면\n상대가 {v} 피해를 입습니다",
        up_name="가시 함정 강화",
        up="가시 함정의 피해량이\n{a}→{b}{ro} 증가합니다"),
    "stamina": dict(
        name="체력 훈련", icon="💪", kind="passive", cd=0,
        eff=lambda lv: stamina_gain() * lv,           # 1단계마다 최대 체력 +20 (덤벨이 있으면 더)
        desc="나의 최대 체력이\n{v} 증가합니다"),
    "regen": dict(
        name="재생력", icon="🌱", kind="passive", cd=0,
        eff=lambda lv: 1 * lv * (1 + rcount("sprout")),   # 자연의 새싹 1개마다 회복량 +100%
        desc="눈을 고른 후\n체력을 {v} 회복합니다"),
    "ignite": dict(
        name="점화", icon="🔥", kind="shuffle", cd=2,
        eff=lambda lv: 3 * lv,                        # 3 → 6 → 9 ...
        desc="사용시 지정한\n눈덩이를 없애고\n상대방에게 피해를 {v} 줍니다",
        up_name="점화 강화",
        up="점화의 피해량이 {a}→{b}{ro} 증가합니다"),
    "reflect": dict(
        name="반사", icon="🪞", kind="post", cd=8,
        eff=lambda lv: 5 * (lv - 1),                  # 반사된 눈덩이 추가 피해 +5씩
        desc="사용시 적의 눈덩이를\n반사합니다",
        up_name="반사 강화",
        up="반사된 눈덩이의 추가 피해량이 +{a}→+{b}{ro} 증가합니다"),
    "swap": dict(
        name="교체", icon="🔄", kind="post", cd=4,
        eff=lambda lv: 3 * (lv - 1),                  # 교체된 눈덩이 추가 피해 +3씩
        desc="사용시 나의 눈덩이를\n아무도 고르지 않은\n눈덩이로 바꿉니다",
        up_name="교체 강화",
        up="교체된 눈덩이의 추가 피해량이 +{a}→+{b}{ro} 증가합니다"),
    "fishbread": dict(
        name="붕어빵", icon="🐟", kind="post", cd=5,
        eff=lambda lv: 8 * lv,                        # 8 → 16 → 24 ...
        desc="사용시 체력을 {v} 회복합니다",
        up_name="붕어빵 강화",
        up="붕어빵의 체력 회복량이 {a}→{b}{ro} 증가합니다"),
    "greed": dict(
        name="탐욕", icon="🤑", kind="passive", cd=0,
        eff=lambda lv: 20 * lv,                       # 골드 획득량 증가율(%): 20 → 40 → ...
        desc="골드 획득량이\n{v}% 증가합니다"),
    "precision": dict(
        name="정밀 훈련", icon="🎯", kind="passive", cd=0,
        eff=lambda lv: int(20 * (1 + 0.5 * rcount("target")) + 0.5) * lv,   # 20 → 40 ... (과녁이면 더)
        desc="치명타 확률이 {v}% 증가합니다\n초과된 확률은 치명타\n피해 증가로 전환됩니다"),
    "focus": dict(
        name="집중 사격", icon="🔭", kind="post", cd=4,
        eff=lambda lv: min(60 + 40 * (lv - 1), 100),  # 이번 눈덩이 치명타 확률(%): 60 → 100
        desc="사용시 이번 눈덩이의\n치명타 확률이 {v}% 증가합니다",
        up_name="집중 사격 강화",
        up="집중 사격의 치명타 확률\n증가량이 {a}%→{b}%로 증가합니다"),
    "sacrifice": dict(
        name="피의 희생", icon="🫀", kind="post", cd=0,        # 쿨타임 0: 한 턴에 몇 번이든 사용
        eff=lambda lv: 50 * lv,                       # 1번 쓸 때마다 이번 눈덩이 피해 +50% (강화: +100%)
        desc="사용시 체력을 2 잃습니다\n이번 눈덩이의 피해량이 {v}% 늘어납니다",
        up_name="피의 희생 강화",
        up="피의 희생의\n피해량 증가량 {a}%→{b}%"),
    "bloodlust": dict(
        name="살기의 축복", icon="🗡️", kind="post", cd=4,
        eff=lambda lv: 100 * lv,                      # 치명타가 나면 피해 +100% (강화: +200%)
        desc="사용시 이번 눈덩이가\n치명타 발생시\n피해가 {v}% 증가합니다",
        up_name="살기의 축복 강화",
        up="살기의 축복의\n피해량 증가량 {a}%→{b}%"),
    "farming": dict(
        name="파밍", icon="🌾", kind="post", cd=2,
        eff=lambda lv: 50 * (lv - 1),                 # 골드 추가 획득률(%): 0 → 50 → 100 ...
        desc="사용시 턴을 스킵하고\n{v}만큼의 골드를 얻습니다\n매 라운드마다 이 골드량이 증가합니다",
        up_name="파밍 강화",
        up="파밍으로 얻는 골드량이\n50% 증가합니다"),
    "bless": dict(
        name="눈의 축복", icon="✨", kind="shuffle", cd=4,
        eff=lambda lv: 100 * lv,                      # 효과 증가율(%)
        desc="사용시 모든 눈덩이들의\n효과가 {v}% 증가합니다",
        up_name="눈의 축복 강화",
        up="눈의 축복의 강화 효과가\n{a}%→{b}%로 증가합니다"),
    "freeze": dict(
        name="빙결", icon="🧊", kind="pre", cd=5,
        eff=lambda lv: 50 * (lv - 1),                 # 이번 턴 상대가 받는 피해 증가율(%): 0 → 50 → 100
        desc="사용시 상대방이 이번 턴에\n눈덩이를 고르지 않습니다",
        up_name="빙결 강화",
        up="빙결의 피해 증가량이\n+{a}%→+{b}%로 증가합니다"),
    "frost": dict(
        name="동결", icon="💠", kind="shuffle", cd=4,
        eff=lambda lv: 150 * lv,                      # 선택한 눈덩이 피해 증가율(%): 150 → 300 → 450
        desc="사용시 선택한 눈덩이 하나의\n피해를 {v}% 증가시킵니다",
        up_name="동결 강화",
        up="동결의 피해 증가량이\n{a}%→{b}%로 증가합니다"),
    "merge": dict(
        name="눈덩이 결합", icon="🔗", kind="shuffle", cd=2,
        eff=lambda lv: 50 * (lv - 1),                 # 결합된 눈덩이 피해 증가율(%): 0 → 50 → 100 ...
        desc="사용시 두 눈덩이를\n하나의 눈덩이로 합치고\n새 눈덩이를 뽑습니다",
        up_name="눈덩이 결합 강화",
        up="결합된 눈덩이의\n피해 증가량이 +{a}%→+{b}%로\n증가합니다"),
}


# 강화하면 '추가 피해'가 붙는 능력: 설명에 쓰는 말
BONUS_LABEL = {"merge": "결합된 눈덩이의 피해",
               "reflect": "반사된 눈덩이의 피해량",
               "swap": "교체된 눈덩이의 피해량"}


def josa_ro(n):
    """숫자 뒤 조사: 끝자리가 0(영/십/백), 3(삼), 6(육)이면 '으로', 나머지는 '로'"""
    return "으로" if n % 10 in (0, 3, 6) else "로"


def lv_of(k):
    """보유 단계. 없으면 0 (저주 '브레인 스모그'로 이번 레벨 동안 낮아진 만큼 빼고, 1레벨까지)"""
    lv = s.ab_lv.get(k, 0)
    down = s.get("lv_down", {}).get(k, 0)
    if s.get("injured") and ABILITIES[k]["kind"] != "passive":   # 저주 '부상': 첫 턴 사용 능력 레벨 감소
        down += ccount("injury")
    return max(1, lv - down) if lv and down else lv


def eff(k, lv=None):
    lv = lv_of(k) if lv is None else lv
    return ABILITIES[k]["eff"](lv) if lv > 0 else 0


def cd_of(k):
    """쿨타임 (신속 곡괭이: 파밍 -1)"""
    cd = ABILITIES[k]["cd"]
    if k == "farming" and rcount("swiftpick"):
        cd = max(1, cd - 1)
    return cd


def desc_of(k, lv=None):
    """현재 보유 단계 기준 설명"""
    current = lv is None                  # 지금 내 능력 설명(사이드바·게임 카드)인지
    lv = max(lv_of(k) if lv is None else lv, 1)
    a = ABILITIES[k]
    if k == "radar":
        p = eff(k, lv)
        return a["desc"] + (f"\n({p}% 확률로 다른 하나의\n눈덩이 정보도 알려줍니다)" if p else "")
    if k == "freeze":
        p = eff(k, lv)
        return a["desc"] + (f"\n(상대가 받는 피해 +{p}%)" if p else "")
    if k in BONUS_LABEL:
        p = eff(k, lv)
        unit = "%" if k == "merge" else ""
        # 설명 끝의 추가 피해 표시는 짧게 (강화 카드 문구는 BONUS_LABEL 그대로)
        label = {"merge": "눈덩이의 피해", "reflect": "눈덩이의 피해량"}.get(k, BONUS_LABEL[k])
        return a["desc"] + (f"\n({label} +{p}{unit})" if p else "")
    if k == "ambi":
        p = eff(k, lv)
        return a["desc"] + (f"\n(눈덩이 피해 +{p}%)" if p else "")
    if k == "farming":                    # 지금 레벨에서 얻을 골드를 그대로 보여줌
        return a["desc"].format(v=f"{farm_gold(lv):,}")
    if k == "agile":                      # 보유 단계 설명은 반응속도 저하를 뺀 실제 확률 (0~100%)
        v = eff(k, lv)
        if current:
            v -= SLOW_P * ccount("slow")
        return a["desc"].format(v=min(max(v, 0), 100))
    return a["desc"].format(v=eff(k, lv))


def up_desc_of(k, lv=None, step=1):
    """이미 가진 능력을 다시 얻을 때(강화) 설명. lv: 지금 단계 (없으면 보유 단계)
    step: 몇 단계 오르는지 (골드 강화를 쓰면 2)"""
    lv = lv_of(k) if lv is None else lv
    a_, b_ = eff(k, lv), eff(k, lv + step)
    if k == "radar" and a_ == 0:
        return f"감지 레이더 사용시\n{b_}% 확률로 다른 하나의\n눈덩이 정보도 알려줍니다"
    if k == "ambi" and a_ == 0:
        return f"양손잡이 능력 사용 후\n눈덩이의 피해량 +{b_}% 증가"
    if k == "freeze" and a_ == 0:
        return f"빙결 사용시 상대방이\n받는 피해 +{b_}% 증가"
    if k in BONUS_LABEL and a_ == 0:
        return f"{BONUS_LABEL[k]} +{b_}{'%' if k == 'merge' else ''}"
    return ABILITIES[k]["up"].format(a=a_, b=b_, ro=josa_ro(b_))


def agile_dodge():
    """민첩 훈련으로 피하는 확률(%) (100%까지)"""
    return min(eff("agile"), 100)


def is_maxed(k):
    """더 강화해도 효과가 그대로면 최대 단계 (확률 100%, 쿨타임 1 등)"""
    lv = lv_of(k)
    if k == "agile":                      # 반응속도 저하로 깎인 만큼은 다시 채울 수 있음
        return lv > 0 and eff(k, lv) - SLOW_P * ccount("slow") >= 100
    return lv > 0 and eff(k, lv + 1) == eff(k, lv)


# 화면 표시용: 상시 능력은 [상시], 나머지(섞기 전·고르기 전·던지기 전)는 모두 [사용 능력]
KIND_LABEL = {"passive": "상시", "shuffle": "사용 능력", "pre": "사용 능력", "post": "사용 능력"}
USE_KIND_MAX = 3        # 사용 능력(섞기 전 / 고르기 전 / 던지기 전)은 종류별 최대 3가지까지 보유

# 능력 등장 중요도 (등장 확률 = 중요도 / 후보 전체 중요도 합)
# 등장 조건을 못 채운 능력(최대 강화, 종류별 3가지 초과, 등장 레벨 조건)은 0
WEIGHT_PASSIVE = 5      # 상시 능력 (가졌든 안 가졌든)
WEIGHT_USE = 2          # 아직 고르지 않은 사용 능력
WEIGHT_OWNED = 6        # 이미 고른 사용 능력 (강화)
# 등장 레벨 조건 (이 레벨을 클리어한 보상부터 등장, 그 전은 중요도 0)
KIND_FROM_LEVEL = {"pre": 4, "shuffle": 7}          # 고르기 전 / 섞기 전
ABILITY_FROM_LEVEL = {"swap": 8, "precision": 10, "focus": 10}   # 교체, 치명타 관련
ONLY_KIND_AT_LEVEL = {1: "passive", 2: "post"}      # 1레벨 보상은 상시만, 2레벨 보상은 던지기 전만
CRIT_MULT = 2                                       # 치명타 피해 배율
ENDLESS_ONLY = {"greed"}                            # 무한모드부터 등장하는 능력


def unlocked(k):
    """지금 레벨의 보상으로 나올 수 있는 능력인지"""
    kind = ABILITIES[k]["kind"]
    only = ONLY_KIND_AT_LEVEL.get(s.level)
    if only and kind != only:
        return False
    if s.level < KIND_FROM_LEVEL.get(kind, 0):
        return False
    if k in ENDLESS_ONLY and not s.get("endless"):     # 무한모드부터 등장
        return False
    return s.level >= ABILITY_FROM_LEVEL.get(k, 0)


def kind_tag(k):
    """[상시] 또는 [섞기 전/고르기 전/던지기 전 · 쿨타임]"""
    a = ABILITIES[k]
    label = KIND_LABEL[a["kind"]]
    if a["kind"] == "passive":
        return label
    return f"{label} · 쿨타임 X" if cd_of(k) < 0 else f"{label} · 쿨타임 {cd_of(k)}라운드"


FINAL_LEVEL = 5    # 이 레벨을 깨면 "클리어!" → 무한모드 도전 여부를 물어봄
OPP_HP = [8, 10, 14, 18, 24, 30, 36, 44, 52, 60]   # 레벨 1~10 상대 HP


def is_classic():
    """클래식 모드 게임인지 (저주·골드·상점·유물 없음, 골드가 생기기 전의 적 체력)"""
    return bool(s.get("classic"))


def classic_opp_hp(level):
    """클래식 모드 적 체력 (골드 시스템이 생기기 직전 버전)
    1~10은 표대로, 그 뒤는 레벨 n → n+1에서 n만큼 증가 / 20~29: x2 / 30부터 5레벨마다 2배"""
    if level <= len(OPP_HP):
        return OPP_HP[level - 1]
    hp = OPP_HP[-1] + sum(range(len(OPP_HP), level))
    if level >= 30:
        hp *= 4 * 2 ** ((level - 30) // 5)
    elif level >= 20:
        hp *= 2
    return hp


def opp_max_hp(level):
    if is_classic():
        return classic_opp_hp(level)
    # 레벨 1~10은 표대로, 그 뒤(무한모드)는 레벨 n → n+1에서 n만큼 증가
    # (10→11: +10, 11→12: +11, 12→13: +12 ...)
    return base_opp_hp(level) * (1 + 2 * ccount("bulk"))   # 저주 '거대화': 1개마다 +200%


HP_STEP_PLUS = 5         # 듀얼 모드 체력 증가량: 10라운드마다 n의 배수 +1, 더하는 값 +5 (2n+5 → 3n+10 → 4n+15 ...)


def base_opp_hp(level):
    if level <= len(OPP_HP):
        return OPP_HP[level - 1]
    # 11라운드부터 레벨 n → n+1 증가량 (듀얼 모드, 10라운드마다 한 단계씩 커짐)
    # 11~20: 2n+5 / 21~30: 3n+10 / 31~40: 4n+15 / ... → t = n // 10 일 때 (t+1)n + 5t
    hp = OPP_HP[-1] + sum((n // 10 + 1) * n + HP_STEP_PLUS * (n // 10) for n in range(len(OPP_HP), level))
    return int(hp * hp_mult(level) * tier_growth(level) + 0.5)


def tier_growth(level):
    """10~49 구간의 매 레벨 추가 증가 (복리): 10~19 +1% / 20~29 +2% / 30~39 +3% / 40~49 +4%
    (50부터는 hp_mult의 매 레벨 +5%가 이어받음)"""
    m = 1.0
    for start, rate in ((10, 0.01), (20, 0.02), (30, 0.03), (40, 0.04)):
        if level >= start:
            m *= (1 + rate) ** (min(level, start + 9) - start + 1)
    return m


def hp_mult(level):
    """적 체력 배율
    20~29: x2 / 30~49: 5레벨마다 2배 / 50~89: 4레벨마다 2배 / 90~99: 2레벨마다 2배 / 100~: 매 레벨 2배
    + 50~: 매 레벨 5%씩 더 / 70~89: 10%씩 더 / 90~99: 20%씩 더 / 100~: 30%씩 더 (모두 복리)"""
    if level < 20:
        return 1
    if level < 30:
        return 2
    if level < 50:
        return 4 * 2 ** ((level - 30) // 5)          # 30: x4 → 45~49: x32
    # 2배가 되는 횟수: 50부터 4레벨마다(54 ... 86) → 90부터 2레벨마다(90, 92 ... 98) → 100부터 매 레벨
    d = (min(level, 89) - 50) // 4                   # 50~89 (89까지 9번)
    if level >= 90:
        d += (min(level, 99) - 90) // 2 + 1          # 90~99 (99까지 5번 더)
    if level >= 100:
        d += level - 99                              # 100~ (매 레벨)
    m = 64 * 2 ** d
    if level >= 70:
        m *= 1.1 ** (min(level, 89) - 69)            # 70~89: 매 레벨 +10%
    if level >= 90:
        m *= 1.2 ** (min(level, 99) - 89)            # 90~99: 매 레벨 +20%
    if level >= 100:
        m *= 1.3 ** (level - 99)                     # 100~: 매 레벨 +30%
    m *= 1.05 ** (level - 49)                        # 50~: 매 레벨 +5% (위 증가와 따로 곱해짐)
    return m


# ---------------------------------------------------------------- 유물 / 상점 (레벨 10, 20, 30 ... 클리어마다 상점)
SHOP_EVERY = 10                 # 이 레벨의 배수를 클리어할 때마다 상점이 찾아옴
SHOP_REROLL_BASE, SHOP_REROLL_UP = 500, 1.5   # 상점 리롤: 500골드, 쓸 때마다 50%씩 비싸짐
RELIC_PRICE_UP = 2              # 같은 유물은 살 때마다 가격 2배 (+100%)
GRADES = {   # 등급: (중요도, 테두리 색)
    "일반": (32, "#9e9e9e"), "희귀": (16, "#43a047"), "영웅": (8, "#8e24aa"),
    "전설": (4, "#fbc02d"), "신화": (2, "#fb8c00"),
}
RELICS = {
    "dumbbell": {"name": "덤벨", "icon": "🏋️‍♂️", "grade": "일반", "price": 4000, "stack": True,
                 "desc": "체력 훈련의 최대 체력\n증가량이 50% 증가합니다"},
    "cloak":    {"name": "민첩 망토", "icon": "🧣", "grade": "일반", "price": 6000, "stack": True,
                 "desc": "민첩 훈련의 회피 확률\n증가량이 50% 증가합니다"},
    "sprout":   {"name": "자연의 새싹", "icon": "🌿", "grade": "일반", "price": 5000, "stack": True,
                 "desc": "재생력의 체력\n회복량이 100% 증가합니다"},
    "gloves":   {"name": "얼음 여왕의 장갑", "icon": "🧤", "grade": "신화", "price": 50000, "stack": False,
                 "desc": "적을 빙결시키고\n양손잡이를 사용하면\n모든 눈덩이를 선택합니다"},
    "gpouch":   {"name": "도박꾼의 주머니", "icon": "👝", "grade": "영웅", "price": 12000, "stack": True,
                 "desc": "랜덤 훈련을 선택시\n10000골드를 얻습니다"},
    "gheart":   {"name": "도박꾼의 심장", "icon": "💗", "grade": "신화", "price": 80000, "stack": False,
                 "desc": "사망시 50% 확률로\n절반의 체력으로 부활합니다"},
    "gdice":    {"name": "도박꾼의 사기 주사위", "icon": "🎰", "grade": "전설", "price": 20000, "stack": True,
                 "desc": "랜덤 훈련이\n1개 더 능력을 제공합니다"},
    "purifier": {"name": "정화자의 장갑", "icon": "🧼", "grade": "전설", "price": 30000, "stack": False,
                 "desc": "5라운드마다 무작위\n저주 하나를 정화합니다"},
    "greedpouch": {"name": "탐욕의 주머니", "icon": "💰", "grade": "희귀", "price": 5000, "stack": True,
                   "desc": "탐욕을 선택시 4000골드를 얻습니다"},
    "target":   {"name": "과녁", "icon": "🎯", "grade": "일반", "price": 6000, "stack": True,
                 "desc": "정밀 훈련의 치명타 확률\n증가량이 50% 증가합니다"},
    "magnifier": {"name": "돋보기", "icon": "🔎", "grade": "영웅", "price": 15000, "stack": True, "max": 2,
                  "desc": "눈덩이를 섞을시 50% 확률로\n눈덩이 하나의 데미지\n정보를 공개합니다"},
    "perfcloak": {"name": "퍼포먼스 망토", "icon": "🎭", "grade": "일반", "price": 2000, "stack": True,
                  "desc": "회피 성공시\n500골드를 얻습니다"},
    "goldpick": {"name": "황금 곡괭이", "icon": "⛏️", "grade": "희귀", "price": 10000, "stack": True,
                 "desc": "파밍의 골드 획득량이\n100% 증폭됩니다"},
    "swiftpick": {"name": "신속 곡괭이", "icon": "⚒️", "grade": "영웅", "price": 20000, "stack": False,
                  "desc": "파밍의 쿨타임이\n1 감소합니다"},
    "gtemper":  {"name": "도박꾼의 장갑", "icon": "🃏", "grade": "희귀", "price": 6000, "stack": True,
                 "desc": "랜덤 훈련의\n등장 확률을 증가시킵니다"},
    "sand":     {"name": "모래", "icon": "⏳", "grade": "일반", "price": 4000, "stack": True,
                 "desc": "자갈돌 첨가의 피해량\n증가량이 100% 증가합니다"},
    "farmrest": {"name": "농부의 쉼터", "icon": "🛖", "grade": "전설", "price": 60000, "stack": True,
                 "desc": "파밍시 체력을 5 회복하고\n최대체력을 1 얻습니다"},
    "giantsword": {"name": "거인학살자의 검", "icon": "🗡️", "grade": "신화", "price": 120000, "stack": False,
                   "desc": "라운드 시작시\n적과 나의 체력 차이의\n40%만큼 피해를 줍니다"},
    "padding2": {"name": "2겹 패딩", "icon": "🥼", "grade": "영웅", "price": 12000, "stack": False,
                 "desc": "패딩 착용의\n데미지 감소량만큼\n보호막을 얻습니다"},
    "padleather": {"name": "패딩 가죽", "icon": "🟫", "grade": "전설", "price": 25000, "stack": False,
                   "desc": "패딩 착용시\n상대방의 피해량 -50%"},
    "padbounce": {"name": "탄력 패딩", "icon": "🎈", "grade": "신화", "price": 60000, "stack": False,
                  "desc": "패딩 착용으로\n감소시킨 피해만큼\n상대방에게 피해를 줍니다"},
    "rocksplit": {"name": "분열 짱돌", "icon": "✂️", "grade": "영웅", "price": 12000, "stack": False,
                  "desc": "짱돌 첨가 사용 후\n다음 두 개의 눈덩이에도\n짱돌 첨가의 20% 효과가\n적용됩니다"},
    "rocksmash": {"name": "강타 짱돌", "icon": "💥", "grade": "전설", "price": 32000, "stack": False,
                  "desc": "짱돌 첨가된 눈덩이가\n상대방의 잃은 체력의\n10%만큼의 추가피해를 줍니다"},
    "rockgiant": {"name": "거대 짱돌", "icon": "⛰️", "grade": "신화", "price": 70000, "stack": False,
                  "desc": "짱돌 첨가된 눈덩이가\n상대방의 최대 체력의\n40%만큼의 추가피해를 줍니다"},
    "rollatk":  {"name": "공격 구르기", "icon": "🤾", "grade": "영웅", "price": 12000, "stack": False,
                 "desc": "구르기 사용시\n다음 나의 눈덩이의\n피해가 20% 증가합니다"},
    "rollchain": {"name": "연속 구르기", "icon": "🔁", "grade": "전설", "price": 30000, "stack": False,
                  "desc": "구르기로 회피 성공시\n구르기의 쿨타임이\n2 감소합니다"},
    "rolltac":  {"name": "전술 구르기", "icon": "🎖️", "grade": "신화", "price": 80000, "stack": False,
                 "desc": "구르기 사용시\n거대 눈덩이를\n회피할 수 있습니다\n(거대 얼음덩이는 회피 불가)"},
}
# 유물이 강화하는 능력: 그 능력을 가지고 있으면 상점에 나올 중요도 +50%
RELIC_AB = {"dumbbell": "stamina", "cloak": "agile", "sprout": "regen", "target": "precision",
            "goldpick": "farming", "swiftpick": "farming", "greedpouch": "greed", "sand": "pebble",
            "farmrest": "farming", "padding2": "padding", "padleather": "padding", "padbounce": "padding",
            "rocksplit": "rock", "rocksmash": "rock", "rockgiant": "rock",
            "rollatk": "roll", "rollchain": "roll", "rolltac": "roll"}
RELIC_AB_BONUS = 0.5            # 관련 능력이 있으면 중요도 +50%
FARMREST_HEAL, FARMREST_MAX = 5, 1   # 농부의 쉼터: 파밍시 회복 / 최대 체력 (1개마다)
GIANTSWORD_RATE = 0.4           # 거인학살자의 검: 라운드 시작시 체력 차이의 40%
PADLEATHER_RATE = 0.5           # 패딩 가죽: 패딩 착용시 상대 피해 -50%
ROCKSPLIT_RATE, ROCKSPLIT_N = 0.2, 2   # 분열 짱돌: 다음 눈덩이 2개에 짱돌 20%
ROCKSMASH_RATE = 0.1            # 강타 짱돌: 상대가 잃은 체력의 10% 추가피해
ROCKGIANT_RATE = 0.4            # 거대 짱돌: 상대 최대 체력의 40% 추가피해
ROLLATK_RATE = 20               # 공격 구르기: 구르기 사용시 내 눈덩이 피해 +20%
ROLLCHAIN_CD = 2                # 연속 구르기: 회피 성공시 구르기 쿨타임 -2
GPOUCH_GOLD = 10000             # 도박꾼의 주머니: 랜덤 훈련 고를 때 골드 (1개마다)
GHEART_P = 0.5                  # 도박꾼의 심장: 부활 확률
PURIFIER_EVERY = 5              # 정화자의 장갑: 5라운드(레벨)마다 저주 하나 정화
GREEDPOUCH_GOLD = 4000          # 탐욕의 주머니: 탐욕을 고를 때 골드 (1개마다)
MAGNIFIER_P = 0.5               # 돋보기: 섞을 때 1개마다 50% 확률로 눈덩이 하나 정보 공개
PERFCLOAK_GOLD = 500            # 퍼포먼스 망토: 회피 성공 시 골드 (1개마다)


def rcount(k):
    """가진 유물 수 (없으면 0, 클래식 모드는 유물 없음)"""
    return 0 if is_classic() else s.get("relics", {}).get(k, 0)


def relic_price(k):
    """유물 가격: 기본 가격 x 2^(이미 산 개수) x 바가지"""
    return int(RELICS[k]["price"] * RELIC_PRICE_UP ** rcount(k) * price_mult() + 0.5)


def shop_reroll_cost():
    return int(SHOP_REROLL_BASE * SHOP_REROLL_UP ** s.get("shop_reroll_n", 0) * price_mult() + 0.5)


def pick_relics(n):
    """상점 유물 n개 뽑기 (중복 불가 유물은 이미 가졌으면 제외, 중복 가능 유물은 가졌으면 중요도 절반)
    관련 능력(RELIC_AB)을 가지고 있으면 중요도 +50%"""
    pool = [k for k, r in RELICS.items()
            if (r["stack"] and rcount(k) < r.get("max", 10 ** 9)) or not rcount(k)]
    out = []
    while pool and len(out) < n:
        w = [GRADES[RELICS[k]["grade"]][0] * (0.5 if rcount(k) else 1)
             * (1 + RELIC_AB_BONUS if RELIC_AB.get(k) in s.abilities else 1) for k in pool]
        k = random.choices(pool, weights=w)[0]
        out.append(k)
        pool.remove(k)
    return out


def next_shop_level(level):
    """다음 상점이 오는 레벨 (처음엔 10, 상점이 올 때마다 10 + 상점 사보타지 x2 라운드 뒤)"""
    return s.get("next_shop") or -(-level // SHOP_EVERY) * SHOP_EVERY


def stamina_gain():
    """체력 훈련 1단계의 최대 체력 증가량 (덤벨 1개마다 +50%)"""
    return int(STAMINA_HP * (1 + 0.5 * rcount("dumbbell")) + 0.5)


def agile_gain():
    """민첩 훈련 1단계의 회피 확률(%) (민첩 망토 1개마다 +50%)"""
    return int(20 * (1 + 0.5 * rcount("cloak")) + 0.5)


def random_count():
    """랜덤 훈련으로 얻는 능력 수 (도박꾼의 사기 주사위 1개마다 +1)"""
    return RANDOM_COUNT + rcount("gdice")


def relic_card(k, price_txt=None):
    """유물 카드: [유물 / 등급 / n골드], 테두리는 등급 색"""
    r = RELICS[k]
    color = GRADES[r["grade"]][1]
    tag = f"유물 / {r['grade']}" + (f" / {price_txt}" if price_txt else "")
    return (f'<div class="ab-card relic" style="border-color:{color};">'
            f'<div class="icon">{r["icon"]}</div><div class="name">{r["name"]}</div>'
            f'<div class="tag" style="color:{color};">[{tag}]</div>'
            f'<div class="desc">{r["desc"].replace(chr(10), "<br>")}</div></div>')


def buy_relic(k):
    """유물 구매: 덤벨은 이미 얻은 체력 훈련 몫까지 늘려줌"""
    before = stamina_gain()
    if k == "purifier":
        s.purifier_n = 0                  # 산 다음 라운드부터 5라운드를 셈
    s.relics[k] = rcount(k) + 1
    if k == "dumbbell" and lv_of("stamina"):
        up = (stamina_gain() - before) * s.ab_lv.get("stamina", 0)
        s.my_max += up
        s.my_hp += up


# ---------------------------------------------------------------- 저주 (레벨 10, 20, 30 ... 클리어마다 하나 선택)
CURSE_FIRST = 10            # 첫 저주: 레벨 10 클리어
# 저주 레벨: 10, 20, 25, 30, 34, 38, 42, 46, 50, 52, 54, 56, 58, 60, 61, 62, 63 ...
# (간격: 10 → 5 두 번 → 4 다섯 번 → 2 다섯 번 → 그 뒤로는 매 레벨)
CURSE_GAPS = [10, 5, 5, 4, 4, 4, 4, 4, 2, 2, 2, 2, 2]


def is_curse_level(level):
    """이 레벨을 클리어하면 저주를 고르는지"""
    return next_curse_level(level) == level


def next_curse_level(level):
    """이 레벨 이상에서 처음으로 저주를 고르는 레벨"""
    lv, i = CURSE_FIRST, 0
    while lv < level:
        lv += CURSE_GAPS[i] if i < len(CURSE_GAPS) else 1
        i += 1
    return lv
CURSES = {
    "miss":    {"name": "실명", "icon": "🥴", "stack": True,
                "desc": "20% 확률로\n적을 맞히지 못합니다"},
    "cold":    {"name": "저체온증", "icon": "🥶", "stack": False,
                "desc": "눈보라가 오면\n나의 피해가 40% 감소합니다"},
    "burden":  {"name": "부담감", "icon": "😰", "stack": False,
                "desc": "나의 체력이 50% 이상일 때\n회복량이 50% 감소합니다"},
    "shield":  {"name": "생체보호막", "icon": "🛡️", "stack": False,
                "desc": "상대방은 한 번에\n최대체력의 80%보다 많이\n체력을 잃을 수 없습니다"},
    "vital":   {"name": "활력 저하", "icon": "😮‍💨", "stack": False,
                "desc": "적 처치 후\n잃은 체력의 50%만\n회복합니다"},
    "weight":  {"name": "스킬의 무게", "icon": "🏋️", "stack": True,
                "desc": "스킬을 쓸 때마다\n체력을 1 잃습니다"},
    "smog":    {"name": "대기 오염", "icon": "🏭", "stack": True,
                "desc": "턴 시작시\n체력을 2 잃습니다"},
    "shock":   {"name": "충격", "icon": "⚡", "stack": True,
                "desc": "체력을 잃을시\n최대 체력을 1 잃습니다"},
    "cost":    {"name": "시작 비용", "icon": "💸", "stack": True,
                "desc": "매 라운드 시작시\n체력을 8 잃습니다"},
    "stormup": {"name": "눈보라의 축복", "icon": "🌪️", "stack": True,
                "desc": "적이 얻는\n눈보라의 효과 +200%"},
    "pile":    {"name": "눈더미", "icon": "⛄", "stack": False,
                "desc": "상대방이 처음 받는\n피해가 80% 감소합니다"},
    "holes":   {"name": "구멍 뚫린 주머니", "icon": "🕳️", "stack": True,
                "desc": "매 턴 시작시\n골드를 1% 잃습니다"},
    "pricey":  {"name": "바가지", "icon": "🏷️", "stack": True,
                "desc": "모든 상품의\n가격이 50% 증가합니다"},
    "grudge":  {"name": "원한", "icon": "😠", "stack": True,
                "desc": "적을 처치시\n최대 체력을 1 잃습니다"},
    "blood":   {"name": "피의 돈", "icon": "🩸", "stack": True,
                "desc": "골드 사용시\n최대 체력을 2 잃습니다"},
    "guilt":   {"name": "죄책감", "icon": "😔", "stack": True,
                "desc": "체력을 잃지 않고 승리시\n최대체력을 2 잃습니다"},
    "tense":   {"name": "긴장", "icon": "😬", "stack": True,
                "desc": "치명타 확률이\n60% 감소합니다"},
    "slow":    {"name": "반응속도 저하", "icon": "🐢", "stack": True,
                "desc": "회피 확률이\n60% 감소합니다"},
    "weather": {"name": "기상 악화", "icon": "🌩️", "stack": True, "max": 2,
                "desc": "라운드 시작시 50% 확률로\n눈보라가 즉시 시작합니다"},
    "limit":   {"name": "제약", "icon": "🔒", "stack": False,
                "desc": "한 턴에 최대 4개의\n스킬만 사용 가능합니다"},
    "demolish": {"name": "철거", "icon": "🏚️", "stack": True,
                 "desc": "가장 높은 레벨의 스킬을\n1레벨로 초기화합니다\n정화시 복구됩니다"},
    "deathtrap": {"name": "죽음의 덫", "icon": "☠️", "stack": True,
                  "desc": "첫 턴 눈덩이 하나에\n덫이 설치됩니다\n그 눈덩이를 고를시\n체력을 20 잃습니다"},
    "cursed":  {"name": "저주 강화", "icon": "🔮", "stack": True,
                "desc": "저주를 선택할시\n최대 체력이 2 감소합니다"},
    "linger":  {"name": "저주의 여한", "icon": "👻", "stack": True,
                "desc": "저주를 받은 후\n다음 라운드는 시작시\n체력을 16 잃습니다"},
    "jam":     {"name": "정화 방해", "icon": "🌀", "stack": False,
                "desc": "정화 능력의 효과가\n랜덤으로 변경됩니다"},
    "lightning": {"name": "번개", "icon": "⛈️", "stack": True,
                  "desc": "눈보라가 올 때\n체력을 12 잃습니다"},
    "heavysnow": {"name": "폭설", "icon": "🌨️", "stack": True,
                  "desc": "눈보라가 올 때\n매 턴 체력을 4 잃습니다"},
    "bulk":    {"name": "거대화", "icon": "🗻", "stack": True,
                "desc": "적의 최대체력이 200% 증가합니다"},
    "oppregen": {"name": "무한 활력", "icon": "♾️", "stack": True,
                 "desc": "매 턴 시작시\n적이 최대 체력의\n5%만큼 회복합니다"},
    "confuse": {"name": "정신 착란", "icon": "😵‍💫", "stack": True,
                "desc": "눈덩이를 고를시\n20% 확률로 다른 눈덩이로 고릅니다"},
    "breath":  {"name": "호흡 곤란", "icon": "🫁", "stack": True,
                "desc": "한 턴마다 능력을\n2개 사용한 후부터\n능력 사용시 최대체력을 1 잃습니다"},
    "dawnfog": {"name": "새벽 안개", "icon": "🌫️", "stack": False,
                "desc": "첫 턴의 경우\n모든 눈덩이의 데미지 정보를\n알 수 없습니다"},
    "brainsmog": {"name": "브레인 스모그", "icon": "🧠", "stack": True,
                  "desc": "능력 사용시\n다른 사용 능력의 레벨이\n이번 라운드 동안\n1 감소합니다"},
    "armor":   {"name": "방어 무장", "icon": "🪖", "stack": True,
                "desc": "첫 턴의 경우\n적이 최대체력의 300%만큼\n보호막을 얻습니다"},
    "suddenfog": {"name": "돌발안개", "icon": "🌁", "stack": True, "max": 4,
                  "desc": "턴 시작시\n25% 확률로 눈덩이 하나의\n데미지 정보를 알 수 없습니다"},
    "snipe":   {"name": "헤더 저격", "icon": "🎯", "stack": True, "max": 2,
                "desc": "턴 시작시 50% 확률로\n가장 높은 레벨의\n사용 능력을 쓸 수 없습니다"},
    "halluc":  {"name": "환각", "icon": "🍄", "stack": False,
                "desc": "눈덩이를 고를시 50% 확률로\n상대방과 내가 고른 눈덩이의\n데미지 정보를\n반대로 알게 됩니다"},
    "poverty": {"name": "빈곤", "icon": "🪙", "stack": True,
                "desc": "얻는 골드량이\n60% 감소합니다"},
    "aftermath": {"name": "저주의 여파", "icon": "💢", "stack": True,
                  "desc": "저주 선택 후\n무작위 사용 능력의\n레벨이 1 감소합니다"},
    "oblivion": {"name": "망각", "icon": "🫥", "stack": True, "max": 3,
                 "desc": "저주 선택지 중 하나가\n미지의 저주가 됩니다"},
    "unknown": {"name": "미지의 저주", "icon": "❓", "stack": True, "instant": True,
                "desc": "무작위 저주 하나를 얻습니다"},
    "halfhp":  {"name": "부담감", "icon": "😥", "stack": True,
                "desc": "매 라운드마다 처음으로\n체력이 절반 이하가 되면\n체력을 12 잃습니다"},
    "witch":   {"name": "마녀의 장난", "icon": "🧙", "stack": True, "instant": True,
                "desc": "무작위 저주 하나를 얻습니다\n다음 저주 선택지가 모두\n미지의 저주가 됩니다"},
    "plating": {"name": "갑옷 무장", "icon": "🛡️", "stack": True,
                "desc": "매 턴 시작시 적이\n최대체력의 20%만큼의\n보호막을 얻습니다"},
    "bleed":   {"name": "출혈", "icon": "🩸", "stack": True,
                "desc": "체력을 잃을시 이번 라운드 동안\n체력을 잃을 때\n체력을 1 더 잃습니다"},
    "injury":  {"name": "부상", "icon": "🤕", "stack": True,
                "desc": "첫 턴에는 모든 사용능력의\n레벨이 일시적으로\n1 감소합니다"},
    "reviveblock": {"name": "부활 차단", "icon": "🚫", "stack": True,
                    "desc": "다음 첫 부활시\n체력을 모두 잃습니다"},
    "revenge": {"name": "복수심", "icon": "😤", "stack": True,
                "desc": "적의 눈덩이의 데미지가\n적이 받은 피해의\n10%만큼 증가합니다"},
    "enlighten": {"name": "눈보라의 계몽", "icon": "🌬️", "stack": True,
                  "desc": "눈보라가 찾아올시\n적의 눈덩이의 데미지가\n나의 눈덩이의 데미지만큼\n증가합니다"},
    "evade":   {"name": "회피", "icon": "💨", "stack": True,
                "desc": "적이 나의 눈덩이를\n20% 확률로 회피합니다"},
    "shopslam": {"name": "상점 강타", "icon": "🔨", "stack": True,
                 "desc": "상점이 올 때\n최대체력을 5 잃습니다"},
    "wheel":   {"name": "상점 사보타지", "icon": "🛞", "stack": True,
                "desc": "매번 상점이 2라운드 더\n늦게 도착합니다"},
    "firststrike": {"name": "선제 타격", "icon": "⚔️", "stack": True,
                    "desc": "20% 확률로\n적이 먼저 던집니다"},
    "concussion": {"name": "뇌진탕", "icon": "💫", "stack": True,
                   "desc": "라운드 시작시\n무작위 사용능력 2개의\n쿨타임이 1 증가합니다"},
}

# 중복된 저주의 설명: 능력처럼 겹친 뒤의 효과로 보여줌 (설명 속 숫자를 개수만큼 바꿈)
# 저주: (1개일 때 문구, 바꿀 문구 틀({v} 자리에 숫자), 개수 → 숫자)
CURSE_STACK_TEXT = {
    "miss":    ("20% 확률로", "{v} 확률로", lambda n: f"{round((1 - 0.8 ** n) * 100)}%"),
    "weight":  ("체력을 1 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{n}"),
    "smog":    ("체력을 2 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{2 * n}"),
    "shock":   ("최대 체력을 1 잃습니다", "최대 체력을 {v} 잃습니다", lambda n: f"{n}"),
    "cost":    ("체력을 8 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{8 * n}"),
    "stormup": ("효과 +200%", "효과 {v}", lambda n: f"+{200 * n}%"),
    "holes":   ("골드를 1% 잃습니다", "골드를 {v} 잃습니다", lambda n: f"{n}%"),
    "pricey":  ("가격이 50% 증가합니다", "가격이 {v} 증가합니다", lambda n: f"{50 * n}%"),
    "grudge":  ("최대 체력을 1 잃습니다", "최대 체력을 {v} 잃습니다", lambda n: f"{n}"),
    "blood":   ("최대 체력을 2 잃습니다", "최대 체력을 {v} 잃습니다", lambda n: f"{2 * n}"),
    "guilt":   ("최대체력을 2 잃습니다", "최대체력을 {v} 잃습니다", lambda n: f"{2 * n}"),
    "tense":   ("60% 감소합니다", "{v} 감소합니다", lambda n: f"{60 * n}%"),
    "slow":    ("60% 감소합니다", "{v} 감소합니다", lambda n: f"{60 * n}%"),
    "weather": ("50% 확률로\n눈보라가 즉시 시작합니다", "50% 확률로 {v}번\n눈보라가 한 단계씩\n즉시 시작합니다",
                lambda n: f"{n}"),
    "deathtrap": ("체력을 20 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{20 * n}"),
    "cursed":  ("최대 체력이 2 감소합니다", "최대 체력이 {v} 감소합니다", lambda n: f"{2 * n}"),
    "linger":  ("체력을 16 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{16 * n}"),
    "lightning": ("체력을 12 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{12 * n}"),
    "heavysnow": ("체력을 4 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{4 * n}"),
    "bulk":    ("200% 증가합니다", "{v} 증가합니다", lambda n: f"{200 * n}%"),
    "oppregen": ("5%만큼", "{v}만큼", lambda n: f"{5 * n}%"),
    "confuse": ("20% 확률로", "{v} 확률로", lambda n: f"{round((1 - 0.8 ** n) * 100)}%"),
    "breath":  ("최대체력을 1 잃습니다", "최대체력을 {v} 잃습니다", lambda n: f"{n}"),
    "brainsmog": ("동안\n1 감소합니다", "동안\n{v} 감소합니다", lambda n: f"{n}"),
    "armor":   ("300%만큼", "{v}만큼", lambda n: f"{300 * n}%"),
    "suddenfog": ("25% 확률로", "25% 확률로 {v}번", lambda n: f"{n}"),
    "snipe":   ("50% 확률로", "50% 확률로 {v}번", lambda n: f"{n}"),
    "poverty": ("60% 감소합니다", "{v} 감소합니다", lambda n: f"{60 * n}%"),
    "aftermath": ("레벨이 1 감소합니다", "레벨이 {v} 감소합니다", lambda n: f"{n}"),
    "oblivion": ("중 하나가", "중 {v}개가", lambda n: f"{n}"),
    "halfhp":  ("체력을 12 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{12 * n}"),
    "plating": ("20%만큼의", "{v}만큼의", lambda n: f"{20 * n}%"),
    "bleed":   ("체력을 1 더 잃습니다", "체력을 {v} 더 잃습니다", lambda n: f"{n}"),
    "injury":  ("\n1 감소합니다", "\n{v} 감소합니다", lambda n: f"{n}"),
    "reviveblock": ("다음 첫 부활시", "다음 {v}번의 부활시", lambda n: f"{n}"),
    "revenge": ("10%만큼", "{v}만큼", lambda n: f"{10 * n}%"),
    "enlighten": ("데미지만큼\n", "데미지의 {v}만큼\n", lambda n: f"{n}배"),
    "evade":   ("20% 확률로", "{v} 확률로", lambda n: f"{round((1 - 0.8 ** n) * 100)}%"),
    "shopslam": ("최대체력을 5 잃습니다", "최대체력을 {v} 잃습니다", lambda n: f"{5 * n}"),
    "wheel":   ("2라운드 더", "{v}라운드 더", lambda n: f"{2 * n}"),
    "firststrike": ("20% 확률로", "{v} 확률로", lambda n: f"{round((1 - 0.8 ** n) * 100)}%"),
    "concussion": ("쿨타임이 1 증가합니다", "쿨타임이 {v} 증가합니다", lambda n: f"{n}"),
}


def curse_desc(k, n=1, before=0):
    """저주 설명 (n개를 가졌을 때의 효과)
    before: 지금 가진 개수 (주면 '120%→180%'처럼 바뀌는 양을 보여줌)"""
    d = CURSES[k]["desc"]
    if k in CURSE_STACK_TEXT and (n > 1 or before):
        old, tpl, val = CURSE_STACK_TEXT[k]
        v = f"{val(before)}→{val(n)}" if before else val(n)
        d = d.replace(old, tpl.format(v=v))
    return d
MISS_P = 0.2                # 실명 1개당 빗나갈 확률 (여러 개면 각각 따로 판정)
COLD_MULT = 0.6             # 저체온증: 눈보라 중 내 피해 x0.6
BURDEN_LINE = 0.5           # 부담감: 체력이 최대의 50% 이상이면
BURDEN_MULT = 0.5           # 회복량 x0.5
SHIELD_CAP = 0.8            # 생체보호막: 한 번에 최대체력의 80%까지만
VITAL_RATE = 0.5            # 활력 저하: 잃은 체력의 50%만 회복
WEIGHT_HP = 1               # 스킬의 무게: 능력 사용 1번에 잃는 체력
SMOG_HP = 2                 # 대기 오염: 턴 시작마다 잃는 체력
SHOCK_MAX = 1               # 충격: 체력을 잃을 때마다 줄어드는 최대 체력
COST_HP = 8                 # 시작 비용: 레벨(라운드) 시작마다 잃는 체력
PILE_MULT = 0.2             # 눈더미: 상대가 처음 받는 피해 x0.2
HOLES_RATE = 0.01           # 구멍 뚫린 주머니: 턴 시작마다 골드 1% 잃음
PRICEY_UP = 0.5             # 바가지: 가격 +50%
GRUDGE_MAX = 1              # 원한: 적 처치마다 최대 체력 -1
BLOOD_MAX = 2               # 피의 돈: 골드 사용마다 최대 체력 -2
GUILT_MAX = 2               # 죄책감: 체력을 잃지 않고 이기면 최대 체력 -2
TENSE_P = 60                # 긴장: 치명타 확률 -60%p
SLOW_P = 60                 # 반응속도 저하: 회피 확률 -60%p
WEATHER_P = 0.5             # 기상 악화: 라운드(레벨) 시작마다 50% 확률로 눈보라 한 단계 (2개면 2단계까지)
DEATHTRAP_HP = 20           # 죽음의 덫: 덫이 있는 눈덩이를 고르면 잃는 체력 (1개마다)
OPPREGEN_RATE = 0.05        # 무한 활력: 턴 시작마다 적이 최대 체력의 5% 회복 (1개마다)
CONFUSE_P = 0.2             # 정신 착란: 다른 눈덩이로 바뀔 확률 (1개마다 따로 판정)
BREATH_FREE = 2             # 호흡 곤란: 한 턴에 이만큼 쓴 뒤부터
BREATH_MAX = 1              # 호흡 곤란: 능력 사용마다 최대 체력 -1 (1개마다)
ARMOR_RATE = 3.0            # 방어 무장: 첫 턴 적 보호막 = 최대 체력의 300% (1개마다)
SUDDENFOG_P = 0.25          # 돌발안개: 1개마다 25% 확률로 눈덩이 하나 정보 숨김
SNIPE_P = 0.5               # 헤더 저격: 1개마다 50% 확률로 가장 높은 레벨의 사용 능력 봉인
HALLUC_P = 0.5              # 환각: 50% 확률로 내 눈덩이·상대 눈덩이 정보가 뒤바뀌어 보임
POVERTY_RATE = 0.6          # 빈곤: 골드 획득량 -60% (1개마다)
HALFHP_LOSS = 12            # 부담감(절반): 라운드에서 처음 체력이 절반 이하가 되면 잃는 체력 (1개마다)
PLATING_RATE = 0.2          # 갑옷 무장: 턴 시작마다 적 보호막 = 최대 체력의 20% (1개마다)
BLEED_HP = 1                # 출혈: 이번 라운드에 체력을 잃은 뒤로 잃을 때마다 +1 (1개마다)
REVENGE_RATE = 0.1          # 복수심: 적 눈덩이 피해 + 적이 받은 피해의 10% (1개마다)
EVADE_P = 0.2               # 회피: 적이 내 눈덩이를 피할 확률 (1개마다 따로 판정)
SHOPSLAM_MAX = 5            # 상점 강타: 상점이 올 때 최대 체력 -5 (1개마다)
WHEEL_DELAY = 2             # 상점 사보타지: 상점이 2라운드씩 늦게 옴 (1개마다)
FIRSTSTRIKE_P = 0.2         # 선제 타격: 적이 먼저 던질 확률 (1개마다 따로 판정)
CONCUSSION_N = 2            # 뇌진탕: 라운드 시작마다 사용 능력 2개 쿨타임 +1 (1개마다)
STORMUP_RATE = 2            # 눈보라의 축복: 적이 얻는 눈보라 효과 +200% (1개마다)
LIGHTNING_HP = 12           # 번개: 눈보라가 올 때 잃는 체력 (1개마다)
HEAVYSNOW_HP = 4            # 폭설: 눈보라 중 매 턴 잃는 체력 (1개마다)
LINGER_HP = 16              # 저주의 여한: 저주를 받은 다음 라운드 시작 때 잃는 체력 (1개마다)
CURSED_MAX = 2              # 저주 강화: 저주를 고를 때마다 최대 체력 -2 (1개마다)
LIMIT_USES = 4              # 제약: 한 턴에 쓸 수 있는 능력 수 (섞기 전·고르기 전·던지기 전 합쳐서)


def demolish():
    """저주 '철거': 가장 높은 레벨의 능력을 1레벨로 (같으면 무작위). 안내 문구를 돌려줌"""
    top = max((lv_of(k) for k in s.abilities), default=0)
    s.demolished = s.get("demolished") or []      # 정화로 되돌릴 수 있게 기록 (철거 1개마다 하나)
    if top <= 1:
        s.demolished.append(None)
        return "🏚️ 철거! 2레벨 이상인 능력이 없어 아무 일도 일어나지 않았어요"
    k = random.choice([k for k in s.abilities if lv_of(k) == top])
    if k == "stamina":                    # 체력 훈련: 늘었던 최대 체력도 되돌림
        lose_max_hp(stamina_gain() * (top - 1))
    s.ab_lv[k] = 1
    s.demolished.append((k, top))
    a = ABILITIES[k]
    return f"🏚️ 철거! {a['icon']} {a['name']}{josa_i(a['name'])} {top}레벨에서 1레벨로 초기화됐어요"


def remove_curse(k):
    """저주 하나 없애기 (정화). 철거를 없애면 초기화됐던 능력을 원래 레벨로 되돌림. 덧붙일 안내를 돌려줌"""
    if s.curses.get(k, 0) > 1:
        s.curses[k] -= 1
    else:
        s.curses.pop(k, None)
    if k != "demolish" or not s.get("demolished"):
        return ""
    rec = s.demolished.pop()
    if not rec or rec[0] not in s.abilities:
        return ""
    ab, old = rec
    now = lv_of(ab)
    if old <= now:
        return ""
    if ab == "stamina":                   # 체력 훈련: 줄었던 최대 체력도 다시
        s.my_max += stamina_gain() * (old - now)
        s.my_hp += stamina_gain() * (old - now)
    s.ab_lv[ab] = old
    a = ABILITIES[ab]
    return f" · {a['icon']} {a['name']} {old}레벨로 복구"


def josa_i(word):
    """받침이 있으면 '이', 없으면 '가'"""
    ch = word[-1]
    return "이" if "가" <= ch <= "힣" and (ord(ch) - 0xAC00) % 28 else "가"


def limit_reached():
    """저주 '제약': 이번 턴에 이미 최대 개수만큼 능력을 썼는지"""
    return ccount("limit") > 0 and s.get("turn_uses", 0) >= LIMIT_USES


def lose_max_hp(n):
    """최대 체력 감소 (0까지, 넘친 체력은 잘라냄). 실제로 줄어든 양을 돌려줌
    0이 되면 다음 라운드(레벨)나 턴이 시작될 때 쓰러짐"""
    n = min(n, s.my_max)
    if n <= 0:
        return 0
    s.my_max -= n
    s.my_hp = min(s.my_hp, s.my_max)
    return n


def lose_gold_holes(p):
    """저주 '구멍 뚫린 주머니': 턴 시작마다 골드 1%씩 (여러 개면 개수만큼)"""
    n = int(s.get("gold", 0) * HOLES_RATE * ccount("holes"))
    if n > 0:
        s.gold -= n
        p.step(f"🕳️ 구멍 뚫린 주머니! 골드 {n:,} 잃음", pause=0.5)


def ccount(k):
    """가진 저주 수 (없으면 0, 클래식 모드는 저주 없음)"""
    return 0 if is_classic() else s.get("curses", {}).get(k, 0)


CURSE_WEIGHT_NEW = 5        # 아직 없는 저주의 등장 중요도
CURSE_WEIGHT_OWNED = 2      # 이미 가진 저주(중복)의 등장 중요도


def make_curse_offer():
    """저주 선택지 3개 (마녀의 장난: 모두 미지의 저주 / 망각: 1개마다 하나씩 미지의 저주)"""
    if s.get("witch_next"):
        s.witch_next = False
        return ["unknown"] * 3
    offer = pick_curses(3)
    for _ in range(ccount("oblivion")):
        idx = [i for i, k in enumerate(offer) if k != "unknown"]
        if idx:
            offer[random.choice(idx)] = "unknown"
    return offer


def take_curse(k):
    """저주 하나 받기 (선택·미지의 저주·마녀의 장난 공통). 안내 문구 목록을 돌려줌"""
    msgs = []
    c = CURSES[k]
    if k in ("unknown", "witch"):         # 즉시형: 무작위 저주를 얻음 (이 저주 자체는 남지 않음)
        got = pick_curses(1, exclude_instant=True)
        if got:
            g = CURSES[got[0]]
            msgs.append(f"{c['icon']} {c['name']}! {g['icon']} {g['name']} 저주를 얻었어요")
            msgs += take_curse(got[0])
        if k == "witch":
            s.witch_next = True           # 다음 저주 선택지는 모두 미지의 저주
            msgs.append("🧙 다음 저주 선택지는 모두 미지의 저주예요")
        return msgs
    s.curses[k] = s.curses.get(k, 0) + 1
    if k == "demolish":                   # 철거: 고르는 즉시 효과
        msgs.append(demolish())
    if k == "wheel" and s.get("next_shop"):   # 상점 사보타지: 다음 상점도 2라운드 늦게
        s.next_shop += WHEEL_DELAY
    held = ccount("cursed") - (1 if k == "cursed" else 0)   # 이번에 고른 저주 강화는 빼고
    if held:                              # 저주 강화: 저주를 고를 때마다 최대 체력 감소
        lost = lose_max_hp(CURSED_MAX * held)
        if lost:
            msgs.append(f"🔮 저주 강화! 최대 체력 -{lost}")
    for _ in range(ccount("aftermath")):  # 저주의 여파: 무작위 사용 능력 레벨 -1 (1개마다)
        cand = [a for a in s.abilities if ABILITIES[a]["kind"] != "passive" and s.ab_lv.get(a, 0) > 1]
        if cand:
            a = random.choice(cand)
            s.ab_lv[a] -= 1
            ab = ABILITIES[a]
            msgs.append(f"💢 저주의 여파! {ab['icon']} {ab['name']} 레벨 {s.ab_lv[a] + 1}→{s.ab_lv[a]}")
    s.linger_pending = True               # 저주의 여한: 다음 라운드 시작 때
    return msgs


def pick_curses(n, exclude_instant=False):
    """저주 n개 뽑기 (한 번만 가질 수 있는 저주는 이미 가졌으면 제외)
    중요도: 아직 없는 저주 5, 이미 가진 저주(중복) 2"""
    pool = [k for k, c in CURSES.items()
            if ((c["stack"] and ccount(k) < c.get("max", 10 ** 9)) or not ccount(k))
            and not (exclude_instant and c.get("instant"))]
    out = []
    while pool and len(out) < n:
        k = random.choices(pool, weights=[CURSE_WEIGHT_OWNED if ccount(x) else CURSE_WEIGHT_NEW
                                          for x in pool])[0]
        out.append(k)
        pool.remove(k)
    return out


def curse_hit(n):
    """상대에게 주는 피해에 저주 적용 → (최종 피해, 저주 배율, 저주가 적용됐는지)
    저체온증(눈보라 중 x0.6) → 눈더미(이번 레벨 첫 피해 x0.2) → 생체보호막(최대체력 80%까지)"""
    if n <= 0:
        return n, 1, False
    m = 1.0
    if ccount("cold") and storm_stage():
        m *= COLD_MULT
    if ccount("pile") and not s.get("pile_used"):
        m *= PILE_MULT
        s.pile_used = True
    out = int(n * m + 0.5) if m != 1 else n
    capped = False
    cap = int(opp_max_hp(s.level) * SHIELD_CAP)
    if ccount("shield") and out > cap:
        out, capped = cap, True
    return out, m, (m != 1 or capped)


def hit_tail(label_parts, mult, total):
    """'저주 & 치명타! 1.2배 피해! 총 피해 n' 모양의 뒷부분"""
    label = " & ".join(label_parts) + "!"
    times = f" {mult:g}배 피해!" if round(mult, 2) != 1 else ""
    return f"{label}{times} 총 피해 {total}"


def curse_heal(n, hp_now):
    """부담감: 체력이 50% 이상이면 회복량 절반 → (회복량, 저주 적용 여부)"""
    if ccount("burden") and hp_now >= s.my_max * BURDEN_LINE:
        return int(n * BURDEN_MULT + 0.5), True
    return n, False


def turn_start_curses(p, first):
    """턴 시작 저주: 새벽 안개(첫 턴)·돌발안개·헤더 저격·무한 활력·방어 무장(첫 턴)"""
    if first and ccount("dawnfog"):                       # 새벽 안개: 첫 턴 모든 눈덩이 정보 숨김
        for b in s.balls:
            b["fog"] = True
        p.step("🌫️ 새벽 안개! 눈덩이의 피해를 알 수 없어요", pause=0.8)
    hidden = 0
    for _ in range(ccount("suddenfog")):                  # 돌발안개: 1개마다 25%로 하나씩 숨김
        clear = [b for b in s.balls if not b.get("fog")]
        if clear and random.random() < SUDDENFOG_P:
            random.choice(clear)["fog"] = True
            hidden += 1
    if hidden:
        p.step(f"🌁 돌발안개! 눈덩이 {hidden}개의 피해를 알 수 없어요", pause=0.8)
    for _ in range(ccount("snipe")):                      # 헤더 저격: 가장 높은 레벨의 사용 능력 봉인
        cand = [i for i, k in enumerate(s.abilities)
                if ABILITIES[k]["kind"] != "passive" and i not in s.sniped]
        if cand and random.random() < SNIPE_P:
            top = max(lv_of(s.abilities[i]) for i in cand)
            i = random.choice([i for i in cand if lv_of(s.abilities[i]) == top])
            s.sniped.add(i)
            a = ABILITIES[s.abilities[i]]
            p.step(f"🎯 헤더 저격! {a['icon']} {a['name']} 이번 턴 사용 불가", pause=0.8)
    if first and ccount("armor"):                         # 방어 무장: 첫 턴 적 보호막
        s.opp_shield = int(opp_max_hp(s.level) * ARMOR_RATE * ccount("armor"))
        p.step(f"🪖 방어 무장! 상대 보호막 +{s.opp_shield:,}", pause=0.8)
    if ccount("plating"):                                 # 갑옷 무장: 매 턴 적 보호막 (방어 무장에 더해짐)
        n = int(opp_max_hp(s.level) * PLATING_RATE * ccount("plating"))
        s.opp_shield = s.get("opp_shield", 0) + n
        p.sh["opp"] += n
        p.step(f"🛡️ 갑옷 무장! 상대 보호막 +{n:,}", pause=0.6)
    if not first and ccount("oppregen"):                  # 무한 활력: 적 회복
        n = int(opp_max_hp(s.level) * OPPREGEN_RATE * ccount("oppregen") + 0.5)
        before = p.hp["opp"]
        p.step(f"♾️ 무한 활력! 상대 체력 {n:,} 회복", opp=n, pause=0.6)
        if p.hp["opp"] == before:                         # 이미 가득이면 로그 생략
            p.steps.pop()


def maxhp_zero_death(p):
    """최대 체력이 0이면 (라운드·턴 시작 때) 바로 쓰러짐"""
    if p.my_max <= 0 and not any(st_.get("do") == "lose" for st_ in s.queue + p.steps):
        p.step("💀 최대 체력이 0이 되어 쓰러졌어요!", pause=0.6)
        p.do("lose")
        return True
    return False


def curse_hp_loss(p, msg_icon, name, n, speed=1.0):
    """저주로 체력을 잃는 단계 추가 (죽으면 패배). speed: 로그 간격 배율 (0.25면 4배 빠르게)"""
    if n <= 0 or p.dead("my"):
        return
    p.step(f"{msg_icon} {name}! 체력 {n} 잃음", my=-n, pause=0.5, fx="hurt", speed=speed)
    if p.dead("my"):
        p.do("lose")


DRAIN_TIME = 0.3   # 체력 변화량이 HP에 다 반영되는 데 걸리는 기준 시간(초). 변화량이 클수록 빠르게



# ---------------------------------------------------------------- 상태 관리
def new_round():
    s.balls = [draw_ball() for _ in range(3)]   # 이번 라운드 눈덩이 3개
    s.phase = "show"                      # show -> pick -> throw
    s.my_idxs = []
    s.ai_idx = None
    s.mode = None                         # None / ignite / merge / detect / double / trap
    s.sel = []                            # 결합·양손잡이에서 고른 눈덩이들
    s.mode_idx = None                     # 지금 쓰는 능력(보유 슬롯 번호)
    s.detected = []
    s.radar_msg = None                    # 감지 레이더 강화로 추가 정보를 얻었을 때 안내
    s.trap_idx = None                     # 가시 함정을 설치한 눈덩이 번호
    s.swap_from = None                    # 교체 전 내 눈덩이 번호 (교체 취소용)
    s.ambi_used = False                   # 이번 턴에 양손잡이를 썼는지
    s.throw_pending = False               # 던지기를 눌렀는지 (두 번 눌러도 한 번만 던짐)
    s.active = set()                      # 이번 라운드에 켜 둔 '던지기 전' 능력(보유 슬롯 번호)
    s.turn_uses = 0                       # 저주 '제약': 이번 턴에 쓴 능력 수
    s.sac_n = 0                           # 피의 희생: 이번 턴에 쓴 횟수
    s.sniped = set()                      # 저주 '헤더 저격': 이번 턴 못 쓰는 능력
    s.halluc_on = False                   # 저주 '환각': 이번 턴 정보가 뒤바뀌어 보이는지
    s.confused = False                    # 저주 '정신 착란'이 이번 턴에 발동했는지


def start_level(level):
    prev_hp = s.get("my_hp", 0) + s.get("my_delta", 0)
    s.level = level
    s.turn = 1                            # 이 레벨에서 몇 번째 턴인지 (눈보라 판정용)
    s.pile_used = False                   # 저주 '눈더미': 이번 레벨 상대가 처음 받는 피해인지
    s.my_shield = s.opp_shield = 0        # 보호막
    s.lv_down = {}                        # 저주 '브레인 스모그': 이번 레벨 동안 낮아진 능력 레벨
    s.hp_lost_lv = False                  # 저주 '죄책감': 이번 레벨에 체력을 잃었는지
    s.bleed_on = False                    # 저주 '출혈': 이번 라운드에 체력을 잃었는지
    s.halfhp_used = False                 # 저주 '부담감'(절반): 이번 라운드에 발동했는지
    s.opp_taken = 0                       # 저주 '복수심': 이번 라운드에 적이 받은 피해
    s.injured = ccount("injury") > 0      # 저주 '부상': 첫 턴만
    s.slam_msg = None
    s.curse_msg = None
    # 저주 '기상 악화': 1개마다 50% 확률로 눈보라가 한 단계씩 바로 시작 (최대 2단계)
    s.storm_forced = sum(random.random() < WEATHER_P for _ in range(min(ccount("weather"), 2)))
    s.grudge_msg = s.shop_msg = None
    if level > 1 and ccount("vital"):     # 저주 '활력 저하': 잃은 체력의 50%만 회복
        prev_hp = min(max(prev_hp, 1), s.my_max)
        s.my_hp = min(s.my_max, prev_hp + int((s.my_max - prev_hp) * VITAL_RATE + 0.5))
    else:
        s.my_hp = s.my_max
    s.opp_hp = opp_max_hp(level)
    s.my_delta = 0                        # 나의 체력 변화량 (아직 HP에 반영 안 된 양, +회복 / -피해)
    s.opp_delta = 0                       # 상대의 체력 변화량
    s.queue = []                          # 순서대로 보여줄 로그와 체력 변화 (점화·함정·던지기 등)
    s.head_msg = None                     # 지금 제목 자리에 보여줄 로그
    s.cd = [0] * len(s.abilities)         # 능력마다 쿨타임 (레벨 시작 시 초기화)
    new_round()
    if ccount("deathtrap"):               # 저주 '죽음의 덫': 첫 턴 눈덩이 하나에 덫 (어디인지는 안 보임)
        random.choice(s.balls)["dtrap"] = True
    if level > 1:                         # 저주: 시작 비용(레벨 시작) → 대기 오염(턴 시작)
        p = Plan()
        if maxhp_zero_death(p):
            s.queue += p.steps
            return
        if rcount("purifier"):                    # 정화자의 장갑: 5라운드마다 무작위 저주 하나 정화
            s.purifier_n = s.get("purifier_n", 0) + 1
            if s.purifier_n >= PURIFIER_EVERY:   # 5번째 라운드마다 (그때 저주가 없으면 그냥 넘어감)
                s.purifier_n = 0
            if s.purifier_n == 0 and s.curses:
                ck = random.choice(list(s.curses))
                cu = CURSES[ck]
                extra = remove_curse(ck)
                p.step(f"🧼 정화자의 장갑! {cu['icon']} {cu['name']} 저주를 정화했어요{extra}", pause=1.0)
        if ccount("concussion"):              # 뇌진탕: 무작위 사용 능력 2개 쿨타임 +1 (1개마다)
            use = [i for i, k in enumerate(s.abilities) if ABILITIES[k]["kind"] != "passive"]
            hit = random.sample(use, min(CONCUSSION_N, len(use)))
            for i in hit:
                s.cd[i] += ccount("concussion")
            if hit:
                names = ", ".join(f"{ABILITIES[s.abilities[i]]['icon']} {ABILITIES[s.abilities[i]]['name']}" for i in hit)
                p.step(f"💫 뇌진탕! {names} 쿨타임 +{ccount('concussion')}", pause=0.8)
        if s.injured:
            p.step(f"🤕 부상! 이번 턴 사용 능력 레벨 -{ccount('injury')}", pause=0.8)
        if ccount("deathtrap"):
            p.step("☠️ 죽음의 덫! 눈덩이 하나에 덫이 숨겨져 있어요", pause=1.0, speed=HALF_LOG)
        if s.storm_forced:
            p.step("🌩️ 기상 악화! 눈보라가 바로 시작돼요" + (" (2단계)" if s.storm_forced == 2 else ""),
                   pause=1.0)
            curse_hp_loss(p, "⛈️", "번개", LIGHTNING_HP * ccount("lightning"))
        if s.get("linger_pending"):           # 저주의 여한: 저주를 받은 다음 라운드
            s.linger_pending = False
            curse_hp_loss(p, "👻", "저주의 여한", LINGER_HP * ccount("linger"), speed=HALF_LOG)
        curse_hp_loss(p, "💸", "시작 비용", COST_HP * ccount("cost"), speed=HALF_LOG)
        curse_hp_loss(p, "🏭", "대기 오염", SMOG_HP * ccount("smog"), speed=HALF_LOG)
        if s.storm_forced:                    # 폭설: 눈보라 중인 턴
            curse_hp_loss(p, "🌨️", "폭설", HEAVYSNOW_HP * ccount("heavysnow"))
        if not p.dead("my") and rcount("giantsword"):   # 거인학살자의 검: 체력 차이의 40%
            n = int(abs(p.hp["opp"] - p.hp["my"]) * GIANTSWORD_RATE)
            if n:
                n2, cm, cursed = curse_hit(n)
                p.step(f"🗡️ 거인학살자의 검! 상대 피해 {n2:,}", opp=-n2, pause=0.8, fx="me")
                if p.dead("opp"):
                    p.do("clear")
                    s.queue += p.steps
                    return
        if not p.dead("my"):
            lose_gold_holes(p)
            turn_start_curses(p, first=True)
        s.queue += p.steps


def reset_game():
    s.abilities = []                      # 보유 능력 (종류별 1칸, 중복 없음)
    s.ab_lv = {}                          # 능력별 보유 단계 (1 = 처음 얻음, 2 = 1번 강화 ...)
    s.my_max = BASE_MY_HP
    s.endless = False                     # 무한모드 진행 중인지
    s.balloons_done = False               # 이번 판에서 최고기록 풍선을 이미 띄웠는지
    s.over_reason = "lose"                # 게임이 끝난 이유: lose(쓰러짐) / quit(포기)
    s.rec_step = "ask"                    # 기록 등록: ask(물어봄) / name(닉네임 입력) / done / skip
    s.my_record = None                    # 방금 등록한 기록
    s.confirm_quit = False
    s.quit_cleared = None                 # 무한모드 질문에서 포기했을 때 클리어 레벨
    s.giant_tip = None                    # 거대 눈덩이 첫 등장 안내를 보여준 턴 (레벨, 턴)
    s.curses = {}                         # 가진 저주 {저주: 개수}
    s.demolished = []                     # 철거로 초기화된 능력 기록 (능력, 원래 레벨)
    s.gold, s.gold_gain = 0, 0            # 골드 (무한모드부터 사용)
    s.reroll_n, s.boost_n = 0, 0          # 리롤·강화를 한 횟수 (비용이 계속 오름, 한 판 동안 유지)
    s.creroll_n, s.cskip_n = 0, 0         # 저주 리롤·저주 스킵을 한 횟수
    s.relics = {}                         # 가진 유물 {유물: 개수}
    s.shop_reroll_n = 0                   # 상점 리롤 횟수 (비용이 계속 오름)
    s.shop_pending, s.shop_offer, s.shop_bought = False, [], []
    s.next_shop = SHOP_EVERY              # 다음 상점 레벨 (상점 사보타지로 늦어짐)
    s.split_left, s.split_val = 0, 0      # 분열 짱돌: 남은 눈덩이 수 / 추가 피해
    s.witch_next = False                  # 마녀의 장난: 다음 저주 선택지가 모두 미지의 저주
    s.offer_boost = False
    s.curse_offer = []
    s.run_best = 0                        # 이번 판에서 리더보드 1등 기록을 넘은 레벨
    start_level(1)


def use_ability(idx):
    # 사용한 뒤 N라운드 동안 쓸 수 없음 (라운드가 끝날 때마다 1씩 감소)
    s.cd[idx] = max(0, cd_of(s.abilities[idx]))    # 사용 직후 남은 쿨타임 = 적힌 쿨타임
    s.turn_uses = s.get("turn_uses", 0) + 1           # 저주 '제약'용
    add_pop(ABILITIES[s.abilities[idx]]["icon"])      # 장면 가운데에 능력 이모티콘 이펙트
    p = Plan()
    if ccount("weight"):                              # 저주: 스킬의 무게
        curse_hp_loss(p, "🏋️", "스킬의 무게", WEIGHT_HP * ccount("weight"), speed=FAST_LOG)
    if ccount("breath") and s.turn_uses > BREATH_FREE:   # 저주: 호흡 곤란 (3번째 능력부터)
        lost = lose_max_hp(BREATH_MAX * ccount("breath"))
        if lost:
            p.step(f"🫁 호흡 곤란! 최대 체력 -{lost}", pause=0.5, fx="hurt")
    if ccount("brainsmog"):                           # 저주: 브레인 스모그 (다른 사용 능력 레벨 ↓)
        others = [k for j, k in enumerate(s.abilities)
                  if j != idx and ABILITIES[k]["kind"] != "passive" and lv_of(k) > 1]
        for k in others:
            s.lv_down[k] = s.lv_down.get(k, 0) + ccount("brainsmog")
        if others:
            p.step(f"🧠 브레인 스모그! 다른 사용 능력 레벨 -{ccount('brainsmog')}", pause=0.5)
    s.queue += p.steps


POP_TIME = 1.0          # 이모티콘 이펙트 길이(초)
DEATH_TIME = 1.4        # 사망 모션(해골) 길이(초)


def add_pop(icon):
    """장면 가운데에 능력 이모티콘을 띄움 (여러 개면 겹쳐서)"""
    s.fx_icons = [p for p in s.get("fx_icons", []) if time.time() - p[1] < POP_TIME]
    s.fx_icons.append((icon, time.time()))


def cancel_mode():
    s.mode = None
    s.mode_idx = None
    s.sel = []


# 눈보라: 한 레벨에서 승부가 길어지면 모든 눈덩이(나·상대) 피해 증가
STORM_TURN_1 = 5            # 이 턴 수만큼 승부가 안 나면 다음 턴부터 +5
STORM_TURN_2 = 10           # 이 턴 수만큼 승부가 안 나면 다음 턴부터 +5 그리고 2배
STORM_PLUS = 5
STORM_MULT = 2


def storm_stage():
    """0: 없음 / 1: +5 / 2: +5 그리고 2배"""
    done = s.turn - 1                         # 이미 끝난 턴 수
    base = 2 if done >= STORM_TURN_2 else 1 if done >= STORM_TURN_1 else 0
    return max(base, s.get("storm_forced", 0))  # 저주 '기상 악화'로 바로 시작한 단계


def storm_val(v, opp=False):
    """눈보라가 적용된 눈덩이 피해 (예: 1 → 6 → 12)
    opp: 상대가 던지는 눈덩이 (저주 '눈보라의 축복' 1개마다 눈보라 효과 +100%)"""
    st_ = storm_stage()
    boost = 1 + (STORMUP_RATE * ccount("stormup") if opp else 0)   # 눈보라의 축복: 1개마다 +200%
    if st_ >= 1:
        v += STORM_PLUS * boost
    if st_ >= 2:
        v *= 1 + (STORM_MULT - 1) * boost
    return v


def end_round():
    s.my_shield = s.opp_shield = 0            # 턴이 끝나면 보호막은 모두 사라짐
    s.injured = False                         # 저주 '부상'은 첫 턴만
    s.cd = [max(0, c - 1) for c in s.cd]
    before = storm_stage()
    s.turn += 1
    new_round()
    after = storm_stage()
    if after != before:                       # 눈보라 시작 / 강해짐 알림
        msg = (f"🌨️ 눈보라! 눈덩이 피해 +{STORM_PLUS}" if after == 1
               else f"🌨️ 눈보라! 눈덩이 피해 +{STORM_PLUS} 그리고 {STORM_MULT}배!")
        s.queue.append({"msg": msg, "my": 0, "opp": 0, "pause": 1.2})
    p = Plan()                                # 저주: 대기 오염·구멍 뚫린 주머니 (턴 시작마다)
    if maxhp_zero_death(p):
        s.queue += p.steps
        return
    if before == 0 and after >= 1:            # 저주 '번개': 눈보라가 올 때
        curse_hp_loss(p, "⛈️", "번개", LIGHTNING_HP * ccount("lightning"))
    curse_hp_loss(p, "🏭", "대기 오염", SMOG_HP * ccount("smog"), speed=HALF_LOG)
    if after >= 1:                            # 저주 '폭설': 눈보라 중 매 턴
        curse_hp_loss(p, "🌨️", "폭설", HEAVYSNOW_HP * ccount("heavysnow"))
    if not p.dead("my"):
        lose_gold_holes(p)
        turn_start_curses(p, first=False)
    s.queue += p.steps


CLASSIC_EXCLUDE = {"greed", "farming"}            # 클래식 모드에는 나오지 않는 능력 (골드 관련)


def clear_level():
    s.lv_down = {}                                     # 브레인 스모그는 이번 레벨까지만
    s.gold_gain = 0 if is_classic() else gold_reward(s.level)   # 적 처치 보상 골드 (클래식은 없음)
    s.gold = s.get("gold", 0) + s.gold_gain
    s.offer_boost = False                              # 이번 선택지를 골드로 강화했는지
    s.shop_msg = None
    msgs = []
    lost = lose_max_hp(GRUDGE_MAX * ccount("grudge"))  # 저주 '원한': 처치하면 최대 체력 감소
    if lost:
        msgs.append(f"😠 원한! 최대 체력 -{lost}")
    if ccount("guilt") and not s.get("hp_lost_lv"):    # 저주 '죄책감': 체력을 안 잃고 이기면
        lost = lose_max_hp(GUILT_MAX * ccount("guilt"))
        if lost:
            msgs.append(f"😔 죄책감! 최대 체력 -{lost}")
    s.grudge_msg = " · ".join(msgs) or None
    # 마지막 레벨을 처음 깼으면 클리어 화면, 아니면 바로 능력 선택
    s.phase = "victory" if s.level == FINAL_LEVEL and not s.endless else "clear"
    # 최고기록: 리더보드 1등 기록 (이번 판에서 넘었으면 이번 판 기록)
    best = record_best()
    s.new_record = s.endless and best is not None and s.level > best
    if s.new_record:
        s.run_best = s.level
    s.offer = pick_offer(3)                            # 능력 3가지 중 하나 선택
    # 레벨 10, 20, 30 ... 클리어: 능력을 고르기 전에 저주부터 하나 고름
    # 레벨 10, 20, 30 ... 클리어: 상점 (저주가 있으면 저주를 고른 다음, 능력 선택 전)
    s.shop_pending = s.phase == "clear" and s.level >= next_shop_level(s.level) and not is_classic()
    if s.shop_pending:
        s.next_shop = s.level + SHOP_EVERY + WHEEL_DELAY * ccount("wheel")   # 다음 상점 (상점 사보타지면 늦게)
        lost = lose_max_hp(SHOPSLAM_MAX * ccount("shopslam"))   # 상점 강타
        if lost:
            s.slam_msg = f"🔨 상점 강타! 최대 체력 -{lost}"
        s.shop_offer = pick_relics(3)
        s.shop_bought = []                             # 이번 진열에서 이미 산 유물 (리롤하면 초기화)
        s.phase = "shop"
    if s.phase in ("clear", "shop") and is_curse_level(s.level) and not is_classic():
        s.curse_offer = make_curse_offer()
        if s.curse_offer:
            s.phase = "curse"


def can_offer(k):
    if is_maxed(k):                                    # 최대로 강화된 능력은 제외
        return False
    a = ABILITIES[k]
    kind = a["kind"]
    if lv_of(k) and kind != "passive" and "up" not in a:   # 강화가 없는 사용 능력(붕어빵)
        return False
    if lv_of(k) or kind == "passive":
        return True
    # 새 사용 능력: 같은 종류(섞기 전/고르기 전/던지기 전)를 이미 3가지 가졌으면 제외
    return sum(ABILITIES[h]["kind"] == kind for h in s.abilities) < USE_KIND_MAX


def weight_of(k):
    if not can_offer(k):
        return 0
    if not unlocked(k):
        return 0
    if ABILITIES[k]["kind"] == "passive":
        return WEIGHT_PASSIVE
    return WEIGHT_OWNED if lv_of(k) else WEIGHT_USE


# 특별 보상: 랜덤 훈련! (능력이 아니라 선택지로만 등장, 고르면 무작위 능력 2가지를 얻음)
RANDOM_KEY = "random"
RANDOM_FROM_LEVEL = 10      # 이 레벨 클리어 보상부터 등장
RANDOM_COUNT = 2            # 얻는 능력 수
WEIGHT_RANDOM = 4           # 선택지 등장 중요도
# 특별 보상: 벼락부자(골드), 정화(저주 하나 제거). 랜덤 훈련과 같은 레벨부터 등장
RICH_KEY, PURIFY_KEY = "rich", "purify"
SPECIAL_WEIGHT = {RANDOM_KEY: WEIGHT_RANDOM, RICH_KEY: 2, PURIFY_KEY: 1}
SPECIALS = {
    RANDOM_KEY: {"icon": "🎲", "name": "랜덤 훈련!", "desc": f"무작위 능력을\n{RANDOM_COUNT}가지 얻습니다"},
    RICH_KEY:   {"icon": "💰", "name": "벼락부자", "desc": "n^2 +100n + 2500 골드를 얻습니다\n(여기서 n은 이번에 클리어한 라운드)"},
    PURIFY_KEY: {"icon": "🕊️", "name": "정화", "desc": "내가 가진\n저주 하나를 제거합니다"},
}


def rich_gold(level):
    """벼락부자: n^2 + 100n + 2500 골드 (n = 이번에 클리어한 레벨, 탐욕이 있으면 증가)"""
    return with_greed(level ** 2 + 100 * level + 2500)


def special_weight(k):
    """특별 보상 중요도 (도박꾼의 장갑 1개마다 랜덤 훈련 +1)"""
    return SPECIAL_WEIGHT[k] + (rcount("gtemper") if k == RANDOM_KEY else 0)


def special_desc(k):
    """선택 화면 카드 설명 (벼락부자는 이번에 받을 골드를 바로 보여줌)"""
    if k == RICH_KEY:
        return f"{rich_gold(s.level):,} 골드를\n얻습니다"
    if k == RANDOM_KEY:                   # 도박꾼의 사기 주사위만큼 늘어난 개수
        return f"무작위 능력을\n{random_count()}가지 얻습니다"
    return SPECIALS[k]["desc"]


def pick_offer(n, allow_random=True, owned_use_only=False):
    """중요도에 비례한 확률로 서로 다른 능력 n개를 뽑음
    owned_use_only: 사용 능력은 이미 가진 것(강화)만 (랜덤 훈련용, 상시 능력은 그대로 가능)"""
    pool = [k for k in ABILITIES if can_offer(k) and weight_of(k) > 0
            and not (owned_use_only and ABILITIES[k]["kind"] != "passive" and not lv_of(k))
            and not (is_classic() and k in CLASSIC_EXCLUDE)]
    if allow_random and s.level >= RANDOM_FROM_LEVEL:
        if pool:
            pool.append(RANDOM_KEY)
        if not is_classic():                      # 클래식: 골드·저주가 없으니 벼락부자·정화도 없음
            pool.append(RICH_KEY)
            if s.get("curses"):                   # 가진 저주가 없으면 정화는 안 나옴
                pool.append(PURIFY_KEY)
    out = []
    while pool and len(out) < n:
        k = random.choices(pool, weights=[special_weight(x) if x in SPECIAL_WEIGHT else weight_of(x)
                                          for x in pool])[0]
        out.append(k)
        pool.remove(k)
    return out


# ---------------------------------------------------------------- 골드
REROLL_BASE, REROLL_UP = 100, 1.20     # 리롤: 100골드에서 한 번 할 때마다 20%씩 비싸짐
BOOST_BASE, BOOST_UP = 500, 1.50       # 강화: 500골드에서 한 번 할 때마다 50%씩 비싸짐
CREROLL_BASE, CREROLL_UP = 1000, 1.50  # 저주 리롤: 1000골드에서 한 번 할 때마다 50%씩 비싸짐
CSKIP_BASE, CSKIP_UP = 10000, 2.00     # 저주 스킵: 10000골드에서 한 번 할 때마다 100%씩 비싸짐 (2배)


def with_greed(g):
    """탐욕: 골드 획득량 증가 (소수점 반올림)"""
    poor = max(0.0, 1 - POVERTY_RATE * ccount("poverty"))   # 저주 '빈곤': 1개마다 -60%
    return int(g * (100 + eff("greed")) / 100 * poor + 0.5)


def gold_reward(level):
    """레벨 n을 클리어하면 받는 골드 (탐욕·빈곤 반영)
    무한모드 전: (n-1)^2 + 100 / 무한모드부터: n^2 + 5n + 200"""
    if s.get("endless"):
        return with_greed(level ** 2 + 5 * level + 200)
    return with_greed((level - 1) ** 2 + 100)


def price_mult():
    """저주 '바가지': 1개마다 가격 +50%"""
    return 1 + PRICEY_UP * ccount("pricey")


def reroll_cost():
    return int(REROLL_BASE * REROLL_UP ** s.get("reroll_n", 0) * price_mult() + 0.5)


def boost_cost():
    return int(BOOST_BASE * BOOST_UP ** s.get("boost_n", 0) * price_mult() + 0.5)


def curse_reroll_cost():
    return int(CREROLL_BASE * CREROLL_UP ** s.get("creroll_n", 0) * price_mult() + 0.5)


def curse_skip_cost():
    return int(CSKIP_BASE * CSKIP_UP ** s.get("cskip_n", 0) * price_mult() + 0.5)


def spend_gold(n):
    """골드 사용 (저주 '피의 돈': 쓸 때마다 최대 체력 감소)"""
    s.gold -= n
    lost = lose_max_hp(BLOOD_MAX * ccount("blood"))
    s.shop_msg = f"🩸 피의 돈! 최대 체력 -{lost}" if lost else None
    return lost


def boostable(k):
    """강화로 효과가 2배가 되는 선택지인지 (처음 얻는 사용 능력은 제외)"""
    if k in SPECIALS:                     # 특별 보상(랜덤 훈련·벼락부자·정화)은 강화되지 않음
        return False
    return ABILITIES[k]["kind"] == "passive" or lv_of(k) > 0


def gain_boosted(k):
    """강화된 선택지: 증가 효과 2배 = 두 단계 얻기 (더 강해지지 않으면 한 단계에서 멈춤)"""
    name = gain(k)
    if boostable(k) and not is_maxed(k):
        gain(k)
    return name


def gain(k):
    """능력 하나 얻기 (이미 있으면 강화). 얻은 이름을 돌려줌"""
    a = ABILITIES[k]
    if k in s.ab_lv:
        s.ab_lv[k] += 1
        name = a.get("up_name", a["name"])
    else:
        s.abilities.append(k)
        s.ab_lv[k] = 1
        name = a["name"]
    if k == "stamina":
        s.my_max += stamina_gain()
    return f"{a['icon']} {name}"


# 이전 버전 세션이면 새로 시작
NEED_KEYS = ["level", "ab_lv", "endless", "sel", "swap_from", "throw_pending", "queue", "my_delta"]
if "best" not in s:
    s.best = 0                            # (예전 버전 값, 지금은 리더보드 1등 기록을 최고기록으로 씀)
    s.new_record = False
if "rec_step" not in s:
    s.rec_step, s.over_reason, s.my_record, s.confirm_quit = "ask", "lose", None, False
    s.quit_cleared = None
if "fx_icons" not in s:
    s.fx_icons = []
if "ambi_used" not in s:
    s.ambi_used = False
if "classic" not in s:
    s.classic, s.menu_classic = False, False   # 클래식 모드 게임인지 / 처음 화면에서 고른 모드
if "relics" not in s:
    s.relics, s.shop_reroll_n, s.shop_pending, s.shop_offer, s.shop_bought = {}, 0, False, [], []
if "lv_down" not in s:
    s.lv_down, s.my_shield, s.opp_shield = {}, 0, 0
    s.sniped, s.halluc_on, s.confused = set(), False, False
if "gold" not in s:
    s.gold, s.gold_gain, s.reroll_n, s.boost_n, s.offer_boost = 0, 0, 0, 0, False
if "curses" not in s:
    s.curses, s.curse_offer, s.pile_used = {}, [], False
if "turn" not in s:
    s.turn = 1                            # 하던 게임은 그대로 두고 턴 수만 새로 셈
if any(key not in s for key in NEED_KEYS) or (s.balls and not isinstance(s.balls[0], dict)):
    reset_game()
# 없어진 능력·눈덩이 정리 (쿠키 드롭, 쿠키)
if any(k not in ABILITIES for k in s.abilities):
    keep = [i for i, k in enumerate(s.abilities) if k in ABILITIES]
    s.cd = [s.cd[i] for i in keep]
    s.abilities = [s.abilities[i] for i in keep]
    s.ab_lv = {k: v for k, v in s.ab_lv.items() if k in ABILITIES}
    s.active, s.mode, s.mode_idx, s.sel = set(), None, None, []
if any(b["t"] == "cookie" for b in s.balls):
    s.balls = [draw_ball() if b["t"] == "cookie" else b for b in s.balls]

# ---------------------------------------------------------------- 리더보드 (기록 저장)
# 저장 위치 2가지 (자동 선택)
#   1) 구글 스프레드시트: .streamlit/secrets.toml 에 [gcp_service_account] 와 [leaderboard] sheet_id 가 있으면 사용
#      (requirements.txt 에 gspread 추가 필요). 앱을 다시 배포해도 기록이 유지됨
#   2) 그 외: 앱 폴더의 leaderboard.json 파일 (설정 없이 바로 동작, 대신 서버가 재시작·재배포되면 지워질 수 있음)
BOARD_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "leaderboard.json")
BOARD_HEADER = ["닉네임", "클리어 레벨", "무한모드", "날짜", "모드"]
NAME_MAX = 20
KST = timezone(timedelta(hours=9))


BOARD_TTL = 90                            # 기록을 다시 불러오는 간격(초)
NEW_BOARD_FROM = "2026-12-24 14:00"       # '모드' 칸이 없는 예전 기록: 이 시각 이후는 듀얼, 그 전은 클래식
DUAL, CLASSIC = "듀얼", "클래식"


def row_mode(r):
    """기록의 모드 (예전 기록은 등록 시각으로 판단)"""
    m = r.get("모드", "")
    if m in (DUAL, CLASSIC):
        return m
    return DUAL if r.get("날짜", "") >= NEW_BOARD_FROM else CLASSIC


def split_board(rows):
    """기록을 (듀얼 리더보드, 클래식 리더보드)로 나눔"""
    return ([r for r in rows if row_mode(r) == DUAL], [r for r in rows if row_mode(r) == CLASSIC])


def board_of(rows, mode):
    """한 모드의 기록만"""
    return [r for r in rows if row_mode(r) == mode]


def game_mode():
    """지금 게임(또는 처음 화면에서 고른) 모드"""
    on_title = s.get("screen", "title") != "game"
    return CLASSIC if (s.get("menu_classic") if on_title else s.get("classic")) else DUAL


def _sheet_conf():
    """구글 시트 설정 (키 정보, 시트 ID). 설정이 없으면 None"""
    try:
        if "gcp_service_account" not in st.secrets or "leaderboard" not in st.secrets:
            return None
        return dict(st.secrets["gcp_service_account"]), st.secrets["leaderboard"]["sheet_id"]
    except Exception:                     # secrets.toml 자체가 없을 때
        return None


@st.cache_resource(show_spinner=False)
def _store():
    """서버 전체가 함께 쓰는 리더보드 보관함 (시트 연결은 한 번만 하고, 기록은 여기 저장해 둠)"""
    return {"ws": None, "rows": None, "t": 0.0, "tried": 0.0, "busy": False, "err": None,
            "lock": threading.Lock()}


def _sheet(conf):
    """구글 시트 워크시트 (처음 한 번만 로그인·연결하고 그 뒤로는 재사용)"""
    box = _store()
    if box["ws"] is None:
        import gspread                    # 구글 시트를 쓸 때만 필요
        gc = gspread.service_account_from_dict(
            conf[0], scopes=["https://www.googleapis.com/auth/spreadsheets"])
        ws = gc.open_by_key(conf[1]).sheet1
        head = ws.row_values(1)
        if not head:                      # 빈 시트면 머리글 줄부터
            ws.append_row(BOARD_HEADER)
        elif "모드" not in head:          # 예전 시트: '모드' 칸 머리글 추가
            ws.update_cell(1, len(head) + 1, "모드")
        box["ws"] = ws
    return box["ws"]


def _fetch_rows(conf):
    """시트(또는 파일)에서 기록을 읽어 정리. st 함수를 쓰지 않아서 백그라운드에서도 실행 가능"""
    if conf is not None:
        rows = _sheet(conf).get_all_records()
    else:
        try:
            with open(BOARD_FILE, encoding="utf-8") as f:
                rows = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            rows = []
    out = []
    for r in rows:
        try:
            out.append({"닉네임": str(r["닉네임"]), "클리어 레벨": int(r["클리어 레벨"]),
                        "무한모드": str(r.get("무한모드", "")), "날짜": str(r.get("날짜", "")),
                        "모드": str(r.get("모드", ""))})
        except (KeyError, ValueError, TypeError):
            continue                      # 형식이 틀린 줄은 건너뜀
    return out


def _refresh(conf):
    box = _store()
    box["tried"] = time.time()
    try:
        rows = _fetch_rows(conf)
        with box["lock"]:
            box["rows"], box["t"], box["err"] = rows, time.time(), None
    except Exception as e:
        box["err"] = e
        box["ws"] = None                  # 연결이 끊겼을 수 있으니 다음에 다시 연결
        if box["rows"] is None:
            raise
    finally:
        box["busy"] = False


def load_board(wait=True):
    """기록 목록: [{"닉네임", "클리어 레벨", "무한모드", "날짜"}, ...]
    wait=False: 게임 화면용. 가지고 있는 기록을 바로 돌려주고, 오래됐으면 뒤에서 몰래 새로 불러옴
    (구글 시트를 기다리느라 게임이 멈추지 않게). 아직 하나도 없으면 None"""
    box = _store()
    fresh = box["rows"] is not None and time.time() - box["t"] < BOARD_TTL
    if fresh:
        return list(box["rows"])
    if not wait and box["err"] is not None and time.time() - box["tried"] < BOARD_TTL:
        return list(box["rows"]) if box["rows"] is not None else None   # 실패 직후엔 잠시 쉼
    conf = _sheet_conf()
    if wait:
        if box["busy"] and box["rows"] is not None:
            return list(box["rows"])      # 이미 뒤에서 불러오는 중이면 기다리지 않음
        box["busy"] = True
        _refresh(conf)
        return list(box["rows"] or [])
    if not box["busy"]:
        box["busy"] = True
        threading.Thread(target=_refresh, args=(conf,), daemon=True).start()
    return list(box["rows"]) if box["rows"] is not None else None


def clean_name(name):
    """닉네임 정리: 앞뒤 공백·줄바꿈 제거, 20자 제한, 시트 수식으로 읽히지 않게"""
    name = " ".join(name.split())[:NAME_MAX]
    if name[:1] in ("=", "+", "-", "@"):
        name = "'" + name[:NAME_MAX - 1]
    return name


def board_error(e):
    """구글 시트 오류를 원인과 해결 방법이 보이는 문장으로"""
    name = type(e).__name__
    detail = str(e).strip()
    cause = e.__cause__ or e.__context__   # gspread는 403을 내용 없는 PermissionError로 감싸요
    if cause is not None and str(cause).strip():
        detail = (detail + " " + str(cause).strip()).strip()
    if name == "SpreadsheetNotFound":
        hint = ("시트를 찾지 못했어요. Secrets의 sheet_id가 시트 주소의 /d/ 와 /edit 사이 글자와 "
                "똑같은지, 그 시트를 서비스 계정 이메일과 '편집자'로 공유했는지 확인해 주세요.")
    elif "has not been used" in detail or "SERVICE_DISABLED" in detail or "it is disabled" in detail:
        hint = ("Google Sheets API가 꺼져 있어요. Google Cloud 콘솔에서 이 프로젝트의 "
                "'Google Sheets API'를 '사용'으로 켠 뒤 몇 분 기다렸다가 다시 시도해 주세요.")
    elif "not supported for this document" in detail:
        hint = ("이 파일은 엑셀(.xlsx) 파일이라 쓸 수 없어요. 구글 드라이브에서 '새로 만들기 → "
                "Google 스프레드시트'로 만든 시트를 써 주세요.")
    elif name == "PermissionError" or "PERMISSION_DENIED" in detail or "403" in detail:
        hint = "권한이 없어요. 시트를 서비스 계정 이메일과 '편집자'로 공유했는지 확인해 주세요."
    elif name == "ModuleNotFoundError":
        hint = "gspread가 설치되지 않았어요. requirements.txt에 gspread>=6 줄이 있는지 확인해 주세요."
    elif "private key" in detail.lower() or "PEM" in detail or "deserialize" in detail:
        hint = "Secrets의 private_key 값이 잘못 붙여 넣어졌어요. 줄바꿈(\\n)까지 그대로 들어갔는지 확인해 주세요."
    else:
        hint = "아래 오류 내용을 알려 주세요."
    return f"{hint}\n\n오류 내용: {name}" + (f" — {detail[:400]}" if detail else "")


def save_record(name, level, endless):
    entry = {"닉네임": name, "클리어 레벨": level, "무한모드": "O" if endless else "",
             "날짜": datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
             "모드": CLASSIC if is_classic() else DUAL}
    conf = _sheet_conf()
    box = _store()
    if conf is not None:
        try:
            _sheet(conf).append_row([entry[h] for h in BOARD_HEADER], value_input_option="RAW")
        except Exception:
            box["ws"] = None              # 연결이 오래돼 끊겼으면 한 번 다시 연결해서 시도
            _sheet(conf).append_row([entry[h] for h in BOARD_HEADER], value_input_option="RAW")
    else:
        rows = _fetch_rows(None)
        rows.append(entry)
        with open(BOARD_FILE, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, indent=1)
    # 다시 불러오지 않고 가지고 있는 목록에 바로 추가 (리더보드에 곧바로 보이게)
    with box["lock"]:
        if box["rows"] is not None:
            box["rows"] = box["rows"] + [entry]
        else:
            box["t"] = 0.0
    return entry


def ranked(rows):
    """클리어 레벨 높은 순, 같으면 먼저 등록한 순"""
    return sorted(rows, key=lambda r: (-r["클리어 레벨"], r["날짜"]))


def show_board(mode, mine=None, top=50):
    """리더보드 표 (mode: 듀얼 / 클래식). mine: 방금 등록한 기록 (순위를 따로 알려줌)"""
    try:
        rows = ranked(board_of(load_board(), mode))
    except Exception as e:
        st.error("기록을 불러오지 못했어요. " + board_error(e))
        return
    if mine is not None:
        rank = next((i + 1 for i, r in enumerate(rows)
                     if r["닉네임"] == mine["닉네임"] and r["날짜"] == mine["날짜"]
                     and r["클리어 레벨"] == mine["클리어 레벨"]), None)
        if rank:
            st.success(f"🏅 {mine['닉네임']} 님은 {mode} 리더보드 전체 {len(rows)}명 중 {rank}위예요!")
    if not rows:
        st.info("아직 등록된 기록이 없어요. 첫 기록의 주인공이 되어 보세요!")
        return
    medal = {1: "🥇", 2: "🥈", 3: "🥉"}
    table = [{"순위": f"{medal.get(i, '')} {i}".strip(), "닉네임": r["닉네임"],
              "클리어 레벨": r["클리어 레벨"],
              "클리어 여부": "✅ 클리어" if r["클리어 레벨"] >= FINAL_LEVEL else "-",
              "무한모드": r["무한모드"], "날짜": r["날짜"]}
             for i, r in enumerate(rows[:top], start=1)]
    # 50위까지 표 안에서 스크롤하지 않고 한 번에 보이도록 높이를 줄 수에 맞춤
    st.dataframe(table, hide_index=True, use_container_width=True, height=38 + 35 * len(table) + 14)


SIDE_BOARD_CSS = """
<style>
.lb-side { position: fixed; top: 5.5rem; right: 1.5rem; width: 12.5rem; z-index: 50;
    padding: 0.8rem 0.9rem 0.6rem; border-radius: 14px;
    background: rgba(120, 170, 220, 0.10); border: 1px solid rgba(120, 170, 220, 0.45);
    backdrop-filter: blur(4px); font-size: 0.9rem;
    max-height: calc(100vh - 7rem); overflow-y: auto; }
.lb-side h4 { margin: 0 0 0.5rem; padding: 0; font-size: 1.05rem; }
.lb-side table { width: 100%; border-collapse: collapse; }
.lb-side table, .lb-side tr, .lb-side td { border: none !important; background: transparent !important; }
.lb-side td { padding: 0.28rem 0.2rem; border-top: 1px solid rgba(128, 128, 128, 0.18) !important;
    white-space: nowrap; }
.lb-side td.r { width: 2.1rem; text-align: center; }
.lb-side td.n { max-width: 5.6rem; overflow: hidden; text-overflow: ellipsis; }
.lb-side td.l { text-align: right; font-weight: 600; }
.lb-side .empty { opacity: 0.7; font-size: 0.85rem; }
/* 오른쪽 빈 공간이 충분한 넓은 화면에서만 보여줌 (게임 화면을 가리지 않게) */
@media (max-width: 1499px) { .lb-side { display: none; } }
</style>
"""


def side_board(top=50):
    """게임 화면 오른쪽 빈 공간에 고정되는 작은 리더보드 (50위까지, 길면 패널 안에서 스크롤)"""
    from html import escape
    try:
        rows = load_board(wait=False)         # 기다리지 않음: 게임이 멈추지 않게
    except Exception:
        return                                # 불러오지 못하면 조용히 생략 (게임 진행이 우선)
    medal = {1: "🥇", 2: "🥈", 3: "🥉"}

    def panel(part, cls, title):
        if part is None:
            inner = '<div class="empty">기록을 불러오는 중…</div>'
        elif part:
            body = "".join(
                f'<tr><td class="r">{medal.get(i, i)}</td>'
                f'<td class="n" title="{escape(r["닉네임"])}">{escape(r["닉네임"])}</td>'
                f'<td class="l">{"✅ " if r["클리어 레벨"] >= FINAL_LEVEL else ""}'
                f'Lv.{r["클리어 레벨"]}{" ♾️" if r["무한모드"] else ""}</td></tr>'
                for i, r in enumerate(ranked(part)[:top], start=1))
            inner = f"<table>{body}</table>"
        else:
            inner = '<div class="empty">아직 등록된 기록이 없어요.</div>'
        return f'<div class="lb-side {cls}"><h4>🏆 {title}</h4>{inner}</div>'

    mode = game_mode()                        # 게임 중에는 지금 모드의 리더보드만
    mine = board_of(rows, mode) if rows is not None else None
    st.markdown(SIDE_BOARD_CSS + panel(mine, "new", f"{mode} 리더보드"), unsafe_allow_html=True)


def record_best():
    """최고기록 = 리더보드 1등의 클리어 레벨 (이번 판에서 이미 넘었으면 이번 판 기록)
    리더보드를 아직 불러오지 못했으면 None"""
    try:
        rows = load_board(wait=False)
    except Exception:
        rows = None
    run = s.get("run_best", 0)
    if rows is None:
        return run or None
    top = max((r["클리어 레벨"] for r in board_of(rows, game_mode())), default=0)   # 지금 모드 리더보드 1등
    return max(top, run)


def gold_note():
    """클리어 메시지 뒤에 붙는 골드 보상 문구 (+ 원한으로 줄어든 최대 체력)"""
    out = f" 💰 +{s.gold_gain:,}골드" if s.get("gold_gain") else ""
    if s.get("grudge_msg"):
        out += f" · {s.grudge_msg}"
    return out


GOLD_CSS = """
<style>
/* 왼쪽 칸: 골드 → (무한모드) 저주, 위아래로 */
.left-col { position: fixed; top: 5.5rem; left: calc(300px + 1.2rem); width: 13rem; z-index: 50;
    display: flex; flex-direction: column; gap: 0.6rem; }
[data-testid="stAppViewContainer"]:has([data-testid="stSidebar"][data-collapsed="true"]) .left-col {
    left: 1.5rem; }
.gold-side { padding: 0.8rem 0.9rem; border-radius: 14px; background: rgba(255, 193, 7, 0.12);
    border: 1px solid rgba(255, 179, 0, 0.55); backdrop-filter: blur(4px); }
.curse-side { padding: 0.8rem 0.9rem; border-radius: 14px; background: rgba(106, 27, 154, 0.08);
    border: 1px solid rgba(106, 27, 154, 0.40); backdrop-filter: blur(4px); }
.shop-side { padding: 0.8rem 0.9rem; border-radius: 14px; background: rgba(0, 150, 136, 0.08);
    border: 1px solid rgba(0, 150, 136, 0.40); backdrop-filter: blur(4px); }
.shop-side h4 { margin: 0 0 0.35rem; padding: 0; font-size: 1.05rem; color: #2e6b66; }
.shop-side div { font-size: 0.9rem; font-weight: 700; color: #4f9a93; line-height: 1.6; white-space: nowrap; }
.curse-side h4 { margin: 0 0 0.35rem; padding: 0; font-size: 1.05rem; color: #6a4a8a; }
.curse-side div { font-size: 0.9rem; font-weight: 700; color: #8a68b0; line-height: 1.6; white-space: nowrap; }
.gold-side h4 { margin: 0 0 0.3rem; padding: 0; font-size: 1.05rem; }
.gold-side .amt { font-size: 1.6rem; font-weight: 900; color: #b26a00; line-height: 1.2; }
.gold-side .note { font-size: 0.78rem; opacity: 0.75; margin-top: 0.3rem; }
.gold-inline { display: none; font-weight: 800; color: #b26a00; }
/* 좁은 화면: 왼쪽 패널 대신 제목 아래에 한 줄로 */
@media (max-width: 1499px) { .left-col { display: none; } .gold-inline { display: block; } }
</style>
"""


def gold_panel():
    """게임 화면 왼쪽 빈 공간에 고정되는 나의 골드"""
    if is_classic():                          # 클래식 모드: 골드·저주·상점 칸 없음
        return
    curse_html, curse_inline = "", ""
    if s.endless:                             # 무한모드: 골드 아래 저주 칸 (가진 저주 수, 다음 저주까지)
        lv = s.level + (1 if s.phase in ("clear", "curse", "purify", "victory", "shop") else 0)   # 지금 싸우는(다음) 레벨
        left = next_curse_level(lv) - lv + 1
        n = sum(s.get("curses", {}).values())
        nxt = "이번 라운드 처치시 저주" if left == 1 else f"다음 저주까지 {left}라운드"
        curse_html = (f'<div class="curse-side"><h4>😈 저주</h4>'
                      f'<div>현재 저주의 개수 : {n}</div><div>{nxt}</div></div>')
        curse_inline = f" · 😈 저주 {n}개 · {nxt}"
        shop_left = next_shop_level(lv) - lv + 1           # 1이면 이번 라운드 처치시 상점
        curse_html += (f'<div class="shop-side"><h4>🛒 상점</h4>'
                       f'<div>상점 등장까지 {shop_left}라운드 남음</div></div>')
        curse_inline += f" · 🛒 상점 등장까지 {shop_left}라운드 남음"
    st.markdown(GOLD_CSS + f'<div class="left-col"><div class="gold-side"><h4>💰 나의 골드</h4>'
                f'<div class="amt">{s.gold:,}</div></div>{curse_html}</div>'
                f'<div class="gold-inline">💰 나의 골드: {s.gold:,}{curse_inline}</div>',
                unsafe_allow_html=True)


def board_screen():
    st.markdown(TITLE_CSS, unsafe_allow_html=True)
    st.markdown('<div class="tt-title" style="font-size:3rem;text-align:left">🏆 리더보드</div>',
                unsafe_allow_html=True)
    st.caption("클리어한 레벨이 높은 순서예요. 같으면 먼저 등록한 기록이 위에 있어요.")
    first = game_mode()
    for mode in (first, CLASSIC if first == DUAL else DUAL):    # 고른 모드 먼저
        st.subheader(f"🏆 {mode} 리더보드")
        show_board(mode)


# ---------------------------------------------------------------- 시작 화면
TITLE_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Black+Han+Sans&display=swap');
.tt-hero { text-align: center; padding: 8px 0 4px; word-break: keep-all; }
.tt-eyebrow { font-size: 1rem; font-weight: 700; letter-spacing: 0.18em; color: #12263F; }
.tt-title { font-family: 'Black Han Sans', sans-serif; font-size: 5.2rem; line-height: 1.1;
            color: #1565C0; margin: 4px 0; }
.tt-tag { font-size: 1.6rem; font-weight: 800; color: #1E88E5; }
.tt-balls { display: flex; justify-content: center; align-items: flex-end; gap: 22px; margin: 28px 0 34px; }
.tt-ball { width: 150px; height: 165px; box-sizing: border-box; border-radius: 18px; border: 6px solid;
           background: #fff; display: flex; flex-direction: column; align-items: center;
           justify-content: center; gap: 6px; }
.tt-ball .n { font-family: 'Black Han Sans', sans-serif; font-size: 4.2rem; line-height: 1; color: #12263F; }
.tt-ball .l { font-size: 0.9rem; font-weight: 700; }
.tt-steps { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; margin: 22px 0 6px;
            word-break: keep-all; }
.tt-step { background: #EAF3FA; border-radius: 16px; padding: 18px 18px 20px; }
.tt-step .num { width: 38px; height: 38px; border-radius: 50%; background: #12263F; color: #fff;
                font-family: 'Black Han Sans', sans-serif; font-size: 1.3rem; display: flex;
                align-items: center; justify-content: center; }
.tt-step .h { font-size: 1.35rem; font-weight: 900; color: #12263F; margin: 10px 0 4px; }
.tt-step .d { font-size: 0.98rem; line-height: 1.55; color: #2E4560; }
.tt-best { text-align: center; font-size: 1.15rem; font-weight: 800; color: #12263F;
           background: #FFF8E1; border-radius: 14px; padding: 14px; margin: 10px 0 4px; }
[class*="st-key-bigbtn_"] button { height: 60px; border-radius: 8px; }
[class*="st-key-bigbtn_"] button p { font-size: 1.25rem; font-weight: 800; }
@media (max-width: 640px) {
  .tt-title { font-size: 3.4rem; }
  .tt-steps { grid-template-columns: minmax(0, 1fr); }
  .tt-ball { width: 100px; height: 120px; }
  .tt-ball .n { font-size: 3rem; }
}
</style>
"""


def title_screen():
    """게임 시작 전 첫 화면"""
    st.markdown(TITLE_CSS, unsafe_allow_html=True)
    st.markdown(
        '<div class="tt-hero">'
        '<div class="tt-eyebrow">운과 기억력의 한 판 승부</div>'
        + ('<div class="tt-title" style="font-size:4.2rem">랜덤 눈싸움 : 클래식</div>' if s.get("menu_classic")
           else '<div class="tt-title">랜덤 눈싸움</div>') +
        '<div class="tt-tag">섞고, 고르고, 던져라!</div>'
        '<div class="tt-balls">'
        '<div class="tt-ball" style="border-color:#E53935;transform:rotate(-4deg)">'
        '<div class="n">9</div><div class="l" style="color:#C62828">내가 고른 눈덩이</div></div>'
        '<div class="tt-ball" style="border-color:#90A4AE;background:#F4F8FB;height:185px">'
        '<div class="n" style="color:#90A4AE">?</div><div class="l" style="color:#546E7A">피해는 비밀!</div></div>'
        '<div class="tt-ball" style="border-color:#1E88E5;transform:rotate(4deg)">'
        '<div class="n">5</div><div class="l" style="color:#1565C0">상대가 고른 눈덩이</div></div>'
        '</div></div>',
        unsafe_allow_html=True,
    )

    if record_best():
        st.markdown(f'<div class="tt-best">🏆 최고기록 갱신에 도전해보세요!</div>',
                    unsafe_allow_html=True)

    # 게임 시작: 항상 레벨 1부터 새로 시작 (고른 모드로)
    classic = bool(s.get("menu_classic"))
    if st.button("🎮 게임 시작 : 클래식" if classic else "🎮 게임 시작 : 듀얼", key="bigbtn_start",
                 use_container_width=True, type="primary"):
        s.classic = classic
        reset_game()
        s.screen = "game"
        st.rerun()
    # 모드 전환: 듀얼(저주·골드·상점·유물) ↔ 클래식(골드가 생기기 전 버전)
    if st.button("🔁 듀얼 모드로 전환" if classic else "🔁 클래식 모드로 전환", key="bigbtn_mode",
                 use_container_width=True):
        s.menu_classic = not classic
        st.rerun()

    st.markdown(
        '<div class="tt-steps">'
        '<div class="tt-step"><div class="num">1</div><div class="h">섞기</div>'
        '<div class="d">눈덩이 3개의 피해량을<br>잘 봐 두고 섞어요</div></div>'
        '<div class="tt-step"><div class="num">2</div><div class="h">고르기</div>'
        '<div class="d">섞인 눈덩이 중 하나를 골라요<br>남은 건 상대의 몫!</div></div>'
        '<div class="tt-step"><div class="num">3</div><div class="h">던지기</div>'
        '<div class="d">상대 HP를 먼저 0으로 만들면<br>레벨 클리어!</div></div>'
        '</div>',
        unsafe_allow_html=True,
    )
    st.caption(f"레벨을 깰 때마다 능력을 하나씩 얻어요. 레벨 {FINAL_LEVEL}를 클리어하면 무한모드에 도전할 수 있어요.")


# ---------------------------------------------------------------- 능력 도감
DEX_CSS = """
<style>
.dx-head { font-family: 'Black Han Sans', sans-serif; font-size: 3rem; color: #1565C0; margin: 0 0 4px; }
.dx-sub { color: #546E7A; font-weight: 600; margin-bottom: 18px; }
.dx-sec { font-size: 1.5rem; font-weight: 900; color: #12263F; margin: 26px 0 12px; }
/* 게임 화면과 같은 크기: 본문 폭에서 한 줄에 3장, 카드 모양도 게임 카드(ab-card)와 같게 */
.dx-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px;
           word-break: keep-all; }
.dx-card { min-height: 250px; box-sizing: border-box; border-radius: 14px; border: 5px solid #b0bec5;
           background: #fff; padding: 12px; text-align: center; display: flex; flex-direction: column;
           align-items: center; justify-content: center; }
.dx-card.still { min-height: 210px; }
.dx-card.passive { border-color: #43a047; } .dx-card.passive .tag { color: #43a047; }
.dx-card.act { border-color: #fb8c00; } .dx-card.act .tag { color: #fb8c00; }
.dx-card.rnd { border-color: #fbc02d; background: #fffde7; } .dx-card.rnd .tag { color: #f9a825; }
.dx-card.upg { border-color: #8e24aa; background: #f3e5f5; } .dx-card.upg .tag { color: #8e24aa; }
.dx-card.ready { border-color: #43a047; } .dx-card.ready .tag { color: #43a047; }
.dx-card.curse { border-color: #4a148c; background: #ede7f6; } .dx-card.curse .tag { color: #c62828; }
.dx-card .icon { font-size: 2.6rem; line-height: 1.1; }
.dx-card .name { font-size: 1.4rem; font-weight: 800; color: #000; margin-top: 6px; }
.dx-card .tag { font-size: 0.95rem; font-weight: 700; margin: 4px 0 8px; }
.dx-card .desc { font-size: 1rem; font-weight: 600; color: #000; }
.dx-card .up { width: 100%; box-sizing: border-box; margin-top: 10px; padding: 6px 8px; border-radius: 10px;
               background: #E8F5E9; color: #1B5E20; font-size: 0.85rem; font-weight: 600; line-height: 1.45; }
.dx-card .up b { display: block; }
.dx-lbl { font-size: 0.85rem; font-weight: 800; color: #546E7A; text-align: center; margin-bottom: 6px; }
.dx-cast { margin-bottom: 18px; }
@media (max-width: 640px) { .dx-grid { grid-template-columns: minmax(0, 1fr); } }
</style>
"""


def _br(t):
    return t.replace("\n", "<br>")


def _dx(cls, icon, name, tag, desc, extra=""):
    return (f'<div class="dx-card {cls}"><div class="icon">{icon}</div>'
            f'<div class="name">{name}</div><div class="tag">[{tag}]</div>'
            f'<div class="desc">{_br(desc)}</div>{extra}</div>')


def dex_relic(k):
    """도감 유물 카드 (테두리 = 등급 색)"""
    r = RELICS[k]
    color = GRADES[r["grade"]][1]
    return (f'<div class="dx-card" style="border-color:{color};"><div class="icon">{r["icon"]}</div>'
            f'<div class="name">{r["name"]}</div>'
            f'<div class="tag" style="color:{color};">[유물 / {r["grade"]} / {r["price"]:,}골드]</div>'
            f'<div class="desc">{_br(r["desc"])}</div></div>')


def dex_card(k):
    """처음 얻을 때 카드 (상시 능력은 '다시 얻으면' 안내 포함)"""
    a = ABILITIES[k]
    if a["kind"] == "passive":
        return _dx("passive", a["icon"], a["name"], kind_tag(k), desc_of(k, 1),
                   '<div class="up"><b>다시 얻으면</b>효과가 더해져요</div>')
    return _dx("act", a["icon"], a["name"], kind_tag(k), desc_of(k, 1))


def dex_up_card(k):
    """강화 카드 (이미 가진 능력을 다시 얻을 때 나오는 보라색 카드)"""
    a = ABILITIES[k]
    return _dx("upg", a["icon"], a["up_name"], "강화", up_desc_of(k, 1))


def dex_cast_pair(k):
    """시전 모습: 게임 중 능력 카드 강화 전 → 강화 카드 → 1단계 강화 후 (한 줄에 3장)"""
    a = ABILITIES[k]
    card = lambda lv: _dx("ready still", a["icon"], a["name"], "클릭으로 사용 가능", desc_of(k, lv))
    return ('<div class="dx-grid dx-cast">'
            f'<div><div class="dx-lbl">강화 전</div>{card(1)}</div>'
            f'<div><div class="dx-lbl">강화 카드</div>{dex_up_card(k)}</div>'
            f'<div><div class="dx-lbl">1단계 강화 후</div>{card(2)}</div>'
            '</div>')


def dex_screen():
    """모든 능력의 설명을 보여주는 도감"""
    st.markdown(TITLE_CSS + DEX_CSS, unsafe_allow_html=True)
    st.markdown('<div class="dx-head">📖 능력 도감</div>'
                '<div class="dx-sub">레벨을 클리어하면 이 중에서 능력을 하나 고를 수 있어요</div>',
                unsafe_allow_html=True)
    passive = [k for k in ABILITIES if ABILITIES[k]["kind"] == "passive"]
    use = [k for k in ABILITIES if ABILITIES[k]["kind"] != "passive"]
    rnd = "".join(_dx("rnd", sp["icon"], sp["name"], "특별", sp["desc"]) for sp in SPECIALS.values())
    st.markdown(
        f'<div class="dx-sec">상시 능력 ({len(passive)})</div>'
        f'<div class="dx-grid">{"".join(dex_card(k) for k in passive)}</div>'
        f'<div class="dx-sec">사용 능력 ({len(use)})</div>'
        f'<div class="dx-grid">{"".join(dex_card(k) for k in use)}</div>'
        f'<div class="dx-sec">사용 능력 강화</div>'
        f'<div class="dx-grid">{"".join(dex_up_card(k) for k in use if "up" in ABILITIES[k])}</div>'
        f'<div class="dx-sec">특별</div><div class="dx-grid">{rnd}</div>'
        f'<div class="dx-sec">저주 ({len(CURSES)})</div>'
        f'<div class="dx-sub">레벨 10, 20, 25, 30, 34 ...을 클리어할 때마다 저주를 하나 골라야 해요</div>'
        f'<div class="dx-grid">{"".join(_dx("curse", c["icon"], c["name"], "저주", curse_desc(k)) for k, c in CURSES.items())}</div>'
        f'<div class="dx-sec">유물 ({len(RELICS)})</div>'
        f'<div class="dx-sub">레벨 10, 20, 30 ...을 클리어할 때마다 상점에서 골드로 살 수 있어요</div>'
        f'<div class="dx-grid">{"".join(dex_relic(k) for k in sorted(RELICS, key=lambda x: (list(GRADES).index(RELICS[x]["grade"]), RELICS[x]["price"])))}</div>'
        f'<div class="dx-sec">시전 모습</div>'
        f'<div class="dx-sub">게임 중 사용 능력 카드가 강화 전과 1단계 강화 후에 어떻게 보이는지 보여줘요</div>'
        f'{"".join(dex_cast_pair(k) for k in use)}',
        unsafe_allow_html=True,
    )


if "screen" not in s:
    s.screen = "title"                    # 처음 접속하면 시작 화면부터
if s.screen in ("title", "dex", "board"):
    with st.sidebar:                      # 시작 화면 사이드 탭: 처음 화면 / 능력 도감 / 리더보드
        if st.button("🏠 처음 화면", key="side_title", use_container_width=True,
                     disabled=s.screen == "title"):
            s.screen = "title"
            st.rerun()
        if st.button("📖 능력 도감", key="side_dex", use_container_width=True,
                     disabled=s.screen == "dex"):
            s.screen = "dex"
            st.rerun()
        if st.button("🏆 리더보드", key="side_board", use_container_width=True,
                     disabled=s.screen == "board"):
            s.screen = "board"
            st.rerun()
    if s.screen == "title":
        title_screen()
    elif s.screen == "dex":
        dex_screen()
    else:
        board_screen()
    st.stop()

# ---------------------------------------------------------------- 화면 상단
st.title("❄️ 랜덤 눈싸움" + (" : 클래식" if is_classic() else ""))
st.caption(f"레벨 {s.level}" + (" · ♾️ 무한모드" if s.endless else "")
           + (f" · 🏆 최고기록 레벨 {record_best()}" if record_best() else ""))
side_board()                                  # 오른쪽 빈 공간 리더보드
gold_panel()                                  # 왼쪽 빈 공간 나의 골드

with st.sidebar:
    if st.button("🏠 처음 화면", key="go_title", use_container_width=True):
        s.screen = "title"                # 처음 화면으로 (다시 시작하면 레벨 1부터)
        st.rerun()
    if s.phase != "lose":                 # 포기: 한 번 더 물어본 뒤 기록 등록 화면으로
        if not s.get("confirm_quit"):
            if st.button("🏳️ 포기", key="quit", use_container_width=True):
                s.confirm_quit = True
                st.rerun()
        else:
            st.warning("정말 포기할까요?")
            q1, q2 = st.columns(2)
            if q1.button("포기", key="quit_yes", use_container_width=True, type="primary"):
                s.confirm_quit = False
                s.queue, s.my_delta, s.opp_delta, s.head_msg = [], 0, 0, None
                s.over_reason = "quit"
                if s.phase in ("clear", "victory", "curse", "purify", "shop"):   # 방금 깬 레벨까지 클리어로 인정
                    s.quit_cleared = s.level
                s.phase = "lose"
                st.rerun()
            if q2.button("계속", key="quit_no", use_container_width=True):
                s.confirm_quit = False
                st.rerun()
    st.header("내 능력")
    st.caption("이미 가진 능력을 다시 얻으면 강화돼요.")
    if not s.abilities:
        st.write("아직 능력이 없어요.")
    for idx, k in enumerate(s.abilities):
        a = ABILITIES[k]
        lv = lv_of(k)
        badge = ""
        if lv > 1:
            badge = f" `강화 {lv - 1}`" if "up" in a else f" `x{lv}`"
        tag = f" `{KIND_LABEL[a['kind']]}`"
        line = f"{a['icon']} **{a['name']}**{badge}{tag}  \n{desc_of(k).replace(chr(10), ' ')}"
        if a["kind"] != "passive":
            line += ("  \n쿨타임 X · 클릭으로 사용 가능" if cd_of(k) < 0 else
                     f"  \n쿨타임 {cd_of(k)}라운드" + (
                         f" · 남은 {s.cd[idx]}라운드" if s.cd[idx] else " · 클릭으로 사용 가능"))
        st.markdown(line)
    if s.get("relics"):
        st.header("내 유물")
        for k, n in s.relics.items():
            r = RELICS[k]
            st.markdown(f"{r['icon']} **{r['name']}**{f' `x{n}`' if n > 1 else ''} `{r['grade']}`  \n"
                        f"{r['desc'].replace(chr(10), ' ')}")
    if s.curses:
        st.header("내 저주")
        for k, n in s.curses.items():
            c = CURSES[k]
            st.markdown(f"{c['icon']} **{c['name']}**{f' `x{n}`' if n > 1 else ''} `저주`  \n"
                        f"{curse_desc(k, n).replace(chr(10), ' ')}")

CARD_CSS = """
<style>
.sb-card {
    height: 150px; border-radius: 14px; border: 5px solid #b0bec5;
    background: #eceff1; display: flex; flex-direction: column;
    align-items: center; justify-content: center; position: relative;
}
.sb-card .big { font-size: 2.6rem; font-weight: 800; line-height: 1.1; color: #000; }
.sb-card .tag { font-size: 0.95rem; font-weight: 700; margin-top: 4px; }
.sb-card.flip { animation: sbflip 0.8s ease; background: #fff; }
.sb-card.still { animation: none; }
.sb-card.mine { border-color: #e53935; }
.sb-card.mine .tag { color: #e53935; }
.sb-card.opp { border-color: #1e88e5; }
.sb-card.opp .tag { color: #1e88e5; }
.sb-card.rest .tag { color: #78909c; }
.sb-card.show .tag { color: #78909c; }
/* 이번 라운드의 눈덩이: 얼음덩이는 하늘색, 거대 눈덩이는 보라색 테두리 */
.sb-card.show.ice { border-color: #4fc3f7; } .sb-card.show.ice .tag { color: #039be5; }
.sb-card.show.giant { border-color: #8e24aa; } .sb-card.show.giant .tag { color: #8e24aa; }
.sb-card.show.giant_ice { border-color: #0D47A1; } .sb-card.show.giant_ice .tag { color: #0D47A1; }
.sb-card.show.sel { border-color: #fb8c00; background: #fff3e0; }
.ab-card {
    min-height: 250px; border-radius: 14px; border: 5px solid #b0bec5;
    background: #fff; display: flex; flex-direction: column;
    align-items: center; justify-content: center; text-align: center;
    padding: 12px; animation: sbflip 0.8s ease; margin-bottom: 8px;
}
.ab-card .icon { font-size: 2.6rem; line-height: 1.1; }
.ab-card .name { font-size: 1.4rem; font-weight: 800; color: #000; margin-top: 6px; }
.ab-card .tag { font-size: 0.95rem; font-weight: 700; margin: 4px 0 8px; }
.ab-card .desc { font-size: 1rem; font-weight: 600; color: #000; }
.ab-card .own { font-size: 0.85rem; font-weight: 700; color: #78909c; margin-top: 8px; }
.ab-card.passive { border-color: #43a047; } .ab-card.passive .tag { color: #43a047; }
.ab-card.act { border-color: #fb8c00; } .ab-card.act .tag { color: #fb8c00; }
.ab-card.upg { border-color: #8e24aa; background: #f3e5f5; }
.ab-card.upg .tag { color: #8e24aa; }
.ab-card.rnd { border-color: #fbc02d; background: #fffde7; }
.ab-card.rnd .tag { color: #f9a825; }
.ab-card.dim { opacity: 0.45; }
.ab-card .boost { font-size: 0.9rem; font-weight: 800; color: #e65100; margin-top: 8px;
                  padding: 2px 10px; border-radius: 999px; background: #fff3e0; }
.ab-card.curse { border-color: #4a148c; background: #ede7f6; } .ab-card.curse .tag { color: #c62828; }
.ab-card.curse .own { color: #4a148c; }
/* 사용 가능: 초록 / 적용중: 진한 초록 / 쿨타임: 회색 */
.ab-card.s-ready { border-color: #43a047; } .ab-card.s-ready .tag { color: #43a047; }
.ab-card.s-active { border-color: #1b5e20; background: #e8f5e9; }
.ab-card.s-active .tag { color: #1b5e20; }
.ab-card.s-cool { border-color: #b0bec5; } .ab-card.s-cool .tag { color: #78909c; }
.ab-card.s-off { border-color: #e53935; } .ab-card.s-off .tag { color: #e53935; }
/* 카드 전체가 버튼: 투명한 버튼을 카드 위에 덮어 씌움
   (Streamlit이 버튼 영역을 fit-content 폭으로 잡아서 강제로 카드 크기에 맞춤) */
:is([class*="st-key-abcard_"], [class*="st-key-ballcard_"]) { position: relative; gap: 0; }
:is([class*="st-key-abcard_"], [class*="st-key-ballcard_"]) [data-testid="stElementContainer"]:has(button) {
    position: absolute !important; inset: 0 !important; margin: 0 !important;
    width: 100% !important; height: 100% !important; max-width: none !important;
    z-index: 2;
}
:is([class*="st-key-abcard_"], [class*="st-key-ballcard_"]) [data-testid="stButton"],
:is([class*="st-key-abcard_"], [class*="st-key-ballcard_"]) button {
    width: 100% !important; height: 100% !important; min-height: 0 !important;
}
:is([class*="st-key-abcard_"], [class*="st-key-ballcard_"]) button { opacity: 0; cursor: pointer; }
:is([class*="st-key-abcard_"], [class*="st-key-ballcard_"]) button:disabled { cursor: default; }
:is([class*="st-key-abcard_"], [class*="st-key-ballcard_"]):has(button:not(:disabled)):hover
    :is(.ab-card, .sb-card) { transform: translateY(-3px); transition: transform 0.15s; }
.ab-card.still { animation: none; min-height: 210px; }
/* 섞기 / 던지기: 가로로 긴 직사각형 버튼 */
[class*="st-key-bigbtn_"] button {
    height: 60px; border-radius: 8px;
}
[class*="st-key-bigbtn_"] button p { font-size: 1.25rem; font-weight: 800; }
@keyframes sbflip {
    0%   { transform: rotateY(90deg) scale(0.9); }
    100% { transform: rotateY(0deg) scale(1); }
}
</style>
"""
st.markdown(CARD_CSS, unsafe_allow_html=True)


def ball_text(b):
    """카드 가운데 숫자 (저주 '새벽 안개'·'돌발안개'로 숨겨진 눈덩이는 ?)"""
    return "?" if b.get("fog") else str(b["v"])


def ball_name(b, i):
    if b["t"] == "ice":
        return "얼음덩이"
    if b["t"] == "giant":
        return "거대 눈덩이"
    if b["t"] == "giant_ice":
        return "거대 얼음덩이"
    return f"눈덩이 {i + 1}"


def card_html(i, value=None, who=None, tag=None, extra_cls=""):
    """value가 있으면 뒤집힌(숫자 공개) 카드, who는 'mine' / 'opp' / 'rest' / 'show'"""
    if value is None:
        return (f'<div class="sb-card"><div class="big">❄️</div>'
                f'<div class="tag">눈덩이 {i + 1}</div></div>')
    tag = tag or {"mine": "내가 고른 눈덩이", "opp": "상대가 고른 눈덩이",
                  "show": f"눈덩이 {i + 1}"}.get(who, "아무도 안 고른 눈덩이")
    return (f'<div class="sb-card flip {who} {extra_cls}"><div class="big">{value}</div>'
            f'<div class="tag">{tag}</div></div>')


def _card(cls, icon, name, tag, desc, extra=""):
    return (f'<div class="ab-card {cls}"><div class="icon">{icon}</div>'
            f'<div class="name">{name}</div>'
            f'<div class="tag">[{tag}]</div>'
            f'<div class="desc">{desc.replace(chr(10), "<br>")}</div>{extra}</div>')


def offer_card(k):
    # 레벨 클리어 후 선택 화면 카드: 처음 얻는 능력 / 이미 가진 능력(강화) / 랜덤 훈련
    # 골드로 강화한 선택지는 증가 효과 2배 (처음 얻는 사용 능력은 그대로)
    boost = s.get("offer_boost") and boostable(k)
    mark = '<div class="boost">✨ 효과 2배</div>' if boost else ""
    st_ = 2 if boost else 1
    if k in SPECIALS:
        sp = SPECIALS[k]
        return _card("rnd", sp["icon"], sp["name"], "특별", special_desc(k))
    a = ABILITIES[k]
    cls = "passive" if a["kind"] == "passive" else "act"
    owned = lv_of(k)
    if not owned:                                  # 처음 얻는 능력
        return _card(cls, a["icon"], a["name"], kind_tag(k), desc_of(k, st_), mark)
    if "up" in a:                                  # 강화
        return _card("upg", a["icon"], a["up_name"], "강화", up_desc_of(k, step=st_), mark)
    # 상시 능력: 같은 설명, 효과만 더해짐
    return _card(cls, a["icon"], a["name"], kind_tag(k), desc_of(k, st_), mark)


def curse_card(k):
    """저주 선택 카드"""
    c = CURSES[k]
    if c.get("instant"):                  # 미지의 저주·마녀의 장난: 가질 수 없으니 기본 설명
        return _card("curse", c["icon"], c["name"], "저주", c["desc"])
    return _card("curse", c["icon"], c["name"], "저주", curse_desc(k, ccount(k) + 1, ccount(k)))   # 이미 가졌으면 '전→후' 효과


def use_card(k, state, cd_left):
    """state: 'active'(적용중) / 'ready'(사용 가능) / 'cool'(쿨타임 중) / 'off'(사용 불가)"""
    a = ABILITIES[k]
    tag = {"active": "적용중 · 다시 누르면 취소", "ready": "클릭으로 사용 가능",
           "cool": f"남은 쿨타임 : {cd_left}", "off": "사용 불가"}[state]
    if k == "sacrifice" and s.get("sac_n"):       # 피의 희생: 이번 턴에 쓴 횟수와 늘어난 피해
        tag = f"{s.sac_n}회 사용 · 피해 +{s.sac_n * eff(k)}% · 더 누르면 추가"
    return _card(f"act s-{state} still", a["icon"], a["name"], tag, desc_of(k))


def ability_use_cards(idxs, lock_others=False, blocked=(), frozen=False):
    """능력 카드를 그린다. 카드 자체를 누르면 사용 / 적용중이면 취소.
    lock_others: 적용중이 아닌 카드는 누를 수 없게 함
    blocked: 지금 상황에서 쓸 수 없는 능력(보유 슬롯 번호). 눌린 능력의 번호를 돌려준다."""
    clicked = None
    if s.get("sniped"):                   # 저주 '헤더 저격': 이번 턴 봉인된 능력
        blocked = set(blocked) | (set(s.sniped) & set(idxs))
    if ccount("limit"):                   # 저주 '제약': 이번 턴 사용 수 안내, 다 쓰면 나머지는 사용 불가
        st.caption(f"🔒 제약: 이번 턴에 쓴 능력 {s.get('turn_uses', 0)}/{LIMIT_USES}")
        if limit_reached():
            blocked = set(blocked) | {i for i in idxs if i not in s.active and i != s.mode_idx}
    for row in range(0, len(idxs), 3):
        cols = st.columns(3)
        for c, idx in zip(cols, idxs[row:row + 3]):
            k = s.abilities[idx]
            used = idx in s.active or idx == s.mode_idx   # 선택 중인 능력도 적용중으로 표시
            ready = s.cd[idx] == 0 and not used
            if used:
                state = "active"
            elif not ready:
                state = "cool"
            else:                                         # 쓸 수 있는 차례지만 지금 상황에서 불가
                state = "off" if idx in blocked else "ready"
            with c.container(key=f"abcard_{idx}"):
                st.markdown(use_card(k, state, s.cd[idx]), unsafe_allow_html=True)
                clickable = not frozen and (used or (ready and not lock_others and idx not in blocked))
                if st.button(" ", key=f"use_{idx}", disabled=not clickable):
                    clicked = idx
    return clicked


def rest_idx():
    """아무도 고르지 않은 눈덩이 번호 (없으면 None)"""
    rest = [j for j in range(len(s.balls)) if j not in s.my_idxs and j != s.ai_idx]
    return rest[0] if rest else None


def toggle_post(clicked):
    """'던지기 전' 능력 켜기/끄기 (끄면 쿨타임도 되돌림)"""
    k = s.abilities[clicked]
    if clicked in s.active:
        s.active.discard(clicked)
        s.cd[clicked] = 0
        s.turn_uses = max(0, s.get("turn_uses", 0) - 1)   # 취소하면 사용 횟수도 되돌림
        if k == "swap":                       # 교체 취소: 원래 눈덩이로
            s.my_idxs = [s.swap_from]
            s.swap_from = None
    else:
        s.active.add(clicked)
        use_ability(clicked)
        if k == "swap":                       # 아무도 안 고른 눈덩이와 바꿈
            s.swap_from = s.my_idxs[0]
            s.my_idxs = [rest_idx()]


def bless_mult():
    """눈의 축복을 켜 뒀으면 눈덩이 수치 배율"""
    on = any(s.abilities[i] == "bless" for i in s.active)
    return 1 + eff("bless") // 100 if on else 1


def on_shuffle():
    """섞기 버튼: 섞기 화면일 때 한 번만 동작 (여러 번 눌러도 효과 없음)"""
    if s.phase != "show" or s.mode is not None:
        return
    m = bless_mult()
    if m > 1:                                     # 축복을 눈덩이에 확정 반영
        s.balls = [{**b, "v": b["v"] * m} for b in s.balls]          # 덫 표시는 그대로
        s.active = {i for i in s.active if s.abilities[i] != "bless"}
    random.shuffle(s.balls)
    s.phase = "pick"
    found = []
    for _ in range(rcount("magnifier")):          # 돋보기: 1개마다 50% 확률로 눈덩이 하나 공개
        hidden = [j for j in range(len(s.balls)) if j not in s.detected]
        if hidden and random.random() < MAGNIFIER_P:
            j = random.choice(hidden)
            s.detected.append(j)
            found.append(str(j + 1))
    if found:
        s.radar_msg = f"🔎 돋보기! 눈덩이 {', '.join(found)}의 정보를 알아냈어요."


def on_throw():
    """던지기 버튼: 던지기 화면에서 한 번만 접수 (여러 번 눌러도 효과 없음)"""
    if s.phase == "throw" and not s.throw_pending:
        s.throw_pending = True
        s.queue += resolve_throw()                # 결과를 바로 계산해서 순서대로 쌓아 둠


hp_ph = st.empty()
scene_ph = st.empty()                     # HP 아래 눈싸움 장면 (나 vs 상대)

SCENE_CSS = """
<style>
.sc { position: relative; height: 150px; margin: 4px 0 6px; border-radius: 16px; overflow: hidden;
      background: linear-gradient(#EAF3FA, #EAF3FA 62%, #FFFFFF 62%); }
.sc.s1 { background: linear-gradient(#C9DCEC, #C9DCEC 62%, #EEF4F9 62%); }
.sc.s2 { background: linear-gradient(#9FB8CF, #9FB8CF 62%, #DCE6EF 62%); }
.sc .flake { position: absolute; top: -10px; border-radius: 50%; background: #fff; z-index: 0;
             box-shadow: 0 0 0 1px rgba(144,164,174,0.35); animation-timing-function: linear;
             animation-iteration-count: infinite; }
.sc .f0 { animation-name: sc-fall0; } .sc .f1 { animation-name: sc-fall1; } .sc .f2 { animation-name: sc-fall2; }
@keyframes sc-fall0 { to { transform: translate(8px, 170px); } }
@keyframes sc-fall1 { to { transform: translate(220px, 170px); } }
@keyframes sc-fall2 { to { transform: translate(520px, 170px); } }
.sc .who, .sc .ball, .sc .pop { z-index: 1; }
.sc .who { position: absolute; top: 34px; width: 74px; height: 74px; border-radius: 50%;
           display: flex; align-items: center; justify-content: center; color: #fff;
           font-weight: 900; font-size: 1.05rem; box-shadow: 0 6px 0 rgba(18,38,63,0.12); }
.sc .me { left: 8%; background: #E53935; animation: sc-bob 1.6s ease-in-out infinite; }
.sc .op { right: 8%; background: #1E88E5; animation: sc-bob 1.6s ease-in-out 0.8s infinite; }
/* 빙결: 상대가 네모난 하늘색 얼음 안에 갇힘, 위아래로 흔들리는 동작 멈춤 (맞으면 얼음째 흔들림) */
.sc .op.frozen { animation: none; }
.sc .op .ice { position: absolute; inset: -12px; border-radius: 10px; border: 3px solid #4FC3F7;
               background: rgba(179, 229, 252, 0.55);
               box-shadow: inset 6px 6px 0 rgba(255, 255, 255, 0.55), 0 4px 0 rgba(18, 38, 63, 0.10); }
.sc .ball { position: absolute; top: 52px; width: 26px; height: 26px; opacity: 0; }
.sc .ball i { display: block; width: 26px; height: 26px; border-radius: 50%; background: #fff;
              border: 3px solid #90A4AE; box-sizing: border-box; }
.sc .to-op { animation: sc-to-op 0.5s linear forwards; }
.sc .to-me { animation: sc-to-me 0.5s linear forwards; }
.sc .ball i { animation: sc-arc 0.5s ease-in-out; }
/* 던지는 눈덩이 모양: 얼음은 하늘색, 거대는 큰 원 (작은 원 = 지금 눈덩이 크기 26px) */
.sc .ball.ice i, .sc .ball.giant_ice i { background: #B3E5FC; border-color: #4FC3F7; }
.sc .ball.giant, .sc .ball.giant_ice { top: 43px; width: 44px; height: 44px; }
.sc .ball.giant i, .sc .ball.giant_ice i { width: 44px; height: 44px; border-width: 4px; }
.sc .late, .sc .late i { animation-delay: 0.5s; }
.sc .op.hit { animation: sc-shake 0.4s 0.45s; }
.sc .me.hit { animation: sc-shake 0.4s 0.45s; }
.sc .me.hop { animation: sc-hop 0.5s 0.15s; }
.sc .me.heal, .sc .op.heal { animation: sc-heal 0.8s; }
.sc .op.zap, .sc .me.zap { animation: sc-shake 0.4s; }
.sc .ball.over { top: 6px; }
.sc .op.hit.late { animation: sc-shake 0.4s 0.95s; }
/* 양손잡이: 눈덩이 2개가 차례로 날아가고, 상대는 두 번 맞음 */
.sc .ball.second { margin-top: 14px; }
.sc .second, .sc .second i { animation-delay: 0.25s; }
.sc .op.hit2 { animation: sc-shake 0.3s 0.45s, sc-shake 0.3s 0.75s; }
@keyframes sc-bob { 50% { transform: translateY(-6px); } }
@keyframes sc-to-op { 0% { left: calc(8% + 70px); opacity: 1; } 96% { opacity: 1; }
                      100% { left: calc(92% - 96px); opacity: 0; } }
@keyframes sc-to-me { 0% { left: calc(92% - 96px); opacity: 1; } 96% { opacity: 1; }
                      100% { left: calc(8% + 70px); opacity: 0; } }
@keyframes sc-arc { 50% { transform: translateY(-46px); } }
@keyframes sc-shake { 20% { transform: translateX(-9px); } 40% { transform: translateX(9px); }
                      60% { transform: translateX(-6px); } 80% { transform: translateX(6px); } }
@keyframes sc-hop { 50% { transform: translateY(-34px); } }
@keyframes sc-heal { 50% { box-shadow: 0 0 0 12px rgba(67,160,71,0.35); } }
.sc .skull { position: absolute; top: 42px; font-size: 38px; line-height: 1; opacity: 0; z-index: 3;
             transform: translateX(-50%); animation: sc-skull 1.4s ease-out forwards; pointer-events: none;
             }
.sc .skull.sk-me { left: calc(8% + 37px); } .sc .skull.sk-op { left: calc(92% - 37px); }
@keyframes sc-skull { 0% { opacity: 1; transform: translateX(-50%) scale(0.6); }
                      25% { opacity: 1; transform: translateX(-50%) translateY(-6px) scale(1.1); }
                      100% { opacity: 0; transform: translateX(-50%) translateY(-14px) scale(2.4); } }
.sc .pop { position: absolute; left: 50%; top: 50%; font-size: 39px; line-height: 1; opacity: 0;
           transform: translate(-50%, -50%); animation: sc-pop 1s ease-out forwards; pointer-events: none; }
@keyframes sc-pop { 0% { opacity: 1; transform: translate(-50%, -50%) scale(0.6); }
                    25% { opacity: 1; transform: translate(-50%, -50%) scale(1.1); }
                    100% { opacity: 0; transform: translate(-50%, -50%) scale(2.6); } }
@media (prefers-reduced-motion: reduce) { .sc * { animation: none !important; } .sc .ball, .sc .pop, .sc .flake, .sc .skull { display: none; } }
</style>
"""


def draw_scene(fx=None, ball="snow"):
    """나(빨강) vs 상대(파랑) 눈싸움 장면. fx: 이번에 보여줄 동작
    me: 내가 던져 맞힘 / opp: 상대가 던져 맞음 / dodge: 상대 눈덩이 피함 / reflect: 반사
    zap: 상대가 능력 피해(점화·함정) / heal: 내가 회복"""
    me_cls = {"opp": "hit", "dodge": "hop", "heal": "heal", "hurt": "zap"}.get(fx, "")
    op_cls = {"me": "hit", "me2": "hit2", "reflect": "hit", "zap": "zap"}.get(fx, "")
    frozen = (s.phase in ("show", "pick", "throw")
              and any(s.abilities[i] == "freeze" for i in s.active))   # 빙결이 켜져 있는 동안
    if frozen:
        op_cls += " frozen"
    # ball: 던지는 눈덩이 종류 (snow / ice / giant / giant_ice) → 크기·색
    b = ball or "snow"
    b1, _, b2 = b.partition("|")              # 양손잡이: "snow|ice"처럼 두 개
    balls = {
        "me2": (f'<div class="ball {b1} to-op"><i></i></div>'
                f'<div class="ball {b2 or b1} to-op second"><i></i></div>'),
        "me": f'<div class="ball {b} to-op"><i></i></div>',
        # 빗나감(저주 '적중률 감소'): 상대 위로 날아가 맞지 않음
        "miss": (f'<div class="ball {b1} to-op over"><i></i></div>'
                 + (f'<div class="ball {b2} to-op over second"><i></i></div>' if b2 else "")),
        "opp": f'<div class="ball {b} to-me"><i></i></div>',
        "dodge": f'<div class="ball {b} to-me"><i></i></div>',
        "reflect": f'<div class="ball {b} to-me"><i></i></div><div class="ball {b} to-op late"><i></i></div>',
    }.get(fx, "")
    if fx == "reflect":
        op_cls = "hit late"
    # 방금 사용한 능력이 있으면 가운데에 이모티콘이 커지며 사라지는 이펙트 (한 번만)
    # 이모티콘 이펙트: 화면이 다시 그려져도 시작한 시점부터 이어서 재생 (끝난 건 지움)
    now = time.time()
    s.fx_icons = [p for p in s.get("fx_icons", []) if now - p[1] < POP_TIME]
    for icon, t0 in s.fx_icons:
        balls += f'<div class="pop" style="animation-delay: -{now - t0:.2f}s">{icon}</div>'
    ice = '<span class="ice"></span>' if frozen else ""
    # 사망 모션: 죽은 쪽 위에 해골이 떠서 커지며 사라짐 (화면이 다시 그려져도 이어서 재생)
    death = s.get("death")
    if death and now - death[1] < DEATH_TIME:
        balls += (f'<div class="skull sk-{death[0]}" style="animation-delay: -{now - death[1]:.2f}s">'
                  '💀</div>')
    # 내리는 눈: 평소엔 약하게, 눈보라 1·2단계엔 더 많이, 바람에 왼쪽→오른쪽으로
    stage = storm_stage() if s.phase in ("show", "pick", "throw") else 0
    # (눈 개수, 떨어지는 시간 배율, 왼쪽에서 시작하는 범위%, 눈 크기들)
    count, speed, start, sizes = {0: (14, 1.0, 0, (3, 4, 4, 5, 6)),
                                  1: (60, 0.45, -40, (3, 4, 5, 5, 6)),
                                  2: (120, 0.25, -80, (4, 5, 5, 6, 7))}[stage]
    rng = random.Random(7)                    # 같은 자리에 같은 눈 (화면이 다시 그려져도 이어서 내림)
    flakes = ""
    for _ in range(count):
        size = rng.choice(sizes)
        dur = rng.uniform(4.0, 7.0) * speed
        delay = -((now + rng.uniform(0, 10)) % dur)    # 지금 시각 기준으로 이어서 재생
        left = rng.uniform(start, 100)          # 바람이 셀수록 왼쪽 밖에서부터 날아 들어옴
        flakes += (f'<i class="flake f{stage}" style="left:{left:.1f}%;width:{size}px;height:{size}px;'
                   f'animation-duration:{dur:.2f}s;animation-delay:{delay:.2f}s"></i>')
    # 매번 내용이 조금씩 달라야 같은 동작이 이어져도 애니메이션이 다시 재생됨
    scene_ph.markdown(
        f'{SCENE_CSS}<div class="sc s{stage}" data-n="{time.time()}">{flakes}'
        f'<div class="who me {me_cls}">나</div>'
        f'<div class="who op {op_cls}">상대{ice}</div>{balls}</div>',
        unsafe_allow_html=True,
    )


def hp_row(label, hp, max_hp, color, track, shield=0):
    pct = max(hp, 0) / max(max_hp, 1) * 100
    sh = f' <span style="color:#455a64;">+ 🛡️ {shield:,}</span>' if shield > 0 else ""
    return (
        '<div style="display:flex;align-items:center;margin-bottom:10px;">'
        f'<div style="width:90px;font-weight:700;font-size:1.05rem;color:{color};">{label}</div>'
        f'<div style="flex:1;position:relative;height:34px;border-radius:17px;background:{track};overflow:hidden;">'
        f'<div style="width:{pct}%;height:100%;background:{color};transition:width 0.2s;"></div>'
        '<div style="position:absolute;inset:0;display:flex;align-items:center;'
        'justify-content:center;font-weight:800;font-size:1.15rem;color:#000;">'
        f'{max(hp, 0):,} / {max_hp:,}{sh}</div></div></div>'
    )


def draw_hp():
    # 첫째 줄: 내 HP(빨강), 둘째 줄: 상대 HP(파랑)
    hp_ph.markdown(
        hp_row("내 HP", s.my_hp, s.my_max, "#e53935", "#ffcdd2", s.get("my_shield", 0))
        + hp_row("상대 HP", s.opp_hp, opp_max_hp(s.level), "#1e88e5", "#bbdefb", s.get("opp_shield", 0)),
        unsafe_allow_html=True,
    )


def max_of(who):
    return s.my_max if who == "my" else opp_max_hp(s.level)


def logical_hp(who):
    """실제 체력 = 화면의 HP + 체력 변화량 + 아직 순서를 기다리는 변화"""
    queued = sum(step.get(who, 0) for step in s.queue)
    return s[f"{who}_hp"] + s[f"{who}_delta"] + queued


class Plan:
    """체력 변화와 로그를 순서대로 계획 (실제 체력 기준으로 0~최대 범위 안에서만 변화)"""

    def __init__(self):
        self.hp = {"my": logical_hp("my"), "opp": logical_hp("opp")}
        self.steps = []
        self.my_max = max(0, s.my_max + sum(st_.get("mx", 0) for st_ in s.queue))
        # 보호막: 체력보다 먼저 깎임 (최대 체력과 상관없이 쌓이고, 턴이 끝나면 모두 사라짐)
        self.sh = {w: s.get(f"{w}_shield", 0) + sum(st_.get(f"{w}_sh", 0) for st_ in s.queue)
                   for w in ("my", "opp")}

    def step(self, msg, my=0, opp=0, pause=0.4, fx=None, ball="snow", speed=1.0):
        ch, shc = {}, {}
        if opp < 0 and ccount("revenge"):         # 복수심: 적이 받은 피해 기록 (보호막에 막힌 것 포함)
            s.opp_taken = s.get("opp_taken", 0) + (-opp)
        if my < 0 and ccount("bleed") and s.get("bleed_on"):   # 출혈: 이번 라운드에 이미 체력을 잃었으면 더
            my -= BLEED_HP * ccount("bleed")
            msg = f"{msg} · 🩸 출혈 +{BLEED_HP * ccount('bleed')}"
        before_my = self.hp["my"]
        for who, n in (("my", my), ("opp", opp)):
            shc[who] = 0
            if n < 0 and self.sh[who] > 0:        # 보호막이 먼저 막음
                absorb = min(-n, self.sh[who])
                self.sh[who] -= absorb
                shc[who] = -absorb
                n += absorb
            top = self.my_max if who == "my" else max_of(who)
            new = min(max(self.hp[who] + n, 0), top)
            ch[who] = new - self.hp[who]
            self.hp[who] = new
        mx = 0
        if ch["my"] < 0:
            s.hp_lost_lv = True                   # 저주 '죄책감' 판정: 이번 레벨에 체력을 잃었음
        if ch["my"] < 0 and ccount("shock") and self.my_max > 0:   # 저주 '충격': 최대 체력 감소
            mx = -min(SHOCK_MAX * ccount("shock"), self.my_max)
            self.my_max += mx
            self.hp["my"] = min(self.hp["my"], self.my_max)
            msg = f"{msg} · ⚡ 최대 체력 {mx}"
        self.steps.append({"msg": msg, "my": ch["my"], "opp": ch["opp"], "pause": pause, "fx": fx,
                           "ball": ball, "mx": mx, "my_sh": shc["my"], "opp_sh": shc["opp"],
                           "speed": speed})
        if ch["my"] < 0 and ccount("bleed"):
            s.bleed_on = True                     # 출혈 시작 (이번 라운드 동안)
        # 부담감(절반): 이번 라운드에 처음으로 체력이 절반 이하가 되면 더 잃음
        if (ch["my"] < 0 and ccount("halfhp") and not s.get("halfhp_used") and self.hp["my"] > 0
                and before_my > self.my_max / 2 >= self.hp["my"]):
            s.halfhp_used = True
            n = HALFHP_LOSS * ccount("halfhp")
            self.step(f"😥 부담감! 체력 {n} 잃음", my=-n, pause=0.4, fx="hurt", speed=0.5)

    def do(self, what):                       # "end" / "clear" / "lose"
        self.steps.append({"do": what})

    def dead(self, who):
        return self.hp[who] <= 0


BIG_DRAIN = 100          # 변화량이 이 값 이상이면 여러 칸씩 한 번에 반영 (큰 피해를 빨리)
BIG_DRAIN_FRAMES = 30    # 그때 화면을 몇 번에 나눠 그릴지


def animate(speed=1.0):
    """체력 변화량을 현재 HP에 반영. 변화량이 클수록 빠르게.
    100 미만: 1씩 (약 DRAIN_TIME초), 100 이상: 여러 칸씩 BIG_DRAIN_FRAMES번에 (화면을 덜 그려서 더 빠름)"""
    big = max(abs(s.my_delta), abs(s.opp_delta))
    if big == 0:
        return
    frames = big if big < BIG_DRAIN else BIG_DRAIN_FRAMES
    chunk = {who: max(1, -(-abs(s[f"{who}_delta"]) // frames)) for who in ("my", "opp")}
    interval = DRAIN_TIME * speed / frames     # speed 0.25: 4배 빠르게 (스킬의 무게·피의 희생)
    while s.my_delta or s.opp_delta:
        for who in ("my", "opp"):
            d = s[f"{who}_delta"]
            if d:
                step = min(abs(d), chunk[who]) * (1 if d > 0 else -1)
                s[f"{who}_hp"] += step
                s[f"{who}_delta"] -= step
                if s[f"{who}_hp"] <= 0:           # HP가 0이 된 순간 바로 사망 모션
                    start_death("me" if who == "my" else "op")
        draw_hp()
        time.sleep(interval)


def start_death(who):
    """사망 모션 시작 (이미 재생 중이면 다시 시작하지 않음)"""
    d = s.get("death")
    if d and d[0] == who and time.time() - d[1] < DEATH_TIME:
        return
    s.death = (who, time.time())
    draw_scene()


def run_queue(head, default):
    """쌓아 둔 로그·체력 변화를 순서대로 처리 (버튼을 눌러 화면이 다시 그려져도 이어서 진행)"""
    animate()                                 # 끊겼던 변화가 있으면 마저 반영
    while s.queue:
        st_ = s.queue.pop(0)
        if "do" in st_:
            s.head_msg = None
            if st_["do"] == "end":
                end_round()
            elif st_["do"] == "clear":
                start_death("op")                 # 사망 모션: 상대 위에 해골 (이미 시작했으면 그대로)
                clear_level()
            elif (rv := bool(rcount("gheart") and s.my_max > 0 and not s.get("revived_now")
                             and random.random() < GHEART_P)) and ccount("reviveblock"):   # 저주 '부활 차단': 부활 실패
                s.curses["reviveblock"] -= 1      # 한 번 막으면 사라짐
                if not s.curses["reviveblock"]:
                    del s.curses["reviveblock"]
                head.subheader("🚫 부활 차단! 부활하지 못했어요")
                time.sleep(1.2)
                start_death("me")
                s.over_reason = "lose"
                s.phase = "lose"
            elif rv:                              # 도박꾼의 심장: 50% 확률로 절반 체력으로 부활
                s.queue = [x for x in s.queue if "do" not in x or x["do"] != "lose"]
                s.my_delta = 0
                s.my_hp = max(1, s.my_max // 2)
                s.death = None                    # 해골 모션 취소
                s.revived_now = True
                draw_hp()
                draw_scene("heal")
                head.subheader("💗 도박꾼의 심장! 절반의 체력으로 부활했어요")
                s.head_msg = "💗 도박꾼의 심장! 절반의 체력으로 부활했어요"
                time.sleep(1.2)
                s.revived_now = False
                if s.phase == "throw" and s.throw_pending:   # 던지는 도중 쓰러졌으면 그 턴은 끝
                    end_round()
                    st.rerun()
                continue
            else:
                start_death("me")                 # 사망 모션: 내 위에 해골
                s.over_reason = "lose"
                s.phase = "lose"
            st.rerun()
        s.my_delta += st_["my"]
        s.opp_delta += st_["opp"]
        s.my_shield = max(0, s.get("my_shield", 0) + st_.get("my_sh", 0))    # 보호막이 막은 만큼 줄어듦
        s.opp_shield = max(0, s.get("opp_shield", 0) + st_.get("opp_sh", 0))
        if st_.get("mx"):                         # 저주 '충격': 최대 체력이 줄어듦
            s.my_max = max(0, s.my_max + st_["mx"])
        s.head_msg = st_["msg"]
        head.subheader(st_["msg"])
        fx = st_.get("fx")
        if fx:
            draw_scene(fx, st_.get("ball"))   # 눈덩이가 날아가는 동안 기다렸다가 HP 반영
            time.sleep({"me": 0.5, "me2": 0.75, "miss": 0.6, "opp": 0.5, "dodge": 0.5,
                        "reflect": 1.0}.get(fx, 0.25) * st_.get("speed", 1.0))
        else:
            time.sleep(0.25 * st_.get("speed", 1.0))
        animate(st_.get("speed", 1.0))
        if s.my_hp > s.my_max:                    # 최대 체력이 줄어 넘친 체력은 잘라냄
            s.my_hp = s.my_max
            draw_hp()
        time.sleep(st_["pause"] * st_.get("speed", 1.0))
    if s.head_msg:
        s.head_msg = None
        head.subheader(default)


def compute_throw():
    """던지기 화면의 피해 계산 (화면 표시와 실제 던지기에 같이 사용)"""
    c = {}
    act = {s.abilities[i] for i in s.active}
    c["act"] = act
    pebble = eff("pebble")                                     # 상시
    rock = eff("rock") if "rock" in act else 0                 # 첫 번째 눈덩이에만
    padding = eff("padding") if "padding" in act else 0
    reflect = "reflect" in act
    swap_bonus = eff("swap") if s.swap_from is not None else 0   # 교체된 눈덩이 추가 피해
    c["padding"], c["reflect"] = padding, reflect
    # 분열 짱돌: 짱돌을 쓰면 그 뒤 눈덩이 2개에 짱돌 20% (이번에 짱돌을 쓰면 새로 2개)
    if rcount("rocksplit") and rock:
        split_n, split_v = ROCKSPLIT_N, int(rock * ROCKSPLIT_RATE + 0.5)
    else:
        split_n, split_v = s.get("split_left", 0), s.get("split_val", 0)
    split_used = 0

    # 내 눈덩이: 추가/감소량은 합쳐서 하나로 표시 (예: 9+6)
    my_text, my_final, my_base = {}, [], []
    first = True
    for i in s.my_idxs:
        b = s.balls[i]
        base = b["v"]
        # 양손잡이 강화: 사용한 턴에는 눈덩이의 기본 피해 자체가 늘어남 (예: 9 → 11, + 로 따로 표시하지 않음)
        if s.ambi_used and eff("ambi"):
            base = int(base * (100 + eff("ambi")) / 100 + 0.5)
        # 눈보라 → 그 위에 자갈돌·짱돌·교체 추가 피해 (표시는 합쳐서 하나: 1+11)
        plus = storm_val(base) - base + pebble + (rock if first else 0) + swap_bonus
        if not (rock and first) and split_used < split_n and split_v:   # 분열 짱돌
            plus += split_v
            split_used += 1
        if s.get("sac_n"):                    # 피의 희생: 쓴 횟수만큼 피해 증가
            plus = int((base + plus) * (100 + eff("sacrifice") * s.sac_n) / 100 + 0.5) - base
        if "roll" in act and rcount("rollatk"):   # 공격 구르기: 구르기 사용시 피해 +20%
            plus = int((base + plus) * (100 + ROLLATK_RATE) / 100 + 0.5) - base
        first = False
        my_base.append(base)
        my_final.append(base + plus)
        my_text[i] = f"{base}+{plus}" if plus else f"{base}"
    c["split"] = (split_n - split_used, split_v)  # 던진 뒤 남는 분열 짱돌
    # 추가피해 (배율·치명타·빙결의 영향을 받지 않고 마지막에 더해짐): 강타 짱돌·거대 짱돌
    bonus = 0
    if rock and my_final:
        if rcount("rocksmash"):
            bonus += int((opp_max_hp(s.level) - logical_hp("opp")) * ROCKSMASH_RATE)
        if rcount("rockgiant"):
            bonus += int(opp_max_hp(s.level) * ROCKGIANT_RATE)
    c["bonus"] = bonus
    if bonus and s.my_idxs:                   # 화면 표시: 첫 눈덩이(짱돌)에 +로 함께
        i0 = s.my_idxs[0]
        b0, f0 = my_base[0], my_final[0]
        my_text[i0] = f"{b0}+{f0 - b0 + bonus}"
    c["my_text"], c["my_final"], c["my_base"] = my_text, my_final, my_base
    c["total"] = sum(my_final)
    # 치명타 확률: 정밀 훈련(상시) + 집중 사격(이번 눈덩이)
    # 100%를 넘은 확률은 치명타 피해 배율로 전환 (예: 120% → 확률 100% + 피해 2.2배)
    raw = eff("precision") + (eff("focus") if "focus" in act else 0)
    raw = max(0, raw - TENSE_P * ccount("tense"))              # 저주 '긴장'
    c["tense"] = ccount("tense") > 0
    c["crit_p"] = min(raw, 100) / 100
    c["crit_mult"] = CRIT_MULT + max(raw - 100, 0) / 100
    # 빙결 강화: 상대가 받는 피해 배율 (치명타 배율과 곱해서 적용)
    c["freeze_mult"] = (100 + eff("freeze")) / 100 if "freeze" in act else 1

    ai_b = s.balls[s.ai_idx] if s.ai_idx is not None else None
    ai_attack = ai_b is not None
    ai_final, ai_text = 0, ""
    if ai_attack:
        sv = storm_val(ai_b["v"], opp=True)      # 눈보라 적용 (저주 '눈보라의 축복'이면 더 강함)
        sv0 = sv
        if ccount("revenge"):                     # 복수심: 적이 이번 라운드에 받은 피해의 10%만큼 (1개마다)
            sv += int(s.get("opp_taken", 0) * REVENGE_RATE * ccount("revenge") + 0.5)
        if ccount("enlighten") and storm_stage():  # 눈보라의 계몽: 눈보라 중 나의 눈덩이 피해만큼 (1개마다)
            sv += c["total"] * ccount("enlighten")
        if padding and rcount("padleather"):      # 패딩 가죽: 패딩 착용시 상대 피해 -50% (그다음 감소량)
            sv = int(sv * (1 - PADLEATHER_RATE) + 0.5)
        ai_final = max(0, sv - padding)
        c["pad_saved"] = sv0 - ai_final if padding else 0   # 패딩 착용으로 줄인 피해 (탄력 패딩)
        if padding:
            ai_text = str(ai_final)               # 패딩 착용 시 계산된 값으로 표시 (예: 9 → 5, 3 → 0)
        elif sv != ai_b["v"]:
            ai_text = f"{ai_b['v']}+{sv - ai_b['v']}"   # 눈보라: 3 → 3+5 → 3+13
        else:
            ai_text = str(ai_b["v"])
        if reflect and eff("reflect"):            # 강화된 반사: 추가 피해를 + 형태로 표시
            ai_text = f"{ai_b['v']}+{storm_val(ai_b['v']) - ai_b['v'] + eff('reflect')}"
    c["ai_b"], c["ai_attack"], c["ai_final"], c["ai_text"] = ai_b, ai_attack, ai_final, ai_text

    agile_p = agile_dodge() / 100             # 민첩 훈련 (100%까지)
    roll_p = eff("roll") / 100 if "roll" in act else 0
    c["ai_giant"] = ai_attack and ai_b["t"] in ("giant", "giant_ice")   # 회피 불가
    if c["ai_giant"] and ai_b["t"] == "giant" and roll_p and rcount("rolltac"):
        c["ai_giant"] = False                 # 전술 구르기: 구르기로 거대 눈덩이도 회피 (거대 얼음덩이는 불가)
    # 거대 눈덩이는 회피 불가
    # 저주 '반응속도 저하': 회피 확률 -60%p (민첩 훈련이 100%를 넘은 만큼 메워짐)
    over = max(0, eff("agile") - 100) / 100
    dodge = 1 - (1 - agile_p) * (1 - roll_p) + over - SLOW_P * ccount("slow") / 100
    c["dodge_p"] = 0 if c["ai_giant"] else min(max(dodge, 0), 1)
    return c


def resolve_throw(skip_me=False):
    """던지기 결과를 계산해서 로그·체력 변화 순서를 만듦
    skip_me: 파밍으로 턴을 건너뛸 때 — 나는 던지지 않고 상대만 고른 눈덩이를 던짐"""
    c = compute_throw()
    if skip_me:
        c["my_final"], c["total"] = [], 0
    p = Plan()
    my_ts = [s.balls[i]["t"] for i in s.my_idxs]
    miss_p = 1 - (1 - MISS_P) ** ccount("miss")              # 저주 '실명' (각각 20%)
    evade_p = 1 - (1 - EVADE_P) ** ccount("evade")           # 저주 '회피' (각각 20%)
    first_p = 1 - (1 - FIRSTSTRIKE_P) ** ccount("firststrike")   # 저주 '선제 타격' (각각 20%)
    if c["padding"] and rcount("padding2"):      # 2겹 패딩: 패딩 감소량만큼 보호막
        s.my_shield = s.get("my_shield", 0) + c["padding"]
        p.sh["my"] += c["padding"]
        p.step(f"🥼 2겹 패딩! 나의 보호막 +{c['padding']:,}", pause=0.4)

    def my_part():
        """나의 눈덩이 (상대가 쓰러지면 True)"""
        if not c["my_final"]:
            return False
        if rcount("rocksplit"):               # 분열 짱돌: 던질 때 남은 개수 갱신
            s.split_left, s.split_val = c["split"]
        if random.random() < miss_p:
            p.step("나의 눈덩이! 저주! 빗나갔어요! 총 피해 0", pause=0.8, fx="miss", ball="|".join(my_ts[:2]))
            return False
        if random.random() < evade_p:
            p.step("💨 회피! 상대가 나의 눈덩이를 피했어요! 총 피해 0", pause=0.8, fx="miss",
                   ball="|".join(my_ts[:2]))
            return False
        total = c["total"]
        crit = random.random() < c["crit_p"]                 # 치명타: 2배 (+ 초과 확률만큼)
        fz = c["freeze_mult"] > 1                            # 빙결 강화: 받는 피해 증가
        # 배율은 곱해서 적용 (예: 치명타 2배 x 빙결 1.5배 = 3배), 소수점은 반올림
        m = round((c["crit_mult"] if crit else 1) * c["freeze_mult"], 2)
        if crit and "bloodlust" in c["act"]:                  # 살기의 축복: 치명타면 피해 더 증가
            m = round(m * (100 + eff("bloodlust")) / 100, 2)
        if m != 1:
            total = int(total * m + 0.5)
        total += c["bonus"]                                  # 추가피해: 배율 뒤에 그대로 더함
        total, cm, cursed = curse_hit(total)                 # 저주로 줄어드는 피해
        if cursed:
            parts = ["저주"] + (["치명타"] if crit else []) + (["빙결"] if fz else [])
            msg = "나의 눈덩이! " + hit_tail(parts, m * cm, total)
        elif crit or fz:
            label = "빙결 & 치명타!" if crit and fz else "빙결!" if fz else "치명타!"
            msg = f"나의 눈덩이! {label} {m:g}배 피해! 총 피해 {total}"
        else:
            # 보정(+/-)이 있거나 2개를 던졌으면 합계를 "총 피해"로 알려줌
            my_mod = len(c["my_final"]) > 1 or total != sum(c["my_base"])
            msg = f"내 눈덩이! {'총 피해' if my_mod else '피해'} {total}"
        if c["bonus"]:
            msg += f" (추가피해 {c['bonus']:,} 포함)"
        if len(my_ts) > 1:                                 # 양손잡이: 눈덩이 2개를 차례로 던짐
            p.step(msg, opp=-total, fx="me2", ball="|".join(my_ts[:2]))
        else:
            p.step(msg, opp=-total, fx="me", ball=my_ts[0])
        if p.dead("opp"):
            p.do("clear")
            return True
        return False

    def opp_part():
        """상대의 눈덩이 (누군가 쓰러지면 True)"""
        ai_b = c["ai_b"]
        if c["ai_attack"] and c["reflect"]:
            # 반사: 상대 눈덩이를 그대로 상대에게 (강화 시 추가 피해)
            n = storm_val(ai_b["v"]) + eff("reflect")
            n2, cm, cursed = curse_hit(n)
            msg = (f"🪞 반사! " + hit_tail(["저주"], cm, n2) if cursed
                   else f"🪞 반사! 상대 {'총 피해' if n != ai_b['v'] else '피해'} {n}")
            p.step(msg, opp=-n2, fx="reflect", ball=ai_b["t"])
            if p.dead("opp"):
                p.do("clear")
                return True
        elif c["ai_attack"]:
            if random.random() < c["dodge_p"]:
                p.step("🌀 상대방의 눈덩이 회피!", pause=0.8, fx="dodge", ball=ai_b["t"])
                if "roll" in c["act"] and rcount("rollchain"):   # 연속 구르기: 쿨타임 -2
                    ri = s.abilities.index("roll")
                    if s.cd[ri]:
                        s.cd[ri] = max(0, s.cd[ri] - ROLLCHAIN_CD)
                        p.step(f"🔁 연속 구르기! 구르기 쿨타임 -{ROLLCHAIN_CD}", pause=0.4)
                if rcount("perfcloak"):                   # 퍼포먼스 망토: 회피하면 골드
                    g = with_greed(PERFCLOAK_GOLD * rcount("perfcloak"))
                    s.gold = s.get("gold", 0) + g
                    p.step(f"🎭 퍼포먼스 망토! +{g:,}골드", pause=0.4)
            else:
                n = c["ai_final"]
                p.step(f"상대의 눈덩이! {'총 피해' if n != ai_b['v'] else '피해'} {n}",
                       my=-n, pause=0.8 if n == 0 else 0.4, fx="opp", ball=ai_b["t"])
                if p.dead("my"):
                    p.do("lose")
                    return True
                saved = c.get("pad_saved", 0)
                if saved and rcount("padbounce"):     # 탄력 패딩: 줄인 피해만큼 상대에게
                    n2, cm, cursed = curse_hit(saved)
                    p.step(f"🎈 탄력 패딩! 상대 피해 {n2:,}", opp=-n2, pause=0.4, fx="reflect", ball=ai_b["t"])
                    if p.dead("opp"):
                        p.do("clear")
                        return True
        return False

    if c["ai_attack"] and random.random() < first_p:       # 선제 타격: 상대가 먼저 던짐
        p.step("⚔️ 선제 타격! 상대가 먼저 던져요", pause=0.6)
        if opp_part() or my_part():
            return p.steps
    elif my_part() or opp_part():
        return p.steps
    p.do("end")
    return p.steps


draw_hp()
draw_scene()                              # 게임을 시작한 뒤에는 능력 선택·무한모드·패배 화면에서도 계속
st.divider()

# 능력 선택 결과(랜덤 훈련·벼락부자·정화): 다음 레벨 첫 화면에서 한 번만, 눈보라 알림과 같은 자리
if s.get("gain_msg"):
    st.success(s.gain_msg)
    s.gain_msg = None

# 눈보라: 레벨을 클리어하기 전까지 알림을 계속 띄워 둠 (장면 아래, "레벨 클리어!"와 같은 자리)
if s.phase in ("show", "pick", "throw") and storm_stage():
    _b = 1 + ccount("stormup")
    st.warning(f"눈보라! 눈덩이 피해 +{STORM_PLUS}"
               + (f" 그리고 {STORM_MULT}배!" if storm_stage() == 2 else "")
               + (f" (상대 눈덩이 +{STORM_PLUS * _b}" + (f" 그리고 {1 + (STORM_MULT - 1) * _b}배" if storm_stage() == 2 else "")
                  + ")" if _b > 1 else ""), icon="🌨️")

# 거대 눈덩이가 이번 판에서 처음 나온 턴에만: 피할 수 없다는 안내 (눈보라 알림과 같은 자리)
if s.phase in ("show", "pick", "throw") and any(b["t"] in ("giant", "giant_ice") for b in s.balls):
    if s.get("giant_tip") is None:
        s.giant_tip = (s.level, s.turn)
    if s.giant_tip == (s.level, s.turn):
        st.warning("거대 눈덩이 등장! 거대 눈덩이는 피할 수 없어요", icon="⚠️")

# ---------------------------------------------------------------- 레벨 클리어: 능력 선택
if s.phase == "victory":
    st.success(f"🏆 클리어! 레벨 {FINAL_LEVEL}까지 모두 이겼어요!" + gold_note())
    st.subheader("무한모드에 도전할까요?")
    st.write(f"지금 가진 능력을 그대로 가지고 레벨 {FINAL_LEVEL + 1}부터 계속 싸워요. "
             "상대 HP는 레벨이 오를수록 점점 더 많이 늘어나요.")
    c1, c2 = st.columns(2)
    if c1.button("♾️ 무한모드 도전", key="bigbtn_endless", use_container_width=True):
        s.endless = True
        s.offer = pick_offer(3)           # 무한모드 전용 능력(탐욕)도 나올 수 있게 다시 뽑음
        s.phase = "clear"                 # 평소처럼 능력을 하나 고른 뒤 레벨 11 시작
        st.rerun()
    if c2.button("🏳️ 포기하기", key="bigbtn_restart", use_container_width=True):
        s.queue, s.my_delta, s.opp_delta, s.head_msg = [], 0, 0, None
        s.over_reason = "quit"
        s.quit_cleared = FINAL_LEVEL      # 마지막 레벨까지 모두 깬 상태에서 포기
        s.phase = "lose"                  # 기록 등록 화면으로
        st.rerun()
    st.stop()

if s.phase == "curse":
    st.success(f"🎉 레벨 {s.level} 클리어!" + gold_note())
    st.subheader("저주를 하나 고르세요 (3가지 중 1)")
    cols = st.columns(3)
    for slot, (c, k) in enumerate(zip(cols, s.curse_offer)):
        c.markdown(curse_card(k), unsafe_allow_html=True)
        if c.button("선택", key=f"cu_{k}" if s.curse_offer.count(k) == 1 else f"cu_{k}_{slot}",
                    use_container_width=True):
            s.curse_msg = "  \n".join(take_curse(k)) or None
            s.curse_offer = []
            s.phase = "shop" if s.get("shop_pending") else "clear"   # 이어서 상점 → 능력 선택
            st.rerun()
    st.write("")
    st.markdown(f"**💰 보유 골드: {s.gold:,}골드**")
    if s.get("shop_msg"):
        st.warning(s.shop_msg)
    cr, cs = curse_reroll_cost(), curse_skip_cost()
    if st.button(f"🔄 저주 리롤 ({cr:,}골드)", key="bigbtn_curse_reroll", use_container_width=True,
                 disabled=s.gold < cr):
        spend_gold(cr)
        s.creroll_n = s.get("creroll_n", 0) + 1   # 다음 저주 리롤은 50% 더 비쌈
        s.curse_offer = make_curse_offer()        # 저주 선택지 3개를 새로
        st.rerun()
    if st.button(f"⏭️ 저주 스킵 ({cs:,}골드)", key="bigbtn_curse_skip", use_container_width=True,
                 disabled=s.gold < cs):
        spend_gold(cs)
        s.cskip_n = s.get("cskip_n", 0) + 1       # 다음 저주 스킵은 100% 더 비쌈 (2배)
        s.curse_offer = []
        s.phase = "shop" if s.get("shop_pending") else "clear"       # 저주 없이 상점 → 능력 선택으로
        st.rerun()
    if s.endless:
        if st.button("🏳️ 포기하기", key="bigbtn_curse_quit", use_container_width=True):
            s.queue, s.my_delta, s.opp_delta, s.head_msg = [], 0, 0, None
            s.over_reason = "quit"
            s.quit_cleared = s.level              # 방금 깬 레벨까지 클리어
            s.confirm_quit = False
            s.phase = "lose"
            st.rerun()
    st.stop()

if s.phase == "shop":
    st.success("🛒 상점이 찾아왔어요!")
    if s.get("slam_msg"):
        st.error(s.slam_msg)
    if s.get("shop_msg"):
        st.warning(s.shop_msg)
    st.subheader("유물을 구매하세요")
    cols = st.columns(3)
    for slot, (c, k) in enumerate(zip(cols, s.shop_offer)):
        price = relic_price(k)
        bought = slot in s.shop_bought
        c.markdown(relic_card(k, f"{price:,}골드" if not bought else "구매 완료"), unsafe_allow_html=True)
        if c.button("구매 완료" if bought else f"{price:,}골드 구매", key=f"buy_{slot}_{k}",
                    use_container_width=True, disabled=bought or s.gold < price):
            spend_gold(price)
            buy_relic(k)
            s.shop_bought.append(slot)            # 한 진열에서 한 상품은 한 번만
            r = RELICS[k]
            s.gain_msg = f"🛒 {r['icon']} {r['name']} 구매!"
            st.rerun()
    st.write("")
    st.markdown(f"**💰 보유 골드: {s.gold:,}골드**")
    rc = shop_reroll_cost()
    if st.button(f"🔄 상점 리롤 ({rc:,}골드)", key="bigbtn_shop_reroll", use_container_width=True,
                 disabled=s.gold < rc):
        spend_gold(rc)
        s.shop_reroll_n = s.get("shop_reroll_n", 0) + 1   # 다음 상점 리롤은 50% 더 비쌈 (초기화 안 됨)
        s.shop_offer = pick_relics(3)
        s.shop_bought = []
        st.rerun()
    if st.button("🚪 떠나기", key="bigbtn_shop_leave", use_container_width=True):
        s.shop_pending = False
        s.shop_msg = None
        s.phase = "clear"                         # 능력 선택으로
        st.rerun()
    if s.endless:
        if st.button("🏳️ 포기하기", key="bigbtn_shop_quit", use_container_width=True):
            s.queue, s.my_delta, s.opp_delta, s.head_msg = [], 0, 0, None
            s.over_reason = "quit"
            s.quit_cleared = s.level              # 방금 깬 레벨까지 클리어
            s.confirm_quit = False
            s.phase = "lose"
            st.rerun()
    st.stop()

if s.phase == "purify":
    st.subheader("🕊️ 정화: 없앨 저주를 하나 고르세요")
    owned = list(s.curses.items())
    for row in range(0, len(owned), 3):
        cols = st.columns(3)
        for c, (k, n) in zip(cols, owned[row:row + 3]):
            cu = CURSES[k]
            c.markdown(_card("curse", cu["icon"], cu["name"] + (f" x{n}" if n > 1 else ""), "저주", curse_desc(k, n)),
                       unsafe_allow_html=True)
            if c.button("제거", key=f"pu_{k}", use_container_width=True):
                extra = remove_curse(k)
                s.gain_msg = f"🕊️ 정화! {cu['icon']} {cu['name']} 저주를 없앴어요{extra}"
                start_level(s.level + 1)
                st.rerun()
    if not owned:                              # 혹시 저주가 없으면 그냥 다음 레벨
        start_level(s.level + 1)
        st.rerun()
    st.stop()

if s.phase == "clear":
    if s.new_record:
        if not s.get("balloons_done"):        # 풍선은 한 판에 한 번만
            st.balloons()
            s.balloons_done = True
        st.success(f"🏆 최고기록 갱신! 무한모드 레벨 {s.level} 클리어!" + gold_note())
        s.new_record = False                  # 한 번만 축하
    else:
        st.success(f"🎉 레벨 {s.level} 클리어!" + gold_note())
    if s.get("curse_msg"):
        st.warning(s.curse_msg)
    st.subheader("능력을 하나 고르세요 (3가지 중 1)")
    cols = st.columns(3)
    for c, k in zip(cols, s.offer):
        c.markdown(offer_card(k), unsafe_allow_html=True)
        if c.button("선택", key=f"ab_{k}", use_container_width=True):
            if k == RANDOM_KEY:
                # 랜덤 훈련: 하나씩 뽑아서 얻음 (얻을 때마다 종류별 제한·강화 상태를 다시 반영)
                got = []
                for _ in range(random_count()):       # 도박꾼의 사기 주사위: 1개마다 +1
                    pick = pick_offer(1, allow_random=False, owned_use_only=True)
                    if pick:
                        got.append(gain(pick[0]))     # 골드 강화를 해도 2배가 되지 않음
                s.gain_msg = "🎲 랜덤 훈련! 얻은 능력: " + ", ".join(got) if got else None
                if rcount("gpouch"):                  # 도박꾼의 주머니: 골드
                    g = with_greed(GPOUCH_GOLD * rcount("gpouch"))
                    s.gold += g
                    s.gain_msg = (s.gain_msg or "🎲 랜덤 훈련!") + f" · 👝 도박꾼의 주머니 +{g:,}골드"
            elif k == RICH_KEY:
                g = rich_gold(s.level)
                s.gold += g
                s.gain_msg = f"💰 벼락부자! +{g:,}골드"
            elif k == PURIFY_KEY and ccount("jam"):   # 저주 '정화 방해': 없어질 저주가 무작위
                ck = random.choice(list(s.curses))
                cu = CURSES[ck]
                extra = remove_curse(ck)
                s.gain_msg = f"🕊️ 정화! 🌀 정화 방해로 무작위 저주가 사라졌어요: {cu['icon']} {cu['name']}{extra}"
            elif k == PURIFY_KEY:
                s.offer_boost = False
                s.phase = "purify"            # 없앨 저주를 고르는 화면으로
                st.rerun()
            elif s.offer_boost:
                gain_boosted(k)               # 골드 강화: 증가 효과 2배
            else:
                gain(k)                       # 이미 가진 능력이면 강화
            if k == "greed" and rcount("greedpouch"):  # 탐욕의 주머니: 탐욕을 고르면 골드
                g = with_greed(GREEDPOUCH_GOLD * rcount("greedpouch"))
                s.gold += g
                s.gain_msg = f"💰 탐욕의 주머니! +{g:,}골드"
            s.offer_boost = False
            start_level(s.level + 1)
            st.rerun()
    if s.endless and not is_classic():        # 무한모드(듀얼): 골드로 리롤·강화
        st.write("")
        st.markdown(f"**💰 보유 골드: {s.gold:,}골드**")
        if s.get("shop_msg"):
            st.warning(s.shop_msg)
        rc, bc = reroll_cost(), boost_cost()
        if st.button(f"🔄 리롤 ({rc:,}골드)", key="bigbtn_reroll", use_container_width=True,
                     disabled=s.gold < rc):
            spend_gold(rc)
            s.reroll_n += 1                   # 다음 리롤은 20% 더 비쌈
            s.offer = pick_offer(3)           # 선택지 3개를 새로 (강화했으면 새 선택지도 강화된 채로)
            st.rerun()
        if s.offer_boost:                     # 강화 취소: 낸 골드를 돌려받고 가격도 원래대로
            if st.button(f"↩️ 강화 취소 (+{s.get('boost_paid', 0):,}골드)", key="bigbtn_boost",
                         use_container_width=True):
                s.gold += s.get("boost_paid", 0)
                s.boost_n = max(0, s.boost_n - 1)
                if s.get("boost_blood"):      # 피의 돈으로 줄었던 최대 체력도 되돌림
                    s.my_max += s.boost_blood
                s.offer_boost, s.boost_paid, s.boost_blood, s.shop_msg = False, 0, 0, None
                st.rerun()
        else:
            can_boost = any(boostable(k) for k in s.offer)
            if st.button(f"✨ 강화 ({bc:,}골드)", key="bigbtn_boost",
                         use_container_width=True, disabled=s.gold < bc or not can_boost):
                s.boost_blood = spend_gold(bc)
                s.boost_paid = bc
                s.boost_n += 1                # 다음 강화는 50% 더 비쌈
                s.offer_boost = True
                st.rerun()
    if s.endless:                             # 무한모드: 여기서 끝낼 수 있음 (클래식도)
        if is_classic():
            st.write("")
        if st.button("🏳️ 포기하기", key="bigbtn_clear_quit", use_container_width=True):
            s.queue, s.my_delta, s.opp_delta, s.head_msg = [], 0, 0, None
            s.over_reason = "quit"
            s.quit_cleared = s.level          # 방금 깬 레벨까지 클리어
            s.confirm_quit = False
            s.phase = "lose"                  # 기록 등록 화면으로
            st.rerun()
    st.stop()

if s.phase == "lose":
    # 지금 레벨은 못 깼으니 그 전 레벨까지 클리어 (무한모드 질문에서 포기했으면 마지막 레벨)
    cleared = s.get("quit_cleared") or s.level - 1
    if s.get("over_reason") == "quit":
        st.warning(f"🏳️ 포기했어요. 레벨 {cleared}까지 클리어!")
    else:
        st.error("💀 최대 체력이 0이 되어 쓰러졌어요... 능력을 모두 잃었어요." if s.my_max <= 0
                 else "💀 눈덩이에 맞아 쓰러졌어요... 능력을 모두 잃었어요.")
    if record_best():
        st.info("🏆 최고기록 갱신에 도전해보세요!")

    step = s.get("rec_step", "ask")
    if step == "ask":
        # 무한모드 도전 화면처럼: 기록을 등록할지 물어봄
        st.subheader("기록을 등록하시겠습니까?")
        st.write(f"이번 기록: **레벨 {cleared} 클리어**" + (" · ♾️ 무한모드" if s.endless else ""))
        c1, c2 = st.columns(2)
        if c1.button("📝 기록 등록", key="bigbtn_rec_yes", use_container_width=True, type="primary"):
            s.rec_step = "name"
            st.rerun()
        if c2.button("등록 안 함", key="bigbtn_rec_no", use_container_width=True):
            s.rec_step = "skip"
            st.rerun()
        st.stop()

    if step == "name":
        st.subheader("닉네임을 입력하세요")
        with st.form("rec_form"):
            name = st.text_input(f"닉네임 (최대 {NAME_MAX}자)", max_chars=NAME_MAX,
                                 placeholder="리더보드에 보일 이름")
            ok = st.form_submit_button("등록", type="primary", use_container_width=True)
        if ok:
            name = clean_name(name)
            if not name:
                st.error("닉네임을 입력해 주세요.")
            else:
                try:
                    s.my_record = save_record(name, cleared, s.endless)
                    s.rec_step = "done"
                    st.rerun()
                except Exception as e:
                    st.error("기록을 저장하지 못했어요. " + board_error(e))
        if st.button("취소", key="rec_cancel"):
            s.rec_step = "ask"
            st.rerun()
        st.stop()

    # 등록했거나(done) 안 하기로 한 뒤(skip): 리더보드 + 다시 시작
    # 순서: 이번 게임 모드 리더보드 → 다시 시작 / 처음 화면 버튼 (다른 모드 리더보드는 안 보임)
    mode = game_mode()
    st.subheader(f"🏆 {mode} 리더보드")
    show_board(mode, mine=s.my_record if step == "done" else None)
    c1, c2 = st.columns(2)
    if c1.button("🔄 레벨 1부터 다시 시작", key="bigbtn_retry", use_container_width=True):
        reset_game()
        st.rerun()
    if c2.button("🏠 처음 화면으로", key="bigbtn_home", use_container_width=True):
        s.screen = "title"
        st.rerun()
    st.stop()

# ---------------------------------------------------------------- 1단계: 눈덩이 보여주기 (+ 섞기 전 능력)
if s.phase == "show":
    # 눈의 축복: 켜 두면 섞을 때 모든 눈덩이 수치가 (1 + 증가율) 배가 됨
    mult = bless_mult()
    bless_on = mult > 1

    def shown(b):
        return {**b, "v": b["v"] * mult}

    HEAD_DEFAULT = "이번 라운드의 눈덩이"
    head_ph = st.empty()
    head_ph.subheader(s.head_msg or HEAD_DEFAULT)

    if s.mode == "ignite":
        st.info("🔥 없앨 눈덩이를 하나 선택하세요.")
    elif s.mode == "merge":
        st.info(f"🔗 합칠 눈덩이를 두 개 고르세요. ({len(s.sel)}/2)")
    elif s.mode == "frost":
        st.info(f"💠 피해를 {eff('frost')}% 늘릴 눈덩이를 하나 선택하세요.")

    cols = st.columns(3)
    for i, b in enumerate(s.balls):
        with cols[i].container(key=f"ballcard_{i}"):
            cls = f"{b['t']} still" + (" sel" if i in s.sel else "")
            name = ("✨ " if bless_on else "") + ball_name(shown(b), i)
            st.markdown(card_html(i, ball_text(shown(b)), "show", name, cls),
                        unsafe_allow_html=True)
            if s.mode == "ignite":
                can = True
            elif s.mode == "merge":
                can = i not in s.sel
            elif s.mode == "frost":
                can = True
            else:
                can = False
            if st.button(" ", key=f"ballbtn_{i}", disabled=not can):
                if s.mode == "ignite":
                    s.balls.pop(i)
                    use_ability(s.mode_idx)
                    cancel_mode()
                    p = Plan()                        # 점화: 상대에게 즉시 피해
                    if not p.dead("my"):              # 스킬의 무게로 쓰러졌으면 생략
                        n, cm, cursed = curse_hit(eff("ignite"))
                        p.step("🔥 점화! " + hit_tail(["저주"], cm, n) if cursed
                               else f"🔥 점화! 상대 피해 {n}", opp=-n, pause=0.6, fx="zap")
                        if p.dead("opp"):
                            p.do("clear")
                        s.queue += p.steps
                elif s.mode == "frost":
                    # 동결: 고른 눈덩이 피해 x (1 + 증가율), 소수점은 반올림
                    # 눈덩이·얼음덩이 → 얼음덩이, 거대 눈덩이·거대 얼음덩이 → 거대 얼음덩이
                    b = s.balls[i]
                    t = "giant_ice" if b["t"] in ("giant", "giant_ice") else "ice"
                    s.balls[i] = {**b, "v": int(b["v"] * (100 + eff("frost")) / 100 + 0.5), "t": t}
                    use_ability(s.mode_idx)
                    cancel_mode()
                else:
                    s.sel.append(i)
                    if len(s.sel) == 2:
                        a_, b_ = (s.balls[j] for j in s.sel)
                        kinds = (a_["t"], b_["t"])
                        # 두 눈덩이 피해의 합 x (1 + 증가율), 소수점은 반올림
                        total_v = (a_["v"] + b_["v"]) * (100 + eff("merge")) / 100
                        merged = {"v": int(total_v + 0.5),
                                  "t": "giant_ice" if "giant_ice" in kinds
                                  else "giant" if "giant" in kinds
                                  else "ice" if "ice" in kinds else "snow"}
                        if a_.get("dtrap") or b_.get("dtrap"):   # 덫 눈덩이를 합치면 덫도 따라감
                            merged["dtrap"] = True
                        if a_.get("fog") or b_.get("fog"):       # 안개도 따라감
                            merged["fog"] = True
                        first = min(s.sel)
                        rest = [x for j, x in enumerate(s.balls) if j not in s.sel]
                        rest.insert(first, merged)
                        s.balls = rest + [draw_ball()]    # 새 눈덩이 하나 뽑기
                        use_ability(s.mode_idx)
                        cancel_mode()
                st.rerun()

    st.button("🔀 섞기!", key="bigbtn_shuffle", use_container_width=True,
              disabled=s.mode is not None, on_click=on_shuffle)

    # 섞기 버튼 아래에 '섞기 전' 능력 카드 (적용중인 카드를 다시 누르면 취소)
    shuf = [i for i, k in enumerate(s.abilities) if ABILITIES[k]["kind"] == "shuffle"]
    if shuf:
        st.markdown("**능력**")
        snow_cnt = len(s.balls)
        blocked = {i for i in shuf
                   if (s.abilities[i] == "ignite" and len(s.balls) < 3)
                   or (s.abilities[i] == "merge" and snow_cnt < 2)}
        clicked = ability_use_cards(shuf, lock_others=s.mode is not None, blocked=blocked)
        if clicked is not None:
            if s.abilities[clicked] == "bless":
                toggle_post(clicked)                  # 켜기/끄기 (끄면 쿨타임 되돌림)
            elif clicked == s.mode_idx:
                cancel_mode()
            else:
                s.mode_idx = clicked
                s.sel = []
                s.mode = s.abilities[clicked]        # "ignite" / "merge" / "frost"
            st.rerun()


# ---------------------------------------------------------------- 2단계: 고르기
elif s.phase == "pick":
    n_balls = len(s.balls)
    HEAD_DEFAULT = "눈덩이를 하나 고르세요"
    head_ph = st.empty()
    head_ph.subheader(s.head_msg or HEAD_DEFAULT)
    st.markdown(
        "<style>.st-key-ballrow button {height: 150px; font-size: 1.4rem; "
        "font-weight: 700; border-radius: 14px;} "
        ".st-key-ballrow button p {font-size: 1.4rem; font-weight: 700; line-height: 1.5;}</style>",
        unsafe_allow_html=True,
    )

    if s.mode == "detect":
        st.info("🔍 데미지를 확인할 눈덩이를 하나 선택하세요.")
    elif s.mode == "double":
        st.info(f"🙌 던질 눈덩이를 두 개 고르세요. ({len(s.sel)}/2)")
    elif s.mode == "trap":
        st.info("🌵 가시 함정을 설치할 눈덩이를 하나 선택하세요.")
    if s.trap_idx is not None:
        st.caption(f"🌵 눈덩이 {s.trap_idx + 1}에 가시 함정이 설치돼 있어요. 이 눈덩이는 내가 고를 수 없어요.")
    if s.radar_msg:
        st.success(s.radar_msg)

    def go_throw():
        """던지기 화면 시작 때 바로 처리할 일(가시 함정)을 쌓아 둠"""
        # 눈을 고르자마자: 가시 함정 → 재생력 회복
        p = Plan()
        if p.dead("my"):                      # 스킬의 무게로 쓰러졌으면 생략
            s.phase = "throw"
            return
        if s.get("confused"):
            p.step("😵‍💫 정신 착란! 다른 눈덩이를 골랐어요", pause=0.8)
        if any(s.balls[i].get("dtrap") for i in s.my_idxs):   # 저주 '죽음의 덫'
            for i in s.my_idxs:
                s.balls[i].pop("dtrap", None)
            curse_hp_loss(p, "☠️", "죽음의 덫", DEATHTRAP_HP * ccount("deathtrap"), speed=HALF_LOG)
            if p.dead("my"):
                s.queue += p.steps
                s.phase = "throw"
                return
        if s.trap_idx is not None and s.ai_idx == s.trap_idx:
            n, cm, cursed = curse_hit(eff("trap"))
            p.step("🌵 가시 함정 발동! " + hit_tail(["저주"], cm, n) if cursed
                   else f"🌵 가시 함정 발동! 상대 피해 {n}", opp=-n, pause=0.5, fx="zap")
            if p.dead("opp"):
                p.do("clear")
                s.queue += p.steps
                s.phase = "throw"
                return
        # 재생력 (체력이 가득이면 생략)
        regen = eff("regen") if p.hp["my"] < p.my_max else 0
        if regen:
            regen, cursed = curse_heal(regen, p.hp["my"])   # 저주 '부담감'
            p.step(f"🌱 재생력! {'저주! ' if cursed else ''}체력 {regen} 회복", my=regen, fx="heal")
        s.queue += p.steps
        s.phase = "throw"

    def label_of(i):
        label = f"❄️ 눈덩이 {i + 1}"
        if i in s.detected:
            # 감지 레이더로 조사한 눈덩이: 종류와 피해를 두 줄로
            b = s.balls[i]
            kind = {"ice": "얼음덩이", "giant": "거대 눈덩이",
                    "giant_ice": "거대 얼음덩이"}.get(b["t"], "눈덩이")
            label = f"❄️ {kind}  \n피해 {b['v']}" + (" ☠️" if b.get("dtrap") else "")
        if i in s.sel:
            label += " ✅"
        if i == s.trap_idx:
            label += " 🌵"
        return label

    with st.container(key="ballrow"):
        cols = st.columns(3)
        for i in range(n_balls):
            if s.mode == "detect":
                off = i in s.detected
            elif s.mode == "trap":
                off = False
            else:                                 # 내 눈덩이 고르기: 함정 눈덩이는 못 고름
                off = i in s.sel or i == s.trap_idx
            if cols[i].button(label_of(i), key=f"pick{i}", use_container_width=True, disabled=off):
                if s.mode == "detect":
                    s.detected.append(i)
                    use_ability(s.mode_idx)
                    # 감지 레이더 강화: 확률적으로 다른 눈덩이 하나도 공개
                    others = [j for j in range(n_balls) if j not in s.detected]
                    if others and random.random() < eff("radar") / 100:
                        j = random.choice(others)
                        s.detected.append(j)
                        s.radar_msg = f"🔍 감지 레이더 강화! 눈덩이 {j + 1}의 정보도 알아냈어요."
                    cancel_mode()
                elif s.mode == "trap":
                    s.trap_idx = i
                    use_ability(s.mode_idx)
                    cancel_mode()
                else:
                    if s.mode == "double":
                        s.sel.append(i)
                        frozen_now = any(s.abilities[j] == "freeze" for j in s.active)
                        if rcount("gloves") and frozen_now:   # 얼음 여왕의 장갑: 모든 눈덩이를 고름
                            s.sel = list(range(n_balls))
                        if len(s.sel) < 2:
                            st.rerun()
                        use_ability(s.mode_idx)
                        s.ambi_used = True            # 양손잡이 강화 피해 증가용
                        s.my_idxs = list(s.sel)
                    else:
                        s.my_idxs = [i]
                    # 저주 '정신 착란': 고른 눈덩이가 확률로 다른 눈덩이로 바뀜 (1개마다 20%씩 따로 판정)
                    conf_p = 1 - (1 - CONFUSE_P) ** ccount("confuse")
                    for n_, mi in enumerate(list(s.my_idxs)):
                        other = [j for j in range(n_balls)
                                 if j not in s.my_idxs and j != s.trap_idx]
                        if other and random.random() < conf_p:
                            s.my_idxs[n_] = random.choice(other)
                            s.confused = True
                    rest = [j for j in range(n_balls) if j not in s.my_idxs]
                    frozen = any(s.abilities[j] == "freeze" for j in s.active)
                    s.ai_idx = random.choice(rest) if rest and not frozen else None   # 빙결: 상대는 안 고름
                    # 저주 '환각': 50% 확률로 내 눈덩이와 상대 눈덩이의 피해 정보가 뒤바뀌어 보임
                    s.halluc_on = (ccount("halluc") > 0 and s.ai_idx is not None
                                   and random.random() < HALLUC_P)
                    cancel_mode()
                    go_throw()
                st.rerun()

    # 눈덩이 선택 아래에 능력 카드 (적용중인 카드를 다시 누르면 취소)
    pre = [i for i, k in enumerate(s.abilities) if ABILITIES[k]["kind"] == "pre"]
    if pre:
        st.markdown("**능력**")
        blocked = {i for i in pre
                   if (s.abilities[i] == "radar" and len(s.detected) == n_balls)
                   or (s.abilities[i] == "trap" and s.trap_idx is not None)
                   or (s.abilities[i] == "trap" and any(s.abilities[j] == "freeze" for j in s.active))
                   or (s.abilities[i] == "ambi" and n_balls < 3)}
        clicked = ability_use_cards(pre, lock_others=s.mode is not None, blocked=blocked)
        if clicked is not None:
            if s.abilities[clicked] == "freeze":
                toggle_post(clicked)                  # 빙결: 바로 켜기/끄기 (끄면 쿨타임 되돌림)
            elif clicked == s.mode_idx:               # 취소
                cancel_mode()
            else:
                k = s.abilities[clicked]
                s.mode_idx = clicked
                s.sel = []
                s.mode = {"radar": "detect", "ambi": "double", "trap": "trap"}[k]
            st.rerun()

# ---------------------------------------------------------------- 3단계: 능력 사용 + 던지기
elif s.phase == "throw":
    c = compute_throw()
    act, reflect = c["act"], c["reflect"]
    my_text, my_final = c["my_text"], c["my_final"]
    ai_text, ai_attack, ai_giant = c["ai_text"], c["ai_attack"], c["ai_giant"]

    # 제목 자리: 던지기 전에는 "준비 완료!", 던지는 동안에는 가장 최근 로그로 바뀜
    HEAD_DEFAULT = "준비 완료!"
    head_ph = st.empty()
    head_ph.subheader(s.head_msg or HEAD_DEFAULT)
    # 던지기를 누르기 전: 안개로 숨겨진 눈덩이는 ?, 환각이면 내 눈덩이·상대 눈덩이 정보가 뒤바뀌어 보임
    if not s.throw_pending:
        def hide(i, txt):
            return "?" if s.balls[i].get("fog") else txt
        if s.get("halluc_on") and s.my_idxs:
            mi = s.my_idxs[0]
            my_text = dict(my_text) if isinstance(my_text, dict) else list(my_text)
            my_text[mi], ai_text = ai_text, my_text[mi]
            my_text[mi], ai_text = hide(s.ai_idx, my_text[mi]), hide(mi, ai_text)
        else:
            my_text = dict(my_text) if isinstance(my_text, dict) else list(my_text)
            for mi in s.my_idxs:
                my_text[mi] = hide(mi, my_text[mi])
            if s.ai_idx is not None:
                ai_text = hide(s.ai_idx, ai_text)
    cols = st.columns(3)
    for i, b in enumerate(s.balls):
        if i in s.my_idxs:
            swapped = "내가 고른 눈덩이 · 🔄 교체" if s.swap_from is not None else None
            cols[i].markdown(card_html(i, my_text[i], "mine", swapped), unsafe_allow_html=True)
        elif i == s.ai_idx:
            tag = "상대가 고른 눈덩이"
            if i == s.trap_idx:
                tag += " · 🌵 함정!"
            if reflect:
                tag += " · 🪞 반사"
            cols[i].markdown(card_html(i, ai_text, "opp", tag), unsafe_allow_html=True)
        else:
            cols[i].markdown(card_html(i, ball_text(b) if not s.throw_pending else str(b["v"]), "rest"),
                             unsafe_allow_html=True)

    # 눈덩이와 능력 사이에 던지기 버튼
    # 한 번 누르면 바로 잠김 → 연출 중에 다시 눌러도 두 번 던지지 않음
    st.button("🎯 던지기!", key="bigbtn_throw", use_container_width=True,
              disabled=s.throw_pending, on_click=on_throw)

    # 던지기 버튼 아래에 능력 카드 (적용중인 카드를 다시 누르면 취소)
    post = [i for i, k in enumerate(s.abilities) if ABILITIES[k]["kind"] == "post"]
    if post:
        st.markdown("**능력**")
        # 교체: 내 눈덩이 1개 + 남은 눈덩이가 있을 때만
        r = rest_idx()
        can_swap = len(s.my_idxs) == 1 and r is not None
        # 상대가 던질 눈덩이가 없으면 패딩 착용·구르기·반사 불가
        blocked = {i for i in post
                   if (s.abilities[i] in ("padding", "roll") and not ai_attack)
                   or (s.abilities[i] == "roll" and ai_giant
                       and not (rcount("rolltac") and c["ai_b"]["t"] == "giant"))
                   or (s.abilities[i] == "rock" and not my_final)
                   or (s.abilities[i] == "reflect" and not ai_attack)
                   or (s.abilities[i] == "swap" and not can_swap)
                   or (s.abilities[i] == "fishbread" and logical_hp("my") >= s.my_max)
                   # 패딩 착용과 반사는 함께 쓸 수 없음
                   or (s.abilities[i] == "padding" and "reflect" in act)
                   or (s.abilities[i] == "reflect" and "padding" in act)
                   or (s.abilities[i] == "focus" and not my_final)}
        clicked = ability_use_cards(post, blocked=blocked, frozen=s.throw_pending)
        if clicked is not None:
            if s.abilities[clicked] == "farming":     # 파밍: 골드를 얻고 이번 턴은 던지지 않고 넘어감
                g = farm_gold()
                use_ability(clicked)
                s.gold = s.get("gold", 0) + g
                s.throw_pending = True                # 던지기 잠금
                if rcount("farmrest"):                # 농부의 쉼터: 최대 체력 +1 (회복은 아래에서)
                    s.my_max += FARMREST_MAX * rcount("farmrest")
                p = Plan()
                if not p.dead("my"):
                    p.step(f"🌾 파밍! +{g:,}골드 · 나는 이번 턴에 던지지 않아요", pause=1.0)
                    if rcount("farmrest"):
                        h, _ = curse_heal(FARMREST_HEAL * rcount("farmrest"), p.hp["my"])
                        p.step(f"🛖 농부의 쉼터! 최대 체력 +{FARMREST_MAX * rcount('farmrest')} · 체력 {h} 회복",
                               my=h, pause=0.6, fx="heal")
                    s.queue += p.steps
                    s.queue += resolve_throw(skip_me=True)   # 상대는 고른 눈덩이를 그대로 던짐
                else:
                    s.queue += p.steps
            elif s.abilities[clicked] == "sacrifice":   # 피의 희생: 체력을 내고 피해 증가 (몇 번이든)
                use_ability(clicked)
                s.sac_n = s.get("sac_n", 0) + 1
                p = Plan()
                if not p.dead("my"):
                    p.step(f"🫀 피의 희생! 체력 {SACRIFICE_HP} 잃음 · 이번 눈덩이 피해 +{s.sac_n * eff('sacrifice')}%",
                           my=-SACRIFICE_HP, pause=0.4, fx="hurt", speed=FAST_LOG)
                    if p.dead("my"):
                        p.do("lose")
                    s.queue += p.steps
            elif s.abilities[clicked] == "fishbread":   # 붕어빵: 바로 회복 (취소 없음)
                use_ability(clicked)
                p = Plan()
                if not p.dead("my"):                  # 스킬의 무게로 쓰러졌으면 회복 없음
                    n, cursed = curse_heal(eff("fishbread"), p.hp["my"])   # 저주 '부담감'
                    p.step(f"🐟 붕어빵! {'저주! ' if cursed else ''}체력 {n} 회복", my=n, fx="heal")
                    s.queue += p.steps
            else:
                toggle_post(clicked)
            st.rerun()


# ---------------------------------------------------------------- 체력 변화 처리
# 화면을 다 그린 뒤, 쌓아 둔 로그와 체력 변화량을 순서대로 HP에 반영
# (도중에 버튼을 눌러도 변화량이 저장돼 있어서 다음 화면에서 이어서 반영됨)
# 잔상 방지: Streamlit은 지난 화면에만 있던 요소(예: 이전 능력 카드)를 스크립트가 끝날 때까지
# 흐리게 남겨 둠. 연출(time.sleep) 동안 스크립트가 계속 실행되므로 그 사이에 잔상이 보임
# → 연출하는 동안만 지난 화면의 요소(data-stale)를 숨기고, 끝나면 숨김을 해제
# 깜빡임 방지: 연출 도중 다른 버튼을 누르면 이번 실행이 끊겨 숨김 해제가 안 될 수 있음.
#   그대로 두면 다음 실행 첫 순간에는 화면 전체가 '지난 화면'이라 통째로 사라짐(깜빡임).
#   그래서 숨김 규칙은 표시용 요소(.ghost-guard)가 '이번 실행에서 새로 그려진 상태'일 때만 적용되게 함.
#   새 실행이 시작되면 이 요소도 지난 화면이 되므로 규칙이 저절로 꺼짐.
stale_ph = st.empty()
if s.queue or s.my_delta or s.opp_delta:
    stale_ph.markdown(
        '<span class="ghost-guard"></span><style>'
        '[data-testid="stMain"]:has([data-stale="false"] .ghost-guard) [data-stale="true"]'
        ' { display: none !important; }</style>',
        unsafe_allow_html=True)
try:
    run_queue(head_ph, HEAD_DEFAULT)
finally:
    stale_ph.empty()
