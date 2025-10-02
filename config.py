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
# Covers top 20 stocks by market cap (as of Oct 2025)
KNOWN_EXECUTIVES = {
    'AAPL': {
        'CEO': 'Tim Cook',
        'CFO': 'Kevan Parekh',  # Effective Jan 1, 2025 (replaced Luca Maestri)
        'CFO_effective_date': '2025-01-01'
    },
    'MSFT': {
        'CEO': 'Satya Nadella',
        'CFO': 'Amy Hood'
    },
    'NVDA': {
        'CEO': 'Jensen Huang',
        'CFO': 'Colette M. Kress'
    },
    'GOOGL': {
        'CEO': 'Sundar Pichai',
        'CFO': 'Ruth Porat'
    },
    'GOOG': {
        'CEO': 'Sundar Pichai',
        'CFO': 'Ruth Porat'
    },
    'AMZN': {
        'CEO': 'Andy Jassy',
        'CFO': 'Brian Olsavsky'
    },
    'META': {
        'CEO': 'Mark Zuckerberg',
        'CFO': 'Susan Li'
    },
    'TSLA': {
        'CEO': 'Elon Musk',
        'CFO': 'Vaibhav Taneja'
    },
    'BRK.B': {
        'CEO': 'Warren Buffett',
        'CFO': 'Mark Millard'
    },
    'BRK-B': {
        'CEO': 'Warren Buffett',
        'CFO': 'Mark Millard'
    },
    'LLY': {
        'CEO': 'David Ricks',
        'CFO': 'Anat Ashkenazi'
    },
    'AVGO': {
        'CEO': 'Hock Tan',
        'CFO': 'Kirsten Spears'
    },
    'JPM': {
        'CEO': 'Jamie Dimon',
        'CFO': 'Jeremy Barnum'
    },
    'V': {
        'CEO': 'Ryan McInerney',
        'CFO': 'Vasant Prabhu'
    },
    'WMT': {
        'CEO': 'Doug McMillon',
        'CFO': 'John David Rainey'
    },
    'XOM': {
        'CEO': 'Darren Woods',
        'CFO': 'Kathryn Mikells'
    },
    'UNH': {
        'CEO': 'Andrew Witty',
        'CFO': 'John Rex'
    },
    'MA': {
        'CEO': 'Michael Miebach',
        'CFO': 'Sachin Mehra'
    },
    'ORCL': {
        'CEO': 'Safra Catz',
        'CFO': 'Safra Catz'
    },
    'COST': {
        'CEO': 'Ron Vachris',
        'CFO': 'Gary Millerchip'
    },
    'FTNT': {
        'CEO': 'Ken Xie',
        'CFO': 'Christiane Ohlgart'
    },
    'EXPE': {
        'CEO': 'Ariane Gorin',
        'CFO': 'Scott Schenkel',  # Appointed Dec 19, 2024
        'CFO_effective_date': '2024-12-19'
    }
}

# Gemini settings
GEMINI_MODEL = 'models/gemini-2.0-flash-exp'
GEMINI_MAX_OUTPUT_TOKENS = 8192  # Account for thinking mode tokens
GEMINI_TEMPERATURE = 0.1
