"""
Demo: PowerAgent V4 (Unattended Live-Mode Recording Demo)
=========================================================
Purpose
-------
A ZERO-INPUT demonstration script for screen recording (OBS). It runs the
SpiceAgent Engineer loop on the non-linear Buck converter in LIVE MODE, so the
LTspice window opens on screen and refreshes after every simulation while the
agent's reasoning is printed to the terminal.

Unlike `demo_v3.py`, this script:
  * asks the user NOTHING (no circuit prompt, no Safe/Live choice, no per-step
    "ask_human" typing). It is fully unattended, ideal for a clean recording.
  * uses a fixed, pre-written optimization specification for the Buck converter.
  * injects a strict Engineer system prompt that hands the model the exact
    `RawRead` evaluation snippet, which prevents the "RawRead not available"
    stall seen in the free-form demo.
  * converges and then stops on its own (no infinite ask_human loop).

How to run (VScode terminal)
----------------------------
    cd "C:\\Users\\david\\Desktop\\PhD\\progetti\\SpiceAgent"
    C:\\Users\\david\\anaconda3\\envs\\SpiceAgent\\python.exe demo_v4.py

Optional model override (defaults to gpt-4o, which is robust for live demos):
    ... demo_v4.py --model gpt-6-luna

Recording tips
--------------
  * Close any open LTspice window BEFORE starting, so the first open is clean.
  * Place the LTspice window and the terminal side by side; the script opens
    LTspice for you at the start and reloads it after every simulation.
"""

import os
import sys
import time
import json
import shutil
import argparse

# --- Auto-load API keys from the Windows registry (same behaviour as benchmarks) ---
if sys.platform == "win32":
    import winreg
    for _k in ["GOOGLE_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY"]:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as _reg:
                _val, _ = winreg.QueryValueEx(_reg, _k)
                if _val:
                    os.environ[_k] = _val
        except Exception:
            pass

# --- Make the SpiceAgent package importable without installation ---
_script_dir = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_script_dir, "src"))

from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage
from PyLTSpice import SpiceEditor

from spiceagent import PowerAgentV3


# ----------------------------------------------------------------------------
# Fixed configuration for the recording
# ----------------------------------------------------------------------------
CIRCUIT_PATH = os.path.join(
    _script_dir, "Circuits", "Buck_converter", "Buck_converter_real.asc"
)

# Parameters the Engineer is allowed to tune (names as they appear in the .asc).
TUNABLE_PARAMETERS = ["Ton", "C_nom"]

OUTPUT_NODE = "out"  # LTspice node name -> trace is V(out)

OPTIMIZATION_GOALS = (
    "Regulate the Buck converter output to V_mean = 5.00 V (tolerance +/- 0.05 V) "
    "with peak-to-peak output ripple V_ripple_pp < 0.05 V. Tune Ton (switch on-time, "
    "inside the PULSE source Vsw) and C_nom (output capacitance)."
)

# Exact evaluation recipe handed to the model so it never guesses the API.
METRIC_HINT = (
    "The output trace is V(out). In evaluate_results, DO NOT import anything. "
    "RawRead, np and raw_path are already in scope. Use EXACTLY this pattern:\n"
    "    LTR = RawRead(raw_path)\n"
    "    t = LTR.get_trace('time').get_wave()\n"
    "    v = LTR.get_trace('V(out)').get_wave()\n"
    "    import numpy as np\n"
    "    k = int(0.7 * len(v))            # steady-state window = last 30%\n"
    "    vss = np.real(v[k:])\n"
    "    metrics['V_mean'] = float(np.mean(vss))\n"
    "    metrics['V_ripple_pp'] = float(np.max(vss) - np.min(vss))\n"
    "Then populate the 'metrics' dict with 'V_mean' and 'V_ripple_pp'."
)

ENGINEER_SYS_PROMPT = (
    "You are the SpiceAgent Engineer Agent running an UNATTENDED optimization.\n"
    "There is NO human available to answer questions: you MUST NOT call 'ask_human'.\n"
    "Work this closed loop until the target is met:\n"
    "  1. update_circuit({'Ton': '<value>u', 'C_nom': '<value>u'}) to change parameters.\n"
    "  2. simulate_circuit() to run LTspice (this also refreshes the on-screen GUI).\n"
    "  3. evaluate_results(python_script) to read V(out) and compute V_mean, V_ripple_pp.\n"
    "Evaluation rules (CRITICAL):\n"
    "  - Never 'import ltspice'. RawRead, np and raw_path are ALREADY in scope.\n"
    "  - Follow the Metrics Hint snippet EXACTLY.\n"
    "Physical heuristics for a Buck converter:\n"
    "  - V_mean scales with duty cycle D = Ton / 10us. If V_mean is too high, reduce Ton; "
    "if too low, increase Ton (proportionally: Ton_new = Ton * V_target / V_mean).\n"
    "  - If ripple is too high, increase C_nom.\n"
    "Start from Ton=5.0u, C_nom=30u. Stop as soon as "
    "|V_mean - 5.0| <= 0.05 AND V_ripple_pp < 0.05. When converged, write a short final "
    "summary sentence WITHOUT any tool call, then end.\n"
    "Keep each step to a single tool call. Do not chat; act."
)

