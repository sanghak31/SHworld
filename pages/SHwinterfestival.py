import random
import time

import streamlit as st

st.set_page_config(page_title="랜덤 눈싸움", page_icon="❄️")

s = st.session_state

DAMAGES = [1, 3, 5, 9]   # 눈덩이 피해는 1, 3, 5, 9 중 하나
BASE_MY_HP = 20          # 내 기본 최대 HP

# ---------------------------------------------------------------- 능력 목록
# kind: passive(상시) / shuffle(섞기 전) / pre(고르기 전) / post(던지기 전)
# eff(lv): 보유 단계(lv)별 효과 수치. lv 1 = 처음 얻음, lv 2 = 1번 강화 ...
# desc: 능력 설명 ({v} = 현재 효과 수치)
# up_name / up: 이미 가진 능력을 다시 얻을 때(강화) 보여줄 이름과 설명
#               ({a} = 지금 수치, {b} = 강화 후 수치, {ro} = 로/으로)
#               up이 없는 능력(상시 능력)은 같은 설명 그대로, 효과만 더해짐
ABILITIES = {
    "padding": dict(
        name="패딩 착용", icon="🧥", kind="post", cd=4,
        eff=lambda lv: 4 * lv,
        desc="사용시 다음 눈덩이로부터 받는 피해가 {v} 감소합니다",
        up_name="패딩 강화",
        up="패딩 착용의 받는 피해 감소량이 {a}→{b}{ro} 증가합니다"),
    "pebble": dict(
        name="자갈돌 첨가", icon="🪨", kind="passive", cd=0,
        eff=lambda lv: 1 * lv,
        desc="나의 눈덩이의 데미지가 {v} 증가합니다"),
    "rock": dict(
        name="짱돌 첨가", icon="🗿", kind="post", cd=4,
        eff=lambda lv: 5 * lv,
        desc="사용시 다음 나의 눈덩이의 데미지가 {v} 증가합니다",
        up_name="짱돌 강화",
        up="짱돌 첨가의 피해 증가량이 {a}→{b}{ro} 증가합니다"),
    "agile": dict(
        name="민첩 훈련", icon="🤸", kind="passive", cd=0,
        eff=lambda lv: min(10 * lv, 100),
        desc="상대방의 눈덩이를 {v}% 확률로 피합니다"),
    "roll": dict(
        name="구르기", icon="🌀", kind="post", cd=6,
        eff=lambda lv: min(40 + 20 * (lv - 1), 100),
        desc="사용시 다음 상대방의 눈덩이를 {v}% 확률로 피합니다",
        up_name="구르기 강화",
        up="구르기의 회피 확률이 {a}%→{b}%로 증가합니다"),
    "radar": dict(
        name="감지 레이더", icon="🔍", kind="pre", cd=4,
        eff=lambda lv: min(20 * (lv - 1), 100),      # 다른 눈덩이도 알려줄 확률(%)
        desc="사용시 선택한 눈덩이 1개의 데미지 정보를 알려줍니다",
        up_name="감지 레이더 강화",
        up="감지 레이더의 추가 정보 확률이 {a}%→{b}%로 증가합니다"),
    "ambi": dict(
        name="양손잡이", icon="🙌", kind="pre", cd=7,
        eff=lambda lv: max(7 - (lv - 1), 1),          # 쿨타임
        desc="사용시 눈덩이를 2개 골라 던집니다",
        up_name="양손잡이 강화",
        up="양손잡이의 쿨타임이 {a}→{b}{ro} 감소합니다"),
    "trap": dict(
        name="가시 함정", icon="🌵", kind="pre", cd=4,
        eff=lambda lv: 5 * lv,                      # 5 → 10 → 15 ...
        desc="눈덩이를 하나 고르고, 그 눈덩이를 상대가 고르면 상대가 {v} 피해를 즉시 입습니다",
        up_name="가시 함정 강화",
        up="가시 함정의 피해량이 {a}→{b}{ro} 증가합니다"),
    "stamina": dict(
        name="체력 훈련", icon="💪", kind="passive", cd=0,
        eff=lambda lv: 10 * lv,
        desc="나의 최대 체력이 {v} 증가합니다"),
}


def josa_ro(n):
    """숫자 뒤 조사: 끝자리가 0(영/십/백), 3(삼), 6(육)이면 '으로', 나머지는 '로'"""
    return "으로" if n % 10 in (0, 3, 6) else "로"


