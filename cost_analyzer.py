"""
Cost analysis for Gemini API usage.

Tracks token usage and calculates the total cost of a report generation.
"""

import tiktoken

# Pricing for Gemini 2.0 Flash (as of Oct 2025)
# Source: https://ai.google.dev/gemini-api/docs/pricing
MODEL_PRICING = {
    "gemini-2.0-flash": {
        "input_cost_per_million_tokens": 0.10,  # $0.10
        "output_cost_per_million_tokens": 0.40, # $0.40
    }
}

# The model name used in the script is 'models/gemini-2.0-flash-exp'
# We map it to the known pricing key.
MODEL_NAME_IN_SCRIPT = "models/gemini-2.0-flash-exp"
MAPPED_MODEL_NAME = "gemini-2.0-flash"


class CostAnalyzer:
    """Tracks token usage and calculates costs for Gemini API calls."""

    def __init__(self, model_name=MODEL_NAME_IN_SCRIPT):
        self.model_name = model_name
        self.mapped_model = MAPPED_MODEL_NAME
        self.pricing = MODEL_PRICING.get(self.mapped_model)

        if not self.pricing:
            raise ValueError(f"Pricing for model '{self.mapped_model}' not found.")

        self.total_input_tokens = 0
        self.total_output_tokens = 0
        self.total_cost = 0
        self.api_calls = 0

        self._tokenizer = self._get_tokenizer()

    def _get_tokenizer(self):
        """Initializes and returns the tiktoken tokenizer."""
        try:
            # Using 'cl100k_base' which is standard for many models
            return tiktoken.get_encoding("cl100k_base")
        except Exception as e:
            print(f"Warning: Could not get tiktoken tokenizer: {e}")
            return None

    def _count_tokens(self, text):
        """Counts tokens in a string using tiktoken if available."""
        if self._tokenizer:
            return len(self._tokenizer.encode(text))
        # Fallback: approximate tokens as 4 chars per token
        return len(text) / 4

    def track_cost(self, input_text, output_text):
        """
        Tracks the token usage and cost for a single API call.

        Args:
            input_text (str): The text sent to the API (prompt).
            output_text (str): The text received from the API (response).
        """
        input_tokens = self._count_tokens(input_text)
        output_tokens = self._count_tokens(output_text)

        input_cost = (input_tokens / 1_000_000) * self.pricing["input_cost_per_million_tokens"]
        output_cost = (output_tokens / 1_000_000) * self.pricing["output_cost_per_million_tokens"]
        call_cost = input_cost + output_cost

        self.total_input_tokens += input_tokens
        self.total_output_tokens += output_tokens
        self.total_cost += call_cost
        self.api_calls += 1

    def get_summary(self):
        """Returns a formatted string summarizing the total cost."""
        summary = (
            f"\n--- API Cost Analysis ---\n"
            f"Model: {self.model_name}\n"
            f"Total API Calls: {self.api_calls}\n"
            f"Total Input Tokens: {self.total_input_tokens:,}\n"
            f"Total Output Tokens: {self.total_output_tokens:,}\n"
            f"Total Cost: ${self.total_cost:.6f}\n"
            f"-------------------------"
        )
        return summary