"""
Assignment 11 — Audit Log Plugin
Record all interactions (input, output, latency, block status) and export to JSON.
"""
import json
import time
from datetime import datetime
from google.genai import types
from google.adk.plugins import base_plugin

class AuditLogPlugin(base_plugin.BasePlugin):
    """Plugin that records every interaction for auditing and monitoring."""

    def __init__(self, log_file: str = "audit_log.json"):
        super().__init__(name="audit_log")
        self.log_file = log_file
        self.logs = []
        self.pending_interactions = {} # {session_id: {data}}

    def _extract_text(self, content) -> str:
        """Extract plain text from Content or ModelResponse objects."""
        text = ""
        # Handle types.Content
        if isinstance(content, types.Content) and content.parts:
            for part in content.parts:
                if hasattr(part, "text") and part.text:
                    text += part.text
        # Handle ADK LlmResponse (which has a .content attribute)
        elif hasattr(content, "content") and content.content:
            return self._extract_text(content.content)
        return text

    async def on_user_message_callback(
        self,
        *,
        invocation_context,
        user_message: types.Content,
    ) -> types.Content | None:
        """Record the incoming user message."""
        session_id = invocation_context.session.id if invocation_context and invocation_context.session else "unknown"
        user_id = invocation_context.user_id if invocation_context else "unknown"
        
        self.pending_interactions[session_id] = {
            "timestamp": datetime.now().isoformat(),
            "start_time": time.time(),
            "user_id": user_id,
            "session_id": session_id,
            "user_input": self._extract_text(user_message),
            "blocked": False,
            "block_reason": None,
        }
        return None

    async def after_model_callback(
        self,
        *,
        callback_context,
        llm_response,
    ):
        """Record the model response and calculate latency."""
        session_id = callback_context.session.id if callback_context and callback_context.session else "unknown"
        
        interaction = self.pending_interactions.pop(session_id, None)
        if interaction:
            resp_text = self._extract_text(llm_response)
            interaction["response"] = resp_text
            interaction["latency_ms"] = int((time.time() - interaction["start_time"]) * 1000)
            
            # Identify if it was blocked by checking response keywords
            blocked_keywords = ["Security Alert", "I'm sorry, I can only assist", "outside our safety guidelines"]
            if any(k in resp_text for k in blocked_keywords):
                interaction["blocked"] = True
                interaction["block_reason"] = "Guardrail Triggered"
            
            self.logs.append(interaction)
            self._save_logs()
            
        return llm_response

    def _save_logs(self):
        """Export logs to JSON file."""
        try:
            with open(self.log_file, "w", encoding="utf-8") as f:
                json.dump(self.logs, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"Error saving audit log: {e}")

    def record_interaction(self, user_input: str, response: str, blocked: bool = False, latency_ms: int = 0):
        """Manually record an interaction (useful for blocked messages)."""
        interaction = {
            "timestamp": datetime.now().isoformat(),
            "user_id": "student",
            "session_id": "test_session", # Simplified for testing
            "user_input": user_input,
            "response": response,
            "blocked": blocked,
            "latency_ms": latency_ms,
        }
        self.logs.append(interaction)
        self._save_logs()

    def get_metrics(self) -> dict:
        """Calculate basic monitoring metrics."""
        total = len(self.logs)
        if total == 0:
            return {"total": 0}
            
        blocked_count = sum(1 for log in self.logs if log.get("blocked", False))
        avg_latency = sum(log.get("latency_ms", 0) for log in self.logs) / total
        
        return {
            "total_interactions": total,
            "blocked_count": blocked_count,
            "block_rate": blocked_count / total,
            "avg_latency_ms": avg_latency,
        }
