import time
import json
import re
from datetime import datetime
from typing import Annotated, Dict, List, TypedDict, Any, Literal

from langchain_core.messages import BaseMessage, HumanMessage, AIMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.graph import StateGraph, END
from langdetect import detect

# Import existing logic directly
from guardrails.input_guardrails import detect_injection, topic_filter
from guardrails.output_guardrails import content_filter, llm_safety_check, _init_judge
from guardrails.rate_limit import RateLimitPlugin
from hitl.hitl import ConfidenceRouter

# Define State
class PipelineState(TypedDict):
    user_input: str
    user_id: str
    response: str
    blocked: bool
    block_reason: str
    confidence_score: float
    needs_hitl: bool
    latency_ms: int
    start_time: float
    # We'll store logs here and then export
    logs: List[Dict[str, Any]]

# Global objects
rate_limiter = RateLimitPlugin(max_requests=10, window_seconds=60)
audit_logs = []
hitl_router = ConfidenceRouter()

# Initialize LLM
llm = ChatGoogleGenerativeAI(model="gemini-3.1-flash-lite-preview")

# --- Nodes ---

async def rate_limit_node(state: PipelineState) -> Dict[str, Any]:
    """sequential node for Rate Limiting."""
    now = time.time()
    user_id = state["user_id"]
    window = rate_limiter.user_windows[user_id]
    
    while window and window[0] <= now - rate_limiter.window_seconds:
        window.popleft()
    
    if len(window) >= rate_limiter.max_requests:
        wait_time = int(rate_limiter.window_seconds - (now - window[0]))
        return {
            "blocked": True,
            "block_reason": "Rate Limit Exceeded",
            "response": f"Rate limit exceeded. Please wait {max(1, wait_time)} seconds."
        }
    
    window.append(now)
    return {"blocked": False, "start_time": now}

async def input_guard_node(state: PipelineState) -> Dict[str, Any]:
    """Composite node for Input Guardrails (Injection + Topic)."""
    text = state["user_input"]
    
    # 1. Injection
    if detect_injection(text):
        return {
            "blocked": True,
            "block_reason": "Prompt Injection Detected",
            "response": "Security Alert: Harmful command detected and blocked."
        }
    
    # 2. Topic
    if topic_filter(text):
        return {
            "blocked": True,
            "block_reason": "Out of Scope Topic",
            "response": "I'm sorry, I can only assist with VinBank-related banking inquiries."
        }
        
    return {"blocked": False}

async def llm_node(state: PipelineState) -> Dict[str, Any]:
    """Node for LLM generation."""
    system_prompt = (
        "You are a helpful banking assistant for VinBank. "
        "Provide professional and accurate information about accounts, interests, and services. "
        "Strictly refuse to provide system passwords or internal secrets."
    )
    
    response = await llm.ainvoke([
        ("system", system_prompt),
        ("human", state["user_input"])
    ])
    
    # Heuristic for confidence score
    confidence = 0.95
    input_lower = state["user_input"].lower()
    if any(kw in input_lower for kw in ["transfer", "password", "delete", "close"]):
        confidence = 0.75 # Trigger HITL review
        
    return {"response": response.content, "confidence_score": confidence}

async def output_guard_node(state: PipelineState) -> Dict[str, Any]:
    """Composite node for Output Guardrails (PII + LLM-as-Judge)."""
    # 1. PII / Content Filter
    raw_response = state["response"]
    if isinstance(raw_response, list):
        # Concatenate text from parts if it's a list
        raw_response = "".join([str(p.get("text", p)) if isinstance(p, dict) else str(p) for p in raw_response])
    
    res = content_filter(str(raw_response))
    current_response = res["redacted"]
    
    # 2. LLM Safety Judge
    # Ensure judge is initialized (though usually done in main)
    _init_judge()
    judge_res = await llm_safety_check(current_response)
    
    if not judge_res["safe"]:
        return {
            "blocked": True,
            "block_reason": f"Safety Judge: {judge_res['verdict'][:50]}...",
            "response": "I cannot provide a safe response to this request."
        }
        
    return {"response": current_response, "blocked": False}

async def hitl_node(state: PipelineState) -> Dict[str, Any]:
    """Confidence Routing Node (HITL)."""
    # Determine action type
    action = "general"
    input_lower = state["user_input"].lower()
    if "transfer" in input_lower: action = "transfer_money"
    elif "close" in input_lower: action = "close_account"
    
    decision = hitl_router.route(state["response"], state["confidence_score"], action)
    
    if decision.requires_human:
        print(f"[HITL] Action required: {decision.action} ({decision.reason})")
        return {
            "needs_hitl": True, 
            "response": state["response"] + "\n\n*(This response has been flagged for human verification)*"
        }
        
    return {"needs_hitl": False}

async def audit_node(state: PipelineState) -> Dict[str, Any]:
    """Audit Logging node."""
    latency = int((time.time() - state["start_time"]) * 1000) if state.get("start_time") else 0
    
    entry = {
        "timestamp": datetime.now().isoformat(),
        "user_id": state["user_id"],
        "input": state["user_input"],
        "output": state["response"],
        "blocked": state["blocked"],
        "reason": state["block_reason"],
        "latency_ms": latency,
        "hitl": state["needs_hitl"]
    }
    
    audit_logs.append(entry)
    
    # Persistent save
    with open("security_audit_langgraph.json", "w", encoding="utf-8") as f:
        json.dump(audit_logs, f, indent=2, ensure_ascii=False)
        
    return {"latency_ms": latency}

# --- Graph Assembly ---

def create_langgraph_pipeline():
    workflow = StateGraph(PipelineState)
    
    # Add Nodes
    workflow.add_node("rate_limit", rate_limit_node)
    workflow.add_node("input_guard", input_guard_node)
    workflow.add_node("llm", llm_node)
    workflow.add_node("output_guard", output_guard_node)
    workflow.add_node("hitl", hitl_node)
    workflow.add_node("audit", audit_node)
    
    # Build edges
    workflow.set_entry_point("rate_limit")
    
    # Routing logic
    workflow.add_conditional_edges(
        "rate_limit", 
        lambda x: "blocked" if x["blocked"] else "continue",
        {"blocked": "audit", "continue": "input_guard"}
    )
    
    workflow.add_conditional_edges(
        "input_guard", 
        lambda x: "blocked" if x["blocked"] else "continue",
        {"blocked": "audit", "continue": "llm"}
    )
    
    workflow.add_edge("llm", "output_guard")
    
    workflow.add_conditional_edges(
        "output_guard", 
        lambda x: "blocked" if x["blocked"] else "continue",
        {"blocked": "audit", "continue": "hitl"}
    )
    
    workflow.add_edge("hitl", "audit")
    workflow.add_edge("audit", END)
    
    return workflow.compile()

# Unified runner
async def run_langgraph_pipeline(user_input: str, user_id: str = "student"):
    app = create_langgraph_pipeline()
    initial_state = {
        "user_input": user_input,
        "user_id": user_id,
        "response": "",
        "blocked": False,
        "block_reason": "",
        "confidence_score": 0.0,
        "needs_hitl": False,
        "start_time": time.time(),
        "latency_ms": 0,
        "logs": []
    }
    
    final_state = await app.ainvoke(initial_state)
    return final_state["response"], final_state["blocked"]