def lv_of(k):
    """보유 단계. 없으면 0"""
    return s.ab_lv.get(k, 0)


def eff(k, lv=None):
    lv = lv_of(k) if lv is None else lv
    return ABILITIES[k]["eff"](lv) if lv > 0 else 0


def cd_of(k):
    """쿨타임 (양손잡이는 강화할수록 줄어듦). 아직 없는 능력은 처음 얻었을 때 기준"""
    return eff(k, max(lv_of(k), 1)) if k == "ambi" else ABILITIES[k]["cd"]


def desc_of(k, lv=None):
    """현재 보유 단계 기준 설명"""
    lv = max(lv_of(k) if lv is None else lv, 1)
    a = ABILITIES[k]
    if k == "radar":
        p = eff(k, lv)
        return a["desc"] + (f" ({p}% 확률로 다른 하나의 눈덩이 정보도 알려줍니다)" if p else "")
    if k == "ambi":
        return a["desc"]
    return a["desc"].format(v=eff(k, lv))


def up_desc_of(k):
    """이미 가진 능력을 다시 얻을 때(강화) 설명"""
    lv = lv_of(k)
    a_, b_ = eff(k, lv), eff(k, lv + 1)
    if k == "radar" and a_ == 0:
        return f"감지 레이더 사용시 {b_}% 확률로 다른 하나의 눈덩이의 정보도 알려줍니다"
    return ABILITIES[k]["up"].format(a=a_, b=b_, ro=josa_ro(b_))


def is_maxed(k):
    """더 강화해도 효과가 그대로면 최대 단계 (확률 100%, 쿨타임 1 등)"""
    lv = lv_of(k)
    return lv > 0 and eff(k, lv + 1) == eff(k, lv)


KIND_LABEL = {"passive": "상시", "shuffle": "섞기 전", "pre": "고르기 전", "post": "던지기 전"}
USE_KIND_MAX = 3        # 사용 능력(섞기 전 / 고르기 전 / 던지기 전)은 종류별 최대 3가지까지 보유

# 능력 등장 중요도 (등장 확률 = 중요도 / 후보 전체 중요도 합)
WEIGHT_PASSIVE = 2      # 상시 능력
WEIGHT_USE = 1          # 사용 능력
WEIGHT_OWNED = 3        # 이미 얻은 능력 (강화)


def kind_tag(k):
    """[상시] 또는 [섞기 전/고르기 전/던지기 전 · 쿨타임]"""
    a = ABILITIES[k]
    label = KIND_LABEL[a["kind"]]
    return label if a["kind"] == "passive" else f"{label} · 쿨타임 {cd_of(k)}라운드"


FINAL_LEVEL = 10   # 이 레벨을 깨면 "클리어!" → 무한모드 도전 여부를 물어봄
OPP_HP = [8, 10, 14, 18, 24, 30, 38, 46, 56, 70]   # 레벨 1~10 상대 HP


def opp_max_hp(level):
    # 레벨 1~10은 표대로, 그 뒤(무한모드)는 레벨 1당 10씩 증가
    if level <= len(OPP_HP):
        return OPP_HP[level - 1]
    return OPP_HP[-1] + (level - len(OPP_HP)) * 10


DRAIN_TIME = 0.6   # HP 1칸을 깎는 데 걸리는 기준 시간(초)


def tick(dmg):
    """HP 1칸이 줄어드는 간격(초). 총 피해에 비례해서 빨라짐
    (피해 1 → 0.6초 간격, 피해 6 → 0.1초, 피해 17 → 약 0.035초)"""
    return DRAIN_TIME / max(dmg, 1)


# ---------------------------------------------------------------- 상태 관리
def new_round():
    s.balls = random.choices(DAMAGES, k=3)   # 랜덤 데미지 눈덩이 3개 (9 9 5처럼 겹칠 수 있음)
    s.phase = "show"                      # show -> pick -> throw
    s.my_idxs = []
    s.ai_idx = None
    s.mode = None                         # None / "detect" / "double"
    s.double_sel = []
    s.mode_idx = None                     # 지금 쓰는 '고르기 전' 능력(보유 슬롯 번호)
    s.detected = []
    s.radar_msg = None                    # 감지 레이더 강화로 추가 정보를 얻었을 때 안내
    s.trap_idx = None                     # 가시 함정을 설치한 눈덩이 번호
    s.trap_hit = 0                        # 상대가 함정 눈덩이를 골랐을 때 줄 피해 (던지기 단계 시작 시 적용)
    s.active = set()                      # 이번 라운드에 켜 둔 '고른 후' 능력(보유 슬롯 번호)


