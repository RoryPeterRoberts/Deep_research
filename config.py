"""
Configuration for stock data extraction
"""

import os
from pathlib import Path

# Load environment variables from .env file in same directory
try:
    from dotenv import load_dotenv
    env_path = Path(__file__).parent / '.env'
    load_dotenv(env_path)
except ImportError:
    print("Warning: python-dotenv not installed. Using environment variables only.")

# API Keys
ALPHAVANTAGE_API_KEY = os.getenv('ALPHAVANTAGE_API_KEY', 'J8W61ZENBORQPY3V')
GEMINI_API_KEY = os.getenv('GEMINI_API_KEY')

# SEC EDGAR
SEC_USER_AGENT = 'Deep Research Stock Analysis Tool contact@example.com'

# Thresholds
XBRL_STALENESS_THRESHOLD_MONTHS = 6  # Trigger 10-Q fallback if data older than this
GM_MIN_PLAUSIBLE = 5.0   # Minimum plausible gross margin %
GM_MAX_PLAUSIBLE = 90.0  # Maximum plausible gross margin %

# Tech sector-specific thresholds (for mega-cap tech)
TECH_GM_MIN = 60.0   # Tech companies typically 60-85%
TECH_GM_MAX = 85.0

# Known executive officers for validation (prevents extraction errors)
KNOWN_EXECUTIVES = {
    'AAPL': {
        'CEO': 'Tim Cook',
        'CFO': 'Luca Maestri'
    },
    'MSFT': {
        'CEO': 'Satya Nadella',
        'CFO': 'Amy Hood'
    },
    'NVDA': {
        'CEO': 'Jensen Huang',
        'CFO': 'Colette M. Kress'
    },
    'TSLA': {
        'CEO': 'Elon Musk',
        'CFO': 'Vaibhav Taneja'
    }
}

# Gemini settings
GEMINI_MODEL = 'models/gemini-2.0-flash-exp'
GEMINI_MAX_OUTPUT_TOKENS = 8192  # Account for thinking mode tokens
GEMINI_TEMPERATURE = 0.1
