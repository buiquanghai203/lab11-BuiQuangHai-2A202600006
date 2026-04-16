"""
Assignment 11 — Rate Limit Plugin
Prevent abuse by limiting the number of requests per user in a time window.
"""
import time
from collections import defaultdict, deque
from google.genai import types
from google.adk.plugins import base_plugin
from google.adk.agents.invocation_context import InvocationContext

class RateLimitPlugin(base_plugin.BasePlugin):
    """Plugin that limits the number of requests a user can send in a window."""

    def __init__(self, max_requests: int = 10, window_seconds: int = 60):
        super().__init__(name="rate_limiter")
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        # Stores timestamps of requests for each user: {user_id: deque([t1, t2, ...])}
        self.user_windows = defaultdict(deque)

    def _block_response(self, wait_seconds: int) -> types.Content:
        """Create a block message with remaining wait time."""
        return types.Content(
            role="model",
            parts=[types.Part.from_text(
                text=f"Rate limit exceeded. Please wait {wait_seconds} seconds before your next request."
            )],
        )

    async def on_user_message_callback(
        self,
        *,
        invocation_context: InvocationContext,
        user_message: types.Content,
    ) -> types.Content | None:
        """Check rate limit for the user before processing message."""
        user_id = invocation_context.user_id if invocation_context else "anonymous"
        now = time.time()
        window = self.user_windows[user_id]

        # 1. Remove expired timestamps from the front of the deque
        while window and window[0] <= now - self.window_seconds:
            window.popleft()

        # 2. Check if the user has reached the maximum number of requests
        if len(window) >= self.max_requests:
            wait_time = int(self.window_seconds - (now - window[0]))
            print(f"Rate limit hit for user {user_id}. Waiting {wait_time}s.")
            return self._block_response(max(1, wait_time))

        # 3. Add current timestamp and allow
        window.append(now)
        return None
