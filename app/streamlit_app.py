"""RiskCrew side by side: the same request run normally and with a fault switched on.

    uv run streamlit run app/streamlit_app.py

Needs the virtual sensor serving the care home week (see the README) and, for the
routed analyst, ANTHROPIC_API_KEY in the environment or in .env.
"""

from __future__ import annotations

import asyncio
import html
import os
from pathlib import Path

import httpx
import streamlit as st
from dotenv import load_dotenv

from riskcrew.config import Faults, load_sources
from riskcrew.demo import RunOutcome, run_pipeline

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

REQUESTS = [
    "Assess the indoor air quality risk for Care Home A this week and produce a report with "
    "recommended actions.",
    "Was the Lounge well ventilated at lunchtimes this week?",
    "It is Thursday 5 November at 14:00. Is it a good time to open the windows in the Lounge?",
    "Are there any problems with the sensors themselves this week?",
    "Compare the bedrooms overnight this week.",
]

FAULTS = {
    "Outdoor API error": ({"outdoor": "error"}, "Open-Meteo fails every attempt"),
    "Sensor API down": ({"sensor_api": "down"}, "the sensor API refuses connections"),
    "Analyst fails": ({"analyst": "error"}, "the analyst node fails every attempt"),
    "Analyst bad output": (
        {"analyst": "bad_output"},
        "a finding gets a figure that is in no evidence",
    ),
    "Agent tool fails": ({"agent_tool": "error"}, "the agent's device status tool fails"),
    "Guidance fails": ({"researcher": "error"}, "the guidance researcher fails every attempt"),
    "Crash mid-run": ({"writer": "crash"}, "the run dies after the workers; it is resumed"),
    "Outdoor API timeout": ({"outdoor": "timeout"}, "Open-Meteo hangs; slow: about a minute"),
}

ANALYSTS = {
    "Routed: rules for the full report, agent for questions": "hybrid",
    "Fixed analyst only (no API key needed)": "baseline",
}

STATUS_CLASS = {
    "ok": "rc-ok",
    "cached": "rc-warn",
    "fallback": "rc-warn",
    "retried": "rc-warn",
    "low_confidence": "rc-warn",
    "missing": "rc-bad",
}

st.set_page_config(page_title="RiskCrew", page_icon="🫁", layout="wide")
st.markdown(
    "<style>" + (Path(__file__).parent / "style.css").read_text() + "</style>",
    unsafe_allow_html=True,
)


def pill(text: str, cls: str) -> str:
    return f'<span class="rc-pill {cls}">{html.escape(text)}</span>'


@st.cache_data(ttl=10, show_spinner=False)
def simulator_ok(base_url: str) -> bool:
    root = base_url.rsplit("/v1", 1)[0]
    try:
        return httpx.get(root + "/", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def show(outcome: RunOutcome, key: str) -> None:
    chips = "".join(
        pill(f"{s.name}: {s.status.replace('_', ' ')}", STATUS_CLASS.get(s.status, "rc-neutral"))
        for s in sorted(
            outcome.sections, key=lambda s: ["indoor", "guidance", "outdoor"].index(s.name)
        )
    )
    st.markdown(f'<div class="rc-chips">{chips}</div>', unsafe_allow_html=True)
    cost = f" · ${outcome.cost_usd:.4f}" if outcome.cost_usd else ""
    st.markdown(
        f'<p class="rc-meta">{outcome.seconds:g} s{cost} · thread {outcome.thread_id}</p>',
        unsafe_allow_html=True,
    )
    if outcome.crashed_and_resumed:
        st.markdown(
            '<div class="rc-resumed">The run crashed after its workers finished and was resumed '
            "from its checkpoint; the workers did not run again.</div>",
            unsafe_allow_html=True,
        )
    for flag in outcome.flags:
        cls = "rc-flag rc-missing" if ": missing" in flag else "rc-flag"
        st.markdown(f'<div class="{cls}">{html.escape(flag)}</div>', unsafe_allow_html=True)
    body = outcome.report.split("\n", 1)[1] if outcome.report.startswith("# ") else outcome.report
    with st.container(key=f"report-{key}"):
        st.markdown(body)
    with st.expander("Run log"):
        log = "\n".join(outcome.events) or "No failures: every worker succeeded first time."
        st.markdown(f'<pre class="rc-log">{html.escape(log)}</pre>', unsafe_allow_html=True)


sources = load_sources()
st.markdown(
    '<p class="rc-eyebrow">AI engineering portfolio · Project 02</p>', unsafe_allow_html=True
)
st.markdown('<h1 class="rc-title">RiskCrew</h1>', unsafe_allow_html=True)
st.markdown(
    '<p class="rc-sub">A weekly indoor air quality report for a care home, from a LangGraph '
    "pipeline that keeps working when part of it fails. Run the same request twice: once "
    "normally, once with a fault switched on, and compare.</p>",
    unsafe_allow_html=True,
)

sim = simulator_ok(sources.kaiterra.base_url)
key = bool(os.environ.get("ANTHROPIC_API_KEY"))
st.markdown(
    '<div class="rc-ready">'
    + pill(
        "sensor simulator " + ("running" if sim else "not reachable"), "rc-ok" if sim else "rc-bad"
    )
    + pill("Anthropic key " + ("set" if key else "not set"), "rc-ok" if key else "rc-warn")
    + pill("week of Mon 2 to Sun 8 Nov 2026", "rc-neutral")
    + "</div>",
    unsafe_allow_html=True,
)
if not sim:
    st.info(
        f"Start the virtual sensor with the care home week ({sources.kaiterra.base_url}). "
        "The README's Sensor data section has the command."
    )

c1, c2, c3 = st.columns([2.2, 1.3, 1.2])
request = c1.selectbox("Request", REQUESTS, index=0)
analyst_label = c2.selectbox("Analyst", list(ANALYSTS), index=0 if key else 1)
fault_label = c3.selectbox("Fault for the second run", list(FAULTS))
faults, fault_text = FAULTS[fault_label]
analyst = ANALYSTS[analyst_label]

blocked = not sim or (analyst == "hybrid" and not key)
if st.button("Run both", type="primary", disabled=blocked):
    with st.spinner("Normal run…"):
        normal = asyncio.run(run_pipeline(request, analyst))
    with st.spinner(f"Run with the fault: {fault_text}…"):
        faulty = asyncio.run(run_pipeline(request, analyst, Faults(**faults)))
    st.session_state["runs"] = (normal, faulty, fault_label, fault_text)

if "runs" in st.session_state:
    normal, faulty, label, text = st.session_state["runs"]
    left, right = st.columns(2, gap="large")
    with left:
        st.markdown('<p class="rc-col-head">Normal run</p>', unsafe_allow_html=True)
        st.markdown('<p class="rc-col-title">No fault</p>', unsafe_allow_html=True)
        show(normal, "normal")
    with right:
        st.markdown('<p class="rc-col-head">Fault run</p>', unsafe_allow_html=True)
        st.markdown(
            f'<p class="rc-col-title">{html.escape(label)}: {html.escape(text)}</p>',
            unsafe_allow_html=True,
        )
        show(faulty, "fault")

st.markdown(
    '<p class="rc-foot">Indoor data: a virtual Kaiterra Sensedge Mini per room (synthetic). '
    "Outdoor air quality: Copernicus Atmosphere Monitoring Service (CAMS) via Open-Meteo; "
    "weather: Open-Meteo; CC BY 4.0. Guidance: GuideSearch over HSE, UKHSA and CQC pages "
    "(needs GuideSearch running on port 8000).</p>",
    unsafe_allow_html=True,
)