MAX_STEPS = 24  # hard safety cap on agent turns


def get_llm(model_name: str):
    """Build the chat model, handling reasoning models (gpt-6-luna) correctly."""
    if any(model_name.startswith(p) for p in ["gpt-6", "gpt-5", "o1", "o3"]):
        # Reasoning models: must use the responses endpoint and no custom temperature.
        print(f"Using OpenAI reasoning model: {model_name} (/v1/responses)")
        return ChatOpenAI(model=model_name, use_responses_api=True)
    print(f"Using OpenAI model: {model_name}")
    return ChatOpenAI(model=model_name, temperature=0.1)


def main():
    parser = argparse.ArgumentParser(description="Unattended Live-Mode Buck demo")
    parser.add_argument("--model", type=str, default="gpt-4o",
                        help="OpenAI model (e.g. gpt-4o or gpt-6-luna)")
    args = parser.parse_args()

    if "OPENAI_API_KEY" not in os.environ:
        print("ERROR: OPENAI_API_KEY is not set. Set it in your environment and retry.")
        return

    if not os.path.exists(CIRCUIT_PATH):
        print(f"ERROR: circuit not found: {CIRCUIT_PATH}")
        return

    print("=" * 70)
    print(" SpiceAgent V4  -  Unattended LIVE-MODE demo (Buck converter)")
    print("=" * 70)
    print(f" Circuit : {CIRCUIT_PATH}")
    print(f" Model   : {args.model}")
    print(" Mode    : LIVE (LTspice window will open and refresh on screen)")
    print("=" * 70)

    agent = PowerAgentV3(output_dir=os.path.join(_script_dir, "demo_run_v4_output"))

    # --- Live-mode file targets (the .asc is edited and reloaded in place) ---
    work_dir = os.path.dirname(CIRCUIT_PATH)
    target_net = CIRCUIT_PATH.replace(".asc", ".net")
    target_raw = CIRCUIT_PATH.replace(".asc", ".raw")

    # Build the initial netlist from the schematic.
    SpiceEditor(CIRCUIT_PATH).write_netlist(target_net)

    specs = {
        "circuit_path": CIRCUIT_PATH,
        "target_netlist": target_net,
        "target_raw": target_raw,
        "tunable_parameters": TUNABLE_PARAMETERS,
        "optimization_goals": OPTIMIZATION_GOALS,
        "metric_extraction_hint": METRIC_HINT,
        "output_node": OUTPUT_NODE,
        "live_asc_path": CIRCUIT_PATH,  # <-- enables the live GUI reload
    }

    # Open LTspice on screen BEFORE optimization so the viewer sees the start state.
    print("\n>> Opening LTspice for live view ...")
    try:
        os.startfile(CIRCUIT_PATH)
        time.sleep(4.0)
    except Exception as e:
        print(f"   (Could not auto-open LTspice: {e})")

    # --- Build the Engineer tools bound to this instance (reused from V3) ---
    tools = agent._create_engineer_tools(
        work_dir=work_dir,
        netlist_name=os.path.basename(target_net),
        raw_name=os.path.basename(target_raw),
        asc_path=CIRCUIT_PATH,
    )
    tools_by_name = {t.name: t for t in tools}

    llm = get_llm(args.model).bind_tools(tools)

    context = (
        f"Specs: {OPTIMIZATION_GOALS}\n"
        f"Tunable Params: {TUNABLE_PARAMETERS}\n"
        f"Metrics Hint: {METRIC_HINT}\n"
        f"Output node: V({OUTPUT_NODE})\n"
    )
    messages = [
        SystemMessage(content=ENGINEER_SYS_PROMPT),
        SystemMessage(content=context),
        HumanMessage(content="Begin the unattended optimization now."),
    ]

    print("\n--- ENGINEER LOOP (unattended) ---\n")
    for step in range(1, MAX_STEPS + 1):
        ai = llm.invoke(messages)
        messages.append(ai)

        if ai.content:
            print(f"\n[Engineer | step {step}] {ai.content}\n")

        tool_calls = getattr(ai, "tool_calls", None) or []
        if not tool_calls:
            # No tool call => the agent produced a final answer. We are done.
            print("\n=== Optimization finished (agent produced a final summary). ===")
            break

        for tc in tool_calls:
            name = tc["name"]
            arg = tc.get("args", {})
            print(f"  -> tool: {name}({json.dumps(arg)})")
            fn = tools_by_name.get(name)
            if fn is None:
                result = f"Unknown tool: {name}"
            else:
                try:
                    result = fn.invoke(arg)
                except Exception as e:
                    result = f"Tool error: {e}"
            print(f"     result: {str(result)[:400]}")
            # Feed the tool result back to the model.
            from langchain_core.messages import ToolMessage
            messages.append(ToolMessage(content=str(result), tool_call_id=tc["id"]))
    else:
        print(f"\n=== Reached MAX_STEPS ({MAX_STEPS}); stopping. ===")

    print("\nDemo complete. You can stop the OBS recording now.")


if __name__ == "__main__":
    main()