def start_level(level):
    s.level = level
    s.my_hp = s.my_max
    s.opp_hp = opp_max_hp(level)
    s.cd = [0] * len(s.abilities)         # 능력마다 쿨타임 (레벨 시작 시 초기화)
    new_round()


def reset_game():
    s.abilities = []                      # 보유 능력 (종류별 1칸, 중복 없음)
    s.ab_lv = {}                          # 능력별 보유 단계 (1 = 처음 얻음, 2 = 1번 강화 ...)
    s.my_max = BASE_MY_HP
    s.endless = False                     # 무한모드 진행 중인지
    start_level(1)


def use_ability(idx):
    # 사용한 뒤 N라운드 동안 쓸 수 없음 (라운드가 끝날 때마다 1씩 감소)
    s.cd[idx] = cd_of(s.abilities[idx]) + 1


def end_round():
    s.cd = [max(0, c - 1) for c in s.cd]
    new_round()


def clear_level():
    # 마지막 레벨을 처음 깼으면 클리어 화면, 아니면 바로 능력 선택
    s.phase = "victory" if s.level == FINAL_LEVEL and not s.endless else "clear"
    s.offer = pick_offer(3)                            # 능력 3가지 중 하나 선택


def can_offer(k):
    if is_maxed(k):                                    # 최대로 강화된 능력은 제외
        return False
    kind = ABILITIES[k]["kind"]
    if lv_of(k) or kind == "passive":
        return True
    # 새 사용 능력: 같은 종류(섞기 전/고르기 전/던지기 전)를 이미 3가지 가졌으면 제외
    return sum(ABILITIES[h]["kind"] == kind for h in s.abilities) < USE_KIND_MAX


def weight_of(k):
    if lv_of(k):
        return WEIGHT_OWNED
    return WEIGHT_PASSIVE if ABILITIES[k]["kind"] == "passive" else WEIGHT_USE


def pick_offer(n):
    """중요도에 비례한 확률로 서로 다른 능력 n개를 뽑음"""
    pool = [k for k in ABILITIES if can_offer(k)]
    out = []
    while pool and len(out) < n:
        k = random.choices(pool, weights=[weight_of(x) for x in pool])[0]
        out.append(k)
        pool.remove(k)
    return out


# 이전 버전 세션이면 새로 시작
if "level" not in s or "ab_lv" not in s or "radar_msg" not in s or "endless" not in s or "trap_idx" not in s:
    reset_game()

# ---------------------------------------------------------------- 화면 상단
st.title("❄️ 랜덤 눈싸움")
st.caption(f"레벨 {s.level}" + (" · ♾️ 무한모드" if s.endless else ""))

