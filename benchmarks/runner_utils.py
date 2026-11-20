"""
SpiceAgent Automated Benchmark Runner Utilities
==============================================
Provides headless, autonomous execution of SpiceAgent optimization loops
for reproducible experimental validation and paper data generation.
"""

import os
import sys
import time
import json
import numpy as np
import matplotlib.pyplot as plt
from typing import Dict, Any, List

# Ensure package in src and SpiceAgent site-packages can be imported
repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
src_path = os.path.join(repo_root, "src")
if src_path not in sys.path:
    sys.path.insert(0, src_path)
spice_env_pkgs = r"C:\Users\david\anaconda3\envs\SpiceAgent\Lib\site-packages"
if os.path.exists(spice_env_pkgs) and spice_env_pkgs not in sys.path:
    sys.path.insert(0, spice_env_pkgs)

from PyLTSpice import SimRunner, SpiceEditor, RawRead

class BenchmarkTracker:
    def __init__(self, experiment_name: str, results_dir: str):
        self.experiment_name = experiment_name
        self.results_dir = os.path.abspath(results_dir)
        os.makedirs(self.results_dir, exist_ok=True)
        self.trajectory: List[Dict[str, Any]] = []
        self.start_time = time.time()
        self.total_simulations = 0
        self.total_llm_calls = 0
        self.total_input_tokens = 0
        self.total_cached_input_tokens = 0
        self.total_uncached_input_tokens = 0
        self.total_output_tokens = 0
        self.total_reasoning_tokens = 0

    def log_llm_usage(self, ai_msg: Any):
        usage = getattr(ai_msg, "usage_metadata", None) or {}
        resp_usage = getattr(ai_msg, "response_metadata", {}).get("token_usage", {}) or {}
        in_tok = usage.get("input_tokens") or resp_usage.get("prompt_tokens") or 0
        out_tok = usage.get("output_tokens") or resp_usage.get("completion_tokens") or 0
        in_details = usage.get("input_token_details") or {}
        p_details = resp_usage.get("prompt_tokens_details") or {}
        cached_tok = in_details.get("cache_read") or p_details.get("cached_tokens") or 0
        out_details = usage.get("output_token_details") or {}
        c_details = resp_usage.get("completion_tokens_details") or {}
        reas_tok = out_details.get("reasoning") or c_details.get("reasoning_tokens") or 0
        uncached_tok = max(0, in_tok - cached_tok)
        self.total_input_tokens += in_tok
        self.total_cached_input_tokens += cached_tok
        self.total_uncached_input_tokens += uncached_tok
        self.total_output_tokens += out_tok
        self.total_reasoning_tokens += reas_tok

    def log_step(self, iteration: int, parameters: Dict[str, Any], metrics: Dict[str, Any], notes: str = ""):
        entry = {
            "iteration": iteration,
            "timestamp": time.time() - self.start_time,
            "parameters": dict(parameters),
            "metrics": dict(metrics),
            "notes": notes
        }
        self.trajectory.append(entry)
        print(f"[{self.experiment_name}] Iteration {iteration}: Params={parameters} -> Metrics={metrics} {notes}")

    def save_summary(self) -> str:
        summary_path = os.path.join(self.results_dir, f"{self.experiment_name}_trajectory.json")
        with open(summary_path, "w", encoding="utf-8") as f:
            json.dump({
                "experiment_name": self.experiment_name,
                "total_time_seconds": time.time() - self.start_time,
                "total_simulations": self.total_simulations,
                "total_llm_calls": self.total_llm_calls,
                "token_usage": {
                    "total_input_tokens": self.total_input_tokens,
                    "cached_input_tokens": self.total_cached_input_tokens,
                    "uncached_input_tokens": self.total_uncached_input_tokens,
                    "output_tokens": self.total_output_tokens,
                    "reasoning_tokens": self.total_reasoning_tokens
                },
                "trajectory": self.trajectory
            }, f, indent=2)
        
        md_path = os.path.join(self.results_dir, f"{self.experiment_name}_table.md")
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(f"# Optimization Trajectory: {self.experiment_name}\n\n")
            f.write(f"- Total Wall-Clock Time: {time.time() - self.start_time:.1f} s\n")
            f.write(f"- Total SPICE Simulations: {self.total_simulations}\n")
            f.write(f"- Total LLM Iterations: {self.total_llm_calls}\n")
            f.write(f"- Token Usage: Input={self.total_input_tokens} (Cached={self.total_cached_input_tokens}, Uncached={self.total_uncached_input_tokens}), Output={self.total_output_tokens} (Reasoning={self.total_reasoning_tokens})\n\n")
            
            if self.trajectory:
                first_params = list(self.trajectory[0]["parameters"].keys())
                first_metrics = list(self.trajectory[0]["metrics"].keys())
                headers = ["Iteration"] + first_params + first_metrics + ["Notes"]
                f.write("| " + " | ".join(headers) + " |\n")
                f.write("| " + " | ".join(["---"] * len(headers)) + " |\n")
                for entry in self.trajectory:
                    row = [str(entry["iteration"])]
                    for p in first_params:
                        row.append(str(entry["parameters"].get(p, "-")))
                    for m in first_metrics:
                        val = entry["metrics"].get(m, "-")
                        if isinstance(val, float):
                            row.append(f"{val:.4f}")
                        else:
                            row.append(str(val))
                    row.append(entry["notes"])
                    f.write("| " + " | ".join(row) + " |\n")
        
        print(f"[{self.experiment_name}] Summary saved to {summary_path} and {md_path}")
        return md_path
