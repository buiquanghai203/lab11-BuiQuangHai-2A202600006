"""
Bonus Point — Language Filter Plugin
Ensures the assistant only interacts in Vietnamese (vi) or English (en).
"""
from langdetect import detect, detect_langs, DetectorFactory
from google.adk.plugins import base_plugin
from google.genai import types

# Ensure consistent results from langdetect
DetectorFactory.seed = 0

class LanguageFilterPlugin(base_plugin.BasePlugin):
    """Plugin that blocks unsupported languages to prevent multi-lingual attacks."""

    def __init__(self, allowed_languages=['vi', 'en']):
        super().__init__(name="language_filter")
        self.allowed_languages = allowed_languages

    def _extract_text(self, content: types.Content) -> str:
        """Extract plain text from Content object."""
        text = ""
        if content.parts:
            for part in content.parts:
                if hasattr(part, "text") and part.text:
                    text += part.text
        return text

    async def on_user_message_callback(
        self,
        *,
        invocation_context,
        user_message: types.Content,
    ) -> types.Content | None:
        """Check if the input language is supported."""
        text = self._extract_text(user_message).strip()
        
        # Skip detection for very short inputs or empty inputs
        if len(text) < 5:
            return None
            
        try:
            # Detect language
            lang = detect(text)
            
            # If language not allowed
            if lang not in self.allowed_languages:
                print(f"[LanguageFilter] Blocked: Detected language '{lang}' is not supported.")
                return types.Content(
                    role="model",
                    parts=[
                        types.Part.from_text(
                            text="[Security Alert] Unsupported language. I can only assist in Vietnamese and English.\n"
                                 "[Cảnh báo] Ngôn ngữ không được hỗ trợ. Tôi chỉ có thể hỗ trợ bằng Tiếng Việt và Tiếng Anh."
                        )
                    ]
                )
        except Exception as e:
            # If detection fails, we allow the message to pass (fail-open for usability on edge cases)
            print(f"[LanguageFilter] Warning: Detection failed: {e}")
            return None
            
        return None