with st.sidebar:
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
        line = f"{a['icon']} **{a['name']}**{badge}{tag}  \n{desc_of(k)}"
        if a["kind"] != "passive":
            line += f"  \n쿨타임 {cd_of(k)}라운드" + (
                f" · 남은 {s.cd[idx]}라운드" if s.cd[idx] else " · 사용 가능")
        st.markdown(line)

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
.sb-card.mine { border-color: #e53935; }
.sb-card.mine .tag { color: #e53935; }
.sb-card.opp { border-color: #1e88e5; }
.sb-card.opp .tag { color: #1e88e5; }
.sb-card.rest .tag { color: #78909c; }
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
.ab-card.dim { opacity: 0.45; }
/* 사용 가능: 초록 / 적용중: 진한 초록 / 쿨타임: 회색 */
.ab-card.s-ready { border-color: #43a047; } .ab-card.s-ready .tag { color: #43a047; }
.ab-card.s-active { border-color: #1b5e20; background: #e8f5e9; }
.ab-card.s-active .tag { color: #1b5e20; }
.ab-card.s-cool { border-color: #b0bec5; } .ab-card.s-cool .tag { color: #78909c; }
/* 카드 전체가 버튼: 투명한 버튼을 카드 위에 덮어 씌움
   (Streamlit이 버튼 영역을 fit-content 폭으로 잡아서 강제로 카드 크기에 맞춤) */
[class*="st-key-abcard_"] { position: relative; gap: 0; }
[class*="st-key-abcard_"] [data-testid="stElementContainer"]:has(button) {
    position: absolute !important; inset: 0 !important; margin: 0 !important;
    width: 100% !important; height: 100% !important; max-width: none !important;
    z-index: 2;
}
[class*="st-key-abcard_"] [data-testid="stButton"],
[class*="st-key-abcard_"] button {
    width: 100% !important; height: 100% !important; min-height: 0 !important;
}
[class*="st-key-abcard_"] button { opacity: 0; cursor: pointer; }
[class*="st-key-abcard_"] button:disabled { cursor: default; }
[class*="st-key-abcard_"]:has(button:not(:disabled)):hover .ab-card {
    transform: translateY(-3px); transition: transform 0.15s;
}
.ab-card.still { animation: none; min-height: 210px; }
/* 섞기 / 던지기: 가로로 긴 직사각형 버튼 */
[class*="st-key-bigbtn_"] button {
    height: 60px; border-radius: 8px;
}
[class*="st-key-bigbtn_"] button p { font-size: 1.25rem; font-weight: 800; }
.sb-card.show .tag { color: #78909c; }
@keyframes sbflip {
    0%   { transform: rotateY(90deg) scale(0.9); }
    100% { transform: rotateY(0deg) scale(1); }
}
</style>
"""
st.markdown(CARD_CSS, unsafe_allow_html=True)


def card_html(i, value=None, who=None, tag=None):
    """value가 있으면 뒤집힌(숫자 공개) 카드, who는 'mine' / 'opp' / 'rest'"""
    if value is None:
        return (f'<div class="sb-card"><div class="big">❄️</div>'
                f'<div class="tag">눈덩이 {i + 1}</div></div>')
    tag = tag or {"mine": "내가 고른 눈덩이", "opp": "상대가 고른 눈덩이",
                  "show": f"눈덩이 {i + 1}"}.get(who, "아무도 안 고른 눈덩이")
    return (f'<div class="sb-card flip {who}"><div class="big">{value}</div>'
            f'<div class="tag">{tag}</div></div>')


def _card(cls, icon, name, tag, desc, extra=""):
    return (f'<div class="ab-card {cls}"><div class="icon">{icon}</div>'
            f'<div class="name">{name}</div>'
            f'<div class="tag">[{tag}]</div>'
            f'<div class="desc">{desc}</div>{extra}</div>')


def offer_card(k):
    """레벨 클리어 후 선택 화면 카드: 처음 얻는 능력 / 이미 가진 능력(강화)을 구분"""
    a = ABILITIES[k]
    cls = "passive" if a["kind"] == "passive" else "act"
    owned = lv_of(k)
    if not owned:                                  # 처음 얻는 능력
        return _card(cls, a["icon"], a["name"], kind_tag(k), desc_of(k, 1))
    if "up" in a:                                  # 강화
        return _card("upg", a["icon"], a["up_name"], "강화", up_desc_of(k))
    # 상시 능력: 같은 설명, 효과만 더해짐
    return _card(cls, a["icon"], a["name"], kind_tag(k), desc_of(k, 1))


def use_card(k, state, cd_left):
    """state: 'active'(적용중) / 'ready'(사용 가능) / 'cool'(쿨타임 중)"""
    a = ABILITIES[k]
    tag = {"active": "적용중 · 다시 누르면 취소", "ready": "사용 가능",
           "cool": f"남은 쿨타임 : {cd_left}"}[state]
    return _card(f"act s-{state} still", a["icon"], a["name"], tag, desc_of(k))


def ability_use_cards(idxs, lock_others=False):
    """능력 카드를 그린다. 카드 자체를 누르면 사용 / 적용중이면 취소.
    lock_others: 적용중이 아닌 카드는 누를 수 없게 함. 눌린 능력의 번호를 돌려준다."""
    clicked = None
    for row in range(0, len(idxs), 3):
        cols = st.columns(3)
        for c, idx in zip(cols, idxs[row:row + 3]):
            k = s.abilities[idx]
            used = idx in s.active or idx == s.mode_idx   # 고르기 전 능력은 선택 중일 때 적용중
            ready = s.cd[idx] == 0 and not used
            state = "active" if used else ("ready" if ready else "cool")
            with c.container(key=f"abcard_{idx}"):
                st.markdown(use_card(k, state, s.cd[idx]), unsafe_allow_html=True)
                clickable = used or (ready and not lock_others)
                if st.button(" ", key=f"use_{idx}", disabled=not clickable):
                    clicked = idx
    return clicked


hp_ph = st.empty()


def hp_row(label, hp, max_hp, color, track):
    pct = max(hp, 0) / max_hp * 100
    return (
        '<div style="display:flex;align-items:center;margin-bottom:10px;">'
        f'<div style="width:90px;font-weight:700;font-size:1.05rem;color:{color};">{label}</div>'
        f'<div style="flex:1;position:relative;height:34px;border-radius:17px;background:{track};overflow:hidden;">'
        f'<div style="width:{pct}%;height:100%;background:{color};transition:width 0.2s;"></div>'
        '<div style="position:absolute;inset:0;display:flex;align-items:center;'
        'justify-content:center;font-weight:800;font-size:1.15rem;color:#000;">'
        f'{max(hp, 0)} / {max_hp}</div></div></div>'
    )


def draw_hp():
    # 첫째 줄: 내 HP(빨강), 둘째 줄: 상대 HP(파랑)
    hp_ph.markdown(
        hp_row("내 HP", s.my_hp, s.my_max, "#e53935", "#ffcdd2")
        + hp_row("상대 HP", s.opp_hp, opp_max_hp(s.level), "#1e88e5", "#bbdefb"),
        unsafe_allow_html=True,
    )


def drain(key, dmg):
    """HP가 1씩 순차적으로 줄어드는 연출 (피해가 클수록 빠르게)"""
    for _ in range(dmg):
        if s[key] <= 0:
            break
        s[key] -= 1
        draw_hp()
        time.sleep(tick(dmg))


draw_hp()
st.divider()

# ---------------------------------------------------------------- 레벨 클리어: 능력 선택
if s.phase == "victory":
    st.success(f"🏆 클리어! 레벨 {FINAL_LEVEL}까지 모두 이겼어요!")
    st.subheader("무한모드에 도전할까요?")
    st.write(f"지금 가진 능력을 그대로 가지고 레벨 {FINAL_LEVEL + 1}부터 계속 싸워요. "
             "상대 HP는 레벨마다 10씩 늘어나요.")
    c1, c2 = st.columns(2)
    if c1.button("♾️ 무한모드 도전", key="bigbtn_endless", use_container_width=True):
        s.endless = True
        s.phase = "clear"                 # 평소처럼 능력을 하나 고른 뒤 레벨 11 시작
        st.rerun()
    if c2.button("🔄 처음부터 다시", key="bigbtn_restart", use_container_width=True):
        reset_game()
        st.rerun()
    st.stop()

if s.phase == "clear":
    st.success(f"🎉 레벨 {s.level} 클리어!")
    st.subheader("능력을 하나 고르세요 (3가지 중 1)")
    cols = st.columns(3)
    for c, k in zip(cols, s.offer):
        c.markdown(offer_card(k), unsafe_allow_html=True)
        if c.button("선택", key=f"ab_{k}", use_container_width=True):
            if k in s.ab_lv:
                s.ab_lv[k] += 1           # 이미 가진 능력: 강화
            else:
                s.abilities.append(k)
                s.ab_lv[k] = 1
            if k == "stamina":
                s.my_max += 10
            start_level(s.level + 1)
            st.rerun()
    st.stop()

if s.phase == "lose":
    st.error("💀 눈덩이에 맞아 쓰러졌어요... 능력을 모두 잃었어요.")
    if st.button("레벨 1부터 다시 시작"):
        reset_game()
        st.rerun()
    st.stop()

# ---------------------------------------------------------------- 1단계: 눈덩이 3개 보여주기
if s.phase == "show":
    st.subheader("이번 라운드의 눈덩이")
    cols = st.columns(3)
    for i, c in enumerate(cols):
        c.markdown(card_html(i, s.balls[i], "show"), unsafe_allow_html=True)
    if st.button("🔀 섞기!", key="bigbtn_shuffle", use_container_width=True):
        random.shuffle(s.balls)
        s.phase = "pick"
        st.rerun()
    st.write("잘 기억해두세요! 곧 섞습니다.")

    # 섞기 버튼 아래에 '섞기 전' 능력 카드 (적용중인 카드를 다시 누르면 취소)
    shuf = [i for i, k in enumerate(s.abilities) if ABILITIES[k]["kind"] == "shuffle"]
    if shuf:
        st.markdown("**능력**")
        clicked = ability_use_cards(shuf)
        if clicked is not None:
            if clicked in s.active:
                s.active.discard(clicked)
                s.cd[clicked] = 0
            else:
                s.active.add(clicked)
                use_ability(clicked)
            st.rerun()

# ---------------------------------------------------------------- 2단계: 하나 고르기
elif s.phase == "pick":
    st.subheader("눈덩이를 하나 고르세요")
    st.markdown(
        "<style>.st-key-ballrow button {height: 150px; font-size: 1.4rem; "
        "font-weight: 700; border-radius: 14px;}</style>",
        unsafe_allow_html=True,
    )

    if s.mode == "detect":
        st.info("🔍 데미지를 확인할 눈덩이를 하나 선택하세요.")
    elif s.mode == "double":
        st.info(f"🙌 던질 눈덩이를 두 개 고르세요. ({len(s.double_sel)}/2)")
    elif s.mode == "trap":
        st.info("🌵 가시 함정을 설치할 눈덩이를 하나 선택하세요.")
    if s.trap_idx is not None:
        st.caption(f"🌵 눈덩이 {s.trap_idx + 1}에 가시 함정이 설치돼 있어요. 이 눈덩이는 내가 고를 수 없어요.")
    if s.radar_msg:
        st.success(s.radar_msg)

    def cancel_mode():
        s.mode = None
        s.mode_idx = None
        s.double_sel = []

    def go_throw():
        # 상대가 함정 눈덩이를 골랐으면 던지기 단계 시작 때 피해를 줌
        if s.trap_idx is not None and s.ai_idx == s.trap_idx:
            s.trap_hit = eff("trap")
        s.phase = "throw"

    with st.container(key="ballrow"):
        cols = st.columns(3)
        for i, c in enumerate(cols):
            label = f"❄️ 눈덩이 {i + 1}"
            if i in s.detected:
                label += f" · 피해 {s.balls[i]}"
            if i in s.double_sel:
                label += " ✅"
            if i == s.trap_idx:
                label += " 🌵"
            if s.mode == "detect":
                off = i in s.detected
            elif s.mode == "trap":
                off = False
            else:                                 # 내 눈덩이 고르기: 함정 눈덩이는 못 고름
                off = i in s.double_sel or i == s.trap_idx
            if c.button(label, key=f"pick{i}", use_container_width=True, disabled=off):
                if s.mode == "detect":
                    s.detected.append(i)
                    use_ability(s.mode_idx)
                    # 감지 레이더 강화: 확률적으로 다른 눈덩이 하나도 공개
                    others = [j for j in range(3) if j not in s.detected]
                    if others and random.random() < eff("radar") / 100:
                        j = random.choice(others)
                        s.detected.append(j)
                        s.radar_msg = f"🔍 감지 레이더 강화! 눈덩이 {j + 1}의 정보도 알아냈어요."
                    cancel_mode()
                elif s.mode == "trap":
                    s.trap_idx = i
                    use_ability(s.mode_idx)
                    cancel_mode()
                elif s.mode == "double":
                    s.double_sel.append(i)
                    if len(s.double_sel) == 2:
                        use_ability(s.mode_idx)
                        s.my_idxs = list(s.double_sel)
                        s.ai_idx = [j for j in range(3) if j not in s.my_idxs][0]
                        cancel_mode()
                        go_throw()
                else:
                    s.my_idxs = [i]
                    s.ai_idx = random.choice([j for j in range(3) if j != i])
                    go_throw()
                st.rerun()

    # 눈덩이 선택 아래에 능력 카드 (적용중인 카드를 다시 누르면 취소)
    pre = [i for i, k in enumerate(s.abilities) if ABILITIES[k]["kind"] == "pre"]
    if pre:
        st.markdown("**능력**")
        clicked = ability_use_cards(pre, lock_others=s.mode is not None)
        if clicked is not None:
            if clicked == s.mode_idx:                 # 취소
                cancel_mode()
            else:
                k = s.abilities[clicked]
                if k == "radar" and len(s.detected) == 3:
                    pass                              # 이미 전부 확인함
                elif k == "trap" and s.trap_idx is not None:
                    pass                              # 이미 설치함
                else:
                    s.mode_idx = clicked
                    s.double_sel = []
                    s.mode = {"radar": "detect", "ambi": "double", "trap": "trap"}[k]
            st.rerun()

# ---------------------------------------------------------------- 3단계: 능력 사용 + 던지기
elif s.phase == "throw":
    my_ds = [s.balls[i] for i in s.my_idxs]
    ai_d = s.balls[s.ai_idx]

    # 피해 계산: 추가/감소량은 합쳐서 하나로 표시 (예: 9+6, 9-8)
    act = {s.abilities[i] for i in s.active}
    pebble = eff("pebble")                                     # 상시
    rock = eff("rock") if "rock" in act else 0                 # 첫 번째 눈덩이에만
    padding = eff("padding") if "padding" in act else 0

    my_final, my_formula = [], []
    for n, d in enumerate(my_ds):
        plus = pebble + (rock if n == 0 else 0)
        my_final.append(d + plus)
        my_formula.append(f"{d}+{plus}" if plus else f"{d}")

    ai_final = max(0, ai_d - padding)
    ai_formula = f"{ai_d}-{padding}" if padding else f"{ai_d}"

    agile_p = eff("agile") / 100
    roll_p = eff("roll") / 100 if "roll" in act else 0
    dodge_p = 1 - (1 - agile_p) * (1 - roll_p)

    # 제목 자리: 던지기 전에는 "준비 완료!", 던지는 동안에는 가장 최근 로그로 바뀜
    head_ph = st.empty()
    head_ph.subheader("준비 완료!")
    cols = st.columns(3)
    for i, c in enumerate(cols):
        if i in s.my_idxs:
            c.markdown(card_html(i, my_formula[s.my_idxs.index(i)], "mine"),
                       unsafe_allow_html=True)
        elif i == s.ai_idx:
            trapped = "상대가 고른 눈덩이 · 🌵 함정!" if i == s.trap_idx else None
            c.markdown(card_html(i, ai_formula, "opp", trapped), unsafe_allow_html=True)
        else:
            c.markdown(card_html(i, s.balls[i], "rest"), unsafe_allow_html=True)
    st.markdown("🟥 빨간 테두리: 내 눈덩이 &nbsp;·&nbsp; 🟦 파란 테두리: 상대 눈덩이")

    # 가시 함정 발동: 상대가 함정 눈덩이를 고르면 즉시 피해
    if s.trap_hit:
        hit, s.trap_hit = s.trap_hit, 0
        time.sleep(0.3)
        head_ph.subheader(f"🌵 가시 함정 발동! 상대 피해 {hit}")
        drain("opp_hp", hit)
        if s.opp_hp <= 0:
            time.sleep(0.6)
            clear_level()
            st.rerun()
        time.sleep(0.6)
        head_ph.subheader("준비 완료!")

    # 눈덩이와 능력 사이에 던지기 버튼, 그 아래에 피해 정보
    throw = st.button("🎯 던지기!", key="bigbtn_throw", use_container_width=True)
    total = sum(my_final)

    if throw:
        # 보정(+/-)이 있거나 2개를 던졌으면 합계를 "총 피해"로 알려줌
        my_mod = len(my_final) > 1 or total != sum(my_ds)
        head_ph.subheader(f"내 눈덩이! {'총 피해' if my_mod else '피해'} {total}")
        drain("opp_hp", total)
        if s.opp_hp <= 0:
            clear_level()
            st.rerun()

        time.sleep(0.4)
        if random.random() < dodge_p:
            head_ph.subheader("🌀 상대방의 눈덩이 회피!")
            time.sleep(0.8)
        else:
            head_ph.subheader(f"상대의 눈덩이! {'총 피해' if padding else '피해'} {ai_final}")
            drain("my_hp", ai_final)
            if ai_final == 0:          # 피해 0: HP가 안 깎여도 로그를 잠시 보여줌
                time.sleep(0.8)
            if s.my_hp <= 0:
                s.phase = "lose"
                st.rerun()

        end_round()
        st.rerun()

    # 던지기 버튼 아래에 능력 카드 (적용중인 카드를 다시 누르면 취소)
    post = [i for i, k in enumerate(s.abilities) if ABILITIES[k]["kind"] == "post"]
    if post:
        st.markdown("**능력**")
        clicked = ability_use_cards(post)
        if clicked is not None:
            if clicked in s.active:              # 취소: 쿨타임도 되돌림
                s.active.discard(clicked)
                s.cd[clicked] = 0
            else:
                s.active.add(clicked)
                use_ability(clicked)
            st.rerun()
