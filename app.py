"""考古題教練：選課 → 引導式作答 → 分析出題風格並生成新題。"""
import json
import os
import re
from pathlib import Path

import streamlit as st

BASE = Path(__file__).parent
EXAM_DIR = BASE / "data" / "exams"
MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5")

st.set_page_config(page_title="考古題教練", page_icon="📚", layout="wide")


# ───────────────────────── LLM 呼叫 ─────────────────────────
def _secret(name):
    try:
        v = st.secrets.get(name)
    except Exception:
        v = None
    v = v or os.getenv(name)
    if v and "KEY" in name:
        # 清掉 key 裡的全形字元、隱形字元、空白、引號等非 ASCII 可見字元
        v = re.sub(r"[^\x21-\x7e]", "", str(v)).strip("\"'")
    return v


def get_api_key():
    """回傳任一可用的 key；都沒有就是 Demo 模式。"""
    return _secret("ANTHROPIC_API_KEY") or _secret("GEMINI_API_KEY") or _secret("GEMINI_API_KEY_2") or _secret("GOOGLE_API_KEY")


def _call_anthropic(key, system, user, max_tokens):
    import anthropic

    client = anthropic.Anthropic(api_key=key)
    resp = client.messages.create(
        model=MODEL,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
    )
    return "".join(b.text for b in resp.content if b.type == "text")


GEMINI_MODELS = ["gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash"]


def _call_gemini(key, system, user, deadline):
    import time

    from google import genai
    from google.genai import types

    errs = []
    models = [m for m in [_secret("GEMINI_MODEL")] + GEMINI_MODELS if m]
    models = list(dict.fromkeys(models))  # 去重、保留順序
    for model in models:
        for think in (True, False):  # 先用低思考等級（快），不支援再退回預設
            remaining = deadline - time.time()
            if remaining < 5:
                errs.append("總等待時間用完，已停止嘗試")
                raise RuntimeError(" | ".join(errs).replace(key, "***"))
            client = genai.Client(
                api_key=key, http_options=types.HttpOptions(timeout=int(min(45, remaining) * 1000))
            )
            cfg = dict(system_instruction=system, max_output_tokens=8192)
            if think:
                cfg["thinking_config"] = types.ThinkingConfig(thinking_level="LOW")
            try:
                r = client.models.generate_content(
                    model=model, contents=user, config=types.GenerateContentConfig(**cfg)
                )
                if r.text:
                    return r.text
                errs.append(f"{model}: 沒有回傳文字")
                break
            except Exception as e:
                code = getattr(e, "code", None) or getattr(e, "status_code", None)
                if think and code == 400:
                    continue  # 這個模型不支援 thinking_level，改用預設再試
                errs.append(f"{model}: {type(e).__name__} {str(e)[:120]}")
                break
    raise RuntimeError(" | ".join(errs).replace(key, "***"))


def llm(system: str, user: str, max_tokens: int = 1500):
    """回傳文字；沒有 key 或呼叫失敗時回傳 None（呼叫端會改用 demo 內容，不讓畫面崩潰）。"""
    import time

    deadline = time.time() + 90  # 整個 AI 呼叫最多等 90 秒
    providers = []
    if _secret("ANTHROPIC_API_KEY"):
        providers.append(lambda: _call_anthropic(_secret("ANTHROPIC_API_KEY"), system, user, max_tokens))
    for kname in ["GEMINI_API_KEY", "GEMINI_API_KEY_2", "GOOGLE_API_KEY"]:
        gk = _secret(kname)
        if gk:
            providers.append(lambda gk=gk: _call_gemini(gk, system, user, deadline))
    if not providers:
        return None
    last = None
    for call in providers:
        try:
            return call()
        except Exception as e:
            last = e
    st.warning(f"AI 呼叫失敗，已改用預設內容。原因：{str(last)[:500]}")
    return None


