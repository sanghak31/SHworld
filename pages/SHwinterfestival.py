import base64
import re
import hashlib
import hmac
import importlib.util
from html import escape as html_escape
import json
import math
import os
import zlib
import random
import secrets
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

import streamlit as st

# 주소 끝에 ?admin=1이 붙어 있으면 '눈덩이 관리' (유저 관리 화면만 나옴, 제작자 계정만 볼 수 있음)
ADMIN_APP = st.query_params.get("admin") == "1"
st.set_page_config(page_title="눈덩이 관리" if ADMIN_APP else "랜덤 눈싸움", page_icon="🛠️" if ADMIN_APP else "❄️")

# 앱 다운로드 버튼이 여는 주소 (홈 화면에 아이콘을 추가하는 안내 페이지). 비어 있으면 유저에게는 버튼이 안 보임
APP_URL = "https://sanghak31.github.io/snowball/"
APP_BUTTON = False         # 앱 다운로드 버튼 보이기: True로 바꾸면 사이드바의 공지사항 아래에 다시 나타남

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
    "giant_ice": ([104, 120, 136], [  # 거대 얼음덩이 = 거대 눈덩이 피해 x 4 (기본 2배)
        (50, (5, 3, 2)),
    ]),
}
GIANT_MULT = 2              # 거대 눈덩이 피해 = 대응하는 얼음덩이 피해 x GIANT_MULT


def ice_bonus(level):
    """레벨 10 이후 얼음덩이 추가피해 (누적).
    레벨이 1 오를 때마다 (그전 레벨 // 10)만큼 더해짐
    → 11~20레벨: +1씩, 21~30레벨: +2씩, 31~40레벨: +3씩 ... 81~90레벨: +8씩
    91레벨부터는 오르는 폭이 매 레벨 1씩 커짐 (91: +9, 92: +10, 93: +11 ...)"""
    return sum(lv - 82 if lv > 90 else (lv - 1) // 10 for lv in range(11, level + 1))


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
    elif t == "giant_ice":                   # 거대 눈덩이의 2배를 다시 2배 (기본 거대 얼음덩이 피해 2배)
        v += ice_bonus(s.level) * GIANT_MULT * 4
    return with_magic({"v": v, "t": t})


MAGIC_FROM_LEVEL = 20       # 이 라운드부터 눈덩이에 무작위 마법이 붙을 수 있음 (듀얼 모드)


def magic_p(level):
    """눈덩이마다 마법이 붙을 확률: 라운드 숫자 그대로 % (20라운드 20%, 50라운드 50%, 100라운드부터 100%)"""
    return min(level, 100) / 100 if level >= MAGIC_FROM_LEVEL else 0


MAGIC_RANDOM = ("bleeding", "burn", "poison", "slow", "weak", "broken", "swift", "wound")   # 저절로 붙는 마법
MAGIC_LATE = ("slow", "weak", "broken", "swift", "wound")    # 저절로 붙는 마법 중 MAGIC_LATE_LEVEL 라운드부터 나오는 것
MAGIC_LATE_LEVEL = 40
MAGIC_ENCHANT = ("bleeding", "poison", "burn")   # 능력 '마법 부여'로 고를 수 있는 마법


def with_magic(b):
    """새로 뽑은 눈덩이에 확률로 무작위 마법 하나를 붙임. b["magic"] = {종류: 효과 배수}"""
    if not is_classic() and random.random() < magic_p(s.level):
        b["magic"] = {random.choice([k for k in MAGIC_RANDOM if s.level >= MAGIC_LATE_LEVEL or k not in MAGIC_LATE]): 1}
    return b


def draw_giant():
    """거대 눈덩이 하나 뽑기 (현재 레벨 기준, 아직 등장 전이면 균등 확률)"""
    values, schedule = BALL_GROUPS["giant"]
    now = [w for lv, w in schedule if s.level >= lv]
    weights = now[-1] if now else [1] * len(values)
    vs = [(v, w) for v, w in zip(values, weights) if w > 0] or [(v, 1) for v in values]
    v = random.choices([x[0] for x in vs], weights=[x[1] for x in vs])[0]
    return with_magic({"v": v + ice_bonus(s.level) * GIANT_MULT, "t": "giant"})


def ensure_giants():
    """눈보라 단계에 따라 거대 눈덩이 최소 개수 보장 (2단계 1개 / 3단계 2개 / 4단계 3개 ...)"""
    need = min(max(0, storm_stage() - 1), len(s.balls))
    have = sum(1 for b in s.balls if b["t"].startswith("giant"))
    if have >= need:
        return
    non = [i for i, b in enumerate(s.balls) if not b["t"].startswith("giant")]
    random.shuffle(non)
    for i in non[:need - have]:
        s.balls[i] = draw_giant()


# ---------------------------------------------------------------- 능력 목록
# kind: passive(상시) / shuffle(섞기 전) / pre(고르기 전) / post(던지기 전)
# eff(lv): 보유 단계(lv)별 효과 수치. lv 1 = 처음 얻음, lv 2 = 1번 강화 ...
# desc: 능력 설명 ({v} = 현재 효과 수치)
# up_name / up: 이미 가진 능력을 다시 얻을 때(강화) 보여줄 이름과 설명
#               ({a} = 지금 수치, {b} = 강화 후 수치, {ro} = 로/으로)
#               up이 없는 능력(상시 능력)은 같은 설명 그대로, 효과만 더해짐
STAMINA_HP = 20             # 체력 훈련: 얻을 때마다 최대체력 증가량
FAST_LOG = 0.25             # 능력의 무게 로그 간격 (보통의 1/4)
SAC_LOG = 0.12              # 피의 희생 로그 간격 (연달아 누르니 더 빠르게)
HALF_LOG = 0.5              # 시작 비용·저주의 여한·대기 오염 로그 간격 (보통의 1/2)


def farm_gold(lv=None):
    """파밍으로 얻는 골드: 0.5n^2 + 10n + 100 (n = 지금 레벨) x 파밍 강화 · 탐욕 · 빈곤"""
    n = s.get("level", 1)
    g = (0.5 * n * n + 10 * n + 100) * (100 + eff("farming", lv)) / 100
    g *= 1 + 1 * rcount("goldpick")       # 황금 곡괭이: 1개마다 +100%
    if rcount("greeddemon"):              # 탐욕의 악마: 파밍 골드 +444%
        g *= DEMON_444
    if s.get("blessed_turn") and rcount("wealthbless") and relic_ab_owned("wealthbless"):
        g *= WEALTH_MULT                  # 부의 축복: 눈의 축복을 쓴 턴의 파밍 +200%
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
        desc="사용시 나의 피해량이\n{v} 증가합니다",
        up_name="짱돌 강화",
        up="짱돌 첨가의 피해 증가량이 {a}→{b}{ro} 증가합니다"),
    "agile": dict(
        name="민첩 훈련", icon="🤸", kind="passive", cd=0,
        eff=lambda lv: agile_gain() * lv,             # 20% → 40% → ... (민첩 망토면 더, 100% 위는 반응속도 저하를 메우는 몫)
        desc="상대방의 눈덩이를\n{v}% 확률로 피합니다"),
    "roll": dict(
        name="구르기", icon="🌀", kind="post", cd=4,
        eff=lambda lv: min(80 + 20 * (lv - 1), 100),  # 80% → 100%
        desc="사용시 다음 눈덩이를\n{v}% 확률로 회피합니다",
        up_name="구르기 강화",
        up="구르기의 회피 확률이 {a}%→{b}%로 증가합니다"),
    "radar": dict(
        name="감지 레이더", icon="🔍", kind="pre", cd=4,
        eff=lambda lv: min(50 * (lv - 1), 100),      # 다른 눈덩이도 알려줄 확률(%): 0 → 50 → 100
        desc="사용시 선택한 눈덩이의\n데미지 정보를 알려줍니다",
        up_name="감지 레이더 강화",
        up="감지 레이더의 추가 정보 확률이 {a}%→{b}%로 증가합니다"),
    "ambi": dict(
        name="양손잡이", icon="🙌", kind="pre", cd=7,
        eff=lambda lv: 50 * (lv - 1),                 # 사용한 턴 내 눈덩이 피해 증가율(%): 0 → 50 → 100
        desc="사용시 눈덩이를\n2개 골라 던집니다",
        up_name="양손잡이 강화",
        up="양손잡이의 피해 증가량이\n+{a}%→+{b}%로 증가합니다"),
    "trap": dict(
        name="가시 함정", icon="🌵", kind="pre", cd=3,
        eff=lambda lv: 8 * lv,                        # 8 → 16 → 24 ...
        more=lambda lv: {"n": 10 * lv, "p": 100 * lv, "m": 4 * lv, "k": 5 * lv, "q": 20 * lv},
        desc="고른 눈덩이에 설치하고\n상대가 고르면 {v} 피해와\n출혈 {n}, 출혈 {p}% 증폭\n던지기 전에 {m} 피해와\n출혈 {k}, 출혈 {q}% 증폭",
        up_name="가시 함정 강화",
        up="가시 함정의 피해 {a}→{b}\n출혈 {n1}→{n2}\n증폭 {p1}%→{p2}%"),
    "stamina": dict(
        name="체력 훈련", icon="💪", kind="passive", cd=0,
        eff=lambda lv: stamina_gain() * lv,           # 1단계마다 최대체력 +20 (덤벨이 있으면 더)
        desc="나의 최대체력이\n{v} 증가합니다"),
    "regen": dict(
        name="재생력", icon="🌱", kind="passive", cd=0,
        eff=lambda lv: 1 * lv * (1 + rcount("sprout")),   # 자연의 새싹 1개마다 회복량 +100%
        desc="눈을 고른 후\n체력을 {v} 회복합니다"),
    "ignite": dict(
        name="점화", icon="🔥", kind="shuffle", cd=2,
        eff=lambda lv: 3 * lv,                        # 3 → 6 → 9 ...
        more=lambda lv: {"n": 8 * lv, "p": 50 * lv},
        desc="고른 눈덩이를 없애고\n상대에게 {v} 피해와\n화염 {n}을 준 다음\n화염을 {p}% 증폭합니다",
        up_name="점화 강화",
        up="점화의 피해 {a}→{b}\n화염 {n1}→{n2}\n증폭 {p1}%→{p2}%"),
    "reflect": dict(
        name="반사", icon="🪞", kind="post", cd=8,
        eff=lambda lv: 10 * (lv - 1),                 # 반사된 눈덩이 피해 +10%씩
        desc="사용시 적의 눈덩이를\n반사합니다",
        up_name="반사 강화",
        up="반사된 눈덩이의 피해 증가량이\n+{a}%→+{b}%로 증가합니다"),
    "swap": dict(
        name="교체", icon="🔄", kind="post", cd=4,
        eff=lambda lv: 3 * (lv - 1),                  # 교체된 눈덩이 추가피해 +3씩
        desc="사용시 나의 눈덩이를\n아무도 고르지 않은\n눈덩이로 바꿉니다",
        up_name="교체 강화",
        up="교체된 눈덩이의 추가피해량이 +{a}→+{b}{ro} 증가합니다"),
    "fishbread": dict(
        name="붕어빵", icon="🐟", kind="post", cd=5,
        eff=lambda lv: 8 * lv,                        # 8 → 16 → 24 ...
        desc="사용시 즉시 체력 {v} 회복",
        up_name="붕어빵 강화",
        up="붕어빵의 체력 회복량이 {a}→{b}{ro} 증가합니다"),
    "greed": dict(
        name="탐욕", icon="🤑", kind="passive", cd=0,
        eff=lambda lv: int(20 * (1 + 0.5 * rcount("goldcoin")) + 0.5) * lv,   # 골드 획득량 증가율(%): 20 → 40 ... (금화면 더)
        desc="골드 획득량이\n{v}% 증가합니다"),
    "precision": dict(
        name="정밀 훈련", icon="🎯", kind="passive", cd=0,
        eff=lambda lv: int(20 * (1 + 0.5 * rcount("target")) + 0.5) * lv,   # 20 → 40 ... (과녁이면 더)
        desc="치명타 확률 {v}% 증가\n초과 확률은 치명타\n피해 증가로 전환됩니다"),
    "focus": dict(
        name="집중 사격", icon="🔭", kind="post", cd=4,
        eff=lambda lv: min(60 + 40 * (lv - 1), 100),  # 이번 눈덩이 치명타 확률(%): 60 → 100
        desc="사용시 눈덩이의 치명타\n확률이 {v}% 증가합니다",
        up_name="집중 사격 강화",
        up="집중 사격의 치명타 확률\n증가량이 {a}%→{b}%로 증가합니다"),
    "sacrifice": dict(
        name="피의 희생", icon="🫀", kind="post", cd=1,        # 쿨타임 1: 한 턴에 한 번
        eff=lambda lv: 10 * lv,                       # 잃은 체력 1당 이번 눈덩이 피해 +10% (강화: +20%)
        desc="사용시 체력을 절반\n잃고 잃은 체력 1당\n피해량 {v}% 증가",
        up_name="피의 희생 강화",
        up="피의 희생의 잃은 체력 1당\n피해량 증가량 {a}%→{b}%"),
    "bloodlust": dict(
        name="살기의 축복", icon="🗡️", kind="post", cd=4,
        eff=lambda lv: 100 * lv,                      # 치명타가 나면 피해 +100% (강화: +200%)
        desc="사용시 이번 눈덩이가\n치명타 발생시\n피해가 {v}% 증가합니다",
        up_name="살기의 축복 강화",
        up="살기의 축복의\n피해량 증가량 {a}%→{b}%"),
    "farming": dict(
        name="파밍", icon="🌾", kind="post", cd=2,
        eff=lambda lv: 50 * (lv - 1),                 # 골드 추가 획득률(%): 0 → 50 → 100 ...
        desc="사용시 턴을 스킵하고\n{v}골드를 얻습니다\n(골드량은 점차 증가)",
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
        eff=lambda lv: 40 * (lv - 1),                 # 이번 턴 상대가 받는 피해 증가율(%): 0 → 40 → 80
        desc="사용시 상대방이 이번에\n눈덩이를 고르지 않습니다",
        up_name="빙결 강화",
        up="빙결의 피해 증가량이\n+{a}%→+{b}%로 증가합니다"),
    "frost": dict(
        name="동결", icon="💠", kind="shuffle", cd=4,
        eff=lambda lv: 150 * lv,                      # 선택한 눈덩이 피해 증가율(%): 150 → 300 → 450
        desc="사용시 선택한 눈덩이의\n피해량을 {v}%\n증가시킵니다",
        up_name="동결 강화",
        up="동결의 피해 증가량이\n{a}%→{b}%로 증가합니다"),
    "merge": dict(
        name="눈덩이 결합", icon="🔗", kind="shuffle", cd=2,
        eff=lambda lv: 50 * (lv - 1),                 # 결합된 눈덩이 피해 증가율(%): 0 → 50 → 100 ...
        desc="사용시 두 눈덩이를\n하나의 눈덩이로 합치고\n새 눈덩이를 뽑습니다",
        up_name="눈덩이 결합 강화",
        up="결합된 눈덩이의\n피해 증가량이 +{a}%→+{b}%로\n증가합니다"),
    "powerfocus": dict(
        name="위력 집중", icon="🔆", kind="shuffle", cd=5,
        eff=lambda lv: 100 * lv,                      # 선택한 눈덩이에 더할 양 = 나머지 감소량의 100% (강화 +100%)
        desc="사용시 나머지 눈덩이의\n피해량을 절반으로 줄이고\n감소량의 {v}%만큼 고른\n눈덩이의 피해를 올립니다",
        up_name="위력 집중 강화",
        up="위력 집중의 피해량 증가량이\n{a}%→{b}%로 증가합니다"),
    "powercopy": dict(
        name="위력 복제", icon="🧬", kind="shuffle", cd=6,
        eff=lambda lv: 100 * lv,                      # 약한 눈덩이에 더할 양 = 강한 눈덩이의 100% (강화 +100%)
        desc="사용시 고른 두 눈덩이 중\n약한 쪽의 피해량을\n강한 쪽 피해량의\n{v}%만큼 올립니다",
        up_name="위력 복제 강화",
        up="위력 복제의 피해량 증가량이\n{a}%→{b}%로 증가합니다"),
    "devildeal": dict(
        name="악마와의 거래", icon="👿", kind="pre", cd=4,
        eff=lambda lv: 100 * lv,                      # 모든 눈덩이 피해 +100% (강화 +200%)
        desc="최대체력의 44%를 잃고\n모든 눈덩이의 피해를\n{v}% 증가시킵니다\n이번에 던지는 눈덩이에\n악의 표식 마법을 부여합니다",
        up_name="악마와의 거래 강화",
        up="악마와의 거래의 피해량 증가량이\n{a}%→{b}%로 증가합니다"),
    "plague": dict(
        name="역병 수류탄", icon="🦠", kind="shuffle", cd=4,
        eff=lambda lv: 5 * lv,
        more=lambda lv: {"n": 5 * lv, "p": 50 * lv, "m": 2 * lv, "q": 20 * lv},
        desc="즉시 {v} 피해와 중독 {n}을\n주고 중독을 {p}% 증폭\n다음 두 턴 시작시\n{m} 피해와 중독 {m}을 주고\n중독을 {q}% 증폭합니다",
        up_name="역병 수류탄 강화",
        up="역병 수류탄의 피해 {a}→{b}\n중독 {n1}→{n2}\n증폭 {p1}%→{p2}%"),
    "dagger": dict(
        name="단검 투척", icon="🔪", kind="shuffle", cd=3,
        eff=lambda lv: 3 * lv,
        more=lambda lv: {"n": 10 * lv, "p": 50 * lv},
        desc="즉시 {v} 피해와\n출혈 {n}을 준 다음\n출혈을 {p}% 증폭합니다",
        up_name="단검 투척 강화",
        up="단검 투척의 피해 {a}→{b}\n출혈 {n1}→{n2}\n증폭 {p1}%→{p2}%"),
    "enchant": dict(
        name="마법 부여", icon="🧙", kind="shuffle", cd=5,
        eff=lambda lv: 100 * lv,
        desc="고른 눈덩이의 피해를\n{v}% 증가시키고\n출혈, 중독, 화염 중\n하나의 마법을 부여합니다\n(같은 마법이면 효과 2배)",
        up_name="마법 부여 강화",
        up="마법 부여의 피해 증가량이\n{a}%→{b}%로 증가합니다"),
    "rattrap": dict(
        name="쥐 함정", icon="🐀", kind="pre", cd=4,
        eff=lambda lv: 8 * lv,
        more=lambda lv: {"n": 10 * lv, "p": 100 * lv},
        desc="고른 눈덩이에 설치하고\n그 눈덩이의 피해 절반\n상대가 고르면 {v} 피해와\n중독 {n}을 주고\n중독을 {p}% 증폭합니다",
        up_name="쥐 함정 강화",
        up="쥐 함정의 피해 {a}→{b}\n중독 {n1}→{n2}\n증폭 {p1}%→{p2}%"),
    "firetrap": dict(
        name="불꽃 함정", icon="🧨", kind="pre", cd=3,
        eff=lambda lv: 8 * lv,
        more=lambda lv: {"n": 10 * lv, "p": 100 * lv, "m": 3 * lv, "k": 4 * lv, "q": 20 * lv},
        desc="고른 눈덩이에 설치하고\n상대가 고르면 {v} 피해와\n화염 {n}, 화염 {p}% 증폭\n다음 두 턴 시작시 {m} 피해와\n화염 {k}, 화염 {q}% 증폭",
        up_name="불꽃 함정 강화",
        up="불꽃 함정의 피해 {a}→{b}\n화염 {n1}→{n2}\n증폭 {p1}%→{p2}%"),
    "magicup": dict(
        name="마법 증폭", icon="🔮", kind="post", cd=4,
        eff=lambda lv: 150 * lv,
        desc="이번에 던지는 나의\n눈덩이로 주는 상태이상의\n양이 {v}% 증가합니다",
        up_name="마법 증폭 강화",
        up="마법 증폭의 상태이상\n증가량이 {a}%→{b}%로\n증가합니다"),
}


# 강화하면 '추가피해'가 붙는 능력: 설명에 쓰는 말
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
    up = s.get("lv_up", {}).get(k, 0) if lv else 0      # 빛나는 잉크: 이번 라운드만 레벨 증가
    return max(1, lv - down) + up if lv and down else lv + up


def eff(k, lv=None):
    lv = lv_of(k) if lv is None else lv
    return ABILITIES[k]["eff"](lv) if lv > 0 else 0


def sac_hp():
    """피의 희생: (실제로 잃는 체력, 피해 증가에 쳐 주는 체력)
    지금 체력의 절반을 잃음 (내림). 심장 보호대: 잃는 체력은 절반(1/4)이지만 피해 증가는 그대로(절반만큼)"""
    hp = max(0, logical_hp("my"))
    credit = max(SAC_MIN, hp // 2)
    cost = max(SAC_MIN, hp // 4 if rcount("heartguard") else hp // 2)   # 최소 5 (심장 보호대가 있어도)
    return cost, credit


SAC_MIN = 5                 # 피의 희생: 최소로 잃는 체력
DEVILDEAL_RATE = 0.44       # 악마와의 거래: 잃는 최대체력 비율
ARCHDEVIL_MAX = 44          # 대악마와의 거래: 추가 사용시 소모하는 최대체력


def devil_cost_rate():
    """악마와의 거래가 잃는 최대체력 비율 (악마의 자비: 40% 감소 / 최종 악마와의 거래: 44% 더 감소)"""
    r = DEVILDEAL_RATE * (0.6 if rcount("devilmercy") else 1)
    return r * 0.56 if rcount("finaldevil") else r


def devil_max_uses():
    """악마와의 거래를 한 턴에 쓸 수 있는 최대 횟수"""
    if rcount("finaldevil"):
        return 44
    return 1 + (1 if rcount("archdevil") else 0) + (2 if rcount("demonheart") else 0)


def devildeal_hp_cost():
    """이번에 악마와의 거래를 쓰면 실제로 잃는 체력 (악마의 심장 추가분 포함)
    이 값 이하로 체력이 남으면(쓰러짐) 사용할 수 없음"""
    cost = int(s.my_max * devil_cost_rate())
    if s.get("devil_turn_n", 0) >= 1 and rcount("demonheart"):   # 다음이 추가 사용이면 체력도 더 소모
        cost += int(ARCHDEVIL_MAX * (0.56 if rcount("finaldevil") else 1))
    return cost


def cd_of(k):
    """쿨타임 (신속 곡괭이: 파밍 -1 / 신속 양손잡이: -2 / 신속의 불꽃: 점화 -1, 최소 1)"""
    cd = ABILITIES[k]["cd"]
    if has_node("4"):                         # 잠재력 '쿨타임 제어': 쿨타임 5 이상이면 -1 (상급 4 이상, 최상급 3 이상)
        line = 3 if has_node("4-1-1") else 4 if has_node("4-1") else 5
        if cd >= line:
            cd -= 1
    if has_node("4-3") and ABILITIES[k]["cd"] >= 4:   # 강력 능력 쿨타임 제어: cd 4+ & 레벨 높으면 -1
        if lv_of(k) >= (5 if has_node("4-3-1") else 10):
            cd = max(1, cd - 1)
    if k == "farming" and rcount("swiftpick"):
        cd = max(1, cd - 1)
    if k == "ambi" and rcount("ambiswift"):     # 신속 양손잡이
        cd = max(1, cd - 2)
    if k == "ignite" and rcount("igniteswift"):  # 신속의 불꽃
        cd = max(1, cd - 1)
    if k == "reflect" and rcount("mirrorcycle"):   # 순환의 거울: 반사 쿨타임 -3
        cd = max(1, cd - 3)
    if k == "bless" and rcount("blessinf"):      # 무한의 축복: 쿨타임 1
        cd = min(cd, 1)
    if k == "powercopy" and rcount("fastcopy"):  # 신속 복제: 위력 복제 쿨타임 -2
        cd = max(1, cd - 2)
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
        unit = "%" if k in ("merge", "reflect") else ""
        # 설명 끝의 추가피해 표시는 짧게 (강화 카드 문구는 BONUS_LABEL 그대로)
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
    return a["desc"].format(v=eff(k, lv), **(a["more"](lv) if "more" in a else {}))


def more_of(k, key):
    """능력의 추가 수치 (상태이상 스택 등)"""
    return ABILITIES[k]["more"](lv_of(k))[key]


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
        return f"{BONUS_LABEL[k]} +{b_}{'%' if k in ('merge', 'reflect') else ''}"
    more = ABILITIES[k].get("more")
    extra = {f"{x}{i}": v for i, l in ((1, lv), (2, lv + step)) for x, v in more(l).items()} if more else {}
    return ABILITIES[k]["up"].format(a=a_, b=b_, ro=josa_ro(b_), **extra)


def agile_dodge():
    """민첩 훈련으로 피하는 확률(%) (100%까지)"""
    return min(eff("agile"), 100)


USE_MAX_LV = 10 ** 9    # 사용 능력의 최대 레벨 (제한 없음)


def is_use(k):
    return ABILITIES[k]["kind"] != "passive"


def cap_use_levels():
    """사용 능력 레벨이 최대(100)를 넘으면 100으로 (예전 기록 정리)"""
    for k, lv in list(s.get("ab_lv", {}).items()):
        if k in ABILITIES and is_use(k) and lv > USE_MAX_LV:
            s.ab_lv[k] = USE_MAX_LV


def lv_up(k):
    """능력 레벨 +1 (사용 능력은 최대 100까지). 올랐으면 True"""
    if is_use(k) and s.ab_lv.get(k, 0) >= USE_MAX_LV:
        return False
    s.ab_lv[k] = s.ab_lv.get(k, 0) + 1
    return True


def is_maxed(k):
    """더 강화해도 효과가 그대로면 최대 단계 (확률 100%, 쿨타임 1 등). 사용 능력은 100레벨이 최대"""
    lv = lv_of(k)
    if lv > 0 and is_use(k) and lv >= USE_MAX_LV:
        return True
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
ABILITY_FROM_LEVEL = {"swap": 8, "focus": 10}      # 교체, 집중 사격 (정밀 훈련·살기의 축복·탐욕은 처음부터)
ONLY_KIND_AT_LEVEL = {1: "passive", 2: "post"}      # 1레벨 보상은 상시만, 2레벨 보상은 던지기 전만
CRIT_MULT = 2                                       # 치명타 피해 배율
ENDLESS_ONLY = set()                                # (예전: 무한모드부터 등장하던 능력. 이제 항상 무한모드라 없음)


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
    return f"{label} · 쿨타임 X" if cd_of(k) < 0 else f"{label} · 쿨타임 {cd_of(k)}턴"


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
    hp = base_opp_hp(level) * (1 + 2 * ccount("bulk"))     # 저주 '거대화': 1개마다 +200%
    hp = max(1, hp - s.get("opp_max_down", 0))            # 악마의 점화: 영구 최대체력 감소
    m = s.get("gold_hp_mult", 1) if ccount("moneyresist") else 1   # 저주 '돈의 저항' (라운드 시작 때 정함)
    return int(hp * m + 0.5) if m != 1 else hp


HP_STEP_PLUS = 5         # 듀얼 모드 체력 증가량: 10라운드마다 n의 배수 +1, 더하는 값 +5 (2n+5 → 3n+10 → 4n+15 ...)


def base_opp_hp(level):
    if level <= len(OPP_HP):
        return OPP_HP[level - 1]
    # 11라운드부터 레벨 n → n+1 증가량 (듀얼 모드, 10라운드마다 한 단계씩 커짐)
    # 11~20: 2n+5 / 21~30: 3n+10 / 31~40: 4n+15 / ... → t = n // 10 일 때 (t+1)n + 5t
    hp = OPP_HP[-1] + sum((n // 10 + 1) * n + HP_STEP_PLUS * (n // 10) for n in range(len(OPP_HP), level))
    return int(hp * hp_mult(level) * tier_growth(level) + 0.5)


def tier_growth(level):
    """10~49 구간의 매 레벨 추가 증가 (복리): 10~19 +2% / 20~29 +4% / 30~39 +6% / 40~49 +8%
    (50부터는 hp_mult의 매 레벨 +10%가 이어받음)"""
    m = 1.0
    for start, rate in ((10, 0.02), (20, 0.04), (30, 0.06), (40, 0.08)):
        if level >= start:
            m *= (1 + rate) ** (min(level, start + 9) - start + 1)
    return m


def hp_mult(level):
    """적 체력 배율
    20~29: x2 / 30~49: 5레벨마다 2배 / 50~85: 4레벨마다 2배 / 86~90: 2레벨마다 2배 / 91~: 매 레벨 2배
    + 50~: 매 레벨 10%씩 더 / 70~89: 20%씩 더 / 90~99: 40%씩 더 / 100~: 60%씩 더 (모두 복리)"""
    if level < 20:
        return 1
    if level < 30:
        return 2
    if level < 50:
        return 4 * 2 ** ((level - 30) // 5)          # 30: x4 → 45~49: x32
    # 2배가 되는 횟수: 50부터 4레벨마다(54 ... 82, 86) → 86부터 2레벨마다(88, 90) → 90부터 매 레벨(91, 92 ...)
    d = (min(level, 86) - 50) // 4                   # 50~86 (86까지 9번)
    if level > 86:
        d += (min(level, 90) - 86) // 2              # 88, 90
    if level > 90:
        d += level - 90                              # 91~ (매 레벨)
    m = 64 * 2 ** d
    if level >= 70:
        m *= 1.2 ** (min(level, 89) - 69)            # 70~89: 매 레벨 +20%
    if level >= 90:
        m *= 1.4 ** (min(level, 99) - 89)            # 90~99: 매 레벨 +40%
    if level >= 100:
        m *= 1.6 ** (level - 99)                     # 100~: 매 레벨 +60%
    m *= 1.1 ** (level - 49)                         # 50~: 매 레벨 +10% (위 증가와 따로 곱해짐)
    return m


# ---------------------------------------------------------------- 유물 / 상점 (레벨 10, 20, 30 ... 클리어마다 상점)
SHOP_EVERY = 10                 # 첫 상점: 레벨 10 클리어
SHOP_GAP = 5                    # 그 뒤로는 5레벨마다 (15, 20, 25 ...)
SHOP_REROLL_BASE, SHOP_REROLL_UP = 500, 1.5   # 상점 리롤: 500골드, 쓸 때마다 50%씩 비싸짐
GOLDEN_BASE, GOLDEN_UP = 10000, 1.5           # 황금 리롤: 10000골드, 쓸 때마다 50%씩 비싸짐
RELIC_PRICE_UP = 2              # 같은 유물은 살 때마다 가격 2배 (+100%)
GRADES = {   # 등급: (중요도, 테두리 색)
    "일반": (32, "#9e9e9e"), "희귀": (16, "#43a047"), "영웅": (8, "#8e24aa"),
    "전설": (4, "#fbc02d"), "신화": (2, "#fb8c00"),
    "초월": (4, "#e53935"),   # 초월(고유): 연결된 두 능력의 고유유물을 모두 가져야 등장, 중요도 4
    "악마": (2, "#4a0d2e"),   # 악마(고유): 초월 조건 + 악마 계약 3종을 모두 가져야 등장, 중요도 2
}
CONTRACT = ("devilcontract", "devilpen", "devilsign")   # 악마 계약 3종 (초월 등급, 악마 유물 아님)
RELICS = {
    "dumbbell": {"name": "덤벨", "icon": "🏋️‍♂️", "grade": "일반", "price": 3000, "stack": True,
                 "desc": "체력 훈련의 최대체력\n증가량이 50% 증가합니다"},
    "cloak":    {"name": "민첩 망토", "icon": "🧣", "grade": "일반", "price": 3000, "stack": True,
                 "desc": "민첩 훈련의 회피 확률\n증가량이 50% 증가합니다"},
    "sprout":   {"name": "자연의 새싹", "icon": "🌿", "grade": "일반", "price": 3000, "stack": True,
                 "desc": "재생력의 체력\n회복량이 100% 증가합니다"},
    "gloves":   {"name": "얼음 여왕의 장갑", "icon": "🧤", "grade": "초월", "price": 200000, "stack": False,
                 "desc": "적을 빙결시키고\n양손잡이를 사용하면\n모든 눈덩이를 선택합니다"},
    "gpouch":   {"name": "도박꾼의 주머니", "icon": "👝", "grade": "영웅", "price": 12000, "stack": True,
                 "desc": "랜덤 훈련을 선택시\n10000골드를 얻습니다"},
    "gheart":   {"name": "도박꾼의 심장", "icon": "💗", "grade": "신화", "price": 80000, "stack": False,
                 "desc": "사망시 50% 확률로\n절반의 체력으로 부활합니다"},
    "gdice":    {"name": "도박꾼의 사기 주사위", "icon": "🎰", "grade": "전설", "price": 25000, "stack": True,
                 "desc": "랜덤 훈련이\n1개 더 능력을 제공합니다"},
    "purifier": {"name": "정화자의 장갑", "icon": "🧼", "grade": "전설", "price": 35000, "stack": False,
                 "desc": "5라운드마다 무작위\n저주 하나를 정화합니다"},
    "greedpouch": {"name": "탐욕의 주머니", "icon": "💰", "grade": "희귀", "price": 5000, "stack": True,
                   "desc": "탐욕을 선택시 4000골드를 얻습니다"},
    "target":   {"name": "과녁", "icon": "🎯", "grade": "일반", "price": 4000, "stack": True,
                 "desc": "정밀 훈련의 치명타 확률\n증가량이 50% 증가합니다"},
    "magnifier": {"name": "돋보기", "icon": "🔎", "grade": "영웅", "price": 15000, "stack": True, "max": 2,
                  "desc": "눈덩이를 섞을시 50% 확률로\n눈덩이 하나의 데미지\n정보를 공개합니다"},
    "perfcloak": {"name": "퍼포먼스 망토", "icon": "🎭", "grade": "일반", "price": 1000, "stack": True,
                  "desc": "회피 성공시\n500골드를 얻습니다"},
    "goldpick": {"name": "황금 곡괭이", "icon": "⛏️", "grade": "신화", "price": 60000, "stack": False,
                 "desc": "파밍의 골드 획득량이\n100% 증폭됩니다"},
    "swiftpick": {"name": "신속 곡괭이", "icon": "⚒️", "grade": "영웅", "price": 20000, "stack": False,
                  "desc": "파밍의 쿨타임이\n1 감소합니다"},
    "redcloak": {"name": "붉은 망토", "icon": "🟥", "grade": "일반", "price": 1000, "stack": True,
                 "desc": "받은 피해의 10배만큼\n골드를 얻습니다"},
    "shieldr": {"name": "방패", "icon": "🛡", "grade": "일반", "price": 2000, "stack": True,
                 "desc": "라운드 시작시\n보호막을 20 얻습니다"},
    "guardstone": {"name": "보호 스톤", "icon": "🔰", "grade": "일반", "price": 2000, "stack": True,
                 "desc": "턴 시작시\n보호막을 4 얻습니다"},
    "easecloak": {"name": "여유의 망토", "icon": "🥋", "grade": "희귀", "price": 7000, "stack": True,
                 "desc": "회피 성공시\n체력을 10 회복합니다"},
    "lifeext": {"name": "생명 추출기", "icon": "🧪", "grade": "영웅", "price": 14000, "stack": True,
                 "desc": "적을 처치시\n최대체력이 1 증가합니다"},
    "lightcloak": {"name": "빛의 망토", "icon": "🌟", "grade": "전설", "price": 35000, "stack": True,
                 "desc": "모든 회복량이\n20% 증가합니다"},
    "topaz": {"name": "수명의 토파즈", "icon": "🟡", "grade": "신화", "price": 140000, "stack": False,
                 "desc": "사망시 1회\n절반의 체력으로 부활합니다"},
    "sweetpotato": {"name": "고구마", "icon": "🍠", "grade": "희귀", "price": 8000, "stack": True,
                 "desc": "턴 시작시\n체력을 3 회복합니다"},
    "potato": {"name": "감자", "icon": "🥔", "grade": "희귀", "price": 8000, "stack": True,
                 "desc": "턴 종료시\n체력을 3 회복합니다"},
    "rageclaw": {"name": "분노의 발톱", "icon": "🐾", "grade": "희귀", "price": 6000, "stack": True,
                 "desc": "체력을 잃을시\n적에게 10 피해를 줍니다"},
    "scatterthorn": {"name": "산란 가시", "icon": "🎋", "grade": "희귀", "price": 7000, "stack": True,
                 "desc": "사용 능력의 쿨타임이\n초기화 될시\n적에게 10 피해를 줍니다"},
    "guardmark": {"name": "보호의 징표", "icon": "🔱", "grade": "희귀", "price": 6000, "stack": True,
                 "desc": "체력을 잃을시\n보호막을 5 얻습니다"},
    "glowink": {"name": "빛나는 잉크", "icon": "🖋️", "grade": "희귀", "price": 10000, "stack": True,
                 "desc": "라운드 시작시\n이번 라운드 동안에만\n사용 능력 2개의 레벨을\n1 증가시킵니다"},
    "canteen": {"name": "수통", "icon": "🧴", "grade": "영웅", "price": 14000, "stack": False,
                 "desc": "나는 턴 종료시\n보호막을 잃지 않습니다"},
    "healring": {"name": "회복의 반지", "icon": "💍", "grade": "영웅", "price": 18000, "stack": False,
                 "desc": "턴 시작시\n잃은 체력의 20%만큼\n회복합니다"},
    "weightbob": {"name": "무게 추", "icon": "⚖️", "grade": "영웅", "price": 19000, "stack": True,
                 "desc": "첫 턴에만\n나의 눈덩이의 피해량이\n20% 증가합니다"},
    "lifesupport": {"name": "생명 유지 장치", "icon": "🏥", "grade": "전설", "price": 55000, "stack": False,
                 "desc": "단 한번\n죽기 직전 체력 1로\n살아남습니다"},
    "ficklemask": {"name": "변덕쟁이 가면", "icon": "🤡", "grade": "전설", "price": 40000, "stack": False,
                 "desc": "매 라운드 종료시\n첫번째 리롤은\n무료가 됩니다"},
    "upstone": {"name": "강화 스톤", "icon": "🔮", "grade": "전설", "price": 45000, "stack": False,
                 "desc": "20% 확률로\n능력 선택지가\n무료로 강화됩니다"},
    "eclock": {"name": "전자 시계", "icon": "⌚", "grade": "신화", "price": 70000, "stack": False,
                 "desc": "사용 능력 발동시\n무작위 사용 능력의\n쿨타임 1 감소"},
    "powercore": {"name": "파워 코어", "icon": "🔋", "grade": "신화", "price": 80000, "stack": False,
                 "desc": "앞으로 얻는 모든\n상시 능력이 강화됩니다"},
    "devilstaff": {"name": "악마의 지팡이", "icon": "🪄", "grade": "신화", "price": 66666, "stack": False,
                 "desc": "나와 상대가 받는 피해\n모두 50% 증폭됩니다"},
    "redwine": {"name": "레드 와인", "icon": "🍷", "grade": "신화", "price": 140000, "stack": False,
                 "desc": "나의 체력이 50%이하일때\n나의 눈덩이로 준 피해의\n10%만큼 회복합니다"},
    "braveheart": {"name": "강심장의 반지", "icon": "❣️", "grade": "신화", "price": 80000, "stack": True,
                 "desc": "체력이 50%이하인 상태에서\n피해를 받을시\n최대체력을 1 얻습니다"},
    "blackskull": {"name": "검은 해골", "icon": "☠️", "grade": "신화", "price": 100000, "stack": False,
                 "desc": "내 체력이 50% 이하일때\n피해량이 100% 증가합니다"},
    "execsword": {"name": "처형의 검", "icon": "🪓", "grade": "전설", "price": 44444, "stack": False,
                 "desc": "눈덩이 적중 후\n적의 체력이 4% 이하라면\n처형시킵니다"},
    "lotto": {"name": "로또", "icon": "🎟️", "grade": "전설", "price": 30000, "stack": True,
                 "desc": "벼락부자 능력의\n골드량을 100% 증가시킵니다"},
    "goldwallet": {"name": "황금 지갑", "icon": "👛", "grade": "전설", "price": 35000, "stack": True,
                 "desc": "적 처치로 얻는\n골드량이 50% 증가합니다"},
    "yeti": {"name": "설인의 형상", "icon": "🦍", "grade": "영웅", "price": 20000, "stack": True,
                 "desc": "눈보라가 찾아올시\n나의 첫번째 눈덩이의\n피해량이 1000 증가합니다"},
    "roguedagger": {"name": "도적의 단검", "icon": "🔪", "grade": "영웅", "price": 18000, "stack": False,
                 "desc": "회피시 적에게\n현재 체력의 4%만큼의\n추가피해를 입힙니다"},
    "phantomsword": {"name": "환영의 검", "icon": "⚔️", "grade": "영웅", "price": 16000, "stack": False,
                 "desc": "라운드 시작시 적에게\n최대체력의 5%만큼의\n피해를 입힙니다"},
    "gtemper":  {"name": "도박꾼의 장갑", "icon": "🃏", "grade": "희귀", "price": 6000, "stack": True,
                 "desc": "랜덤 훈련의\n등장 확률을 증가시킵니다"},
    "sand":     {"name": "모래", "icon": "⏳", "grade": "일반", "price": 2000, "stack": True,
                 "desc": "자갈돌 첨가의 피해량\n증가량이 100% 증가합니다"},
    "farmrest": {"name": "농부의 쉼터", "icon": "🛖", "grade": "전설", "price": 45000, "stack": False,
                 "desc": "파밍시 체력을 10 회복하고\n최대체력을 2 얻습니다"},
    "giantsword": {"name": "거인학살자의 검", "icon": "🗡️", "grade": "신화", "price": 120000, "stack": False,
                   "desc": "라운드 시작시\n적과 나의 체력 차이의\n40%만큼 피해를 줍니다"},
    "padding2": {"name": "2겹 패딩", "icon": "🥼", "grade": "영웅", "price": 12000, "stack": False,
                 "desc": "패딩 착용의\n데미지 감소량만큼\n보호막을 얻습니다"},
    "padleather": {"name": "패딩 가죽", "icon": "🟫", "grade": "전설", "price": 30000, "stack": False,
                   "desc": "패딩 착용시\n상대방의 피해량 -50%"},
    "padbounce": {"name": "탄력 패딩", "icon": "🎈", "grade": "신화", "price": 60000, "stack": False,
                  "desc": "패딩 착용으로\n감소시킨 피해만큼\n상대방에게 피해를 줍니다"},
    "rocksplit": {"name": "분열 짱돌", "icon": "✂️", "grade": "영웅", "price": 12000, "stack": False,
                  "desc": "짱돌 첨가 사용 후\n다음 두 개의 눈덩이에도\n짱돌 첨가의 20% 효과가\n적용됩니다"},
    "rocksmash": {"name": "강타 짱돌", "icon": "💥", "grade": "전설", "price": 37000, "stack": False,
                  "desc": "짱돌 첨가된 눈덩이가\n상대방의 잃은 체력의\n10%만큼의 추가피해를 줍니다"},
    "rockgiant": {"name": "거대 짱돌", "icon": "⛰️", "grade": "신화", "price": 70000, "stack": False,
                  "desc": "짱돌 첨가된 눈덩이가\n상대방의 최대체력의\n20%만큼의 추가피해를 줍니다"},
    "rollatk":  {"name": "공격 구르기", "icon": "🤾", "grade": "영웅", "price": 12000, "stack": False,
                 "desc": "구르기 사용시\n다음 나의 눈덩이의\n피해가 20% 증가합니다"},
    "rollchain": {"name": "연속 구르기", "icon": "🔁", "grade": "전설", "price": 35000, "stack": False,
                  "desc": "구르기로 회피 성공시\n구르기의 쿨타임이\n2 감소합니다"},
    "rolltac":  {"name": "전술 구르기", "icon": "🎖️", "grade": "신화", "price": 80000, "stack": False,
                 "desc": "구르기 사용시\n거대 눈덩이를\n회피할 수 있습니다\n(거대 얼음덩이는 회피 불가)"},
    "radarswift": {"name": "신속 레이더", "icon": "⚡", "grade": "영웅", "price": 15000, "stack": False,
             "desc": "감지 레이더가\n조사한 눈덩이의 수만큼\n쿨타임이 감소합니다"},
    "radaramp": {"name": "증폭 레이더", "icon": "📡", "grade": "전설", "price": 25000, "stack": False,
             "desc": "감지 레이더가\n조사한 눈덩이의 피해량이\n20% 증가합니다"},
    "radarclean": {"name": "해체 레이더", "icon": "🧹", "grade": "신화", "price": 40000, "stack": False,
             "desc": "감지 레이더가\n조사한 눈덩이의\n부정적 효과를 제거합니다"},
    "ambiswift": {"name": "신속 양손잡이", "icon": "🤹", "grade": "영웅", "price": 12000, "stack": False,
             "desc": "양손잡이의 쿨타임이\n2 감소합니다"},
    "ambicurse": {"name": "저주 양손잡이", "icon": "🪬", "grade": "전설", "price": 30000, "stack": False,
             "desc": "양손잡이로 고르지 않은\n눈덩이의 피해량이\n50% 감소합니다"},
    "ambismash": {"name": "강타 양손잡이", "icon": "👊", "grade": "신화", "price": 80000, "stack": False,
             "desc": "양손잡이로 던진 눈덩이가\n각각 최대체력의 10%만큼의\n추가피해를 줍니다"},
    "trapbleed": {"name": "상처 가시", "icon": "🩹", "grade": "영웅", "price": 14000, "stack": False,
             "desc": "가시 함정이 발동시\n준 데미지량만큼\n상처를 부여합니다"},
    "trapchain": {"name": "연쇄 가시", "icon": "⛓️", "grade": "전설", "price": 40000, "stack": False,
             "desc": "가시 함정이 발동시\n쿨타임이 2 감소합니다"},
    "trapsmash": {"name": "강타 가시", "icon": "🌵", "grade": "신화", "price": 80000, "stack": False,
             "desc": "가시 함정이\n최대체력의 10%만큼의\n추가피해를 줍니다"},
    "igniteswift": {"name": "신속의 불꽃", "icon": "🕯️", "grade": "영웅", "price": 12000, "stack": False,
             "desc": "점화의 쿨타임이\n1 감소합니다"},
    "igniteburn": {"name": "소각의 불꽃", "icon": "🔥", "grade": "전설", "price": 33000, "stack": False,
             "desc": "점화 사용시\n같은 데미지와 상태이상을\n다음 턴 시작시 줍니다"},
    "ignitesear": {"name": "작열의 불꽃", "icon": "☄️", "grade": "신화", "price": 70000, "stack": False,
             "desc": "점화가 잃은 체력의\n10%만큼의\n추가피해를 줍니다"},
    "mirrorcycle": {"name": "순환의 거울", "icon": "🔁", "grade": "전설", "price": 30000, "stack": False,
                    "desc": "반사의 쿨타임이\n3 감소합니다"},
    "glassshard": {"name": "유리 조각", "icon": "🔷", "grade": "영웅", "price": 18000, "stack": False,
             "desc": "반사를 사용하지 않아도\n받은 피해량의 10%만큼\n반사합니다"},
    "mirrorgrudge": {"name": "원한의 거울", "icon": "🪞", "grade": "신화", "price": 130000, "stack": False,
                       "desc": "반사된 눈덩이가\n나의 눈덩이의 피해량만큼\n데미지가 증가합니다"},
    "swapamp": {"name": "증폭 교체", "icon": "🔃", "grade": "영웅", "price": 15000, "stack": False,
                 "desc": "교체된 눈덩이의\n피해량이 20% 증가합니다"},
    "swapgreed": {"name": "욕심 교체", "icon": "🫳", "grade": "전설", "price": 30000, "stack": False,
                 "desc": "교체된 눈덩이의 피해량이\n교체 전 눈덩이의 피해량의\n절반만큼 증가합니다"},
    "swapsteal": {"name": "강탈 교체", "icon": "🦹", "grade": "신화", "price": 70000, "stack": False,
                 "desc": "상대방의 눈덩이를 뺏어\n교체할 수 있습니다"},
    "beanpaste": {"name": "팥 첨가", "icon": "🫘", "grade": "영웅", "price": 14000, "stack": False,
                 "desc": "붕어빵 사용시\n초과된 회복량이\n보호막으로 전환됩니다"},
    "custard": {"name": "슈크림 첨가", "icon": "🍮", "grade": "전설", "price": 40000, "stack": False,
                 "desc": "붕어빵 사용시\n최대체력이 2 증가합니다"},
    "pizzafish": {"name": "피자 붕어빵", "icon": "🍕", "grade": "신화", "price": 80000, "stack": False,
                 "desc": "붕어빵 사용시\n나의 눈덩이의 피해량이\n50% 증가합니다"},
    "focussure": {"name": "확신의 사격", "icon": "✅", "grade": "영웅", "price": 15000, "stack": False,
                 "desc": "집중 사격 사용시\n반드시 치명타가 발생합니다"},
    "focusweak": {"name": "약점 분석 사격", "icon": "🧐", "grade": "전설", "price": 33000, "stack": False,
                 "desc": "집중 사격 사용시\n적이 받는 피해가\n20% 증가합니다"},
    "focusamp": {"name": "증폭 사격", "icon": "🔭", "grade": "신화", "price": 50000, "stack": False,
                 "desc": "집중 사격 사용시\n치명타 피해량이\n200% 증가합니다"},
    "heartguard": {"name": "심장 보호대", "icon": "🦺", "grade": "영웅", "price": 15000, "stack": False,
                 "desc": "피의 희생의\n체력 소모량이\n50% 감소합니다\n(피해 증가량은 그대로)"},
    "sacbleed": {"name": "집중 출혈", "icon": "💉", "grade": "전설", "price": 50000, "stack": False,
                 "desc": "피의 희생 사용시\n영구적으로 치명타 확률이\n1% 증가합니다"},
    "sacamp": {"name": "희생의 증폭", "icon": "❤️‍🔥", "grade": "신화", "price": 76000, "stack": False,
                 "desc": "피의 희생으로\n체력을 100 이상 잃었다면\n피의 희생의 레벨이\n1 증가합니다"},
    "lustcycle": {"name": "살기의 순환", "icon": "♻️", "grade": "영웅", "price": 18000, "stack": False,
                 "desc": "치명타 발생시\n살기의 축복의\n쿨타임이 1 감소합니다"},
    "lustvamp": {"name": "흡혈의 살기", "icon": "🧛", "grade": "전설", "price": 35000, "stack": False,
                 "desc": "살기의 축복이 적용된\n눈덩이로 준 피해의\n10%만큼 회복합니다"},
    "lustexec": {"name": "확신의 죽음", "icon": "⚰️", "grade": "신화", "price": 80000, "stack": False,
                 "desc": "살기의 축복이 적용된\n눈덩이 적중 후\n적의 체력이 최대체력의\n20% 이하인 경우\n턴 종료시 적을 처형합니다"},
    "blessneck": {"name": "증폭 축복의 목걸이", "icon": "📿", "grade": "영웅", "price": 16000, "stack": False,
                 "desc": "눈덩이 중 하나는\n눈의 축복의 효과를\n2배로 받습니다"},
    "blesspure": {"name": "정화자의 축복", "icon": "🕊️", "grade": "전설", "price": 39000, "stack": False,
                 "desc": "눈의 축복이\n해당 눈덩이의\n부정적인 효과를 제거합니다"},
    "blessinf": {"name": "무한의 축복", "icon": "♾️", "grade": "신화", "price": 80000, "stack": False,
                 "desc": "눈의 축복의\n쿨타임이 1로 감소합니다"},
    "freezecurse": {"name": "저주의 빙결", "icon": "🥶", "grade": "영웅", "price": 16000, "stack": False,
                 "desc": "빙결 해제 후\n다음 적의 피해량이\n50% 감소합니다"},
    "coldblood": {"name": "냉각 혈", "icon": "🩵", "grade": "전설", "price": 35000, "stack": False,
                 "desc": "빙결의 지속시간 동안\n적의 회복 효과가\n50% 감소합니다"},
    "supercool": {"name": "초냉각의 장갑", "icon": "🧊", "grade": "신화", "price": 90000, "stack": False,
                 "desc": "빙결의 피해증가 효과의\n지속시간이\n1턴 증가합니다"},
    "frostheal": {"name": "동결 치료", "icon": "💚", "grade": "영웅", "price": 14000, "stack": False,
                 "desc": "동결된 눈덩이를 고를시\n체력을 10 회복합니다"},
    "frostmark": {"name": "얼음 표식", "icon": "❄️", "grade": "전설", "price": 55000, "stack": False,
                 "desc": "동결된 눈덩이는\n섞고 난 후\n데미지 정보가 공개됩니다"},
    "refrost": {"name": "재동결", "icon": "🔂", "grade": "신화", "price": 80000, "stack": False,
                 "desc": "동결 사용시\n50% 확률로\n쿨타임이 초기화됩니다"},
    "mergegiant": {"name": "결합 강화", "icon": "🏔️", "grade": "영웅", "price": 9000, "stack": False,
                 "desc": "결합된 눈덩이는\n거대 눈덩이가 됩니다"},
    "mergemark": {"name": "결합 표식", "icon": "🔖", "grade": "전설", "price": 65000, "stack": False,
                 "desc": "결합된 눈덩이는\n섞고 난 후\n데미지 정보가 공개됩니다"},
    "mergeall": {"name": "초결합", "icon": "🧲", "grade": "신화", "price": 90000, "stack": False,
                 "desc": "눈덩이 결합이\n눈덩이 3개를 모두 결합하고\n새 눈덩이 2개를 뽑습니다"},
    "superfocus": {"name": "위력 초 집중", "icon": "🔅", "grade": "영웅", "price": 14000, "stack": False,
                 "desc": "위력 집중이 나머지\n눈덩이의 피해량의\n90%를 감소시킵니다"},
    "powerkeep": {"name": "위력 유지", "icon": "🗜️", "grade": "전설", "price": 40000, "stack": False,
                 "desc": "위력 집중이 나머지\n눈덩이의 피해량을\n감소시키지 않습니다"},
    "powerspread": {"name": "위력 확산", "icon": "🎆", "grade": "신화", "price": 70000, "stack": False,
                 "desc": "위력 집중 사용시\n모든 눈덩이의 피해량이\n100% 증가합니다"},
    "fastcopy": {"name": "신속 복제", "icon": "🌠", "grade": "영웅", "price": 12000, "stack": False,
                 "desc": "위력 복제의\n쿨타임이 2 감소합니다"},
    "copyshare": {"name": "위력 나눔", "icon": "♊", "grade": "전설", "price": 40000, "stack": False,
                 "desc": "위력 복제 사용시\n선택하지 않은 눈덩이도\n증가량의 절반만큼\n피해량이 증가합니다"},
    "recopy": {"name": "위력 재복제", "icon": "⚜️", "grade": "신화", "price": 89000, "stack": False,
                 "desc": "위력 복제 사용시\n선택한 눈덩이 중 강한\n눈덩이의 피해량이\n100% 증가합니다"},
    "devil4": {"name": "4의 악마", "icon": "🧨", "grade": "영웅", "price": 4444, "stack": False,
                 "desc": "악마와의 거래의 효과가\n4번째 턴에는\n4배로 증가합니다"},
    "devilmercy": {"name": "악마의 자비", "icon": "😇", "grade": "전설", "price": 44444, "stack": False,
                 "desc": "악마와의 거래의\n체력 소모량이\n40% 감소합니다"},
    "archdevil": {"name": "대악마와의 거래", "icon": "👹", "grade": "신화", "price": 444444, "stack": False,
                 "desc": "최대체력을 44 소모하여\n악마와의 거래를\n한 번 더 사용할 수 있습니다"},
    "devilcontract": {"name": "악마의 계약서", "icon": "📜", "grade": "초월", "price": 444444, "stack": False,
                 "desc": "악마의 볼펜과 서명을\n모두 얻으면 악마 유물이\n상점에 등장하고, 악마 유물\n1개당 골드 획득량 +4%"},
    "devilpen": {"name": "악마의 볼펜", "icon": "🖊️", "grade": "초월", "price": 444444, "stack": False,
                 "desc": "악마의 계약서와 서명을\n모두 얻으면 악마 유물이\n상점에 등장하고, 악마 유물\n1개당 최종 피해량 +4%"},
    "devilsign": {"name": "악마의 서명", "icon": "✍️", "grade": "초월", "price": 444444, "stack": False,
                 "desc": "악마의 계약서와 볼펜을\n모두 얻으면 악마 유물이\n상점에 등장하고, 악마 유물\n1개당 최대체력 +44"},
    "demonarmor": {"name": "악마의 갑옷", "icon": "🛡️", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "악마와의 거래를 쓴 턴\n패딩 착용 효과 +44444%\n피해 감소량의 44%만큼\n데미지를 반사합니다"},
    "demonrock": {"name": "악마의 짱돌", "icon": "🪨", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "악마와의 거래를 쓴 턴\n짱돌 첨가 효과 +44444%\n짱돌 유물 추가피해 +44%"},
    "demoncloak": {"name": "악마의 외투", "icon": "🧥", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "악마와의 거래를 쓴 턴\n구르기로 모든 눈덩이를 피하고\n피한 눈덩이 피해의 444%를\n반사합니다"},
    "demonradar": {"name": "악마의 레이더", "icon": "📡", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "악마와의 거래 사용시\n모든 눈덩이 정보를 알려주고\n레이더 유물 효과를 모두 적용\n모든 눈덩이 피해 +44%"},
    "demonglove": {"name": "악마의 장갑", "icon": "🧤", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "악마와의 거래 사용 후\n양손잡이로 모든 눈덩이를 고르고\n그 눈덩이 피해가 +44%"},
    "demontrap": {"name": "악마의 함정", "icon": "🕸️", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "악마와의 거래를 쓴 턴\n가시 함정 피해 +44444%\n피해 후 상대가 잃은 체력의\n44%만큼 추가피해"},
    "demonflame": {"name": "악마의 점화", "icon": "🔥", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "점화 후 악마와의 거래 사용시\n점화 피해의 44444%만큼\n피해를 주고 그만큼 상대\n최대체력을 영구 감소"},
    "demonmirror": {"name": "악마의 거울", "icon": "🪞", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "악마와의 거래를 쓴 턴\n반사 피해를 444% 증폭하고\n반사한 피해만큼 회복합니다"},
    "demonswap": {"name": "악마의 교체", "icon": "🔀", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "악마와의 거래를 쓴 턴\n교체로 인한 추가피해가\n+44444%"},
    "demonsnack": {"name": "악마의 간식", "icon": "🍘", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "악마와의 거래를 쓴 턴\n붕어빵 회복량 +44444%\n최대체력 +4"},
    "demonfocus": {"name": "악마의 집중", "icon": "🔭", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "악마와의 거래 사용 후\n집중 사격 사용시\n모든 눈덩이 피해 +444%"},
    "demonheart": {"name": "악마의 심장", "icon": "💔", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "악마와의 거래를 2번 더\n사용 가능(추가분은 체력 소모)\n악마와의 거래 1회당 이번 라운드\n피의 희생 증가량 +44%"},
    "demonlust": {"name": "악마의 살기", "icon": "🗡️", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "살기의 축복 사용시\n체력을 44% 잃지만\n살기의 축복 증가량 +444%"},
    "greeddemon": {"name": "탐욕의 악마", "icon": "🤑", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "파밍시 체력을 44% 잃지만\n파밍 골드 획득량 +444%"},
    "demonbless": {"name": "악마의 축복", "icon": "😈", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "눈의 축복을 쓴 턴\n악마와의 거래 효과 +44%\n악마와의 거래 1회당\n최종 피해량 +4%"},
    "demonfreeze": {"name": "악마의 빙결", "icon": "🧊", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "악마와의 거래 사용 후\n빙결 사용시 적이 받는\n피해량 +444%"},
    "demonfrost": {"name": "악마의 동결", "icon": "💠", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "동결된 눈덩이가 악마와의\n거래 버프를 받으면\n피해량 +44%"},
    "demonmerge": {"name": "악마의 결합", "icon": "🧷", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "결합된 눈덩이가 악마와의\n거래 버프를 받으면\n피해량 +44%"},
    "demonpfocus": {"name": "악마의 위력 집중", "icon": "🔆", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "위력 집중 후 악마와의 거래\n사용시 위력이 집중된\n눈덩이 피해 +444%"},
    "demonpcopy": {"name": "악마의 위력 복제", "icon": "🧬", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "위력 복제 후 악마와의 거래\n사용시 위력이 복제된\n주된 눈덩이 피해 +444%"},
    "finaldevil": {"name": "최종 악마와의 거래", "icon": "👑", "grade": "악마", "price": 44444444, "stack": False,
                 "desc": "악마와의 거래 최대 횟수 44회\n체력·최대체력 소모량 44% 감소\n승리시 악마 유물 1개당\n최대체력 +4"},
    "powerstorm": {"name": "위력 폭풍", "icon": "🌀", "grade": "초월", "price": 260000, "stack": False,
                 "desc": "한 턴에 위력 집중과\n위력 복제를 모두 쓰면\n모든 눈덩이의 피해량이\n200% 증가합니다"},
    "focuscharge": {"name": "초집중 사격", "icon": "🎯", "grade": "초월", "price": 190000, "stack": False,
                 "desc": "위력 집중을 쓴 턴에\n집중 사격 사용시\n집중 사격의 치명타\n확률 효과가 5배가 됩니다"},
    "copybless": {"name": "위력 축복 복제", "icon": "🎐", "grade": "초월", "price": 2100000, "stack": False,
                 "desc": "한 턴에 위력 복제와\n눈의 축복을 모두 쓰면\n눈의 축복의 효과가\n200% 증가합니다"},
    "flamebless": {"name": "불꽃의 축복", "icon": "🎇", "grade": "초월", "price": 170000, "stack": False,
                 "desc": "축복된 눈덩이를 제거할시\n다른 모든 눈덩이에\n축복 효과를 한번 더\n적용합니다"},
    "icetome": {"name": "얼음 마법사의 고서", "icon": "📘", "grade": "초월", "price": 220000, "stack": False,
                 "desc": "빙결된 적이\n동결된 눈덩이로부터\n200%만큼 더 피해를 받습니다"},
    "lustheart": {"name": "살기의 심장", "icon": "💘", "grade": "초월", "price": 240000, "stack": False,
                 "desc": "피의 희생으로\n체력을 50 이상 잃었다면\n살기의 축복의 레벨이\n1 증가합니다"},
    "guardsuit": {"name": "절대방어자의 옷", "icon": "🛡️", "grade": "초월", "price": 170000, "stack": False,
                 "desc": "패딩 착용시 구르기가 적용되고\n구르기 사용시\n패딩 착용이 적용됩니다"},
    "thornrock": {"name": "가시 박힌 짱돌", "icon": "🦔", "grade": "초월", "price": 230000, "stack": False,
                 "desc": "가시 함정으로부터 피해를 받은 적이\n짱돌 첨가된 눈덩이 적중시\n잃은 체력의 50%만큼의\n추가피해가 발생합니다"},
    "blessrobe": {"name": "축복자의 옷", "icon": "👘", "grade": "초월", "price": 270000, "stack": False,
                 "desc": "눈의 축복과 살기의 축복이\n모두 적용된 상태인 경우\n피해량이 200% 증가합니다"},
    "wealthbless": {"name": "부의 축복", "icon": "💸", "grade": "초월", "price": 180000, "stack": False,
                 "desc": "눈의 축복을 사용 후\n파밍할시 골드 획득량이\n200% 증폭됩니다"},
    "shuriken": {"name": "수리검", "icon": "✴️", "grade": "일반", "price": 1000, "stack": True,
                 "desc": "턴 시작시\n적에게 2의 피해를 입힙니다"},
    "goldcoin": {"name": "금화", "icon": "🪙", "grade": "일반", "price": 4000, "stack": True,
                 "desc": "탐욕의 골드 획득량\n증가량이 50% 증가합니다"},
    "gamble":   {"name": "즉석 도박", "icon": "🎲", "grade": "일반", "price": 3000, "stack": True,
                 "desc": "구매시 50% 확률로\n현재 가격의 2배를\n골드로 얻습니다"},
    "lustlens": {"name": "살기의 렌즈", "icon": "🧿", "grade": "초월", "price": 300000, "stack": False,
                 "desc": "집중 사격과 살기의 축복이\n모두 적용된 경우\n피해량이 200% 증가합니다"},
    # ---- 상태이상·마법 능력의 고유 유물 (영웅·전설·신화 → 초월 → 악마)
    "plaguelast": {"name": "잔류 물질 첨가", "icon": "⏳", "grade": "영웅", "price": 12000, "stack": False,
                 "desc": "역병 수류탄의\n지속 기간이\n1턴 증가합니다"},
    "plagueslow": {"name": "둔화성 물질 첨가", "icon": "🐌", "grade": "전설", "price": 34000, "stack": False,
                 "desc": "역병 수류탄의\n즉시 피해와 지속 피해가\n둔화 1을 부여합니다"},
    "plaguechem": {"name": "화학물질 첨가", "icon": "⚗️", "grade": "신화", "price": 90000, "stack": False,
                 "desc": "역병 수류탄의\n즉시 피해와 지속 피해가\n잃은 체력의 5%만큼의\n추가피해를 줍니다"},
    "daggerswift": {"name": "신속 단검", "icon": "💨", "grade": "영웅", "price": 18000, "stack": False,
                 "desc": "단검 적중시\n단검 투척의 쿨타임이\n1 감소합니다"},
    "daggerwound": {"name": "상처 단검", "icon": "🩹", "grade": "전설", "price": 40000, "stack": False,
                 "desc": "단검 적중시\n피해량만큼\n상처를 부여합니다"},
    "daggercrit": {"name": "치명적 단검", "icon": "💥", "grade": "신화", "price": 100000, "stack": False,
                 "desc": "단검에 치명타가\n적용될 수 있으며\n치명타시 단검의 효과가\n치명타 배율만큼 증가합니다"},
    "enchmore": {"name": "마법 확장", "icon": "📖", "grade": "영웅", "price": 12000, "stack": False,
                 "desc": "마법 부여로\n약화, 손상, 둔화도\n부여할 수 있습니다"},
    "enchstack": {"name": "중첩 마법 증폭", "icon": "🪄", "grade": "전설", "price": 55000, "stack": False,
                 "desc": "이미 마법이 부여된\n눈덩이에 마법 부여시\n마법 부여의 피해량 증가가\n2배로 적용됩니다"},
    "enchtwo": {"name": "추가 마법 부여", "icon": "✌️", "grade": "신화", "price": 80000, "stack": False,
                 "desc": "마법 부여로\n마법을 2개 부여합니다"},
    "ratbite": {"name": "쥐 이빨 강화", "icon": "🦷", "grade": "영웅", "price": 15000, "stack": False,
                 "desc": "쥐 함정이\n잃은 체력의 10%만큼의\n추가피해를 줍니다"},
    "ratstack": {"name": "들쥐 중독 중첩", "icon": "🐁", "grade": "전설", "price": 60000, "stack": False,
                 "desc": "이미 중독된 상대에게\n쥐 함정 발동시\n중독 부여량과 증폭량이\n2배가 됩니다"},
    "ratdisease": {"name": "질병 내포", "icon": "🦠", "grade": "신화", "price": 90000, "stack": False,
                 "desc": "쥐 함정 발동시\n약화 2와 둔화 2를 부여하고\n쥐 함정의 피해 감소량이\n50%에서 90%로\n증가합니다"},
    "firestrong": {"name": "강력 불꽃", "icon": "🔥", "grade": "영웅", "price": 15000, "stack": False,
                 "desc": "불꽃 함정이\n최대체력의 4%만큼의\n추가피해를 줍니다"},
    "firestack": {"name": "화염 중첩 증폭", "icon": "🌋", "grade": "전설", "price": 60000, "stack": False,
                 "desc": "이미 화염에 걸린 상대에게\n불꽃 함정 발동시\n화염 부여량과 증폭량이\n2배가 됩니다"},
    "firewound": {"name": "불꽃의 상처", "icon": "❤️‍🔥", "grade": "신화", "price": 100000, "stack": False,
                 "desc": "불꽃 함정으로\n준 피해만큼 상처를 부여하고\n손상 2를 부여합니다"},
    "magicpierce": {"name": "마법 관통", "icon": "🏹", "grade": "영웅", "price": 17000, "stack": False,
                 "desc": "마법 증폭 사용시\n다음 눈덩이가\n보호막을 무시합니다"},
    "magicre": {"name": "마법 재증폭", "icon": "🔁", "grade": "전설", "price": 48000, "stack": False,
                 "desc": "마법 증폭을 쓴\n눈덩이 적중 후\n증가한 상태이상의 스택이\n50% 증폭됩니다"},
    "magicdouble": {"name": "마법 중첩 증폭", "icon": "🔮", "grade": "신화", "price": 90000, "stack": False,
                 "desc": "마법이 2개 이상 부여된\n눈덩이에는\n마법 증폭의 효과가\n2배로 적용됩니다"},
    "blackdeath": {"name": "흑사병 테러", "icon": "☣️", "grade": "초월", "price": 180000, "stack": False,
                 "desc": "역병 수류탄이\n지속되는 동안\n쥐 함정이 발동시\n중독이 300% 증폭되고\n손상 2를 부여합니다"},
    "firecrema": {"name": "눈덩이 화형", "icon": "♨️", "grade": "초월", "price": 200000, "stack": False,
                 "desc": "점화를 사용한 턴에\n불꽃 함정이 발동시\n상대가 고른 눈덩이가\n소멸됩니다"},
    "enchcopy": {"name": "마법 부여 복제", "icon": "👯", "grade": "초월", "price": 230000, "stack": False,
                 "desc": "마법 부여 후\n위력 복제 사용시\n복제로 강해진 눈덩이도\n마법 부여의 효과를 받습니다"},
    "greatbleed": {"name": "대출혈 발생", "icon": "🩸", "grade": "초월", "price": 190000, "stack": False,
                 "desc": "단검 투척 후\n가시 함정이 발동시\n출혈이 300% 증폭되고\n약화 2를 부여합니다"},
    "greatench": {"name": "대마법 부여 증폭", "icon": "🌟", "grade": "초월", "price": 250000, "stack": False,
                 "desc": "마법 부여로 강화된\n눈덩이에 마법 증폭을\n적용시 피해량이\n300% 증가합니다"},
    "enchfocus": {"name": "마법 부여 집중", "icon": "🔆", "grade": "초월", "price": 230000, "stack": False,
                 "desc": "마법 부여 후\n위력 집중 사용시\n집중된 눈덩이에\n다른 눈덩이의 마법을\n부여합니다"},
    "demonplague": {"name": "악의 역병", "icon": "🧫", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "악마와의 거래 사용시\n이번 라운드 동안\n역병 수류탄이 중독만큼\n악의 표식도 부여·증폭하고\n피해·중독·증폭 +444%"},
    "demondagger": {"name": "악마의 단검", "icon": "🔪", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "악마와의 거래 사용시\n이번 라운드 동안\n단검 투척이 출혈만큼\n악의 표식도 부여·증폭하고\n피해·출혈·증폭 +444%"},
    "demonench": {"name": "악마의 마법 부여", "icon": "🧙", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "마법 부여된 눈덩이에\n악마와의 거래로\n악의 표식 마법이 붙으면\n피해량 +444%"},
    "demonrat": {"name": "악마의 쥐", "icon": "🐀", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "악마와의 거래를 쓴 턴\n쥐 함정이 중독만큼\n악의 표식도 부여·증폭하고\n쥐 함정 피해 +444%"},
    "demonfire": {"name": "악마의 불꽃", "icon": "🧨", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "악마와의 거래를 쓴 턴\n불꽃 함정이 화염만큼\n악의 표식도 부여·증폭하고\n불꽃 함정 피해 +444%"},
    "demonmagicup": {"name": "악마의 마법 증폭", "icon": "🎱", "grade": "악마", "price": 4444444, "stack": False,
                 "desc": "악마와의 거래를 쓴 턴\n마법 증폭으로 늘어나는\n악의 표식 +444%"},
}
# 유물이 강화하는 능력: 그 능력을 가지고 있으면 상점에 나올 중요도 +50%
RELIC_AB = {"goldcoin": "greed", "dumbbell": "stamina", "cloak": "agile", "sprout": "regen", "target": "precision",
            "goldpick": "farming", "swiftpick": "farming", "greedpouch": "greed", "sand": "pebble",
            "farmrest": "farming", "padding2": "padding", "padleather": "padding", "padbounce": "padding",
            "rocksplit": "rock", "rocksmash": "rock", "rockgiant": "rock",
            "rollatk": "roll", "rollchain": "roll", "rolltac": "roll",
            "radarswift": "radar", "radaramp": "radar", "radarclean": "radar", "ambiswift": "ambi", "ambicurse": "ambi", "ambismash": "ambi", "trapbleed": "trap", "trapchain": "trap", "trapsmash": "trap", "igniteswift": "ignite", "igniteburn": "ignite", "ignitesear": "ignite", "mirrorcycle": "reflect", "glassshard": "reflect", "mirrorgrudge": "reflect",
            "swapamp": "swap", "swapgreed": "swap", "swapsteal": "swap", "beanpaste": "fishbread", "custard": "fishbread", "pizzafish": "fishbread", "focussure": "focus", "focusweak": "focus", "focusamp": "focus", "heartguard": "sacrifice", "sacbleed": "sacrifice", "sacamp": "sacrifice", "lustcycle": "bloodlust", "lustvamp": "bloodlust", "lustexec": "bloodlust", "blessneck": "bless", "blesspure": "bless", "blessinf": "bless", "freezecurse": "freeze", "coldblood": "freeze", "supercool": "freeze", "frostheal": "frost", "frostmark": "frost", "refrost": "frost", "mergegiant": "merge", "mergemark": "merge", "mergeall": "merge", "superfocus": "powerfocus", "powerkeep": "powerfocus", "powerspread": "powerfocus", "fastcopy": "powercopy", "copyshare": "powercopy", "recopy": "powercopy", "devil4": "devildeal", "devilmercy": "devildeal", "archdevil": "devildeal", "demonarmor": ("padding", "devildeal"), "demonrock": ("rock", "devildeal"), "demoncloak": ("roll", "devildeal"), "demonradar": ("radar", "devildeal"), "demonglove": ("ambi", "devildeal"), "demontrap": ("trap", "devildeal"), "demonflame": ("ignite", "devildeal"), "demonmirror": ("reflect", "devildeal"), "demonswap": ("swap", "devildeal"), "demonsnack": ("fishbread", "devildeal"), "demonfocus": ("focus", "devildeal"), "demonheart": ("sacrifice", "devildeal"), "demonlust": ("bloodlust", "devildeal"), "greeddemon": ("farming", "devildeal"), "demonbless": ("bless", "devildeal"), "demonfreeze": ("freeze", "devildeal"), "demonfrost": ("frost", "devildeal"), "demonmerge": ("merge", "devildeal"), "demonpfocus": ("powerfocus", "devildeal"), "demonpcopy": ("powercopy", "devildeal"), "powerstorm": ("powerfocus", "powercopy"), "focuscharge": ("powerfocus", "focus"), "copybless": ("powercopy", "bless"),
            "gloves": ("freeze", "ambi"),       # 콜라보 유물(초월): 두 능력을 모두 가져야 함
            "flamebless": ("bless", "ignite"), "icetome": ("freeze", "frost"), "lustheart": ("sacrifice", "bloodlust"), "guardsuit": ("padding", "roll"), "thornrock": ("trap", "rock"), "blessrobe": ("bless", "bloodlust"), "wealthbless": ("bless", "farming"), "lustlens": ("focus", "bloodlust")}
RELIC_AB.update({      # 상태이상·마법 능력의 고유 유물
    "plaguelast": "plague",
    "plagueslow": "plague",
    "plaguechem": "plague",
    "daggerswift": "dagger",
    "daggerwound": "dagger",
    "daggercrit": "dagger",
    "enchmore": "enchant",
    "enchstack": "enchant",
    "enchtwo": "enchant",
    "ratbite": "rattrap",
    "ratstack": "rattrap",
    "ratdisease": "rattrap",
    "firestrong": "firetrap",
    "firestack": "firetrap",
    "firewound": "firetrap",
    "magicpierce": "magicup",
    "magicre": "magicup",
    "magicdouble": "magicup",
    "blackdeath": ("plague", "rattrap"),
    "firecrema": ("ignite", "firetrap"),
    "enchcopy": ("enchant", "powercopy"),
    "greatbleed": ("dagger", "trap"),
    "greatench": ("enchant", "magicup"),
    "enchfocus": ("enchant", "powerfocus"),
    "demonplague": ("plague", "devildeal"),
    "demondagger": ("dagger", "devildeal"),
    "demonench": ("enchant", "devildeal"),
    "demonrat": ("rattrap", "devildeal"),
    "demonfire": ("firetrap", "devildeal"),
    "demonmagicup": ("magicup", "devildeal"),
})
RELIC_AB_BONUS = 0.5            # 관련 상시 능력이 있으면 중요도 +50%
UNIQUE_AB_BONUS = 1.5           # 고유 유물: 그 사용 능력이 있으면 중요도 +150%
REDCLOAK_MULT = 10              # 붉은 망토: 받은 피해의 10배 골드
FARMREST_HEAL, FARMREST_MAX = 10, 2   # 농부의 쉼터: 파밍시 회복 / 최대체력 (1개마다)
GIANTSWORD_RATE = 0.4           # 거인학살자의 검: 라운드 시작시 체력 차이의 40%
PADLEATHER_RATE = 0.5           # 패딩 가죽: 패딩 착용시 상대 피해 -50%
ROCKSPLIT_RATE, ROCKSPLIT_N = 0.2, 2   # 분열 짱돌: 다음 눈덩이 2개에 짱돌 20%
ROCKSMASH_RATE = 0.1            # 강타 짱돌: 상대가 잃은 체력의 10% 추가피해
ROCKGIANT_RATE = 0.2            # 거대 짱돌: 상대 최대체력의 20% 추가피해
ROLLATK_RATE = 20               # 공격 구르기: 구르기 사용시 내 눈덩이 피해 +20%
ROLLCHAIN_CD = 2                # 연속 구르기: 회피 성공시 구르기 쿨타임 -2
RADARAMP_RATE = 20              # 증폭 레이더: 조사한 눈덩이 피해 +20%
AMBICURSE_RATE = 0.5            # 저주 양손잡이: 고르지 않은 눈덩이 피해 -50%
SMASH_MAX_RATE = 0.1            # 강타 양손잡이·강타 가시: 상대 최대체력의 10% 추가피해
TRAPCHAIN_CD = 2                # 연쇄 가시: 발동시 가시 함정 쿨타임 -2
DOT_TURNS = 2                   # 역병 수류탄·불꽃 함정: 다음 2턴 턴 시작마다 피해
PLAGUECHEM_RATE = 0.05          # 화학물질 첨가: 상대가 잃은 체력의 5% 추가피해
RATBITE_RATE = 0.1              # 쥐 이빨 강화: 상대가 잃은 체력의 10% 추가피해
FIRESTRONG_RATE = 0.04          # 강력 불꽃: 상대 최대체력의 4% 추가피해
MAGICRE_AMP = 50                # 마법 재증폭: 증가한 상태이상 50% 증폭
COMBO_AMP = 300                 # 흑사병 테러·대출혈 발생: 중독·출혈 300% 증폭
TRAPBLEED_ST = "wound"          # 상처 가시: 준 피해만큼 주는 상태이상
IGNITESEAR_RATE = 0.1           # 작열의 불꽃: 상대가 잃은 체력의 10% 추가피해
GLASS_RATE = 0.1                # 유리 조각: 받은 피해의 10% 반사
SWAPAMP_RATE = 20               # 증폭 교체: 교체된 눈덩이 피해 +20%
CUSTARD_MAX = 2                 # 슈크림 첨가: 붕어빵 사용시 최대체력 +2
PIZZA_RATE = 50                 # 피자 붕어빵: 이번 턴 내 눈덩이 피해 +50%
FOCUSWEAK_RATE = 1.2            # 약점 분석 사격: 적이 받는 피해 x1.2
FOCUSAMP_CRIT = 2.0             # 증폭 사격: 치명타 피해 +200%
SACBLEED_CRIT = 1               # 집중 출혈: 피의 희생 1번마다 치명타 확률 영구 +1%
SACAMP_HP = 100                 # 희생의 증폭: 피의 희생 한 번에 체력을 이만큼 이상 잃으면 피의 희생 레벨 +1
LUSTVAMP_RATE = 0.1             # 흡혈의 살기: 준 피해의 10% 회복
LUSTEXEC_LINE = 0.2             # 확신의 죽음: 체력이 최대의 20% 이하면 처형
FREEZECURSE_RATE = 0.5          # 저주의 빙결: 빙결이 끝난 뒤 다음 적 피해 -50%
COLDBLOOD_RATE = 0.5            # 냉각 혈: 빙결 동안 적 회복 -50%
FROSTHEAL_HP = 10               # 동결 치료: 동결된 눈덩이를 고르면 회복
REFROST_P = 0.5                 # 재동결: 쿨타임 초기화 확률
ICETOME_MULT = 3                # 얼음 마법사의 고서: 빙결 중 동결된 눈덩이 피해 +200%
LUSTHEART_HP = 50               # 살기의 심장: 피의 희생 한 번에 체력을 이만큼 이상 잃으면 살기의 축복 레벨 +1
THORNROCK_RATE = 0.5            # 가시 박힌 짱돌: 잃은 체력의 50% 추가피해
COMBO_MULT = 3                  # 축복자의 옷·살기의 렌즈: 피해 +200%
WEALTH_MULT = 3                 # 부의 축복: 파밍 골드 +200%
DEVILSIGN_MAX = 44              # 악마의 서명: 악마 유물 1개당 최대체력 증가
DEMON_BIG = 445.44             # 악마 유물: +44444% (x445.44)
DEMON_444 = 5.44               # 악마 유물: +444% (x5.44)
DEMON_44 = 1.44                # 악마 유물: +44%
DEMON_4 = 0.04                 # 악마 유물: 4% (골드·피해 1개/1회당)


def relic_kind(k):
    """유물 분류: 'collab'(콜라보, 두 능력) / 'unique'(사용 능력 고유) / 'normal'(상시 유물)"""
    ab = RELIC_AB.get(k)
    if ab and not isinstance(ab, str):
        return "collab"
    if ab and ABILITIES[ab]["kind"] != "passive":
        return "unique"
    return "normal"


def frozen():
    """지금 빙결 상태인지 (이번 턴에 빙결을 켬)"""
    return any(s.abilities[i] == "freeze" for i in s.get("active", ()))


def freeze_hurt():
    """빙결의 피해 증가 효과가 적용되는 턴인지 (빙결 중이거나, 초냉각의 장갑으로 이어지는 다음 턴)"""
    return frozen() or s.get("freeze_carry", False)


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
SHIELDR_N = 20                  # 방패: 라운드 시작시 보호막 (1개마다)
GUARDSTONE_N = 4                # 보호 스톤: 턴 시작시 보호막 (1개마다)
SHURIKEN_DMG = 2                # 수리검: 턴 시작시 적에게 주는 피해 (1개마다)
GAMBLE_P, GAMBLE_MULT = 0.5, 2  # 즉석 도박: 구매시 50% 확률로 산 가격의 2배
EASECLOAK_HP = 10               # 여유의 망토: 회피 성공시 회복 (1개마다)
LIFEEXT_MAX = 1                 # 생명 추출기: 처치시 최대체력 (1개마다)
LIGHTCLOAK_RATE = 0.2           # 빛의 망토: 모든 회복량 +20% (1개마다)
POTATO_HP = 3                   # 고구마(턴 시작)·감자(턴 종료) 회복 (1개마다)
CLAW_DMG = 10                   # 분노의 발톱: 체력을 잃으면 적에게 피해 (1개마다)
SCATTER_DMG = 10                # 산란 가시: 쿨타임이 다 돌면 적에게 피해 (1개마다)
GUARDMARK_N = 5                 # 보호의 징표: 체력을 잃으면 보호막 (1개마다)
GLOWINK_N = 2                   # 빛나는 잉크: 라운드 시작시 사용 능력 2개 레벨 +1 (1개마다 +1)
HEALRING_RATE = 0.2             # 회복의 반지: 턴 시작시 잃은 체력의 20% 회복
WEIGHTBOB_RATE = 20             # 무게 추: 첫 턴 내 눈덩이 피해 +20% (1개마다)
UPSTONE_P = 0.2                 # 강화 스톤: 선택지 무료 강화 확률
DEVIL_MULT = 1.5                # 악마의 지팡이: 나와 상대가 받는 피해 x1.5
REDWINE_RATE = 0.1              # 레드 와인: 체력 50% 이하일 때 준 피해의 10% 회복
BRAVEHEART_MAX = 1              # 강심장의 반지: 체력 50% 이하에서 피해를 받으면 최대체력 (1개마다)
BLACKSKULL_MULT = 2             # 검은 해골: 체력 50% 이하일 때 피해 +100%
EXECSWORD_LINE = 0.04           # 처형의 검: 눈덩이 적중 후 적 체력 4% 이하면 처형
LOTTO_RATE = 1.0                # 로또: 벼락부자 골드 +100% (1개마다)
GOLDWALLET_RATE = 0.5           # 황금 지갑: 처치 골드 +50% (1개마다)
YETI_PLUS = 1000                # 설인의 형상: 눈보라 중 첫 눈덩이 +1000 (1개마다)
ROGUE_RATE = 0.04               # 도적의 단검: 회피시 적 현재 체력의 4%
PHANTOM_RATE = 0.05             # 환영의 검: 라운드 시작시 적 최대체력의 5%


def relic_total():
    """가진 유물의 총 개수 (중복 포함)"""
    return 0 if is_classic() else sum(s.get("relics", {}).values())


def rcount(k):
    """가진 유물 수 (없으면 0, 클래식 모드는 유물 없음)"""
    return 0 if is_classic() else s.get("relics", {}).get(k, 0)


def relic_price(k):
    """유물 가격: 기본 가격 x 2^(이미 산 개수) x 바가지 x VIP 티켓 할인"""
    return int(RELICS[k]["price"] * RELIC_PRICE_UP ** rcount(k) * price_mult() * (100 - vip_off()) / 100 + 0.5)


def vip_need():
    """잠재력 'vip 티켓'에 필요한 희귀 등급 이상 유물 수"""
    return 5 if has_node("5-4-2-1-1") else 10 if has_node("5-4-2-1") else 15 if has_node("5-4-2") else 20


def vip_count():
    """가진 희귀 등급 이상 유물 수 + 희귀 유물 인정 확장 (일반 유물 4·2·1개당 1개)"""
    have = {k: rcount(k) for k in s.get("relics", {}) if k in RELICS}
    common = sum(n for k, n in have.items() if RELICS[k]["grade"] == "일반")
    per = 1 if has_node("5-4-3-1-1") else 2 if has_node("5-4-3-1") else 4 if has_node("5-4-3") else 0
    return sum(have.values()) - common + (common // per if per else 0)


def vip_rate():
    """VIP 티켓의 할인율(%). 티켓이 없으면 0"""
    if not has_node("5-4"):
        return 0
    return 50 if has_node("5-4-1-1-1") else 30 if has_node("5-4-1-1") else 20 if has_node("5-4-1") else 10


def vip_off():
    """지금 적용되는 VIP 할인율(%)"""
    return vip_rate() if vip_rate() and vip_count() >= vip_need() else 0


def reroll_price(base, up, n, off_nodes, slow_nodes):
    """리롤 가격. off_nodes: 할인 노드, slow_nodes: 가격 증가폭 감소 노드 {노드: 감소율}"""
    cut = lambda nodes: sum(r * has_node(k) for k, r in nodes.items())
    return int(base * (1 + (up - 1) * (1 - cut(slow_nodes))) ** n * price_mult() * (1 - cut(off_nodes)) + 0.5)


def shop_reroll_free():
    """남은 무료 상점 리롤: "visit"(리롤 제공: 상점마다 1~2번) / "run"(맛보기: 한 판에 1~3번) / None"""
    if int(s.get("shop_free_visit", 0)) < has_node("5-5-3-2") + has_node("5-5-3-2-1"):
        return "visit"
    if s.get("shop_free_used", 0) < has_node("5-5-3") + has_node("5-5-3-1") + has_node("5-5-3-1-1"):
        return "run"
    return None


def golden_free():
    """남은 무료 황금 리롤 (shop_reroll_free와 같은 방식)"""
    if int(s.get("golden_free_visit", 0)) < has_node("5-6-4-2") + has_node("5-6-4-2-1"):
        return "visit"
    if s.get("golden_free_used", 0) < has_node("5-6-4") + has_node("5-6-4-1") + has_node("5-6-4-1-1"):
        return "run"
    return None


def shop_reroll_cost():
    if shop_reroll_free():
        return 0
    return reroll_price(SHOP_REROLL_BASE, SHOP_REROLL_UP, s.get("shop_reroll_n", 0),
                        {"5-5": 0.1, "5-5-1": 0.2, "5-5-1-1": 0.2, "5-5-1-1-1": 0.3},
                        {"5-5-2": 0.1, "5-5-2-1": 0.2, "5-5-2-1-1": 0.2})


def golden_cost():
    if golden_free():
        return 0
    return reroll_price(GOLDEN_BASE, GOLDEN_UP, s.get("golden_n", 0),
                        {"5-6-3": 0.1, "5-6-3-1": 0.2, "5-6-3-1-1": 0.2},
                        {"5-6-3-2": 0.2, "5-6-3-2-1": 0.3})


def grade_rank(g):
    return list(GRADES).index(g)


def golden_pool():
    return [k for k in relic_pool() if grade_rank(RELICS[k]["grade"]) >= grade_rank("영웅")]


def golden_guarantee():
    """이번 황금 리롤에서 최소 1개 보장되는 등급 (보장 황금 리롤: 상점마다 첫·두·세 번째). 없으면 None"""
    n = s.get("golden_visit_n", 0)
    plan = (("5-6-2", "전설"), ("5-6-2-1", "신화"), ("5-6-2-1-1", "초월"))
    if n >= len(plan) or not has_node(plan[n][0]):
        return None
    top = max((grade_rank(RELICS[k]["grade"]) for k in golden_pool()), default=0)
    g = min(top, grade_rank(plan[n][1]))          # 지금 나올 수 있는 유물이 없는 등급이면 낮춰서 보장
    return list(GRADES)[g] if g > grade_rank("영웅") else None


def golden_weight(k):
    """황금 리롤에서 뽑힐 중요도 (행운 황금 노드로 높은 등급일수록 증가)"""
    w, g = relic_weight(k), grade_rank(RELICS[k]["grade"])
    for node, line, mult in (("5-6-1", "전설", 1.5), ("5-6-1-1", "신화", 1.5), ("5-6-1-1-1", "초월", 2)):
        if has_node(node) and g >= grade_rank(line):
            w *= mult
    return w


def golden_pick(n):
    """황금 리롤: 영웅 등급 이상만 n개. 보장 등급이 안 나오면 하나를 그 등급 이상으로 바꿈"""
    pool = golden_pool()
    out = weighted_pick(pool, n, golden_weight)
    need = golden_guarantee()
    if need and out:
        good = [k for k in pool if grade_rank(RELICS[k]["grade"]) >= grade_rank(need)]
        if not any(k in good for k in out):
            out[random.randrange(len(out))] = weighted_pick(good, 1, golden_weight)[0]
    return out


def relic_offer_n():
    """상점 유물 선택지 수 (저주 '유물 품목 제한': 1개마다 -1)"""
    return max(1, 3 - ccount("reliclimit"))


def ability_offer_n():
    """능력 선택지 수 (저주 '능력 선택 제한': 1개마다 -1)"""
    return max(1, 3 - ccount("abilimit"))


def curse_offer_n():
    """저주 선택지 수 (저주 '저주 선택 제한': 1개마다 -1)"""
    return max(1, 3 - ccount("curselimit"))


def unique_relics_of(ab):
    """그 사용 능력의 고유(unique) 유물 목록"""
    return [r for r, v in RELIC_AB.items() if v == ab and relic_kind(r) == "unique"]


def transcend_ready(k):
    """초월·악마 유물(콜라보): 연결된 두 능력을 모두 가지고, 그 두 능력의 고유 유물을 모두 보유하면 True"""
    ab = RELIC_AB.get(k)
    if not ab or isinstance(ab, str):
        return False
    if not all(a in s.abilities for a in ab):
        return False
    return all(rcount(r) > 0 for a in ab for r in unique_relics_of(a))


def contract_ready():
    """악마 계약 3종을 모두 가지고 있는지 (악마 유물 등장 조건)"""
    return all(rcount(c) > 0 for c in CONTRACT)


def demon_count():
    """보유한 악마 등급 유물 수"""
    return sum(1 for k in s.get("relics", {}) if RELICS.get(k, {}).get("grade") == "악마" and rcount(k) > 0)


def relic_shop_ok(k):
    """이 유물이 지금 상점에 나올 수 있는지"""
    r = RELICS[k]
    g = r["grade"]
    if k in CONTRACT:                             # 계약 3종: 악마와의 거래 LV 4+
        return lv_of("devildeal") >= 4
    if g == "초월":
        return transcend_ready(k)
    if g == "악마":
        if not contract_ready():                  # 악마 유물: 계약 3종 필요
            return False
        if k == "finaldevil":                     # 최종 악마와의 거래: 악마와의 거래 LV 44+
            return lv_of("devildeal") >= 44
        return transcend_ready(k)
    if relic_kind(k) == "unique":                 # 고유 유물: 그 사용 능력 필요
        return relic_ab_owned(k)
    return True


def relic_weight(k):
    """상점에서 뽑힐 중요도"""
    r = RELICS[k]
    g = r["grade"]
    if k in CONTRACT or g == "초월":
        return 4
    if g == "악마":
        return 2
    w = GRADES[g][0] * (0.5 if rcount(k) else 1)
    if relic_ab_owned(k):
        w *= 1 + (UNIQUE_AB_BONUS if relic_kind(k) == "unique" else RELIC_AB_BONUS)
    return w


def relic_pool():
    """지금 상점에 나올 수 있는 유물 (등장 조건은 relic_shop_ok 참고)"""
    return [k for k, r in RELICS.items()
            if ((r["stack"] and rcount(k) < r.get("max", 10 ** 9)) or not rcount(k))
            and relic_shop_ok(k)]


def weighted_pick(pool, n, weight):
    """pool에서 중요도에 따라 겹치지 않게 n개"""
    pool, out = list(pool), []
    while pool and len(out) < n:
        k = random.choices(pool, weights=[weight(x) for x in pool])[0]
        out.append(k)
        pool.remove(k)
    return out


def pick_relics(n):
    """상점 유물 n개 뽑기"""
    return weighted_pick(relic_pool(), n, relic_weight)


def next_shop_level(level):
    """다음 상점이 오는 레벨 (처음엔 10, 상점이 올 때마다 10 + 상점 사보타지 x2 라운드 뒤)"""
    return s.get("next_shop") or -(-level // SHOP_EVERY) * SHOP_EVERY


def stamina_gain():
    """체력 훈련 1단계의 최대체력 증가량 (덤벨 1개마다 +50%)"""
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


def gift_relics():
    """상점의 인심으로 받을 수 있는 일반 유물 (가질 수 있는 것만)"""
    return [k for k, r in RELICS.items() if r["grade"] == "일반" and k != "gamble"   # 즉석 도박은 사야 의미가 있음
            and ((r["stack"] and rcount(k) < r.get("max", 10 ** 9)) or not rcount(k))
            and not (relic_kind(k) == "unique" and not relic_ab_owned(k))]


def payback_rate():
    """잠재력 '페이백': 1% → 고강도 5% → 초고강도 10% → 최종 20%"""
    if has_node("5-3-1-1-1"):
        return 0.20
    if has_node("5-3-1-1"):
        return 0.10
    if has_node("5-3-1"):
        return 0.05
    return 0.01 if has_node("5-3") else 0


def buy_relic(k):
    """유물 구매: 덤벨은 이미 얻은 체력 훈련 몫까지 늘려줌"""
    before = stamina_gain()
    if k == "purifier":
        s.purifier_n = 0                  # 산 다음 라운드부터 5라운드를 셈
    s.relics[k] = rcount(k) + 1
    if rcount("devilsign") and RELICS[k]["grade"] == "악마":    # 악마의 서명: 악마 유물 1개당 최대체력 +44
        s.my_max += DEVILSIGN_MAX
        s.my_hp += DEVILSIGN_MAX
    if k == "devilsign":                                        # 서명을 나중에 얻으면 이미 가진 악마 유물만큼 소급
        add = DEVILSIGN_MAX * demon_count()
        s.my_max += add
        s.my_hp += add
    lost = lose_max_hp(RELICAFTER_MAX * ccount("relicafter"))   # 저주 '유물의 여파': 유물을 얻을 때마다
    if lost:
        s.relicafter_msg = f"🗿 유물의 여파! 최대체력 -{lost}"
    if k == "dumbbell" and lv_of("stamina"):
        up = (stamina_gain() - before) * s.ab_lv.get("stamina", 0)
        s.my_max += up
        s.my_hp += up


# ---------------------------------------------------------------- 저주 (레벨 10, 20, 30 ... 클리어마다 하나 선택)
CURSE_FIRST = 10            # 첫 저주: 레벨 10 클리어
# 저주 레벨: 10, 15, 20, 24, 28, 32, 34, 36, 38, 40, 41, 42 ...
# (간격: 5 두 번 → 4 세 번 → 2 네 번 → 그 뒤로는 매 레벨)
CURSE_GAPS = [5, 5, 4, 4, 4, 2, 2, 2, 2]
CURSE_DOUBLE_LEVEL = 80     # 이 레벨부터는 매 라운드 저주를 2개 고름
CURSE_TRIPLE_LEVEL = 90     # 이 레벨부터는 매 라운드 저주를 3개 고름


def curses_per_round(level):
    return 3 if level >= CURSE_TRIPLE_LEVEL else 2 if level >= CURSE_DOUBLE_LEVEL else 1


def is_curse_level(level):
    """이 레벨을 클리어하면 저주를 고르는지"""
    return next_curse_level(level) == level


def curse_delay(i):
    """잠재력 '마녀의 지각': i번째(0부터) 저주 선택을 몇 라운드 미루는지 (다른 저주의 날짜는 그대로)"""
    first = 2 * has_node("3") + 2 * has_node("3-1") if i == 0 else 0
    return (first + (i < 3 and has_node("3-1-1")) + (i < 4 and has_node("3-1-1-1"))
            + (i < 5 and has_node("3-1-1-1-1")))


def next_curse_level(level):
    """이 레벨 이상에서 처음으로 저주를 고르는 레벨 (모든 지각 노드: 17, 18, 23, 26, 29, 그 뒤는 32, 34 ... 그대로)"""
    lv, i = CURSE_FIRST, 0
    while lv + curse_delay(i) < level:
        lv += CURSE_GAPS[i] if i < len(CURSE_GAPS) else 1
        i += 1
    return lv + curse_delay(i)


CURSES = {
    "miss":    {"name": "실명", "icon": "🥴", "stack": True,
                "desc": "20% 확률로\n적을 맞히지 못합니다"},
    "cold":    {"name": "저체온증", "icon": "🥶", "stack": False,
                "desc": "눈보라가 오면\n나의 피해가 60% 감소합니다"},
    "burden":  {"name": "오만", "icon": "😏", "stack": False,
                "desc": "나의 체력이 50% 이상일 때\n회복량이 50% 감소합니다"},
    "shield":  {"name": "생체보호막", "icon": "🛡️", "stack": False,
                "desc": "상대방은 한 번에\n최대체력의 60%보다 많이\n체력을 잃을 수 없습니다"},
    "vital":   {"name": "활력 저하", "icon": "😮‍💨", "stack": False,
                "desc": "적 처치 후\n잃은 체력의 50%만\n회복합니다"},
    "weight":  {"name": "능력의 무게", "icon": "🏋️", "stack": True,
                "desc": "능력을 쓸 때마다\n체력을 1 잃습니다"},
    "smog":    {"name": "대기 오염", "icon": "🏭", "stack": True,
                "desc": "턴 시작시\n체력을 4 잃습니다"},
    "shock":   {"name": "충격", "icon": "⚡", "stack": True,
                "desc": "체력을 잃을시\n최대체력을 1 잃습니다"},
    "cost":    {"name": "시작 비용", "icon": "💸", "stack": True,
                "desc": "매 라운드 시작시\n체력을 12 잃습니다"},
    "stormup": {"name": "눈보라의 축복", "icon": "🌪️", "stack": True,
                "desc": "적이 얻는\n눈보라의 효과 +400%"},
    "pile":    {"name": "눈더미", "icon": "⛄", "stack": False,
                "desc": "상대방이 처음 받는\n피해가 80% 감소합니다"},
    "holes":   {"name": "구멍 뚫린 주머니", "icon": "🕳️", "stack": True,
                "desc": "매 턴 시작시\n골드를 2% 잃습니다"},
    "pricey":  {"name": "바가지", "icon": "🏷️", "stack": True,
                "desc": "모든 상품의\n가격이 50% 증가합니다"},
    "grudge":  {"name": "원한", "icon": "😠", "stack": True,
                "desc": "적을 처치시\n최대체력을 1 잃습니다"},
    "blood":   {"name": "피의 돈", "icon": "🩸", "stack": True,
                "desc": "골드 사용시\n최대체력을 3 잃습니다"},
    "guilt":   {"name": "죄책감", "icon": "😔", "stack": True,
                "desc": "체력을 잃지 않고 승리시\n최대체력을 3 잃습니다"},
    "tense":   {"name": "긴장", "icon": "😬", "stack": True,
                "desc": "치명타 확률이\n80% 감소합니다"},
    "slow":    {"name": "반응속도 저하", "icon": "🐢", "stack": True,
                "desc": "회피 확률이\n80% 감소합니다"},
    "weather": {"name": "기상 악화", "icon": "🌩️", "stack": True, "max": 2,
                "desc": "라운드 시작시 50% 확률로\n눈보라가 즉시 시작합니다"},
    "limit":   {"name": "제약", "icon": "🔒", "stack": False,
                "desc": "한 턴에 최대 4개의\n능력만 사용 가능합니다"},
    "demolish": {"name": "철거", "icon": "🏚️", "stack": True,
                 "desc": "가장 높은 레벨의 능력을\n1레벨로 초기화합니다\n정화시 복구됩니다"},
    "deathtrap": {"name": "죽음의 덫", "icon": "☠️", "stack": True,
                  "desc": "첫 턴 눈덩이 하나에\n덫이 설치됩니다\n그 눈덩이를 고를시\n체력을 44 잃습니다"},
    "cursed":  {"name": "저주 강화", "icon": "🔮", "stack": True,
                "desc": "저주를 선택할시\n최대체력이 2 감소합니다"},
    "linger":  {"name": "저주의 여한", "icon": "👻", "stack": True,
                "desc": "저주를 받은 후\n다음 라운드는 시작시\n체력을 24 잃습니다"},
    "jam":     {"name": "정화 방해", "icon": "🌀", "stack": False,
                "desc": "정화 능력의 효과가\n랜덤으로 변경됩니다"},
    "lightning": {"name": "번개", "icon": "⛈️", "stack": True,
                  "desc": "눈보라가 올 때\n체력을 24 잃습니다"},
    "heavysnow": {"name": "폭설", "icon": "🌨️", "stack": True,
                  "desc": "눈보라가 올 때\n매 턴 체력을 6 잃습니다"},
    "bulk":    {"name": "거대화", "icon": "🗻", "stack": True,
                "desc": "적의 최대체력이 200% 증가합니다"},
    "oppregen": {"name": "무한 활력", "icon": "♾️", "stack": True,
                 "desc": "매 턴 시작시\n적이 최대체력의\n5%만큼 회복합니다"},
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
    "suddenfog": {"name": "돌발안개", "icon": "🌁", "stack": True, "max": 2,
                  "desc": "턴 시작시\n50% 확률로 눈덩이 하나의\n데미지 정보를 알 수 없습니다"},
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
                "desc": "매 라운드마다 처음으로\n체력이 절반 이하가 되면\n체력을 24 잃습니다"},
    "witch":   {"name": "마녀의 장난", "icon": "🧙", "stack": True, "instant": True,
                "desc": "무작위 저주 하나를 얻습니다\n다음 저주 선택지가 모두\n미지의 저주가 됩니다"},
    "plating": {"name": "갑옷 무장", "icon": "🛡️", "stack": True,
                "desc": "매 턴 시작시 적이\n최대체력의 40%만큼의\n보호막을 얻습니다"},
    "bleed":   {"name": "깊은 상처", "icon": "🩸", "stack": True,
                "desc": "체력을 잃을때\n체력을 2 더 잃습니다"},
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
                 "desc": "상점이 올 때\n최대체력을 8 잃습니다"},
    "wheel":   {"name": "상점 사보타지", "icon": "🛞", "stack": True,
                "desc": "매번 상점이 2라운드 더\n늦게 도착합니다"},
    "firststrike": {"name": "선제 타격", "icon": "⚔️", "stack": True,
                    "desc": "20% 확률로\n적이 먼저 던집니다"},
    "relicweight": {"name": "유물의 무게", "icon": "🎒", "stack": True,
                    "desc": "턴 시작시\n유물 하나마다\n체력을 1 잃습니다"},
    "relicafter": {"name": "유물의 여파", "icon": "🗿", "stack": True,
                   "desc": "현재 유물 하나당\n최대체력을 1 잃고\n앞으로 유물을 얻을시\n최대체력을 1 잃습니다"},
    "swift":   {"name": "신속", "icon": "💨", "stack": False,
                "desc": "첫 턴은 적이 먼저\n눈덩이를 던집니다"},
    "abilimit": {"name": "능력 선택 제한", "icon": "🚧", "stack": True, "max": 2,
                 "desc": "능력의 선택지가\n하나 감소합니다"},
    "reliclimit": {"name": "유물 품목 제한", "icon": "📦", "stack": True, "max": 2,
                   "desc": "유물의 선택지가\n하나 감소합니다"},
    "curselimit": {"name": "저주 선택 제한", "icon": "📜", "stack": True, "max": 2,
                   "desc": "저주의 선택지가\n하나 감소합니다"},
    "moneyresist": {"name": "돈의 저항", "icon": "💹", "stack": True,
                    "desc": "보유한 1골드당\n적의 체력이\n0.01% 상승합니다"},
    "robbery": {"name": "강탈", "icon": "🦹", "stack": True, "max": 10,
                "desc": "적 처치시\n보유한 골드의 10%만큼\n잃습니다"},
    "moneytragedy": {"name": "돈의 비극", "icon": "💔", "stack": True,
                     "desc": "구매를 제외한 효과로\n골드를 잃을 때마다\n최대체력이 2 감소합니다"},
    "entryfee": {"name": "입장료", "icon": "🎟️", "stack": True, "max": 5,
                 "desc": "상점 방문시\n보유한 골드의 20%만큼\n잃습니다"},
    "tax":     {"name": "세금", "icon": "🧾", "stack": True, "max": 20,
                "desc": "골드 사용시\n보유한 골드의 5%만큼\n잃습니다"},
    "moneypress": {"name": "돈의 압박", "icon": "💰", "stack": True,
                   "desc": "턴 시작시 보유한\n골드 1000당\n1의 피해를 입습니다"},
    "concussion": {"name": "뇌진탕", "icon": "💫", "stack": True,
                   "desc": "라운드 시작시\n무작위 사용능력 2개의\n쿨타임이 1 증가합니다"},
}

# 중복된 저주의 설명: 능력처럼 겹친 뒤의 효과로 보여줌 (설명 속 숫자를 개수만큼 바꿈)
# 저주: (1개일 때 문구, 바꿀 문구 틀({v} 자리에 숫자), 개수 → 숫자)
CURSE_STACK_TEXT = {
    "miss":    ("20% 확률로", "{v} 확률로", lambda n: f"{round((1 - 0.8 ** n) * 100)}%"),
    "weight":  ("체력을 1 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{n}"),
    "smog":    ("체력을 4 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{4 * n}"),
    "shock":   ("최대체력을 1 잃습니다", "최대체력을 {v} 잃습니다", lambda n: f"{n}"),
    "cost":    ("체력을 12 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{12 * n}"),
    "stormup": ("효과 +400%", "효과 {v}", lambda n: f"+{400 * n}%"),
    "holes":   ("골드를 2% 잃습니다", "골드를 {v} 잃습니다", lambda n: f"{2 * n}%"),
    "pricey":  ("가격이 50% 증가합니다", "가격이 {v} 증가합니다", lambda n: f"{50 * n}%"),
    "grudge":  ("최대체력을 1 잃습니다", "최대체력을 {v} 잃습니다", lambda n: f"{n}"),
    "blood":   ("최대체력을 3 잃습니다", "최대체력을 {v} 잃습니다", lambda n: f"{3 * n}"),
    "guilt":   ("최대체력을 3 잃습니다", "최대체력을 {v} 잃습니다", lambda n: f"{3 * n}"),
    "tense":   ("80% 감소합니다", "{v} 감소합니다", lambda n: f"{80 * n}%"),
    "slow":    ("80% 감소합니다", "{v} 감소합니다", lambda n: f"{80 * n}%"),
    "weather": ("50% 확률로\n눈보라가 즉시 시작합니다", "50% 확률로 {v}번\n눈보라가 한 단계씩\n즉시 시작합니다",
                lambda n: f"{n}"),
    "deathtrap": ("체력을 44 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{44 * n}"),
    "cursed":  ("최대체력이 2 감소합니다", "최대체력이 {v} 감소합니다", lambda n: f"{2 * n}"),
    "linger":  ("체력을 24 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{24 * n}"),
    "lightning": ("체력을 24 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{24 * n}"),
    "heavysnow": ("체력을 6 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{6 * n}"),
    "bulk":    ("200% 증가합니다", "{v} 증가합니다", lambda n: f"{200 * n}%"),
    "oppregen": ("5%만큼", "{v}만큼", lambda n: f"{5 * n}%"),
    "confuse": ("20% 확률로", "{v} 확률로", lambda n: f"{round((1 - 0.8 ** n) * 100)}%"),
    "breath":  ("최대체력을 1 잃습니다", "최대체력을 {v} 잃습니다", lambda n: f"{n}"),
    "brainsmog": ("동안\n1 감소합니다", "동안\n{v} 감소합니다", lambda n: f"{n}"),
    "armor":   ("300%만큼", "{v}만큼", lambda n: f"{300 * n}%"),
    "suddenfog": ("50% 확률로", "50% 확률로 {v}번", lambda n: f"{n}"),
    "snipe":   ("50% 확률로", "50% 확률로 {v}번", lambda n: f"{n}"),
    "poverty": ("60% 감소합니다", "{v} 감소합니다", lambda n: f"{60 * n}%"),
    "aftermath": ("레벨이 1 감소합니다", "레벨이 {v} 감소합니다", lambda n: f"{n}"),
    "oblivion": ("중 하나가", "중 {v}개가", lambda n: f"{n}"),
    "halfhp":  ("체력을 24 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{24 * n}"),
    "plating": ("40%만큼의", "{v}만큼의", lambda n: f"{40 * n}%"),
    "bleed":   ("체력을 2 더 잃습니다", "체력을 {v} 더 잃습니다", lambda n: f"{2 * n}"),
    "injury":  ("\n1 감소합니다", "\n{v} 감소합니다", lambda n: f"{n}"),
    "reviveblock": ("다음 첫 부활시", "다음 {v}번의 부활시", lambda n: f"{n}"),
    "revenge": ("10%만큼", "{v}만큼", lambda n: f"{10 * n}%"),
    "enlighten": ("데미지만큼\n", "데미지의 {v}만큼\n", lambda n: f"{n}배"),
    "evade":   ("20% 확률로", "{v} 확률로", lambda n: f"{round((1 - 0.8 ** n) * 100)}%"),
    "shopslam": ("최대체력을 8 잃습니다", "최대체력을 {v} 잃습니다", lambda n: f"{8 * n}"),
    "relicweight": ("체력을 1 잃습니다", "체력을 {v} 잃습니다", lambda n: f"{n}"),
    "abilimit": ("하나 감소합니다", "{v}개 감소합니다", lambda n: f"{n}"),
    "reliclimit": ("하나 감소합니다", "{v}개 감소합니다", lambda n: f"{n}"),
    "curselimit": ("하나 감소합니다", "{v}개 감소합니다", lambda n: f"{n}"),
    "moneyresist": ("0.01% 상승합니다", "{v} 상승합니다", lambda n: f"{0.01 * n:g}%"),
    "robbery": ("10%만큼", "{v}만큼", lambda n: f"{10 * n}%"),
    "moneytragedy": ("최대체력이 2 감소합니다", "최대체력이 {v} 감소합니다", lambda n: f"{2 * n}"),
    "entryfee": ("20%만큼", "{v}만큼", lambda n: f"{20 * n}%"),
    "tax":     ("5%만큼", "{v}만큼", lambda n: f"{5 * n}%"),
    "moneypress": ("1의 피해를", "{v}의 피해를", lambda n: f"{n}"),
    "relicafter": ("얻을시\n최대체력을 1 잃습니다", "얻을시\n최대체력을 {v} 잃습니다", lambda n: f"{n}"),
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
COLD_MULT = 0.4             # 저체온증: 눈보라 중 내 피해 x0.4
BURDEN_LINE = 0.5           # 오만: 체력이 최대의 50% 이상이면
BURDEN_MULT = 0.5           # 회복량 x0.5
SHIELD_CAP = 0.6            # 생체보호막: 한 번에 최대체력의 60%까지만
VITAL_RATE = 0.5            # 활력 저하: 잃은 체력의 50%만 회복
WEIGHT_HP = 1               # 능력의 무게: 능력 사용 1번에 잃는 체력
SMOG_HP = 4                 # 대기 오염: 턴 시작마다 잃는 체력
SHOCK_MAX = 1               # 충격: 체력을 잃을 때마다 줄어드는 최대체력
COST_HP = 12                # 시작 비용: 레벨(라운드) 시작마다 잃는 체력
PILE_MULT = 0.2             # 눈더미: 상대가 처음 받는 피해 x0.2
HOLES_RATE = 0.02           # 구멍 뚫린 주머니: 턴 시작마다 골드 1% 잃음
PRICEY_UP = 0.5             # 바가지: 가격 +50%
GRUDGE_MAX = 1              # 원한: 적 처치마다 최대체력 -1
BLOOD_MAX = 3               # 피의 돈: 골드 사용마다 최대체력 -2
GUILT_MAX = 3               # 죄책감: 체력을 잃지 않고 이기면 최대체력 -2
TENSE_P = 80                # 긴장: 치명타 확률 -60%p
SLOW_P = 80                 # 반응속도 저하: 회피 확률 -60%p
WEATHER_P = 0.5             # 기상 악화: 라운드(레벨) 시작마다 50% 확률로 눈보라 한 단계 (2개면 2단계까지)
DEATHTRAP_HP = 44           # 죽음의 덫: 덫이 있는 눈덩이를 고르면 잃는 체력 (1개마다)
OPPREGEN_RATE = 0.05        # 무한 활력: 턴 시작마다 적이 최대체력의 5% 회복 (1개마다)
CONFUSE_P = 0.2             # 정신 착란: 다른 눈덩이로 바뀔 확률 (1개마다 따로 판정)
BREATH_FREE = 2             # 호흡 곤란: 한 턴에 이만큼 쓴 뒤부터
BREATH_MAX = 1              # 호흡 곤란: 능력 사용마다 최대체력 -1 (1개마다)
ARMOR_RATE = 3.0            # 방어 무장: 첫 턴 적 보호막 = 최대체력의 300% (1개마다)
SUDDENFOG_P = 0.5           # 돌발안개: 1개마다 50% 확률로 눈덩이 하나 정보 숨김
SNIPE_P = 0.5               # 헤더 저격: 1개마다 50% 확률로 가장 높은 레벨의 사용 능력 봉인
HALLUC_P = 0.5              # 환각: 50% 확률로 내 눈덩이·상대 눈덩이 정보가 뒤바뀌어 보임
POVERTY_RATE = 0.6          # 빈곤: 골드 획득량 -60% (1개마다)
HALFHP_LOSS = 24            # 부담감(절반): 라운드에서 처음 체력이 절반 이하가 되면 잃는 체력 (1개마다)
PLATING_RATE = 0.4          # 갑옷 무장: 턴 시작마다 적 보호막 = 최대체력의 20% (1개마다)
BLEED_HP = 2                # 출혈: 체력을 잃을 때마다 +1 (1개마다)
REVENGE_RATE = 0.1          # 복수심: 적 눈덩이 피해 + 적이 받은 피해의 10% (1개마다)
EVADE_P = 0.2               # 회피: 적이 내 눈덩이를 피할 확률 (1개마다 따로 판정)
SHOPSLAM_MAX = 8            # 상점 강타: 상점이 올 때 최대체력 -5 (1개마다)
WHEEL_DELAY = 2             # 상점 사보타지: 상점이 2라운드씩 늦게 옴 (1개마다)
FIRSTSTRIKE_P = 0.2         # 선제 타격: 적이 먼저 던질 확률 (1개마다 따로 판정)
CONCUSSION_N = 2            # 뇌진탕: 라운드 시작마다 사용 능력 2개 쿨타임 +1 (1개마다)
STORMUP_RATE = 4            # 눈보라의 축복: 적이 얻는 눈보라 효과 +200% (1개마다)
LIGHTNING_HP = 24           # 번개: 눈보라가 올 때 잃는 체력 (1개마다)
HEAVYSNOW_HP = 6            # 폭설: 눈보라 중 매 턴 잃는 체력 (1개마다)
LINGER_HP = 24              # 저주의 여한: 저주를 받은 다음 라운드 시작 때 잃는 체력 (1개마다)
CURSED_MAX = 2              # 저주 강화: 저주를 고를 때마다 최대체력 -2 (1개마다)
RELICWEIGHT_HP = 1          # 유물의 무게: 턴 시작마다 유물 하나당 잃는 체력 (1개마다)
RELICAFTER_MAX = 1          # 유물의 여파: 유물 하나당 최대체력 -1 (1개마다)
MONEYRESIST_RATE = 0.0001   # 돈의 저항: 1골드당 적 체력 +0.01% (1개마다, 라운드 시작 때 보유 골드 기준)
ROBBERY_RATE = 0.10         # 강탈: 적 처치시 보유 골드 10% (1개마다)
TRAGEDY_MAX = 2             # 돈의 비극: 구매 외의 효과로 골드를 잃을 때마다 최대체력 -2 (1개마다)
ENTRYFEE_RATE = 0.20        # 입장료: 상점 방문시 보유 골드 20% (1개마다)
TAX_RATE = 0.05             # 세금: 골드를 쓸 때마다 남은 골드의 5% (1개마다)
MONEYPRESS_PER = 1000       # 돈의 압박: 턴 시작마다 골드 1000당 1 피해 (1개마다)
LIMIT_USES = 4              # 제약: 한 턴에 쓸 수 있는 능력 수 (섞기 전·고르기 전·던지기 전 합쳐서)


def demolish():
    """저주 '철거': 가장 높은 레벨의 능력을 1레벨로 (같으면 무작위). 안내 문구를 돌려줌"""
    top = max((lv_of(k) for k in s.abilities), default=0)
    s.demolished = s.get("demolished") or []      # 정화로 되돌릴 수 있게 기록 (철거 1개마다 하나)
    if top <= 1:
        s.demolished.append(None)
        return "🏚️ 철거! 2레벨 이상인 능력이 없어 아무 일도 일어나지 않았어요"
    k = random.choice([k for k in s.abilities if lv_of(k) == top])
    if k == "stamina":                    # 체력 훈련: 늘었던 최대체력도 되돌림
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
    if ab == "stamina":                   # 체력 훈련: 줄었던 최대체력도 다시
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
    """최대체력 감소 (0까지, 넘친 체력은 잘라냄). 실제로 줄어든 양을 돌려줌
    0이 되면 다음 라운드(레벨)나 턴이 시작될 때 쓰러짐"""
    n = min(n, s.my_max)
    if n <= 0:
        return 0
    s.my_max -= n
    s.my_hp = min(s.my_hp, s.my_max)
    return n


def lose_gold(rate, label):
    """구매가 아닌 효과로 보유 골드의 rate만큼 잃음 (100%까지). 저주 '돈의 비극'이면 최대체력도 감소
    안내 문구를 돌려줌 (잃은 게 없으면 None)"""
    n = int(s.get("gold", 0) * min(1.0, rate))
    if n <= 0:
        return None
    s.gold -= n
    msg = f"{label}! 골드 {n:,} 잃음"
    lost = lose_max_hp(TRAGEDY_MAX * ccount("moneytragedy"))
    if lost:
        msg += f" · 💔 돈의 비극! 최대체력 -{lost}"
    return msg


def lose_gold_holes(p):
    """저주 '구멍 뚫린 주머니': 턴 시작마다 골드 2%씩 (여러 개면 개수만큼)"""
    msg = lose_gold(HOLES_RATE * ccount("holes"), "🕳️ 구멍 뚫린 주머니") if ccount("holes") else None
    if msg:
        p.step(msg, pause=0.5)


def ccount(k):
    """가진 저주 수 (없으면 0, 클래식 모드는 저주 없음)"""
    return 0 if is_classic() else s.get("curses", {}).get(k, 0)


CURSE_WEIGHT_NEW = 5        # 아직 없는 저주의 등장 중요도
CURSE_WEIGHT_OWNED = 1      # 이미 가진 저주(중복)의 등장 중요도


def make_curse_offer():
    """저주 선택지 3개 (마녀의 장난: 모두 미지의 저주 / 망각: 1개마다 하나씩 미지의 저주)"""
    if s.get("witch_next"):
        s.witch_next = False
        return ["unknown"] * curse_offer_n()
    offer = pick_curses(curse_offer_n())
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
    if k == "relicafter":                 # 유물의 여파: 지금 가진 유물 하나당 최대체력 -1
        lost = lose_max_hp(RELICAFTER_MAX * relic_total())
        if lost:
            msgs.append(f"🗿 유물의 여파! 최대체력 -{lost}")
    if k == "wheel" and s.get("next_shop"):   # 상점 사보타지: 다음 상점도 2라운드 늦게
        s.next_shop += WHEEL_DELAY
    held = ccount("cursed") - (1 if k == "cursed" else 0)   # 이번에 고른 저주 강화는 빼고
    if held:                              # 저주 강화: 저주를 고를 때마다 최대체력 감소
        lost = lose_max_hp(CURSED_MAX * held)
        if lost:
            msgs.append(f"🔮 저주 강화! 최대체력 -{lost}")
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
    중요도: 아직 없는 저주 5, 이미 가진 저주(중복) 1"""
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


def final_dmg(n):
    """잠재력 피해량 트리 (7, 7-1, 7-2)와 관통자의 자질 (2-2): 상대에게 주는 모든 피해에 마지막으로 더해지는 최종 피해 증가율. 서로 합쳐서 적용"""
    pm = 10 * (has_node("7") + 2 * has_node("7-1") + 2 * has_node("7-1-1")      # 천분율 (1% = 10)
               + 5 * has_node("7-1-1-1") + 10 * has_node("7-1-1-1-1"))
    pm += s.level * (has_node("7-2") + 2 * has_node("7-2-1")   # 폭풍의 결집: 라운드 1당 0.1%
                     + 2 * has_node("7-2-1-1") + 5 * has_node("7-2-1-1-1"))
    pm += len(s.abilities) * (2 * has_node("2-2") + 3 * has_node("2-2-1")   # 관통자의 자질: 능력 종류당 0.2%
                              + 5 * has_node("2-2-1-1") + 10 * has_node("2-2-1-1-1"))
    return (int(n) * (1000 + pm) + 500) // 1000 if pm else n


def extra_dmg(n):
    """잠재력 '추가피해 강화' (7-3): '추가피해'에 붙는 증가율"""
    pc = 2 * has_node("7-3") + 3 * has_node("7-3-1") + 5 * has_node("7-3-1-1") + 10 * has_node("7-3-1-1-1")
    return (int(n) * (100 + pc) + 50) // 100 if pc else n


# ---------------------------------------------------------------- 상태이상 (나와 상대 모두, 라운드가 끝날 때까지)
STATUS = {   # 종류: (아이콘, 이름, 칩 색, 설명)
    "vuln":   ("🎯", "취약", "#FFFACE", "스택 1당 모든 받는 피해가\n1% 증가합니다"),
    "slow":   ("🐌", "둔화", "#E7ECEE", "먼저 던질 수 없습니다\n눈덩이를 던지고 나면\n스택이 1 감소합니다"),
    "devil":  ("👿", "악의 표식", "#E8E2F4", "눈덩이를 던지기 전에\n스택 1당 피해를 1 입고\n스택 1당 모든 받는 피해가\n1 증가합니다"),
    "weak":   ("🥀", "약화", "#EEF6E4", "던지는 눈덩이의 피해가\n50% 감소합니다\n눈덩이를 던지고 나면\n스택이 1 감소합니다"),
    "broken": ("💢", "손상", "#FFD5C8", "모든 받는 피해가\n50% 증가합니다\n눈덩이를 던지고 나면\n스택이 1 감소합니다"),
    "wound":  ("🩹", "상처", "#FFE6DE", "스택 1당 모든 받는 피해가\n1 증가합니다"),
    "bleeding": ("🩸", "출혈", "#FFE6E8", "눈덩이를 던지기 전에\n스택 1당 피해를 1 입습니다\n보호막을 무시합니다"),
    "burn":   ("🔥", "화염", "#FFF0D8", "눈덩이를 던지기 전에\n스택 1당 피해를 1 입습니다\n보호막에는 2배의 피해를 줍니다"),
    "poison": ("☠️", "중독", "#F0DEF3", "눈덩이를 던지기 전에\n스택 1당 피해를 1 입습니다\n중독이 준 피해의 10%만큼\n눈덩이의 피해량이 감소합니다\n(최대 90%)"),
}
TURN_STATUS = ("slow", "weak", "broken")   # 걸린 쪽이 눈덩이를 던지고 나면 1씩 줄어드는 상태이상 (나머지는 라운드 끝까지)
BURN_SHIELD = 2                 # 화염: 보호막에는 2배
POISON_RATE = 0.1               # 중독: 중독으로 잃은 체력의 10%만큼 이번 눈덩이 피해 감소 (50 잃으면 -5)
POISON_MAX = 0.9                # 중독: 눈덩이 피해 감소 최대 90%
WEAK_MULT = 0.5                 # 약화: 던지는 눈덩이 피해 50% 감소

# 마법: 종류 → 눈덩이가 맞으면 주는 효과 설명 (이름·아이콘은 STATUS와 같음)
MAGIC_TURNS = 2                 # 둔화·약화·손상 마법: 2스택
MAGIC_LABEL = {**{k: v[:2] for k, v in STATUS.items()}, "swift": ("⚡", "신속")}   # 마법: (아이콘, 이름)
MAGIC_BG = {   # 마법 눈덩이 카드의 배경색 (마법이 여러 개면 가장 최근에 붙은 마법의 색)
    "poison": "#F3FBF2", "bleeding": "#FFF4F5", "burn": "#FFF8EE", "wound": "#FEF3F8", "swift": "#FFFCE8",
    "slow": "#F8F4F2", "weak": "#F9FCE8", "broken": "#F0F3F5", "devil": "#F6F2FC",
}


def magic_cls(magic):
    """가장 최근에 붙은 마법의 배경색 클래스 (마법이 없으면 빈 글자)"""
    last = next((k for k in reversed(magic or {}) if k in MAGIC_BG), None)
    return f"mg mg-{last}" if last else ""


MAGIC_CSS = ("<style>" + " ".join(f".mg-{k} {{ background: {c} !important; }}" for k, c in MAGIC_BG.items())
             + " .sb-card.mg .tag { color: #37474F !important; } .sb-card.mg.mine .tag { color: #B71C1C !important; }"
               " .sb-card.mg.opp .tag { color: #0D47A1 !important; }</style>")
MAGIC = {**{k: f"맞으면 눈덩이의 피해량만큼 {STATUS[k][1]}에 걸려요" for k in ("bleeding", "burn", "poison", "wound")},
         **{k: f"맞으면 {STATUS[k][1]} {MAGIC_TURNS}에 걸려요" for k in TURN_STATUS},
         "swift": "던지는 쪽의 둔화를 없애고 이번 턴에 먼저 던져요",
         "devil": "맞으면 눈덩이의 피해량만큼 악의 표식에 걸려요"}


def magic_name(magic):
    """{"bleeding": 1, "poison": 1} → '출혈 중독 ' (붙은 순서대로). 마법이 없으면 빈 글자"""
    return "".join(f"{MAGIC_LABEL[k][1]} " for k in magic or {})


def my_magic(i):
    """내가 던질 눈덩이 i의 마법 (악마와의 거래를 쓴 턴에 던지는 모든 눈덩이에는 악의 표식이 더해짐)"""
    m = dict(s.balls[i].get("magic") or {})
    if s.get("devil_turn_n") and i in s.my_idxs:
        m["devil"] = s.devil_turn_n
    return m


def magic_hit(who, v, magic, up=100, devil_up=1, re_amp=0):
    """마법 눈덩이가 who에게 맞음: 상태이상 부여 → 로그에 붙일 글들. v: 눈덩이에 적힌 피해, up: 상태이상 양(%)
    devil_up: 악의 표식에 더 곱하는 배수 (악마의 마법 증폭) / re_amp: 준 상태이상을 마지막에 증폭 (마법 재증폭)"""
    out = []
    for k, m in (magic or {}).items():
        if k == "swift":                      # 신속: 상태이상이 아니라 순서를 바꿈 (resolve_throw)
            continue
        base = MAGIC_TURNS if k in TURN_STATUS else v
        n = base * m * up // 100
        if k == "devil" and devil_up != 1:
            n = int(n * devil_up + 0.5)
        if n > 0:
            out.append(add_status(who, k, n))
            if re_amp:
                amp_status(who, k, re_amp)
                out[-1] += f" → {re_amp}% 증폭 ({st_n(who, k):,})"
    return out


def st_n(who, kind):
    """who("my" / "opp")의 상태이상 스택 수"""
    return s.get("status", {}).get(who, {}).get(kind, 0)


def magic_boost():
    """잠재력 '기초 마법 증폭': 상대에게 주는 출혈·화염·중독 증가율(%) 20 → 50 → 100 → 200
    (12번 '고유 마법 강화'는 트리를 여는 노드: 마법 트리의 효과는 원래 내가 상대에게 주는 것에만 적용됨)"""
    return (20 * has_node("12-1") + 30 * has_node("12-1-1") + 50 * has_node("12-1-1-1")
            + 100 * has_node("12-1-1-1-1"))


def magic_boosted(kind):
    """기초 마법 증폭이 적용되는 상태이상인지 (중형: 취약·상처 / 하드: 둔화·약화·손상 / 악마: 악의 표식)"""
    node = {"vuln": "12-1-2", "wound": "12-1-2", "devil": "12-1-1-1-2"}.get(kind, "12-1-1-2")
    return kind in ("bleeding", "burn", "poison") or has_node(node)


def tick_boost():
    """잠재력 '마법 데미지 증가': 상대가 받는 출혈·화염·중독 피해 증가율(%) 20 → 50 → 100 → 200"""
    return 20 * has_node("12-2") + 30 * has_node("12-2-1") + 50 * has_node("12-2-1-1") + 100 * has_node("12-2-1-1-1")


def opp_hurt_n(kind):
    """상대의 상처·취약·악의 표식이 늘리는 피해 (잠재력 '~ 데미지 증가 적용'이면 마법 데미지 증가만큼 더)
    예: 취약 50, 마법 데미지 증가 200% → +150%"""
    n = st_n("opp", kind)
    node = {"wound": "12-2-2", "vuln": "12-2-1-2", "devil": "12-2-1-1-2"}[kind]
    return (n * (100 + tick_boost()) + 50) // 100 if has_node(node) else n


def add_status(who, kind, n=1):
    """상태이상 부여: add_status("opp", "burn", 3) → 상대에게 화염 3스택. 로그에 쓸 글을 돌려줌"""
    icon, name = STATUS[kind][:2]
    if who == "opp" and magic_boosted(kind):
        n = (n * (100 + magic_boost()) + 50) // 100
    box = s.get("status") or {"my": {}, "opp": {}}
    box[who][kind] = box[who].get(kind, 0) + n
    s.status = box
    return f"{icon} {'나' if who == 'my' else '상대'}에게 {name} +{n:,}"


def amp_status(who, kind, pct):
    """상태이상 증폭: 지금 걸린 스택을 pct% 늘림 (반올림)"""
    n = st_n(who, kind)
    if n > 0:
        s.status[who][kind] = (n * (100 + pct) + 50) // 100


def inflict(kind, n, amp=0):
    """상대에게 상태이상 n스택을 준 다음 amp% 증폭 → 로그에 쓸 글"""
    msg = add_status("opp", kind, n)
    if amp:
        amp_status("opp", kind, amp)
        msg += f" → {amp:,}% 증폭 ({st_n('opp', kind):,})"
    return msg


def strike(p, title, n, kind, stacks, amp, pause=0.5, ex=0, more=None):
    """상대에게 피해 + 상태이상 부여 + 증폭. 상대가 쓰러지면 True
    ex: 추가피해 (받는 피해 증가가 적용되지 않음) / more: 준 피해를 받아 유물 효과를 적용하고 로그 글들을 돌려주는 함수"""
    n, cm, cursed = curse_hit(n + ex, bonus=ex)
    p_msg = f"{title} 상대 피해 {n:,}" + (f" (추가피해 {ex:,} 포함)" if ex else "") + f" · {inflict(kind, stacks, amp)}"
    p_msg += "".join(" · " + x for x in (more(n) if more else []))
    p.step(p_msg, opp=-n, pause=pause, fx="zap")
    if p.dead("opp"):
        p.do("clear")
        return True
    return False


def lost_dmg(p, rate):
    """상대가 잃은 체력의 rate만큼의 추가피해"""
    return extra_dmg(int((opp_max_hp(s.level) - p.hp["opp"]) * rate))


def up444(*ns):
    """악마 유물: +444%"""
    return [int(n * DEMON_444 + 0.5) for n in ns]


def devil_turn():
    """이번 턴에 악마와의 거래를 썼는지"""
    return "devildeal" in s.get("ab_used_turn", [])


def combo_on(k):
    """초월 유물 k를 가지고 있고, 연결된 두 능력도 모두 가지고 있는지"""
    return rcount(k) > 0 and relic_ab_owned(k)


def plague_hit(p, title, n, sn, amp, pause=0.5):
    """역병 수류탄의 피해 한 번 (즉시 피해와 지속 피해 모두). 상대가 쓰러지면 True"""
    demon = rcount("demonplague") and s.get("devil_uses", 0) > 0   # 악의 역병: 거래를 쓴 라운드 동안
    if demon:
        n, sn, amp = up444(n, sn, amp)

    def more(_):
        out = [inflict("devil", sn, amp)] if demon else []
        if rcount("plagueslow"):              # 둔화성 물질 첨가
            out.append(add_status("opp", "slow", 1))
        return out
    ex = lost_dmg(p, PLAGUECHEM_RATE) if rcount("plaguechem") else 0   # 화학물질 첨가
    return strike(p, title, n, "poison", sn, amp, pause=pause, ex=ex, more=more)


def use_plague(p):
    """역병 수류탄: 즉시 피해 + 다음 두 턴(잔류 물질 첨가: 세 턴) 시작 피해"""
    k = "plague"
    turns = DOT_TURNS + rcount("plaguelast")
    s.plague_until = s.get("turn", 1) + turns     # 흑사병 테러: 마지막 지속 피해를 준 턴까지
    if not plague_hit(p, "🦠 역병 수류탄!", eff(k), more_of(k, "n"), more_of(k, "p")):
        add_status_dot(k, more_of(k, "m"), "poison", more_of(k, "m"), more_of(k, "q"), turns)


def use_dagger(p, idx):
    """단검 투척: 피해 + 출혈 + 증폭"""
    k, title = "dagger", "🔪 단검 투척!"
    n, sn, amp = eff(k), more_of(k, "n"), more_of(k, "p")
    demon = rcount("demondagger") and s.get("devil_uses", 0) > 0   # 악마의 단검: 거래를 쓴 라운드 동안
    if demon:
        n, sn, amp = up444(n, sn, amp)
    if rcount("daggercrit"):                  # 치명적 단검: 치명타면 피해·출혈·증폭이 배율만큼
        raw = max(0, eff("precision") + s.get("perm_crit", 0) - TENSE_P * ccount("tense"))
        if random.random() < raw / 100:
            m = CRIT_MULT + max(raw - 100, 0) / 100
            n, sn, amp = (int(x * m + 0.5) for x in (n, sn, amp))
            title += f" 치명타! {m:g}배!"

    def more(d):
        out = [inflict("devil", sn, amp)] if demon else []
        if rcount("daggerwound") and d > 0:   # 상처 단검
            out.append(add_status("opp", "wound", d))
        if rcount("daggerswift") and s.cd[idx] > 1:   # 신속 단검 (같은 턴에 계속 쓸 수는 없게 최소 1)
            s.cd[idx] -= 1
            out.append("💨 쿨타임 -1")
        return out
    strike(p, title, n, "bleeding", sn, amp, more=more)


def status_trap(p, k):
    """쥐 함정·불꽃 함정 발동. 상대가 쓰러지면 True"""
    kind = {"rattrap": "poison", "firetrap": "burn"}[k]
    n, sn, amp, ex = eff(k), more_of(k, "n"), more_of(k, "p"), 0
    if rcount({"rattrap": "ratstack", "firetrap": "firestack"}[k]) and st_n("opp", kind):   # 중첩: 이미 걸려 있으면 2배
        sn, amp = sn * 2, amp * 2
    demon = devil_turn() and rcount({"rattrap": "demonrat", "firetrap": "demonfire"}[k])   # 악마의 쥐·악마의 불꽃
    if demon:
        n, = up444(n)
    if k == "rattrap" and rcount("ratbite"):      # 쥐 이빨 강화
        ex = lost_dmg(p, RATBITE_RATE)
    if k == "firetrap" and rcount("firestrong"):  # 강력 불꽃
        ex = extra_dmg(int(opp_max_hp(s.level) * FIRESTRONG_RATE))

    def more(d):
        out = []
        if k == "rattrap" and combo_on("blackdeath") and s.get("turn", 1) <= s.get("plague_until", 0):   # 흑사병 테러
            amp_status("opp", "poison", COMBO_AMP)
            out += [f"☣️ 중독 {COMBO_AMP}% 증폭 ({st_n('opp', 'poison'):,})", add_status("opp", "broken", 2)]
        if demon:
            out.append(inflict("devil", sn, amp))
        if k == "rattrap" and rcount("ratdisease"):   # 질병 내포
            out += [add_status("opp", "weak", 2), add_status("opp", "slow", 2)]
        if k == "firetrap" and rcount("firewound"):   # 불꽃의 상처
            out += ([add_status("opp", "wound", d)] if d > 0 else []) + [add_status("opp", "broken", 2)]
        if k == "firetrap" and combo_on("firecrema") and "ignite" in s.get("ab_used_turn", []):   # 눈덩이 화형
            s.burned_idx, s.ai_idx = s.ai_idx, None
            s.halluc_on = False               # 상대 눈덩이가 없으면 환각으로 바꿔 보일 것도 없음
            out.append("♨️ 상대가 고른 눈덩이 소멸")
        return out
    return strike(p, f"{TRAPS[k][0]} {TRAPS[k][1]} 발동!", n, kind, sn, amp, ex=ex, more=more)


def enchant_ball(i, kinds):
    """마법 부여: 피해 증가 + 고른 마법 (이미 같은 마법이 있으면 효과 2배)"""
    b = s.balls[i]
    magic = dict(b.get("magic") or {})
    pct = eff("enchant") * (2 if magic and rcount("enchstack") else 1)   # 중첩 마법 증폭
    for k in kinds:
        magic[k] = magic.pop(k) * 2 if k in magic else 1   # 다시 넣어서 가장 최근 마법이 맨 뒤에 오게
    s.balls[i] = {**b, "v": int(b["v"] * (100 + pct) / 100 + 0.5), "magic": magic, "ench": True}


def ench_choices():
    """마법 부여로 고를 수 있는 마법 (마법 확장: 약화·손상·둔화도)"""
    return MAGIC_ENCHANT + (("weak", "broken", "slow") if rcount("enchmore") else ())


def up_rate(key, base, mid, top):
    """마법 트리 강화 노드 (key, key-1)의 단계별 값. 상대에게 걸린 상태이상에만 씀"""
    return top if has_node(key + "-1") else mid if has_node(key) else base


def take_up(who, n):
    """받는 피해 증가: 상처·악의 표식(+1씩) → 취약(+1%씩) → 손상(x1.5, 손상 강화: x1.7 → x1.9)"""
    if n <= 0 or not s.get("status", {}).get(who):
        return n
    wd, dv, vu = (opp_hurt_n(k) if who == "opp" else st_n(who, k) for k in ("wound", "devil", "vuln"))
    n = ((int(n) + wd + dv) * (100 + vu) + 50) // 100
    return (n * (100 + (up_rate("12-7", 50, 70, 90) if who == "opp" else 50)) + 50) // 100 if st_n(who, "broken") else n


def status_thrown(who, had):
    """who가 눈덩이를 던지고 나면 둔화·약화·손상이 1씩 줄어듦. had: 던지기 전에 걸려 있던 것만 (반사로 방금 걸린 것은 제외)"""
    box = (s.get("status") or {}).get(who, {})
    for k in had:
        if box.get(k, 0) > 1:
            box[k] -= 1
        else:
            box.pop(k, None)


def status_copy():
    return {w: dict(v) for w, v in (s.get("status") or {"my": {}, "opp": {}}).items()}


def weaken(n, keep):
    """약화(곱하기) → 중독(빼기) 순서로 눈덩이 피해를 줄임. keep: status_tick이 준 (배율, 뺄 피해). 중독으로는 최대 90%까지만 줄어듦"""
    mult, cut = keep
    if n <= 0:
        return n
    if mult != 1:
        n = int(n * mult + 0.5)
    return max(n - cut, math.ceil(n * (1 - POISON_MAX) - 1e-9)) if cut else n


def status_tick(p, who):
    """who가 눈덩이를 던지기 직전: 화염 → 출혈 → 악의 표식 → 중독 피해. (쓰러졌는지, weaken에 줄 이번 눈덩이의 (배율, 뺄 피해))"""
    cut = 0
    target = "나의" if who == "my" else "상대"
    for kind in ("burn", "bleeding", "devil", "poison"):
        n = st_n(who, kind)
        if n <= 0:
            continue
        if who == "opp":                      # 잠재력 '마법 데미지 증가' (스택은 그대로, 피해만)
            n = opp_hurt_n("devil") if kind == "devil" else (n * (100 + tick_boost()) + 50) // 100
        if who == "opp":                      # 내가 주는 피해: 최종 피해 증가와 저주 적용 (눈더미는 쓰지 않음)
            n = curse_hit(n, pile=False)[0]
        else:
            n = take_up("my", n)
        if rcount("devilstaff"):              # 악마의 지팡이: 받는 피해 x1.5
            n = int(n * DEVIL_MULT + 0.5)
        sh, dmg = p.sh[who], n
        if kind == "burn" and sh > 0:         # 보호막에는 2배 (화염 강화: 3배 → 5배), 보호막을 부수고 남은 만큼만 체력에
            bs = up_rate("12-4", BURN_SHIELD, 3, 5) if who == "opp" else BURN_SHIELD
            dmg = n * bs if n * bs <= sh else sh + n - -(-sh // bs)
        icon, name = STATUS[kind][:2]
        i, before = len(p.steps), p.hp[who]
        p.step(f"{icon} {name}! {target} 피해 {dmg:,}", pause=0.4, fx="hurt" if who == "my" else "zap",
               hit=True, raw=True, pierce=kind == "bleeding", **{who: -dmg})
        if kind == "bleeding" and who == "opp" and sh > 0 and has_node("12-3") and not p.dead("opp"):
            ex = extra_dmg(st_n("opp", kind) * (100 + tick_boost()) * up_rate("12-3", 0, 50, 100) // 10000)   # 출혈 강화: 보호막에만 추가피해
            ex = curse_hit(ex, pile=False, bonus=ex)[0]
            ex = min(int(ex * DEVIL_MULT + 0.5) if rcount("devilstaff") else ex, p.sh[who])
            if ex > 0:
                p.step(f"{icon} 출혈 강화! 상대 보호막 추가피해 {ex:,}", pause=0.3, fx="zap", raw=True, opp=-ex)
        if kind == "poison":                  # 중독 강화: 10% → 25% → 50%
            rate = up_rate("12-5", POISON_RATE, 0.25, 0.5) if who == "opp" else POISON_RATE
            cut = int(max(before - p.hp[who], 0) * rate + 0.5)
            if cut:
                p.steps[i]["msg"] += f" · 눈덩이 피해 -{cut:,}"
        if p.dead("my"):
            p.do("lose")
            return True, (1, cut)
        if p.dead("opp"):
            p.do("clear")
            return True, (1, cut)
    weak = up_rate("12-6", WEAK_MULT, 0.3, 0.1) if who == "opp" else WEAK_MULT   # 약화 (약화 강화: 70% → 90% 감소)
    return False, (weak if st_n(who, "weak") else 1, cut)


def curse_hit(n, pile=True, bonus=0):
    """상대에게 주는 피해에 최종 피해 증가(잠재력)와 저주를 적용 → (최종 피해, 저주 배율, 저주가 적용됐는지)
    저체온증(눈보라 중 x0.4) → 눈더미(이번 레벨 첫 피해 x0.2) → 생체보호막(최대체력 60%까지)"""
    if n <= 0:
        return n, 1, False
    extra = final_dmg(min(bonus, n)) if bonus else 0         # bonus: n에 포함된 추가피해 (받는 피해 증가가 적용되지 않음)
    n = take_up("opp", final_dmg(n) - extra) + extra         # 상대의 취약·상처·악의 표식·손상
    m = 1.0
    if ccount("cold") and storm_stage():
        m *= COLD_MULT
    if pile and ccount("pile") and not s.get("pile_used"):
        m *= PILE_MULT
        s.pile_used = True
    out = int(n * m + 0.5) if m != 1 else n
    capped = False
    cap = max(1, int(opp_max_hp(s.level) * SHIELD_CAP))      # 상대 최대체력이 1이어도 피해가 0이 되지 않게
    if ccount("shield") and out > cap:
        out, capped = cap, True
    return out, m, (m != 1 or capped)


def hit_tail(label_parts, mult, total):
    """'저주 & 치명타! 1.2배 피해! 총 피해 n' 모양의 뒷부분"""
    label = " & ".join(label_parts) + "!"
    times = f" {mult:g}배 피해!" if round(mult, 2) != 1 else ""
    return f"{label}{times} 총 피해 {total}"


def curse_heal(n, hp_now):
    """오만: 체력이 50% 이상이면 회복량 절반 → (회복량, 저주 적용 여부)
    빛의 망토: 회복량 +20% (1개마다, 오만보다 먼저)"""
    if rcount("lightcloak"):
        n = int(n * (1 + LIGHTCLOAK_RATE * rcount("lightcloak")) + 0.5)
    if ccount("burden") and hp_now >= s.my_max * BURDEN_LINE:
        return int(n * BURDEN_MULT + 0.5), True
    return n, False


def turn_start_curses(p, first):
    """턴 시작 저주: 새벽 안개(첫 턴)·돌발안개·헤더 저격·무한 활력·방어 무장(첫 턴)
    + 유물: 방패(첫 턴)·보호 스톤(매 턴) 보호막 / 저주 '유물의 무게': 유물 하나마다 체력 -1"""
    if ccount("moneypress") and s.get("gold", 0) >= MONEYPRESS_PER:   # 돈의 압박: 골드 1000당 1
        curse_hp_loss(p, "💰", "돈의 압박", s.gold // MONEYPRESS_PER * ccount("moneypress"), speed=HALF_LOG)
        if p.dead("my"):
            return
    if ccount("relicweight") and relic_total():
        curse_hp_loss(p, "🎒", "유물의 무게", RELICWEIGHT_HP * relic_total() * ccount("relicweight"), speed=HALF_LOG)
        if p.dead("my"):
            return
    my_sh = (SHIELDR_N * rcount("shieldr") if first else 0) + GUARDSTONE_N * rcount("guardstone")
    if my_sh:
        s.my_shield = s.get("my_shield", 0) + my_sh
        p.sh["my"] += my_sh
        names = (["🛡 방패"] if first and rcount("shieldr") else []) + (["🔰 보호 스톤"] if rcount("guardstone") else [])
        p.step(f"{' · '.join(names)}! 나의 보호막 +{my_sh:,}", pause=0.4)
    heal = POTATO_HP * rcount("sweetpotato")              # 고구마
    if rcount("healring"):                                # 회복의 반지: 잃은 체력의 20%
        heal += int((p.my_max - p.hp["my"]) * HEALRING_RATE)
    if heal and 0 < p.hp["my"] < p.my_max:
        h, _ = curse_heal(heal, p.hp["my"])
        names = (["🍠 고구마"] if rcount("sweetpotato") else []) + (["💍 회복의 반지"] if rcount("healring") else [])
        p.step(f"{' · '.join(names)}! 체력 {h} 회복", my=h, pause=0.4, fx="heal")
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
        if frozen() and rcount("coldblood"):              # 냉각 혈: 빙결 동안 적 회복 -50%
            n = int(n * (1 - COLDBLOOD_RATE) + 0.5)
        before = p.hp["opp"]
        p.step(f"♾️ 무한 활력! 상대 체력 {n:,} 회복", opp=n, pause=0.6)
        if p.hp["opp"] == before:                         # 이미 가득이면 로그 생략
            p.steps.pop()


def maxhp_zero_death(p):
    """최대체력이 0이면 (라운드·턴 시작 때) 바로 쓰러짐"""
    if p.my_max <= 0 and not any(st_.get("do") == "lose" for st_ in s.queue + p.steps):
        p.step("💀 최대체력이 0이 되어 쓰러졌어요!", pause=0.6)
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
    ensure_giants()                       # 눈보라 단계별 거대 눈덩이 최소 개수 보장
    s.phase = "show"                      # show -> pick -> throw
    s.my_idxs = []
    s.ai_idx = None
    s.mode = None                         # None / ignite / merge / detect / double / trap
    s.sel = []                            # 결합·양손잡이에서 고른 눈덩이들
    s.mode_idx = None                     # 지금 쓰는 능력(보유 슬롯 번호)
    s.detected = []
    s.radar_found = []                    # 감지 레이더로 조사한 눈덩이 (증폭·해체 레이더)
    s.radar_all = False                   # 악마의 레이더: 모든 눈덩이를 조사한 것으로 침
    s.radar_msg = None                    # 감지 레이더 강화로 추가 정보를 얻었을 때 안내
    s.trap_idx = None                     # 가시 함정을 설치한 눈덩이 번호
    s.rat_idx = s.fire_idx = None         # 쥐 함정·불꽃 함정을 설치한 눈덩이 번호
    s.ench_kinds = []                     # 마법 부여: 고른 마법들
    s.ench_last = None                    # 마법 부여 복제: 이번 턴에 부여한 마법들
    s.burned_idx = None                   # 눈덩이 화형: 소멸한 상대 눈덩이 번호
    s.swap_from = None                    # 교체 전 내 눈덩이 번호 (교체 취소용)
    s.ambi_used = False                   # 이번 턴에 양손잡이를 썼는지
    s.throw_pending = False               # 던지기를 눌렀는지 (두 번 눌러도 한 번만 던짐)
    s.active = set()                      # 이번 라운드에 켜 둔 '던지기 전' 능력(보유 슬롯 번호)
    s.turn_uses = 0                       # 저주 '제약': 이번 턴에 쓴 능력 수
    s.devil_turn_n = 0                    # 악마와의 거래: 이번 턴 사용 횟수
    s.ignite_dmg = 0                      # 악마의 점화: 이번 턴 점화 피해
    s.ab_used_turn = []                   # 이번 턴에 쓴 사용 능력 (조합 유물용)
    s.powerstorm_done = False             # 위력 폭풍: 이번 턴 발동 여부
    s.sac_n = 0                           # 피의 희생: 이번 턴에 쓴 횟수
    s.sac_lost = 0                        # 피의 희생: 이번 턴에 피해 증가로 쳐 주는 잃은 체력
    s.pizza_on = False                    # 피자 붕어빵: 이번 턴 내 눈덩이 피해 +50%
    s.bless_dbl = None                    # 증폭 축복의 목걸이: 축복 2배를 받는 눈덩이
    s.swap_stole = False                  # 강탈 교체: 상대 눈덩이를 뺏었는지
    s.blessed_turn = False                # 이번 턴에 눈의 축복이 적용됐는지 (축복자의 옷·부의 축복)
    s.trap_hit = False                    # 이번 턴 가시 함정이 발동했는지 (가시 박힌 짱돌)
    s.sniped = set()                      # 저주 '헤더 저격': 이번 턴 못 쓰는 능력
    s.halluc_on = False                   # 저주 '환각': 이번 턴 정보가 뒤바뀌어 보이는지
    s.confused = False                    # 저주 '정신 착란'이 이번 턴에 발동했는지


def glove_purify():
    """정화자의 장갑: 5라운드마다 무작위 저주 하나 정화. 정화했으면 알림 문구를 돌려줌"""
    if not rcount("purifier"):
        return None
    s.purifier_n = s.get("purifier_n", 0) + 1
    if s.purifier_n < PURIFIER_EVERY:
        return None
    s.purifier_n = 0
    if not s.curses:                      # 그때 저주가 없으면 그냥 넘어감
        return None
    ck = random.choice(list(s.curses))
    cu = CURSES[ck]
    return f"🧼 정화자의 장갑! {cu['icon']} {cu['name']} 저주를 정화했어요{remove_curse(ck)}"


def start_level(level):
    prev_hp = s.get("my_hp", 0) + s.get("my_delta", 0)
    s.level = level
    s.glove_msg = glove_purify() if level > 1 else None   # 저주가 이번 라운드에 적용되기 전에 먼저 정화
    s.turn = 1                            # 이 레벨에서 몇 번째 턴인지 (눈보라 판정용)
    s.devil_uses = 0                      # 악마와의 거래: 이번 라운드 사용 횟수 (악마의 심장)
    s.pile_used = False                   # 저주 '눈더미': 이번 레벨 상대가 처음 받는 피해인지
    s.my_shield = s.opp_shield = 0        # 보호막
    s.lv_down = {}                        # 저주 '브레인 스모그': 이번 레벨 동안 낮아진 능력 레벨
    s.lv_up = {}                          # 빛나는 잉크: 이번 레벨 동안 올라간 능력 레벨
    s.free_reroll_used = False            # 변덕쟁이 가면: 이번 라운드 무료 리롤
    s.yeti_used = False                   # 설인의 형상: 이번 라운드 눈보라 첫 눈덩이를 던졌는지
    s.hp_lost_lv = False                  # 저주 '죄책감': 이번 레벨에 체력을 잃었는지
    s.bleed_on = False                    # 저주 '출혈': 이번 라운드에 체력을 잃었는지
    s.halfhp_used = False                 # 저주 '부담감'(절반): 이번 라운드에 발동했는지
    s.opp_taken = 0                       # 저주 '복수심': 이번 라운드에 적이 받은 피해
    s.injured = ccount("injury") > 0      # 저주 '부상': 첫 턴만
    s.plague_until = 0                    # 역병 수류탄이 지속되는 마지막 턴
    s.dots = []                           # 소각의 불꽃·역병 수류탄·불꽃 함정: 다음 턴들에 줄 피해
    s.status = {"my": {}, "opp": {}}      # 상태이상은 라운드가 끝나면 모두 사라짐
    s.freeze_carry = False                # 초냉각의 장갑: 다음 턴까지 빙결의 피해 증가 효과만 이어짐
    s.freeze_weak = False                 # 저주의 빙결: 다음 적 피해 -50%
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
    s.gold_hp_mult = 1 + MONEYRESIST_RATE * s.get("gold", 0) * ccount("moneyresist")   # 돈의 저항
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
        if s.glove_msg:
            p.step(s.glove_msg, pause=1.0)
        if rcount("glowink"):                 # 빛나는 잉크: 사용 능력 2개 레벨 +1 (1개마다 +1)
            use = [k for k in s.abilities if ABILITIES[k]["kind"] != "passive"]
            pick = random.sample(use, min(GLOWINK_N, len(use)))
            for k in pick:
                s.lv_up[k] = rcount("glowink")
            if pick:
                names = ", ".join(f"{ABILITIES[k]['icon']} {ABILITIES[k]['name']}" for k in pick)
                p.step(f"🖋️ 빛나는 잉크! {names} 이번 라운드 레벨 +{rcount('glowink')}", pause=0.8)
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
        if not p.dead("my") and rcount("phantomsword"):   # 환영의 검: 적 최대체력의 5%
            n2, cm, cursed = curse_hit(int(opp_max_hp(s.level) * PHANTOM_RATE))
            p.step(f"⚔️ 환영의 검! 상대 피해 {n2:,}", opp=-n2, pause=0.6, fx="zap")
        if not p.dead("my") and rcount("giantsword"):   # 거인학살자의 검: 체력 차이의 40%
            n = int(abs(p.hp["opp"] - p.hp["my"]) * GIANTSWORD_RATE)
            if n:
                n2, cm, cursed = curse_hit(n)
                p.step(f"🗡️ 거인학살자의 검! 상대 피해 {n2:,}", opp=-n2, pause=0.8, fx="me")
                if p.dead("opp"):
                    p.do("clear")
                    s.queue += p.steps
                    return
        if shuriken_tick(p):                  # 수리검 (첫 턴)
            s.queue += p.steps
            return
        if not p.dead("my"):
            lose_gold_holes(p)
            turn_start_curses(p, first=True)
        s.queue += p.steps


# 잠재력 노드 번호가 바뀔 때마다 판(버전)을 올리고, 예전 기록의 번호를 지금 번호로 옮김
POT_VERSION = 10                # 10판: 12번 노드가 기초 마법 증폭(1200)에서 고유 마법 강화(100)로 바뀜 (차액 환불) / 9판: 마법 트리 적용 노드의 번호가 다른 효과로 바뀜 (산 사람은 POT_REFUND_V8로 환불) / 8판: vip 티켓(5-4)이 생겨 리롤 할인 5-5, 황금 리롤 5-6으로 / 7판: 마녀의 추가 지각(3-1)이 생겨 저주 리롤 3-2, 저주 스킵 3-3으로 / 6판: 관통자의 자질(2-2)이 생겨 전략적 훈련 2-3, 전략적 선택 2-4로 / 5판: 최종 폭풍·최종 추가피해 강화를 한 칸 아래로 / 4판: 전략적 훈련(2)·선택(3)을 전략 트리(2-2, 2-3)로 합치고 뒤 트리를 하나씩 당김


def move_node(k, v):
    """v판의 노드 번호 k를 지금 번호로"""
    if v == 1 and k == "2-1" or v == 2 and k == "2-2":   # 전략적 선택: 1판 '2-1' → 2판 '2-2' → 3판 '3'
        k = "3"
    if v <= 3:
        top, *rest = k.split("-")
        top = {"2": "2-2", "3": "2-3", "4": "3", "5": "4", "6": "5", "7": "6"}.get(top, top)
        k = "-".join([top, *rest])
    if v <= 4:
        k = {"7-2-1-1": "7-2-1-1-1", "7-3-1-1": "7-3-1-1-1"}.get(k, k)
    if v <= 5 and k[:3] in ("2-2", "2-3"):
        k = {"2-2": "2-3", "2-3": "2-4"}[k[:3]] + k[3:]
    if v <= 6 and k[:3] in ("3-1", "3-2"):
        k = {"3-1": "3-2", "3-2": "3-3"}[k[:3]] + k[3:]
    if v <= 7 and k[:4] in ("5-4", "5-5", "5-4-", "5-5-"):
        k = f"5-{int(k[2]) + 1}{k[3:]}"
    return k


def move_run_nodes():
    """진행 중이던 판(이어하기 포함)의 노드 번호를 지금 번호로"""
    v = s.get("pot_v", 3)
    if v < POT_VERSION:
        s.pot_nodes = [move_node(k, v) for k in s.get("pot_nodes", [])]
        s.pot_v = POT_VERSION


def has_node(k):
    """이번 판에 이 잠재력 노드가 적용되는지 (게임 시작 때 정해짐)"""
    return k in s.get("pot_nodes", ())


def use_kind_max(kind):
    """종류별(섞기 전 / 고르기 전 / 던지기 전) 사용 능력의 최대 보유 수 (잠재력 '확장 트리'로 +1)"""
    return USE_KIND_MAX + has_node({"shuffle": "10-1", "pre": "10-2", "post": "10-3"}[kind])


def skip_until():
    """잠재력 '스킵 트리': 스킵의 단검을 쓸 수 있는 마지막 라운드 (없으면 0)"""
    return max((n for k, n in (("9", 2), ("9-1", 4), ("9-1-1", 7), ("9-1-1-1", 10), ("9-1-1-1-1", 15)) if has_node(k)),
               default=0)


def reset_game():
    s.abilities = []                      # 보유 능력 (종류별 1칸, 중복 없음)
    s.ab_lv = {}                          # 능력별 보유 단계 (1 = 처음 얻음, 2 = 1번 강화 ...)
    s.my_max = BASE_MY_HP
    s.endless = True                      # 항상 무한모드 (레벨 5 뒤에도 계속, 끝낼지 묻지 않음)
    s.balloons_done = False               # 이번 판에서 최고기록 풍선을 이미 띄웠는지
    s.over_reason = "lose"                # 게임이 끝난 이유: lose(쓰러짐) / quit(포기)
    s.rec_step = "ask"                    # 기록 등록: ask(물어봄) / name(닉네임 입력) / done / skip
    s.auto_rec_tried, s.auto_rec_msg = False, None   # 로그인한 사람의 자동 등록
    s.my_record = None                    # 방금 등록한 기록
    s.live_rec = None                     # 플레이 중에 실시간으로 올린 기록
    s.confirm_quit = False
    s.quit_cleared = None                 # 무한모드 질문에서 포기했을 때 클리어 레벨
    s.magic_tip = {}                      # 마법마다 처음 나온 턴 ("레벨-턴")
    s.giant_tip = None                    # 거대 눈덩이 첫 등장 안내를 보여준 턴 (레벨, 턴)
    s.curses = {}                         # 가진 저주 {저주: 개수}
    s.demolished = []                     # 철거로 초기화된 능력 기록 (능력, 원래 레벨)
    s.gold, s.gold_gain = 0, 0            # 골드 (무한모드부터 사용)
    s.reroll_n, s.boost_n = 0, 0          # 리롤·강화를 한 횟수 (비용이 계속 오름, 한 판 동안 유지)
    s.creroll_n, s.cskip_n = 0, 0         # 저주 리롤·저주 스킵을 한 횟수
    s.creroll_visit = 0                   # 이번 저주 라운드에 쓴 무료 저주 리롤 (잠재력 '저주 리롤 제공')
    s.creroll_free_used, s.cskip_free_used = 0, 0   # 잠재력 무료 저주 리롤·스킵을 쓴 횟수
    s.gift_done, s.gift_choose, s.gift_msg = False, None, None   # 잠재력: 상점의 인심
    s.relics = {}                         # 가진 유물 {유물: 개수}
    s.shop_reroll_n = 0                   # 상점 리롤 횟수 (비용이 계속 오름)
    s.skipped_lv = []                     # 스킵의 단검으로 넘긴 라운드 (PP 정산에서 제외)
    s.strat_hp = 0                        # 책략가의 자질로 얻은 최대체력 합계 (책략의 되풀이용)
    s.golden_n = 0                        # 황금 리롤 횟수 (비용이 계속 오름)
    s.shop_free_used, s.golden_free_used = 0, 0   # 잠재력 맛보기: 이번 판에 쓴 무료 상점 리롤·황금 리롤
    s.shop_pending, s.shop_offer, s.shop_bought = False, [], []
    s.next_shop = SHOP_EVERY              # 다음 상점 레벨 (상점 사보타지로 늦어짐)
    s.split_left, s.split_val = 0, 0      # 분열 짱돌: 남은 눈덩이 수 / 추가피해
    s.perm_crit, s.sac_total = 0, 0       # 집중 출혈: 영구 치명타 확률 / 희생의 증폭: 피의 희생 사용 수
    s.topaz_used = False                  # 수명의 토파즈: 부활을 썼는지
    s.witch_next = False                  # 마녀의 장난: 다음 저주 선택지가 모두 미지의 저주
    s.offer_boost = False
    s.curse_offer = []
    s.run_best = 0                        # 이번 판에서 리더보드 1등 기록을 넘은 레벨
    s.sac_nerfed = True                   # 새 판: 피의 희생 긴급 조정 대상 아님
    s.run_id = os.urandom(6).hex()        # 이번 판 번호 (PP를 같은 판에서 두 번 받지 않게)
    s.snp_settled, s.snp_msg, s.save_wiped = False, None, False
    pot = my_pot() if "my_pot" in globals() else None   # 잠재력 강화: 로그인한 회원의 해금 노드 (처음 접속 때는 아직 없음)
    s.pot_nodes = list(pot["nodes"]) if pot and not is_classic() else []   # 클래식 모드: 잠재력 적용 안 함
    s.pot_v = POT_VERSION
    s.my_max += 10 * has_node("1") + 10 * has_node("1-1") + 20 * has_node("1-1-1")   # 기초·추가 기초·더 기초 훈련
    if not is_classic():                                       # 기초 자본 / 상급 자본 (골드는 듀얼만)
        s.gold += (100 * has_node("1-2") + 1000 * has_node("1-2-1")
                   + 3000 * has_node("1-2-1-1") + 10000 * has_node("1-2-1-1-1")
                   + 50000 * has_node("1-2-1-1-1-1"))   # 최상급 / 절대적 자본
    for node, ab in (("1-1-2", "pebble"), ("1-1-2-1", "pebble"), ("1-1-2-1-1", "pebble"), *(("1-1-2-1-1-1", "pebble"),) * 2,   # 상비 자갈돌 / 추가 / 최종
                     ("1-1-3", "agile"), ("1-1-3-1", "agile"), ("1-1-3-1-1", "agile"), *(("1-1-3-1-1-1", "agile"),) * 2,     # 기초 민첩 훈련
                     ("1-1-4", "precision"), ("1-1-4-1", "precision"), ("1-1-4-1-1", "precision"), *(("1-1-4-1-1-1", "precision"),) * 2,   # 기초 정밀 훈련
                     ("1-1-5", "greed"), ("1-1-5-1", "greed"), ("1-1-5-1-1", "greed"), *(("1-1-5-1-1-1", "greed"),) * 2,     # 기초 탐욕
                     ("1-1-6", "regen"), ("1-1-6-1", "regen"), ("1-1-6-1-1", "regen"), *(("1-1-6-1-1-1", "regen"),) * 2):    # 기초 재생 훈련
        if has_node(node) and not (is_classic() and ab in CLASSIC_EXCLUDE) and not is_maxed(ab):
            gain(ab)
    for node, rk in (("1-1-2-2", "sand"), ("1-1-2-2-1", "sand"), ("1-1-2-2-1-1", "sand"),     # 상비 모래
                     ("1-1-3-2", "cloak"), ("1-1-3-2-1", "cloak"), ("1-1-3-2-1-1", "cloak"),   # 상비 망토
                     ("1-1-4-2", "target"), ("1-1-4-2-1", "target"), ("1-1-4-2-1-1", "target"),   # 상비 과녁
                     ("1-1-5-2", "goldcoin"), ("1-1-5-2-1", "goldcoin"), ("1-1-5-2-1-1", "goldcoin"),   # 상비 금화
                     ("1-1-6-2", "sprout"), ("1-1-6-2-1", "sprout"), ("1-1-6-2-1-1", "sprout")):  # 상비 새싹
        if has_node(node):
            buy_relic(rk)
    start_level(1)


def use_ability(idx):
    # 사용한 뒤 N라운드 동안 쓸 수 없음 (라운드가 끝날 때마다 1씩 감소)
    s.cd[idx] = max(0, cd_of(s.abilities[idx]))    # 사용 직후 남은 쿨타임 = 적힌 쿨타임
    s.turn_uses = s.get("turn_uses", 0) + 1           # 저주 '제약'용
    if rcount("eclock"):                              # 전자 시계: 다른 사용 능력 하나 쿨타임 -1
        cand = [j for j, c in enumerate(s.cd) if j != idx and c > 0]
        if cand:
            s.cd[random.choice(cand)] -= 1
    k_ = s.abilities[idx]
    if k_ not in s.get("ab_used_turn", []):           # 이번 턴에 쓴 사용 능력 기록 (조합 유물용)
        s.ab_used_turn = s.get("ab_used_turn", []) + [k_]
    add_pop(ABILITIES[s.abilities[idx]]["icon"])      # 장면 가운데에 능력 이모티콘 이펙트
    p = Plan()
    if ccount("weight"):                              # 저주: 능력의 무게
        curse_hp_loss(p, "🏋️", "능력의 무게", WEIGHT_HP * ccount("weight"), speed=FAST_LOG)
    if ccount("breath") and s.turn_uses > BREATH_FREE:   # 저주: 호흡 곤란 (3번째 능력부터)
        lost = lose_max_hp(BREATH_MAX * ccount("breath"))
        if lost:
            p.step(f"🫁 호흡 곤란! 최대체력 -{lost}", pause=0.5, fx="hurt")
    if ccount("brainsmog"):                           # 저주: 브레인 스모그 (다른 사용 능력 레벨 ↓)
        others = [k for j, k in enumerate(s.abilities)
                  if j != idx and ABILITIES[k]["kind"] != "passive" and lv_of(k) > 1]
        for k in others:
            s.lv_down[k] = s.lv_down.get(k, 0) + ccount("brainsmog")
        if others:
            p.step(f"🧠 브레인 스모그! 다른 사용 능력 레벨 -{ccount('brainsmog')}", pause=0.5)
    s.queue += p.steps


FAST_MODE = 1 / 8          # 고속 모드: 모든 로그가 8배 빠르게
FAST_RELICS = ((40, 4), (20, 2))   # (유물 수, 고속 모드 속도 배수): 40개 이상 4배(32배 빠르게), 20개 이상 2배(16배 빠르게)


def fast_rate():
    """고속 모드의 대기 시간 배율: 1/8, 유물이 20개 이상이면 1/16, 40개 이상이면 1/32"""
    n = relic_total()
    return FAST_MODE / next((m for need, m in FAST_RELICS if n >= need), 1)


POP_TIME = 1.0          # 이모티콘 이펙트 길이(초)
DEATH_TIME = 1.4        # 사망 모션(해골) 길이(초)


def add_pop(icon):
    """장면 가운데에 능력 이모티콘을 띄움 (여러 개면 겹쳐서)"""
    s.fx_icons = [p for p in s.get("fx_icons", []) if time.time() - p[1] < POP_TIME]
    s.fx_icons.append((icon, time.time()))


def cancel_mode():
    s.mode = None
    s.ench_kinds = []
    s.mode_idx = None
    s.sel = []


# 눈보라: 한 레벨에서 승부가 길어지면 모든 눈덩이(나·상대) 피해 증가
STORM_TURN_1 = 5            # 이 턴 수만큼 승부가 안 나면 다음 턴부터 +5
STORM_TURN_2 = 10           # 이 턴 수만큼 승부가 안 나면 다음 턴부터 +5 그리고 2배
STORM_PLUS = 5
STORM_STEP = 5              # 그 뒤로 5턴마다 배율 +1 (2배 → 3배 → 4배 ...)


def storm_stage():
    """0: 없음 / 1: +5 / 2: +5 그리고 2배 / 3: 3배 / 4: 4배 ... (10턴 뒤로 5턴마다 한 단계)"""
    done = s.turn - 1                         # 이미 끝난 턴 수
    if done >= STORM_TURN_2:
        base = 2 + (done - STORM_TURN_2) // STORM_STEP
    else:
        base = 1 if done >= STORM_TURN_1 else 0
    return max(base, s.get("storm_forced", 0))  # 저주 '기상 악화'로 바로 시작한 단계


def storm_mult(st_=None):
    """눈보라 배율: 2단계 2배, 3단계 3배 ... (1단계 이하는 1배)"""
    st_ = storm_stage() if st_ is None else st_
    return st_ if st_ >= 2 else 1


def storm_val(v, opp=False):
    """눈보라가 적용된 눈덩이 피해 (예: 1 → 6 → 12)
    opp: 상대가 던지는 눈덩이 (저주 '눈보라의 축복' 1개마다 눈보라 효과 +100%)"""
    st_ = storm_stage()
    boost = 1 + (STORMUP_RATE * ccount("stormup") if opp else 0)   # 눈보라의 축복: 1개마다 +200%
    if st_ >= 1:
        v += STORM_PLUS * boost
    if st_ >= 2:
        v *= 1 + (storm_mult(st_) - 1) * boost
    return v


def end_round():
    s.opp_shield = 0                          # 턴이 끝나면 보호막은 모두 사라짐
    if not rcount("canteen"):                 # 수통: 나는 보호막을 잃지 않음
        s.my_shield = 0
    s.injured = False                         # 저주 '부상'은 첫 턴만
    ready = sum(1 for i, c in enumerate(s.cd) if c == 1 and ABILITIES[s.abilities[i]]["kind"] != "passive")
    s.cd = [max(0, c - 1) for c in s.cd]
    extra_cd = (1 if has_node("4-2") else 0) + (1 if has_node("4-2-1") else 0)   # 쿨타임 추가/최종 감소
    if extra_cd:
        cand = [i for i, k in enumerate(s.abilities) if is_use(k) and s.cd[i] > 0]
        random.shuffle(cand)
        for i in cand[:extra_cd]:
            s.cd[i] = max(0, s.cd[i] - 1)
    was_frozen = frozen()
    carry = rcount("supercool") > 0 and was_frozen   # 초냉각의 장갑
    before = storm_stage()
    s.turn += 1
    new_round()
    s.freeze_carry = carry
    if was_frozen and rcount("freezecurse"):   # 저주의 빙결: 빙결이 끝나면 다음 적 피해 -50%
        s.freeze_weak = True
    after = storm_stage()
    if after != before:                       # 눈보라 시작 / 강해짐 알림
        msg = (f"🌨️ 눈보라! 눈덩이 피해 +{STORM_PLUS}" if after == 1
               else f"🌨️ 눈보라가 거세졌어요! 눈덩이 피해 +{STORM_PLUS} 그리고 {storm_mult(after)}배!")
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
    if not p.dead("my") and ready and rcount("scatterthorn"):   # 산란 가시: 쿨타임이 다 돈 능력마다
        n2, cm, cursed = curse_hit(SCATTER_DMG * rcount("scatterthorn") * ready)
        p.step(f"🎋 산란 가시! 상대 피해 {n2:,}", opp=-n2, pause=0.4, fx="zap")
        if p.dead("opp"):
            p.do("clear")
            s.queue += p.steps
            return
    if not p.dead("my") and dot_tick(p):      # 소각의 불꽃·역병 수류탄·불꽃 함정
        s.queue += p.steps
        return
    if shuriken_tick(p):                      # 수리검
        s.queue += p.steps
        return
    if not p.dead("my"):
        lose_gold_holes(p)
        turn_start_curses(p, first=False)
    s.queue += p.steps


def shuriken_tick(p):
    """수리검: 턴 시작마다 적에게 피해 (1개마다 2). 상대가 쓰러지면 True"""
    if p.dead("my") or not rcount("shuriken"):
        return False
    n2, cm, cursed = curse_hit(SHURIKEN_DMG * rcount("shuriken"))
    p.step(f"✴️ 수리검! 상대 피해 {n2:,}", opp=-n2, pause=0.4, fx="zap")
    if p.dead("opp"):
        p.do("clear")
        return True
    return False


def dot_tick(p):
    """소각의 불꽃·역병 수류탄·불꽃 함정: 턴 시작마다 남은 피해를 줌. 상대가 쓰러지면 True"""
    keep = []
    for d in s.get("dots", []):
        if d.get("st"):                       # 역병 수류탄·불꽃 함정: 피해 + 상태이상
            if d["left"] > 1:
                keep.append({**d, "left": d["left"] - 1})
            title = f"{d['icon']} {d['name']}!"
            if (plague_hit(p, title, d["n"], d["sn"], d["amp"], pause=0.4) if d["st"] == "poison"   # 역병 수류탄
                    else strike(p, title, d["n"], d["st"], d["sn"], d["amp"], pause=0.4, ex=d.get("ex", 0))):
                s.dots = []
                return True
            continue
        p.step(f"{d['icon']} {d['name']}! 상대 피해 {d['n']:,}", opp=-d["n"], pause=0.4, fx="zap")
        if d["left"] > 1:
            keep.append({**d, "left": d["left"] - 1})
        if p.dead("opp"):
            s.dots = []
            p.do("clear")
            return True
    s.dots = keep
    return False


def add_status_dot(k, n, kind, sn, amp, turns=DOT_TURNS):
    """다음 turns턴 동안 턴 시작에 피해 n + 상태이상 sn + 증폭 amp%"""
    a = ABILITIES[k]
    s.dots = s.get("dots", []) + [{"icon": a["icon"], "name": a["name"], "n": n, "left": turns,
                                   "st": kind, "sn": sn, "amp": amp}]


CLASSIC_EXCLUDE = {"greed", "farming"}            # 클래식 모드에는 나오지 않는 능력 (골드 관련)


def clear_level():
    if not is_classic():
        play_clear(s.level)                            # 유저 관리의 '가장 최근 클리어' (듀얼 모드)
    if not is_classic() and s.level not in s.get("skipped_lv", []):   # 일일퀘스트
        day_played()
        day_add(clear=1, **({"r50": 1} if s.level >= 50 else {}))
    s.status = {"my": {}, "opp": {}}                   # 상태이상은 라운드 종료까지
    s.lv_down = {}                                     # 브레인 스모그는 이번 레벨까지만
    msgs = []
    if ccount("robbery"):                              # 저주 '강탈': 보상을 받기 전 보유 골드의 10% (1개마다)
        m = lose_gold(ROBBERY_RATE * ccount("robbery"), "🦹 강탈")
        if m:
            msgs.append(m)
    s.gold_gain = 0 if is_classic() else gold_reward(s.level)   # 적 처치 보상 골드 (클래식은 없음)
    s.gold = s.get("gold", 0) + s.gold_gain
    s.offer_boost = False                              # 이번 선택지를 골드로 강화했는지
    s.shop_msg = None
    if rcount("lifeext"):                              # 생명 추출기: 처치하면 최대체력 증가
        s.my_max += LIFEEXT_MAX * rcount("lifeext")
    if rcount("finaldevil"):                           # 최종 악마와의 거래: 승리시 악마 유물 1개당 +4
        s.my_max += 4 * demon_count()
    s.my_max += (has_node("1-1-1-1") + has_node("1-1-1-1-1")
                 + 2 * has_node("1-1-1-1-1-1"))        # 잠재력 극기 훈련 / 더 극한 훈련 / 최종 극기 훈련
    every = 5 if has_node("2-1-2-1-1") else 10 if has_node("2-1-2-1") else 20
    if has_node("2-1-2") and s.level % every == 0 and s.get("strat_hp"):   # 잠재력 '책략의 되풀이'
        s.my_max += s.strat_hp                         # 되풀이로 얻은 체력은 다음 되풀이에 세지 않음
        msgs.append(f"🔁 책략의 되풀이! 최대체력 +{s.strat_hp:,}")
    lost = lose_max_hp(GRUDGE_MAX * ccount("grudge"))  # 저주 '원한': 처치하면 최대체력 감소
    if lost:
        msgs.append(f"😠 원한! 최대체력 -{lost}")
    if ccount("guilt") and not s.get("hp_lost_lv"):    # 저주 '죄책감': 체력을 안 잃고 이기면
        lost = lose_max_hp(GUILT_MAX * ccount("guilt"))
        if lost:
            msgs.append(f"😔 죄책감! 최대체력 -{lost}")
    s.grudge_msg = " · ".join(msgs) or None
    # 마지막 레벨을 처음 깼으면 클리어 화면, 아니면 바로 능력 선택
    s.phase = "clear"                                  # 항상 무한모드: 레벨 5 뒤에도 바로 능력 선택
    # 최고기록: 리더보드 1등 기록 (이번 판에서 넘었으면 이번 판 기록)
    best = record_best()
    s.new_record = s.endless and best is not None and s.level > best
    if s.new_record:
        s.run_best = s.level
    live_record(s.level)                               # 로그인: 내 최고기록을 넘었으면 바로 랭킹에 반영
    s.offer = pick_offer(ability_offer_n())                            # 능력 3가지 중 하나 선택
    s.offer_all = None
    if s.level == 1 and has_node("2-3"):                 # 잠재력 '전략적 훈련': 모든 상시 능력 중 하나
        s.offer = [k for k in ABILITIES if ABILITIES[k]["kind"] == "passive" and can_offer(k)
                   and not (k in ENDLESS_ONLY and not s.endless) and not (is_classic() and k in CLASSIC_EXCLUDE)]
        s.offer_all = "상시"
    elif s.level == 2 and has_node("2-4"):               # 잠재력 '전략적 선택': 모든 사용 능력 중 하나
        s.offer = [k for k in ABILITIES if ABILITIES[k]["kind"] != "passive" and can_offer(k)
                   and not (is_classic() and k in CLASSIC_EXCLUDE)]
        s.offer_all = "사용"
    s.picks_left = 2 if ((s.level == 1 and has_node("2-3-2"))          # 잠재력 '욕심 전략 훈련': 2개 선택
                         or (s.level == 2 and has_node("2-4-1"))) else 1   # '욕심 전략적 선택': 2개 선택
    if s.level == 1 and has_node("2-3-1"):               # 잠재력 '상급 전략 훈련': 첫 라운드 보상은 무료 강화
        s.offer_boost, s.boost_paid, s.boost_blood = True, 0, 0
    if rcount("upstone") and random.random() < UPSTONE_P and any(boostable(k) for k in s.offer):
        s.offer_boost, s.boost_paid, s.boost_blood = True, 0, 0   # 강화 스톤: 무료 강화
        msgs.append("🔮 강화 스톤! 선택지가 무료로 강화됐어요")
        s.grudge_msg = " · ".join(msgs)
    # 레벨 10, 20, 30 ... 클리어: 능력을 고르기 전에 저주부터 하나 고름
    # 레벨 10, 20, 30 ... 클리어: 상점 (저주가 있으면 저주를 고른 다음, 능력 선택 전)
    s.shop_pending = s.phase == "clear" and s.level >= next_shop_level(s.level) and not is_classic()
    if s.shop_pending:
        s.next_shop = s.level + SHOP_GAP + WHEEL_DELAY * ccount("wheel")   # 다음 상점 (상점 사보타지면 늦게)
        s.gift_msg = None
        s.shop_free_visit = s.golden_free_visit = 0   # 상점마다 한 번인 무료 리롤을 다시 채움
        s.golden_visit_n = 0                           # 이번 상점에서 쓴 황금 리롤 수 (보장 황금 리롤용)
        if has_node("5-2") and not s.get("gift_done"):   # 잠재력 '상점의 인심': 첫 상점에서 일반 유물 하나
            s.gift_done = True
            cand = gift_relics()
            if has_node("5-2-1") and cand:
                s.gift_choose = cand                   # 인심 선택: 상점 화면에서 고름
                s.gift_left = 3 if has_node("5-2-1-1-1") else 2 if has_node("5-2-1-1") else 1   # 추가·마지막 인심
                s.gift_got = []
            elif cand:
                k = random.choice(cand)
                buy_relic(k)
                s.gift_msg = f"🎁 상점의 인심! {RELICS[k]['icon']} {RELICS[k]['name']}을(를) 받았어요"
        slam = []
        if ccount("entryfee"):                         # 저주 '입장료': 보유 골드의 20% (1개마다, 환영 골드 받기 전)
            m = lose_gold(ENTRYFEE_RATE * ccount("entryfee"), "🎟️ 입장료")
            if m:
                slam.append(m)
        welcome = 500 * has_node("5") + 3000 * has_node("5-1") + 5000 * has_node("5-1-1")
        welcome += 8000 * has_node("5-1-1-1") + 15000 * has_node("5-1-1-1-1")
        s.welcome_msg = None
        if welcome:                                    # 잠재력 '상점의 환영': 상점에 오면 골드
            s.gold += welcome
            s.welcome_msg = f"🛒 상점의 환영! +{welcome:,}골드"
        lost = lose_max_hp(SHOPSLAM_MAX * ccount("shopslam"))   # 상점 강타
        if lost:
            slam.append(f"🔨 상점 강타! 최대체력 -{lost}")
        s.slam_msg = " · ".join(slam) or None
        s.shop_offer = pick_relics(relic_offer_n())
        s.shop_bought = []                             # 이번 진열에서 이미 산 유물 (리롤하면 초기화)
        s.phase = "shop"
    if s.phase in ("clear", "shop") and is_curse_level(s.level) and not is_classic():
        s.curse_offer = make_curse_offer()
        s.creroll_visit = 0                            # 잠재력 '저주 리롤 제공': 저주 라운드마다 다시 채움
        s.curse_left = curses_per_round(s.level)       # 이번 라운드에 고를 저주 수 (80레벨부터 2개, 90레벨부터 3개)
        s.curse_msg = None
        if s.curse_offer:
            s.phase = "curse"


def curse_next():
    """저주 하나를 고르거나 건너뛴 뒤: 더 고를 게 남았으면 새 선택지, 아니면 상점 → 능력 선택"""
    s.curse_left = s.get("curse_left", 1) - 1
    if s.curse_left > 0:
        s.curse_offer = make_curse_offer()
        if s.curse_offer:
            return
    s.curse_left = 0
    s.curse_offer = []
    s.phase = "shop" if s.get("shop_pending") else "clear"   # 이어서 상점 → 능력 선택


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
    return sum(ABILITIES[h]["kind"] == kind for h in s.abilities) < use_kind_max(kind)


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
    RICH_KEY:   {"icon": "💰", "name": "벼락부자", "desc": "2 × (n^2 + 100n + 2500) 골드를 얻습니다\n(여기서 n은 이번에 클리어한 라운드)"},
    PURIFY_KEY: {"icon": "🕊️", "name": "정화", "desc": "내가 가진\n저주 하나를 제거합니다"},
}


def rich_gold(level):
    """벼락부자: 2 × (n^2 + 100n + 2500) 골드 (n = 이번에 클리어한 레벨, 탐욕이 있으면 증가)"""
    return with_greed(2 * (level ** 2 + 100 * level + 2500) * (1 + LOTTO_RATE * rcount("lotto")))   # 기본 2배, 로또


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
    contract = 1 + DEMON_4 * demon_count() if rcount("devilcontract") else 1   # 악마의 계약서
    return int(g * (100 + eff("greed")) / 100 * poor * contract + 0.5)


def reward_bonus(level):
    """잠재력 '골드 트리': 라운드 승리 골드의 (고정 증가량, % 증가량)"""
    flat = 100 * has_node("6") + 200 * has_node("6-1") + 400 * has_node("6-1-1")
    flat += 800 * has_node("6-1-1-1") + 1200 * has_node("6-1-1-1-1")
    if has_node("6-3"):                       # 기초 약탈 증가: 5라운드까지 (지속 노드마다 +5라운드)
        last = 5 + 5 * (has_node("6-3-2") + has_node("6-3-2-1") + has_node("6-3-2-1-1"))
        if level <= last:
            flat += 200 + 400 * has_node("6-3-1") + 600 * has_node("6-3-1-1") + 800 * has_node("6-3-1-1-1")
    pct = 10 * has_node("6-2") + 20 * has_node("6-2-1") + 30 * has_node("6-2-1-1") + 40 * has_node("6-2-1-1-1")
    return flat, pct


def gold_reward(level):
    """레벨 n을 클리어하면 받는 골드 (탐욕·빈곤 반영)
    (n^2 + 5n + 250 + 골드 트리 고정 증가) x 골드 트리 % x 황금 지갑 x 탐욕"""
    w = 1 + GOLDWALLET_RATE * rcount("goldwallet")    # 황금 지갑
    flat, pct = reward_bonus(level)
    w *= (100 + pct) / 100
    if s.get("endless"):
        return with_greed((level ** 2 + 5 * level + 250 + flat) * w)
    return with_greed(((level - 1) ** 2 + 150 + flat) * w)


def price_mult():
    """저주 '바가지': 1개마다 가격 +50%"""
    return 1 + PRICEY_UP * ccount("pricey")


def reroll_cost():
    if rcount("ficklemask") and not s.get("free_reroll_used"):   # 변덕쟁이 가면: 라운드마다 첫 리롤 무료
        return 0
    return reroll_price(REROLL_BASE, REROLL_UP, s.get("reroll_n", 0),          # 별빛 트리: 할인 최대 80%, 증가폭 감소 최대 50%
                        {"11-2": 0.1, "11-2-1": 0.2, "11-2-1-1": 0.2, "11-2-1-1-1": 0.3},
                        {"11-2-2": 0.1, "11-2-2-1": 0.2, "11-2-2-1-1": 0.2})


def boost_cost():
    return reroll_price(BOOST_BASE, BOOST_UP, s.get("boost_n", 0),             # 별빛 트리: 할인 최대 80%, 증가폭 감소 최대 50%
                        {"11-3": 0.1, "11-3-1": 0.2, "11-3-1-1": 0.2, "11-3-1-1-1": 0.3},
                        {"11-3-2": 0.1, "11-3-2-1": 0.2, "11-3-2-1-1": 0.2})


def curse_reroll_visit():
    """이번 저주 라운드에 남은 무료 저주 리롤 (잠재력 '저주 리롤 제공': 저주 라운드마다 다시 채워짐)"""
    return max(0, has_node("3-2-4") + has_node("3-2-4-1") + has_node("3-2-4-1-1") - s.get("creroll_visit", 0))


def curse_reroll_free():
    """남은 무료 저주 리롤: 저주 라운드마다 주는 것 + 한 판에 한 번씩인 '마녀의 인심'"""
    return curse_reroll_visit() + max(0, has_node("3-2-1") + has_node("3-2-1-1") + has_node("3-2-1-1-1")
                                      - s.get("creroll_free_used", 0))


def curse_skip_free():
    """잠재력 '마녀의 자비': 이번 판에서 남은 무료 저주 스킵 수"""
    return has_node("3-3-1") + has_node("3-3-1-1") + has_node("3-3-1-1-1") - s.get("cskip_free_used", 0)


def curse_reroll_cost():
    if curse_reroll_free() > 0:
        return 0
    return reroll_price(CREROLL_BASE, CREROLL_UP, s.get("creroll_n", 0),       # 할인 최대 80%, 증가폭 감소 최대 50%
                        {"3-2": 0.1, "3-2-2": 0.2, "3-2-2-1": 0.2, "3-2-2-1-1": 0.3},
                        {"3-2-3": 0.1, "3-2-3-1": 0.15, "3-2-3-1-1": 0.25})


def curse_skip_cost():
    if curse_skip_free() > 0:
        return 0
    return reroll_price(CSKIP_BASE, CSKIP_UP, s.get("cskip_n", 0),
                        {"3-3": 0.1, "3-3-2": 0.2, "3-3-2-1": 0.2, "3-3-2-1-1": 0.3},
                        {"3-3-3": 0.1, "3-3-3-1": 0.15, "3-3-3-1-1": 0.25})


def spend_gold(n):
    """골드 사용 (저주 '피의 돈': 쓸 때마다 최대체력 감소)"""
    s.gold -= n
    lost = lose_max_hp(BLOOD_MAX * ccount("blood"))
    msgs = [f"🩸 피의 돈! 최대체력 -{lost}"] if lost else []
    if ccount("tax"):                     # 저주 '세금': 쓰고 남은 골드의 5%를 더 잃음 (1개마다)
        m = lose_gold(TAX_RATE * ccount("tax"), "🧾 세금")
        if m:
            msgs.append(m)
    s.shop_msg = " · ".join(msgs) or None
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
        gain(k, star=False)
    return name


def gain(k, core=True, star=True):
    """능력 하나 얻기 (이미 있으면 강화). 얻은 이름을 돌려줌
    star=False: 효과 2배 카드의 두 번째 단계 (카드 한 장이라 별빛의 수호는 한 번만)
    파워 코어: 상시 능력은 한 단계 더 (강화된 선택지처럼)"""
    a = ABILITIES[k]
    if core and a["kind"] == "passive" and rcount("powercore"):
        name = gain(k, core=False)
        if not is_maxed(k):
            gain(k, core=False)
        return name
    if k in s.ab_lv:
        lv_up(k)                              # 사용 능력은 100레벨에서 멈춤
        name = a.get("up_name", a["name"])
        if star and "up" in a and has_node("11"):   # 잠재력 '별빛의 수호': [강화] 능력을 얻으면 최대체력 +1 (+1, +2, +2, +4)
            s.my_max += (1 + has_node("11-1") + 2 * has_node("11-1-1") + 2 * has_node("11-1-1-1")
                         + 4 * has_node("11-1-1-1-1"))
    else:
        s.abilities.append(k)
        s.ab_lv[k] = 1
        name = a["name"]
        if has_node("2"):                     # 잠재력 '책략가의 자질': 없던 능력을 얻으면 최대체력 +1 (+2, +2, +2, +3)
            hp = (1 + 2 * has_node("2-1") + 2 * has_node("2-1-1") + 2 * has_node("2-1-1-1")
                  + 3 * has_node("2-1-1-1-1"))
            s.my_max += hp
            s.strat_hp = s.get("strat_hp", 0) + hp   # 책략의 되풀이용: 이번 판에 책략가의 자질로 얻은 합계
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
move_run_nodes()


def sac_nerf():
    """긴급 조정(한 번만): 피의 희생 레벨이 100을 넘으면 70% 감소. 새로 시작한 판은 해당 없음"""
    if s.get("sac_nerfed"):
        return
    s.sac_nerfed = True
    lv = s.get("ab_lv", {}).get("sacrifice", 0)
    if lv > SAC_NERF_OVER:
        new = max(1, int(lv * (1 - SAC_NERF_RATE) + 0.5))
        s.ab_lv["sacrifice"] = new
        s.gain_msg = f"⚖️ 밸런스 조정: 🫀 피의 희생 Lv{lv} → Lv{new}"


SAC_NERF_OVER, SAC_NERF_RATE = 100, 0.7
sac_nerf()
cap_use_levels()                          # 사용 능력 최대 100레벨
if any(k not in RELICS for k in s.get("relics", {})):   # 없어진 유물 정리 (증폭의 거울 등)
    s.relics = {k: v for k, v in s.relics.items() if k in RELICS}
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
BOARD_HEADER = ["닉네임", "클리어 레벨", "무한모드", "날짜", "모드", "계정"]   # 계정: 로그인해서 자동 등록한 기록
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
            "lock": threading.Lock(), "board_lock": threading.Lock(),   # board_lock: 리더보드 시트는 한 번에 하나씩만 고침
            "live_wait": {}, "live_done": {}, "live_busy": False}


def _sheet(conf):
    """구글 시트 워크시트 (처음 한 번만 로그인·연결하고 그 뒤로는 재사용)"""
    box = _store()
    if box["ws"] is None:
        import gspread                    # 구글 시트를 쓸 때만 필요
        gc = gspread.service_account_from_dict(
            conf[0], scopes=["https://www.googleapis.com/auth/spreadsheets"])
        if hasattr(gc, "set_timeout"):
            gc.set_timeout(30)            # 구글 시트가 응답하지 않아도 저장이 영영 멈추지 않게
        book = gc.open_by_key(conf[1])
        box["book"] = book                # 저장 기록 워크시트(saves)도 같은 파일에 만듦
        ws = book.sheet1
        head = ws.row_values(1)
        if not head:                      # 빈 시트면 머리글 줄부터
            ws.append_row(BOARD_HEADER)
        else:                             # 예전 시트: 없는 칸('모드', '계정') 머리글 추가
            for h in BOARD_HEADER:
                if h not in head:
                    head.append(h)
                    ws.update_cell(1, len(head), h)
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
                        "모드": str(r.get("모드", "")), "계정": str(r.get("계정", ""))})
        except (KeyError, ValueError, TypeError):
            continue                      # 형식이 틀린 줄은 건너뜀
    return out


def _refresh(conf):
    box = _store()
    box["tried"] = time.time()
    try:
        rows = _fetch_rows(conf)
        with box["lock"]:
            for (uid, mode), (entry, t) in box["live_done"].items():   # 방금 갱신한 실시간 기록이 잠깐 되돌아가지 않게
                if (uid, mode) in box["live_wait"] or time.time() - t < BOARD_TTL:
                    rows = merge_record(rows, entry)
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


# ---------------------------------------------------------------- 저장 / 불러오기
# 저장 기록은 리더보드와 같은 구글 시트의 'saves' 탭(없으면 자동으로 만듦)에, 시트가 없으면 saves.json 파일에 보관
SAVE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "saves.json")
SAVE_SHEET = "saves"
SAVE_HEADER = ["저장 코드", "데이터", "날짜"]
# 저장하지 않는 값: 버튼 등 화면 요소의 상태, 진행 중인 애니메이션, 화면 전환용 값
SAVE_SKIP_PREFIX = ("qd_", "bigbtn_", "abcard_", "ballbtn_", "ballcard_", "buy_", "cu_", "pick", "pu_",
                    "use_", "side_", "FormSubmitter", "sv_", "pt_", "inq_", "adm_", "ench_",
                    "mail_", "play_", "day_", "$$")
SAVE_SKIP = {"queue", "fx_icons", "screen", "save_code", "user", "acct_mode", "acct_msg", "acct_info",
             "pot", "pot_user", "pot_msg", "fast", "eco", "mobile", "modes_hidden", "cookie_op", "cookie_n", "cookie_token",
             "acct_info_key", "confirm_quit", "my_delta", "opp_delta",
             "head_msg", "death", "go_title", "quit", "quit_yes", "quit_no", "rec_cancel"}


def _enc(v):
    """세트·튜플을 JSON으로 저장할 수 있게"""
    if isinstance(v, set):
        return {"__set__": [_enc(x) for x in v]}
    if isinstance(v, tuple):
        return [_enc(x) for x in v]
    if isinstance(v, list):
        return [_enc(x) for x in v]
    if isinstance(v, dict):
        return {k: _enc(x) for k, x in v.items()}
    return v


def _dec(v):
    if isinstance(v, dict):
        if set(v) == {"__set__"}:
            return {_dec(x) for x in v["__set__"]}
        return {k: _dec(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_dec(x) for x in v]
    return v


def snapshot():
    """지금 게임 상태를 문자열로 (압축 + base64)"""
    data = {}
    for k in list(s.keys()):
        if k in SAVE_SKIP or k.startswith(SAVE_SKIP_PREFIX) or (k.startswith("ab_") and k != "ab_lv"):
            continue                          # ab_xxx 는 능력 선택 버튼 (ab_lv 는 능력 레벨이라 저장)
        try:
            v = _enc(s[k])
            json.dumps(v)
        except Exception:                     # JSON으로 못 바꾸는 값(화면 요소 등)은 건너뜀
            continue
        data[k] = v
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(zlib.compress(raw, 9)).decode("ascii")


def restore(blob):
    """저장된 문자열로 게임 상태를 되돌림"""
    data = json.loads(zlib.decompress(base64.b64decode(blob)).decode("utf-8"))
    s.pot_v = 3                           # 예전 기록에는 노드 판 번호가 없음
    s.sac_nerfed = False                  # 예전 기록은 피의 희생 긴급 조정을 확인
    for k, v in data.items():
        s[k] = _dec(v)
    move_run_nodes()
    sac_nerf()
    cap_use_levels()
    s.queue, s.my_delta, s.opp_delta, s.head_msg, s.confirm_quit = [], 0, 0, None, False
    s.endless = True                      # 예전 기록도 항상 무한모드
    s.relics = {k: v for k, v in s.get("relics", {}).items() if k in RELICS}   # 없어진 유물은 빼고
    cd = list(s.get("cd", []))[:len(s.get("abilities", []))]
    s.cd = cd + [0] * (len(s.get("abilities", [])) - len(cd))   # 능력 수와 쿨타임 칸 수 맞추기
    s.screen = "game"                     # phase 'start_pending'(능력 선택 직후 자동 저장)은 게임 화면에서 다음 레벨 시작


def _tab(conf, name, header):
    """구글 시트의 탭 하나 (없으면 만들기)"""
    box = _store()
    key = f"tab_{name}"
    if box.get(key) is None:
        _sheet(conf)
        book = box["book"]
        try:
            ws = book.worksheet(name)
        except Exception:
            ws = book.add_worksheet(title=name, rows=200, cols=len(header))
            ws.append_row(header)
        box[key] = ws
    return box[key]


def _tab_wide(conf, name, header):
    """_tab과 같지만, 예전에 만든 탭에 없는 칸이 있으면 오른쪽에 추가 (처음 한 번만)"""
    ws, box = _tab(conf, name, header), _store()
    if box.get(f"wide_{name}") is not ws:
        if ws.col_count < len(header):
            ws.resize(cols=len(header))
        for i in range(len(ws.row_values(1)), len(header)):
            ws.update_cell(1, i + 1, header[i])
        box[f"wide_{name}"] = ws
    return ws


def _save_ws(conf):
    """구글 시트의 저장 탭"""
    return _tab(conf, SAVE_SHEET, SAVE_HEADER)


def _file_saves():
    try:
        with open(SAVE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_exists(code):
    conf = _sheet_conf()
    if conf is not None:
        return code in _save_ws(conf).col_values(1)[1:]
    return code in _file_saves()


def save_put(code, blob):
    """코드로 저장 (이미 있으면 덮어씀)"""
    s.acct_info_key = None                    # 내 저장 기록 정보 다시 읽기
    conf = _sheet_conf()
    now = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    if conf is not None:
        ws = _save_ws(conf)
        codes = ws.col_values(1)
        rows = [i + 1 for i, c in enumerate(codes) if i and c == code]
        if rows:                              # 이미 있으면 그 줄을 덮어씀 (지우고 새로 쓰는 것보다 시트 요청이 적음)
            for r in reversed(rows[1:]):      # 혹시 여러 줄이면 나머지는 지움 (가장 최근 기록만 유지)
                ws.delete_rows(r)
            ws.update(range_name=f"A{rows[0]}:C{rows[0]}", values=[[code, blob, now]], value_input_option="RAW")
        else:
            ws.append_row([code, blob, now], value_input_option="RAW")
        return
    data = _file_saves()
    data[code] = {"data": blob, "date": now}
    with open(SAVE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def save_get(code):
    """코드의 저장 기록을 꺼냄 (지우지 않음). 없으면 None"""
    conf = _sheet_conf()
    if conf is not None:
        ws = _save_ws(conf)
        codes = ws.col_values(1)
        if code not in codes[1:]:
            return None
        return ws.cell(codes.index(code) + 1, 2).value
    rec = _file_saves().get(code)
    return rec["data"] if rec else None


def save_delete(code):
    """코드의 저장 기록을 지움 (없으면 그냥 넘어감)"""
    s.acct_info_key = None
    conf = _sheet_conf()
    if conf is not None:
        ws = _save_ws(conf)
        codes = ws.col_values(1)
        for r in reversed([i + 1 for i, c in enumerate(codes) if i and c == code]):
            ws.delete_rows(r)
        return
    data = _file_saves()
    if data.pop(code, None) is not None:
        with open(SAVE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)


def save_peek(code):
    """저장 기록을 지우지 않고 (레벨, 모드, 날짜)만 확인. 없으면 None"""
    conf = _sheet_conf()
    if conf is not None:
        ws = _save_ws(conf)
        codes = ws.col_values(1)
        if code not in codes[1:]:
            return None
        row = ws.row_values(codes.index(code) + 1)
        blob, date = row[1], (row[2] if len(row) > 2 else "")
    else:
        rec = _file_saves().get(code)
        if rec is None:
            return None
        blob, date = rec["data"], rec.get("date", "")
    data = json.loads(zlib.decompress(base64.b64decode(blob)).decode("utf-8"))
    lv = data.get("level", 1) + (1 if data.get("phase") == "start_pending" else 0)
    return lv, ("클래식" if data.get("classic") else "듀얼"), date


# ---------------------------------------------------------------- 로그인 (회원가입 / 로그인 / 로그아웃)
# 계정은 구글 시트의 'users' 탭(없으면 users.json)에: 아이디, 소금값, 비밀번호 해시(PBKDF2), 가입일
# 비밀번호 자체는 어디에도 저장하지 않음. 계정 저장 기록은 saves 탭에 '@아이디' 코드로 보관
USER_SHEET = "users"
USER_HEADER = ["아이디", "salt", "hash", "가입일", "마지막 로그인", "플레이 시간(초)", "마지막 플레이", "최근 클리어"]
USER_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "users.json")
ID_MIN, ID_MAX, PW_MIN = 2, 12, 4
PW_ROUNDS = 120_000


def _pw_hash(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt), PW_ROUNDS).hex()


def _pw_mark(h):
    """새 웹 서버에 저장하는 비밀번호 확인값 (해시를 한 번 더 해시). 새 웹에서 가입한 회원은 시트에도 'sha:확인값'으로 적힘"""
    return h[4:] if h.startswith("sha:") else hashlib.sha256(h.encode("utf-8")).hexdigest()


# ---- 새 웹과 계정·PP 함께 쓰기
# Secrets에 [web] url, key가 있을 때만 켜짐. 켜지면 PP와 잠재력은 새 웹 서버의 기록이 진짜이고, 시트에는 복사본만 남김
WEB_TIMEOUT = 8


def _web_conf():
    """(주소, 열쇠). 설정이 없으면 None → 지금까지처럼 시트만 씀"""
    try:
        web = st.secrets["web"]
        return str(web["url"]).rstrip("/"), str(web["key"])
    except Exception:
        return None


def web_call(path, body):
    """새 웹 서버에 부탁하기. 응답이 없으면 한 번 더 (같은 op는 서버가 한 번만 처리하므로 PP가 두 번 더해지지 않음)"""
    url, key = _web_conf()
    req = urllib.request.Request(f"{url}/api/sync/{path}", json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                 {"Content-Type": "application/json", "X-Sync-Key": key, "User-Agent": "snowball-site/1"})
    for again in (False, True):
        try:
            with urllib.request.urlopen(req, timeout=WEB_TIMEOUT) as res:
                return json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code >= 500 and not again:
                continue
            try:
                msg = json.loads(e.read().decode("utf-8"))["error"]
            except Exception:
                msg = f"새 웹 서버 오류 {e.code}"
            raise RuntimeError(msg) from None
        except (OSError, ValueError):
            if again:
                raise RuntimeError("새 웹 서버에 연결하지 못했어요. 잠시 뒤에 다시 해 주세요.") from None


def _user_add(uid, salt, h, now):
    """회원 한 명을 시트(또는 파일)에 추가"""
    conf = _sheet_conf()
    if conf is not None:
        _tab_wide(conf, USER_SHEET, USER_HEADER).append_row([uid, salt, h, now, now], value_input_option="RAW")
        return
    try:
        with open(USER_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        data = {}
    data[uid] = {"salt": salt, "hash": h, "date": now, "last": now}
    with open(USER_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def _user_row(uid):
    """(salt, hash) 또는 None. 새 웹에서 가입한 회원이면 시트에도 추가함"""
    row = _user_sheet_row(uid)
    if row is None and uid and _web_conf():
        u = web_call("user", {"id": uid})["user"]
        if u:
            row = u["salt"], "sha:" + u["mark"]
            _user_add(uid, *row, u["joined"])
    return row


def _user_sheet_row(uid):
    conf = _sheet_conf()
    if conf is not None:
        ws = _tab(conf, USER_SHEET, USER_HEADER)
        ids = ws.col_values(1)
        if uid not in ids[1:]:
            return None
        row = ws.row_values(ids.index(uid) + 1)
        return row[1], row[2]
    try:
        with open(USER_FILE, encoding="utf-8") as f:
            u = json.load(f).get(uid)
    except Exception:
        u = None
    return (u["salt"], u["hash"]) if u else None


def sign_up(uid, pw, pw2):
    """회원가입 → (성공 여부, 안내)"""
    uid = (uid or "").strip()
    if not (ID_MIN <= len(uid) <= ID_MAX) or uid.startswith("@"):
        return False, f"아이디는 {ID_MIN}~{ID_MAX}글자로 입력해 주세요. (@로 시작할 수 없어요)"
    if len(pw or "") < PW_MIN:
        return False, f"비밀번호는 {PW_MIN}글자 이상으로 입력해 주세요."
    if pw != pw2:
        return False, "비밀번호 확인이 일치하지 않아요."
    try:
        if _user_row(uid) is not None:
            return False, "이미 있는 아이디예요. 다른 아이디를 입력해 주세요."
        salt = os.urandom(16).hex()
        h = _pw_hash(pw, salt)
        now = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
        if _web_conf():                       # 새 웹에 먼저 (같은 아이디가 양쪽에 따로 생기지 않게)
            web_call("join", {"id": uid, "salt": salt, "mark": _pw_mark(h), "joined": now})
        _user_add(uid, salt, h, now)
    except Exception as e:
        return False, f"가입하지 못했어요: {e}"
    s.user = uid
    return True, f"🎉 가입을 환영해요, {uid}님! 이제 게임이 자동으로 저장돼요."


def touch_login(uid):
    """마지막 로그인 날짜 기록 (유저 관리용). 실패해도 로그인에는 영향 없음"""
    now = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    try:
        conf = _sheet_conf()
        if conf is not None:
            ws = _tab_wide(conf, USER_SHEET, USER_HEADER)
            ids = ws.col_values(1)
            if uid in ids[1:]:
                ws.update(range_name=f"E{ids.index(uid) + 1}", values=[[now]], value_input_option="RAW")
            return
        with open(USER_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if uid in data:
            data[uid]["last"] = now
            with open(USER_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
    except Exception:
        pass


def log_in(uid, pw):
    uid = (uid or "").strip()
    try:
        row = _user_row(uid)
    except Exception as e:
        return False, f"로그인하지 못했어요: {e}"
    if row is None or not hmac.compare_digest(_pw_mark(_pw_hash(pw or "", row[0])), _pw_mark(row[1])):
        return False, "아이디 또는 비밀번호가 맞지 않아요."
    s.user = uid
    touch_login(uid)
    return True, f"👋 {uid}님, 어서 오세요!"


# ---- 플레이 시간 (로그인한 회원이 처음 화면·메뉴·게임 등 어느 화면이든 있던 시간)
# 서버에 모아 뒀다가 PLAY_FLUSH초마다 모든 회원의 몫을 한 번에 시트에 더함 (시트를 자주 쓰지 않게, 게임이 느려지지 않게 뒤에서)
PLAY_GAP = 120                  # 아무것도 안 누른 시간은 한 번에 최대 2분까지만 플레이로 셈 (자리를 비운 시간 제외)
PLAY_STUCK = 180                # 저장이 이만큼(초) 끝나지 않으면 멈춘 것으로 보고 다시 시작
PLAY_FLUSH = 60                 # 플레이 시간과 마지막 플레이를 저장하는 간격(초): 모든 회원 몫을 1분에 한 번만


def play_num(v):
    try:
        return int(float(str(v).replace(",", "")))
    except ValueError:
        return 0


def play_tick():
    """화면이 바뀔 때마다 불러서, 지난번부터 흐른 시간을 플레이 시간에 더함"""
    now, last = time.time(), s.get("play_last")
    on = bool(s.get("user"))                  # 처음 화면, 도감, 게임 등 모든 화면
    s.play_last = now if on else None
    box = _store()
    with box["lock"]:
        wait = box.setdefault("play_wait", {})
        if on:                                # 마지막 플레이: 서버에만 적어 두고 1분마다 함께 저장
            stamp = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
            if box.setdefault("play_seen", {}).get(s.user) != stamp:
                box["play_seen"][s.user] = stamp
                box.setdefault("play_new", set()).add(s.user)   # 잠깐 들어왔다 나가도 시각은 저장
        if last and s.get("user"):
            wait[s.user] = wait.get(s.user, 0) + min(max(now - last, 0), PLAY_GAP)
        # 저장 담당이 없거나, 시트 응답을 기다리다 멈춰 버렸으면 새로 시작
        go = play_pending(box) and (not box.get("play_busy") or now - box.get("play_beat", now) > PLAY_STUCK)
        if go:
            box["play_busy"], box["play_beat"] = True, now
            box["play_id"] = me = box.get("play_id", 0) + 1
    if go:
        threading.Thread(target=play_worker, args=(_sheet_conf(), me), daemon=True).start()


def play_pending(box):
    """아직 시트에 저장하지 않은 플레이 시간이나 퀘스트 진행도가 있는지 (box["lock"] 안에서 부름)"""
    return bool(any(v >= 1 for v in box.get("play_wait", {}).values()) or box.get("play_new") or box.get("day_wait"))


def play_worker(conf, me):
    """저장 담당: 1분마다 저장하고, 남은 것이 없으면 끝. 모두 게임을 나간 뒤에도 마지막 몫까지 저장함. st 함수를 쓰지 않음"""
    box = _store()
    while True:
        time.sleep(max(0, min(PLAY_FLUSH, box.get("play_t", 0) + PLAY_FLUSH - time.time())))
        with box["lock"]:
            if box.get("play_id") != me:      # 멈춰 있는 동안 새 담당이 생김
                return
            if not play_pending(box):
                box["play_busy"] = False
                return
            box["play_beat"] = time.time()
            day = bool(box.get("day_wait")) and not box.get("day_busy")
            if day:
                box["day_busy"] = True
        play_flush(conf)
        if day:                               # 일일퀘스트 진행도도 나간 뒤에 남지 않게
            day_flush(conf)


def play_clear(level):
    """가장 최근에 클리어한 라운드 (유저 관리용). 서버에만 적어 두고 1분마다 함께 저장"""
    if s.get("user"):
        box = _store()
        with box["lock"]:
            box.setdefault("play_clear", {})[s.user] = level


def play_flush(conf):
    """모아 둔 플레이 시간을 시트(또는 파일)에 더함. st 함수를 쓰지 않음. 실패하면 다음에 다시"""
    box = _store()
    with box["lock"]:
        take = {u: int(v) for u, v in box.setdefault("play_wait", {}).items() if v >= 1}
        for u, v in take.items():             # 1초 미만은 남겨 둠
            box["play_wait"][u] -= v
        for u in box.get("play_new", ()):
            take.setdefault(u, 0)
        box["play_new"] = set()
        seen, clear = dict(box.get("play_seen", {})), dict(box.get("play_clear", {}))
    try:
        if conf is not None:
            ws = _tab_wide(conf, USER_SHEET, USER_HEADER)
            rows = [(list(r) + [""] * 8)[:8] for r in ws.get_all_values()]
            ids = [r[0] for r in rows]
            cells = []
            for u, v in take.items():
                if u in ids[1:]:
                    i = ids.index(u)
                    cells.append({"range": f"F{i + 1}:H{i + 1}",
                                  "values": [[play_num(rows[i][5]) + v, seen.get(u, rows[i][6]), clear.get(u, rows[i][7])]]})
            if cells:
                ws.batch_update(cells, value_input_option="RAW")
        else:
            with open(USER_FILE, encoding="utf-8") as f:
                data = json.load(f)
            for u, v in take.items():
                if u in data:
                    data[u]["play"] = data[u].get("play", 0) + v
                    data[u]["seen"] = seen.get(u, data[u].get("seen", ""))
                    data[u]["clear"] = clear.get(u, data[u].get("clear", ""))
            with open(USER_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        box["play_err"] = None
    except Exception as e:
        box["play_err"] = f"{type(e).__name__}: {e}"[:300]   # 유저 관리 화면에 보여줌
        with box["lock"]:
            for u, v in take.items():
                box["play_wait"][u] = box["play_wait"].get(u, 0) + v
            box.setdefault("play_new", set()).update(take)
    finally:
        box["play_t"] = time.time()


# ---- 자동 로그인 (쿠키)
# 쿠키에는 무작위 토큰만 넣고, 시트의 'logins' 탭에는 그 토큰의 해시만 저장 (아이디·비밀번호는 쿠키에 없음)
# Streamlit Cloud는 서버로 가는 쿠키를 걸러내서, 브라우저 안의 작은 컴포넌트가 쿠키를 읽어 알려줌
LOGIN_SHEET = "logins"
LOGIN_HEADER = ["토큰해시", "아이디", "만료", "확인"]
LOGIN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logins.json")
LOGIN_DAYS = 30
COOKIE_HTML = """<!DOCTYPE html><html><body><script>
const NAME = "snowfight_login";
function send(type, data) {
  window.parent.postMessage(Object.assign({isStreamlitMessage: true, type: type}, data), "*");
}
function put(v, age) {
  document.cookie = NAME + "=" + v + "; path=/; max-age=" + age + "; SameSite=Strict"
    + (location.protocol === "https:" ? "; Secure" : "");
}
let last = null;
window.addEventListener("message", function (e) {
  if (e.source !== window.parent || !e.data || e.data.type !== "streamlit:render") return;
  const a = e.data.args;
  if (a.n === last) return;
  last = a.n;
  let token = "";
  try {
    if (a.op === "set") put(a.token, a.days * 86400);
    if (a.op === "clear") put("", 0);
    const m = document.cookie.match(new RegExp("(?:^|; )" + NAME + "=([^;]*)"));
    token = m ? m[1] : "";
  } catch (err) {}
  send("streamlit:setComponentValue", {value: {n: a.n, token: token}, dataType: "json"});
});
send("streamlit:componentReady", {apiVersion: 1});
send("streamlit:setFrameHeight", {height: 0});
</script></body></html>"""


def _token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _login_mark(uid):
    """비밀번호가 바뀌거나 계정이 지워지면 자동 로그인도 풀리게 하는 확인값"""
    row = _user_row(uid)
    return hashlib.sha256(row[1].encode("utf-8")).hexdigest()[:16] if row else None


def _login_rows(conf):
    if conf is not None:
        return _tab(conf, LOGIN_SHEET, LOGIN_HEADER).get_all_values()[1:]
    try:
        with open(LOGIN_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def _login_write(conf, i, row, rows):
    """i번째 줄을 row로 바꿈 (i가 None이면 새 줄 추가)"""
    if conf is not None:
        ws = _tab(conf, LOGIN_SHEET, LOGIN_HEADER)
        if i is None:
            ws.append_row(row, value_input_option="RAW")
        else:
            ws.update(range_name=f"A{i + 2}:D{i + 2}", values=[row], value_input_option="RAW")
        return
    if i is None:
        rows.append(row)
    else:
        rows[i] = row
    with open(LOGIN_FILE, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False)


def _today():
    return datetime.now(KST).strftime("%Y-%m-%d")


def cookie_do(op, token=""):
    """브라우저 쿠키에 할 일 예약: get(읽기) / set(저장) / clear(지우기)"""
    s.cookie_n = s.get("cookie_n", 0) + 1
    s.cookie_op = (op, token, f"{op}-{s.cookie_n}")


def remember_login():
    """이 기기에서 자동 로그인 켜기"""
    token = secrets.token_urlsafe(32)
    until = (datetime.now(KST) + timedelta(days=LOGIN_DAYS)).strftime("%Y-%m-%d")
    conf = _sheet_conf()
    rows = _login_rows(conf)
    free = next((i for i, r in enumerate(rows) if len(r) < 4 or r[2] < _today()), None)   # 만료된 줄 재사용
    _login_write(conf, free, [_token_hash(token), s.user, until, _login_mark(s.user)], rows)
    s.cookie_token = token
    cookie_do("set", token)


def login_by_token(token):
    """쿠키의 토큰으로 로그인. 맞으면 True, 틀리거나 만료면 False"""
    h = _token_hash(token)
    for r in _login_rows(_sheet_conf()):
        if len(r) >= 4 and hmac.compare_digest(r[0], h):
            if r[2] < _today() or r[3] != _login_mark(r[1]):
                return False
            s.user, s.cookie_token = r[1], token
            touch_login(r[1])
            return True
    return False


def forget_login():
    """로그아웃: 이 기기의 토큰을 못 쓰게 만들고 쿠키도 지움"""
    token, s.cookie_token = s.get("cookie_token"), None
    cookie_do("clear")
    if token:
        try:
            conf = _sheet_conf()
            rows = _login_rows(conf)
            for i, r in enumerate(rows):
                if r and r[0] == _token_hash(token):
                    _login_write(conf, i, ["-", "-", "0000-00-00", "-"], rows)
        except Exception:
            pass                              # 시트 오류여도 쿠키는 지워짐


def renew_login():
    """눈덩이 관리: 열 때마다 이 기기의 자동 로그인 기간을 다시 늘림 (자주 쓰면 비밀번호를 다시 묻지 않음)"""
    token = s.get("cookie_token")
    if not token:
        return
    cookie_do("set", token)                   # 쿠키 기간은 매번 (아이폰은 쿠키가 1주일만 유지됨)
    try:
        conf = _sheet_conf()
        rows = _login_rows(conf)
        until = (datetime.now(KST) + timedelta(days=LOGIN_DAYS)).strftime("%Y-%m-%d")
        for i, row in enumerate(rows):
            if len(row) >= 4 and row[0] == _token_hash(token):
                if row[2] < until:
                    _login_write(conf, i, [row[0], row[1], until, row[3]], rows)
                break
    except Exception:
        pass                                  # 시트 오류: 원래 기간은 그대로라 다음에 다시


def _cookie_box():
    """쿠키 컴포넌트 (서버가 켜진 뒤 처음 한 번만 등록)
    pages 안의 파일에서는 바로 등록할 수 없어서, 임시 폴더에 작은 모듈을 만들어 거기서 등록"""
    name = "snowfight_cookie_v1"
    mod = sys.modules.get(name)
    if mod is None or not hasattr(mod, "box"):
        path = tempfile.mkdtemp(prefix="snowfight_")
        with open(os.path.join(path, "index.html"), "w", encoding="utf-8") as f:
            f.write(COOKIE_HTML)
        file = os.path.join(path, name + ".py")
        with open(file, "w", encoding="utf-8") as f:
            f.write("import streamlit.components.v1 as components\n"
                    f"box = components.declare_component('cookie', path={path!r})\n")
        spec = importlib.util.spec_from_file_location(name, file)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return mod.box


def auto_login():
    """접속하면 쿠키를 한 번 읽어 자동 로그인. 예약된 쿠키 저장·삭제도 여기서 처리"""
    if "cookie_op" not in s:
        cookie_do("get")
    if not s.cookie_op:
        return
    op, token, n = s.cookie_op
    try:
        with st.container(key="cookiebox"):
            st.markdown("<style>.st-key-cookiebox { position: absolute; height: 0; overflow: hidden; }</style>",
                        unsafe_allow_html=True)
            got = _cookie_box()(op=op, token=token, days=LOGIN_DAYS, n=n, key="sv_cookiebox", default=None)
    except Exception:
        s.cookie_op = None                    # 컴포넌트를 못 쓰면 자동 로그인 없이 진행
        return
    if not got or got.get("n") != n:          # 아직 브라우저의 답을 기다리는 중
        return
    s.cookie_op = None
    if op == "get" and got.get("token") and not s.get("user"):
        try:
            if login_by_token(got["token"]):
                s.acct_msg = f"👋 {s.user}님, 자동으로 로그인했어요!"
            else:
                cookie_do("clear")            # 만료됐거나 잘못된 쿠키
        except Exception:
            return                            # 시트 오류: 쿠키는 남겨 두고 다음 접속 때 다시
        st.rerun()


def acct_code():
    """로그인한 사람의 저장 기록 코드"""
    return f"@{s.user}" if s.get("user") else None


def account_sidebar():
    """처음 화면: 로그인 / 회원가입 / 로그아웃"""
    if s.get("user"):
        st.markdown(f"#### 👤 {html_escape(s.user)} 님 로그인 중")
        st.caption("능력을 고를 때마다 내 계정에 자동 저장돼요 (가장 최근 기록 하나만 남아요)")
        account_save_box(in_game=False)
        if st.button("로그아웃", key="sv_logout", use_container_width=True):
            forget_login()
            s.user = None
            s.acct_msg = "로그아웃했어요."
            st.rerun()
    if s.get("acct_msg"):
        st.info(s.acct_msg)
    if s.get("save_msg") and s.get("screen", "title") == "title":
        st.info(s.save_msg)


# ---------------------------------------------------------------- 잠재력 강화 (로그인한 회원 전용, 영구 강화)
# 노드 번호: "1", "1-1", "1-1-2" ... 마지막 수는 그 단계의 몇 번째인지, 앞의 수들은 먼저 해금해야 하는 노드
POT_SHEET = "potential"
POT_HEADER = ["아이디", "데이터", "날짜"]
POT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "potential.json")
POT_NODES = {
    "1":     ("💪", "기초 훈련", "최대체력이 10 증가합니다", 100),
    "1-1":   ("💪", "추가 기초 훈련", "최대체력이 10 증가합니다", 400),
    "1-1-1": ("💪", "더 기초 훈련", "최대체력이 20 증가합니다", 3000),
    "1-1-1-1": ("🔥", "극기 훈련", "적 처치시 최대체력이 1 증가합니다", 50000),
    "1-1-1-1-1": ("🔥", "더 극한 훈련", "적 처치시 최대체력이 1 더 증가합니다", 230000),
    "1-1-1-1-1-1": ("🔥", "최종 극기 훈련", "적 처치시 최대체력이 2 더 증가합니다", 2400000),
    "1-1-2": ("🪨", "상비 자갈돌", "게임 시작시 자갈돌 첨가를 하나 얻습니다", 500),
    "1-1-2-1": ("🪨", "추가 상비 자갈돌", "게임 시작시 자갈돌 첨가를 하나 더 얻습니다", 7000),
    "1-1-2-1-1": ("🪨", "더 추가 상비 자갈돌", "게임 시작시 자갈돌 첨가를 하나 더 얻습니다", 80000),
    "1-1-2-1-1-1": ("🪨", "최종 상비 자갈돌", "게임 시작시 자갈돌 첨가를 두 개 더 얻습니다", 500000),
    "1-1-2-2": ("⏳", "상비 모래", "게임 시작시 모래를 하나 얻습니다", 140000),
    "1-1-2-2-1": ("⏳", "추가 상비 모래", "게임 시작시 모래를 하나 더 얻습니다", 900000),
    "1-1-2-2-1-1": ("⏳", "최종 상비 모래", "게임 시작시 모래를 하나 더 얻습니다", 7000000),
    "1-1-3-2": ("🧣", "상비 망토", "게임 시작시 민첩 망토를 하나 얻습니다", 180000),
    "1-1-3-2-1": ("🧣", "추가 상비 망토", "게임 시작시 민첩 망토를 하나 더 얻습니다", 800000),
    "1-1-3-2-1-1": ("🧣", "최종 상비 망토", "게임 시작시 민첩 망토를 하나 더 얻습니다", 2800000),
    "1-1-3": ("🤸", "기초 민첩 훈련", "게임 시작시 민첩 훈련을 하나 얻습니다", 1500),
    "1-1-3-1": ("🤸", "추가 기초 민첩 훈련", "게임 시작시 민첩 훈련을 하나 더 얻습니다", 20000),
    "1-1-3-1-1": ("🤸", "더 추가 기초 민첩 훈련", "게임 시작시 민첩 훈련을 하나 더 얻습니다", 270000),
    "1-1-3-1-1-1": ("🤸", "최종 추가 기초 민첩 훈련", "게임 시작시 민첩 훈련을 두 개 더 얻습니다", 2465000),
    "1-1-4": ("🎯", "기초 정밀 훈련", "게임 시작시 정밀 훈련을 하나 얻습니다", 6000),
    "1-1-4-1": ("🎯", "추가 기초 정밀 훈련", "게임 시작시 정밀 훈련을 하나 더 얻습니다", 40000),
    "1-1-4-1-1": ("🎯", "더 추가 기초 정밀 훈련", "게임 시작시 정밀 훈련을 하나 더 얻습니다", 180000),
    "1-1-4-1-1-1": ("🎯", "최종 추가 기초 정밀 훈련", "게임 시작시 정밀 훈련을 두 개 더 얻습니다", 2328500),
    "1-1-5": ("🤑", "기초 탐욕", "게임 시작시 탐욕을 하나 얻습니다", 8000),
    "1-1-5-1": ("🤑", "추가 기초 탐욕", "게임 시작시 탐욕을 하나 더 얻습니다", 60000),
    "1-1-5-1-1": ("🤑", "더 추가 기초 탐욕", "게임 시작시 탐욕을 하나 더 얻습니다", 230000),
    "1-1-5-1-1-1": ("🤑", "최종 추가 기초 탐욕", "게임 시작시 탐욕을 두 개 더 얻습니다", 5728100),
    "1-1-4-2": ("🎯", "상비 과녁", "게임 시작시 과녁을 하나 얻습니다", 160000),
    "1-1-4-2-1": ("🎯", "추가 상비 과녁", "게임 시작시 과녁을 하나 더 얻습니다", 960000),
    "1-1-4-2-1-1": ("🎯", "최종 상비 과녁", "게임 시작시 과녁을 하나 더 얻습니다", 3200000),
    "1-1-5-2": ("🪙", "상비 금화", "금화를 하나 얻고 시작합니다", 170000),
    "1-1-5-2-1": ("🪙", "추가 금화", "금화를 하나 더 얻고 시작합니다", 850000),
    "1-1-5-2-1-1": ("🪙", "최종 금화", "금화를 하나 더 얻고 시작합니다", 4500000),
    "1-1-6-2": ("🌱", "상비 새싹", "게임 시작시 자연의 새싹을 하나 얻습니다", 80000),
    "1-1-6-2-1": ("🌱", "추가 상비 새싹", "게임 시작시 자연의 새싹을 하나 더 얻습니다", 950000),
    "1-1-6-2-1-1": ("🌱", "최종 상비 새싹", "게임 시작시 자연의 새싹을 하나 더 얻습니다", 2100000),
    "1-1-6": ("🌿", "기초 재생 훈련", "게임 시작시 재생력을 하나 얻습니다", 4000),
    "1-1-6-1": ("🌿", "추가 기초 재생 훈련", "게임 시작시 재생력을 하나 더 얻습니다", 20000),
    "1-1-6-1-1": ("🌿", "더 추가 기초 재생 훈련", "게임 시작시 재생력을 하나 더 얻습니다", 160000),
    "1-1-6-1-1-1": ("🌿", "최종 기초 재생 훈련", "게임 시작시 재생력을 두 개 더 얻습니다", 1859200),
    "1-2":   ("💰", "기초 자본", "게임 시작시 100골드를 얻습니다", 1000),
    "1-2-1": ("💰", "상급 자본", "게임 시작시 1000골드를 추가로 얻습니다", 5000),
    "1-2-1-1": ("💰", "최상급 자본", "게임 시작시 3000골드를 추가로 얻습니다", 50000),
    "1-2-1-1-1": ("💰", "절대적 자본", "게임 시작시 10000골드를 추가로 얻습니다", 380000),
    "1-2-1-1-1-1": ("💰", "최종 절대적 자본", "게임 시작시 50000골드를 추가로 얻습니다", 3340000),
    "2":     ("🎓", "책략가의 자질", "새로운 능력을 얻을시 최대체력이 1 증가합니다", 400),
    "2-1":   ("🎓", "고급 책략가의 자질", "책략가의 자질로 얻는 최대체력이 2 증가합니다", 9000),
    "2-1-1": ("🎓", "최상급 책략가의 자질", "책략가의 자질로 얻는 최대체력이 2 증가합니다", 160000),
    "2-1-1-1": ("🎓", "절대적 책략가의 자질", "책략가의 자질로 얻는 최대체력이 2 증가합니다", 1262500),
    "2-1-1-1-1": ("🎓", "최종 책략가의 자질", "책략가의 자질로 얻는 최대체력이 3 증가합니다", 24572400),
    "2-1-2": ("🔁", "책략의 되풀이", "20라운드 클리어시마다 책략가의 자질로 얻은 최대체력만큼 한번 더 최대체력을 얻습니다", 124300),
    "2-1-2-1": ("🔁", "신속 책략의 되풀이", "책략의 되풀이의 쿨타임이 20라운드에서 10라운드로 감소합니다", 3785000),
    "2-1-2-1-1": ("🔁", "최단 책략의 되풀이", "책략의 되풀이의 쿨타임이 10라운드에서 5라운드로 감소합니다", 47582700),
    "2-2":   ("🏹", "관통자의 자질", "얻은 능력의 종류 하나당 최종 피해가 0.2% 증가합니다", 3000),
    "2-2-1": ("🏹", "고급 관통자의 자질", "얻은 능력의 종류 하나당 최종 피해가 0.3% 더 증가합니다", 43000),
    "2-2-1-1": ("🏹", "최상급 관통자의 자질", "얻은 능력의 종류 하나당 최종 피해가 0.5% 더 증가합니다", 267800),
    "2-2-1-1-1": ("🏹", "최종 관통자의 자질", "얻은 능력의 종류 하나당 최종 피해가 1% 더 증가합니다", 3247500),
    "2-3":     ("🧭", "전략적 훈련", "첫 라운드 승리시 모든 상시 능력 중에서 능력을 하나 고릅니다", 8000),
    "2-3-1":   ("✨", "상급 전략 훈련", "첫 라운드 승리시 얻는 모든 능력이 강화됩니다", 15000),
    "2-3-2":   ("🤑", "욕심 전략 훈련", "첫 라운드 승리시 2개의 능력을 선택합니다", 20000),
    "2-4":     ("🧭", "전략적 선택", "두번째 라운드 승리시 모든 사용 능력 중에서 능력을 하나 고릅니다", 10000),
    "2-4-1":   ("🤑", "욕심 전략적 선택", "두번째 라운드 승리시 2개의 능력을 선택합니다", 25000),
    "2-4-1-1": ("⬆️", "탐욕 강화의 전략적 선택", "두번째 라운드 승리시 고른 2개의 능력 중 하나를 선택하여 한번 강화합니다", 70000),
    "2-4-1-1-1": ("⏫", "추가 탐욕 강화의 전략적 선택", "두번째 라운드 승리시 고른 2개의 능력을 모두 한번 강화합니다", 180000),
    "4":     ("⏱️", "쿨타임 제어", "쿨타임이 5 이상인 능력의 쿨타임을 1 감소시킵니다", 120000),
    "4-1":   ("⏱️", "상급 쿨타임 제어", "쿨타임 제어의 능력이 쿨타임이 4 이상인 능력에도 적용이 됩니다", 800000),
    "4-1-1": ("⏱️", "최상급 쿨타임 제어", "쿨타임 제어의 능력이 쿨타임이 3 이상인 능력에도 적용이 됩니다", 3200000),
    "4-2":   ("🔁", "쿨타임 추가 감소", "턴 종료시 무작위 사용 능력의 쿨타임이 1 더 감소합니다", 400000),
    "4-2-1": ("🔁", "쿨타임 최종 감소", "턴 종료시 무작위 사용 능력 하나의 쿨타임이 1 더 감소합니다 (총 2개)", 8000000),
    "4-3":   ("💥", "강력 능력 쿨타임 제어", "쿨타임이 4 이상인 능력이 레벨 10 이상이면 쿨타임이 1 감소합니다", 1600000),
    "4-3-1": ("💥", "효율 강력 능력 쿨타임 제어", "강력 능력 쿨타임 제어의 레벨 기준이 5로 낮아집니다", 1800000),
    "5":     ("🛒", "상점의 환영", "상점 입장시 500골드를 제공받습니다", 2000),
    "5-1":   ("🛒", "상점의 격한 환영", "상점 입장시 3000골드를 더 제공받습니다", 50000),
    "5-1-1": ("🛒", "상급 상점의 격한 환영", "상점 입장시 5000골드를 더 제공받습니다", 420000),
    "5-1-1-1": ("🛒", "최상급 상점의 격한 환영", "상점 입장시 8000골드를 더 제공받습니다", 1570000),
    "5-1-1-1-1": ("🛒", "최종 상점의 격한 환영", "상점 입장시 15000골드를 더 제공받습니다", 23950000),
    "5-2":   ("🎁", "상점의 인심", "첫 상점 입장시 무작위 일반 유물을 하나 제공받습니다", 18000),
    "5-2-1": ("🎁", "인심 선택", "상점의 인심으로 얻는 일반 유물을 선택할 수 있습니다", 70000),
    "5-2-1-1": ("🎁", "상점의 추가 인심", "이제 상점의 인심이 일반 유물을 2개 제공합니다", 560000),
    "5-2-1-1-1": ("🎁", "상점의 마지막 인심", "이제 상점의 인심이 일반 유물을 3개 제공합니다", 3872800),
    "5-3":   ("💸", "페이백", "상점에서 유물을 구매시 유물 가격의 1%를 제공 받습니다", 5000),
    "5-3-1": ("💸", "고강도 페이백", "페이백의 효과가 5배가 됩니다 (5%)", 60000),
    "5-3-1-1": ("💸", "초고강도 페이백", "페이백의 효과가 10배가 됩니다 (10%)", 280000),
    "5-3-1-1-1": ("💸", "최종 강도 페이백", "페이백의 효과가 20배가 됩니다 (20%)", 4728300),
    "5-4": ("🎫", "vip 티켓", "희귀 등급 이상의 유물을 20개 이상 구매했을시 모든 유물의 가격이 10% 감소합니다", 30000),
    "5-4-1": ("🎫", "vvip 티켓", "vip 티켓의 할인율이 10% → 20%로 증가합니다", 350000),
    "5-4-1-1": ("🎫", "vvvip 티켓", "vip 티켓의 할인율이 20% → 30%로 증가합니다", 2573800),
    "5-4-1-1-1": ("🎫", "vvvvip 티켓", "vip 티켓의 할인율이 30% → 50%로 증가합니다", 19274900),
    "5-4-2": ("🎯", "vip 기준 감소", "vip 티켓의 유물 기준이 20 → 15로 감소합니다", 180000),
    "5-4-2-1": ("🎯", "상급 vip 기준 감소", "vip 티켓의 유물 기준이 15 → 10으로 감소합니다", 2398000),
    "5-4-2-1-1": ("🎯", "최종 vip 기준 감소", "vip 티켓의 유물 기준이 10 → 5로 감소합니다", 18392500),
    "5-4-3": ("🔎", "희귀 유물 인정 확장", "일반 유물 4개당 하나의 희귀 등급 이상 유물을 보유한 것으로 인정합니다", 150000),
    "5-4-3-1": ("🔎", "상급 희귀 유물 인정 확장", "일반 유물 2개당 하나의 희귀 등급 이상 유물을 보유한 것으로 인정합니다", 1859000),
    "5-4-3-1-1": ("🔎", "최종 희귀 유물 인정 확장", "일반 유물 1개당 하나의 희귀 등급 이상 유물을 보유한 것으로 인정합니다", 28251200),
    "5-5":   ("🔄", "상점 리롤 할인", "상점 리롤의 가격이 10% 감소합니다", 23000),
    "5-5-1": ("🔄", "상급 상점 리롤 할인", "상점 리롤의 가격이 20% 더 감소합니다", 120000),
    "5-5-1-1": ("🔄", "최상급 상점 리롤 할인", "상점 리롤의 가격이 20% 더 감소합니다", 2700000),
    "5-5-1-1-1": ("🔄", "최종 상점 리롤 할인", "상점 리롤의 가격이 30% 더 감소합니다", 27348000),
    "5-5-2": ("📉", "상점 리롤 가격 증가 감소", "상점 리롤의 가격 증가폭이 10% 감소합니다", 70000),
    "5-5-2-1": ("📉", "추가 상점 리롤 가격 증가 감소", "상점 리롤의 가격 증가폭이 20% 더 감소합니다", 560000),
    "5-5-2-1-1": ("📉", "최종 상점 리롤 가격 증가 감소", "상점 리롤의 가격 증가폭이 20% 더 감소합니다", 7200000),
    "5-5-3": ("🍬", "상점 리롤 맛보기", "첫 상점 리롤은 무료가 됩니다", 52000),
    "5-5-3-1": ("🍬", "상점 리롤 추가 맛보기", "두번째 상점 리롤도 무료가 됩니다", 140000),
    "5-5-3-1-1": ("🍬", "상점 리롤 맛보기 빌런", "세번째 상점 리롤도 무료가 됩니다", 700000),
    "5-5-3-2": ("🎟️", "상점 리롤 제공", "상점 방문시 첫 상점 리롤이 무료가 됩니다", 350000),
    "5-5-3-2-1": ("🎟️", "상점 리롤 추가 제공", "상점 방문시 두번째 상점 리롤도 무료가 됩니다", 3800000),
    "5-6":   ("🌟", "황금 리롤", "황금 리롤을 상점에서 사용할 수 있습니다 (사용시 영웅 등급 이상으로만 리롤됩니다)", 25000),
    "5-6-1": ("🍀", "행운 황금", "황금 리롤 사용시 전설 등급 이상 유물을 뽑을 확률이 50% 증가합니다", 77000),
    "5-6-1-1": ("🍀", "추가 행운 황금", "황금 리롤 사용시 신화 등급 이상 유물을 뽑을 확률이 50% 증가합니다", 770000),
    "5-6-1-1-1": ("🍀", "최종 행운 황금", "황금 리롤 사용시 초월 등급 이상 유물을 뽑을 확률이 100% 증가합니다", 7700000),
    "5-6-2": ("🏅", "보장 황금 리롤", "매 상점 첫 황금 리롤 사용시 전설 등급 이상 유물이 최소 1개 나옵니다", 180000),
    "5-6-2-1": ("🏅", "추가 보장 황금 리롤", "매 상점 두번째 황금 리롤 사용시 신화 등급 이상 유물이 최소 1개 나옵니다", 600000),
    "5-6-2-1-1": ("🏅", "최종 보장 황금 리롤", "매 상점 세번째 황금 리롤 사용시 구매 가능한 초월 등급 이상 유물이 최소 1개 나옵니다", 5600000),
    "5-6-3": ("💛", "황금 리롤 할인", "황금 리롤의 가격이 10% 감소합니다", 80000),
    "5-6-3-1": ("💛", "추가 황금 리롤 할인", "황금 리롤의 가격이 20% 더 감소합니다", 260000),
    "5-6-3-1-1": ("💛", "최종 황금 리롤 할인", "황금 리롤의 가격이 20% 더 감소합니다", 1750000),
    "5-6-3-2": ("📉", "황금 리롤 가격 증가 감소", "황금 리롤의 가격 증가폭이 20% 감소합니다", 800000),
    "5-6-3-2-1": ("📉", "추가 황금 리롤 가격 증가 감소", "황금 리롤의 가격 증가폭이 30% 더 감소합니다", 4300000),
    "5-6-4": ("🍯", "황금 리롤 맛보기", "첫 황금 리롤은 무료가 됩니다", 50000),
    "5-6-4-1": ("🍯", "황금 리롤 추가 맛보기", "두번째 황금 리롤까지 무료가 됩니다", 150000),
    "5-6-4-1-1": ("🍯", "황금 리롤 맛보기 빌런", "세번째 황금 리롤도 무료가 됩니다", 2839800),
    "5-6-4-2": ("🎫", "황금 리롤 제공", "매 상점 방문시 황금 리롤을 1회 무료로 할 수 있습니다", 3600000),
    "5-6-4-2-1": ("🎫", "황금 리롤 추가 제공", "매 상점 방문시 황금 리롤을 1회 더 무료로 할 수 있습니다", 78257300),
    "6":     ("💰", "보상 증가", "라운드 승리시 얻는 골드가 100 증가합니다", 800),
    "6-1":   ("💰", "추가 보상 증가", "라운드 승리시 얻는 골드가 200 더 증가합니다", 4000),
    "6-1-1": ("💰", "상급 보상 증가", "라운드 승리시 얻는 골드가 400 더 증가합니다", 370000),
    "6-1-1-1": ("💰", "최상급 보상 증가", "라운드 승리시 얻는 골드가 800 더 증가합니다", 2738000),
    "6-1-1-1-1": ("💰", "최종 보상 증가", "라운드 승리시 얻는 골드가 1200 더 증가합니다", 36457200),
    "6-2":   ("🏴‍☠️", "약탈 증가", "라운드 승리시 얻는 골드가 10% 증가합니다", 25000),
    "6-2-1": ("🏴‍☠️", "상급 약탈 증가", "라운드 승리시 얻는 골드가 20% 더 증가합니다", 620000),
    "6-2-1-1": ("🏴‍☠️", "최상급 약탈 증가", "라운드 승리시 얻는 골드가 30% 더 증가합니다", 1420000),
    "6-2-1-1-1": ("🏴‍☠️", "약탈 최종 증가", "라운드 승리시 얻는 골드가 40% 더 증가합니다", 17040000),
    "6-3":   ("👝", "기초 약탈 증가", "5라운드까지 라운드 승리시 얻는 골드가 200 증가합니다", 6000),
    "6-3-1": ("👝", "추가 약탈 골드 증가", "기초 약탈 증가의 골드 획득량이 400 더 증가합니다", 70000),
    "6-3-1-1": ("👝", "상급 약탈 추가 증가", "기초 약탈 증가의 골드 획득량이 600 더 증가합니다", 670000),
    "6-3-1-1-1": ("👝", "최종 약탈 추가 증가", "기초 약탈 증가의 골드 획득량이 800 더 증가합니다", 7829300),
    "6-3-2": ("⏳", "지속 기초 약탈", "기초 약탈 증가의 지속 라운드 수가 5 증가합니다", 80000),
    "6-3-2-1": ("⏳", "추가 지속 기초 약탈", "기초 약탈 증가의 지속 라운드 수가 5 증가합니다", 580000),
    "6-3-2-1-1": ("⏳", "최종 지속 기초 약탈", "기초 약탈 증가의 지속 라운드 수가 5 증가합니다", 2780000),
    "3":     ("🧙", "마녀의 지각", "첫 저주 선택을 2 라운드 미룹니다 (그 뒤의 저주 주기는 그대로)", 4000),
    "3-1":   ("🧙", "마녀의 추가 지각", "첫 저주 선택을 2 라운드 더 미룹니다", 12000),
    "3-1-1": ("🧙", "마녀의 반복 지각", "1~3번째의 저주 선택을 모두 1 라운드씩 미룹니다", 40000),
    "3-1-1-1": ("🧙", "마녀의 추가 반복 지각", "1~4번째의 저주 선택을 모두 1 라운드씩 더 미룹니다", 154500),
    "3-1-1-1-1": ("🧙", "마녀의 최종 반복 지각", "1~5번째의 저주 선택을 모두 1 라운드씩 더 미룹니다", 2527500),
    "3-2":   ("🔄", "저주 리롤 할인", "저주 리롤의 가격이 10% 감소합니다", 8000),
    "3-2-1": ("🎁", "마녀의 인심", "첫 저주 리롤은 무료가 됩니다", 6000),
    "3-2-1-1": ("🎁", "추가 마녀의 인심", "두번째 저주 리롤도 무료가 됩니다", 23000),
    "3-2-1-1-1": ("🎁", "최종 마녀의 인심", "세번째 저주 리롤도 무료가 됩니다", 167800),
    "3-2-2": ("🔄", "상급 저주 리롤 할인", "저주 리롤의 가격이 20% 더 감소합니다", 18000),
    "3-2-2-1": ("🔄", "최상급 저주 리롤 할인", "저주 리롤의 가격이 20% 더 감소합니다", 147600),
    "3-2-2-1-1": ("🔄", "최종 저주 리롤 할인", "저주 리롤의 가격이 30% 더 감소합니다", 2758190),
    "3-2-3": ("📉", "저주 리롤 가격 증가 감소", "저주 리롤의 가격 증가폭이 10% 감소합니다", 40000),
    "3-2-3-1": ("📉", "상급 저주 리롤 가격 증가 감소", "저주 리롤의 가격 증가폭이 15% 더 감소합니다", 625200),
    "3-2-3-1-1": ("📉", "최종 저주 리롤 가격 증가 감소", "저주 리롤의 가격 증가폭이 25% 더 감소합니다", 3829500),
    "3-2-4": ("🆓", "저주 리롤 제공", "저주 라운드 승리시 첫 저주 리롤이 무료가 됩니다", 600000),
    "3-2-4-1": ("🆓", "추가 저주 리롤 제공", "저주 라운드 승리시 두번째 저주 리롤이 무료가 됩니다", 5800000),
    "3-2-4-1-1": ("🆓", "최종 저주 리롤 제공", "저주 라운드 승리시 세번째 저주 리롤이 무료가 됩니다", 46583000),
    "3-3":   ("⏭️", "저주 스킵 할인", "저주 스킵의 가격이 10% 감소합니다", 10000),
    "3-3-1": ("🕊️", "마녀의 자비", "첫 저주 스킵은 무료가 됩니다", 80000),
    "3-3-1-1": ("🕊️", "추가 마녀의 자비", "두번째 저주 스킵도 무료가 됩니다", 250000),
    "3-3-1-1-1": ("🕊️", "최종 마녀의 자비", "세번째 저주 스킵도 무료가 됩니다", 3938000),
    "3-3-2": ("⏭️", "상급 저주 스킵 할인", "저주 스킵의 가격이 20% 더 감소합니다", 150000),
    "3-3-2-1": ("⏭️", "최상급 저주 스킵 할인", "저주 스킵의 가격이 20% 더 감소합니다", 1945800),
    "3-3-2-1-1": ("⏭️", "최종 저주 스킵 할인", "저주 스킵의 가격이 30% 더 감소합니다", 39583900),
    "3-3-3": ("📉", "저주 스킵 가격 증가 감소", "저주 스킵의 가격 증가폭이 10% 감소합니다", 140000),
    "3-3-3-1": ("📉", "상급 저주 스킵 가격 증가 감소", "저주 스킵의 가격 증가폭이 15% 더 감소합니다", 2718400),
    "3-3-3-1-1": ("📉", "최종 저주 스킵 가격 증가 감소", "저주 스킵의 가격 증가폭이 25% 더 감소합니다", 78593900),
    "7":     ("⚔️", "피해 증폭", "최종 피해가 1% 증가합니다", 200),
    "7-1":   ("⚔️", "추가 피해 증폭", "최종 피해가 2% 더 증가합니다", 5000),
    "7-1-1": ("⚔️", "상급 피해 증폭", "최종 피해가 2% 더 증가합니다", 76000),
    "7-1-1-1": ("⚔️", "최상급 피해 증폭", "최종 피해가 5% 더 증가합니다", 860000),
    "7-1-1-1-1": ("⚔️", "최종 피해 증폭", "최종 피해가 10% 더 증가합니다", 4760000),
    "7-2":   ("🌪️", "폭풍의 결집", "라운드 1당 최종 피해가 0.1% 증가합니다", 8000),
    "7-2-1": ("🌪️", "추가 폭풍", "라운드 1당 최종 피해가 0.2% 더 증가합니다", 60000),
    "7-2-1-1": ("🌪️", "상급 폭풍", "라운드 1당 최종 피해가 0.2% 더 증가합니다", 340000),
    "7-2-1-1-1": ("🌪️", "최종 폭풍", "라운드 1당 최종 피해가 0.5% 더 증가합니다", 2980000),
    "7-3":   ("💢", "추가피해 강화", "모든 추가피해량이 2% 증가합니다", 7000),
    "7-3-1": ("💢", "더 추가피해 강화", "모든 추가피해량이 3% 더 증가합니다", 50000),
    "7-3-1-1": ("💢", "상급 추가피해 강화", "모든 추가피해량이 5% 더 증가합니다", 230000),
    "7-3-1-1-1": ("💢", "최종 추가피해 강화", "모든 추가피해량이 10% 더 증가합니다", 1560000),
    "8":     ("💎", "PP 획득량 증가", "PP 획득량이 20% 증가합니다", 600),
    "8-1":   ("💎", "PP 획득량 추가 증가", "PP 획득량이 30% 더 증가합니다", 7800),
    "8-1-1": ("💎", "PP 획득량 상급 증가", "PP 획득량이 40% 더 증가합니다", 45200),
    "8-1-1-1": ("💎", "PP 획득량 최상급 증가", "PP 획득량이 60% 더 증가합니다", 452300),
    "8-1-1-1-1": ("💎", "PP 획득량 최종 증가", "PP 획득량이 100% 더 증가합니다", 2683500),
    "8-2":   ("📥", "PP 추가 수급", "15라운드 이상의 라운드 클리어시 PP 획득량이 200만큼 증가합니다", 8000),
    "8-2-1": ("📥", "상급 PP 추가 수급", "30라운드 이상의 라운드 클리어시 PP 획득량이 500 더 증가합니다", 72000),
    "8-2-1-1": ("📥", "최상급 PP 추가 수급", "45라운드 이상의 라운드 클리어시 PP 획득량이 1300 더 증가합니다", 548000),
    "8-2-1-1-1": ("📥", "최종 PP 추가 수급", "60라운드 이상의 라운드 클리어시 PP 획득량이 3000 더 증가합니다", 3623860),
    "8-3":   ("🏷️", "잠재력 가격 감소", "모든 잠재력 능력들의 PP 가격이 2% 감소합니다", 8000),
    "8-3-1": ("🏷️", "상급 잠재력 가격 감소", "모든 잠재력 능력들의 PP 가격이 3% 더 감소합니다", 72000),
    "8-3-1-1": ("🏷️", "최상급 잠재력 가격 감소", "모든 잠재력 능력들의 PP 가격이 5% 더 감소합니다", 420000),
    "8-3-1-1-1": ("🏷️", "최종 잠재력 가격 감소", "모든 잠재력 능력들의 PP 가격이 10% 더 감소합니다", 2328000),
    "8-4":   ("💸", "PP 페이백", "PP 사용시 사용량의 2%만큼 PP를 얻습니다", 12000),
    "8-4-1": ("💸", "상급 PP 페이백", "PP 사용시 사용량의 3%만큼 PP를 더 얻습니다", 93000),
    "8-4-1-1": ("💸", "최상급 PP 페이백", "PP 사용시 사용량의 5%만큼 PP를 더 얻습니다", 575000),
    "8-4-1-1-1": ("💸", "최종 PP 페이백", "PP 사용시 사용량의 10%만큼 PP를 더 얻습니다", 2275000),
    "9":     ("🗡️", "기초 스킵", "2라운드까지는 스킵의 단검을 사용하여 라운드를 즉시 클리어할 수 있습니다", 200),
    "9-1":   ("🗡️", "추가 기초 스킵", "스킵이 4라운드까지 가능해집니다", 3000),
    "9-1-1": ("🗡️", "상급 기초 스킵", "스킵이 7라운드까지 가능해집니다", 26000),
    "9-1-1-1": ("🗡️", "최상급 기초 스킵", "스킵이 10라운드까지 가능해집니다", 170000),
    "9-1-1-1-1": ("🗡️", "최종 기초 스킵", "스킵이 15라운드까지 가능해집니다", 720000),
    "10":    ("🌌", "확장의 기초", "사용 능력의 수가 제한되는 것이 지겨운 자의 시작", 1000000),
    "10-1":  ("🔀", "섞기 전 확장", "섞기 전에 사용할 수 있는 능력의 최대 보유 개수가 1 증가하며 다른 확장 노드들의 비용이 증가합니다", 10000000),
    "10-2":  ("👆", "고르기 전 확장", "고르기 전에 사용할 수 있는 능력의 최대 보유 개수가 1 증가하며 다른 확장 노드들의 비용이 증가합니다", 10000000),
    "10-3":  ("🎯", "던지기 전 확장", "던지기 전에 사용할 수 있는 능력의 최대 보유 개수가 1 증가하며 다른 확장 노드들의 비용이 증가합니다", 10000000),
    "11":    ("🌠", "별빛의 수호", "강화 능력을 얻을시 최대체력이 1 증가합니다", 100),
    "11-1":  ("🌠", "추가 별빛의 수호", "강화 능력을 얻을시 최대체력이 1 더 증가합니다", 2500),
    "11-1-1": ("🌠", "상급 별빛의 수호", "강화 능력을 얻을시 최대체력이 2 더 증가합니다", 258300),
    "11-1-1-1": ("🌠", "최상급 별빛의 수호", "강화 능력을 얻을시 최대체력이 2 더 증가합니다", 2932800),
    "11-1-1-1-1": ("🌠", "최종 별빛의 수호", "강화 능력을 얻을시 최대체력이 4 더 증가합니다", 42929300),
    "11-2":  ("🔄", "능력 리롤 할인", "능력 리롤의 가격이 10% 감소합니다", 23900),
    "11-2-1": ("🔄", "상급 능력 리롤 할인", "능력 리롤의 가격이 20% 더 감소합니다", 149000),
    "11-2-1-1": ("🔄", "최상급 능력 리롤 할인", "능력 리롤의 가격이 20% 더 감소합니다", 2938400),
    "11-2-1-1-1": ("🔄", "최종 능력 리롤 할인", "능력 리롤의 가격이 30% 더 감소합니다", 54213000),
    "11-2-2": ("📉", "능력 리롤 가격 증가 감소", "능력 리롤의 가격 증가폭이 10% 감소합니다", 450000),
    "11-2-2-1": ("📉", "추가 능력 리롤 가격 증가 감소", "능력 리롤의 가격 증가폭이 20% 더 감소합니다", 6800000),
    "11-2-2-1-1": ("📉", "최종 능력 리롤 가격 증가 감소", "능력 리롤의 가격 증가폭이 20% 더 감소합니다", 79389200),
    "11-3":  ("✨", "능력 강화 할인", "능력 강화의 비용이 10% 감소합니다", 40000),
    "11-3-1": ("✨", "상급 능력 강화 할인", "능력 강화의 비용이 20% 더 감소합니다", 280000),
    "11-3-1-1": ("✨", "최상급 능력 강화 할인", "능력 강화의 비용이 20% 더 감소합니다", 2483900),
    "11-3-1-1-1": ("✨", "최종 능력 강화 할인", "능력 강화의 비용이 30% 더 감소합니다", 32954800),
    "11-3-2": ("📉", "능력 강화 가격 증가 감소", "능력 강화의 가격 증가폭이 10% 감소합니다", 160000),
    "11-3-2-1": ("📉", "능력 강화 가격 증가 감소", "능력 강화의 가격 증가폭이 20% 더 감소합니다", 7938400),
    "11-3-2-1-1": ("📉", "능력 강화 가격 증가 감소", "능력 강화의 가격 증가폭이 20% 더 감소합니다", 68492900),
    "12":    ("🪬", "고유 마법 강화", "마법 트리의 모든 이로운 효과가 나한테만 적용되도록 설정합니다", 100),
    "12-1":  ("🔮", "기초 마법 증폭", "상대방에게 부여하는 출혈 / 화염 / 중독의 양이 20% 증가합니다", 15000),
    "12-1-1": ("🔮", "상급 기초 마법 증폭", "기초 마법의 증폭량이 20% → 50%로 증가합니다", 158900),
    "12-1-1-1": ("🔮", "최상급 기초 마법 증폭", "기초 마법의 증폭량이 50% → 100%로 증가합니다", 5483700),
    "12-1-1-1-1": ("🔮", "최종 기초 마법 증폭", "기초 마법의 증폭량이 100% → 200%로 증가합니다", 23745800),
    "12-1-1-1-2": ("👿", "악마 마법 증폭 적용", "악의 표식도 마법 증폭의 효과를 제공받습니다", 10000000),
    "12-1-1-2": ("🌀", "하드 마법 증폭 적용", "둔화 / 약화 / 손상도 마법 증폭의 효과를 제공받습니다", 1000000),
    "12-1-2": ("🧿", "중형 마법 증폭 적용", "취약 / 상처도 기초 마법 증폭의 효과를 제공받습니다", 100000),
    "12-2":  ("☄️", "마법 데미지 증가", "출혈 / 화염 / 중독의 피해량이 20% 증가합니다", 24000),
    "12-2-1": ("☄️", "상급 마법 데미지 증가", "마법 데미지 증가량이 20% → 50%로 증가합니다", 150000),
    "12-2-1-1": ("☄️", "최상급 마법 데미지 증가", "마법 데미지 증가량이 50% → 100%로 증가합니다", 4582900),
    "12-2-1-1-1": ("☄️", "최종 마법 데미지 증가", "마법 데미지 증가량이 100% → 200%로 증가합니다", 24938500),
    "12-2-1-1-2": ("👿", "악의 표식 데미지 증가 적용", "악의 표식의 피해와 추가피해도 마법 데미지 증가의 효과를 제공받습니다", 10000000),
    "12-2-1-2": ("🎯", "취약 데미지 증가 적용", "취약의 추가 피해도 마법 데미지 증가의 효과를 받습니다", 10000000),
    "12-2-2": ("🩹", "상처 데미지 증가 적용", "상처의 추가 피해도 마법 데미지 증가의 효과를 받습니다", 100000),
    "12-3":  ("🩸", "출혈 강화", "이제 출혈이 보호막에 출혈 스택의 50%만큼의 추가피해를 줍니다", 300000),
    "12-3-1": ("🩸", "상급 출혈 강화", "이제 출혈이 보호막에 출혈 스택만큼의 추가피해를 줍니다", 3000000),
    "12-4":  ("🔥", "화염 강화", "이제 화염이 보호막에는 3배의 피해를 줍니다", 300000),
    "12-4-1": ("🔥", "상급 화염 강화", "이제 화염이 보호막에는 5배의 피해를 줍니다", 3000000),
    "12-5":  ("☠️", "중독 강화", "이제 중독이 준 피해의 25%만큼 눈덩이의 피해량을 감소시킵니다", 300000),
    "12-5-1": ("☠️", "상급 중독 강화", "이제 중독이 준 피해의 50%만큼 눈덩이의 피해량을 감소시킵니다", 3000000),
    "12-6":  ("🥀", "약화 강화", "약화의 피해량 감소량이 50% → 70%로 증가합니다", 750000),
    "12-6-1": ("🥀", "상급 약화 강화", "약화의 피해량 감소량이 70% → 90%로 증가합니다", 7500000),
    "12-7":  ("💢", "손상 강화", "손상의 받는 피해 증가량이 50% → 70%로 증가합니다", 750000),
    "12-7-1": ("💢", "상급 손상 강화", "손상의 받는 피해 증가량이 70% → 90%로 증가합니다", 7500000),
}
POT_TREE_NAMES = {"1": "대비 트리", "2": "전략 트리", "3": "마녀 트리", "4": "쿨타임 트리",
                  "5": "상점 트리", "6": "골드 트리", "7": "피해량 트리", "8": "PP 효율 트리", "9": "스킵 트리", "10": "확장 트리",
                  "11": "별빛 트리", "12": "마법 트리"}   # 트리 이름 (새 트리를 만들면 여기에 추가)
POT_REFUND = {"5-6-3-2-1-1": 12600000}   # 없어진 노드: 산 사람에게 돌려줄 PP
POT_REFUND_V8 = {"12-1-2": 10000000, "12-1-1-2": 10000000, "12-2-1-2": 10000000, "12-2-2": 1000000}   # 8판까지의 기록만: 효과가 바뀐 노드
POT_RUNS_KEEP = 30              # 정산한 판 기록은 최근 30판만 보관 (같은 판을 두 번 정산하지 않게)


def snp_of_level(n):
    """라운드 n 클리어 보상 PP"""
    return n * n + 10 * n + 100


PP_MILE = 5                     # 10웨이브 클리어 보상 증폭: 10웨이브마다 5%씩 커짐
PP_FLAT = (("8-2", 15, 200), ("8-2-1", 30, 500), ("8-2-1-1", 45, 1300), ("8-2-1-1-1", 60, 3000))   # PP 추가 수급: (노드, 시작 라운드, PP)


def pp_gain(n):
    """이번 판에서 라운드 n 클리어로 받는 PP: (기본 + 추가 수급) x (1 + 획득량 증가)"""
    flat = sum(v * has_node(k) for k, line, v in PP_FLAT if n >= line)
    pct = (20 * has_node("8") + 30 * has_node("8-1") + 40 * has_node("8-1-1") + 60 * has_node("8-1-1-1")
           + 100 * has_node("8-1-1-1-1"))
    return (snp_of_level(n) + flat) * (100 + pct) // 100


def chain_pct(nodes, top):
    """잠재력 가격 감소(8-3)·PP 페이백(8-4): 해금한 단계까지 2 + 3 + 5 + 10%. 해금하면 바로 적용"""
    return sum(r for i, r in enumerate((2, 3, 5, 10)) if top + "-1" * i in nodes)


EXPAND_NODES = ("10-1", "10-2", "10-3")
EXPAND_UP = 10                  # 확장 노드를 하나 살 때마다 나머지 확장 노드의 가격이 10배


def node_full(nodes, k):
    """노드 k의 할인 전 가격 (확장 노드는 이미 산 다른 확장 노드 1개마다 10배)"""
    up = EXPAND_UP ** sum(x in nodes for x in EXPAND_NODES if x != k) if k in EXPAND_NODES else 1
    return POT_NODES[k][3] * up


def node_cost(nodes, k):
    """노드 k의 지금 가격 (잠재력 가격 감소 적용)"""
    return (node_full(nodes, k) * (100 - chain_pct(nodes, "8-3")) + 50) // 100


def node_parent(k):
    return k.rsplit("-", 1)[0] if "-" in k else None


def pot_load(uid):
    """회원의 잠재력 기록 {"snp": 숫자, "nodes": [노드...], "runs": {판 id: 정산한 레벨}}
    새 웹과 함께 쓰는 중이면 그 서버에서 읽음. 서버에 아직 없는 회원은 시트 기록을 한 번 옮김"""
    if not _web_conf():
        return pot_sheet_load(uid)
    raw = web_call("pot", {"id": uid})["data"]
    if raw is None:
        raw = web_call("pot", {"id": uid, "seed": pot_sheet_load(uid)})["data"]
    pot = pot_parse(json.dumps(raw))
    pot["_b"] = raw                           # 읽었을 때의 기록: 저장할 때 바뀐 만큼만 보냄
    return pot


def pot_sheet_load(uid):
    conf = _sheet_conf()
    raw = None
    if conf is not None:
        ws = _tab(conf, POT_SHEET, POT_HEADER)
        ids = ws.col_values(1)
        if uid in ids[1:]:
            raw = ws.cell(ids.index(uid) + 1, 2).value
    else:
        try:
            with open(POT_FILE, encoding="utf-8") as f:
                raw = json.load(f).get(uid)
        except Exception:
            raw = None
    return pot_parse(raw)


def pot_parse(raw):
    """저장된 글자 → 잠재력 기록. total: 지금까지 얻은 PP의 합 (기록이 없던 회원은 보유 PP + 산 노드의 가격으로 추정)"""
    data = json.loads(raw) if raw else {}
    nodes = list(data.get("nodes", []))
    v = data.get("v", 1)
    nodes = [move_node(k, v) for k in nodes]    # 예전 기록의 노드 번호를 지금 번호로
    back = sum(POT_REFUND.get(k, 0) for k in nodes)   # 없어진 노드는 빼고 PP를 돌려줌
    nodes = [k for k in nodes if k not in POT_REFUND]
    if v <= 8:                                  # 효과가 바뀐 마법 트리 노드: 빼고 그때 가격을 돌려줌
        back += sum(POT_REFUND_V8.get(k, 0) for k in nodes)
        nodes = [k for k in nodes if k not in POT_REFUND_V8]
    if v <= 9 and "12" in nodes:                # 기초 마법 증폭(1200)을 산 사람: 차액을 돌려줌
        back += 1100
    snp = int(data.get("snp", 0)) + back
    total = int(data.get("total", snp + sum(POT_NODES[k][3] // (10 if k.split("-")[0] == "4" else 1)   # 쿨타임 트리는 10배로 오르기 전 가격으로
                                           for k in nodes if k in POT_NODES)))
    return {"snp": snp, "nodes": nodes, "runs": dict(data.get("runs", {})), "v": POT_VERSION, "total": total}


def pot_save(uid, data):
    if _web_conf():
        pot_web_save(uid, data)
    else:
        pot_sheet_save(_sheet_conf(), uid, data)
    if uid == s.get("user"):              # 제작자가 다른 회원에게 지급할 때는 내 화면을 바꾸지 않음
        s.pot = data


def pot_web_save(uid, data):
    """읽은 뒤로 바뀐 만큼(+PP, 새 노드)만 서버에 보냄. 그사이 새 웹에서 바뀐 것이 있어도 덮어쓰지 않음"""
    old = data.pop("_b")
    on, nn, runs = old["nodes"], data["nodes"], old["runs"]
    out = web_call("save", {"id": uid, "op": secrets.token_hex(8), "from": old["v"], "v": data["v"],
                            "snp": data["snp"] - old["snp"], "total": data["total"] - old["total"],
                            "add": [k for k in nn if k not in on], "del": [k for k in on if k not in nn],
                            "runs": {k: v for k, v in data["runs"].items() if runs.get(k) != v},
                            "drop": [k for k in runs if k not in data["runs"]]})
    data.update(out["data"])                  # 합쳐진 결과로 화면도 맞춤
    data["_b"] = json.loads(json.dumps(out["data"]))
    box, conf = _store(), _sheet_conf()
    with box["lock"]:                         # 시트의 복사본은 뒤에서 천천히 (서버에 문제가 생겼을 때를 위한 보관용)
        wait = box.setdefault("pot_bak", {})
        if out["ver"] > wait.get(uid, (0, None))[0]:
            wait[uid] = (out["ver"], out["data"])
        go, box["pot_bak_on"] = not box.get("pot_bak_on"), True
    if go:
        threading.Thread(target=pot_backup, args=(box, conf), daemon=True).start()


def pot_backup(box, conf):
    """시트에 PP 복사본 저장. st 함수를 쓰지 않음. 실패하면 다음 저장 때 다시"""
    while True:
        with box["lock"]:
            if not box["pot_bak"]:
                box["pot_bak_on"] = False
                return
            uid, (ver, data) = next(iter(box["pot_bak"].items()))
        try:
            pot_sheet_save(conf, uid, data)
        except Exception:
            with box["lock"]:
                box["pot_bak_on"] = False
            return
        with box["lock"]:
            if box["pot_bak"].get(uid, (0, None))[0] == ver:
                del box["pot_bak"][uid]


def web_move():
    """제작자: 시트의 모든 회원을 새 웹 서버로 옮김. 이미 옮긴 회원의 PP는 건드리지 않음 → (회원 수, 이번에 옮긴 수)"""
    conf = _sheet_conf()
    if conf is not None:
        users = [(list(r) + [""] * 4)[:4] for r in _tab_wide(conf, USER_SHEET, USER_HEADER).get_all_values()[1:]]
        pots = {r[0]: r[1] for r in _tab(conf, POT_SHEET, POT_HEADER).get_all_values()[1:] if len(r) > 1}
    else:
        with open(USER_FILE, encoding="utf-8") as f:
            users = [[k, u["salt"], u["hash"], u.get("date", "")] for k, u in json.load(f).items()]
        pots = {}
        if os.path.exists(POT_FILE):
            with open(POT_FILE, encoding="utf-8") as f:
                pots = json.load(f)
    best = {}
    for r in _fetch_rows(conf):
        if r["계정"]:
            k = (r["계정"], row_mode(r) == DUAL)
            best[k] = max(best.get(k, 0), r["클리어 레벨"])
    items, seen = [], set()
    for uid, salt, h, joined in users:
        if uid and salt and h and uid not in seen:
            seen.add(uid)
            items.append({"id": uid, "salt": salt, "mark": _pw_mark(h), "joined": joined, "pot": pot_parse(pots.get(uid)),
                          "dual": best.get((uid, True), 0), "classic": best.get((uid, False), 0)})
    new = sum(web_call("import", {"users": items[i:i + 15]})["new"] for i in range(0, len(items), 15))
    return len(items), new


def pot_sheet_save(conf, uid, data):
    data = {k: v for k, v in data.items() if k != "_b"}
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    now = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    if conf is not None:
        ws = _tab(conf, POT_SHEET, POT_HEADER)
        ids = ws.col_values(1)
        if uid in ids[1:]:
            r = ids.index(uid) + 1
            ws.update(range_name=f"A{r}:C{r}", values=[[uid, raw, now]])
        else:
            ws.append_row([uid, raw, now], value_input_option="RAW")
    else:
        try:
            with open(POT_FILE, encoding="utf-8") as f:
                allp = json.load(f)
        except Exception:
            allp = {}
        allp[uid] = raw
        with open(POT_FILE, "w", encoding="utf-8") as f:
            json.dump(allp, f, ensure_ascii=False)


def my_pot():
    """로그인한 회원의 잠재력 (세션에 보관, 처음 한 번만 시트에서 읽음)"""
    if not s.get("user"):
        return None
    if s.get("pot_user") != s.user or s.pot.get("v") != POT_VERSION:
        try:
            s.pot = pot_load(s.user)
        except Exception:
            try:                              # 새 웹 서버가 안 될 때: 시트의 복사본으로 보여줌 (저장은 서버가 될 때만)
                s.pot = pot_sheet_load(s.user)
            except Exception:
                s.pot = {"snp": 0, "nodes": [], "runs": {}, "v": POT_VERSION}
        s.pot_user = s.user
    return s.pot


def settle_snp(cleared):
    """게임 종료: 이번 판에서 클리어한 라운드 보상 PP를 한 번에 정산 (같은 판은 한 번만)"""
    pot = pot_load(s.user)                # 다른 창에서 바뀌었을 수 있어 바로 읽음
    rid = s.get("run_id") or "none"
    paid = int(pot["runs"].get(rid, 0))
    gain_ = sum(pp_gain(n) for n in range(paid + 1, cleared + 1) if n not in s.get("skipped_lv", []))   # 스킵한 라운드는 제외
    gain_ = gain_ * (100 + 5 * s.level) // 100    # 최종 라운드 1마다 +5% (다른 증가 효과와 곱해짐)
    gain_ = gain_ * (100 + PP_MILE * (cleared // 10)) // 100   # 10웨이브 클리어 증폭: 10 → +5%, 20 → +10%, 30 → +15% ... (마지막 하나만 적용)
    if gain_ <= 0:
        return 0, pot["snp"]
    pot["snp"] += gain_
    pot["total"] += gain_
    pot["runs"][rid] = cleared
    if len(pot["runs"]) > POT_RUNS_KEEP:  # 오래된 판 기록은 정리
        for old in list(pot["runs"])[:-POT_RUNS_KEEP]:
            del pot["runs"][old]
    pot_save(s.user, pot)
    return gain_, pot["snp"]


def pot_trees():
    return sorted({k.split("-")[0] for k in POT_NODES}, key=int)


def tree_nodes(t):
    """트리 t의 노드들 (번호 순서)"""
    return sorted((k for k in POT_NODES if k.split("-")[0] == t), key=lambda k: [int(n) for n in k.split("-")])


def pick_tree(t):
    s.pt_tree, s.pt_sel, s.pot_msg = t, None, None


def pick_node(k):
    s.pt_sel, s.pot_msg = k, None


# 자리를 직접 정한 트리: {트리: {노드: 가로 칸 번호}} (0이 가장 왼쪽, 빠진 노드가 있으면 자동 배치)
TREE_COLS = {"12": {"12": 4.5, "12-3": 0, "12-3-1": 0, "12-4": 1, "12-4-1": 1, "12-5": 2, "12-5-1": 2,
                    "12-1": 4, "12-1-1": 4, "12-1-1-1": 4, "12-1-1-1-1": 4, "12-1-2": 3, "12-1-1-2": 3, "12-1-1-1-2": 3,
                    "12-2": 5, "12-2-1": 5, "12-2-1-1": 5, "12-2-1-1-1": 5, "12-2-2": 6, "12-2-1-2": 6, "12-2-1-1-2": 6,
                    "12-6": 7, "12-6-1": 7, "12-7": 8, "12-7-1": 8}}


def tree_layout(t):
    """트리 배치: ({노드: 가로 위치(잎 단위)}, 잎 수, 층 수). 부모는 자식들의 가운데에 놓임"""
    ks = tree_nodes(t)
    cols = TREE_COLS.get(t, {})
    if set(cols) == set(ks):
        return {k: cols[k] + 0.5 for k in ks}, int(max(cols.values())) + 1, max(k.count("-") for k in ks) + 1
    kids = {k: [c for c in ks if node_parent(c) == k] for k in ks}
    pos, n = {}, 0

    def place(k):
        nonlocal n
        for c in kids[k]:
            place(c)
        if kids[k]:
            pos[k] = (pos[kids[k][0]] + pos[kids[k][-1]]) / 2
        else:
            pos[k] = n + 0.5
            n += 1
    place(t)
    return pos, n, max(k.count("-") for k in ks) + 1


PT_ROW, PT_H = 156, 118         # 한 층 높이, 노드 높이 (px)
POT_WIDE_CSS = """<style>
.stApp [data-testid="stMainBlockContainer"] { max-width: 1520px; }
</style>"""
POT_CSS = """<style>
.st-key-pt_tabs { flex-direction: row !important; flex-wrap: wrap !important; gap: 8px !important; }
.st-key-pt_tabs > div { width: auto !important; flex: 0 0 auto !important; }
.st-key-pt_tabs button { border-radius: 999px; font-weight: 800; }
/* 설명칸은 스크롤해도 위에 붙어 있음 */
.stApp :is([data-testid="stLayoutWrapper"], [data-testid="stVerticalBlockBorderWrapper"]):has(> .st-key-pt_detail) {
  position: sticky; top: var(--pt-top, 3.9rem); z-index: 20; }
.st-key-pt_detail { background: #fff; background: light-dark(#fff, #0E1117); gap: .5rem !important; box-shadow: 0 4px 12px rgba(0,0,0,.10); }
.st-key-pt_scroll { overflow-x: auto; background: #EEF5FB; background: light-dark(#EEF5FB, #1A212C); border-radius: 16px; padding: 18px 10px 6px; }
.st-key-pt_canvas { position: relative !important; margin: 0 auto; flex-shrink: 0; gap: 0 !important; }
.st-key-pt_canvas > .stElementContainer { position: absolute !important; }
.st-key-pt_canvas > .stElementContainer:has(.pt-art) { inset: 0; width: 100% !important; }
.pt-art { position: relative; width: 100%; }
.pt-art i { position: absolute; background: #B0BEC5; }
.pt-art i.on { background: #43A047; }
.pt-n { position: absolute; transform: translateX(-50%); box-sizing: border-box; border-radius: 12px; padding: 6px 4px;
  display: flex; flex-direction: column; align-items: center; justify-content: space-between; text-align: center;
  background: #fff; border: 2px solid #90A4AE; color: #263238; }
.pt-n .ic { font-size: 24px; line-height: 1.2; }
.pt-n .nm { font-size: 13px; font-weight: 800; line-height: 1.25; word-break: keep-all; overflow-wrap: anywhere; }
.pt-n .co { font-size: 12px; font-weight: 700; color: #546E7A; white-space: nowrap; }
.pt-n.own { background: #E8F5E9; border-color: #43A047; }
.pt-n.own .co { color: #2E7D32; }
.pt-n.buy { background: #FFF8E1; border-color: #FB8C00; }
.pt-n.buy .co { color: #BF5B00; }
.pt-n.lock { background: #E3E9ED; border-color: #B0BEC5; color: #546E7A; }
.pt-n.lock .ic { filter: grayscale(1); opacity: .6; }
.pt-n.sel { outline: 3px solid #1E88E5; outline-offset: 2px; }
/* 그림 위에 얹는 투명한 버튼 */
[class*="st-key-pt_n_"] button { background: transparent !important; border: none !important; color: transparent !important;
  box-shadow: none !important; padding: 0 !important; min-height: 0 !important; border-radius: 12px !important; overflow: hidden; }
[class*="st-key-pt_n_"] button * { color: transparent !important; font-size: 0 !important; }
[class*="st-key-pt_n_"] button:hover { background: rgba(30,136,229,.10) !important; }
[class*="st-key-pt_n_"] button:focus-visible { outline: 3px solid #0D47A1 !important; }
.pt-legend { display: flex; flex-wrap: wrap; gap: 6px 16px; font-size: 14px; color: #546E7A; color: light-dark(#546E7A, #CFD8DC); }
.pt-legend b { display: inline-block; width: 13px; height: 13px; border-radius: 4px; border: 2px solid; margin-right: 5px; vertical-align: -2px; }
</style>"""


def pot_detail(pot, k):
    """고른 노드의 설명과 해금 버튼"""
    icon, name, desc, _ = POT_NODES[k]
    full = node_full(pot["nodes"], k)
    cost = node_cost(pot["nodes"], k)
    par = node_parent(k)
    ready = par is None or par in pot["nodes"]
    with st.container(border=True, key="pt_detail"):
        st.markdown(f"#### {icon} {name}\n{desc}"
                    + (f"  \n🏷️ 할인: {full:,} → **{cost:,} PP**" if cost < full and k not in pot["nodes"] else ""))
        if k in pot["nodes"]:
            st.button("✅ 해금됨", key="pt_owned", disabled=True, use_container_width=True)
        elif not ready:
            st.button(f"🔒 '{POT_NODES[par][1]}' 먼저 해금", key="pt_locked", disabled=True, use_container_width=True)
        elif st.button(f"🌱 {cost:,} PP로 해금" if pot["snp"] >= cost
                       else f"{cost:,} PP 필요 ({cost - pot['snp']:,} 부족)", key=f"pt_buy_{k}",
                       type="primary", disabled=pot["snp"] < cost, use_container_width=True):
            try:
                cur = pot_load(s.user)
                cost = node_cost(cur["nodes"], k)
                if k not in cur["nodes"] and cur["snp"] >= cost and (par is None or par in cur["nodes"]):
                    back = cost * chain_pct(cur["nodes"], "8-4") // 100   # PP 페이백
                    cur["snp"] += back - cost
                    cur["nodes"].append(k)
                    pot_save(s.user, cur)
                    day_add(node=1)           # 일일퀘스트 '잠재력 강화하기'
                    s.pot = cur
                    s.pot_msg = (f"🌱 {name} 해금! " + ("바로 적용돼요." if k.startswith(("8-3", "8-4")) else "다음 게임부터 적용돼요.")
                                 + (f" · 💸 페이백 +{back:,} PP" if back else ""))
                else:
                    s.pot = cur
                    s.pot_msg = "해금할 수 없어요. (PP가 부족하거나 이전 노드가 필요해요)"
            except Exception as e:
                s.pot_msg = f"해금하지 못했어요: {e}"
            st.rerun()


def pot_tree(pot, t):
    """세로 트리: 위에서 아래로 이어지는 노드 그림 + 그 위의 투명한 버튼"""
    pos, n, rows = tree_layout(t)
    x = lambda k: pos[k] / n * 100            # 가로 위치(%)
    y = lambda k: k.count("-") * PT_ROW + 6
    width = f"min(calc({100 / n:.4f}% - 8px), 170px)"
    height = rows * PT_ROW - (PT_ROW - PT_H) + 16
    art, css = [], [f".st-key-pt_canvas {{ width: 100% !important; min-width: {n * 88}px; max-width: {n * 210}px; "
                    f"height: {height}px; min-height: {height}px; }}",
                    # 다시 그려지는 순간에도 칸 크기를 유지해서 스크롤 위치가 되돌아가지 않게 함
                    f".st-key-pt_scroll {{ min-height: {height + 26}px; }}\n.st-key-pt_scroll::after {{ content: ''; "
                    f"flex: 0 0 1px; width: {n * 88}px; margin-top: -1rem; }}"]
    for k in pos:                             # 연결선: 부모 아래 → 가로 → 자식 위
        par = node_parent(k)
        if par:
            on = ' class="on"' if k in pot["nodes"] else ""
            z = "z-index:1;" if on else ""
            top, mid = y(par) + PT_H, y(k) - (PT_ROW - PT_H) // 2
            lo, hi = sorted((x(par), x(k)))
            art.append(f'<i{on} style="{z}left:calc({x(par):.3f}% - 2px);top:{top}px;width:4px;height:{mid - top + 2}px"></i>'
                       f'<i{on} style="{z}left:calc({lo:.3f}% - 2px);top:{mid - 2}px;width:calc({hi - lo:.3f}% + 4px);height:4px"></i>'
                       f'<i{on} style="{z}left:calc({x(k):.3f}% - 2px);top:{mid}px;width:4px;height:{y(k) - mid}px"></i>')
    for k in pos:
        icon, name = POT_NODES[k][:2]
        cost = node_cost(pot["nodes"], k)
        par = node_parent(k)
        ready = par is None or par in pot["nodes"]
        cls = "own" if k in pot["nodes"] else "lock" if not ready else "buy" if pot["snp"] >= cost else ""
        note = "✅ 해금됨" if cls == "own" else ("🔒 " if cls == "lock" else "") + f"{cost:,}"
        art.append(f'<div class="pt-n {cls}{" sel" if k == s.pt_sel else ""}" style="left:{x(k):.3f}%;top:{y(k)}px;'
                   f'width:{width};height:{PT_H}px"><span class="ic">{icon}</span><span class="nm">{name}</span>'
                   f'<span class="co">{note}</span></div>')
        css.append(f".st-key-pt_n_{k} {{ left: {x(k):.3f}%; top: {y(k)}px; width: {width} !important; "
                   f"transform: translateX(-50%); z-index: 2; }}\n.st-key-pt_n_{k} button {{ height: {PT_H}px; width: 100%; }}")
    st.markdown("<style>" + "\n".join(css) + "</style>"
                '<div class="pt-legend"><span><b style="background:#E8F5E9;border-color:#43A047"></b>해금됨</span>'
                '<span><b style="background:#FFF8E1;border-color:#FB8C00"></b>지금 해금 가능</span>'
                '<span><b style="background:#fff;border-color:#90A4AE"></b>PP 부족</span>'
                '<span><b style="background:#E3E9ED;border-color:#B0BEC5"></b>이전 노드 필요</span></div>',
                unsafe_allow_html=True)
    with st.container(key="pt_scroll"):
        with st.container(key="pt_canvas"):
            st.markdown(f'<div class="pt-art" style="height:{height}px">' + "".join(art) + "</div>",
                        unsafe_allow_html=True)
            for k in pos:
                st.button(POT_NODES[k][1], key=f"pt_n_{k}", on_click=pick_node, args=(k,), use_container_width=True)


def potential_screen():
    """잠재력 강화 화면: PP로 노드 순서대로 영구 강화 해금"""
    st.markdown(TITLE_CSS, unsafe_allow_html=True)
    st.markdown('<div class="tt-title" style="font-size:3rem;text-align:left">🌱 잠재력 강화</div>',
                unsafe_allow_html=True)
    if not s.get("user"):
        st.warning("로그인한 회원만 이용할 수 있어요.")
        if st.button("🏠 처음 화면으로", key="pt_back0", use_container_width=True):
            s.screen = "title"
            st.rerun()
        return
    pot = my_pot()
    st.markdown(f"### 💎 보유 PP : {pot['snp']:,}")
    st.caption("PP는 라운드를 클리어할 때마다 쌓이고, 높은 라운드에서는 더 빨리 쌓이며 기존의 보상도 증가합니다. "
               "게임이 끝날때 한번에 정산되며 해금한 강화는 다음 게임부터 적용됩니다")
    if s.get("pot_msg"):
        st.info(s.pot_msg)
    trees = pot_trees()
    if s.get("pt_tree") not in trees:
        s.pt_tree = trees[0]
    st.markdown(POT_CSS + ("<style>.stApp { --pt-top: 6.5rem; }</style>" if s.get("mobile") else POT_WIDE_CSS), unsafe_allow_html=True)
    with st.container(key="pt_tabs"):         # 트리 고르기
        for t in trees:
            ks = tree_nodes(t)
            st.button(f"{POT_NODES[t][0]} {POT_TREE_NAMES.get(t, f'{t}번째 트리')} "
                      f"{sum(k in pot['nodes'] for k in ks)}/{len(ks)}",
                      key=f"pt_tab_{t}", on_click=pick_tree, args=(t,),
                      type="primary" if t == s.pt_tree else "secondary")
    t = s.pt_tree
    if s.get("pt_sel") not in tree_nodes(t):  # 처음 열면 다음에 해금할 노드를 골라 둠
        s.pt_sel = next((k for k in tree_nodes(t) if k not in pot["nodes"]
                         and node_parent(k) in (None, *pot["nodes"])), t)
    pot_detail(pot, s.pt_sel)
    pot_tree(pot, t)
    if st.button("🏠 처음 화면으로", key="pt_back", use_container_width=True):
        s.screen, s.pot_msg = "title", None
        st.rerun()


def account_screen():
    """로그인 / 회원가입 화면 (성공하면 처음 화면으로)"""
    st.markdown(TITLE_CSS, unsafe_allow_html=True)
    st.markdown('<div class="tt-title" style="font-size:3rem;text-align:left">👤 로그인 / 회원가입</div>',
                unsafe_allow_html=True)
    st.caption("로그인하면 게임이 자동으로 저장되고, 저장한 게임을 이어서 할 수 있어요. "
               "최고기록도 리더보드에 자동으로 올라가요.")
    mode = s.get("acct_mode") or "login"
    c1, c2 = st.columns(2)
    if c1.button("로그인", key="sv_tab_login", use_container_width=True,
                 type="primary" if mode == "login" else "secondary"):
        s.acct_mode, s.acct_msg = "login", None
        st.rerun()
    if c2.button("회원가입", key="sv_tab_join", use_container_width=True,
                 type="primary" if mode == "join" else "secondary"):
        s.acct_mode, s.acct_msg = "join", None
        st.rerun()
    with st.form("sv_acct_form"):
        st.subheader("로그인" if mode == "login" else "회원가입")
        uid = st.text_input("아이디", max_chars=ID_MAX,
                            placeholder=f"{ID_MIN}~{ID_MAX}글자" if mode == "join" else "")
        pw = st.text_input("비밀번호", type="password",
                           placeholder=f"{PW_MIN}글자 이상" if mode == "join" else "")
        pw2 = st.text_input("비밀번호 확인", type="password") if mode == "join" else None
        keep = st.checkbox(f"이 기기에서 자동 로그인 ({LOGIN_DAYS}일)",
                           help="함께 쓰는 컴퓨터에서는 켜지 마세요. 로그아웃하면 풀려요.")
        ok = st.form_submit_button("로그인" if mode == "login" else "가입하기", type="primary",
                                   use_container_width=True)
    if ok:
        good, msg = log_in(uid, pw) if mode == "login" else sign_up(uid, pw, pw2)
        s.acct_msg = msg
        if good:                              # 성공: 처음 화면으로
            if keep:
                try:
                    remember_login()
                except Exception:
                    s.acct_msg = msg + " (자동 로그인은 켜지 못했어요)"
            s.acct_mode = None
            s.screen = "title"
        st.rerun()
    if s.get("acct_msg"):
        st.error(s.acct_msg)
    if st.button("🏠 처음 화면으로", key="sv_acct_back", use_container_width=True):
        s.screen, s.acct_msg = "title", None
        st.rerun()


def account_save_box(in_game):
    """로그인한 사람: 내 저장 기록 정보 + (처음 화면에서만) 불러오기"""
    code = acct_code()
    if s.get("acct_info_key") != code:       # 시트 읽기는 저장·불러오기·로그인 때만 (매번 읽으면 느려요)
        try:
            s.acct_info = save_peek(code)
        except Exception as e:
            s.acct_info = None
            st.caption(f"저장 기록을 확인하지 못했어요: {e}")
        s.acct_info_key = code
    info = s.acct_info
    if info:
        st.caption(f"내 저장 기록: {info[0]}라운드 · {info[1]} · {info[2]}")
    else:
        st.caption("내 저장 기록이 없어요.")
    if in_game:                               # 게임 중에는 자동 저장만 (직접 저장·불러오기 없음)
        st.caption("게임 중에는 능력을 고를 때마다 자동으로 저장돼요. 불러오기는 처음 화면에서 할 수 있어요.")


def acct_info():
    """로그인한 사람의 저장 기록 정보 (레벨, 모드, 날짜) — 시트는 저장·불러오기·로그인 때만 다시 읽음"""
    code = acct_code()
    if not code:
        return None
    if s.get("acct_info_key") != code:
        try:
            s.acct_info = save_peek(code)
        except Exception:
            s.acct_info = None
        s.acct_info_key = code
    return s.acct_info


def load_button():
    """처음 화면: 저장 기록이 있으면 게임 시작 아래에 이어하기 버튼"""
    info = acct_info()
    if not info:
        return
    code = acct_code()
    if st.button(f"📂 이어하기 : {info[0]}라운드 · {info[1]}", key="bigbtn_continue", use_container_width=True):
        try:
            blob = save_get(code)
        except Exception as e:
            blob, s.save_msg = None, f"불러오지 못했어요: {e}"
        if blob:
            restore(blob)
            s.save_msg = "📂 내 저장 기록을 불러왔어요."
        st.rerun()


def autosave_and_next():
    """능력 선택 완료: 로그인했으면 내 계정에 자동 저장한 뒤 다음 레벨 시작"""
    code = acct_code()
    if code:
        keep = s.phase
        s.phase = "start_pending"             # 불러오면 다음 레벨부터 시작
        s.cd = [0] * len(s.abilities)         # 새로 얻은 능력까지 쿨타임 칸 맞추기 (다음 레벨에서 어차피 0)
        try:
            save_put(code, snapshot())
            s.save_msg = "💾 내 계정에 자동 저장했어요"
        except Exception as e:
            s.save_msg = f"⚠️ 자동 저장하지 못했어요: {e}"
        s.phase = keep
    start_level(s.level + 1)


def save_sidebar(in_game):
    """게임 중 사이드 탭: 계정·자동 저장 상태만 (로그인·불러오기는 처음 화면에서)"""
    st.divider()
    st.subheader("💾 자동 저장")
    if s.get("user"):
        st.markdown(f"👤 **{html_escape(s.user)}** 님 로그인 중")
        st.caption("능력을 고를 때마다 내 계정에 자동 저장돼요 (가장 최근 기록 하나만 남아요). "
                   "불러오기는 처음 화면에서 할 수 있어요.")
    else:
        st.caption("로그인하지 않아서 저장되지 않아요. 처음 화면에서 로그인하면 자동 저장돼요.")
    if s.get("save_msg"):
        st.info(s.save_msg)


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


def save_record(name, level, endless, account=""):
    entry = {"닉네임": name, "클리어 레벨": level, "무한모드": "O" if endless else "",
             "날짜": datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
             "모드": CLASSIC if is_classic() else DUAL, "계정": account}
    conf = _sheet_conf()
    box = _store()
    with box["board_lock"]:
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


def merge_record(rows, entry):
    """기록 목록에 계정 기록 하나를 반영 (그 계정·모드의 더 낮은 기록은 지움, 이미 같거나 높으면 그대로)"""
    uid, mode = entry["계정"], entry["모드"]
    own = [r for r in rows if r.get("계정") == uid and row_mode(r) == mode]
    if any(r["클리어 레벨"] >= entry["클리어 레벨"] for r in own):
        return rows
    return [r for r in rows if r not in own] + [entry]


def write_account_records(conf, items):
    """계정 기록들을 시트(또는 파일)에 저장. 시트에 있는 기록보다 높을 때만 그 줄을 고치고, 없으면 새 줄을 추가
    items: {(아이디, 모드): 기록} → {(아이디, 모드): 저장 전 최고 라운드 (없었으면 None)}
    st 함수를 쓰지 않아서 백그라운드에서도 실행 가능"""
    box, before = _store(), {}
    with box["board_lock"]:
        if conf is None:
            rows = _fetch_rows(None)
            for (uid, mode), entry in items.items():
                before[(uid, mode)] = max((r["클리어 레벨"] for r in rows
                                           if r.get("계정") == uid and row_mode(r) == mode), default=None)
                rows = merge_record(rows, entry)
            with open(BOARD_FILE, "w", encoding="utf-8") as f:
                json.dump(rows, f, ensure_ascii=False, indent=1)
        else:
            try:
                ws = _sheet(conf)
                vals = ws.get_all_values()
            except Exception:
                box["ws"] = None          # 연결이 오래돼 끊겼으면 한 번 다시 연결해서 시도
                ws = _sheet(conf)
                vals = ws.get_all_values()
            head = vals[0]
            if "계정" not in head:
                raise RuntimeError("리더보드 시트에 '계정' 칸이 없어요")
            cells, adds, drop = [], [], []
            for (uid, mode), entry in items.items():
                own = []                  # (클리어 레벨, 줄 번호)
                for n, v in enumerate(vals[1:], start=2):
                    row = dict(zip(head, v))
                    if row.get("계정") == uid and row_mode(row) == mode:
                        try:
                            own.append((int(row["클리어 레벨"]), n))
                        except (KeyError, ValueError):
                            own.append((0, n))
                top = max(own) if own else None
                before[(uid, mode)] = top[0] if top else None
                if top and top[0] >= entry["클리어 레벨"]:
                    continue
                line = [entry.get(h, "") for h in head]
                if top:
                    cells.append({"range": f"A{top[1]}:{chr(64 + len(line))}{top[1]}", "values": [line]})
                    drop += [n for _, n in own if n != top[1]]
                else:
                    adds.append(line)
            if cells:
                ws.batch_update(cells, value_input_option="RAW")
            if adds:
                ws.append_rows(adds, value_input_option="RAW")
            for n in sorted(drop, reverse=True):   # 아래 줄부터 지워야 위 줄 번호가 안 바뀜
                ws.delete_rows(n)
    return before


def show_record(entry):
    """가지고 있는 목록에 계정 기록을 바로 반영 (리더보드에 곧바로 보이게)"""
    box = _store()
    with box["lock"]:
        box["live_done"][(entry["계정"], entry["모드"])] = (entry, time.time())
        if box["rows"] is not None:
            box["rows"] = merge_record(box["rows"], entry)


def record_entry(uid, mode, level):
    return {"닉네임": clean_name(uid), "클리어 레벨": level, "무한모드": "O",
            "날짜": datetime.now(KST).strftime("%Y-%m-%d %H:%M"), "모드": mode, "계정": uid}


LIVE_GAP = 10                             # 실시간 랭킹을 시트에 저장하는 간격(초): 구글 시트 사용량 제한 때문
LIVE_TRIES = 10                           # 연속으로 이만큼 실패하면 쉼 (다음 기록 갱신 때 다시 시도)


def live_start():
    """실시간 랭킹 저장을 뒤에서 시작 (이미 돌고 있으면 그대로)"""
    box = _store()
    with box["lock"]:
        if box["live_busy"] or not box["live_wait"]:
            return
        box["live_busy"] = True
    threading.Thread(target=live_flush, args=(_sheet_conf(),), daemon=True).start()


def live_flush(conf):
    """기다리는 실시간 기록을 모아서 저장. 더 없으면 끝. st 함수를 쓰지 않음"""
    box, fails = _store(), 0
    while True:
        with box["lock"]:
            take = dict(box["live_wait"])
            if not take or fails >= LIVE_TRIES:
                box["live_busy"] = False
                return
        try:
            write_account_records(conf, take)
            fails = 0
            with box["lock"]:             # 저장하는 동안 더 높은 기록이 들어왔으면 남겨 둠
                for k, e in take.items():
                    if box["live_wait"].get(k) is e:
                        del box["live_wait"][k]
        except Exception:
            fails += 1
        time.sleep(LIVE_GAP * (1 + min(fails, 5)))


def live_record(level):
    """라운드 클리어: 로그인한 사람이 자기 최고기록을 넘었으면 게임이 끝나지 않아도 리더보드를 갱신"""
    if not s.get("user"):
        return
    uid, mode, box = s.user, game_mode(), _store()
    try:
        rows = load_board(wait=False)     # 기다리지 않음: 게임이 멈추지 않게
    except Exception:
        rows = None
    own = [r["클리어 레벨"] for r in rows or [] if r.get("계정") == uid and row_mode(r) == mode]
    if own and level <= max(own):
        return
    live = s.get("live_rec")
    s.live_rec = {"level": level, "known": live["known"] if live else rows is not None,
                  "before": live["before"] if live else max(own, default=None)}
    entry = record_entry(uid, mode, level)
    with box["lock"]:
        box["live_wait"][(uid, mode)] = entry
    show_record(entry)
    live_start()


def live_rank():
    """실시간으로 올라간 내 기록의 지금 순위 (이번 라운드에 갱신하지 않았으면 None)"""
    live = s.get("live_rec")
    rows = _store()["rows"]
    if not (s.get("user") and live and live["known"] and live["level"] == s.level and rows):
        return None
    mode = game_mode()
    return next((i for i, r in enumerate(ranked(board_of(rows, mode)), start=1) if r.get("계정") == s.user and r["클리어 레벨"] == s.level), None)


def auto_record(cleared):
    """로그인한 사람의 게임 종료: 최고기록을 갱신했으면 예전 기록 대신 등록 (플레이 중에 이미 올라갔으면 확인만)"""
    uid, mode, box = s.user, game_mode(), _store()
    key, live = (uid, mode), s.get("live_rec")
    with box["lock"]:
        entry = box["live_wait"].get(key)
    if entry is None or entry["클리어 레벨"] < cleared:
        entry = record_entry(uid, mode, cleared)
    try:
        best = write_account_records(_sheet_conf(), {key: entry})[key]
    except Exception as e:
        if live or cleared > 0:           # 저장할 때 시트의 기록과 비교하므로 낮은 기록이 올라가지는 않음
            with box["lock"]:
                box["live_wait"][key] = entry
            live_start()
        s.auto_rec_msg = "지금은 리더보드에 저장하지 못해서, 뒤에서 자동으로 다시 시도하고 있어요. " + board_error(e)
        return "skip"
    with box["lock"]:
        if box["live_wait"].get(key) is entry:
            del box["live_wait"][key]
    if best is not None and (cleared < best or cleared == best and not (live and live["level"] >= cleared)):
        s.auto_rec_msg = f"👤 {uid}님의 {mode} 최고기록({best}라운드)을 넘지 못해서 리더보드는 그대로예요."
        return "skip"
    show_record(entry)
    old = (live["before"] if live["known"] else None) if live else best
    with box["lock"]:                     # 순위 표시용: 리더보드에 실제로 있는 내 기록
        s.my_record = next((r for r in box["rows"] or [] if r.get("계정") == uid and row_mode(r) == mode), entry)
    s.auto_rec_msg = (f"👤 최고기록 갱신! {cleared}라운드 기록을 {mode} 리더보드에 자동으로 올렸어요"
                      + (f" (예전 기록: {old}라운드)" if old is not None else ""))
    return "done"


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
              "클리어 라운드": r["클리어 레벨"],
              "날짜": r["날짜"]}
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
.lb-side td.n { max-width: 4.6rem; overflow: hidden; text-overflow: ellipsis; }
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
                f'<td class="l">'
                f'{r["클리어 레벨"]}라운드</td></tr>'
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
    """클리어 메시지 뒤에 붙는 골드 보상 문구 (+ 원한으로 줄어든 최대체력)"""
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
.save-side { padding: 0.8rem 0.9rem; border-radius: 14px; background: rgba(96, 125, 139, 0.08);
    border: 1px solid rgba(96, 125, 139, 0.40); backdrop-filter: blur(4px); }
.save-side h4 { margin: 0 0 0.35rem; padding: 0; font-size: 1.05rem; color: #455a64; }
.save-side div { font-size: 0.9rem; font-weight: 700; color: #607d8b; line-height: 1.6; word-break: break-all; }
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
    """게임 화면 왼쪽 빈 공간에 고정되는 나의 골드 (+ 저주·상점·저장 칸)"""
    save_html = (f'<div class="save-side"><h4>💾 저장</h4>'
                 f'<div>{"👤 " + html_escape(s.user) + " (자동 저장)" if s.get("user") else "로그인하면 자동 저장"}'
                 f'</div></div>')
    if is_classic():                          # 클래식 모드: 골드·저주·상점 칸 없음 (저장 칸만)
        st.markdown(GOLD_CSS + f'<div class="left-col">{save_html}</div>', unsafe_allow_html=True)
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
                f'<div class="amt">{s.gold:,}</div></div>{curse_html}{save_html}</div>'
                f'<div class="gold-inline">💰 나의 골드: {s.gold:,}{curse_inline}</div>',
                unsafe_allow_html=True)


def board_screen():
    st.markdown(TITLE_CSS, unsafe_allow_html=True)
    st.markdown('<div class="tt-title" style="font-size:3rem;text-align:left">🏆 리더보드</div>',
                unsafe_allow_html=True)
    st.caption("클리어한 라운드가 높은 순서예요. 같으면 먼저 등록한 기록이 위에 있어요.")
    first = game_mode()
    for mode in (first, CLASSIC if first == DUAL else DUAL):    # 고른 모드 먼저
        st.subheader(f"🏆 {mode} 리더보드")
        show_board(mode)


# ---------------------------------------------------------------- 공지사항 (패치 내역)
# 새 패치는 맨 위에 추가: (날짜, [내용...]) — 최근 → 옛날 순서
NOTICES = [
    ("2027-01-02", [
        "🏅 실시간 랭킹: 로그인하고 내 최고기록을 넘으면, 게임이 끝나지 않아도 라운드를 깰 때마다 리더보드가 바뀜",
        "🆓 마녀 트리에 저주 리롤 제공 노드 3개 추가: 저주 라운드마다 저주 리롤이 최대 3번 무료",
        "🌠 별빛 트리 추가: 강화 능력을 얻으면 최대체력 증가, 능력 리롤과 능력 강화의 가격 할인",
        "🔮 마법 트리 추가: 상대에게 주는 출혈, 화염, 중독의 양과 피해 증가, 상태이상 강화",
        # 버튼을 다시 보이게 하면 이 줄도 살리기
        # "📲 앱 다운로드 추가: 휴대폰 홈 화면에 아이콘을 만들어 바로 게임 접속 (사이드바의 공지사항 아래)",
    ]),
    ("2027-01-01", [
        "📅 출석체크 추가: 매일 PP를 받고, 연속으로 출석하면 연속 일수마다 1%씩 보너스 (로그인 필요)",
        "📜 일일퀘스트 추가: 퀘스트로 MP를 모아 PP 상자를 열 수 있음 (로그인 필요)",
        "🔴 출석체크, 일일퀘스트, 우편함에 받을 것이 있으면 빨간 점으로 표시",
        "📮 우편함 추가: 제작자가 보낸 PP와 메시지를 받을 수 있음 (로그인 필요)",
        "🗝️ 새 고유 유물 18종: 역병 수류탄, 단검 투척, 마법 부여, 쥐 함정, 불꽃 함정, 마법 증폭에 3종씩 추가",
        "🌈 새 초월 유물 6종: 흑사병 테러, 눈덩이 화형, 마법 부여 복제, 대출혈 발생, 대마법 부여 증폭, 마법 부여 집중",
        "😈 새 악마 유물 6종: 악의 역병, 악마의 단검, 악마의 마법 부여, 악마의 쥐, 악마의 불꽃, 악마의 마법 증폭",
        "☠️ 상태이상 9종 추가: 취약, 둔화, 악의 표식, 약화, 손상, 상처, 출혈, 화염, 중독",
        "🔆 새 능력: 역병 수류탄, 단검 투척, 마법 부여, 쥐 함정, 불꽃 함정, 마법 증폭",
        "🔥 점화, 가시 함정, 악마와의 거래 개편",
        "🌌 확장 트리 추가: 사용 능력을 종류별로 하나씩 더 가질 수 있음",
        "🗡️ 스킵 트리 추가: 스킵의 단검으로 낮은 라운드를 즉시 클리어",
    ]),
    ("2026-12-31", [
        "📢 공지사항과 ✉️ 문의하기 추가",
        "🌱 잠재력 강화 화면을 세로 트리로 개편하고, 트리마다 탭 추가 (검은 화면 지원)",
        "🎓 전략적 훈련 트리와 전략적 선택 트리를 전략 트리로 합치고, 새 노드 책략가의 자질 추가",
        "💪 대비 트리의 상시 능력 훈련마다 '더 추가' 노드를 넣고, 최종 노드는 능력을 2개 더 주도록 강화",
        "🎫 상점 트리에 vip 티켓(유물 할인)과 무료 리롤·인심·환영·페이백 상위 노드 추가, 환영 골드 조정(10000 → 5000)",
        "💰 골드 트리에 최종 노드 추가, 상급 보상 증가(1000 → 400)와 상급 약탈 추가 증가(800 → 600) 조정",
        "🧙 마녀 트리에 저주 지각·무료·할인·가격 증가 감소 노드 추가, 기존 저주 할인율 조정",
        "💎 PP 효율 트리 추가: PP 획득량 증가, 잠재력 가격 감소, PP 페이백",
        "🏹 전략 트리에 관통자의 자질과 책략의 되풀이, 대비 트리에 최종 극기 훈련과 최종 절대적 자본 추가",
        "🌟 상점 트리에 리롤 할인·무료 리롤 노드와 황금 리롤(영웅 등급 이상만 등장) 추가",
        "⚔️ 잠재력에 피해량 트리 추가: 최종 피해와 추가피해 증가",
        "💰 잠재력에 골드 트리와 쿨타임 강화 노드 추가",
        "📱 모바일 버전과 자동 로그인(30일) 추가",
    ]),
    ("2026-12-30", [
        "🌱 잠재력 강화 추가: 라운드를 클리어해 모은 포인트로 영구 강화",
        "🔆 새 능력: 위력 집중, 위력 복제, 악마와의 거래",
        "👿 악마 등급 유물과 새 초월 유물 추가",
        "🏅 새 일반 유물: 수리검, 금화, 즉석 도박",
        "🌨️ 눈보라의 배율이 5턴마다 계속 증가 (2배 → 3배 → 4배 ...)",
        "😈 새 저주 추가와 저주 밸런스 조정, 80라운드부터 저주를 라운드마다 2개씩 선택",
        "🛒 상점이 10라운드 이후 5라운드마다 등장",
        "🫀 피의 희생 개편",
        "🐇 고속 모드와 🪫 절약 모드 추가, 렉 감소",
    ]),
    ("2026-12-28", [
        "👤 회원가입과 로그인 추가",
        "💾 자동 저장과 이어하기 추가",
    ]),
    ("2026-12-27", [
        "✨ 초월 등급 유물과 두 능력을 잇는 콜라보 유물 추가",
        "📖 게임 도감 추가",
    ]),
    ("2026-12-26", [
        "🎮 클래식 모드 추가",
    ]),
    ("2026-12-25", [
        "🛒 상점과 유물 추가",
    ]),
    ("2026-12-24", [
        "😈 저주와 💰 골드 추가",
        "🫀 새 능력: 탐욕, 피의 희생, 살기의 축복, 파밍",
        "🕊️ 특별 능력 벼락부자와 정화 추가",
    ]),
    ("2026-12-23", [
        "🏆 리더보드 추가",
    ]),
    ("2026-12-22", [
        "🧊 새 능력: 빙결, 동결",
    ]),
]


def menu_title(text):
    st.markdown(TITLE_CSS, unsafe_allow_html=True)
    st.markdown(f'<div class="tt-title" style="font-size:3rem;text-align:left">{text}</div>', unsafe_allow_html=True)


def notice_screen():
    menu_title("📢 공지사항")
    st.caption("패치 내역이에요. 최근 패치가 위에 있어요.")
    for i, (day, items) in enumerate(NOTICES):
        with st.container(border=True):
            st.markdown(f"#### {day} 패치" + (" 🆕" if i == 0 else "") + "\n" + "\n".join(f"- {x}" for x in items))


# ---------------------------------------------------------------- 문의하기 (로그인한 회원 전용) / 문의 확인 (제작자 전용)
ADMIN_ID = "sanghak"            # 제작자 계정: '문의 확인' 탭이 보임
INQ_SHEET = "inquiries"
INQ_HEADER = ["번호", "아이디", "내용", "날짜", "상태", "답장"]
INQ_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "inquiries.json")
INQ_MAX_LEN = 500               # 문의 한 개의 최대 글자 수
INQ_REPLY_LEN = 1000            # 답장의 최대 글자 수
INQ_MAX_OPEN = 5                # 한 사람이 확인 전 상태로 둘 수 있는 문의 수
INQ_NEW, INQ_SEEN, INQ_CANCEL = "접수", "확인", "취소"


def is_admin():
    return s.get("user") == ADMIN_ID


def inq_ws(conf):
    return _tab_wide(conf, INQ_SHEET, INQ_HEADER)


def inq_rows():
    """모든 문의 줄 [번호, 아이디, 내용, 날짜, 상태, 답장] (오래된 순)"""
    conf = _sheet_conf()
    if conf is not None:
        rows = inq_ws(conf).get_all_values()[1:]
    else:
        try:
            with open(INQ_FILE, encoding="utf-8") as f:
                rows = json.load(f)
        except FileNotFoundError:
            rows = []
    return [(list(r) + [""] * 6)[:6] for r in rows]


def inq_add(text):
    row = [os.urandom(6).hex(), s.user, text, datetime.now(KST).strftime("%Y-%m-%d %H:%M"), INQ_NEW, ""]
    row[0] = "q" + row[0]                     # 시트가 숫자로 바꾸지 않게 글자로 시작
    conf = _sheet_conf()
    if conf is not None:
        inq_ws(conf).append_row(row, value_input_option="RAW")
        return
    rows = inq_rows() + [row]
    with open(INQ_FILE, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False)


def inq_set(qid, state, reply=None):
    """문의 상태 바꾸기 (답장을 주면 함께 저장). 취소는 본인만, 확인·답장은 제작자만. 바꿨으면 True"""
    rows = inq_rows()                         # 다른 사람이 바꿨을 수 있어 바로 읽음
    i = next((i for i, r in enumerate(rows) if r[0] == qid), None)
    if i is None or rows[i][4] == INQ_CANCEL:
        return False
    if not (rows[i][1] == s.get("user") if state == INQ_CANCEL else is_admin()):
        return False
    rows[i][4] = state
    if state == INQ_CANCEL:
        rows[i][2] = rows[i][5] = ""          # 취소한 문의의 내용과 답장은 지움
    elif reply is not None:
        rows[i][5] = reply
    conf = _sheet_conf()
    if conf is not None:
        inq_ws(conf).update(range_name=f"A{i + 2}:F{i + 2}", values=[rows[i]], value_input_option="RAW")
    else:
        with open(INQ_FILE, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False)
    return True


def inq_cached():
    """문의 목록 (화면에 들어올 때와 바뀐 뒤에만 다시 읽음). 못 읽으면 None"""
    if s.get("inq_list") is None:
        try:
            s.inq_list = inq_rows()
        except Exception as e:
            st.error(f"문의 목록을 읽지 못했어요: {e}")
            return None
    return s.inq_list


def inq_do(work, ok, fail):
    """문의 등록·취소·확인을 하고 안내를 남긴 뒤 목록을 새로 읽음"""
    try:
        s.inq_msg = ok if work() is not False else fail
    except Exception as e:
        s.inq_msg = f"처리하지 못했어요: {e}"
    s.inq_list = None
    st.rerun()


def inq_card(r, who=False):
    """문의 하나의 내용 (입력한 글은 꾸밈 없이 글자 그대로 보여줌)"""
    badge = "💬 답장 완료" if r[5] else "✅ 확인됨" if r[4] == INQ_SEEN else "🕓 확인 전"
    text = lambda t: "<br>".join(html_escape(x) for x in t.splitlines())
    st.markdown(f'<div style="font-size:14px;opacity:.75">{"👤 " + html_escape(r[1]) + " · " if who else ""}'
                f'{html_escape(r[3])} · {badge}</div><div style="margin:4px 0 8px;overflow-wrap:anywhere">'
                + text(r[2]) + '</div>'
                + (f'<div style="margin:0 0 10px;padding:8px 12px;border-left:4px solid #1E88E5;border-radius:6px;'
                   f'background:rgba(30,136,229,.12);overflow-wrap:anywhere"><b>💬 제작자의 답장</b><br>{text(r[5])}</div>'
                   if r[5] else ""), unsafe_allow_html=True)


def inq_reply_form(r):
    """제작자: 답장 쓰기 / 고치기"""
    with st.form(f"inq_form_{r[0]}", border=False):
        reply = st.text_area("답장", value=r[5], max_chars=INQ_REPLY_LEN, height=100, key=f"inq_reply_{r[0]}",
                             placeholder=f"{r[1]}님에게 보낼 답장을 적어 주세요")
        ok = st.form_submit_button("💬 답장 고치기" if r[5] else "💬 답장 보내기", type="primary")
    if ok:
        reply = (reply or "").strip()
        if not reply:
            s.inq_msg = "답장 내용을 입력해 주세요."
            st.rerun()
        inq_do(lambda: inq_set(r[0], INQ_SEEN, reply), f"💬 {r[1]}님에게 답장을 보냈어요.", "이미 취소된 문의예요.")


def inquiry_screen():
    menu_title("✉️ 문의하기")
    if not s.get("user"):
        st.warning("로그인한 회원만 문의할 수 있어요.")
        if st.button("👤 로그인 / 회원가입", key="inq_login", type="primary", use_container_width=True):
            s.screen, s.acct_msg = "account", None
            st.rerun()
        return
    st.caption("등록한 문의는 나와 제작자만 볼 수 있어요. 비밀번호 같은 개인정보는 적지 마세요.")
    if s.get("inq_msg"):
        st.info(s.inq_msg)
    rows = inq_cached()
    if rows is None:
        return
    mine = [r for r in rows if r[1] == s.user and r[4] != INQ_CANCEL]
    with st.form("inq_form", clear_on_submit=True):
        text = st.text_area("문의 내용", max_chars=INQ_MAX_LEN, height=140, key="inq_text",
                            placeholder="버그, 건의할 점 등을 적어 주세요")
        ok = st.form_submit_button("문의 등록", type="primary", use_container_width=True)
    if ok:
        text = (text or "").strip()
        if not text:
            s.inq_msg = "문의 내용을 입력해 주세요."
            st.rerun()
        if sum(r[4] != INQ_SEEN for r in mine) >= INQ_MAX_OPEN:
            s.inq_msg = f"확인 전인 문의는 {INQ_MAX_OPEN}개까지 등록할 수 있어요."
            st.rerun()
        inq_do(lambda: inq_add(text), "✉️ 문의를 등록했어요.", "")
    st.subheader(f"내 문의 ({len(mine)})")
    if not mine:
        st.caption("등록한 문의가 없어요.")
    for r in reversed(mine):                  # 최근 문의가 위
        with st.container(border=True):
            inq_card(r)
            if st.button("문의 취소", key=f"inq_cancel_{r[0]}"):
                inq_do(lambda: inq_set(r[0], INQ_CANCEL), "문의를 취소했어요.", "이미 취소된 문의예요.")


def inquiry_admin_screen():
    if not is_admin():                        # 버튼이 안 보이는 것과 별개로 화면에서도 확인
        s.screen = "title"
        st.rerun()
    menu_title("📬 문의 확인")
    if s.get("inq_msg"):
        st.info(s.inq_msg)
    if st.button("🔄 새로고침", key="inq_reload", use_container_width=True):
        s.inq_list, s.inq_msg = None, None
        st.rerun()
    rows = inq_cached()
    if rows is None:
        return
    for title, state in (("🕓 확인 전", INQ_NEW), ("✅ 확인한 문의", INQ_SEEN)):
        part = [r for r in reversed(rows) if r[4] == state]
        st.subheader(f"{title} ({len(part)})")
        if not part:
            st.caption("문의가 없어요.")
        for r in part:
            with st.container(border=True):
                inq_card(r, who=True)
                if state == INQ_NEW:
                    inq_reply_form(r)
                else:
                    with st.expander("✏️ 답장 고치기" if r[5] else "💬 답장 쓰기"):
                        inq_reply_form(r)
                if state == INQ_NEW and st.button("✅ 확인 완료", key=f"inq_seen_{r[0]}"):
                    inq_do(lambda: inq_set(r[0], INQ_SEEN), "확인 완료로 바꿨어요.", "이미 취소된 문의예요.")


# ---------------------------------------------------------------- 유저 관리 (제작자 전용)
def adm_load():
    """모든 회원의 정보 (비밀번호 관련 값은 꺼내지 않음)"""
    conf = _sheet_conf()
    if conf is not None:
        users = [((list(r) + [""] * 8)[0], *(list(r) + [""] * 8)[3:8])
                 for r in _tab_wide(conf, USER_SHEET, USER_HEADER).get_all_values()[1:]]
        pots = {r[0]: r[1] for r in _tab(conf, POT_SHEET, POT_HEADER).get_all_values()[1:] if len(r) > 1}
    else:
        def read(path):
            try:
                with open(path, encoding="utf-8") as f:
                    return json.load(f)
            except FileNotFoundError:
                return {}
        users = [(k, u.get("date", ""), u.get("last", ""), u.get("play", 0), u.get("seen", ""),
                  u.get("clear", "")) for k, u in read(USER_FILE).items()]
        pots = read(POT_FILE)
    if _web_conf():                           # 새 웹과 함께 쓰는 중: PP는 서버 기록으로, 새 웹에서만 가입한 회원도 보여줌
        web, have = web_call("all", {}), {u[0] for u in users}
        pots.update({k: json.dumps(v) for k, v in web["pots"].items()})
        users += [(u["id"], u["joined"], "", 0, "", "") for u in web["users"] if u["id"] not in have]
    best = {}                                 # 리더보드의 듀얼 최고기록
    for r in _fetch_rows(conf):
        if r["계정"] and row_mode(r) == DUAL:
            best[r["계정"]] = max(best.get(r["계정"], 0), r["클리어 레벨"])
    wait = dict(_store().get("play_wait", {}))   # 아직 시트에 더하지 않은 플레이 시간
    att = day_rows(conf)                      # 출석체크 기록
    now_seen = dict(_store().get("play_seen", {}))
    now_clear = dict(_store().get("play_clear", {}))
    out = []
    for uid, joined, last, play, seen, clear in users:
        if not uid:
            continue
        try:
            pot = pot_parse(pots.get(uid))
        except Exception:                     # 기록이 깨진 회원이 있어도 나머지는 보여줌
            pot = pot_parse(None)
        runs = [int(x) for x in pot["runs"].values()]
        try:
            d = day_parse(att.get(uid, (0, ""))[1])
        except Exception:
            d = day_parse("")
        streak = d["streak"] if d["last"] in (day_str(), day_str(1)) else 0   # 어제도 오늘도 안 했으면 끊김
        recent = now_clear.get(uid) or play_num(clear) or (runs[-1] if runs else 0)   # 기록 전이면 마지막으로 끝낸 판
        out.append({"아이디": uid, "가입 날짜": joined or "-", "마지막 로그인": last or "-",
                    "마지막 플레이": now_seen.get(uid) or seen or "-",
                    "플레이 시간(분)": (play_num(play) + int(wait.get(uid, 0))) // 60,
                    "최고 라운드": max([best.get(uid, 0), recent] + runs), "가장 최근 클리어": recent,
                    "출석 일수": d["n"], "연속 출석": streak, "오늘 출석": "✅" if d["last"] == d["day"] else "-",
                    "총 PP 획득량": pot["total"], "보유 PP": pot["snp"]})
    return out


ADM_ALL = "@all"                # 유저 관리: '모든 유저' (아이디는 @로 시작할 수 없어서 겹치지 않음)


def adm_grant(uid, n, text=""):
    """회원(또는 모든 회원)의 우편함으로 PP 보내기 (제작자만) → 보낸 사람 수"""
    if not is_admin():
        raise PermissionError("제작자만 할 수 있어요")
    if n <= 0:
        raise ValueError("PP 값이 올바르지 않아요")
    if uid == ADM_ALL:
        to = [u["아이디"] for u in adm_load()]   # 방금 가입한 회원까지 바로 읽음
    else:
        to = [uid] if _user_row(uid) is not None else []
    if not to:
        raise ValueError("받을 회원이 없어요")
    mail_send(to, n, text)
    return len(to)


# ---------------------------------------------------------------- 우편함 (로그인한 회원 전용)
MAIL_SHEET = "mails"
MAIL_HEADER = ["번호", "아이디", "PP", "메시지", "날짜", "상태"]
MAIL_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mails.json")
MAIL_MAX_LEN = 300              # 메시지의 최대 글자 수
MAIL_TTL = 60                   # 우편 목록을 다시 읽는 간격(초). 서버 전체가 함께 씀
MAIL_KEEP = 20                  # 받은 우편은 최근 20개까지 보여줌
MAIL_NEW, MAIL_DONE = "받기 전", "받음"


def mail_lock():
    return _store().setdefault("mail_lock", threading.Lock())


def mail_rows():
    """모든 우편 [번호, 아이디, PP, 메시지, 날짜, 상태] (오래된 순)"""
    conf = _sheet_conf()
    if conf is not None:
        rows = _tab_wide(conf, MAIL_SHEET, MAIL_HEADER).get_all_values()[1:]
    else:
        try:
            with open(MAIL_FILE, encoding="utf-8") as f:
                rows = json.load(f)
        except FileNotFoundError:
            rows = []
    return [(list(r) + [""] * 6)[:6] for r in rows]


def mail_write(rows):
    """파일에 저장 (시트를 쓰지 않을 때)"""
    with open(MAIL_FILE, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False)


def mail_cached():
    """우편 목록 (MAIL_TTL초 동안은 다시 읽지 않음)"""
    box = _store()
    if time.time() - box.get("mail_t", 0) >= MAIL_TTL:
        box["mail_t"] = time.time()
        try:
            box["mail_rows"], box["mail_err"] = mail_rows(), None
        except Exception as e:
            box["mail_err"] = e               # 잠시 뒤(MAIL_TTL)에 다시 읽음
    if box.get("mail_err"):
        raise box["mail_err"]
    return box["mail_rows"]


def mail_mine():
    """(받기 전 우편, 받은 우편) 최근 것부터"""
    mine = [r for r in reversed(mail_cached()) if r[1] == s.get("user")]
    return [r for r in mine if r[5] == MAIL_NEW], [r for r in mine if r[5] == MAIL_DONE]


def mail_count():
    """사이드바에 보여줄 받기 전 우편 수 (못 읽으면 0)"""
    if not s.get("user"):
        return 0
    try:
        return len(mail_mine()[0])
    except Exception:
        return 0


def mail_send(to, n, text):
    now = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    rows = [["m" + os.urandom(6).hex(), u, str(n), text, now, MAIL_NEW] for u in to]
    conf = _sheet_conf()
    with mail_lock():
        if conf is not None:
            _tab_wide(conf, MAIL_SHEET, MAIL_HEADER).append_rows(rows, value_input_option="RAW")
        else:
            mail_write(mail_rows() + rows)
    _store()["mail_t"] = 0


def mail_mark(idx, state):
    """우편 목록의 idx번째 줄들의 상태 바꾸기"""
    conf = _sheet_conf()
    if conf is not None:
        _tab_wide(conf, MAIL_SHEET, MAIL_HEADER).batch_update(
            [{"range": f"F{i + 2}", "values": [[state]]} for i in idx], value_input_option="RAW")
    else:
        rows = mail_rows()
        for i in idx:
            rows[i][5] = state
        mail_write(rows)


def mail_claim(ids):
    """내 우편 받기 → 받은 PP. 먼저 '받음'으로 바꾼 다음 PP를 더해서 두 번 받을 수 없게 함"""
    with mail_lock():                         # 창을 두 개 열고 동시에 눌러도 한 번만
        rows = mail_rows()
        idx = [i for i, r in enumerate(rows) if r[0] in ids and r[1] == s.user and r[5] == MAIL_NEW]
        total = sum(play_num(rows[i][2]) for i in idx)
        if not idx:
            _store()["mail_t"] = 0
            return 0
        mail_mark(idx, MAIL_DONE)
        try:
            pot = pot_load(s.user)            # 다른 창에서 바뀌었을 수 있어 바로 읽음
            pot["snp"] += total
            pot["total"] += total
            pot_save(s.user, pot)
        except Exception:
            mail_mark(idx, MAIL_NEW)          # PP를 더하지 못했으면 되돌림
            raise
        finally:
            _store()["mail_t"] = 0
    return total


def mail_get(ids):
    """받기 버튼: 우편을 받고 안내를 남김"""
    try:
        n = mail_claim(ids)
        s.mail_msg = f"💎 {n:,} PP를 받았어요! (보유 PP {s.pot['snp']:,})" if n else "이미 받은 우편이에요."
    except Exception as e:
        s.mail_msg = f"받지 못했어요. 잠시 뒤에 다시 눌러 주세요: {e}"
    st.rerun()


def mail_card(r):
    """우편 하나의 내용 (메시지는 꾸밈 없이 글자 그대로 보여줌)"""
    text = "<br>".join(html_escape(x) for x in r[3].splitlines()) or "제작자가 PP를 보냈어요."
    st.markdown(f'<div style="font-size:14px;opacity:.75">{html_escape(r[4])} · {"✅ 받음" if r[5] == MAIL_DONE else "🎁 받기 전"}</div>'
                f'<div style="margin:4px 0 6px;overflow-wrap:anywhere">{text}</div>'
                f'<div style="margin-bottom:10px"><b>💎 {play_num(r[2]):,} PP</b></div>', unsafe_allow_html=True)


def mail_screen():
    menu_title("📮 우편함")
    if not s.get("user"):
        st.warning("로그인한 회원만 우편을 받을 수 있어요.")
        if st.button("👤 로그인 / 회원가입", key="mail_login", type="primary", use_container_width=True):
            s.screen, s.acct_msg = "account", None
            st.rerun()
        return
    st.caption("제작자가 보낸 우편이에요. 받기를 누르면 PP가 들어와요.")
    if s.get("mail_msg"):
        st.info(s.mail_msg)
    if st.button("🔄 새로고침", key="mail_reload", use_container_width=True):
        s.mail_msg = None
        _store()["mail_t"] = 0
        st.rerun()
    try:
        new, done = mail_mine()
    except Exception as e:
        st.error(f"우편을 읽지 못했어요: {e}")
        return
    st.subheader(f"🎁 받기 전 ({len(new)})")
    if not new:
        st.caption("새 우편이 없어요.")
    if len(new) > 1 and st.button(f"💎 모두 받기 ({sum(play_num(r[2]) for r in new):,} PP)", key="mail_all",
                                  type="primary", use_container_width=True):
        mail_get([r[0] for r in new])
    for r in new:
        with st.container(border=True):
            mail_card(r)
            if st.button("받기", key=f"mail_get_{r[0]}", type="primary", use_container_width=True):
                mail_get([r[0]])
    if done:
        st.subheader("✅ 받은 우편" + (f" (최근 {MAIL_KEEP}개)" if len(done) > MAIL_KEEP else f" ({len(done)})"))
        for r in done[:MAIL_KEEP]:
            with st.container(border=True):
                mail_card(r)


# ---------------------------------------------------------------- 출석체크 · 일일퀘스트 (로그인한 회원 전용, 한국 시간 0시 초기화)
# 진행도는 서버에 모아 뒀다가 1분마다 모든 회원 몫을 한 번에 저장. 보상을 받을 때만 바로 저장
DAY_SHEET = "daily"
DAY_HEADER = ["아이디", "데이터", "날짜"]
DAY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "daily.json")
DAY_TTL = 60                    # 다시 읽는 간격(초). 서버 전체가 함께 씀
DAY_FLUSH = 60                  # 퀘스트 진행도를 저장하는 간격(초)
ATT_BASE = (1000, 2000, 3000, 4000, 5000, 6000, 10000)   # 1~7일차 보상. 8~14일차 x2, 15~21일차 x3, 22~28일차 x4
ATT_DAYS = 28                   # 출석판 한 장의 칸 수 (다 채우면 다음 출석부터 새 출석판)
ATT_ICONS = ("❄️", "☃️", "🧊", "🧤", "🛷", "💎", "🎁")
QUESTS = (   # (세는 값, 아이콘, 이름, 목표, MP)
    ("att", "📅", "출석하기", 1, 10),
    ("play", "❄️", "듀얼 모드 플레이하기", 1, 10),
    ("clear", "🏁", "듀얼 모드 누적 10라운드 클리어하기", 10, 20),
    ("clear", "🏁", "듀얼 모드 누적 20라운드 클리어하기", 20, 30),
    ("clear", "🏁", "듀얼 모드 누적 30라운드 클리어하기", 30, 30),
    ("node", "🌱", "잠재력 강화하기", 1, 20),
    ("dead", "💀", "사망하기", 1, 10),
    ("r50", "🏔️", "듀얼 모드에서 50라운드 이상 클리어하기", 1, 20),
)
MP_REWARDS = ((20, 1000), (40, 3000), (60, 5000), (80, 10000), (100, 15000))   # (MP, 받는 PP)


def day_str(ago=0):
    return (datetime.now(KST) - timedelta(days=ago)).strftime("%Y-%m-%d")


def day_left():
    """초기화(한국 시간 0시)까지 남은 시간"""
    now = datetime.now(KST)
    m = 24 * 60 - now.hour * 60 - now.minute
    return f"{m // 60}시간 {m % 60}분" if m >= 60 else f"{m}분"


def day_lock():
    return _store().setdefault("day_lock", threading.Lock())


def day_parse(raw):
    """n: 지금까지 출석한 날 수, last: 마지막 출석 날짜, streak: 연속 출석 일수,
    day: 아래 기록의 날짜, cnt: 그날의 퀘스트 진행도, got: 그날 받은 MP 보상 (날짜가 바뀌면 비움)"""
    d = json.loads(raw) if raw else {}
    d = {"n": int(d.get("n", 0)), "last": d.get("last", ""), "streak": int(d.get("streak", 0)),
         "day": d.get("day", ""), "cnt": dict(d.get("cnt", {})), "got": list(d.get("got", []))}
    if d["day"] != day_str():
        d.update(day=day_str(), cnt={}, got=[])
    return d


def day_merge(d, add):
    if add and add["day"] == d["day"]:
        for k, v in add["cnt"].items():
            d["cnt"][k] = d["cnt"].get(k, 0) + v
    return d


def day_rows(conf):
    """모든 회원의 기록 {아이디: (줄 번호, 글자)}"""
    if conf is not None:
        rows = _tab_wide(conf, DAY_SHEET, DAY_HEADER).get_all_values()
        return {r[0]: (i, r[1]) for i, r in enumerate(rows, 1) if i > 1 and len(r) > 1 and r[0]}
    try:
        with open(DAY_FILE, encoding="utf-8") as f:
            return {k: (0, v) for k, v in json.load(f).items()}
    except FileNotFoundError:
        return {}


def day_write(conf, rows, new):
    """바뀐 회원들만 저장. rows: 방금 읽은 day_rows, new: {아이디: 기록}. 화면용 보관함도 고침"""
    raws = {u: json.dumps(d, ensure_ascii=False, separators=(",", ":")) for u, d in new.items()}
    now = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    if conf is not None:
        ws = _tab_wide(conf, DAY_SHEET, DAY_HEADER)
        old = [{"range": f"B{rows[u][0]}:C{rows[u][0]}", "values": [[raw, now]]} for u, raw in raws.items() if u in rows]
        add = [[u, raw, now] for u, raw in raws.items() if u not in rows]
        if old:
            ws.batch_update(old, value_input_option="RAW")
        if add:
            ws.append_rows(add, value_input_option="RAW")
    else:
        with open(DAY_FILE, "w", encoding="utf-8") as f:
            json.dump({**{u: v[1] for u, v in rows.items()}, **raws}, f, ensure_ascii=False)
    _store()["day_raw"] = {**{u: v[1] for u, v in rows.items()}, **raws}
    _store()["day_err"] = None


def day_add(**cnt):
    """퀘스트 진행: day_add(clear=1). 서버에만 적어 두고 저장은 day_tick이 함"""
    if not s.get("user"):
        return
    box, today = _store(), day_str()
    with box["lock"]:
        wait = box.setdefault("day_wait", {})
        if wait.get(s.user, {}).get("day") != today:
            wait[s.user] = {"day": today, "cnt": {}}
        c = wait[s.user]["cnt"]
        for k, v in cnt.items():
            c[k] = c.get(k, 0) + v


def day_played():
    """듀얼 모드에서 눈덩이를 던짐 (하루에 한 번만 셈)"""
    if s.get("user") and not is_classic() and s.get("day_played_on") != (s.user, day_str()):
        s.day_played_on = (s.user, day_str())
        day_add(play=1)


def day_taken(take):
    """저장이 끝난 진행도를 대기 목록에서 뺌"""
    box = _store()
    with box["lock"]:
        wait = box.setdefault("day_wait", {})
        for u, add in take.items():
            cur = wait.get(u)
            if not cur or cur["day"] != add["day"]:
                continue
            for k, v in add["cnt"].items():
                cur["cnt"][k] = cur["cnt"].get(k, 0) - v
            if not any(cur["cnt"].values()):
                del wait[u]


def day_waiting(uid=None):
    """대기 중인 진행도의 복사본"""
    box = _store()
    with box["lock"]:
        return {u: {"day": a["day"], "cnt": dict(a["cnt"])} for u, a in box.get("day_wait", {}).items() if uid in (None, u)}


def day_tick():
    """대기 중인 진행도가 있으면 1분에 한 번만 뒤에서 저장 (게임 화면을 떠나면 조금 일찍)"""
    box, now = _store(), time.time()
    with box["lock"]:
        go = bool(box.get("day_wait")) and not box.get("day_busy") \
            and now - box.get("day_t", 0) >= (DAY_FLUSH if s.screen == "game" else 5)
        if go:
            box["day_busy"] = True
    if go:
        threading.Thread(target=day_flush, args=(_sheet_conf(),), daemon=True).start()


def day_flush(conf):
    """대기 중인 진행도를 저장. st 함수를 쓰지 않음. 실패하면 그대로 남아서 다음에 다시"""
    box = _store()
    try:
        with day_lock():
            take, rows = day_waiting(), day_rows(conf)
            new = {u: day_merge(day_parse(rows.get(u, (0, ""))[1]), a) for u, a in take.items()}
            if new:
                day_write(conf, rows, new)
            day_taken(take)
    except Exception:
        pass
    finally:
        box["day_t"], box["day_busy"] = time.time(), False


def day_my(read=True):
    """지금 회원의 기록 (대기 중인 진행도까지 더함). read=False: 시트를 읽지 않고 보관된 것만 (없으면 None)"""
    box = _store()
    if read and time.time() - box.get("day_read", 0) >= DAY_TTL:
        box["day_read"] = time.time()
        try:
            with day_lock():
                box["day_raw"], box["day_err"] = {u: v[1] for u, v in day_rows(_sheet_conf()).items()}, None
        except Exception as e:
            box["day_err"] = e
    if read and box.get("day_err"):
        raise box["day_err"]
    if box.get("day_raw") is None or not s.get("user"):
        return None
    return day_merge(day_parse(box["day_raw"].get(s.user)), day_waiting(s.user).get(s.user))


def quest_n(d, k):
    """퀘스트의 지금 진행도"""
    return int(d["last"] == d["day"]) if k == "att" else d["cnt"].get(k, 0)


def quest_mp(d):
    return sum(mp for k, _, _, goal, mp in QUESTS if quest_n(d, k) >= goal)


def quest_ready(d):
    """받을 수 있는 MP 보상 [(MP, PP)]"""
    return [(m, pp) for m, pp in MP_REWARDS if quest_mp(d) >= m and m not in d["got"]]


def att_reward(pos):
    """출석판 pos번째 칸(1~28)의 보상"""
    return ATT_BASE[(pos - 1) % 7] * ((pos - 1) // 7 + 1)


def att_next(d):
    """오늘 출석하면: (칸 번호, 연속 일수, 기본 보상, 연속 보너스). 2일 연속부터 연속 일수만큼 %"""
    pos = d["n"] % ATT_DAYS + 1
    streak = d["streak"] + 1 if d["last"] == day_str(1) else 1
    base = att_reward(pos)
    return pos, streak, base, base * streak // 100 if streak >= 2 else 0


def pp_add(n):
    """내 PP 더하기 (바로 저장)"""
    with mail_lock():
        pot = pot_load(s.user)                # 다른 창에서 바뀌었을 수 있어 바로 읽음
        pot["snp"] += n
        pot["total"] += n
        pot_save(s.user, pot)


def day_claim(kind):
    """출석체크(att) 또는 MP 보상(quest) 받기 → 안내 글. 먼저 '받음'으로 저장한 다음 PP를 더함"""
    conf = _sheet_conf()
    with day_lock():
        take, rows = day_waiting(s.user), day_rows(conf)
        d = day_merge(day_parse(rows.get(s.user, (0, ""))[1]), take.get(s.user))
        before = json.loads(json.dumps(d))
        if kind == "att":
            if d["last"] == d["day"]:
                msg, total = "오늘은 이미 출석했어요. 내일 또 만나요!", 0
            else:
                pos, streak, base, bonus = att_next(d)
                d.update(n=d["n"] + 1, last=d["day"], streak=streak)
                total = base + bonus
                msg = (f"🎉 {pos}일차 출석 완료! 💎 {total:,} PP를 받았어요!"
                       + (f"  \n🔥 {streak}일 연속! {streak}% 보너스! (+{bonus:,} PP)" if bonus else ""))
        else:
            got = quest_ready(d)
            total = sum(pp for _, pp in got)
            d["got"] += [m for m, _ in got]
            msg = f"🎁 💎 {total:,} PP를 받았어요!" if got else "받을 수 있는 보상이 없어요."
        if total:
            day_write(conf, rows, {s.user: d})
            try:
                pp_add(total)
            except Exception:                 # PP를 더하지 못했으면 되돌림
                day_write(conf, day_rows(conf), {s.user: before})
                day_taken(take)
                raise
            day_taken(take)
    return msg


def day_get(kind):
    """받기 버튼"""
    try:
        s.day_msg = day_claim(kind)
    except Exception as e:
        s.day_msg = f"받지 못했어요. 잠시 뒤에 다시 눌러 주세요: {e}"
    st.rerun()


def red_dots(read=True):
    """받을 것이 있는 버튼들 {버튼 key}. read=False: 게임 중에는 시트를 읽지 않음"""
    out = set()
    if not s.get("user"):
        return out
    try:
        d = day_my(read)
        if d and d["last"] != d["day"]:
            out.add("side_att")
        if d and quest_ready(d):
            out.add("side_quest")
    except Exception:
        pass
    rows = _store().get("mail_rows") or []
    if mail_count() if read else any(r[1] == s.user and r[5] == MAIL_NEW for r in rows):
        out.add("side_mail")
    return out


def red_dot_css(keys):
    """버튼 오른쪽 위의 빨간 점. 하나라도 있으면 접힌 사이드바를 여는 버튼과 게임 중의 '처음 화면' 버튼에도"""
    if not keys:
        return
    spots = [f".st-key-{k} button" for k in sorted(keys)]
    spots += [".st-key-go_title button", '[data-testid="stExpandSidebarButton"]']
    st.html("<style>" + ", ".join(spots) + " { position: relative; overflow: visible; }\n"
            + ", ".join(x + "::after" for x in spots)
            + ' { content: ""; position: absolute; top: -5px; right: -5px; width: 13px; height: 13px; box-sizing: border-box;'
              ' border-radius: 50%; background: #F44336; border: 2px solid #fff; box-shadow: 0 1px 3px rgba(0,0,0,.35);'
              ' z-index: 5; }</style>')


def need_login(key, text):
    """로그인 안내. 로그인했으면 False"""
    if s.get("user"):
        return False
    st.warning(text)
    if st.button("👤 로그인 / 회원가입", key=key, type="primary", use_container_width=True):
        s.screen, s.acct_msg = "account", None
        st.rerun()
    return True


def day_open():
    """화면에 들어온 회원의 기록 (못 읽으면 None)"""
    if s.get("day_msg"):
        st.success(s.day_msg)
    try:
        return day_my()
    except Exception as e:
        st.error(f"기록을 읽지 못했어요: {e}")
        return None


ATT_CSS = """<style>
.at { margin: 8px 0 10px; border-radius: 18px; overflow: hidden; border: 4px solid #1E88E5; background: linear-gradient(#CFE9FF, #EAF6FF); color: #12263F;
      box-shadow: 0 6px 18px rgba(18,38,63,.18); word-break: keep-all; }
.at-h { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 2px 14px; padding: 12px 18px;
        background: linear-gradient(90deg, #1565C0, #42A5F5); color: #fff; }
.at-h b { font-family: 'Black Han Sans', sans-serif; font-weight: 400; font-size: 1.9rem; line-height: 1.2; }
.at-h span { font-size: .9rem; font-weight: 700; }
.at-g { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 7px; padding: 12px; }
.at-c { position: relative; aspect-ratio: 1 / 1.08; border-radius: 10px; border: 3px solid #90CAF9; background: #fff; overflow: hidden;
        display: flex; flex-direction: column; align-items: center; justify-content: center; }
.at-c .n { position: absolute; left: 6px; top: 2px; font-weight: 900; font-size: .95rem; color: #1565C0; }
.at-c .x { position: absolute; right: 0; top: 0; padding: 0 6px 1px; border-bottom-left-radius: 9px; font-weight: 800; font-size: .74rem;
           background: #BBDEFB; color: #0D47A1; }
.at-c .i { font-size: 1.9rem; line-height: 1; margin-top: 14px; }
.at-c .p { margin-top: 6px; font-weight: 900; font-size: .88rem; line-height: 1.1; white-space: nowrap; }
.at-c.w { border-color: #FFB74D; background: #FFF8E1; } .at-c.w .x { background: #FFE0B2; color: #BF360C; }
.at-c.z { border-color: #BA68C8; background: linear-gradient(135deg, #F3E5F5, #FFF8E1); } .at-c.z .x { background: #E1BEE7; color: #4A148C; }
.at-c.t { border-color: #F44336; box-shadow: 0 0 0 3px rgba(244,67,54,.30); }
.at-c.d { background: #E3EAF0; border-color: #B0BEC5; } .at-c.d .i, .at-c.d .p, .at-c.d .x { opacity: .5; }
.at-c svg { position: absolute; inset: 14% 10% 10%; width: 80%; height: 76%; filter: drop-shadow(0 2px 2px rgba(0,0,0,.25)); }
@media (max-width: 640px) { .at-g { gap: 4px; padding: 7px; } .at-c { border-width: 2px; border-radius: 8px; }
  .at-h b { font-size: 1.4rem; } .at-c .n { font-size: .7rem; left: 3px; top: 0; } .at-c .x { font-size: .56rem; padding: 0 3px; }
  .at-c .i { font-size: 1.1rem; margin-top: 9px; } .at-c .p { font-size: .58rem; margin-top: 3px; } .at-c .p i { display: none; } }
.at-c .p i { font-style: normal; }
</style>"""
ATT_CHECK = ('<svg viewBox="0 0 64 56" preserveAspectRatio="xMidYMid meet"><path d="M8 30 L25 46 L57 10" fill="none" stroke="#fff" '
             'stroke-width="17" stroke-linecap="round" stroke-linejoin="round"/><path d="M8 30 L25 46 L57 10" fill="none" '
             'stroke="#E53935" stroke-width="10.5" stroke-linecap="round" stroke-linejoin="round"/></svg>')


def att_screen():
    menu_title("📅 출석체크")
    if need_login("day_login_a", "로그인한 회원만 출석체크를 할 수 있어요."):
        return
    d = day_open()
    if d is None:
        return
    today = d["last"] == d["day"]
    done = (d["n"] - 1) % ATT_DAYS + 1 if today else d["n"] % ATT_DAYS    # 이 출석판에서 체크된 칸 수
    pos, streak, base, bonus = att_next(d)
    cells = ""
    for i in range(1, ATT_DAYS + 1):
        cls = ("d" if i <= done else "t" if i == done + 1 and not today else "") + (" z" if i == ATT_DAYS else " w" if i % 7 == 0 else "")
        cells += (f'<div class="at-c {cls}"><span class="n">{i}</span><span class="x">x{(i - 1) // 7 + 1}</span>'
                  f'<div class="i">{"👑" if i == ATT_DAYS else ATT_ICONS[(i - 1) % 7]}</div>'
                  f'<div class="p">{att_reward(i):,}<i> PP</i></div>{ATT_CHECK if i <= done else ""}</div>')
    now = d["streak"] if today else streak
    st.markdown(ATT_CSS + f'<div class="at"><div class="at-h"><b>⛄ 눈사람 출석부</b>'
                f'<span>{f"🔥 {now}일 연속! {now}% 보너스! · " if now >= 2 else ""}초기화까지 {day_left()}</span></div>'
                f'<div class="at-g">{cells}</div></div>', unsafe_allow_html=True)
    if today:
        st.button("✅ 오늘 출석 완료", key="day_att_done", disabled=True, use_container_width=True)
    elif st.button(f"📅 출석체크 ({pos}일차 · {base + bonus:,} PP)", key="day_att", type="primary", use_container_width=True):
        day_get("att")
    st.caption("매일 한국 시간 0시에 새로 출석할 수 있어요. 2일 연속 출석부터 연속 일수마다 보상이 1%씩 늘어나요. "
               "하루를 빠지면 연속 일수는 다시 1부터 세지만, 출석판은 이어져요.")


QUEST_CSS = """<style>
.dq { margin: 8px 0 10px; border-radius: 16px; background: linear-gradient(#12324F, #0B1C2E); color: #fff; padding: 16px 20px; word-break: keep-all; }
.dq-h { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 2px 12px; font-weight: 800; font-size: 1.1rem; }
.dq-h span { font-weight: 600; font-size: .9rem; opacity: .85; }
.dq-b { position: relative; margin: 6px 26px 10px 4px; padding-top: 82px; }
.dq-b .bar { height: 14px; border-radius: 7px; background: #05101B; overflow: hidden; }
.dq-b .bar i { display: block; height: 100%; background: linear-gradient(90deg, #29B6F6, #4DD0E1); }
.dq-k { position: absolute; top: 0; width: 74px; margin-left: -37px; text-align: center; }
.dq-k .pp { font-size: .8rem; font-weight: 800; color: #FFE082; white-space: nowrap; line-height: 1.3; }
.dq-k svg { display: block; margin: 2px auto 0; width: 50px; height: 48px; }
.dq-k .m { display: inline-block; margin-top: 7px; min-width: 32px; padding: 0 4px; border-radius: 99px; line-height: 27px; font-size: .88rem;
           font-weight: 900; background: #FFCA28; color: #3E2723; position: relative; z-index: 1; }
.dq-k.no .m { background: #78909C; color: #fff; } .dq-k.no svg { filter: saturate(.25) brightness(.8); }
.dq-k.go svg { animation: dq-go .9s ease-in-out infinite; } .dq-k.old { opacity: .6; }
.dq-k.go::after { content: ""; position: absolute; right: 8px; top: 20px; width: 12px; height: 12px; border-radius: 50%;
                  background: #F44336; border: 2px solid #fff; }
@keyframes dq-go { 50% { transform: translateY(-4px) rotate(-3deg); } }
.dq-l { display: flex; flex-direction: column; gap: 8px; margin-top: 10px; }
.dq-q { display: flex; align-items: center; gap: 14px; background: rgba(255,255,255,.07); border-radius: 10px; padding: 9px 14px; }
.dq-q .ic { position: relative; flex: 0 0 46px; height: 46px; border-radius: 12px; background: #1E4A70; text-align: center; line-height: 42px; font-size: 1.45rem; }
.dq-q .ic b { position: absolute; right: -7px; bottom: -6px; padding: 0 5px; border-radius: 6px; background: #0288D1; font-size: .68rem; line-height: 17px; }
.dq-q .bd { flex: 1; min-width: 0; } .dq-q .tx { display: flex; justify-content: space-between; gap: 10px; font-weight: 700; }
.dq-q .tx span { white-space: nowrap; } .dq-q .pb { height: 6px; margin-top: 7px; border-radius: 3px; background: #05101B; overflow: hidden; }
.dq-q .pb i { display: block; height: 100%; background: #26C6DA; }
.dq-q.ok { background: rgba(102,187,106,.20); } .dq-q.ok .pb i { background: #66BB6A; } .dq-q.ok .tx span { color: #A5D6A7; }
@media (max-width: 640px) { .dq { padding: 12px; } .dq-k { width: 56px; margin-left: -28px; } .dq-k svg { width: 38px; height: 38px; }
  .dq-k .pp { font-size: .62rem; } .dq-b { padding-top: 70px; } .dq-k.go::after { right: 4px; top: 14px; } .dq-q { gap: 12px; padding: 8px 10px; }
  .dq-q .tx { font-size: .88rem; } }
@media (prefers-reduced-motion: reduce) { .dq-k.go svg { animation: none; } }
</style>"""


def chest_svg(opened):
    """보상 상자 (닫힘 / 열림)"""
    lid = ('<path d="M9 21 L13 5 H51 L55 21 Z" fill="#1565C0" stroke="#FFD54F" stroke-width="3.5" stroke-linejoin="round"/>'
           '<path d="M17 18 L20 9 H44 L47 18 Z" fill="#0A2A4A"/>' if opened else
           '<path d="M8 30 V23 Q8 11 21 11 H43 Q56 11 56 23 V30 Z" fill="#42A5F5" stroke="#FFD54F" stroke-width="3.5" stroke-linejoin="round"/>')
    top = 24 if opened else 30
    lock = "" if opened else '<rect x="26" y="25" width="12" height="13" rx="3" fill="#FFD54F"/><circle cx="32" cy="31" r="2.3" fill="#5D4037"/>'
    return (f'<svg viewBox="0 0 64 62">{lid}<rect x="8" y="{top}" width="48" height="{57 - top}" rx="5" fill="#1E88E5" '
            f'stroke="#FFD54F" stroke-width="3.5"/>{lock}</svg>')


def quest_screen():
    menu_title("📜 일일퀘스트")
    if need_login("day_login_q", "로그인한 회원만 일일퀘스트를 할 수 있어요."):
        return
    d = day_open()
    if d is None:
        return
    mp, ready, top = quest_mp(d), quest_ready(d), MP_REWARDS[-1][0]
    chests = "".join(
        f'<div class="dq-k {"old" if m in d["got"] else "go" if mp >= m else "no"}" style="left:{m * 100 / top:g}%">'
        f'<div class="pp">{pp:,} PP</div>{chest_svg(m in d["got"])}<div class="m">{m}</div></div>' for m, pp in MP_REWARDS)
    st.markdown(QUEST_CSS + f'<div class="dq"><div class="dq-h">오늘의 MP ({mp} / {top})<span>초기화까지 {day_left()}</span></div>'
                f'<div class="dq-b"><div class="bar"><i style="width:{min(mp * 100 / top, 100):g}%"></i></div>{chests}</div></div>',
                unsafe_allow_html=True)
    if st.button(f"🎁 보상 받기 ({sum(pp for _, pp in ready):,} PP)" if ready else "🎁 받을 보상이 없어요", key="day_quest",
                 type="primary", disabled=not ready, use_container_width=True):
        day_get("quest")
    rows, ok = "", 0
    for k, icon, name, goal, m in QUESTS:
        n = min(quest_n(d, k), goal)
        ok += n >= goal
        rows += (f'<div class="dq-q{" ok" if n >= goal else ""}"><div class="ic">{icon}<b>{m} MP</b></div><div class="bd">'
                 f'<div class="tx">{name}<span>{"✅ " if n >= goal else ""}{n} / {goal}</span></div>'
                 f'<div class="pb"><i style="width:{n * 100 / goal:g}%"></i></div></div></div>')
    st.markdown(f'<div class="dq"><div class="dq-h">일일 ({ok} / {len(QUESTS)})<span>매일 한국 시간 0시에 새로워져요</span></div>'
                f'<div class="dq-l">{rows}</div></div>', unsafe_allow_html=True)


ADM_STATS = ("플레이 시간(분)", "최고 라운드", "가장 최근 클리어", "출석 일수", "연속 출석",
             "총 PP 획득량", "보유 PP")


def adm_stats(rows):
    """모든 유저의 평균과 최고 (최고 기록을 가진 회원 이름도). 제작자 계정은 빼고 계산"""
    rows, out = [u for u in rows if u["아이디"] != ADMIN_ID], []
    if not rows:
        return out
    for k in ADM_STATS:
        top = max(u[k] for u in rows)
        who = [u["아이디"] for u in rows if u[k] == top] if top else []
        out.append({"항목": k, "평균": f"{sum(u[k] for u in rows) / len(rows):,.1f}", "최고": f"{top:,}",
                    "최고 회원": "-" if not who else who[0] + (f" 외 {len(who) - 1}명" if len(who) > 1 else "")})
    return out


def user_admin_screen():
    if not is_admin():                        # 버튼이 안 보이는 것과 별개로 화면에서도 확인
        s.screen = "title"
        st.rerun()
    menu_title("👥 유저 관리")
    if s.get("adm_msg"):
        st.info(s.adm_msg)
    if st.button("🔄 새로고침", key="adm_reload", use_container_width=True):
        s.adm_list, s.adm_msg, s.adm_ask = None, None, None
        st.rerun()
    if _web_conf() and st.button("🌐 새 웹으로 회원 옮기기", key="adm_web", use_container_width=True):
        try:
            n, new = web_move()
            s.adm_msg = f"🌐 전체 {n}명 중 {new}명을 새로 옮겼어요." if new else f"🌐 {n}명 모두 이미 옮겨져 있어요."
        except Exception as e:
            s.adm_msg = f"옮기지 못했어요. 다시 눌러 주세요: {e}"
        s.adm_list = None
        st.rerun()
    if s.get("adm_list") is None:
        try:
            s.adm_list = adm_load()
        except Exception as e:
            st.error(f"회원 정보를 읽지 못했어요: {e}")
            return
    if _store().get("play_err"):
        st.warning("플레이 시간을 시트에 저장하지 못하고 있어요. 1분마다 다시 시도하는 중이에요.  \n오류 내용: " + _store()["play_err"])
    rows = {u["아이디"]: u for u in s.adm_list}
    if not rows:
        st.caption("가입한 회원이 없어요.")
        return
    uid = st.selectbox(f"회원 선택 (전체 {len(rows)}명)", [ADM_ALL] + list(rows), key="adm_pick",
                       format_func=lambda x: "🌐 모든 유저" if x == ADM_ALL else x)
    every = uid == ADM_ALL
    who = f"모든 유저 {len(rows)}명" if every else f"{uid}님"
    with st.container(border=True):
        if every:
            st.markdown(f"#### 🌐 모든 유저 ({len(rows)}명)")
            st.dataframe(adm_stats(s.adm_list), use_container_width=True, hide_index=True)
            if ADMIN_ID in rows:
                st.caption(f"통계는 제작자 계정({ADMIN_ID})을 뺀 {len(rows) - 1}명으로 계산해요.")
        else:
            u = rows[uid]
            try:
                left = sum(play_num(r[2]) for r in mail_cached() if r[1] == uid and r[5] == MAIL_NEW)
            except Exception:
                left = 0
            st.markdown(f"#### 👤 {html_escape(uid)}\n"
                        f"- 📅 가입 날짜: **{html_escape(u['가입 날짜'])}**\n"
                        f"- 🕓 마지막 로그인: **{html_escape(u['마지막 로그인']) if u['마지막 로그인'] != '-' else '기록 없음'}**\n"
                        f"- 🎮 마지막 플레이: **{html_escape(u['마지막 플레이']) if u['마지막 플레이'] != '-' else '기록 없음'}**\n"
                        f"- ⏱️ 플레이 시간: **{u['플레이 시간(분)']:,}분**\n"
                        f"- 🌊 최고 라운드: **{u['최고 라운드']:,}**\n"
                        f"- 🏁 가장 최근 클리어: **{u['가장 최근 클리어']:,}라운드**\n"
                        f"- 📅 출석체크: **{u['출석 일수']:,}일차** ({'오늘 출석함' if u['오늘 출석'] == '✅' else '오늘은 아직'})\n"
                        f"- 🔥 연속 출석: **{u['연속 출석']:,}일**\n"
                        f"- 💎 총 PP 획득량: **{u['총 PP 획득량']:,}** (지금 보유: {u['보유 PP']:,})"
                        + (f"\n- 📮 아직 안 받은 PP: **{left:,}**" if left else ""))
        if s.get("adm_clear"):                # 보낸 메시지는 지움 (다음 회원에게 실수로 보내지 않게)
            s.adm_clear, s.adm_text = False, ""
        with st.form("adm_form"):
            n = st.number_input("지급할 PP" + (" (한 명당)" if every else ""), min_value=1, max_value=10 ** 12,
                                value=1000, step=1000, key="adm_n")
            text = st.text_area("메시지 (안 적어도 돼요)", max_chars=MAIL_MAX_LEN, height=90, key="adm_text",
                                placeholder="우편함에 PP와 함께 보일 글을 적어 주세요")
            ok = st.form_submit_button("📮 우편함으로 PP 보내기", type="primary", use_container_width=True)
        if ok:
            s.adm_ask, s.adm_msg = (uid, int(n), (text or "").strip()), None
            st.rerun()
        ask = s.get("adm_ask")
        if ask and ask[0] == uid:             # 잘못 누르지 않게 한 번 더 확인
            st.warning(f"{who}에게 {'각각 ' if every else ''}{ask[1]:,} PP를 보낼까요?")
            if ask[2]:
                st.text(ask[2])
            c1, c2 = st.columns(2)
            if c1.button("예, 보내기", key="adm_yes", type="primary", use_container_width=True):
                s.adm_ask = None              # 두 번 지급되지 않게 먼저 지움
                try:
                    cnt = adm_grant(uid, ask[1], ask[2])
                    s.adm_clear = True
                    s.adm_msg = (f"📮 모든 유저 {cnt}명에게 {ask[1]:,} PP씩 보냈어요." if every
                                 else f"📮 {uid}님의 우편함으로 {ask[1]:,} PP를 보냈어요.")
                except Exception as e:
                    s.adm_msg = f"보내지 못했어요: {e}"
                s.adm_list = None
                st.rerun()
            if c2.button("아니오", key="adm_no", use_container_width=True):
                s.adm_ask = None
                st.rerun()
    st.subheader("전체 회원")
    st.caption("칸 제목을 누르면 순서대로 볼 수 있어요. 플레이 시간과 마지막 플레이는 이 기능을 넣은 뒤부터, 처음 화면을 포함한 모든 화면에서 1분마다 기록돼요.")
    st.dataframe(s.adm_list, use_container_width=True, hide_index=True)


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


    st.markdown(
        '<div class="tt-steps">'
        '<div class="tt-step"><div class="num">1</div><div class="h">섞기</div>'
        '<div class="d">눈덩이 3개의 피해량을<br>잘 봐 두고 섞어요</div></div>'
        '<div class="tt-step"><div class="num">2</div><div class="h">고르기</div>'
        '<div class="d">섞인 눈덩이 중 하나를 골라요<br>남은 건 상대의 몫!</div></div>'
        '<div class="tt-step"><div class="num">3</div><div class="h">던지기</div>'
        '<div class="d">상대 HP를 먼저 0으로 만들면<br>라운드 클리어!</div></div>'
        '</div>',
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
    load_button()                             # 저장 기록이 있으면 이어하기
    if s.get("user") and st.button("🌱 잠재력 강화", key="bigbtn_potential", use_container_width=True):
        s.screen, s.pot_msg, s.pot_user = "potential", None, None   # 들어갈 때 PP 새로 읽기
        st.rerun()
    if st.button("🔁 듀얼 모드로 전환" if classic else "🔁 클래식 모드로 전환", key="bigbtn_mode",
                 use_container_width=True):
        s.menu_classic = not classic
        st.rerun()
    if st.button("📖 게임 도감", key="bigbtn_dex", use_container_width=True):
        s.screen = "dex"
        st.rerun()
    if s.get("user"):
        with st.container(border=True):       # 로그인 중: 이어하기 / 로그아웃
            account_sidebar()
    elif st.button("👤 로그인 / 회원가입", key="bigbtn_login", use_container_width=True):
        s.screen, s.acct_mode, s.acct_msg = "account", "login", None
        st.rerun()
    elif s.get("acct_msg"):                   # 로그아웃 안내 등
        st.info(s.acct_msg)

    st.caption("라운드를 깰 때마다 능력을 하나씩 얻어요. 쓰러질 때까지 얼마나 높이 올라갈 수 있는지 도전해 보세요!")


# ---------------------------------------------------------------- 게임 도감
DEX_CSS = """
<style>
.dx-head { font-family: 'Black Han Sans', sans-serif; font-size: 3rem; color: #1565C0; margin: 0 0 4px; }
.dx-sub { color: #546E7A; font-weight: 600; margin-bottom: 18px; }
.dx-sec { font-size: 1.5rem; font-weight: 900; color: #29B6F6; margin: 26px 0 12px; scroll-margin-top: 4rem; }
.dx-nav { display: flex; flex-wrap: wrap; gap: 8px; margin: 6px 0 14px; }
.dx-nav a { padding: 6px 14px; border-radius: 999px; background: #E3F2FD; color: #1565C0 !important;
            font-weight: 800; text-decoration: none !important; border: 2px solid #90CAF9; }
.dx-nav a:hover { background: #1565C0; color: #fff !important; }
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


def dex_relic(k, note=""):
    """도감 유물 카드 (테두리 = 등급 색). note: 카드 위쪽에 붙는 한 줄 (콜라보 유물의 필요 능력)"""
    r = RELICS[k]
    color = GRADES[r["grade"]][1]
    note = f'<div class="tag" style="color:#12263F;">{note}</div>' if note else ""
    return (f'<div class="dx-card" style="border-color:{color};"><div class="icon">{r["icon"]}</div>'
            f'<div class="name">{r["name"]}</div>'
            f'<div class="tag" style="color:{color};">[유물 / {r["grade"]} / {r["price"]:,}골드]</div>{note}'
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
    st.markdown(TITLE_CSS + DEX_CSS.rstrip() + MAGIC_CSS, unsafe_allow_html=True)
    nav = [("passive", "🟢 상시 능력"), ("use", "🔵 사용 능력"), ("up", "🟣 사용 능력 강화"),
           ("special", "🎲 특별 능력"), ("status", "☠️ 상태이상"), ("magic", "🔮 마법 눈덩이"), ("cast", "🎬 시전 모습"), ("relic", "💎 상시 유물"),
           ("unique", "🗝️ 고유 유물"), ("collab", "🌈 초월 고유 유물"),
           ("demon", "👿 악마 고유 유물"), ("curse", "😈 저주")]
    st.markdown('<div class="dx-head">📖 게임 도감</div>'
                '<div class="dx-nav">' + "".join(f'<a href="#dx-{k}">{t}</a>' for k, t in nav) + '</div>'
                '<div class="dx-sub">라운드를 클리어하면 능력을 하나 고를 수 있어요</div>',
                unsafe_allow_html=True)
    passive = [k for k in ABILITIES if ABILITIES[k]["kind"] == "passive"]
    use = [k for k in ABILITIES if ABILITIES[k]["kind"] != "passive"]
    rnd = "".join(_dx("rnd", sp["icon"], sp["name"], "특별", sp["desc"]) for sp in SPECIALS.values())
    normal = [k for k in RELICS if relic_kind(k) == "normal"
              and k not in CONTRACT and RELICS[k]["grade"] != "악마"]
    st.markdown(
        f'<div class="dx-sec" id="dx-passive">상시 능력 ({len(passive)})</div>'
        f'<div class="dx-grid">{"".join(dex_card(k) for k in passive)}</div>'
        f'<div class="dx-sec" id="dx-use">사용 능력 ({len(use)})</div>'
        f'<div class="dx-grid">{"".join(dex_card(k) for k in use)}</div>'
        f'<div class="dx-sec" id="dx-up">사용 능력 강화</div>'
        f'<div class="dx-grid">{"".join(dex_up_card(k) for k in use if "up" in ABILITIES[k])}</div>'
        f'<div class="dx-sec" id="dx-special">특별 능력</div><div class="dx-grid">{rnd}</div>'
        f'<div class="dx-sec" id="dx-status">상태이상 ({len(STATUS)})</div>'
        f'<div class="dx-sub">나와 상대 모두 걸릴 수 있고, 라운드가 끝나면 모두 사라져요</div>'
        f'<div class="dx-grid">{"".join(_dx("curse", v[0], v[1], "상태이상", v[3]) for v in STATUS.values())}</div>'
        f'<div class="dx-sec" id="dx-magic">마법 눈덩이 ({len(MAGIC)})</div>'
        f'<div class="dx-sub">{MAGIC_FROM_LEVEL}라운드부터 눈덩이마다 라운드 숫자만큼의 확률로 마법이 붙어요 (20라운드 20%, 100라운드 100%). 둔화·약화·손상·신속·상처는 {MAGIC_LATE_LEVEL}라운드부터 나와요 (악의 표식은 악마와의 거래로만)</div>'
        f'<div class="dx-grid">{"".join(_dx("rnd mg-" + k, MAGIC_LABEL[k][0], MAGIC_LABEL[k][1] + " 마법", "마법", t) for k, t in MAGIC.items())}</div>'
        f'<div class="dx-sec" id="dx-cast">시전 모습</div>'
        f'<div class="dx-sub">게임 중 사용 능력 카드가 강화 전과 1단계 강화 후에 어떻게 보이는지 보여줘요</div>'
        f'{"".join(dex_cast_pair(k) for k in use)}'
        f'<div class="dx-sec" id="dx-relic">상시 유물 ({len(normal)})</div>'
        f'<div class="dx-sub">10, 15, 20, 25 ... 라운드를 클리어할 때마다 상점에서 골드로 살 수 있어요</div>'
        f'<div class="dx-grid">{"".join(dex_relic(k) for k in relic_order(normal))}</div>'
        f'{dex_unique_relics()}'
        f'<div class="dx-sec" id="dx-curse">저주 ({len(CURSES)})</div>'
        f'<div class="dx-sub">10, 15, 20, 24, 28 ... 라운드를 클리어할 때마다 저주를 하나 골라야 해요 (80라운드부터 2개, 90라운드부터 3개)</div>'
        f'<div class="dx-grid">{"".join(_dx("curse", c["icon"], c["name"], "저주", curse_desc(k)) for k, c in CURSES.items())}</div>',
        unsafe_allow_html=True,
    )


def relic_order(ks):
    """등급 → 가격 순"""
    return sorted(ks, key=lambda x: (list(GRADES).index(RELICS[x]["grade"]), RELICS[x]["price"]))


def dex_unique_relics():
    """도감 맨 아래: 사용 능력별 고유 유물 → 콜라보 고유 유물 (두 능력이 모두 있어야 발동)"""
    order = relic_order
    html = ('<div class="dx-sec" id="dx-unique">고유 유물</div>'
            f'<div class="dx-sub">각 사용 능력을 강화하는 유물이에요. 그 능력을 가지고 있을 때만 상점에 나오고, 중요도가 +{UNIQUE_AB_BONUS * 100:.0f}% 올라가요</div>')
    for ab, a in ABILITIES.items():
        if a["kind"] == "passive":
            continue
        ks = [k for k, v in RELIC_AB.items() if v == ab and relic_kind(k) == "unique"]
        if ks:
            html += (f'<div class="dx-sub" style="font-weight:800;margin-top:10px;">{a["icon"]} {a["name"]}</div>'
                     f'<div class="dx-grid">{"".join(dex_relic(k) for k in order(ks))}</div>')
    def collab_note(k):
        return " + ".join(f'{ABILITIES[x]["icon"]} {ABILITIES[x]["name"]}' for x in RELIC_AB[k])

    collab = [k for k in RELIC_AB if relic_kind(k) == "collab" and RELICS[k]["grade"] == "초월"]
    html += ('<div class="dx-sec" id="dx-collab">초월 고유 유물</div>'
             '<div class="dx-sub">[초월] 등급 · 연결된 두 사용 능력의 고유 유물을 모두 가지고 있어야 상점에 나와요. '
             '악마 계약 3종은 악마와의 거래 LV 4+부터 나와요</div>')
    cards = "".join(dex_relic(k, collab_note(k)) for k in order(collab))
    cards += "".join(dex_relic(k, "악마와의 거래 LV 4+") for k in order(list(CONTRACT)))   # 악마 계약 3종
    html += f'<div class="dx-grid">{cards}</div>'
    # 악마 고유 유물
    demon = [k for k in RELICS if RELICS[k]["grade"] == "악마"]
    html += ('<div class="dx-sec" id="dx-demon">악마 고유 유물</div>'
             '<div class="dx-sub">[악마] 등급 · 악마 계약 3종(계약서·볼펜·서명)을 모두 얻고, '
             '연결된 두 능력의 고유 유물까지 있어야 상점에 나와요</div>')
    def demon_note(k):
        if k == "finaldevil":
            return "악마와의 거래 LV 44+"
        return collab_note(k) if relic_kind(k) == "collab" else None
    demon_cards = "".join(dex_relic(k, demon_note(k)) for k in order(demon))
    html += f'<div class="dx-grid">{demon_cards}</div>'
    return html


if "screen" not in s:
    s.screen = "title"                    # 처음 접속하면 시작 화면부터

# ---------------------------------------------------------------- 모바일 버전 (왼쪽 아래 버튼)
MOBILE_W = 640                            # 모바일 버전: 이 폭의 PC 화면을 휴대폰 폭에 맞게 통째로 축소


def mobile_css():
    """모바일 버전 CSS: 화면 전체를 비율 그대로 축소하고, 좁은 화면에서도 칸을 PC처럼 가로로 배치"""
    main = '.stApp [data-testid="stMainBlockContainer"]'

    def size(z):
        return (f"{main} {{ zoom: {z:.3f}; padding: {64 / z:.0f}px 1rem {140 / z:.0f}px !important; "
                f"max-width: {MOBILE_W}px !important; }}")
    # 휴대폰 폭 10px마다 축소 비율을 정함 (그보다 넓은 화면은 0.6배로 가운데에)
    steps = "".join(f"@media (max-width: {w + 9}px) {{ {size(w / MOBILE_W)} }}\n" for w in range(480, 299, -10)).strip()
    # 주의: 이 안에 빈 줄이 있으면 CSS가 끊겨서 글자로 보임
    return f"""<style>
html {{ -webkit-text-size-adjust: 100%; text-size-adjust: 100%; }}
{size(0.6)}
@media (max-width: 640px) {{ {size(0.75)} }}
{steps}
.stApp {{ --modes-left: 1rem; }}
@media (min-width: 769px) {{
  .stApp:has([data-testid="stSidebar"]:is([data-collapsed="false"], [aria-expanded="true"])) {{ --modes-left: calc(500px + 1.2rem); }} }}
/* 좁은 화면에서도 칸을 세로로 쌓지 않음 */
{main} [data-testid="stHorizontalBlock"] {{ flex-wrap: nowrap !important; }}
{main} [data-testid="stColumn"] {{ min-width: 0 !important; }}
.stApp .dx-grid, .stApp .tt-steps {{ grid-template-columns: repeat(3, minmax(0, 1fr)) !important; }}
.stApp .tt-title {{ font-size: 5.2rem; }}
.stApp .tt-ball {{ width: 150px; height: 165px; }}
.stApp .tt-ball .n {{ font-size: 4.2rem; }}
/* 양옆 패널 대신 제목 아래 한 줄 */
.stApp .lb-side, .stApp .left-col {{ display: none !important; }}
.stApp .gold-inline {{ display: block !important; }}
[data-testid="stSidebarContent"] {{ zoom: 0.8; }}
</style>"""


def toggle_mobile():
    s.mobile = not s.get("mobile")
    if s.mobile:                          # 새로고침해도 유지되게 주소에 기억
        st.query_params["m"] = "1"
    elif "m" in st.query_params:
        del st.query_params["m"]


def toggle_modes():
    s.modes_hidden = not s.get("modes_hidden")


def admin_app():
    """눈덩이 관리: 유저 관리 화면만 보여줌. 제작자 계정이 아니면 아무 정보도 나오지 않음"""
    st.markdown("""<style>
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="stExpandSidebarButton"] { display: none !important; }
[data-testid="stMainBlockContainer"] { padding: 3.2rem 1rem 3rem; max-width: 760px; }
@media (max-width: 640px) { .stApp .tt-title { font-size: 2.2rem !important; } }
</style>""", unsafe_allow_html=True)
    if is_admin() and not s.get("adm_renewed"):
        s.adm_renewed = True
        renew_login()
    auto_login()                              # 쿠키로 자동 로그인 (새로 저장할 쿠키도 여기서 처리)
    if is_admin():
        s.screen = "user_admin"
        user_admin_screen()
        if st.button("이 기기에서 로그아웃", key="adm_logout", use_container_width=True):
            forget_login()
            s.user, s.adm_list, s.adm_msg, s.adm_ask, s.adm_renewed = None, None, None, None, None
            st.rerun()
        return
    menu_title("🛠️ 눈덩이 관리")
    if s.get("cookie_op") and s.cookie_op[0] == "get":   # 아직 쿠키를 읽는 중
        st.caption("자동 로그인을 확인하는 중이에요…")
        return
    if s.get("user"):
        st.warning("제작자 계정으로만 볼 수 있어요.")
        if st.button("로그아웃하고 다시 로그인", key="adm_switch", use_container_width=True):
            forget_login()
            s.user = None
            st.rerun()
        return
    with st.form("adm_login"):
        st.caption("이 기기에서는 처음 한 번만 로그인하면 돼요.")
        uid = st.text_input("아이디", max_chars=ID_MAX)
        pw = st.text_input("비밀번호", type="password")
        ok = st.form_submit_button("로그인", type="primary", use_container_width=True)
    if ok:
        good, msg = log_in(uid, pw)
        if good and is_admin():
            s.adm_renewed = True
            try:
                remember_login()
            except Exception:
                s.adm_msg = "자동 로그인은 켜지 못했어요. 다음에 열 때 다시 로그인해 주세요."
            st.rerun()
        if good:                              # 다른 계정: 로그인해 두지 않음
            s.user = None
            msg = "제작자 계정으로만 볼 수 있어요."
        st.error(msg)


if ADMIN_APP:
    admin_app()
    st.stop()

if "mobile" not in s:
    s.mobile = st.query_params.get("m") == "1"
st.markdown("""<style>
/* 모드 버튼은 왼쪽 아래 구석 (사이드바가 열려 있으면 그 옆) */
.stApp { --modes-left: 1.5rem; }
@media (min-width: 769px) {
  .stApp:has([data-testid="stSidebar"]:is([data-collapsed="false"], [aria-expanded="true"])) { --modes-left: calc(300px + 1.2rem); } }
.st-key-modelist { position: fixed; left: var(--modes-left, 1.5rem); bottom: 1.2rem; width: 9.5rem; z-index: 60; }
.st-key-mobilemode { position: fixed; left: var(--modes-left, 1.5rem); bottom: %s; width: 9.5rem; z-index: 60; }
:is(.st-key-mobilemode, .st-key-modelist) button { border-radius: 999px; font-weight: 800;
    box-shadow: 0 2px 8px rgba(0,0,0,.15); }
</style>""" % ("10.8rem" if s.screen == "game" else "4.4rem"), unsafe_allow_html=True)
if s.mobile:
    st.markdown(mobile_css(), unsafe_allow_html=True)   # 따로 보냄 (한 번에 붙이면 </style> 뒤가 글자로 보임)
with st.container(key="modelist"):            # 맨 아래 구석: 모드 목록 숨기기/열기 (모든 화면)
    st.button("🔼 모드 열기" if s.get("modes_hidden") else "🔽 모드 숨기기", key="sv_modes",
              on_click=toggle_modes, use_container_width=True)
if not s.get("modes_hidden"):
    with st.container(key="mobilemode"):      # 모바일 버전 켜기/끄기 (모든 화면)
        st.button("📱 모바일 버전 ON" if s.mobile else "📱 모바일 버전 OFF", key="sv_mobile",
                  on_click=toggle_mobile, use_container_width=True, type="primary" if s.mobile else "secondary")

play_tick()                               # 회원의 플레이 시간 기록
day_tick()                                # 일일퀘스트 진행도 저장 (1분마다)
if s.screen in ("title", "dex", "board", "account", "potential", "att", "quest", "mail", "notice", "inquiry", "inquiry_admin", "user_admin"):
    auto_login()                          # 쿠키로 자동 로그인 (게임 중에는 하지 않음)
    with st.sidebar:                      # 시작 화면 사이드 탭: 처음 화면 / 게임 도감 / 리더보드
        if st.button("🏠 처음 화면", key="side_title", use_container_width=True,
                     disabled=s.screen == "title"):
            s.screen = "title"
            st.rerun()
        if st.button("📖 게임 도감", key="side_dex", use_container_width=True,
                     disabled=s.screen == "dex"):
            s.screen = "dex"
            st.rerun()
        if st.button("🏆 리더보드", key="side_board", use_container_width=True,
                     disabled=s.screen == "board"):
            s.screen = "board"
            st.rerun()
        _dots = red_dots()                    # 받을 것이 있으면 빨간 점
        red_dot_css(_dots)
        if st.button("📅 출석체크", key="side_att", use_container_width=True, disabled=s.screen == "att"):
            s.screen, s.day_msg = "att", None
            st.rerun()
        if st.button("📜 일일퀘스트", key="side_quest", use_container_width=True, disabled=s.screen == "quest"):
            s.screen, s.day_msg = "quest", None
            st.rerun()
        _mails = mail_count()
        if st.button("📮 우편함" + (f" ({_mails})" if _mails else ""), key="side_mail", use_container_width=True,
                     disabled=s.screen == "mail"):
            s.screen, s.mail_msg = "mail", None
            _store()["mail_t"] = 0            # 들어올 때는 새로 읽음
            st.rerun()
        if st.button("📢 공지사항", key="side_notice", use_container_width=True,
                     disabled=s.screen == "notice"):
            s.screen = "notice"
            st.rerun()
        if APP_BUTTON and APP_URL:
            st.link_button("📲 앱 다운로드", APP_URL, use_container_width=True)
        elif APP_BUTTON and is_admin():       # 주소를 넣기 전: 제작자에게만 알려줌
            st.button("📲 앱 다운로드 (주소 필요)", key="side_app", use_container_width=True, disabled=True)
        if st.button("✉️ 문의하기", key="side_inquiry", use_container_width=True,
                     disabled=s.screen == "inquiry"):
            s.screen, s.inq_list, s.inq_msg = "inquiry", None, None
            st.rerun()
        if is_admin() and st.button("📬 문의 확인", key="side_inquiry_admin", use_container_width=True,
                                    disabled=s.screen == "inquiry_admin"):   # 제작자에게만 보임
            s.screen, s.inq_list, s.inq_msg = "inquiry_admin", None, None
            st.rerun()
        if is_admin() and st.button("👥 유저 관리", key="side_user_admin", use_container_width=True,
                                    disabled=s.screen == "user_admin"):      # 제작자에게만 보임
            s.screen, s.adm_list, s.adm_msg, s.adm_ask = "user_admin", None, None, None
            st.rerun()
    if s.screen == "title":
        title_screen()
    elif s.screen == "dex":
        dex_screen()
    elif s.screen == "account":
        account_screen()
    elif s.screen == "potential":
        potential_screen()
    elif s.screen == "att":
        att_screen()
    elif s.screen == "quest":
        quest_screen()
    elif s.screen == "mail":
        mail_screen()
    elif s.screen == "notice":
        notice_screen()
    elif s.screen == "inquiry":
        inquiry_screen()
    elif s.screen == "inquiry_admin":
        inquiry_admin_screen()
    elif s.screen == "user_admin":
        user_admin_screen()
    else:
        board_screen()
    st.stop()

# ---------------------------------------------------------------- 화면 상단
st.title("❄️ 랜덤 눈싸움" + (" : 클래식" if is_classic() else ""))
st.caption(f"{s.level}라운드" + (f" · 🏆 최고기록 {record_best()}라운드" if record_best() else ""))
side_board()                                  # 오른쪽 빈 공간 리더보드


def toggle_fast():
    s.fast = not s.get("fast")


def toggle_eco():
    s.eco = not s.get("eco")


st.markdown("""<style>
.st-key-fastmode { position: fixed; left: var(--modes-left, 1.5rem); bottom: 4.4rem; width: 9.5rem; z-index: 60; }
.st-key-ecomode { position: fixed; left: var(--modes-left, 1.5rem); bottom: 7.6rem; width: 9.5rem; z-index: 60; }
:is(.st-key-fastmode, .st-key-ecomode) button { border-radius: 999px; font-weight: 800; box-shadow: 0 2px 8px rgba(0,0,0,.15); }
</style>""", unsafe_allow_html=True)
if not s.get("modes_hidden"):                 # 모드 목록을 숨기면 버튼만 사라지고 켜 둔 모드는 그대로
    with st.container(key="ecomode"):         # 고속 모드 위: 절약 모드 (전투 애니메이션 끄기)
        st.button("🔋 절약 모드 ON" if s.get("eco") else "🪫 절약 모드 OFF", key="sv_eco",
                  on_click=toggle_eco, use_container_width=True, type="primary" if s.get("eco") else "secondary")
    with st.container(key="fastmode"):        # 고속 모드 켜기/끄기
        st.button(("⚡" * {1: 1, 2: 2, 4: 3}[round(FAST_MODE / fast_rate())] + " 고속 모드 ON") if s.get("fast") else "🐢 고속 모드 OFF", key="sv_fast",
                  on_click=toggle_fast, use_container_width=True, type="primary" if s.get("fast") else "secondary")
gold_panel()                                  # 왼쪽 빈 공간 나의 골드

@st.dialog("🏳️ 포기")
def quit_dialog(cleared=None):
    """포기 확인 팝업: 예 → 기록 등록 화면으로 / 아니오 → 닫기
    cleared: 클리어로 인정할 레벨 (None이면 지금 화면으로 판단)"""
    st.markdown("### 정말 포기하시겠습니까?")
    q1, q2 = st.columns(2)
    if q1.button("예", key="qd_yes", use_container_width=True, type="primary"):
        s.confirm_quit = False
        s.queue, s.my_delta, s.opp_delta, s.head_msg = [], 0, 0, None
        s.over_reason = "quit"
        if cleared is not None:
            s.quit_cleared = cleared
        elif s.phase in ("clear", "victory", "curse", "purify", "shop"):   # 방금 깬 레벨까지 클리어로 인정
            s.quit_cleared = s.level
        s.phase = "lose"                  # 기록 등록 화면으로
        st.rerun()
    if q2.button("아니오", key="qd_no", use_container_width=True):
        st.rerun()


with st.sidebar:
    red_dot_css(red_dots(read=False))         # 게임 중: 받을 것이 있으면 '처음 화면' 버튼에 빨간 점
    if st.button("🏠 처음 화면", key="go_title", use_container_width=True):
        s.screen = "title"                # 처음 화면으로 (다시 시작하면 레벨 1부터)
        st.rerun()
    if s.phase != "lose":                 # 포기: 팝업으로 한 번 더 물어본 뒤 기록 등록 화면으로
        if st.button("🏳️ 포기", key="quit", use_container_width=True):
            quit_dialog()
    save_sidebar(in_game=True)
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
                     f"  \n쿨타임 {cd_of(k)}턴" + (
                         f" · 남은 {s.cd[idx]}턴" if idx < len(s.cd) and s.cd[idx] else " · 클릭으로 사용 가능"))
        st.markdown(line)
    if s.get("relics"):
        st.header("내 유물")
        for k, n in s.relics.items():
            r = RELICS[k]
            st.markdown(f"{r['icon']} **{r['name']}**{f' `x{n}`' if n > 1 else ''} `{r['grade']}`  \n"
                        f"{r['desc'].replace(chr(10), ' ')}"
                        + (f"  \n다음 정화까지 {PURIFIER_EVERY - s.get('purifier_n', 0)}라운드" if k == "purifier" else ""))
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
.sb-card .tag { font-size: 0.95rem; font-weight: 700; margin-top: 4px; text-align: center; line-height: 1.35; word-break: keep-all; }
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
st.markdown(CARD_CSS.rstrip() + MAGIC_CSS, unsafe_allow_html=True)


def ball_text(b):
    """카드 가운데 숫자 (저주 '새벽 안개'·'돌발안개'로 숨겨진 눈덩이는 ?)"""
    return "?" if b.get("fog") else str(b["v"])


BALL_KIND = {"snow": "눈덩이", "ice": "얼음덩이", "giant": "거대 눈덩이", "giant_ice": "거대 얼음덩이"}


def ball_name(b, i):
    """눈덩이 이름. 마법이 있으면 앞에 붙음 (예: 중독 눈덩이 / 출혈 중독 얼음덩이)"""
    if b.get("magic"):
        return magic_name(b["magic"]) + BALL_KIND.get(b["t"], "눈덩이")
    return f"눈덩이 {i + 1}" if b["t"] == "snow" else BALL_KIND[b["t"]]


def magic_icons(magic):
    """카드 표시용: '☠️ 중독 · 🩸 출혈' (효과가 커진 마법은 x2)"""
    return " · ".join(" ".join(MAGIC_LABEL[k]) + (f" x{m}" if m > 1 else "") for k, m in (magic or {}).items())


def trapped():
    """함정이 설치된 눈덩이 번호들 (내가 고를 수 없음)"""
    return {s.get(v[2]) for v in TRAPS.values()} - {None}


TRAPS = {   # 함정 능력: (아이콘, 이름, 설치한 번호를 담는 칸)
    "trap": ("🌵", "가시 함정", "trap_idx"),
    "rattrap": ("🐀", "쥐 함정", "rat_idx"),
    "firetrap": ("🧨", "불꽃 함정", "fire_idx"),
}


def card_html(i, value=None, who=None, tag=None, extra_cls=""):
    """value가 있으면 뒤집힌(숫자 공개) 카드, who는 'mine' / 'opp' / 'rest' / 'show'"""
    if value is not None:
        value = abcd_text(value)              # 큰 피해는 ABCD 표시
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
        tag = f"사용함 · 피해 +{s.get('sac_lost', 0) * eff(k):,}%"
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
    rest = [j for j in range(len(s.balls)) if j not in s.my_idxs and j not in (s.ai_idx, s.get("burned_idx"))]
    return rest[0] if rest else None


def toggle_post(clicked):
    """'던지기 전' 능력 켜기/끄기 (끄면 쿨타임도 되돌림)"""
    k = s.abilities[clicked]
    if clicked in s.active:
        s.active.discard(clicked)
        s.cd[clicked] = 0
        s.turn_uses = max(0, s.get("turn_uses", 0) - 1)   # 취소하면 사용 횟수도 되돌림
        if k == "swap":                       # 교체 취소: 원래 눈덩이로
            if s.get("swap_stole"):           # 강탈 교체 취소: 상대 눈덩이도 되돌림
                s.ai_idx = s.my_idxs[0]
                s.swap_stole = False
            s.my_idxs = [s.swap_from]
            s.swap_from = None
    else:
        s.active.add(clicked)
        use_ability(clicked)
        if k == "swap":                       # 아무도 안 고른 눈덩이와 바꿈
            s.swap_from = s.my_idxs[0]
            if rcount("swapsteal") and s.ai_idx is not None:   # 강탈 교체: 상대 눈덩이를 뺏음
                s.my_idxs, s.ai_idx = [s.ai_idx], s.swap_from
                s.swap_stole = True
            else:
                s.my_idxs = [rest_idx()]


def bless_mult(i=None):
    """눈의 축복을 켜 뒀으면 눈덩이 수치 배율 (i: 눈덩이 번호, 증폭 축복의 목걸이는 효과 2배)"""
    on = any(s.abilities[j] == "bless" for j in s.active)
    if not on:
        return 1
    be = eff("bless")
    if rcount("copybless") and "powercopy" in s.get("ab_used_turn", []):   # 위력 축복 복제: 축복 효과 +200%
        be *= 3
    if i is not None and i == s.get("bless_dbl"):
        return 1 + 2 * (be // 100)
    return 1 + be // 100


def apply_powerstorm():
    """위력 폭풍: 한 턴에 위력 집중과 위력 복제를 모두 쓰면 모든 눈덩이 +200% (한 번만)"""
    used = s.get("ab_used_turn", [])
    if (rcount("powerstorm") and not s.get("powerstorm_done")
            and "powerfocus" in used and "powercopy" in used):
        s.balls = [{**x, "v": x["v"] * 3} for x in s.balls]
        s.powerstorm_done = True
        s.head_msg = "🌀 위력 폭풍! 모든 눈덩이 피해 +200%"


def merge_balls(idxs):
    """눈덩이 결합: 고른 눈덩이들을 하나로 합치고 합친 수 - 1개만큼 새로 뽑음
    결합 강화: 거대 눈덩이 / 결합 표식: 섞은 뒤 정보 공개"""
    parts = [s.balls[j] for j in idxs]
    kinds = [b["t"] for b in parts]
    # 눈덩이 피해의 합 x (1 + 증가율), 소수점은 반올림
    total_v = sum(b["v"] for b in parts) * (100 + eff("merge")) / 100
    t = ("giant_ice" if "giant_ice" in kinds else "giant" if "giant" in kinds
         else "ice" if "ice" in kinds else "snow")
    if rcount("mergegiant"):                  # 결합 강화: 거대 눈덩이 (얼음이 섞이면 거대 얼음덩이)
        t = "giant_ice" if t in ("ice", "giant_ice") else "giant"
    merged = {"v": int(total_v + 0.5), "t": t, "merged": True}
    if any(b.get("dtrap") for b in parts):    # 덫 눈덩이를 합치면 덫도 따라감
        merged["dtrap"] = True
    if any(b.get("fog") for b in parts):      # 안개도 따라감
        merged["fog"] = True
    if any(b.get("frost") for b in parts):
        merged["frost"] = True
    if any(b.get("ench") for b in parts):     # 마법 부여된 눈덩이 표시도 따라감
        merged["ench"] = True
    magic = {}
    for b in parts:                           # 마법도 따라감 (같은 마법은 더 큰 배수)
        for k, m in (b.get("magic") or {}).items():
            magic[k] = max(magic.get(k, 0), m)
    if magic:
        merged["magic"] = magic
    first = min(idxs)
    rest = [x for j, x in enumerate(s.balls) if j not in idxs]
    rest.insert(first, merged)
    s.balls = rest + [draw_ball() for _ in range(len(idxs) - 1)]   # 새 눈덩이 뽑기


def on_shuffle():
    """섞기 버튼: 섞기 화면일 때 한 번만 동작 (여러 번 눌러도 효과 없음)"""
    if s.phase != "show" or s.mode is not None:
        return
    if bless_mult() > 1:                          # 축복을 눈덩이에 확정 반영
        blessed = []
        for i, b in enumerate(s.balls):
            nb = {**b, "v": b["v"] * bless_mult(i)}       # 덫 표시는 그대로
            if rcount("blesspure"):               # 정화자의 축복: 덫·안개 제거
                nb.pop("dtrap", None)
                nb.pop("fog", None)
            blessed.append(nb)
        s.balls = blessed
        s.active = {i for i in s.active if s.abilities[i] != "bless"}
        s.bless_dbl = None
        s.blessed_turn = True
    random.shuffle(s.balls)
    for j, b in enumerate(s.balls):               # 얼음 표식·결합 표식: 섞은 뒤 정보 공개
        if ((b.get("frost") and rcount("frostmark")) or (b.get("merged") and rcount("mergemark"))) \
                and j not in s.detected:
            s.detected.append(j)
            b.pop("fog", None)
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
        day_played()
        s.queue += resolve_throw()                # 결과를 바로 계산해서 순서대로 쌓아 둠


hp_ph = st.empty()
with st.container(key="scenecss"):         # 장면 CSS: 한 번만 보냄 (매 장면마다 같이 보내면 화면이 무거워짐)
    scene_css_ph = st.empty()             # (자리를 차지하지 않게 숨김: style은 숨겨도 적용됨)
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


def _fast_css(css, rate):
    """고속 모드용 장면 CSS: 눈덩이를 던지는 애니메이션(날아가기와 그에 맞춘 맞기·피하기)만 rate배로 (fast_rate)
    (회복·능력 피해·이모티콘·해골·제자리 흔들기는 그대로)"""
    throw = (".to-op", ".to-me", ".ball i {", ".late", ".second", ".hit", ".hop")
    def scale(line):
        if "animation" not in line or not any(t in line for t in throw):
            return line
        return re.sub(r"(?<![\w.-])(\d+(?:\.\d+)?)s\b", lambda m: f"{float(m.group(1)) * rate:.3g}s", line)
    return "\n".join(scale(l) for l in css.split("\n"))


SCENE_CSS_FAST = {r: _fast_css(SCENE_CSS, r) for r in (FAST_MODE, *(FAST_MODE / m for _, m in FAST_RELICS))}
_scene_css_sent = False                   # 이번 화면 그리기에서 장면 CSS를 이미 보냈는지


def draw_scene(fx=None, ball="snow"):
    """나(빨강) vs 상대(파랑) 눈싸움 장면. fx: 이번에 보여줄 동작
    me: 내가 던져 맞힘 / opp: 상대가 던져 맞음 / dodge: 상대 눈덩이 피함 / reflect: 반사
    zap: 상대가 능력 피해(점화·함정) / heal: 내가 회복"""
    me_cls = {"opp": "hit", "dodge": "hop", "heal": "heal", "hurt": "zap"}.get(fx, "")
    op_cls = {"me": "hit", "me2": "hit2", "reflect": "hit", "zap": "zap"}.get(fx, "")
    frozen_on = s.phase in ("show", "pick", "throw") and frozen()   # 빙결이 켜져 있는 동안
    if frozen_on:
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
    ice = '<span class="ice"></span>' if frozen_on else ""
    # 사망 모션: 죽은 쪽 위에 해골이 떠서 커지며 사라짐 (화면이 다시 그려져도 이어서 재생)
    death = s.get("death")
    if death and now - death[1] < DEATH_TIME:
        balls += (f'<div class="skull sk-{death[0]}" style="animation-delay: -{now - death[1]:.2f}s">'
                  '💀</div>')
    # 내리는 눈: 평소엔 약하게, 눈보라 1·2단계엔 더 많이, 바람에 왼쪽→오른쪽으로
    stage = min(storm_stage(), 2) if s.phase in ("show", "pick", "throw") else 0   # 눈 그림은 2단계까지
    # (눈 개수, 떨어지는 시간 배율, 왼쪽에서 시작하는 범위%, 눈 크기들)
    count, speed, start, sizes = {0: (12, 1.0, 0, (3, 4, 4, 5, 6)),
                                  1: (36, 0.45, -40, (3, 4, 5, 5, 6)),
                                  2: (60, 0.25, -80, (4, 5, 5, 6, 7))}[stage]   # 눈 개수 (많으면 렉)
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
    global _scene_css_sent
    if s.get("eco"):                      # 절약 모드: 전투 장면(눈싸움 애니메이션)을 그리지 않음
        scene_ph.empty()
        return
    if not _scene_css_sent:
        scene_css_ph.markdown("<style>.st-key-scenecss { display: none; }</style>"
                              + (SCENE_CSS_FAST[fast_rate()] if s.get("fast") else SCENE_CSS), unsafe_allow_html=True)
        _scene_css_sent = True
    scene_ph.markdown(
        f'<div class="sc s{stage}" data-n="{time.time()}">{flakes}'
        f'<div class="who me {me_cls}">나</div>'
        f'<div class="who op {op_cls}">상대{ice}</div>{balls}</div>',
        unsafe_allow_html=True,
    )


ABCD_RE = re.compile(r'(?<![\d.])(\d{1,3}(?:,\d{3})+|\d{4,})(?![\d,]*\s*(?:골드|PP|%|라운드|레벨|번|개))')


def abcd(n):
    """큰 수 표시: 1,000 = 1A / 1,000,000 = 1B / 10^9 = 1C ... (1000 미만은 그대로)"""
    n = int(n)
    if abs(n) < 1000:
        return str(n)
    k, v = 0, abs(n)
    while v >= 1000:
        v /= 1000
        k += 1
    suf = ""
    while k > 0:                              # A~Z, 그 뒤로 AA, AB ...
        k -= 1
        suf = chr(ord("A") + k % 26) + suf
        k //= 26
    txt = f"{v:.2f}" if v < 10 else f"{v:.1f}" if v < 100 else f"{v:.0f}"
    txt = txt.rstrip("0").rstrip(".") if "." in txt else txt
    return ("-" if n < 0 else "") + txt + suf


def abcd_text(t):
    """글 속의 1000 이상 숫자(피해·체력)를 ABCD 표시로 (골드·PP·%·라운드 등은 그대로)"""
    if not t:
        return t
    t = str(t)

    def one(m):
        before = t[max(0, m.start() - 3):m.start()]
        if before.endswith(("레벨 ", "레벨", "Lv.", "Lv")):   # 레벨 숫자는 그대로
            return m.group(1)
        return abcd(int(m.group(1).replace(",", "")))
    return ABCD_RE.sub(one, t)


def hp_row(label, hp, max_hp, color, track, shield=0):
    pct = max(hp, 0) / max(max_hp, 1) * 100
    sh = f' <span style="color:#455a64;">+ 🛡️ {abcd(shield)}</span>' if shield > 0 else ""
    return (
        '<div style="display:flex;align-items:center;margin-bottom:10px;">'
        f'<div style="width:90px;font-weight:700;font-size:1.05rem;color:{color};">{label}</div>'
        f'<div style="flex:1;position:relative;height:34px;border-radius:17px;background:{track};overflow:hidden;">'
        f'<div style="width:{pct}%;height:100%;background:{color};transition:width 0.2s;"></div>'
        '<div style="position:absolute;inset:0;display:flex;align-items:center;'
        'justify-content:center;font-weight:800;font-size:1.15rem;color:#000;">'
        f'{abcd(max(hp, 0))} / {abcd(max_hp)}{sh}</div></div></div>'
    )


def status_row(who):
    """HP 아래에 걸려 있는 상태이상과 스택 수 (없으면 빈 글자)"""
    view = (s.get("st_view") or {}).get(who, {})
    chips = "".join(
        f'<span title="{html_escape(desc.replace(chr(10), " "))}" style="background:{color};color:#212121;border-radius:999px;'
        f'padding:2px 10px;font-size:14px;font-weight:800;white-space:nowrap">{icon} {name} {abcd(view[k])}</span>'
        for k, (icon, name, color, desc) in STATUS.items() if view.get(k, 0) > 0)
    return f'<div style="display:flex;flex-wrap:wrap;gap:6px;margin:0 0 10px 90px">{chips}</div>' if chips else ""


def draw_hp():
    if not s.queue:
        s.st_view = status_copy()
    # 첫째 줄: 내 HP(빨강), 둘째 줄: 상대 HP(파랑)
    hp_ph.markdown(
        hp_row("내 HP", s.my_hp, s.my_max, "#e53935", "#ffcdd2", s.get("my_shield", 0)) + status_row("my")
        + hp_row("상대 HP", s.opp_hp, opp_max_hp(s.level), "#1e88e5", "#bbdefb", s.get("opp_shield", 0)) + status_row("opp"),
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
        # 보호막: 체력보다 먼저 깎임 (최대체력과 상관없이 쌓이고, 턴이 끝나면 모두 사라짐)
        self.sh = {w: s.get(f"{w}_shield", 0) + sum(st_.get(f"{w}_sh", 0) for st_ in s.queue)
                   for w in ("my", "opp")}

    def step(self, msg, my=0, opp=0, pause=0.4, fx=None, ball="snow", speed=1.0, hit=False,
             raw=False, pierce=False):
        """hit: 상대방이 나에게 준 피해인지. 나의 보호막은 상대방의 피해(hit)만 막고,
        체력을 잃는 효과(저주·피의 희생·출혈 등)는 막지 못함. 상대의 보호막은 내가 주는 피해를 모두 막음
        raw: 악마의 지팡이를 이미 적용한 피해 / pierce: 보호막을 무시하는 피해 (상태이상 출혈)"""
        ch, shc = {}, {}
        if opp < 0 and ccount("revenge"):         # 복수심: 적이 받은 피해 기록 (보호막에 막힌 것 포함)
            s.opp_taken = s.get("opp_taken", 0) + (-opp)
        bleed = 0
        if my < 0 and ccount("bleed"):            # 출혈: 체력을 잃을 때마다 더
            bleed = BLEED_HP * ccount("bleed")                 # (체력을 잃는 효과라 보호막으로 못 막음)
            msg = f"{msg} · 🩸 깊은 상처 +{bleed}"
        tags = []
        if rcount("devilstaff") and not raw:      # 악마의 지팡이: 받는 피해 x1.5 (나와 상대 모두)
            if my < 0 and hit:               # 체력을 '잃는' 효과(저주·피의 희생 등)는 피해가 아니라 늘리지 않음
                my = -int(-my * DEVIL_MULT + 0.5)
            if opp < 0:
                opp = -int(-opp * DEVIL_MULT + 0.5)
            if my < 0 and hit or opp < 0:
                tags.append("🪄 x1.5")
        before_my = self.hp["my"]
        for who, n in (("my", my), ("opp", opp)):
            shc[who] = 0
            if n < 0 and self.sh[who] > 0 and (who == "opp" or hit) and not pierce:   # 보호막이 먼저 막음 (나는 상대 피해만)
                absorb = min(-n, self.sh[who])
                self.sh[who] -= absorb
                shc[who] = -absorb
                n += absorb
            if who == "my":
                n -= bleed
            top = self.my_max if who == "my" else max_of(who)
            new = min(max(self.hp[who] + n, 0), top)
            if who == "my" and n < 0 and new == 0 and self.hp["my"] > 0 and rcount("lifesupport") \
                    and not s.get("lifesup_used"):    # 생명 유지 장치: 한 번 체력 1로 버팀
                new = 1
                s.lifesup_used = True
                tags.append("🏥 생명 유지 장치! 체력 1로 버텼어요")
            ch[who] = new - self.hp[who]
            self.hp[who] = new
        mx = 0
        if ch["my"] < 0:
            s.hp_lost_lv = True                   # 저주 '죄책감' 판정: 이번 레벨에 체력을 잃었음
            if rcount("redcloak"):                # 붉은 망토: 받은 피해의 10배만큼 골드
                s.gold = s.get("gold", 0) + with_greed(-ch["my"] * REDCLOAK_MULT * rcount("redcloak"))
        if ch["my"] < 0 and ccount("shock") and self.my_max > 0:   # 저주 '충격': 최대체력 감소
            mx = -min(SHOCK_MAX * ccount("shock"), self.my_max)
            self.my_max += mx
            self.hp["my"] = min(self.hp["my"], self.my_max)
            msg = f"{msg} · ⚡ 최대체력 {mx}"
        if ch["my"] < 0 and rcount("braveheart") and before_my <= self.my_max / 2:   # 강심장의 반지
            up = BRAVEHEART_MAX * rcount("braveheart")
            mx += up
            self.my_max += up
            tags.append(f"❣️ 최대체력 +{up}")
        if ch["my"] < 0 and rcount("guardmark"):  # 보호의 징표: 체력을 잃으면 보호막
            g = GUARDMARK_N * rcount("guardmark")
            s.my_shield = s.get("my_shield", 0) + g
            self.sh["my"] += g
            tags.append(f"🔱 보호막 +{g}")
        if tags:
            msg = " · ".join([msg] + tags)
        self.steps.append({"msg": msg, "my": ch["my"], "opp": ch["opp"], "pause": pause, "fx": fx,
                           "ball": ball, "mx": mx, "my_sh": shc["my"], "opp_sh": shc["opp"],
                           "speed": speed, "st": status_copy()})
        if ch["my"] < 0 and ccount("bleed"):
            s.bleed_on = True                     # 출혈 시작 (이번 라운드 동안)
        # 부담감(절반): 이번 라운드에 처음으로 체력이 절반 이하가 되면 더 잃음
        if (ch["my"] < 0 and ccount("halfhp") and not s.get("halfhp_used") and self.hp["my"] > 0
                and before_my > self.my_max / 2 >= self.hp["my"]):
            s.halfhp_used = True
            n = HALFHP_LOSS * ccount("halfhp")
            self.step(f"😥 부담감! 체력 {n} 잃음", my=-n, pause=0.4, fx="hurt", speed=0.5)
        if ch["my"] < 0 and rcount("rageclaw") and self.hp["opp"] > 0:   # 분노의 발톱: 체력을 잃으면 반격
            n2, cm, cursed = curse_hit(CLAW_DMG * rcount("rageclaw"))
            self.step(f"🐾 분노의 발톱! 상대 피해 {n2:,}", opp=-n2, pause=0.3, fx="zap", speed=min(speed, 0.5))

    def do(self, what):                       # "end" / "clear" / "lose"
        self.steps.append({"do": what})

    def dead(self, who):
        return self.hp[who] <= 0


DRAIN_FRAMES = 10        # 체력 변화를 최대 몇 번에 나눠 그릴지 (그릴 때마다 서버가 화면을 보내서 적을수록 가벼움)
FAST_DRAIN_FRAMES = 4    # 고속 모드
ECO_DRAIN_FRAMES = 1     # 절약 모드: 한 번에 반영




def speed_mult():
    """고속 모드면 fast_rate(), 아니면 1"""
    return fast_rate() if s.get("fast") else 1.0


def animate(speed=1.0):
    """체력 변화량을 현재 HP에 반영. 변화량이 클수록 빠르게.
    최대 DRAIN_FRAMES번만 그림 (HP 막대는 CSS로 부드럽게 줄어들어서 적게 그려도 자연스러움)"""
    big = max(abs(s.my_delta), abs(s.opp_delta))
    if big == 0:
        return
    frames = min(big, ECO_DRAIN_FRAMES if s.get("eco") else (2 if fast_rate() <= FAST_MODE / 4 else FAST_DRAIN_FRAMES) if s.get("fast") else DRAIN_FRAMES)
    chunk = {who: max(1, -(-abs(s[f"{who}_delta"]) // frames)) for who in ("my", "opp")}
    interval = DRAIN_TIME * speed / frames     # speed 0.25: 4배 빠르게 (능력의 무게·피의 희생)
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


def revive_kind():
    """부활할 수 있으면 종류를 돌려줌: 도박꾼의 심장(50%) 먼저, 실패하면 수명의 토파즈(1회)"""
    if s.my_max <= 0 or s.get("revived_now"):
        return None
    if rcount("gheart") and random.random() < GHEART_P:
        return "gheart"
    if rcount("topaz") and not s.get("topaz_used"):
        return "topaz"
    return None


def run_queue(head, default):
    """쌓아 둔 로그·체력 변화를 순서대로 처리 (버튼을 눌러 화면이 다시 그려져도 이어서 진행)"""
    animate(speed_mult())                     # 끊겼던 변화가 있으면 마저 반영
    while s.queue:
        st_ = s.queue.pop(0)
        if s.get("fast") and "do" not in st_:  # 고속 모드: 이 로그의 모든 대기 시간을 fast_rate배로
            st_ = {**st_, "speed": st_.get("speed", 1.0) * fast_rate()}
        if "do" in st_:
            s.head_msg = None
            if st_["do"] == "end" and s.opp_hp + s.opp_delta <= 0 and s.my_hp + s.my_delta > 0:
                start_death("op")                 # 반격 피해 등으로 상대가 이미 쓰러짐
                clear_level()
            elif st_["do"] == "end":
                end_round()
            elif st_["do"] == "clear":
                start_death("op")                 # 사망 모션: 상대 위에 해골 (이미 시작했으면 그대로)
                clear_level()
            elif (rv := revive_kind()) and ccount("reviveblock"):   # 저주 '부활 차단': 부활 실패
                if rv == "topaz":
                    s.topaz_used = True           # 토파즈 부활도 써 버림
                s.curses["reviveblock"] -= 1      # 한 번 막으면 사라짐
                if not s.curses["reviveblock"]:
                    del s.curses["reviveblock"]
                head.subheader("🚫 부활 차단! 부활하지 못했어요")
                time.sleep(1.2 * speed_mult())
                start_death("me")
                s.over_reason = "lose"
                day_add(dead=1)                   # 일일퀘스트 '사망하기'
                s.phase = "lose"
            elif rv:                              # 도박꾼의 심장(50%) / 수명의 토파즈(1회): 절반 체력으로 부활
                rmsg = ("💗 도박꾼의 심장! 절반의 체력으로 부활했어요" if rv == "gheart"
                        else "🟡 수명의 토파즈! 절반의 체력으로 부활했어요")
                if rv == "topaz":
                    s.topaz_used = True
                s.queue = [x for x in s.queue if "do" not in x or x["do"] != "lose"]
                s.my_delta = 0
                s.my_hp = max(1, s.my_max // 2)
                s.death = None                    # 해골 모션 취소
                s.revived_now = True
                draw_hp()
                draw_scene("heal")
                head.subheader(rmsg)
                s.head_msg = rmsg
                time.sleep(1.2 * speed_mult())
                s.revived_now = False
                if s.phase == "throw" and s.throw_pending:   # 던지는 도중 쓰러졌으면 그 턴은 끝
                    end_round()
                    st.rerun()
                continue
            else:
                start_death("me")                 # 사망 모션: 내 위에 해골
                s.over_reason = "lose"
                day_add(dead=1)                   # 일일퀘스트 '사망하기'
                s.phase = "lose"
            st.rerun()
        s.my_delta += st_["my"]
        s.opp_delta += st_["opp"]
        s.my_shield = max(0, s.get("my_shield", 0) + st_.get("my_sh", 0))    # 보호막이 막은 만큼 줄어듦
        s.opp_shield = max(0, s.get("opp_shield", 0) + st_.get("opp_sh", 0))
        if st_.get("mx"):                         # 저주 '충격': 최대체력이 줄어듦
            s.my_max = max(0, s.my_max + st_["mx"])
        s.head_msg = st_["msg"]
        head.subheader(abcd_text(st_["msg"]))
        fx = st_.get("fx")
        if fx:
            draw_scene(fx, st_.get("ball"))   # 눈덩이가 날아가는 동안 기다렸다가 HP 반영
            time.sleep({"me": 0.5, "me2": 0.75, "miss": 0.6, "opp": 0.5, "dodge": 0.5,
                        "reflect": 1.0}.get(fx, 0.25) * st_.get("speed", 1.0))
        else:
            time.sleep(0.25 * st_.get("speed", 1.0))
        if "st" in st_ and st_["st"] != s.get("st_view"):   # 상태이상은 그 로그가 나올 때 화면에 반영
            s.st_view = st_["st"]
            draw_hp()
        animate(st_.get("speed", 1.0))
        if s.my_hp > s.my_max:                    # 최대체력이 줄어 넘친 체력은 잘라냄
            s.my_hp = s.my_max
            draw_hp()
        time.sleep(st_["pause"] * st_.get("speed", 1.0))
    if (s.phase in ("show", "pick", "throw") and s.get("opp_hp", 1) + s.get("opp_delta", 0) <= 0
            and s.my_hp + s.my_delta > 0 and not s.queue):   # 턴 시작 반격 등으로 상대가 쓰러졌으면 클리어
        start_death("op")
        clear_level()
        st.rerun()
    if s.head_msg:
        s.head_msg = None
        head.subheader(default)


def compute_throw():
    """던지기 화면의 피해 계산 (화면 표시와 실제 던지기에 같이 사용)"""
    c = {}
    act = {s.abilities[i] for i in s.active}
    if rcount("guardsuit") and relic_ab_owned("guardsuit") and act & {"padding", "roll"}:
        act |= {"padding", "roll"}            # 절대방어자의 옷: 패딩 착용 ↔ 구르기 함께 적용
    c["act"] = act
    pebble = eff("pebble")                                     # 상시
    devil_on = "devildeal" in s.get("ab_used_turn", [])        # 이번 턴 악마와의 거래를 썼는지
    rock = eff("rock") if "rock" in act else 0                 # 던지는 모든 눈덩이에 (양손잡이면 각각)
    if rock and devil_on and rcount("demonrock"):             # 악마의 짱돌
        rock = int(rock * DEMON_BIG)
    padding = eff("padding") if "padding" in act else 0
    if padding and devil_on and rcount("demonarmor"):         # 악마의 갑옷
        padding = int(padding * DEMON_BIG)
    reflect = "reflect" in act
    swap_bonus = eff("swap") if s.swap_from is not None else 0   # 교체된 눈덩이 추가피해
    if swap_bonus and devil_on and rcount("demonswap"):       # 악마의 교체
        swap_bonus = int(swap_bonus * DEMON_BIG)
    swap_bonus = extra_dmg(swap_bonus)                         # 잠재력 '추가피해 강화'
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
        if i in s.get("radar_found", []) and (rcount("radaramp") or s.get("radar_all")):   # 증폭 레이더
            base = int(base * (100 + RADARAMP_RATE) / 100 + 0.5)
        # 눈보라 → 그 위에 자갈돌·짱돌·교체 추가피해 (표시는 합쳐서 하나: 1+11)
        plus = storm_val(base) - base + pebble + rock + swap_bonus
        if first and rcount("yeti") and storm_stage() and not s.get("yeti_used"):   # 설인의 형상
            plus += YETI_PLUS * rcount("yeti")
        if not rock and split_used < split_n and split_v:   # 분열 짱돌
            plus += split_v
            split_used += 1
        if s.get("sac_lost"):                 # 피의 희생: 잃은 체력 1당 피해 증가
            sac_e = eff("sacrifice")
            if rcount("demonheart"):          # 악마의 심장: 악마와의 거래 1회당 피의 희생 증가량 +44%
                sac_e = int(sac_e * (1 + 0.44 * s.get("devil_uses", 0)))
            plus = int((base + plus) * (100 + sac_e * s.sac_lost) / 100 + 0.5) - base
        if "roll" in act and rcount("rollatk"):   # 공격 구르기: 구르기 사용시 피해 +20%
            plus = int((base + plus) * (100 + ROLLATK_RATE) / 100 + 0.5) - base
        if s.swap_from is not None:               # 교체된 눈덩이
            if rcount("swapgreed"):               # 욕심 교체: 교체 전 눈덩이 피해의 절반
                plus += s.balls[s.swap_from]["v"] // 2
            if rcount("swapamp"):                 # 증폭 교체: +20%
                plus = int((base + plus) * (100 + SWAPAMP_RATE) / 100 + 0.5) - base
        if s.turn == 1 and rcount("weightbob"):   # 무게 추: 첫 턴 +20% (1개마다)
            plus = int((base + plus) * (100 + WEIGHTBOB_RATE * rcount("weightbob")) / 100 + 0.5) - base
        if s.get("pizza_on"):                     # 피자 붕어빵: +50%
            plus = int((base + plus) * (100 + PIZZA_RATE) / 100 + 0.5) - base
        if b.get("frost") and frozen() and rcount("icetome") and relic_ab_owned("icetome"):
            plus = (base + plus) * ICETOME_MULT - base   # 얼음 마법사의 고서: 빙결 중 동결된 눈덩이 +200%
        if devil_on and b.get("frost") and rcount("demonfrost"):   # 악마의 동결
            plus = int((base + plus) * DEMON_44 + 0.5) - base
        if devil_on and b.get("merged") and rcount("demonmerge"):  # 악마의 결합
            plus = int((base + plus) * DEMON_44 + 0.5) - base
        if b.get("ench") and s.get("devil_turn_n") and rcount("demonench"):   # 악마의 마법 부여
            plus = int((base + plus) * DEMON_444 + 0.5) - base
        if b.get("ench") and "magicup" in act and combo_on("greatench"):   # 대마법 부여 증폭: +300%
            plus = (base + plus) * 4 - base
        first = False
        my_base.append(base)
        my_final.append(base + plus)
        my_text[i] = f"{base}+{plus}" if plus else f"{base}"
    c["split"] = (split_n - split_used, split_v)  # 던진 뒤 남는 분열 짱돌
    # 추가피해 (배율·치명타·빙결의 영향을 받지 않고 마지막에 더해짐): 강타 짱돌·거대 짱돌
    bonus = 0
    if s.ambi_used and rcount("ambismash") and my_final:   # 강타 양손잡이: 던진 눈덩이마다
        bonus += int(opp_max_hp(s.level) * SMASH_MAX_RATE) * len(my_final)
    if rock and my_final and s.get("trap_hit") and rcount("thornrock") and relic_ab_owned("thornrock"):
        bonus += int((opp_max_hp(s.level) - logical_hp("opp")) * THORNROCK_RATE) * len(my_final)   # 가시 박힌 짱돌: 눈덩이마다
    if rock and my_final:
        if rcount("rocksmash"):
            bonus += int((opp_max_hp(s.level) - logical_hp("opp")) * ROCKSMASH_RATE) * len(my_final)   # 던진 눈덩이마다
        if rcount("rockgiant"):
            bonus += int(opp_max_hp(s.level) * ROCKGIANT_RATE) * len(my_final)
    if bonus and devil_on and rcount("demonrock"):            # 악마의 짱돌: 짱돌 추가피해 +44%
        bonus = int(bonus * DEMON_44 + 0.5)
    bonus = extra_dmg(bonus)                                   # 잠재력 '추가피해 강화'
    c["bonus"] = bonus
    if bonus and s.my_idxs:                   # 화면 표시: 추가피해는 첫 눈덩이에 +로 함께
        i0 = s.my_idxs[0]
        b0, f0 = my_base[0], my_final[0]
        my_text[i0] = f"{b0}+{f0 - b0 + bonus}"
    final_mult = 1.0
    if devil_on and "focus" in act and rcount("demonfocus"):   # 악마의 집중: 모든 눈덩이 +444%
        final_mult *= DEMON_444
    if rcount("devilpen"):                                      # 악마의 볼펜: 악마 유물 1개당 최종 피해 +4%
        final_mult *= 1 + DEMON_4 * demon_count()
    if devil_on and s.get("blessed_turn") and rcount("demonbless"):   # 악마의 축복: 악마거래 1회당 +4%
        final_mult *= 1 + DEMON_4 * s.get("devil_uses", 0)
    if final_mult != 1.0:
        my_final = [int(v * final_mult + 0.5) for v in my_final]
    c["my_text"], c["my_final"], c["my_base"] = my_text, my_final, my_base
    c["total"] = sum(my_final)
    # 치명타 확률: 정밀 훈련(상시) + 집중 사격(이번 눈덩이)
    # 100%를 넘은 확률은 치명타 피해 배율로 전환 (예: 120% → 확률 100% + 피해 2.2배)
    focus_eff = eff("focus") * (5 if rcount("focuscharge") and "powerfocus" in s.get("ab_used_turn", []) else 1)  # 초집중 사격
    raw = eff("precision") + (focus_eff if "focus" in act else 0) + s.get("perm_crit", 0)   # 집중 출혈
    raw = max(0, raw - TENSE_P * ccount("tense"))              # 저주 '긴장'
    c["tense"] = ccount("tense") > 0
    c["crit_p"] = min(raw, 100) / 100
    if "focus" in act and rcount("focussure"):    # 확신의 사격: 반드시 치명타
        c["crit_p"] = 1
    c["crit_mult"] = CRIT_MULT + max(raw - 100, 0) / 100
    if "focus" in act and rcount("focusamp"):     # 증폭 사격: 치명타 피해 +200%
        c["crit_mult"] += FOCUSAMP_CRIT
    # 빙결 강화: 상대가 받는 피해 배율 (치명타 배율과 곱해서 적용)
    c["freeze_mult"] = (100 + eff("freeze")) / 100 if freeze_hurt() else 1
    if freeze_hurt() and devil_on and rcount("demonfreeze"):        # 악마의 빙결: 적이 받는 피해 +444%
        c["freeze_mult"] = round(c["freeze_mult"] * DEMON_444, 2)
    if "focus" in act and rcount("focusweak"):    # 약점 분석 사격: 받는 피해 +20%
        c["freeze_mult"] = round(c["freeze_mult"] * FOCUSWEAK_RATE, 2)

    ai_b = s.balls[s.ai_idx] if s.ai_idx is not None else None
    ai_attack = ai_b is not None
    ai_final, ai_text = 0, ""
    if ai_attack:
        av = ai_b["v"]
        if s.ambi_used and rcount("ambicurse") and s.ai_idx not in s.my_idxs:   # 저주 양손잡이
            av = int(av * (1 - AMBICURSE_RATE) + 0.5)
        sv = storm_val(av, opp=True)             # 눈보라 적용 (저주 '눈보라의 축복'이면 더 강함)
        if s.get("freeze_weak"):                  # 저주의 빙결: 빙결이 끝난 뒤 다음 적 피해 -50%
            sv = int(sv * (1 - FREEZECURSE_RATE) + 0.5)
        sv0 = sv
        if ccount("revenge"):                     # 복수심: 적이 이번 라운드에 받은 피해의 10%만큼 (1개마다)
            sv += int(s.get("opp_taken", 0) * REVENGE_RATE * ccount("revenge") + 0.5)
        if ccount("enlighten") and storm_stage():  # 눈보라의 계몽: 눈보라 중 나의 눈덩이 피해만큼 (1개마다)
            sv += c["total"] * ccount("enlighten")
        raw_ = sv
        if padding and rcount("padleather"):      # 패딩 가죽: 패딩 착용시 상대 피해 -50% (그다음 감소량)
            sv = int(sv * (1 - PADLEATHER_RATE) + 0.5)
        ai_final = max(0, sv - padding)
        c["ai_raw"] = raw_                    # 패딩으로 줄이기 전 피해 (악마의 외투)
        c["pad_saved"] = sv0 - ai_final if padding else 0   # 패딩 착용으로 줄인 피해 (탄력 패딩)
        if padding:
            ai_text = str(ai_final)               # 패딩 착용 시 계산된 값으로 표시 (예: 9 → 5, 3 → 0)
        elif sv < ai_b["v"]:
            ai_text = str(sv)                     # 줄어든 피해는 계산된 값으로 (저주 양손잡이·저주의 빙결)
        elif sv != ai_b["v"]:
            ai_text = f"{ai_b['v']}+{sv - ai_b['v']}"   # 눈보라: 3 → 3+5 → 3+13
        else:
            ai_text = str(ai_b["v"])
        # 반사 피해: 눈보라 + 반사 강화 + 원한의 거울(내 눈덩이 피해) → 증폭의 거울 +20%
        rn = int(storm_val(av) * (100 + eff("reflect")) / 100 + 0.5)   # 반사 강화: 피해 +10%씩
        rn += c["total"] if rcount("mirrorgrudge") else 0               # 원한의 거울
        if devil_on and rcount("demonmirror"):                          # 악마의 거울: 반사 피해 +444%
            rn = int(rn * DEMON_444)
        c["reflect_n"] = rn
        if reflect and rn != ai_b["v"]:           # 반사: 추가피해를 + 형태로 표시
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
    if "roll" in act and devil_on and rcount("demoncloak"):    # 악마의 외투: 모든 눈덩이 회피
        c["ai_giant"] = False
        dodge = 1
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

    exec_ready = [False]                                      # 확신의 죽음

    def my_part():
        """나의 눈덩이 (상대가 쓰러지면 True)"""
        after = []
        if not c["my_final"]:
            return False
        over_, keep = status_tick(p, "my")    # 상태이상: 내가 던지기 전
        if over_:
            return True
        if rcount("rocksplit"):               # 분열 짱돌: 던질 때 남은 개수 갱신
            s.split_left, s.split_val = c["split"]
        if rcount("yeti") and storm_stage():
            s.yeti_used = True                # 설인의 형상은 눈보라 첫 눈덩이만
        if "bloodlust" in c["act"] and rcount("demonlust"):   # 악마의 살기: 던질 때 지금 체력의 44%를 잃음
            lost = int(p.hp["my"] * 0.44)
            if lost:
                p.step(f"🗡️ 악마의 살기! 체력 {lost:,} 잃음", my=-lost, pause=0.4, fx="hurt")
                if p.dead("my"):
                    p.do("lose")
                    return True
        if random.random() < miss_p:
            p.step("나의 눈덩이! 저주! 빗나갔어요! 총 피해 0", pause=0.8, fx="miss", ball="|".join(my_ts[:2]))
            return False
        if random.random() < evade_p:
            p.step("💨 상대방의 회피!", pause=0.8, fx="miss",
                   ball="|".join(my_ts[:2]))
            return False
        total = c["total"]
        crit = random.random() < c["crit_p"]                 # 치명타: 2배 (+ 초과 확률만큼)
        fz = c["freeze_mult"] > 1                            # 빙결 강화·약점 분석 사격: 받는 피해 증가
        fz_name = "약점 분석" if not (freeze_hurt() and eff("freeze")) else "빙결"
        # 배율은 곱해서 적용 (예: 치명타 2배 x 빙결 1.5배 = 3배), 소수점은 반올림
        m = round((c["crit_mult"] if crit else 1) * c["freeze_mult"], 2)
        if crit and "bloodlust" in c["act"]:                  # 살기의 축복: 치명타면 피해 더 증가
            bl = int(eff("bloodlust") * DEMON_444) if rcount("demonlust") else eff("bloodlust")   # 악마의 살기
            m = round(m * (100 + bl) / 100, 2)
        if "bloodlust" in c["act"]:
            if s.get("blessed_turn") and rcount("blessrobe") and relic_ab_owned("blessrobe"):
                m = round(m * COMBO_MULT, 2)                   # 축복자의 옷: 피해 +200%
                after.append("👘 축복자의 옷! 피해 +200%")
            if "focus" in c["act"] and rcount("lustlens") and relic_ab_owned("lustlens"):
                m = round(m * COMBO_MULT, 2)                   # 살기의 렌즈: 피해 +200%
                after.append("🔍 살기의 렌즈! 피해 +200%")
        if crit and rcount("lustcycle") and "bloodlust" in s.abilities:   # 살기의 순환: 쿨타임 -1
            bi = s.abilities.index("bloodlust")
            if s.cd[bi]:
                s.cd[bi] -= 1
                after.append("♻️ 살기의 순환! 살기의 축복 쿨타임 -1")
        if rcount("blackskull") and p.hp["my"] <= p.my_max / 2:   # 검은 해골: 체력 50% 이하면 피해 +100%
            m = round(m * BLACKSKULL_MULT, 2)
            after.append("☠️ 검은 해골! 피해 +100%")
        if m != 1:
            total = int(total * m + 0.5)
        total += c["bonus"]                                  # 추가피해: 배율 뒤에 그대로 더함
        raw_total = total
        total = weaken(total, keep)                          # 약화·중독: 피해 감소
        ex_ = int(c["bonus"] * total / raw_total + 0.5) if raw_total > 0 else 0   # 그중 추가피해
        total, cm, cursed = curse_hit(total, bonus=ex_)                 # 저주로 줄어드는 피해
        if cursed:
            parts = ["저주"] + (["치명타"] if crit else []) + ([fz_name] if fz else [])
            msg = "나의 눈덩이! " + hit_tail(parts, m * cm, total)
        elif crit or fz:
            label = f"{fz_name} & 치명타!" if crit and fz else f"{fz_name}!" if fz else "치명타!"
            msg = f"나의 눈덩이! {label} {m:g}배 피해! 총 피해 {total}"
        else:
            # 보정(+/-)이 있거나 2개를 던졌으면 합계를 "총 피해"로 알려줌
            my_mod = len(c["my_final"]) > 1 or total != sum(c["my_base"])
            msg = f"내 눈덩이! {'총 피해' if my_mod else '피해'} {total}"
        if c["bonus"]:
            msg += f" (추가피해 {c['bonus']:,} 포함)"
        up = 100 + (eff("magicup") if "magicup" in c["act"] else 0)   # 마법 증폭
        for i in s.my_idxs:                                  # 마법 눈덩이: 맞은 상대에게 상태이상
            mg_, up_on = my_magic(i), up > 100
            up_ = 100 + (up - 100) * (2 if len(mg_) >= 2 and rcount("magicdouble") else 1)   # 마법 중첩 증폭
            msg += "".join(" · " + x for x in magic_hit(
                "opp", s.balls[i]["v"], mg_, up_,
                devil_up=DEMON_444 if up_on and devil_turn() and rcount("demonmagicup") else 1,   # 악마의 마법 증폭
                re_amp=MAGICRE_AMP if up_on and rcount("magicre") else 0))   # 마법 재증폭
        pierce_ = "magicup" in c["act"] and rcount("magicpierce") > 0        # 마법 관통: 보호막 무시
        if pierce_ and p.sh["opp"] > 0:
            msg += " · 🏹 보호막 무시"
        if len(my_ts) > 1:                                 # 양손잡이: 눈덩이 2개를 차례로 던짐
            p.step(msg, opp=-total, fx="me2", ball="|".join(my_ts[:2]), pierce=pierce_)
        else:
            p.step(msg, opp=-total, fx="me", ball=my_ts[0], pierce=pierce_)
        for a_msg in after:
            p.step(a_msg, pause=0.4)
        if rcount("execsword") and 0 < p.hp["opp"] <= opp_max_hp(s.level) * EXECSWORD_LINE:   # 처형의 검
            p.step("🪓 처형의 검! 상대를 처형했어요", opp=-(p.hp["opp"] + p.sh["opp"]), pause=0.8, fx="zap")
        if p.dead("opp"):
            p.do("clear")
            return True
        if rcount("redwine") and p.hp["my"] <= p.my_max / 2:   # 레드 와인: 체력 50% 이하면 흡혈
            h, _ = curse_heal(int(total * REDWINE_RATE), p.hp["my"])
            if h:
                p.step(f"🍷 레드 와인! 체력 {h:,} 회복", my=h, pause=0.4, fx="heal")
        if "bloodlust" in c["act"]:
            if rcount("lustvamp"):                         # 흡혈의 살기: 준 피해의 10% 회복
                h, _ = curse_heal(int(total * LUSTVAMP_RATE), p.hp["my"])
                if h:
                    p.step(f"🧛 흡혈의 살기! 체력 {h:,} 회복", my=h, pause=0.4, fx="heal")
            if rcount("lustexec"):
                exec_ready[0] = True                       # 확신의 죽음: 턴 종료시 판정
        return False

    def opp_part():
        """상대의 눈덩이 (누군가 쓰러지면 True)"""
        ai_b, keep = c["ai_b"], (1, 0)
        if c["ai_attack"] and s.get("trap_hit"):      # 가시 함정이 발동한 턴: 상대가 던지기 전에 한 번 더
            if strike(p, "🌵 가시에 찔렸어요!", more_of("trap", "m"), "bleeding", more_of("trap", "k"), more_of("trap", "q"), pause=0.4):
                return True
        if c["ai_attack"]:
            over_, keep = status_tick(p, "opp")   # 상태이상: 상대가 던지기 전
            if over_:
                return True
        if c["ai_attack"] and c["reflect"]:
            # 반사: 상대 눈덩이를 그대로 상대에게 (강화 시 추가피해)
            n = weaken(c["reflect_n"], keep)
            n2, cm, cursed = curse_hit(n)
            msg = (f"🪞 반사! " + hit_tail(["저주"], cm, n2) if cursed
                   else f"🪞 반사! 상대 {'총 피해' if n2 != ai_b['v'] else '피해'} {n2}")
            msg += "".join(" · " + x for x in magic_hit("opp", ai_b["v"], ai_b.get("magic")))   # 마법도 반사
            p.step(msg, opp=-n2, fx="reflect", ball=ai_b["t"])
            if ("devildeal" in s.get("ab_used_turn", []) and rcount("demonmirror")
                    and p.hp["my"] < p.my_max):      # 악마의 거울: 반사 피해만큼 회복
                h, _ = curse_heal(n2, p.hp["my"])
                p.step(f"🪞 악마의 거울! 체력 {h} 회복", my=h, fx="heal")
            if p.dead("opp"):
                p.do("clear")
                return True
        elif c["ai_attack"]:
            if random.random() < c["dodge_p"]:
                p.step("🌀 나의 회피!", pause=0.8, fx="dodge", ball=ai_b["t"])
                if "roll" in c["act"] and devil_turn() and rcount("demoncloak"):   # 악마의 외투: 피한 피해의 444% 반사
                    n2, cm, cursed = curse_hit(int(weaken(c["ai_raw"], keep) * 4.44 + 0.5))
                    p.step(f"🧥 악마의 외투! 상대 피해 {n2:,}", opp=-n2, pause=0.4, fx="reflect", ball=ai_b["t"])
                    if p.dead("opp"):
                        p.do("clear")
                        return True
                if rcount("roguedagger"):             # 도적의 단검: 회피하면 적 현재 체력의 4% (최소 1)
                    ex_ = extra_dmg(max(1, int(p.hp["opp"] * ROGUE_RATE)))   # 추가피해
                    n2, cm, cursed = curse_hit(ex_, bonus=ex_)
                    p.step(f"🔪 도적의 단검! 상대 추가피해 {n2:,}", opp=-n2, pause=0.4, fx="zap")
                    if p.dead("opp"):
                        p.do("clear")
                        return True
                if rcount("easecloak") and p.hp["my"] < p.my_max:   # 여유의 망토: 회피하면 회복
                    h, _ = curse_heal(EASECLOAK_HP * rcount("easecloak"), p.hp["my"])
                    p.step(f"🥋 여유의 망토! 체력 {h} 회복", my=h, pause=0.4, fx="heal")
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
                n = take_up("my", weaken(c["ai_final"], keep))
                p.step(f"상대의 눈덩이! {'총 피해' if n != ai_b['v'] else '피해'} {n}"
                       + "".join(" · " + x for x in magic_hit("my", ai_b["v"], ai_b.get("magic"))),
                       my=-n, pause=0.8 if n == 0 else 0.4, fx="opp", ball=ai_b["t"], hit=True)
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
                if saved and devil_turn() and rcount("demonarmor"):   # 악마의 갑옷: 줄인 피해의 44% 반사
                    n2, cm, cursed = curse_hit(int(saved * 0.44 + 0.5))
                    p.step(f"🛡️ 악마의 갑옷! 상대 피해 {n2:,}", opp=-n2, pause=0.4, fx="reflect", ball=ai_b["t"])
                    if p.dead("opp"):
                        p.do("clear")
                        return True
                if saved and rcount("padbounce"):     # 탄력 패딩: 줄인 피해만큼 상대에게
                    n2, cm, cursed = curse_hit(saved)
                    p.step(f"🎈 탄력 패딩! 상대 피해 {n2:,}", opp=-n2, pause=0.4, fx="reflect", ball=ai_b["t"])
                    if p.dead("opp"):
                        p.do("clear")
                        return True
        return False

    def throw(who):
        """한쪽이 던지고, 던진 쪽의 둔화·약화·손상을 1 줄임 (던지지 않았으면 그대로). 누군가 쓰러지면 True"""
        had = [k for k in TURN_STATUS if st_n(who, k)]
        over = my_part() if who == "my" else opp_part()
        if not over and (c["my_final"] if who == "my" else c["ai_attack"]):
            status_thrown(who, had)
        return over

    if c["ai_attack"] and s.get("freeze_weak"):
        s.freeze_weak = False                                 # 저주의 빙결은 한 번만
    swift = ccount("swift") and s.turn == 1               # 저주 '신속': 첫 턴은 상대가 먼저
    opp_first = bool(swift or random.random() < first_p)
    first_msg = "💨 신속! 첫 턴은 상대가 먼저 던져요" if swift else "⚔️ 선제 타격! 상대가 먼저 던져요"
    my_sw = bool(c["my_final"]) and any("swift" in my_magic(i) for i in s.my_idxs)   # 신속 눈덩이
    opp_sw = bool(c["ai_attack"]) and "swift" in (c["ai_b"].get("magic") or {})
    would_lose = opp_first or st_n("my", "slow")
    for who_, on_ in (("my", my_sw), ("opp", opp_sw)):
        if on_:
            (s.get("status") or {}).get(who_, {}).pop("slow", None)
    if my_sw != opp_sw:                                   # 한쪽만 신속이면 그쪽이 먼저
        opp_first, first_msg = opp_sw, "⚡ 신속 눈덩이! 상대가 먼저 던져요"
        if my_sw and would_lose:
            p.step("⚡ 신속 눈덩이! 내가 먼저 던져요", pause=0.5)
    elif st_n("opp", "slow"):                             # 둔화: 먼저 던질 수 없음 (둘 다 둔화면 원래대로 내가 먼저)
        opp_first = False
    elif st_n("my", "slow") and not opp_first:
        opp_first, first_msg = True, "🐌 둔화! 상대가 먼저 던져요"
    if c["ai_attack"] and opp_first:                      # 선제 타격: 상대가 먼저 던짐
        p.step(first_msg, pause=0.6)
        if throw("opp") or throw("my"):
            return p.steps
    elif throw("my") or throw("opp"):
        return p.steps
    if rcount("potato") and 0 < p.hp["my"] < p.my_max:       # 감자: 턴 종료시 회복
        h, _ = curse_heal(POTATO_HP * rcount("potato"), p.hp["my"])
        p.step(f"🥔 감자! 체력 {h} 회복", my=h, pause=0.4, fx="heal")
    if exec_ready[0] and 0 < p.hp["opp"] <= opp_max_hp(s.level) * LUSTEXEC_LINE:   # 확신의 죽음: 처형
        p.step("⚰️ 확신의 죽음! 상대를 처형했어요", opp=-(p.hp["opp"] + p.sh["opp"]), pause=0.8, fx="zap")
        p.do("clear")
        return p.steps
    p.do("end")
    return p.steps


if s.phase == "start_pending":            # 능력 선택 직후 자동 저장된 기록을 불러옴: 다음 레벨 시작
    start_level(s.level + 1)
    st.rerun()                            # 위쪽 레벨 표시도 새 레벨로
draw_hp()
draw_scene()                              # 게임을 시작한 뒤에는 능력 선택·무한모드·패배 화면에서도 계속
st.divider()

# 능력 선택 결과(랜덤 훈련·벼락부자·정화): 다음 레벨 첫 화면에서 한 번만, 눈보라 알림과 같은 자리
if s.get("gain_msg"):
    st.success(s.gain_msg)
    s.gain_msg = None

# 정화자의 장갑이 발동한 라운드의 첫 턴: 고속 모드에서는 로그가 금방 지나가서 알림을 계속 띄워 둠
if s.get("glove_msg") and s.turn == 1 and s.phase in ("show", "pick", "throw"):
    st.success(s.glove_msg)

# 눈보라: 레벨을 클리어하기 전까지 알림을 계속 띄워 둠 (장면 아래, "레벨 클리어!"와 같은 자리)
if s.phase in ("show", "pick", "throw") and storm_stage():
    _b = 1 + ccount("stormup")
    st.warning(f"눈보라! 눈덩이 피해 +{STORM_PLUS}"
               + (f" 그리고 {storm_mult()}배!" if storm_stage() >= 2 else "")
               + (f" (상대 눈덩이 +{STORM_PLUS * _b}" + (f" 그리고 {1 + (storm_mult() - 1) * _b}배" if storm_stage() >= 2 else "")
                  + ")" if _b > 1 else ""), icon="🌨️")

# 거대 눈덩이가 이번 판에서 처음 나온 턴에만: 피할 수 없다는 안내 (눈보라 알림과 같은 자리)
if s.phase in ("show", "pick", "throw") and any(b["t"] in ("giant", "giant_ice") for b in s.balls):
    if s.get("giant_tip") is None:
        s.giant_tip = (s.level, s.turn)
    if s.giant_tip == (s.level, s.turn):
        st.warning("거대 눈덩이 등장! 거대 눈덩이는 피할 수 없어요", icon="⚠️")

# 마법 눈덩이가 이번 판에서 처음 나온 턴에만: 마법의 효과와 상태이상 설명 (마법마다 한 번씩)
if s.phase in ("show", "pick", "throw"):
    if s.get("magic_tip") is None:
        s.magic_tip = {}
    _now = f"{s.level}-{s.turn}"
    _seen = [k for b in s.balls for k in (b.get("magic") or {})] + (["devil"] if s.get("devil_turn_n") else [])
    for _k in dict.fromkeys(_seen):
        s.magic_tip.setdefault(_k, _now)
    for _k, _t in s.magic_tip.items():
        if _t == _now and _k in MAGIC:
            st.warning(f"{MAGIC_LABEL[_k][1]} 눈덩이 등장! {MAGIC[_k]}"
                       + (f"  \n{STATUS[_k][1]}: {STATUS[_k][3].replace(chr(10), ' ')}" if _k in STATUS else ""),
                       icon=MAGIC_LABEL[_k][0])

# ---------------------------------------------------------------- 레벨 클리어: 능력 선택
if s.phase == "victory":
    st.success(f"🏆 클리어! {FINAL_LEVEL}라운드까지 모두 이겼어요!" + gold_note())
    st.subheader("무한모드에 도전할까요?")
    st.write(f"지금 가진 능력을 그대로 가지고 {FINAL_LEVEL + 1}라운드부터 계속 싸워요. "
             "상대 HP는 라운드가 오를수록 점점 더 많이 늘어나요.")
    c1, c2 = st.columns(2)
    if c1.button("♾️ 무한모드 도전", key="bigbtn_endless", use_container_width=True):
        s.endless = True
        s.offer = pick_offer(ability_offer_n())           # 무한모드 전용 능력(탐욕)도 나올 수 있게 다시 뽑음
        s.phase = "clear"                 # 평소처럼 능력을 하나 고른 뒤 레벨 11 시작
        st.rerun()
    if c2.button("🏳️ 포기하기", key="bigbtn_restart", use_container_width=True):
        quit_dialog(FINAL_LEVEL)          # 마지막 레벨까지 모두 깬 상태에서 포기
    st.stop()

if s.phase == "curse":
    st.success(f"🎉 {s.level}라운드 클리어!" + gold_note())
    _cn = curses_per_round(s.level)
    if _cn > 1:
        _ci = _cn - s.get("curse_left", 1) + 1
        st.subheader(f"저주를 하나 고르세요 ({len(s.curse_offer)}가지 중 1) · {_ci}/{_cn}번째")
    else:
        st.subheader(f"저주를 하나 고르세요 ({len(s.curse_offer)}가지 중 1)")
    if s.get("curse_msg") and s.get("curse_left", 1) < _cn:   # 앞에서 고른 저주의 효과 안내
        st.warning(s.curse_msg)
    cols = st.columns(3)
    for slot, (c, k) in enumerate(zip(cols, s.curse_offer)):
        c.markdown(curse_card(k), unsafe_allow_html=True)
        if c.button("선택", key=f"cu_{k}" if s.curse_offer.count(k) == 1 else f"cu_{k}_{slot}",
                    use_container_width=True):
            got = "  \n".join(take_curse(k))
            s.curse_msg = "  \n".join(x for x in (s.get("curse_msg"), got) if x) or None
            curse_next()
            st.rerun()
    st.write("")
    st.markdown(f"**💰 보유 골드: {s.gold:,}골드**")
    if s.get("shop_msg"):
        st.warning(s.shop_msg)
    cr, cs = curse_reroll_cost(), curse_skip_cost()
    if st.button(f"🔄 저주 리롤 ({cr:,}골드)" if cr or curse_reroll_free() <= 0 else f"🔄 저주 리롤 (🎁 무료 · {curse_reroll_free()}번 남음)",
                 key="bigbtn_curse_reroll", use_container_width=True, disabled=s.gold < cr):
        if curse_reroll_visit() > 0:              # 저주 리롤 제공: 다시 채워지는 것부터 씀 (가격도 오르지 않음)
            s.creroll_visit = s.get("creroll_visit", 0) + 1
        elif curse_reroll_free() > 0:             # 마녀의 인심: 무료 (가격도 오르지 않음)
            s.creroll_free_used = s.get("creroll_free_used", 0) + 1
        else:
            spend_gold(cr)
            s.creroll_n = s.get("creroll_n", 0) + 1   # 다음 저주 리롤은 50% 더 비쌈
        s.curse_offer = make_curse_offer()        # 저주 선택지 3개를 새로
        st.rerun()
    if st.button(f"⏭️ 저주 스킵 ({cs:,}골드)" if cs or curse_skip_free() <= 0 else "⏭️ 저주 스킵 (🕊️ 무료)",
                 key="bigbtn_curse_skip", use_container_width=True, disabled=s.gold < cs):
        if curse_skip_free() > 0:                 # 마녀의 자비: 무료 (가격도 오르지 않음)
            s.cskip_free_used = s.get("cskip_free_used", 0) + 1
        else:
            spend_gold(cs)
            s.cskip_n = s.get("cskip_n", 0) + 1   # 다음 저주 스킵은 100% 더 비쌈 (2배)
        curse_next()                              # 이번 저주 하나만 건너뜀
        st.rerun()
    if s.endless:
        if st.button("🏳️ 포기하기", key="bigbtn_curse_quit", use_container_width=True):
            quit_dialog(s.level)                  # 방금 깬 레벨까지 클리어
    st.stop()

if s.phase == "shop":
    st.success("🛒 상점이 찾아왔어요!")
    if s.get("welcome_msg"):
        st.info(s.welcome_msg)
    if s.get("gift_msg"):
        st.info(s.gift_msg)
    if s.get("gift_choose"):                      # 잠재력 '인심 선택': 받을 일반 유물 고르기
        st.subheader("🎁 상점의 인심! 받을 일반 유물을 하나 고르세요"
                     + (f" ({s.gift_left}개 남음)" if s.get("gift_left", 1) > 1 else ""))
        gifts = s.gift_choose
        for i0 in range(0, len(gifts), 3):
            for c, k in zip(st.columns(3), gifts[i0:i0 + 3]):
                c.markdown(relic_card(k, "무료"), unsafe_allow_html=True)
                if c.button("받기", key=f"buy_gift_{k}", use_container_width=True):
                    buy_relic(k)
                    s.gift_left = s.get("gift_left", 1) - 1
                    s.gift_got = s.get("gift_got", []) + [f"{RELICS[k]['icon']} {RELICS[k]['name']}"]
                    s.gift_choose = (gift_relics() or None) if s.gift_left > 0 else None   # 남았으면 하나 더
                    s.gift_msg = f"🎁 상점의 인심! 받은 유물: {', '.join(s.gift_got)}"
                    st.rerun()
        st.stop()                                 # 고른 다음에 상점 진열을 보여줌
    if s.get("slam_msg"):
        st.error(s.slam_msg)
    if s.get("shop_msg"):
        st.warning(s.shop_msg)
    st.subheader("유물을 구매하세요")
    if vip_rate():                                # 잠재력 'vip 티켓' 상태
        st.markdown(f"🎫 **VIP 할인 {vip_rate()}% 적용 중!** (희귀 등급 이상 유물 {vip_count()}개)" if vip_off()
                    else f"🎫 VIP 티켓: 희귀 등급 이상 유물 {vip_count()}/{vip_need()}개 → 모든 유물 {vip_rate()}% 할인")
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
            if s.get("relicafter_msg"):           # 저주 '유물의 여파'
                s.gain_msg += " · " + s.relicafter_msg
                s.relicafter_msg = None
            if k == "gamble":                     # 즉석 도박: 50% 확률로 산 가격의 2배
                if random.random() < GAMBLE_P:
                    win = price * GAMBLE_MULT
                    s.gold += win
                    s.gain_msg += f" 🎉 대박! +{win:,}골드"
                else:
                    s.gain_msg += " 😢 꽝..."
            back = int(price * payback_rate())    # 잠재력 '페이백'
            if back:
                s.gold += back
                s.gain_msg += f" · 💸 페이백 +{back:,}골드"
            st.rerun()
    st.write("")
    st.markdown(f"**💰 보유 골드: {s.gold:,}골드**")
    rc = shop_reroll_cost()
    if st.button(f"🔄 상점 리롤 ({rc:,}골드)" if rc else "🔄 상점 리롤 (무료)", key="bigbtn_shop_reroll",
                 use_container_width=True, disabled=s.gold < rc):
        free = shop_reroll_free()
        if free == "visit":                       # 무료 리롤은 가격을 올리지 않음
            s.shop_free_visit = int(s.get("shop_free_visit", 0)) + 1
        elif free:
            s.shop_free_used = s.get("shop_free_used", 0) + 1
        else:
            spend_gold(rc)
            s.shop_reroll_n = s.get("shop_reroll_n", 0) + 1   # 다음 상점 리롤은 더 비쌈 (초기화 안 됨)
        s.shop_offer = pick_relics(relic_offer_n())
        s.shop_bought = []
        st.rerun()
    if has_node("5-6"):                           # 잠재력 '황금 리롤': 영웅 등급 이상만
        gc_, need = golden_cost(), golden_guarantee()
        st.markdown("""<style>.st-key-bigbtn_golden button { background: linear-gradient(90deg, #FFE082, #FFC107);
            border: 2px solid #FF8F00; color: #3E2723; }
            .st-key-bigbtn_golden button:hover { color: #3E2723; border-color: #E65100; }</style>""",
                    unsafe_allow_html=True)
        if st.button(f"🌟 황금 리롤 ({f'{gc_:,}골드' if gc_ else '무료'}" + (f" · {need} 이상 1개 보장)" if need else ")"),
                     key="bigbtn_golden", use_container_width=True, disabled=s.gold < gc_):
            offer = golden_pick(relic_offer_n())
            if not offer:                         # 영웅 이상 유물을 모두 가졌으면 골드를 쓰지 않음
                s.shop_msg = "🌟 지금 나올 수 있는 영웅 등급 이상 유물이 없어요"
                st.rerun()
            free = golden_free()
            if free == "visit":
                s.golden_free_visit = int(s.get("golden_free_visit", 0)) + 1
            elif free:
                s.golden_free_used = s.get("golden_free_used", 0) + 1
            else:
                spend_gold(gc_)
                s.golden_n = s.get("golden_n", 0) + 1     # 다음 황금 리롤은 더 비쌈 (초기화 안 됨)
            s.golden_visit_n = s.get("golden_visit_n", 0) + 1
            s.shop_offer, s.shop_bought = offer, []
            st.rerun()
    if st.button("🚪 떠나기", key="bigbtn_shop_leave", use_container_width=True):
        s.shop_pending = False
        s.shop_msg = None
        s.phase = "clear"                         # 능력 선택으로
        st.rerun()
    if s.endless:
        if st.button("🏳️ 포기하기", key="bigbtn_shop_quit", use_container_width=True):
            quit_dialog(s.level)                  # 방금 깬 레벨까지 클리어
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
                autosave_and_next()
                st.rerun()
    if not owned:                              # 혹시 저주가 없으면 그냥 다음 레벨
        start_level(s.level + 1)
        st.rerun()
    st.stop()

if s.phase == "pot_up":                   # 잠재력 '탐욕 강화의 전략적 선택': 고른 능력 중 하나 한 번 더 강화
    st.subheader("⬆️ 탐욕 강화의 전략적 선택! 한 번 더 강화할 능력을 고르세요")
    ups = [k for k in s.get("pot_up", []) if not is_maxed(k)]
    cols = st.columns(3)
    for c, k in zip(cols, ups):
        c.markdown(offer_card(k), unsafe_allow_html=True)
        if c.button("강화", key=f"pu_up_{k}", use_container_width=True):
            s.gain_msg = "⬆️ 탐욕 강화의 전략적 선택! " + gain(k) + " 한 번 더 강화"
            s.pot_up = []
            autosave_and_next()
            st.rerun()
    if not ups:                               # 강화할 능력이 없으면 그냥 다음 레벨
        autosave_and_next()
        st.rerun()
    st.stop()

if s.phase == "clear":
    if s.new_record:
        if not s.get("balloons_done"):        # 풍선은 한 판에 한 번만
            st.balloons()
            s.balloons_done = True
        st.success(f"🏆 최고기록 갱신! {s.level}라운드 클리어!" + gold_note())
        s.new_record = False                  # 한 번만 축하
    else:
        st.success(f"🎉 {s.level}라운드 클리어!" + gold_note())
    if (rank_ := live_rank()):
        st.info(f"🏅 내 최고기록 갱신 중! {game_mode()} 리더보드 {rank_}위")
    if s.get("curse_msg"):
        st.warning(s.curse_msg)
    if s.get("offer_all"):
        st.subheader(f"🧭 잠재력! 모든 {s.offer_all} 능력 중에서 고르세요"
                     + (f" (🤑 {s.picks_left}개 고를 수 있어요)" if s.get("picks_left", 1) > 1 else ""))
    elif s.get("picks_left", 1) > 1:
        greedy = "욕심 전략 훈련" if s.level == 1 else "욕심 전략적 선택"
        st.subheader(f"🤑 {greedy}! 능력을 고르세요 ({s.picks_left}개 고를 수 있어요)")
    else:
        st.subheader(f"능력을 하나 고르세요 ({len(s.offer)}가지 중 1)")
    pairs = []                                # 3장씩 한 줄 (전략적 훈련은 여러 줄)
    for i0 in range(0, len(s.offer), 3):
        pairs += list(zip(st.columns(3), s.offer[i0:i0 + 3]))
    for c, k in pairs:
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
            if s.level == 2 and k in ABILITIES:   # 두번째 라운드에 고른 능력 (탐욕 강화의 전략적 선택용)
                s.lv2_picks = s.get("lv2_picks", []) + [k]
            if s.get("picks_left", 1) > 1:     # 욕심 전략 훈련: 남은 선택지에서 하나 더
                s.picks_left -= 1
                s.offer = [x for x in s.offer if x != k]
                if s.offer:
                    st.rerun()
            s.picks_left = 1
            s.offer_boost = False
            picks = [x for x in dict.fromkeys(s.get("lv2_picks", [])) if not is_maxed(x)]
            s.lv2_picks = []
            if s.level == 2 and picks and has_node("2-4-1-1-1"):   # 추가 탐욕 강화: 고른 능력 모두 한 번 더
                ups = [gain(x) for x in picks]
                s.gain_msg = "⏫ 추가 탐욕 강화의 전략적 선택! 한 번 더 강화: " + ", ".join(ups)
            elif s.level == 2 and picks and has_node("2-4-1-1"):  # 탐욕 강화: 고른 능력 중 하나를 골라 한 번 더
                s.pot_up = picks
                s.phase = "pot_up"
                st.rerun()
            autosave_and_next()                # 로그인했으면 자동 저장
            st.rerun()
    if s.endless and not is_classic() and not s.get("offer_all"):   # 골드로 리롤·강화 (잠재력 노드 선택에서는 불가)
        st.write("")
        st.markdown(f"**💰 보유 골드: {s.gold:,}골드**")
        if s.get("shop_msg"):
            st.warning(s.shop_msg)
        rc, bc = reroll_cost(), boost_cost()
        if st.button(f"🔄 리롤 ({rc:,}골드)" if rc else "🔄 리롤 (🤡 무료)", key="bigbtn_reroll", use_container_width=True,
                     disabled=s.gold < rc):
            if rc == 0 and rcount("ficklemask"):
                s.free_reroll_used = True     # 무료 리롤은 가격을 올리지 않음
            else:
                spend_gold(rc)
                s.reroll_n += 1               # 다음 리롤은 20% 더 비쌈
            s.offer = pick_offer(ability_offer_n())           # 선택지 3개를 새로 (강화했으면 새 선택지도 강화된 채로)
            st.rerun()
        if s.offer_boost:                     # 강화 취소: 낸 골드를 돌려받고 가격도 원래대로
            if st.button(f"↩️ 강화 취소 (+{s.get('boost_paid', 0):,}골드)", key="bigbtn_boost",
                         use_container_width=True):
                s.gold += s.get("boost_paid", 0)
                s.boost_n = max(0, s.boost_n - 1)
                if s.get("boost_blood"):      # 피의 돈으로 줄었던 최대체력도 되돌림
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
            quit_dialog(s.level)              # 방금 깬 레벨까지 클리어
    st.stop()

if s.phase == "lose":
    # 지금 레벨은 못 깼으니 그 전 레벨까지 클리어 (무한모드 질문에서 포기했으면 마지막 레벨)
    cleared = s.get("quit_cleared") or s.level - 1
    if s.get("over_reason") == "quit":
        st.warning(f"🏳️ 포기했어요. {cleared}라운드까지 클리어!")
    else:
        st.error("💀 최대체력이 0이 되어 쓰러졌어요... 능력을 모두 잃었어요." if s.my_max <= 0
                 else "💀 눈덩이에 맞아 쓰러졌어요... 능력을 모두 잃었어요.")
    if record_best():
        st.info("🏆 최고기록 갱신에 도전해보세요!")

    if s.get("user") and not s.get("save_wiped"):        # 게임이 끝났으니 이어하기 기록 삭제
        s.save_wiped = True
        try:
            save_delete(acct_code())
        except Exception as e:
            st.warning(f"이어하기 기록을 지우지 못했어요: {e}")
    if s.get("user") and not s.get("snp_settled") and is_classic():   # 클래식 모드: PP 없음
        s.snp_settled = True
        s.snp_msg = None
    if s.get("user") and not s.get("snp_settled"):       # 잠재력: 이번 판 PP 정산
        s.snp_settled = True
        try:
            got, total = settle_snp(cleared)
            s.snp_msg = (f"💎 PP +{got:,} 정산! (보유 PP {total:,})" if got
                         else f"💎 이번 판에 받을 PP가 없어요. (보유 PP {total:,})")
        except Exception as e:
            s.snp_msg = f"PP를 정산하지 못했어요: {e}"
    if s.get("snp_msg"):
        st.success(s.snp_msg)
    step = s.get("rec_step", "ask")
    if step == "ask" and s.get("user") and not s.get("auto_rec_tried"):   # 로그인: 자동 등록
        s.auto_rec_tried = True
        s.rec_step = step = auto_record(cleared)
    if s.get("auto_rec_msg"):
        st.info(s.auto_rec_msg)
    if step == "ask":
        # 무한모드 도전 화면처럼: 기록을 등록할지 물어봄
        st.subheader("기록을 등록하시겠습니까?")
        st.write(f"이번 기록: **{cleared}라운드 클리어**")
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
    if c1.button("🔄 1라운드부터 다시 시작", key="bigbtn_retry", use_container_width=True):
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
        i = next((j for j, x in enumerate(s.balls) if x is b), None)
        return {**b, "v": b["v"] * bless_mult(i)}

    HEAD_DEFAULT = "이번 턴의 눈덩이"
    head_ph = st.empty()
    head_ph.subheader(abcd_text(s.head_msg) or HEAD_DEFAULT)

    if s.get("ench_kinds") is None:               # 예전 저장을 이어서 하는 경우
        s.ench_kinds = []
    ench_need = 2 if rcount("enchtwo") else 1     # 추가 마법 부여: 마법 2개
    if s.mode == "ignite":
        st.info("🔥 없앨 눈덩이를 하나 선택하세요.")
    elif s.mode == "merge":
        st.info(f"🔗 합칠 눈덩이를 두 개 고르세요. ({len(s.sel)}/2)")
    elif s.mode == "frost":
        st.info(f"💠 피해를 {eff('frost')}% 늘릴 눈덩이를 하나 선택하세요.")
    elif s.mode == "powerfocus":
        st.info("🔆 위력을 집중할 눈덩이를 하나 선택하세요.")
    elif s.mode == "powercopy":
        st.info(f"🧬 위력을 복제할 눈덩이를 두 개 고르세요. ({len(s.sel)}/2)")
    elif s.mode == "enchant" and len(s.get("ench_kinds", [])) < ench_need:
        st.info("🧙 부여할 마법을 고르세요." + (f" ({len(s.ench_kinds)}/{ench_need})" if ench_need > 1 else ""))
        picks = ench_choices()
        for r_ in range(0, len(picks), 3):
            for c_, k_ in zip(st.columns(3), picks[r_:r_ + 3]):
                if c_.button(f"{STATUS[k_][0]} {STATUS[k_][1]}", key=f"ench_{k_}", use_container_width=True,
                             help=MAGIC[k_], disabled=k_ in s.ench_kinds):
                    s.ench_kinds = s.ench_kinds + [k_]
                    st.rerun()
    elif s.mode == "enchant":
        st.info(" · ".join(" ".join(STATUS[k_][:2]) for k_ in s.ench_kinds)
                + f" 마법을 부여할 눈덩이를 하나 선택하세요. (피해 +{eff('enchant')}%"
                + (f", 이미 마법이 있으면 +{eff('enchant') * 2}%" if rcount("enchstack") else "") + ")")

    cols = st.columns(3)
    for i, b in enumerate(s.balls):
        with cols[i].container(key=f"ballcard_{i}"):
            cls = f"{b['t']} still" + (" sel" if i in s.sel else "") + " " + magic_cls(b.get("magic"))
            name = ("✨ " if bless_on else "") + ball_name(shown(b), i)
            st.markdown(card_html(i, ball_text(shown(b)), "show", name, cls),
                        unsafe_allow_html=True)
            if s.mode in ("ignite", "frost", "powerfocus"):
                can = True
            elif s.mode == "enchant":
                can = len(s.get("ench_kinds", [])) >= ench_need
            elif s.mode in ("merge", "powercopy"):
                can = i not in s.sel
            else:
                can = False
            if st.button(" ", key=f"ballbtn_{i}", disabled=not can):
                if s.mode == "ignite":
                    s.balls.pop(i)
                    dbl_ = s.get("bless_dbl")         # 증폭 축복의 목걸이: 없앤 만큼 번호를 당김
                    s.bless_dbl = None if dbl_ is None or dbl_ == i else dbl_ - (dbl_ > i)
                    if bless_on and rcount("flamebless") and relic_ab_owned("flamebless"):
                        bm = bless_mult()                 # 불꽃의 축복: 남은 눈덩이에 축복 한 번 더
                        s.balls = [{**x, "v": x["v"] * bm} for x in s.balls]
                        s.head_msg = "🎇 불꽃의 축복! 남은 눈덩이에 축복이 한 번 더 적용됐어요"
                    use_ability(s.mode_idx)
                    cancel_mode()
                    p = Plan()                        # 점화: 상대에게 즉시 피해
                    if not p.dead("my"):              # 능력의 무게로 쓰러졌으면 생략
                        n0, ex_ = eff("ignite"), 0
                        if rcount("ignitesear"):      # 작열의 불꽃: 상대가 잃은 체력의 10% 추가피해
                            ex_ = extra_dmg(int((opp_max_hp(s.level) - p.hp["opp"]) * IGNITESEAR_RATE))
                        n, cm, cursed = curse_hit(n0 + ex_, bonus=ex_)
                        s.ignite_dmg = s.get("ignite_dmg", 0) + n   # 악마의 점화: 이번 턴 점화 피해 (두 번 쓰면 합침)
                        burn = " · " + inflict("burn", more_of("ignite", "n"), more_of("ignite", "p"))
                        p.step(("🔥 점화! " + hit_tail(["저주"], cm, n) if cursed
                                else f"🔥 점화! 상대 피해 {n}") + burn, opp=-n, pause=0.6, fx="zap")
                        if p.dead("opp"):
                            p.do("clear")
                        elif rcount("igniteburn"):    # 소각의 불꽃: 다음 턴 시작에 같은 피해와 화염
                            s.dots = s.get("dots", []) + [{"icon": "🔥", "name": "소각의 불꽃", "n": n0, "ex": ex_, "left": 1,
                                                           "st": "burn", "sn": more_of("ignite", "n"), "amp": 0}]
                        s.queue += p.steps
                elif s.mode == "frost":
                    # 동결: 고른 눈덩이 피해 x (1 + 증가율), 소수점은 반올림
                    # 눈덩이·얼음덩이 → 얼음덩이, 거대 눈덩이·거대 얼음덩이 → 거대 얼음덩이
                    b = s.balls[i]
                    t = "giant_ice" if b["t"] in ("giant", "giant_ice") else "ice"
                    s.balls[i] = {**b, "v": int(b["v"] * (100 + eff("frost")) / 100 + 0.5), "t": t, "frost": True}
                    use_ability(s.mode_idx)
                    if rcount("refrost") and random.random() < REFROST_P:   # 재동결: 쿨타임 초기화
                        s.cd[s.mode_idx] = 0
                        s.head_msg = "🔂 재동결! 동결의 쿨타임이 초기화됐어요"
                    cancel_mode()
                elif s.mode == "enchant":
                    enchant_ball(i, s.ench_kinds)
                    s.ench_last = list(s.ench_kinds)
                    use_ability(s.mode_idx)
                    cancel_mode()
                elif s.mode == "powerfocus":
                    # 위력 집중: 나머지 눈덩이를 감소시키고, 그 감소량의 x%를 선택한 눈덩이에 더함
                    rate = 0.9 if rcount("superfocus") else 0.5   # 위력 초 집중: 90% 감소
                    keep = rcount("powerkeep") > 0                # 위력 유지: 나머지를 줄이지 않음
                    cut_sum = 0
                    for j, x in enumerate(s.balls):
                        if j == i:
                            continue
                        cut = int(x["v"] * rate + 0.5)
                        cut_sum += cut
                        if not keep:
                            s.balls[j] = {**x, "v": x["v"] - cut}
                    gain = int(cut_sum * eff("powerfocus") / 100 + 0.5)
                    s.balls[i] = {**s.balls[i], "v": s.balls[i]["v"] + gain, "pfocus": True}   # 악마의 위력 집중 표식
                    if s.get("ench_last") and combo_on("enchfocus"):   # 마법 부여 집중: 다른 눈덩이의 마법도
                        magic = dict(s.balls[i].get("magic") or {})
                        for j, x in enumerate(s.balls):
                            for k_, m_ in ((x.get("magic") or {}).items() if j != i else ()):
                                magic[k_] = max(magic.get(k_, 0), m_)   # 같은 마법은 더 큰 배수
                        s.balls[i]["magic"] = magic
                    if rcount("powerspread"):                     # 위력 확산: 모든 눈덩이 +100%
                        s.balls = [{**x, "v": x["v"] * 2} for x in s.balls]
                    use_ability(s.mode_idx)
                    apply_powerstorm()                            # 위력 폭풍
                    cancel_mode()
                else:
                    s.sel.append(i)
                    if len(s.sel) == 2:
                        if s.mode == "powercopy":
                            # 위력 복제: 두 눈덩이 중 약한 쪽에 강한 쪽의 x%를 더함
                            a_, b_ = s.sel
                            lo, hi = (a_, b_) if s.balls[a_]["v"] <= s.balls[b_]["v"] else (b_, a_)
                            add = int(s.balls[hi]["v"] * eff("powercopy") / 100 + 0.5)
                            s.balls[lo] = {**s.balls[lo], "v": s.balls[lo]["v"] + add, "pcopy": True}   # 악마의 위력 복제 표식
                            if rcount("recopy"):                  # 위력 재복제: 강한 쪽 +100%
                                s.balls[hi] = {**s.balls[hi], "v": s.balls[hi]["v"] * 2}
                            if rcount("copyshare"):               # 위력 나눔: 선택 안 한 눈덩이도 증가량의 절반
                                half = add // 2
                                for j, x in enumerate(s.balls):
                                    if j not in s.sel:
                                        s.balls[j] = {**x, "v": x["v"] + half}
                            if s.get("ench_last") and combo_on("enchcopy"):   # 마법 부여 복제: 강해진 눈덩이마다
                                got = [lo] + ([hi] if rcount("recopy") else [])
                                got += [j for j in range(len(s.balls)) if j not in s.sel] if rcount("copyshare") else []
                                for j in got:
                                    if not s.balls[j].get("ench"):
                                        enchant_ball(j, s.ench_last)
                        else:
                            merge_balls(s.sel)
                        use_ability(s.mode_idx)
                        if s.mode == "powercopy":
                            apply_powerstorm()                    # 위력 폭풍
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
                   or (s.abilities[i] == "merge" and snow_cnt < 2)
                   or (s.abilities[i] == "powerfocus" and snow_cnt < 2)
                   or (s.abilities[i] == "powercopy" and snow_cnt < 2)}
        clicked = ability_use_cards(shuf, lock_others=s.mode is not None, blocked=blocked)
        if clicked is not None:
            if s.abilities[clicked] == "bless":
                toggle_post(clicked)                  # 켜기/끄기 (끄면 쿨타임 되돌림)
                if clicked in s.active and rcount("blessneck"):   # 증폭 축복의 목걸이: 하나는 2배
                    s.bless_dbl = random.randrange(len(s.balls))
            elif s.abilities[clicked] in ("plague", "dagger"):   # 바로 발동
                k_ = s.abilities[clicked]
                use_ability(clicked)
                p = Plan()
                if not p.dead("my"):                  # 능력의 무게로 쓰러졌으면 생략
                    if k_ == "dagger":
                        use_dagger(p, clicked)
                    else:
                        use_plague(p)
                    s.queue += p.steps
            elif s.abilities[clicked] == "merge" and rcount("mergeall") and len(s.balls) >= 3:
                merge_balls(list(range(len(s.balls))))   # 초결합: 3개 모두 결합 + 새 눈덩이 2개
                use_ability(clicked)
            elif clicked == s.mode_idx:
                cancel_mode()
            else:
                s.mode_idx = clicked
                s.sel = []
                s.mode = s.abilities[clicked]        # "ignite" / "merge" / "frost"
            st.rerun()

    if s.level <= skip_until():                   # 잠재력 '스킵 트리': 스킵할 수 있는 라운드에만 보이는 칸
        st.markdown("**스킵**")
        with st.columns(3)[0].container(key="abcard_skip"):
            st.markdown(_card("act s-ready still", "🗡️", "스킵의 단검", "클릭으로 사용 가능",
                              f"사용시 라운드를\n즉시 클리어합니다\n({skip_until()}라운드까지 사용 가능)"),
                        unsafe_allow_html=True)
            if st.button(" ", key="use_skip"):
                cancel_mode()
                s.skipped_lv = s.get("skipped_lv", []) + [s.level]
                p = Plan()
                p.step("🗡️ 스킵의 단검! 라운드를 즉시 클리어해요", opp=-(p.hp["opp"] + p.sh["opp"]), pause=0.6, fx="zap")
                p.do("clear")
                s.queue = p.steps
                st.rerun()


# ---------------------------------------------------------------- 2단계: 고르기
elif s.phase == "pick":
    n_balls = len(s.balls)
    HEAD_DEFAULT = "눈덩이를 하나 고르세요"
    head_ph = st.empty()
    head_ph.subheader(abcd_text(s.head_msg) or HEAD_DEFAULT)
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
    elif s.mode in TRAPS:
        st.info(f"{TRAPS[s.mode][0]} {TRAPS[s.mode][1]}을 설치할 눈덩이를 하나 선택하세요.")
    for icon_, name_, key_ in TRAPS.values():
        if s.get(key_) is not None:
            st.caption(f"{icon_} 눈덩이 {s[key_] + 1}에 {name_}이 설치돼 있어요. 이 눈덩이는 내가 고를 수 없어요.")
    if s.radar_msg:
        st.success(s.radar_msg)

    def go_throw():
        """던지기 화면 시작 때 바로 처리할 일(가시 함정)을 쌓아 둠"""
        # 눈을 고르자마자: 가시 함정 → 재생력 회복
        p = Plan()
        if p.dead("my"):                      # 능력의 무게로 쓰러졌으면 생략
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
            n0, ex_ = eff("trap"), 0                  # ex_: 추가피해
            if "devildeal" in s.get("ab_used_turn", []) and rcount("demontrap"):   # 악마의 함정
                n0 = int(n0 * DEMON_BIG)
            if rcount("trapsmash"):                   # 강타 가시: 최대체력의 10% 추가피해
                ex_ += extra_dmg(int(opp_max_hp(s.level) * SMASH_MAX_RATE))
            n, cm, cursed = curse_hit(n0 + ex_, bonus=ex_)
            bleed_ = " · " + inflict("bleeding", more_of("trap", "n"), more_of("trap", "p"))
            if rcount("trapbleed") and n > 0:         # 상처 가시: 준 피해만큼
                bleed_ += " · " + add_status("opp", TRAPBLEED_ST, n)
            if combo_on("greatbleed") and "dagger" in s.get("ab_used_turn", []):   # 대출혈 발생
                amp_status("opp", "bleeding", COMBO_AMP)
                bleed_ += f" · 🩸 대출혈! 출혈 {COMBO_AMP}% 증폭 ({st_n('opp', 'bleeding'):,}) · " + add_status("opp", "weak", 2)
            p.step(("🌵 가시 함정 발동! " + hit_tail(["저주"], cm, n) if cursed
                    else f"🌵 가시 함정 발동! 상대 피해 {n}") + bleed_, opp=-n, pause=0.5, fx="zap")
            s.trap_hit = True                         # 가시 박힌 짱돌용
            if devil_turn() and rcount("demontrap") and not p.dead("opp"):   # 악마의 함정: 그 뒤 상대가 잃은 체력의 44%
                ex_ = lost_dmg(p, 0.44)
                n, cm, cursed = curse_hit(ex_, bonus=ex_)
                if n > 0:
                    w_ = " · " + add_status("opp", TRAPBLEED_ST, n) if rcount("trapbleed") else ""
                    p.step(f"🕸️ 악마의 함정! 상대 추가피해 {n:,}{w_}", opp=-n, pause=0.5, fx="zap")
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
        for k_ in ("rattrap", "firetrap"):            # 쥐 함정·불꽃 함정
            if s.get(TRAPS[k_][2]) is None or s.ai_idx != s.get(TRAPS[k_][2]):
                continue
            if status_trap(p, k_):
                s.queue += p.steps
                s.phase = "throw"
                return
            if k_ == "firetrap":                      # 다음 두 턴 시작에도
                add_status_dot(k_, more_of(k_, "m"), "burn", more_of(k_, "k"), more_of(k_, "q"))
        if rcount("frostheal") and any(s.balls[i].get("frost") for i in s.my_idxs) and p.hp["my"] < p.my_max:
            h, cursed = curse_heal(FROSTHEAL_HP, p.hp["my"])   # 동결 치료
            p.step(f"💚 동결 치료! 체력 {h} 회복", my=h, fx="heal")
        # 재생력 (체력이 가득이면 생략)
        regen = eff("regen") if p.hp["my"] < p.my_max else 0
        if regen:
            regen, cursed = curse_heal(regen, p.hp["my"])   # 저주 '오만'
            p.step(f"🌱 재생력! {'저주! ' if cursed else ''}체력 {regen} 회복", my=regen, fx="heal")
        s.queue += p.steps
        s.phase = "throw"

    def label_of(i):
        label = f"❄️ 눈덩이 {i + 1}"
        if i in s.detected:
            # 감지 레이더로 조사한 눈덩이: 종류와 피해를 두 줄로
            b = s.balls[i]
            kind = magic_name(b.get("magic")) + BALL_KIND.get(b["t"], "눈덩이")
            label = f"❄️ {kind}  \n피해 {abcd(b['v'])}" + (" ☠️" if b.get("dtrap") else "")
        if i in s.sel:
            label += " ✅"
        for icon_, _, key_ in TRAPS.values():
            if i == s.get(key_):
                label += f" {icon_}"
        return label

    with st.container(key="ballrow"):
        cols = st.columns(3)
        for i in range(n_balls):
            if s.mode == "detect":
                off = i in s.detected
            elif s.mode in TRAPS:                 # 내가 고를 눈덩이가 하나는 남아야 함
                off = len(trapped() | {i}) >= n_balls
            else:                                 # 내 눈덩이 고르기: 함정 눈덩이는 못 고름
                off = i in s.sel or i in trapped()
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
                elif s.mode in TRAPS:
                    s[TRAPS[s.mode][2]] = i
                    if s.mode == "rattrap":               # 쥐 함정: 그 눈덩이의 피해 절반
                        s.balls[i]["v"] = int(s.balls[i]["v"] * (0.1 if rcount("ratdisease") else 0.5) + 0.5)   # 질병 내포: 90%
                    use_ability(s.mode_idx)
                    cancel_mode()
                else:
                    if s.mode == "double":
                        s.sel.append(i)
                        frozen_now = frozen()
                        if rcount("gloves") and frozen_now:   # 얼음 여왕의 장갑: 모든 눈덩이를 고름
                            s.sel = list(range(n_balls))
                        if rcount("demonglove") and "devildeal" in s.get("ab_used_turn", []):   # 악마의 장갑
                            s.sel = list(range(n_balls))
                            for b in s.balls:
                                b["v"] = int(b["v"] * DEMON_44 + 0.5)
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
                                 if j not in s.my_idxs and j not in trapped()]
                        if other and random.random() < conf_p:
                            s.my_idxs[n_] = random.choice(other)
                            s.confused = True
                    rest = [j for j in range(n_balls) if j not in s.my_idxs]
                    s.ai_idx = random.choice(rest) if rest and not frozen() else None   # 빙결: 상대는 안 고름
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
                   or (s.abilities[i] in TRAPS and (s.get(TRAPS[s.abilities[i]][2]) is not None
                                                    or frozen() or n_balls < 2))
                   or (s.abilities[i] == "ambi" and (n_balls < 3 or n_balls - len(trapped()) < 2))
                   or (s.abilities[i] == "devildeal"
                       and logical_hp("my") <= devildeal_hp_cost())}
        clicked = ability_use_cards(pre, lock_others=s.mode is not None, blocked=blocked)
        if clicked is not None:
            if s.abilities[clicked] == "freeze":
                toggle_post(clicked)                  # 빙결: 바로 켜기/끄기 (끄면 쿨타임 되돌림)
            elif s.abilities[clicked] == "devildeal":
                # 악마와의 거래: 체력을 잃고 모든 눈덩이 피해 증가 (바로 발동)
                s.devil_turn_n = s.get("devil_turn_n", 0) + 1
                s.devil_uses = s.get("devil_uses", 0) + 1
                cost = min(logical_hp("my"), int(s.my_max * devil_cost_rate()))
                boost = eff("devildeal") * (4 if rcount("devil4") and s.get("turn", 1) == 4 else 1)   # 4의 악마
                if rcount("demonbless") and s.get("blessed_turn"):   # 악마의 축복: 축복 턴 효과 +44%
                    boost = int(boost * DEMON_44)
                for b in s.balls:
                    b["v"] = int(b["v"] * (100 + boost) / 100 + 0.5)
                tags = []
                if rcount("demonpfocus"):             # 악마의 위력 집중: 집중된 눈덩이 +444%
                    for b in s.balls:
                        if b.get("pfocus"):
                            b["v"] = int(b["v"] * DEMON_444 + 0.5)
                            tags.append("🔆 악마의 위력 집중! 집중 눈덩이 +444%")
                            break
                if rcount("demonpcopy"):              # 악마의 위력 복제: 복제된 주된 눈덩이 +444%
                    for b in s.balls:
                        if b.get("pcopy"):
                            b["v"] = int(b["v"] * DEMON_444 + 0.5)
                            tags.append("🧬 악마의 위력 복제! 복제 눈덩이 +444%")
                            break
                if rcount("demonradar"):              # 악마의 레이더: 모든 정보 공개 + 모든 눈덩이 +44%
                    s.detected = list(range(len(s.balls)))
                    for b in s.balls:
                        b.pop("dtrap", None); b.pop("fog", None)
                        b["v"] = int(b["v"] * DEMON_44 + 0.5)
                    s.radar_found, s.radar_all = list(range(len(s.balls))), True   # 증폭 레이더: +20%
                    if "radar" in s.abilities:        # 신속 레이더: 조사한 수만큼 쿨타임 감소
                        ri = s.abilities.index("radar")
                        s.cd[ri] = max(0, s.cd[ri] - len(s.balls))
                    tags.append("📡 악마의 레이더! 모든 눈덩이 공개 · 피해 +44% · 증폭 레이더 +20%")
                use_ability(clicked)
                extra, extra_my = "", 0
                if s.devil_turn_n < devil_max_uses():   # 추가 사용 가능 → 쿨타임 초기화
                    s.cd[clicked] = 0
                if s.devil_turn_n >= 2:                 # 두 번째 사용부터 추가 비용
                    amt = int(ARCHDEVIL_MAX * (0.56 if rcount("finaldevil") else 1))
                    if rcount("demonheart"):            # 악마의 심장: 추가분은 체력 소모
                        extra_my = amt
                        extra = f" · 💔 악마의 심장! 체력 -{amt}"
                    else:                               # 대악마: 최대체력 소모
                        lost = lose_max_hp(amt)
                        extra = f" · 👹 추가 사용! 최대체력 -{lost}"
                p = Plan()
                p.step(f"👿 악마와의 거래! 체력 -{cost + extra_my}! 모든 눈덩이 피해 +{boost:,}% &악의 표식 부여"
                       + "".join(" · " + t for t in tags) + extra,
                       my=-(cost + extra_my), pause=0.4, fx="hurt")
                if rcount("demonflame") and s.get("ignite_dmg"):   # 악마의 점화: 점화 피해의 44444%
                    fn, full = int(s.ignite_dmg * (DEMON_BIG - 1)), None
                    if ccount("shield"):                   # 저주 '생체보호막': 한 번에 최대체력의 60%까지
                        full, fn = fn, min(fn, max(1, int(opp_max_hp(s.level) * SHIELD_CAP)))
                    down = int(fn * DEVIL_MULT + 0.5) if rcount("devilstaff") else fn   # 악마의 지팡이까지 적용된 피해만큼
                    s.opp_max_down = s.get("opp_max_down", 0) + down  # 상대 최대체력 영구 감소
                    p.step(f"🔥 악마의 점화! {'생체보호막! ' if full and full > fn else ''}상대 피해 {fn:,}"
                           f" · 상대 최대체력 영구 -{down:,}", opp=-fn, pause=0.5, fx="zap")
                    if p.dead("opp"):
                        p.do("clear")
                s.queue += p.steps
            elif clicked == s.mode_idx:               # 취소
                cancel_mode()
            else:
                k = s.abilities[clicked]
                s.mode_idx = clicked
                s.sel = []
                s.mode = {"radar": "detect", "ambi": "double"}.get(k, k)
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
    head_ph.subheader(abcd_text(s.head_msg) or HEAD_DEFAULT)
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
    my_mg = {i: my_magic(i) for i in s.my_idxs}   # 눈덩이에 붙은 마법 표시
    ai_mg = (s.balls[s.ai_idx].get("magic") or {}) if s.ai_idx is not None else {}
    if not s.throw_pending and s.get("halluc_on") and s.my_idxs and s.ai_idx is not None:   # 환각: 마법 정보도 뒤바뀜
        my_mg[s.my_idxs[0]], ai_mg = ai_mg, my_mg[s.my_idxs[0]]

    kinds = [BALL_KIND.get(b["t"], "눈덩이") for b in s.balls]   # 눈덩이 / 얼음덩이 / 거대 눈덩이 / 거대 얼음덩이
    if not s.throw_pending and s.get("halluc_on") and s.my_idxs and s.ai_idx is not None:   # 환각: 종류도 뒤바뀌어 보임
        m0 = s.my_idxs[0]
        kinds[m0], kinds[s.ai_idx] = kinds[s.ai_idx], kinds[m0]

    def mg_tag(magic):
        return f"<br>{magic_icons(magic)}" if magic else ""

    cols = st.columns(3)
    for i, b in enumerate(s.balls):
        if i in s.my_idxs:
            swapped = f"내가 고른 {kinds[i]}" + (" · 🔄 교체" if s.swap_from is not None else "")
            cols[i].markdown(card_html(i, my_text[i], "mine", swapped + mg_tag(my_mg[i]), magic_cls(my_mg[i])), unsafe_allow_html=True)
        elif i == s.ai_idx:
            tag = f"상대가 고른 {kinds[i]}"
            hit_ = "".join(v[0] for v in TRAPS.values() if i == s.get(v[2]))
            if hit_:
                tag += f" · {hit_} 함정!"
            if reflect:
                tag += " · 🪞 반사"
            cols[i].markdown(card_html(i, ai_text, "opp", tag + mg_tag(ai_mg), magic_cls(ai_mg)), unsafe_allow_html=True)
        elif i == s.get("burned_idx"):            # 눈덩이 화형
            cols[i].markdown(card_html(i, "♨️", "rest", f"소멸한 상대 {kinds[i]}"), unsafe_allow_html=True)
        else:
            cols[i].markdown(card_html(i, ball_text(b) if not s.throw_pending else str(b["v"]), "rest",
                                       f"아무도 안 고른 {kinds[i]}" + mg_tag(b.get("magic")), magic_cls(b.get("magic"))),
                             unsafe_allow_html=True)

    # 눈덩이와 능력 사이에 던지기 버튼
    # 한 번 누르면 바로 잠김 → 연출 중에 다시 눌러도 두 번 던지지 않음
    throw_label = "🎯 던지기!"
    if s.my_idxs:                                 # 버튼 안에 치명타 확률 · 총 배율(치명타일 때) 안내
        total_mult = round(c["crit_mult"] * c["freeze_mult"], 2)
        throw_label += f" (치명타 확률 : {round(c['crit_p'] * 100)}% / 총 배율 : {total_mult:g})"
    st.button(throw_label, key="bigbtn_throw", use_container_width=True,
              disabled=s.throw_pending, on_click=on_throw)

    # 던지기 버튼 아래에 능력 카드 (적용중인 카드를 다시 누르면 취소)
    post = [i for i, k in enumerate(s.abilities) if ABILITIES[k]["kind"] == "post"]
    if post:
        st.markdown("**능력**")
        # 교체: 내 눈덩이 1개 + 남은 눈덩이가 있을 때만
        r = rest_idx()
        can_swap = len(s.my_idxs) == 1 and (r is not None or (rcount("swapsteal") and s.ai_idx is not None))
        # 상대가 던질 눈덩이가 없으면 패딩 착용·구르기·반사 불가
        blocked = {i for i in post
                   if (s.abilities[i] in ("padding", "roll") and not ai_attack)
                   or (s.abilities[i] == "roll" and ai_giant
                       and not (rcount("rolltac") and c["ai_b"]["t"] == "giant")
                       and not (rcount("demoncloak") and devil_turn()))     # 악마의 외투: 모든 눈덩이 회피
                   or (s.abilities[i] == "rock" and not my_final)
                   or (s.abilities[i] == "reflect" and not ai_attack)
                   or (s.abilities[i] == "swap" and not can_swap)
                   or (s.abilities[i] == "fishbread" and logical_hp("my") >= s.my_max)
                   # 피의 희생: 잃을 체력(최소 5)만큼 체력이 없으면(5 이하) 사용 불가 (쓰러지지 않게)
                   or (s.abilities[i] == "sacrifice" and logical_hp("my") <= sac_hp()[0])
                   # 패딩 착용과 반사는 함께 쓸 수 없음
                   or (s.abilities[i] == "padding" and "reflect" in act)
                   or (s.abilities[i] == "reflect" and "padding" in act)
                   or (s.abilities[i] == "focus" and not my_final)
                   # 마법 증폭: 내가 던질 눈덩이에 마법이 있을 때만
                   or (s.abilities[i] == "magicup" and not any(set(my_magic(j)) - {"swift"} for j in s.my_idxs))}
        clicked = ability_use_cards(post, blocked=blocked, frozen=s.throw_pending)
        if clicked is not None:
            if s.abilities[clicked] == "farming":     # 파밍: 골드를 얻고 이번 턴은 던지지 않고 넘어감
                g = farm_gold()
                use_ability(clicked)
                s.gold = s.get("gold", 0) + g
                if rcount("greeddemon"):              # 탐욕의 악마: 체력 44% 소모
                    dmg = int(logical_hp("my") * 0.44)
                    if dmg:
                        s.queue.append({"msg": f"🤑 탐욕의 악마! 체력 {dmg} 잃음", "my": -dmg,
                                        "opp": 0, "pause": 0.4, "fx": "hurt"})
                s.throw_pending = True                # 던지기 잠금
                if rcount("farmrest"):                # 농부의 쉼터: 최대체력 +2 (회복은 아래에서)
                    s.my_max += FARMREST_MAX * rcount("farmrest")
                p = Plan()
                if not p.dead("my"):
                    p.step(f"🌾 파밍! +{g:,}골드 · 나는 이번 턴에 던지지 않아요", pause=1.0)
                    if rcount("farmrest"):
                        h, _ = curse_heal(FARMREST_HEAL * rcount("farmrest"), p.hp["my"])
                        p.step(f"🛖 농부의 쉼터! 최대체력 +{FARMREST_MAX * rcount('farmrest')} · 체력 {h} 회복",
                               my=h, pause=0.6, fx="heal")
                    s.queue += p.steps
                    s.queue += resolve_throw(skip_me=True)   # 상대는 고른 눈덩이를 그대로 던짐
                else:
                    s.queue += p.steps
            elif s.abilities[clicked] == "sacrifice" and logical_hp("my") <= sac_hp()[0]:
                s.head_msg = "🫀 체력이 부족해서 피의 희생을 쓸 수 없어요"   # 쓰러지지 않게 막음
            elif s.abilities[clicked] == "sacrifice":   # 피의 희생: 체력을 내고 피해 증가 (몇 번이든)
                use_ability(clicked)
                s.sac_n = s.get("sac_n", 0) + 1
                hp_cost, credit = sac_hp()            # 지금 체력의 절반 (심장 보호대: 잃는 체력만 절반)
                s.sac_lost = s.get("sac_lost", 0) + credit
                p = Plan()
                if not p.dead("my"):
                    # 유물 효과는 따로 로그를 띄우지 않고 한 줄에 붙임 (여러 번 눌러도 빠르게)
                    tags = []
                    if rcount("sacbleed"):            # 집중 출혈: 치명타 확률 영구 +1%
                        s.perm_crit = s.get("perm_crit", 0) + SACBLEED_CRIT
                        tags.append(f"💉 치명타 +{s.perm_crit}%")
                    # 살기의 심장 / 희생의 증폭: 이번에 실제로 잃은 체력이 50 / 100 이상이면 레벨 +1
                    if (rcount("lustheart") and relic_ab_owned("lustheart") and hp_cost >= LUSTHEART_HP
                            and lv_up("bloodlust")):
                        tags.append(f"💘 살기의 축복 Lv{s.ab_lv['bloodlust']}")
                    if rcount("sacamp") and hp_cost >= SACAMP_HP and lv_up("sacrifice"):
                        tags.append(f"❤️‍🔥 피의 희생 Lv{s.ab_lv['sacrifice']}")
                    p.step(" · ".join([f"🫀 피의 희생! 체력 {hp_cost} 잃음 · 이번 눈덩이 피해 "
                                       f"+{s.sac_lost * eff('sacrifice'):,}%"] + tags),
                           my=-hp_cost, pause=0.2, fx="hurt", speed=SAC_LOG)
                    if p.dead("my"):
                        p.do("lose")
                    s.queue += p.steps
            elif s.abilities[clicked] == "fishbread":   # 붕어빵: 바로 회복 (취소 없음)
                use_ability(clicked)
                p = Plan()
                if not p.dead("my"):                  # 능력의 무게로 쓰러졌으면 회복 없음
                    if rcount("custard"):             # 슈크림 첨가: 최대체력 +2
                        s.my_max += CUSTARD_MAX
                        p.my_max += CUSTARD_MAX
                    heal0 = eff("fishbread")
                    if "devildeal" in s.get("ab_used_turn", []) and rcount("demonsnack"):   # 악마의 간식
                        heal0 = int(heal0 * DEMON_BIG)
                        s.my_max += 4; p.my_max += 4
                    n, cursed = curse_heal(heal0, p.hp["my"])   # 저주 '오만'
                    over = max(0, p.hp["my"] + n - p.my_max)
                    p.step(f"🐟 붕어빵! {'저주! ' if cursed else ''}체력 {n} 회복"
                           + (f" · 🍮 최대체력 +{CUSTARD_MAX}" if rcount("custard") else ""), my=n, fx="heal")
                    if over and rcount("beanpaste"):  # 팥 첨가: 넘친 회복량은 보호막
                        s.my_shield = s.get("my_shield", 0) + over
                        p.sh["my"] += over
                        p.step(f"🫘 팥 첨가! 나의 보호막 +{over:,}", pause=0.4)
                    if rcount("pizzafish"):           # 피자 붕어빵: 이번 턴 피해 +50%
                        s.pizza_on = True
                        p.step(f"🍕 피자 붕어빵! 이번 눈덩이 피해 +{PIZZA_RATE}%", pause=0.4)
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
