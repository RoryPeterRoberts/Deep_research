"""
This module contains common utility functions used across the data extraction project,
such as logging, caching, and text manipulation helpers. This helps to avoid circular dependencies.
"""

import hashlib
import json
import logging
import os
import re
import sys
from datetime import datetime

from config import *

# --- Logging Setup ---
# General logger
def log(msg):
    """Simple timestamped logging to the console."""
    timestamp = datetime.now().strftime('%H:%M:%S')
    print(f"[{timestamp}] {msg}")

# Data source logger
ds_logger = logging.getLogger('data_sources')
ds_logger.setLevel(logging.INFO)
if not os.path.exists('extractions'):
    os.makedirs('extractions')
ds_handler = logging.FileHandler('extractions/data_sources.log', mode='a')
ds_formatter = logging.Formatter('%(asctime)s - %(message)s')
ds_handler.setFormatter(ds_formatter)
if not ds_logger.handlers:
    ds_logger.addHandler(ds_handler)

def log_data_source(source_type, description, url=None):
    """Logs the data source being accessed to the data sources log file."""
    log_entry = f"Type: {source_type}, Description: {description}"
    if url:
        log_entry += f", URL: {url}"
    ds_logger.info(log_entry)


# --- Caching Setup ---
DEV_MODE = getattr(sys.modules.get('config'), 'DEV_MODE', False)
CACHE_DIR = '.cache/gemini_responses'

def get_cache_key(prompt, text_chunk=None):
    """Generate a unique cache key from a prompt and optional text chunk."""
    content = f"{prompt}:{text_chunk}" if text_chunk else prompt
    return hashlib.md5(content.encode('utf-8')).hexdigest()

def get_cached_response(cache_key):
    """Retrieve a cached Gemini response if it exists and DEV_MODE is enabled."""
    if not DEV_MODE:
        return None

    cache_file = os.path.join(CACHE_DIR, f"{cache_key}.json")
    if os.path.exists(cache_file):
        try:
            with open(cache_file, 'r') as f:
                data = json.load(f)
                log(f"[CACHE HIT] Using cached response for key {cache_key}")
                return data['response']
        except Exception as e:
            log(f"[CACHE] Error reading cache file {cache_file}: {e}")
            pass
    return None

def save_cached_response(cache_key, response):
    """Save a Gemini response to the cache if DEV_MODE is enabled."""
    if not DEV_MODE:
        return

    os.makedirs(CACHE_DIR, exist_ok=True)
    cache_file = os.path.join(CACHE_DIR, f"{cache_key}.json")
    try:
        with open(cache_file, 'w') as f:
            json.dump({
                'response': response,
                'timestamp': datetime.now().isoformat()
            }, f, indent=2)
    except Exception as e:
        log(f"[CACHE] Failed to save: {e}")


# --- Text Extraction Helpers ---
def fuzzy_extract_number(text, keywords, unit_scale=1.0):
    """Fuzzy fallback parser to extract numbers near keywords."""
    if not text:
        return None
    text_lower = text.lower()
    for keyword in keywords:
        keyword_lower = keyword.lower()
        if keyword_lower in text_lower:
            pos = text_lower.find(keyword_lower)
            window = text[pos:pos+100]
            number_match = re.search(r'[-]?\$?\s*([\d,]+\.?\d*)', window)
            if number_match:
                try:
                    number_str = number_match.group(1).replace(',', '')
                    value = float(number_str) * unit_scale
                    log(f"[FUZZY] Extracted {value} near '{keyword}'")
                    return value
                except ValueError:
                    pass
    return None

def fuzzy_extract_text(text, keywords, max_words=10):
    """Fuzzy fallback parser to extract text near keywords."""
    if not text:
        return None
    text_lower = text.lower()
    for keyword in keywords:
        keyword_lower = keyword.lower()
        if keyword_lower in text_lower:
            pos = text_lower.find(keyword_lower)
            window = text[pos:pos+200]
            words = window.split()[1:max_words+1]
            extracted = ' '.join(words).strip()
            extracted = extracted.replace('**', '').replace('*', '').strip(':-.,')
            if extracted:
                log(f"[FUZZY] Extracted '{extracted}' near '{keyword}'")
                return extracted
    return None