def extract_json(text: str):
    """從模型輸出中盡量取出 JSON（容忍 ```json 圍欄與前後文字）。"""
    if not text:
        return None
    text = re.sub(r"```(?:json)?", "", text)
    m = re.search(r"(\{.*\}|\[.*\])", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except json.JSONDecodeError:
        return None


# ───────────────────────── 題庫載入 ─────────────────────────
def load_library():
    """檔名格式：課名__老師__學期考試.txt → {(課名, 老師): [(標籤, 全文), ...]}"""
    lib = {}
    for f in sorted(EXAM_DIR.glob("*.txt")):
        parts = f.stem.split("__")
        if len(parts) != 3:
            continue
        course, teacher, label = parts
        lib.setdefault((course, teacher), []).append((label, f.read_text(encoding="utf-8")))
    return lib


def read_upload(file) -> str:
    if file.name.lower().endswith(".pdf"):
        from pypdf import PdfReader

        return "\n".join((p.extract_text() or "") for p in PdfReader(file).pages)
    return file.read().decode("utf-8", errors="ignore")


def split_questions(text: str):
    """依「第N題 / Q1 / 1.」切題；切不出來就整份當一題。"""
    pat = re.compile(r"^\s*(?:第\s*\d+\s*題|Q\s*\d+|\d+\s*[\.、)])", re.M)
    idx = [m.start() for m in pat.finditer(text)]
    if len(idx) < 2:
        return [text.strip()]
    idx.append(len(text))
    return [text[a:b].strip() for a, b in zip(idx, idx[1:]) if text[a:b].strip()]


# ───────────────────────── Prompts ─────────────────────────
TUTOR_SYSTEM = """你是大學課程的蘇格拉底式家教。學生正在練習一題考古題。
規則：
1. 除非指令明確要求「完整解答」，否則絕對不要給出最終答案或完整解題過程。
2. 提示分級：等級1只點出考的概念與方向；等級2給關鍵公式或解題步驟的骨架；等級3帶到最後一步前，仍不給最終數值。
3. 評語時先肯定做對的部分，指出錯誤或缺漏的位置，再用一個問題引導學生自己修正。
4. 使用繁體中文，語氣友善，簡短（200字內）。"""

SOLVE_SYSTEM = "你是大學課程助教。請用繁體中文給出這題的完整解答：先列出考點，再逐步推導，最後列出常見錯誤。"

ANALYZE_SYSTEM = """你是考試分析專家。閱讀以下考古題，輸出 JSON（只輸出 JSON）：
{"topics": ["考點..."], "question_types": {"計算題": 比例, "觀念題": 比例, ...},
 "difficulty": 1到5的數字, "style": "出題風格描述（敘述方式、是否有情境、是否需推導、配分習慣）",
 "typical_traps": ["常見陷阱..."]}"""

GENERATE_SYSTEM = """你是這門課的出題老師。依據提供的「風格分析」與考古題原文，出全新的題目：
不得與原題相同，但考點分布、題型、敘述風格、配分習慣要一致，難度依指定調整。
只輸出 JSON 陣列，每題格式：
{"question": "題目", "points": 配分, "topic": "考點", "answer": "完整解答", "rubric": "評分重點"}
使用繁體中文。"""


# ───────────────────────── Demo 模式內容 ─────────────────────────
DEMO_HINTS = {
    1: "💡 提示 1（方向）：先想想這題在考哪個概念？把題目給的已知量和所求量分開列出來。",
    2: "💡 提示 2（骨架）：找出連結已知量與所求量的公式，想想要先求哪個中間量。",
    3: "💡 提示 3（臨門一腳）：把數值代入前，先檢查單位是否一致，最後一步只剩代入計算。",
}
DEMO_FEEDBACK = "（Demo 模式）我看到你已經寫出想法了！試著檢查：你用的公式適用條件都符合嗎？單位有沒有統一？"
DEMO_ANALYSIS = {
    "topics": ["牛頓運動定律", "功與能量", "動量守恆"],
    "question_types": {"計算題": 0.6, "觀念題": 0.4},
    "difficulty": 3,
    "style": "（Demo）題目以生活情境開頭，需寫出推導過程，每題配分 15–25。",
    "typical_traps": ["忘記摩擦力方向", "單位未換算"],
}
DEMO_QUESTIONS = [
    {
        "question": "（Demo）一個 3 kg 的木塊在粗糙水平面上以 12 N 的水平力推動，動摩擦係數 0.2，求加速度。",
        "points": 20,
        "topic": "牛頓運動定律",
        "answer": "f = μmg = 0.2×3×9.8 = 5.88 N；a = (12 − 5.88)/3 ≈ 2.04 m/s²",
        "rubric": "正確列出受力 (8)、算出摩擦力 (6)、算出加速度 (6)",
    }
]


# ───────────────────────── 介面 ─────────────────────────
st.title("📚 考古題教練")
st.caption("選課 → 引導式作答 → 依考古題風格生成新題")

demo_mode = get_api_key() is None
if demo_mode:
    st.warning("目前是 Demo 模式（未設定 GEMINI_API_KEY 或 ANTHROPIC_API_KEY），AI 回覆為預設內容。")

lib = load_library()

with st.sidebar:
    st.header("1️⃣ 選擇課程")
    source = st.radio("題庫來源", ["內建題庫", "上傳我的考古題"], horizontal=True)
    exam_text, exam_name = "", ""

    if source == "內建題庫":
        if not lib:
            st.error("data/exams 沒有題庫檔案")
        else:
            course = st.selectbox("課名", sorted({c for c, _ in lib}))
            teacher = st.selectbox("老師", sorted({t for c, t in lib if c == course}))
            exams = lib[(course, teacher)]
            labels = [lbl for lbl, _ in exams]
            picked = st.multiselect("學期考試", labels, default=labels)
            exam_text = "\n\n".join(t for lbl, t in exams if lbl in picked)
            exam_name = f"{course}／{teacher}"
    else:
        files = st.file_uploader("上傳 PDF 或 txt", type=["pdf", "txt"], accept_multiple_files=True)
        exam_name = st.text_input("課名／老師（自由填寫）", "我的課程")
        exam_text = "\n\n".join(read_upload(f) for f in files) if files else ""

    st.caption("考古題請確認可合法使用，僅供個人複習。")

if not exam_text.strip():
    st.info("請先在左側選擇或上傳考古題。")
    st.stop()

questions = split_questions(exam_text)
tab1, tab2 = st.tabs(["2️⃣ 引導式作答", "3️⃣ 風格分析與仿題"])

# ── Tab 1：引導式作答 ──
with tab1:
    st.subheader(f"{exam_name}：共 {len(questions)} 題")
    qi = st.selectbox(
        "選擇題目", range(len(questions)), format_func=lambda i: f"第 {i + 1} 題：{questions[i][:24]}…"
    )
    q = questions[qi]
    state_key = f"{exam_name}-{qi}"
    if st.session_state.get("active") != state_key:
        st.session_state.update(active=state_key, hint=0, hints=[], feedback=None, solution=None)

    st.markdown("#### 題目")
    st.markdown(q)

    answer = st.text_area("你的想法／作答（寫到哪算哪，卡住也可以先寫已知量）", height=140, key=f"ans-{state_key}")

    c1, c2, c3 = st.columns(3)
    if c1.button("💡 給我提示", use_container_width=True, disabled=st.session_state.hint >= 3):
        level = st.session_state.hint + 1
        out = llm(TUTOR_SYSTEM, f"題目：\n{q}\n\n學生目前作答：\n{answer or '（尚未作答）'}\n\n請給【提示等級 {level}】。", 600)
        st.session_state.hint = level
        st.session_state.hints.append(out or DEMO_HINTS[level])
    if c2.button("✅ 檢查我的作答", use_container_width=True, disabled=not answer.strip()):
        out = llm(TUTOR_SYSTEM, f"題目：\n{q}\n\n學生作答：\n{answer}\n\n請評語並用一個問題引導，不要給完整答案。", 700)
        st.session_state.feedback = out or DEMO_FEEDBACK
    if c3.button("📖 看完整解答", use_container_width=True):
        out = llm(SOLVE_SYSTEM, f"題目：\n{q}", 1500)
        st.session_state.solution = out or "（Demo 模式）請設定 API key 以產生完整解答。"

    for h in st.session_state.hints:
        st.info(h)
    if st.session_state.feedback:
        st.success(st.session_state.feedback)
    if st.session_state.solution:
        st.markdown("#### 完整解答")
        st.markdown(st.session_state.solution)

# ── Tab 2：分析風格並生成新題 ──
with tab2:
    st.subheader("先分析考古題，再仿題")
    colA, colB = st.columns(2)
    n = colA.slider("要生成幾題", 1, 5, 3)
    diff = colB.select_slider("難度", ["比考古題簡單", "與考古題相當", "比考古題難"], value="與考古題相當")

    if st.button("🔍 分析風格", use_container_width=True):
        with st.spinner("分析中…"):
            raw = llm(ANALYZE_SYSTEM, exam_text[:12000], 1200)
            st.session_state.analysis = extract_json(raw) if raw else DEMO_ANALYSIS

    analysis = st.session_state.get("analysis")
    if analysis:
        m1, m2 = st.columns([1, 2])
        m1.metric("難度（1–5）", analysis.get("difficulty", "?"))
        m1.write("**考點**：" + "、".join(analysis.get("topics", [])))
        m2.write("**題型比例**")
        m2.bar_chart(analysis.get("question_types", {}))
        st.write("**出題風格**：", analysis.get("style", ""))
        if analysis.get("typical_traps"):
            st.write("**常見陷阱**：" + "、".join(analysis["typical_traps"]))

        if st.button("✨ 依此風格生成新題", type="primary", use_container_width=True):
            with st.spinner("出題中…"):
                raw = llm(
                    GENERATE_SYSTEM,
                    f"風格分析：{json.dumps(analysis, ensure_ascii=False)}\n"
                    f"出 {n} 題，難度：{diff}。\n\n考古題原文：\n{exam_text[:12000]}",
                    3500,
                )
                st.session_state.newq = (extract_json(raw) if raw else DEMO_QUESTIONS) or []
                if raw and not st.session_state.newq:
                    st.error("模型輸出格式有誤，請再按一次生成。")

    for i, item in enumerate(st.session_state.get("newq", []), 1):
        with st.container(border=True):
            st.markdown(f"**新題 {i}**（{item.get('points', '?')} 分｜{item.get('topic', '')}）")
            st.markdown(item.get("question", ""))
            with st.expander("先自己想，再看解答與評分重點"):
                st.markdown(item.get("answer", ""))
                st.caption("評分重點：" + str(item.get("rubric", "")))
