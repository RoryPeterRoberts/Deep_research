#!/usr/bin/env python3
"""
Clean stock data extraction with Phase 2 fixes
- Direct 10-Q fallback when XBRL stale
- Gross margin validation
- Enterprise value calculation (NOT nested in 10-Q block)
- Operating margin unit conversion
"""

import sys
import json
import requests
import re
import time
import hashlib
import os
from datetime import datetime
from bs4 import BeautifulSoup
from config import *
from cost_analyzer import CostAnalyzer

# Response caching for dev mode (set DEV_MODE=True in config.py to enable)
DEV_MODE = getattr(sys.modules['config'], 'DEV_MODE', False)
CACHE_DIR = '.cache/gemini_responses'

def log(msg):
    """Simple timestamped logging"""
    timestamp = datetime.now().strftime('%H:%M:%S')
    print(f"[{timestamp}] {msg}")

def get_cache_key(prompt, text_chunk=None):
    """Generate cache key from prompt and optional text chunk"""
    content = f"{prompt}:{text_chunk}" if text_chunk else prompt
    return hashlib.md5(content.encode('utf-8')).hexdigest()

def get_cached_response(cache_key):
    """Retrieve cached Gemini response if available"""
    if not DEV_MODE:
        return None

    cache_file = os.path.join(CACHE_DIR, f"{cache_key}.json")
    if os.path.exists(cache_file):
        try:
            with open(cache_file, 'r') as f:
                data = json.load(f)
                log(f"[CACHE HIT] Using cached response")
                return data['response']
        except:
            pass
    return None

def save_cached_response(cache_key, response):
    """Save Gemini response to cache"""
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

def fuzzy_extract_number(text, keywords, unit_scale=1.0):
    """
    Fuzzy fallback parser to extract numbers near keywords.

    Args:
        text: Text to search
        keywords: List of keywords to search for (case-insensitive)
        unit_scale: Multiplier for extracted number (e.g., 1e9 for billions)

    Returns:
        Extracted number or None
    """
    if not text:
        return None

    # Normalize text
    text_lower = text.lower()

    # Try each keyword
    for keyword in keywords:
        keyword_lower = keyword.lower()
        if keyword_lower in text_lower:
            # Find position of keyword
            pos = text_lower.index(keyword_lower)

            # Search in window after keyword (next 100 chars)
            window = text[pos:pos+100]

            # Extract first number found
            # Handles: "$1.5", "1.5", "$1,500", "1,500.50", "-$1.5"
            number_match = re.search(r'[-]?\$?\s*([\d,]+\.?\d*)', window)
            if number_match:
                try:
                    number_str = number_match.group(1).replace(',', '')
                    value = float(number_str) * unit_scale
                    log(f"[FUZZY] Extracted {value} near '{keyword}'")
                    return value
                except:
                    pass

    return None

def fuzzy_extract_text(text, keywords, max_words=10):
    """
    Fuzzy fallback parser to extract text near keywords.

    Args:
        text: Text to search
        keywords: List of keywords to search for (case-insensitive)
        max_words: Maximum words to extract after keyword

    Returns:
        Extracted text or None
    """
    if not text:
        return None

    text_lower = text.lower()

    for keyword in keywords:
        keyword_lower = keyword.lower()
        if keyword_lower in text_lower:
            pos = text_lower.index(keyword_lower)

            # Extract next N words after keyword
            window = text[pos:pos+200]

            # Skip the keyword itself and extract next words
            words = window.split()[1:max_words+1]
            extracted = ' '.join(words).strip()

            # Clean up common artifacts
            extracted = extracted.replace('**', '').replace('*', '').strip(':-.,')

            if extracted:
                log(f"[FUZZY] Extracted '{extracted}' near '{keyword}'")
                return extracted

    return None

# ============================================================================
# API HELPERS
# ============================================================================

def fetch_url(url, description, return_text=False):
    """Fetch URL with error handling"""
    try:
        log(f"Fetching: {description}")
        log(f"URL: {url}")
        headers = {'User-Agent': SEC_USER_AGENT}
        resp = requests.get(url, headers=headers, timeout=30)
        resp.raise_for_status()
        return resp.text if return_text else resp.json()
    except Exception as e:
        log(f"Error fetching {description}: {e}")
        return None

def call_gemini(text_chunk, prompt, cost_analyzer):
    """Call Gemini API for extraction with optional caching and retry logic"""
    # SIMULATION: If no API key, simulate a call for testing
    if not GEMINI_API_KEY:
        log("[SIMULATING] Gemini API call (no API key)")
        cost_analyzer.track_cost(prompt, text_chunk)
        # Simulate a JSON response for financial extraction
        if "Extract the following values" in prompt:
            return """```json
{
  "cash": 1000000000,
  "marketable_securities_current": 2000000000,
  "marketable_securities_noncurrent": 500000000,
  "total_debt": 1500000000,
  "as_of_date": "2024-09-30",
  "revenue": 5000000000,
  "cost_of_revenue": 2500000000,
  "operating_income": 1000000000,
  "net_income": 750000000,
  "period_end_date": "2024-09-30"
}
```"""
        return "Simulated response"


    # Check cache first
    cache_key = get_cache_key(prompt, text_chunk)
    cached = get_cached_response(cache_key)
    if cached:
        cost_analyzer.track_cost(prompt, cached)
        return cached

    # Retry logic with exponential backoff
    max_retries = 3
    base_delay = 3  # Increased from 2 seconds

    for attempt in range(max_retries):
        try:
            if attempt > 0:
                delay = base_delay * (2 ** attempt)  # Exponential backoff: 6s, 12s, 24s
                log(f"[RETRY {attempt}/{max_retries}] Waiting {delay}s before retry...")
                time.sleep(delay)
            else:
                log("Calling Gemini API for extraction")
                time.sleep(base_delay)  # Rate limiting: 3 second delay between calls

            url = f"https://generativelanguage.googleapis.com/v1beta/{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"

            payload = {
                "contents": [{
                    "parts": [{"text": f"{prompt}\n\n{text_chunk}"}]
                }],
                "generationConfig": {
                    "temperature": GEMINI_TEMPERATURE,
                    "maxOutputTokens": GEMINI_MAX_OUTPUT_TOKENS
                }
            }

            resp = requests.post(url, json=payload, timeout=60)
            resp.raise_for_status()
            result = resp.json()

            if 'candidates' in result and result['candidates']:
                text = result['candidates'][0]['content']['parts'][0]['text']
                cost_analyzer.track_cost(prompt, text)
                # Detailed response logging for debugging
                log(f"Gemini response: {text[:100]}...")
                log(f"[DEBUG] Full Gemini response (first 500 chars): {text[:500]}")
                if len(text) > 500:
                    log(f"[DEBUG] Response length: {len(text)} chars (truncated in log)")

                # Cache the response
                save_cached_response(cache_key, text)

                return text
            else:
                log(f"[DEBUG] No candidates in Gemini response: {result}")
                return None

        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 429:
                # Rate limit hit - retry with backoff
                if attempt < max_retries - 1:
                    log(f"[RATE LIMIT] 429 error - will retry (attempt {attempt + 1}/{max_retries})")
                    continue
                else:
                    log(f"Gemini API rate limit: Max retries reached")
                    log(f"[DEBUG] Full error details: HTTPError: {str(e)}")
                    return None
            else:
                log(f"Gemini API HTTP error: {e}")
                log(f"[DEBUG] Full error details: {type(e).__name__}: {str(e)}")
                return None
        except Exception as e:
            log(f"Gemini API error: {e}")
            log(f"[DEBUG] Full error details: {type(e).__name__}: {str(e)}")
            return None

    # If we get here, all retries failed
    return None

def call_gemini_simple(prompt, cost_analyzer, use_search=True):
    """
    Call Gemini API with simple prompt-only query (for factual lookups) with optional caching and retry logic

    Args:
        prompt: The question/prompt to send to Gemini
        use_search: If True, grounds response with Google Search for real-time data
    """
    # SIMULATION: If no API key, simulate a call for testing
    if not GEMINI_API_KEY:
        log("[SIMULATING] Gemini API simple call (no API key)")
        simulated_response = "Simulated simple response."
        cost_analyzer.track_cost(prompt, simulated_response)
        return simulated_response

    # CRITICAL: Prepend today's date to EVERY prompt for data freshness
    # AI models don't inherently know the current date - we must tell them explicitly
    today = datetime.now().strftime('%Y-%m-%d')
    date_context = f"""IMPORTANT CONTEXT: Today's date is {today}.
All data requested should be as of TODAY ({today}) or the most recent available.
If you find information from an earlier date, note that date explicitly.

"""
    prompt_with_date = date_context + prompt

    # Check cache first (note: search results may change, so cache key includes search flag and date)
    cache_key = get_cache_key(f"{prompt_with_date}:search={use_search}")
    cached = get_cached_response(cache_key)
    if cached:
        cost_analyzer.track_cost(prompt_with_date, cached)
        return cached

    # Retry logic with exponential backoff
    max_retries = 3
    base_delay = 3  # Increased from 2 seconds

    for attempt in range(max_retries):
        try:
            search_indicator = " (with Google Search)" if use_search else ""

            if attempt > 0:
                delay = base_delay * (2 ** attempt)  # Exponential backoff: 6s, 12s, 24s
                log(f"[RETRY {attempt}/{max_retries}] Waiting {delay}s before retry...")
                time.sleep(delay)
            else:
                log(f"Calling Gemini for factual lookup{search_indicator}: {prompt[:60]}...")
                time.sleep(base_delay)  # Rate limiting: 3 second delay between calls

            url = f"https://generativelanguage.googleapis.com/v1beta/{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"

            payload = {
                "contents": [{
                    "parts": [{"text": prompt}]
                }],
                "generationConfig": {
                    "temperature": 0.1,  # Low temperature for factual queries
                    "maxOutputTokens": 200  # Increased for search results
                }
            }

            # Add Google Search grounding for real-time data
            if use_search:
                payload["tools"] = [{
                    "googleSearch": {}
                }]

            resp = requests.post(url, json=payload, timeout=30)
            resp.raise_for_status()
            result = resp.json()

            if 'candidates' in result and result['candidates']:
                text = result['candidates'][0]['content']['parts'][0]['text'].strip()
                cost_analyzer.track_cost(prompt_with_date, text)
                log(f"Gemini factual response: {text}")
                # Additional debug logging for search-grounded responses
                if use_search and len(text) > 200:
                    log(f"[DEBUG] Search-grounded response length: {len(text)} chars")
                if 'groundingMetadata' in result.get('candidates', [{}])[0]:
                    log(f"[DEBUG] Grounding metadata present in response")

                # Cache the response
                save_cached_response(cache_key, text)

                return text
            else:
                log(f"[DEBUG] No candidates in Gemini simple response: {result}")
                return None

        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 429:
                # Rate limit hit - retry with backoff
                if attempt < max_retries - 1:
                    log(f"[RATE LIMIT] 429 error - will retry (attempt {attempt + 1}/{max_retries})")
                    continue
                else:
                    log(f"Gemini API rate limit: Max retries reached")
                    log(f"[DEBUG] Full error details: HTTPError: {str(e)}")
                    return None
            else:
                log(f"Gemini API HTTP error: {e}")
                log(f"[DEBUG] Full error details: {type(e).__name__}: {str(e)}")
                return None
        except Exception as e:
            log(f"Gemini API error: {e}")
            log(f"[DEBUG] Full error details: {type(e).__name__}: {str(e)}")
            return None

    # If we get here, all retries failed
    return None

# ============================================================================
# SEC DATA EXTRACTION
# ============================================================================

def get_cik_from_ticker(ticker):
    """Get CIK from ticker using SEC mapping"""
    data = fetch_url("https://www.sec.gov/files/company_tickers.json", "SEC ticker->CIK mapping")
    if not data:
        return None

    for entry in data.values():
        if entry.get('ticker', '').upper() == ticker.upper():
            cik = str(entry['cik_str']).zfill(10)
            log(f"Found CIK: {cik}")
            return cik
    return None

def get_sec_company_name(cik):
    """Get official company name from SEC submissions"""
    try:
        url = f"https://data.sec.gov/submissions/CIK{cik}.json"
        resp = requests.get(url, headers={'User-Agent': SEC_USER_AGENT}, timeout=30)
        resp.raise_for_status()
        submissions = resp.json()
        return submissions.get('name')
    except:
        return None

def get_sec_xbrl_facts(cik):
    """Fetch SEC XBRL companyfacts"""
    if not cik:
        return None
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
    return fetch_url(url, "SEC XBRL companyfacts")

def get_latest_fact_value(facts, tag_name):
    """Extract latest value for an XBRL tag"""
    if not facts or 'facts' not in facts:
        return None

    us_gaap = facts['facts'].get('us-gaap', {})
    if tag_name not in us_gaap:
        return None

    units = us_gaap[tag_name].get('units', {})
    for unit_key in ['USD', 'shares', 'pure']:
        if unit_key in units:
            values = units[unit_key]
            if values:
                # Filter to 10-K/10-Q only, then sort by END date (not filed date) to get most recent period
                filing_vals = [v for v in values if v.get('form') in ['10-K', '10-Q'] and 'val' in v and 'end' in v]
                if filing_vals:
                    sorted_vals = sorted(filing_vals, key=lambda x: x.get('end', ''), reverse=True)
                    return sorted_vals[0]['val']
    return None

def get_latest_fact_with_date(facts, tag_name):
    """Get latest value and end date for a tag from XBRL"""
    if not facts or 'facts' not in facts:
        return None

    us_gaap = facts['facts'].get('us-gaap', {})
    if tag_name not in us_gaap:
        return None

    units = us_gaap[tag_name].get('units', {})
    for unit_key in ['USD', 'shares', 'pure']:
        if unit_key in units:
            values = units[unit_key]
            if values:
                filing_vals = [v for v in values if v.get('form') in ['10-K', '10-Q'] and 'val' in v and 'end' in v]
                if filing_vals:
                    sorted_vals = sorted(filing_vals, key=lambda x: x.get('end', ''), reverse=True)
                    return (sorted_vals[0]['val'], sorted_vals[0]['end'])
    return None

def get_fact_for_period(facts, tag_name, end_date):
    """Get value for a specific period end date"""
    if not facts or 'facts' not in facts:
        return None

    us_gaap = facts['facts'].get('us-gaap', {})
    if tag_name not in us_gaap:
        return None

    units = us_gaap[tag_name].get('units', {})
    for unit_key in ['USD', 'shares', 'pure']:
        if unit_key in units:
            values = units[unit_key]
            if values:
                # Find value matching the end date
                for v in values:
                    if v.get('end') == end_date and v.get('form') in ['10-K', '10-Q'] and 'val' in v:
                        return v['val']
    return None

def get_fact_series(facts, tag_name, num_years=5):
    """Get time series of values for a tag"""
    if not facts or 'facts' not in facts:
        return None

    us_gaap = facts['facts'].get('us-gaap', {})
    if tag_name not in us_gaap:
        return None

    units = us_gaap[tag_name].get('units', {})
    usd_values = units.get('USD', [])

    # Filter to annual 10-K only, sort by date
    annual = [v for v in usd_values if v.get('form') == '10-K' and 'fy' in v]
    annual.sort(key=lambda x: x.get('end', ''), reverse=True)

    series = []
    seen_dates = set()
    for val in annual[:num_years * 2]:  # Get more in case of dupes
        date = val['end']
        if date not in seen_dates:
            series.append({
                'date': date,
                'value': val['val']
            })
            seen_dates.add(date)
        if len(series) >= num_years:
            break

    return series if series else None

# ============================================================================
# 10-Q FALLBACK (Phase 2 core feature)
# ============================================================================

def fetch_latest_10q(cik):
    """Fetch most recent 10-Q filing HTML"""
    try:
        url = f"https://data.sec.gov/submissions/CIK{cik}.json"
        log(f"Fetching SEC submissions for CIK {cik}")
        log(f"URL: {url}")

        resp = requests.get(url, headers={'User-Agent': SEC_USER_AGENT}, timeout=30)
        resp.raise_for_status()
        submissions = resp.json()

        filings = submissions.get('filings', {}).get('recent', {})
        forms = filings.get('form', [])
        accession_numbers = filings.get('accessionNumber', [])
        primary_docs = filings.get('primaryDocument', [])
        filing_dates = filings.get('filingDate', [])

        # Find first 10-Q
        for i, form in enumerate(forms):
            if form == '10-Q':
                accession = accession_numbers[i].replace('-', '')
                primary_doc = primary_docs[i]
                filing_date = filing_dates[i]

                filing_url = f"https://www.sec.gov/Archives/edgar/data/{cik.lstrip('0')}/{accession}/{primary_doc}"

                resp = requests.get(filing_url, headers={'User-Agent': SEC_USER_AGENT}, timeout=30)
                resp.raise_for_status()

                return filing_url, resp.text, filing_date

        return None, None, None
    except Exception as e:
        log(f"Error fetching 10-Q: {e}")
        return None, None, None

def extract_financials_from_10q(cik, cost_analyzer):
    """Extract current financials from latest 10-Q using Gemini"""
    filing_url, html, filing_date = fetch_latest_10q(cik)
    if not html:
        return None

    soup = BeautifulSoup(html, 'html.parser')
    text = soup.get_text()

    # Find balance sheet section
    bs_patterns = [
        r'CONDENSED CONSOLIDATED BALANCE SHEETS',
        r'CONSOLIDATED BALANCE SHEETS',
        r'Balance Sheet'
    ]

    bs_section = None
    for pattern in bs_patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            bs_section = text[match.start():match.start()+15000]
            break

    if not bs_section:
        log("Could not find balance sheet in 10-Q")
        return None

    # Extract balance sheet data with Gemini
    bs_prompt = """Extract the following values from this balance sheet.

IMPORTANT: If values are shown in millions (e.g., "11,639" meaning $11.6B), multiply by 1,000,000 to get full USD.
If values are shown in thousands, multiply by 1,000. Return full USD amounts with no commas.

1. Cash and cash equivalents (most recent quarter)
2. Marketable securities - current (most recent quarter)
   Look for: "Marketable securities" or "Short-term investments" in current assets
3. Marketable securities - non-current (most recent quarter, if present, or 0)
   CRITICAL: Look for these line items in non-current assets:
   - "Marketable securities, noncurrent" or "Long-term marketable securities"
   - "Available-for-sale securities, noncurrent"
   - Any marketable securities listed OUTSIDE of current assets
   EXCLUDE equity method investments, strategic investments, or "Long-term investments and other assets".
   If you find a specific non-current marketable securities line, include it.
   If the balance sheet only shows a combined "LT investments + other" line with no AFS breakout, use 0.
4. Total debt (sum of current + long-term debt, most recent quarter)
   CRITICAL: Include all debt items:
   - Short-term debt / Current portion of long-term debt
   - Long-term debt / Long-term debt, net of current portion
   - Notes payable
   - Borrowings under credit facilities
   - Term loans / Revolving credit facilities

   IMPORTANT ZERO-DEBT HANDLING:
   - If NO debt line items appear on the balance sheet, return 0 (zero)
   - If the balance sheet shows "—" or "$0" or blank for all debt items, return 0
   - Early-stage companies often have zero debt - this is valid and expected
   - Do NOT confuse debt securities (assets) with debt liabilities
   - Only count liabilities section items as debt

Return ONLY a JSON object with full USD values:
{
  "cash": 11639000000,
  "marketable_securities_current": 45152000000,
  "marketable_securities_noncurrent": 0,
  "total_debt": 8466000000,
  "as_of_date": "2025-07-27"
}"""

    bs_result = call_gemini(bs_section, bs_prompt, cost_analyzer)
    if not bs_result:
        return None

    # Clean markdown code blocks
    bs_result = bs_result.strip()
    if bs_result.startswith('```'):
        bs_result = bs_result.split('\n', 1)[1]
    if bs_result.endswith('```'):
        bs_result = bs_result.rsplit('\n', 1)[0]
    bs_result = bs_result.replace('```json', '').replace('```', '').strip()

    try:
        financials = json.loads(bs_result)
    except:
        log(f"Failed to parse Gemini JSON response")
        return None

    # Find income statement
    is_patterns = [
        r'CONDENSED CONSOLIDATED STATEMENTS OF INCOME',
        r'CONSOLIDATED STATEMENTS OF OPERATIONS',
        r'Statement of Operations'
    ]

    is_section = None
    for pattern in is_patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            is_section = text[match.start():match.start()+15000]
            break

    if is_section:
        is_prompt = """Extract the following from this income statement (in USD, no commas):
1. Revenue (most recent quarter or TTM)
2. Cost of revenue/Cost of goods sold (most recent quarter or TTM)
3. Operating income (most recent quarter or TTM)
4. Net income (most recent quarter or TTM)

Return ONLY a JSON object:
{
  "revenue": 123456000000,
  "cost_of_revenue": 45678000000,
  "operating_income": 23456000000,
  "net_income": 12345000000,
  "period_end_date": "2025-06-30"
}"""

        is_result = call_gemini(is_section, is_prompt, cost_analyzer)
        if is_result:
            is_result = is_result.strip().replace('```json', '').replace('```', '').strip()
            try:
                is_data = json.loads(is_result)
                financials.update(is_data)
            except:
                pass

    financials['filing_date'] = filing_date
    financials['filing_url'] = filing_url
    return financials

# ============================================================================
# ALPHAVANTAGE
# ============================================================================

def get_alphavantage_overview(ticker):
    """Get company overview from AlphaVantage"""
    url = f"https://www.alphavantage.co/query?function=OVERVIEW&symbol={ticker}&apikey={ALPHAVANTAGE_API_KEY}"
    return fetch_url(url, "AlphaVantage OVERVIEW")

def get_alphavantage_price(ticker):
    """Get latest price from AlphaVantage"""
    url = f"https://www.alphavantage.co/query?function=TIME_SERIES_DAILY_ADJUSTED&symbol={ticker}&apikey={ALPHAVANTAGE_API_KEY}"
    data = fetch_url(url, "AlphaVantage Daily Price")

    if data and 'Time Series (Daily)' in data:
        latest_date = sorted(data['Time Series (Daily)'].keys(), reverse=True)[0]
        latest_data = data['Time Series (Daily)'][latest_date]
        price = float(latest_data['4. close'])
        return price, latest_date
    return None, None

# ============================================================================
# EXECUTIVES FROM DEF 14A
# ============================================================================

def extract_executives_from_def14a(cik):
    """Extract CEO/CFO from proxy statement using regex patterns. Returns (ceo_name, cfo_name, filing_date)"""
    try:
        url = f"https://data.sec.gov/submissions/CIK{cik}.json"
        resp = requests.get(url, headers={'User-Agent': SEC_USER_AGENT}, timeout=30)
        resp.raise_for_status()
        submissions = resp.json()

        filings = submissions.get('filings', {}).get('recent', {})
        forms = filings.get('form', [])
        accession_numbers = filings.get('accessionNumber', [])
        primary_docs = filings.get('primaryDocument', [])
        filing_dates = filings.get('filingDate', [])

        # Find latest DEF 14A
        for i, form in enumerate(forms):
            if form == 'DEF 14A':
                accession = accession_numbers[i].replace('-', '')
                primary_doc = primary_docs[i]
                filing_date = filing_dates[i] if i < len(filing_dates) else None

                filing_url = f"https://www.sec.gov/Archives/edgar/data/{cik.lstrip('0')}/{accession}/{primary_doc}"
                log(f"Fetching DEF 14A: {filing_url}" + (f" (filed {filing_date})" if filing_date else ""))

                resp = requests.get(filing_url, headers={'User-Agent': SEC_USER_AGENT}, timeout=30)
                resp.raise_for_status()
                html = resp.text

                soup = BeautifulSoup(html, 'html.parser')
                text = soup.get_text()

                ceo_name = None
                cfo_name = None

                # Strategy 1: Look for explicit title patterns in text
                # CEO patterns
                ceo_patterns = [
                    r'(?:Chief Executive Officer|CEO)[:\s,]+([A-Z][a-z]+(?:\s+[A-Z]\.?\s*)?[A-Z][a-z]+)',
                    r'([A-Z][a-z]+(?:\s+[A-Z]\.?\s*)?[A-Z][a-z]+)[,\s]+Chief Executive Officer',
                    r'([A-Z][a-z]+(?:\s+[A-Z]\.?\s*)?[A-Z][a-z]+)[,\s]+CEO',
                    r'President and Chief Executive Officer[:\s,]+([A-Z][a-z]+(?:\s+[A-Z]\.?\s*)?[A-Z][a-z]+)',
                    r'([A-Z][a-z]+(?:\s+[A-Z]\.?\s*)?[A-Z][a-z]+)[,\s]+President and Chief Executive Officer'
                ]

                # CFO patterns
                cfo_patterns = [
                    r'(?:Chief Financial Officer|CFO)[:\s,]+([A-Z][a-z]+(?:\s+[A-Z]\.?\s*)?[A-Z][a-z]+)',
                    r'([A-Z][a-z]+(?:\s+[A-Z]\.?\s*)?[A-Z][a-z]+)[,\s]+Chief Financial Officer',
                    r'([A-Z][a-z]+(?:\s+[A-Z]\.?\s*)?[A-Z][a-z]+)[,\s]+CFO',
                    r'Senior Vice President and Chief Financial Officer[:\s,]+([A-Z][a-z]+(?:\s+[A-Z]\.?\s*)?[A-Z][a-z]+)',
                    r'([A-Z][a-z]+(?:\s+[A-Z]\.?\s*)?[A-Z][a-z]+)[,\s]+Senior Vice President and Chief Financial Officer'
                ]

                # Try to find CEO
                for pattern in ceo_patterns:
                    match = re.search(pattern, text[:100000])
                    if match:
                        ceo_candidate = match.group(1).strip()
                        # Skip board class labels
                        if 'class i' in ceo_candidate.lower() or 'class ii' in ceo_candidate.lower() or 'class iii' in ceo_candidate.lower():
                            continue
                        # Skip generic "Director"
                        if ceo_candidate.lower().strip() == 'director':
                            continue
                        # Clean up extra spaces and middle initials
                        ceo_name = re.sub(r'\s+', ' ', ceo_candidate)
                        log(f"Regex found CEO: {ceo_name}")
                        break

                # Try to find CFO
                for pattern in cfo_patterns:
                    match = re.search(pattern, text[:100000])
                    if match:
                        cfo_name = match.group(1).strip()
                        # Clean up extra spaces and middle initials
                        cfo_name = re.sub(r'\s+', ' ', cfo_name)
                        log(f"Regex found CFO: {cfo_name}")
                        break

                # Strategy 2: Parse executive compensation table if Strategy 1 fails
                if not ceo_name or not cfo_name:
                    # Look for tables with "Name" and "Title" columns
                    tables = soup.find_all('table')
                    for table in tables[:20]:  # Check first 20 tables
                        rows = table.find_all('tr')
                        if len(rows) < 2:
                            continue

                        # Check if this looks like an executive comp table
                        header_text = ' '.join([th.get_text() for th in rows[0].find_all(['th', 'td'])])
                        if 'name' not in header_text.lower() or 'title' not in header_text.lower():
                            continue

                        # Parse rows looking for CEO/CFO
                        for row in rows[1:6]:  # Check first 5 data rows
                            cells = row.find_all('td')
                            if len(cells) < 2:
                                continue

                            name_cell = cells[0].get_text().strip()
                            title_cell = cells[1].get_text().strip()

                            # Extract name (often has multiple lines, take first)
                            name_match = re.search(r'([A-Z][a-z]+(?:\s+[A-Z]\.?\s*)?[A-Z][a-z]+)', name_cell)
                            if not name_match:
                                continue

                            name = name_match.group(1).strip()
                            name = re.sub(r'\s+', ' ', name)

                            # Skip board class labels (e.g., "Class I Director", "Class II Director")
                            title_lower = title_cell.lower()
                            if 'class i' in title_lower or 'class ii' in title_lower or 'class iii' in title_lower:
                                continue

                            # Skip generic "Director" without executive title
                            if title_lower.strip() == 'director' or title_lower == 'independent director':
                                continue

                            # Check if CEO
                            if not ceo_name and ('chief executive' in title_lower or title_lower.strip() == 'ceo'):
                                ceo_name = name
                                log(f"Table found CEO: {ceo_name}")

                            # Check if CFO
                            if not cfo_name and ('chief financial' in title_lower or title_lower.strip() == 'cfo'):
                                cfo_name = name
                                log(f"Table found CFO: {cfo_name}")

                            if ceo_name and cfo_name:
                                break

                        if ceo_name and cfo_name:
                            break

                return ceo_name, cfo_name, filing_date

        return None, None, None
    except Exception as e:
        log(f"Error extracting executives: {e}")
        return None, None, None

def get_executive_from_gemini(ticker, cik, company_name, cost_analyzer, role='CEO'):
    """
    Query Gemini for current executive (used for cross-validation and fallback).
    Returns dict with: {name, ai_as_of_date} or None if failed.
    """
    prompt = f"""Who is the current {role} of {company_name or ticker} (ticker: {ticker}) AS OF TODAY ({datetime.now().strftime('%Y-%m-%d')})?

CRITICAL: Search for the MOST RECENT information including any leadership changes announced in 2025.

Please provide your answer in this exact format:

Name: [Full name of the {role}]
As of: [Date this information is current, in YYYY-MM-DD format]

Requirements:
- Provide the full legal name of the person currently serving as {role}
- Check for any recent press releases, SEC 8-K filings, or news about leadership changes in 2025
- If there was a recent change in {role}, provide the CURRENT {role} (not the previous one)
- Note if the person is serving in an "Interim" capacity
- Include the specific date this information is accurate as of
- If you are uncertain or cannot find reliable information, return exactly: UNKNOWN

Example response:
Name: Jane Smith
As of: 2025-10-04

Example for interim:
Name: John Doe (Interim)
As of: 2025-10-04
"""

    ai_response = call_gemini_simple(prompt, cost_analyzer)

    if ai_response and ai_response != 'UNKNOWN':
        # Parse structured response: "Name: John Smith\nAs of: 2025-01-15"
        name_match = re.search(r'Name:\s*(.+?)(?:\n|$)', ai_response, re.IGNORECASE)
        date_match = re.search(r'As of:\s*(\d{4}-\d{2}-\d{2})', ai_response, re.IGNORECASE)

        if name_match:
            exec_name = name_match.group(1).strip()
            as_of_date = date_match.group(1) if date_match else None

            # Basic validation: exclude board class labels and UNKNOWN
            name_lower = exec_name.lower()
            if exec_name and exec_name != 'UNKNOWN' and not ('class i' in name_lower or 'class ii' in name_lower or 'class iii' in name_lower):
                result = {'name': exec_name}
                if as_of_date:
                    result['ai_as_of_date'] = as_of_date
                return result

    return None

def get_executive_with_ai_fallback(ticker, cik, market_cap, company_name, cost_analyzer, role='CEO'):
    """
    Executive extraction with cross-validation for data freshness:
    1. DEF 14A parsing (high trust when recent)
    2. Cross-validate with Gemini if filing >4 months old or market cap >$2B
    3. Prefer Gemini if discrepancy detected (indicates leadership change)
    4. Gemini-only fallback if no DEF 14A data (market cap >$500M)

    Returns dict with: {name, source, confidence, warning?, verification_url?, as_of_date?}
    """
    # Step 1: DEF 14A parsing
    log(f"Attempting DEF 14A extraction for {role}")
    ceo_from_filing, cfo_from_filing, filing_date = extract_executives_from_def14a(cik)

    filing_name = ceo_from_filing if role == 'CEO' else cfo_from_filing

    # Calculate filing age in months
    filing_age_months = None
    is_filing_stale = False
    if filing_date:
        filing_dt = datetime.strptime(filing_date, '%Y-%m-%d')
        today = datetime.now()
        filing_age_months = (today.year - filing_dt.year) * 12 + (today.month - filing_dt.month)
        is_filing_stale = filing_age_months > 4  # >4 months considered stale for leadership data

    if filing_name:
        # Validate: Skip board class labels that might have slipped through
        if not ('class i' in filing_name.lower() or 'class ii' in filing_name.lower() or
                'class iii' in filing_name.lower() or filing_name.lower().strip() == 'director'):
            log(f"✓ DEF 14A extraction succeeded for {role}: {filing_name}" + (f" (filing age: {filing_age_months} months)" if filing_age_months is not None else ""))

            # CROSS-VALIDATION: Check if we should verify with Gemini
            # Trigger cross-validation if: (1) Filing >4 months old OR (2) Market cap >$2B
            should_cross_validate = is_filing_stale or (market_cap and market_cap > 2_000_000_000)

            if should_cross_validate and market_cap and market_cap > 500_000_000:
                log(f"🔍 Cross-validating {role} with Gemini" + (" (stale DEF 14A)" if is_filing_stale else " (large cap)"))

                # Query Gemini for current executive
                gemini_result = get_executive_from_gemini(ticker, cik, company_name, cost_analyzer, role)

                if gemini_result and gemini_result.get('name'):
                    gemini_name = gemini_result['name']

                    # Normalize names for comparison (remove titles, case-insensitive)
                    def normalize_name(name):
                        # Remove "Interim" suffix and extra whitespace
                        cleaned = re.sub(r'\s*\(Interim\)\s*', '', name, flags=re.IGNORECASE)
                        cleaned = cleaned.strip().lower()
                        # Remove middle initials for comparison
                        cleaned = re.sub(r'\s+[a-z]\.\s+', ' ', cleaned)
                        return cleaned

                    filing_normalized = normalize_name(filing_name)
                    gemini_normalized = normalize_name(gemini_name)

                    # Check for discrepancy
                    if filing_normalized != gemini_normalized:
                        log(f"⚠️  DISCREPANCY DETECTED: DEF 14A shows '{filing_name}' but recent sources show '{gemini_name}'")
                        log(f"    → Using Gemini result (likely leadership change after {filing_date})")

                        return {
                            'name': gemini_name,
                            'source': 'gemini_ai.cross_validated',
                            'confidence': 'high',
                            'extraction_status': 'extracted',
                            'discrepancy_note': f"DEF 14A ({filing_date}) showed '{filing_name}', but recent sources indicate '{gemini_name}' - likely leadership change",
                            'def14a_filing_date': filing_date,
                            'def14a_previous_executive': filing_name,
                            'ai_as_of_date': gemini_result.get('ai_as_of_date'),
                            'verification_url': f'https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type=8-K'
                        }
                    else:
                        log(f"✅ Cross-validation passed: Both sources agree on {filing_name}")

            # No discrepancy or cross-validation not triggered - use filing data
            result = {
                'name': filing_name,
                'source': f'sec_def14a.CIK{cik}',
                'confidence': 'high',
                'extraction_status': 'extracted'
            }
            if filing_date:
                result['def14a_filing_date'] = filing_date
            if is_filing_stale:
                result['staleness_warning'] = f"⚠️ DEF 14A is {filing_age_months} months old - verify from recent 8-K filings or company IR site"
            return result
        else:
            log(f"⚠️  DEF 14A returned invalid {role} name: {filing_name} (board class label)")

    # Step 2: Gemini AI fallback (only for large-cap stocks)
    if market_cap and market_cap > 500_000_000:  # $500M threshold
        log(f"Attempting Gemini AI fallback for {role} (market cap: ${market_cap:,.0f})")

        gemini_result = get_executive_from_gemini(ticker, cik, company_name, cost_analyzer, role)

        if gemini_result and gemini_result.get('name'):
            exec_name = gemini_result['name']
            as_of_date = gemini_result.get('ai_as_of_date')

            log(f"⚠️  Gemini AI fallback returned {role}: {exec_name}" + (f" (as of {as_of_date})" if as_of_date else ""))
            result = {
                'name': exec_name,
                'source': 'gemini_ai.fallback',
                'confidence': 'medium',
                'extraction_status': 'extracted',
                'warning': f'⚠️ AI-sourced {role} name; verify from SEC DEF 14A and recent press releases for leadership changes',
                'verification_url': f'https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type=DEF%2014A',
                'data_freshness_note': 'Google Search results may lag recent leadership transitions. Check company IR site for latest announcements.'
            }
            if as_of_date:
                result['ai_as_of_date'] = as_of_date
            return result
    else:
        if market_cap:
            log(f"Market cap ${market_cap:,.0f} below $500M threshold; skipping AI fallback")

    # Step 3: Give up gracefully
    log(f"✗ Failed to extract {role} for {ticker}")
    return {
        'name': None,
        'source': 'extraction_failed',
        'confidence': 'none',
        'extraction_status': 'failed',
        'reason': f'DEF 14A parsing failed; manual review required. Check: https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type=DEF%2014A'
    }

def get_business_description_with_ai_fallback(ticker, cik, market_cap, company_name, av_description, cost_analyzer):
    """
    3-tier fallback for business description:
    1. AlphaVantage API (primary source)
    2. Gemini AI fallback (only for market cap >$500M)
    3. Return None with clear reason

    Returns dict with: {description, source, confidence, warning?}
    """
    # Step 1: AlphaVantage
    if av_description and av_description != 'None' and av_description.strip() != '':
        log(f"✓ Using AlphaVantage business description")
        return {
            'description': av_description,
            'source': 'alphavantage_overview.Description',
            'confidence': 'high',
            'extraction_status': 'extracted'
        }

    # Step 2: Gemini AI fallback (only for large-cap stocks)
    if market_cap and market_cap > 500_000_000:  # $500M threshold
        log(f"Attempting Gemini AI fallback for business description (market cap: ${market_cap:,.0f})")

        prompt = f"""Provide a concise business description for {company_name or ticker} (ticker: {ticker}).

Requirements:
- Write 2-3 sentences describing what the company does
- Include: main products/services, industry/sector, geographic scope
- Use objective, factual language (avoid marketing language)
- Focus on the company's current primary business operations
- If uncertain or unable to find reliable information, return exactly: UNKNOWN

Example response format:
"Apple Inc. designs, manufactures, and markets smartphones, personal computers, tablets, wearables, and accessories worldwide. The company also sells various related services including digital content and cloud services. Apple is a leader in consumer electronics and software services."
"""

        ai_response = call_gemini_simple(prompt, cost_analyzer)

        if ai_response and ai_response != 'UNKNOWN' and len(ai_response) > 50:
            log(f"⚠️  Gemini AI fallback returned business description")
            return {
                'description': ai_response.strip(),
                'source': 'gemini_ai.fallback',
                'confidence': 'medium',
                'extraction_status': 'extracted',
                'warning': '⚠️ AI-sourced business description; verify from SEC 10-K Item 1'
            }
    else:
        if market_cap:
            log(f"Market cap ${market_cap:,.0f} below $500M threshold; skipping AI fallback")

    # Step 3: Give up gracefully
    log(f"✗ Failed to extract business description for {ticker}")
    return {
        'description': None,
        'source': 'extraction_failed',
        'confidence': 'none',
        'extraction_status': 'failed',
        'reason': 'AlphaVantage returned None; needs SEC 10-K Item 1 extraction'
    }

def extract_competitors_with_search(ticker, company_name, industry, market_cap, cost_analyzer):
    """
    Extract key competitors using Gemini + Google Search

    Returns dict with: {competitors: [{name, ticker, rank}], source, extraction_status, as_of_date}
    """
    # Convert market_cap to float if it's a string
    if market_cap and isinstance(market_cap, str):
        try:
            market_cap = float(market_cap)
        except:
            market_cap = None

    # Only use for companies > $500M market cap
    if not market_cap or market_cap < 500_000_000:
        log(f"Market cap ${market_cap:,.0f} below $500M threshold; skipping competitors extraction")
        return {
            'competitors': None,
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'Market cap below $500M threshold'
        }

    log(f"Extracting competitors for {company_name} using Gemini search")

    prompt = f"""Who are the top 5 direct competitors of {company_name} (ticker: {ticker}) in the {industry} industry?

Requirements:
- List company names and ticker symbols if publicly traded
- Focus on direct competitors, not adjacent markets
- Order by competitive threat (most significant first)
- If uncertain, return: UNKNOWN

Format response as:
1. [Company Name] ([Ticker if public])
2. [Company Name] ([Ticker if public])
3. [Company Name] ([Ticker if public])
...
"""

    ai_response = call_gemini_simple(prompt, cost_analyzer, use_search=True)

    if ai_response and ai_response != 'UNKNOWN':
        # Parse response into structured list
        competitors = []
        lines = ai_response.strip().split('\n')

        for line in lines:
            # Match patterns like "1. **Samsung** (SMSN)" or "- Google (GOOGL/GOOG)"
            # Strip markdown bold markers
            line_clean = line.replace('**', '')

            # Try to match: number. Name (TICKER)
            match = re.search(r'^\s*[\d\-\*\.]+\s*([A-Z][^(]+?)\s*\(([A-Z/]{1,10})\)', line_clean)
            if match:
                comp_name = match.group(1).strip()
                comp_ticker = match.group(2).strip().split('/')[0]  # Take first ticker if multiple
                # Clean up name
                comp_name = comp_name.replace('-', '').strip()
                if len(comp_name) > 2 and comp_name.lower() not in ['based', 'format', 'requirements']:
                    competitors.append({
                        'name': comp_name,
                        'ticker': comp_ticker,
                        'rank': len(competitors) + 1
                    })

        if competitors:
            log(f"✓ Extracted {len(competitors)} competitors")
            return {
                'competitors': competitors[:5],  # Limit to top 5
                'source': 'gemini_search.competitors',
                'extraction_status': 'extracted',
                'as_of_date': datetime.now().strftime('%Y-%m-%d')
            }

    log(f"✗ Failed to extract competitors for {ticker}")
    return {
        'competitors': None,
        'source': 'extraction_failed',
        'extraction_status': 'failed',
        'reason': 'Gemini search returned UNKNOWN or unparseable response'
    }

def extract_market_share_with_search(ticker, company_name, industry, market_cap, cost_analyzer):
    """
    Extract market share estimate using Gemini + Google Search

    Returns dict with: {market_share, geography, source, extraction_status, as_of_date}
    """
    # Convert market_cap to float if it's a string
    if market_cap and isinstance(market_cap, str):
        try:
            market_cap = float(market_cap)
        except:
            market_cap = None

    # Only use for companies > $500M market cap
    if not market_cap or market_cap < 500_000_000:
        log(f"Market cap ${market_cap:,.0f} below $500M threshold; skipping market share extraction")
        return {
            'market_share': None,
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'Market cap below $500M threshold'
        }

    log(f"Extracting market share for {company_name} using Gemini search")

    prompt = f"""What is {company_name}'s (ticker: {ticker}) estimated market share in the {industry} industry?

Requirements:
- Provide percentage if available (e.g., "15%")
- Specify geographic scope (US, Global, etc.)
- Include source/date of estimate if mentioned
- If no reliable data, return: UNKNOWN

Format response as:
Market Share: [X%]
Geography: [US/Global/Region]
As of: [YYYY-MM-DD or Year]
"""

    ai_response = call_gemini_simple(prompt, cost_analyzer, use_search=True)

    if ai_response and ai_response != 'UNKNOWN':
        # More flexible market share parsing - handle narrative format or structured format
        # Handle patterns like "14%", "Under 1%", "Less than 1%", "Approximately 1%", "<1%", "~1%"
        market_share_match = re.search(r'Market\s+Share[:\*\s]+(?:Under\s+|Less\s+than\s+|Approximately\s+|About\s+|<|~)?(\d+(?:\.\d+)?)\s*%', ai_response, re.IGNORECASE)
        geography_match = re.search(r'Geography[:\*\s]+(.+?)(?:\n|$)', ai_response, re.IGNORECASE)
        date_match = re.search(r'As of[:\*\s]+(.+?)(?:\n|$)', ai_response, re.IGNORECASE)

        if market_share_match:
            market_share = float(market_share_match.group(1))
            geography = geography_match.group(1).strip() if geography_match else 'Unknown'
            as_of = date_match.group(1).strip() if date_match else datetime.now().strftime('%Y-%m-%d')

            # Validate market share
            if 0 <= market_share <= 100:
                log(f"✓ Extracted market share: {market_share}% ({geography})")
                return {
                    'market_share': market_share,
                    'geography': geography,
                    'source': 'gemini_search.market_share',
                    'unit': 'percentage',
                    'extraction_status': 'extracted',
                    'as_of_date': as_of
                }
            else:
                log(f"⚠️  Invalid market share: {market_share}% (out of range)")

    log(f"✗ Failed to extract market share for {ticker}")
    return {
        'market_share': None,
        'source': 'extraction_failed',
        'extraction_status': 'failed',
        'reason': 'Gemini search returned UNKNOWN or unparseable response'
    }

def extract_tam_with_search(industry, market_cap, cost_analyzer):
    """
    Extract Total Addressable Market (TAM) using Gemini + Google Search

    Returns dict with: {tam, geography, cagr, source, extraction_status, as_of_year}
    """
    # Convert market_cap to float if it's a string
    if market_cap and isinstance(market_cap, str):
        try:
            market_cap = float(market_cap)
        except:
            market_cap = None

    # Only use for companies > $500M market cap
    if not market_cap or market_cap < 500_000_000:
        log(f"Market cap ${market_cap:,.0f} below $500M threshold; skipping TAM extraction")
        return {
            'tam': None,
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'Market cap below $500M threshold'
        }

    log(f"Extracting TAM for {industry} industry using Gemini search")

    prompt = f"""What is the total addressable market (TAM) size for the {industry} industry?

Requirements:
- Provide market size in USD billions
- Specify geographic scope (US, Global)
- Include year of estimate
- Include projected CAGR if available
- If no reliable data, return: UNKNOWN

Format response as:
TAM: $[X] billion USD
Geography: [US/Global]
Year: [YYYY]
CAGR: [X%] (optional)
"""

    ai_response = call_gemini_simple(prompt, cost_analyzer, use_search=True)

    if ai_response and ai_response != 'UNKNOWN':
        # Parse TAM value - handle "$X billion", "$X.X billion", "X billion USD"
        tam_match = re.search(r'TAM[:\*\s]+\$?\s*(\d+(?:\.\d+)?)\s*billion', ai_response, re.IGNORECASE)
        geography_match = re.search(r'Geography[:\*\s]+(.+?)(?:\n|$)', ai_response, re.IGNORECASE)
        year_match = re.search(r'Year[:\*\s]+(\d{4})', ai_response, re.IGNORECASE)
        cagr_match = re.search(r'CAGR[:\*\s]+(\d+(?:\.\d+)?)\s*%', ai_response, re.IGNORECASE)

        if tam_match:
            tam_value = float(tam_match.group(1))
            geography = geography_match.group(1).strip() if geography_match else 'Unknown'
            year = int(year_match.group(1)) if year_match else None
            cagr = float(cagr_match.group(1)) if cagr_match else None

            # Validate TAM
            if tam_value > 0:
                log(f"✓ Extracted TAM: ${tam_value}B ({geography}, {year})")
                result = {
                    'tam': tam_value,
                    'geography': geography,
                    'source': 'gemini_search.tam',
                    'unit': 'USD_billions',
                    'extraction_status': 'extracted',
                    'as_of_year': year
                }
                if cagr:
                    result['cagr'] = cagr
                return result
            else:
                log(f"⚠️  Invalid TAM: ${tam_value}B")

    log(f"✗ Failed to extract TAM for {industry}")
    return {
        'tam': None,
        'source': 'extraction_failed',
        'extraction_status': 'failed',
        'reason': 'Gemini search returned UNKNOWN or unparseable response'
    }

def extract_ceo_tenure_with_search(ticker, company_name, ceo_name, market_cap, cost_analyzer):
    """
    Extract CEO tenure and start date using Gemini + Google Search

    Returns dict with: {start_date, tenure_years, source, extraction_status}
    """
    # Convert market_cap to float if it's a string
    if market_cap and isinstance(market_cap, str):
        try:
            market_cap = float(market_cap)
        except:
            market_cap = None

    # Only use for companies > $500M market cap
    if not market_cap or market_cap < 500_000_000:
        return {
            'start_date': None,
            'tenure_years': None,
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'Market cap below $500M threshold'
        }

    if not ceo_name:
        return {
            'start_date': None,
            'tenure_years': None,
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'No CEO name available'
        }

    log(f"Extracting CEO tenure for {ceo_name} at {company_name}")

    prompt = f"""When did {ceo_name} become CEO of {company_name} (ticker: {ticker})?

Requirements:
- Provide exact start date if available (YYYY-MM-DD)
- If only year available, provide year
- If uncertain, return: UNKNOWN

Format response as:
Start Date: [YYYY-MM-DD or YYYY]
"""

    ai_response = call_gemini_simple(prompt, cost_analyzer, use_search=True)

    if ai_response and ai_response != 'UNKNOWN':
        # Parse start date - handle YYYY-MM-DD or just YYYY
        date_match = re.search(r'Start Date[:\*\s]+(\d{4}(?:-\d{2}-\d{2})?)', ai_response, re.IGNORECASE)

        if date_match:
            start_date_str = date_match.group(1).strip()

            # Calculate tenure
            try:
                if len(start_date_str) == 4:  # Just year
                    start_date = datetime(int(start_date_str), 1, 1)
                else:  # Full date
                    start_date = datetime.strptime(start_date_str, '%Y-%m-%d')

                tenure_years = (datetime.now() - start_date).days / 365.25

                if tenure_years >= 0:
                    log(f"✓ Extracted CEO tenure: {tenure_years:.1f} years (since {start_date_str})")
                    return {
                        'start_date': start_date_str,
                        'tenure_years': round(tenure_years, 1),
                        'source': 'gemini_search.ceo_tenure',
                        'extraction_status': 'extracted'
                    }
            except Exception as e:
                log(f"Error calculating tenure: {e}")

    log(f"✗ Failed to extract CEO tenure for {ceo_name}")
    return {
        'start_date': None,
        'tenure_years': None,
        'source': 'extraction_failed',
        'extraction_status': 'failed',
        'reason': 'Gemini search returned UNKNOWN or unparseable response'
    }

def extract_ceo_background_with_search(ceo_name, company_name, market_cap, cost_analyzer):
    """
    Extract CEO background and career history using Gemini + Google Search

    Returns dict with: {education, previous_roles, notable_achievements, source, extraction_status}
    """
    # Convert market_cap to float if it's a string
    if market_cap and isinstance(market_cap, str):
        try:
            market_cap = float(market_cap)
        except:
            market_cap = None

    # Only use for companies > $500M market cap
    if not market_cap or market_cap < 500_000_000:
        return {
            'education': None,
            'previous_roles': [],
            'notable_achievements': None,
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'Market cap below $500M threshold'
        }

    if not ceo_name:
        return {
            'education': None,
            'previous_roles': [],
            'notable_achievements': None,
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'No CEO name available'
        }

    log(f"Extracting CEO background for {ceo_name}")

    prompt = f"""What is {ceo_name}'s professional background before becoming CEO of {company_name}?

Requirements:
- List previous roles (company + title) in reverse chronological order
- Include educational background (university + degree)
- Highlight notable achievements or experience
- Keep to 3-5 most relevant positions
- If uncertain, return: UNKNOWN

Format response as:
Education: [Degree] from [University]
Previous Roles:
- [Year-Year]: [Title] at [Company]
- [Year-Year]: [Title] at [Company]
Notable: [Key achievement or expertise]
"""

    ai_response = call_gemini_simple(prompt, cost_analyzer, use_search=True)

    if ai_response and ai_response != 'UNKNOWN':
        # Parse education
        education = None
        education_match = re.search(r'Education[:\*\s]+(.+?)(?:\n|$)', ai_response, re.IGNORECASE)
        if education_match:
            education = education_match.group(1).strip()

        # Parse previous roles
        previous_roles = []
        # Find the "Previous Roles:" section
        roles_section = re.search(r'Previous Roles[:\*\s]*\n(.*?)(?:\n\n|Notable:|$)', ai_response, re.IGNORECASE | re.DOTALL)
        if roles_section:
            roles_text = roles_section.group(1)
            # Match patterns like: - 2010-2015: Title at Company
            role_lines = re.findall(r'[-•]\s*(\d{4}(?:-\d{4})?)[:\s]*(.+?)(?:\n|$)', roles_text)
            for years, role_desc in role_lines:
                previous_roles.append({
                    'period': years.strip(),
                    'role': role_desc.strip()
                })

        # Parse notable achievements
        notable = None
        notable_match = re.search(r'Notable[:\*\s]+(.+?)(?:\n|$)', ai_response, re.IGNORECASE)
        if notable_match:
            notable = notable_match.group(1).strip()

        if education or previous_roles or notable:
            log(f"✓ Extracted CEO background for {ceo_name}")
            return {
                'education': education,
                'previous_roles': previous_roles[:5],  # Limit to 5
                'notable_achievements': notable,
                'source': 'gemini_search.ceo_background',
                'extraction_status': 'extracted'
            }

    log(f"✗ Failed to extract CEO background for {ceo_name}")
    return {
        'education': None,
        'previous_roles': [],
        'notable_achievements': None,
        'source': 'extraction_failed',
        'extraction_status': 'failed',
        'reason': 'Gemini search returned UNKNOWN or unparseable response'
    }

def extract_forward_pe_with_search(ticker, company_name, market_cap, cost_analyzer):
    """
    Extract forward P/E ratio using Gemini + Google Search

    Returns dict with: {forward_pe, num_analysts, source, extraction_status, as_of_date}
    """
    # Convert market_cap to float if it's a string
    if market_cap and isinstance(market_cap, str):
        try:
            market_cap = float(market_cap)
        except:
            market_cap = None

    # Only use for companies > $500M market cap
    if not market_cap or market_cap < 500_000_000:
        return {
            'forward_pe': None,
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'Market cap below $500M threshold'
        }

    log(f"Extracting forward P/E for {company_name}")

    prompt = f"""What is the analyst consensus forward P/E ratio for {company_name} (ticker: {ticker})?

Requirements:
- Provide forward 12-month P/E estimate
- Include number of analysts if available
- Specify estimate date
- If uncertain or no coverage, return: UNKNOWN

Format response as:
Forward P/E: [X.XX]
Number of Analysts: [N]
As of: [YYYY-MM-DD]
"""

    ai_response = call_gemini_simple(prompt, cost_analyzer, use_search=True)

    if ai_response and ai_response != 'UNKNOWN':
        # Parse forward P/E
        pe_match = re.search(r'Forward P/E[:\*\s]+(\d+(?:\.\d+)?)', ai_response, re.IGNORECASE)
        analysts_match = re.search(r'Number of Analysts[:\*\s]+(\d+)', ai_response, re.IGNORECASE)
        date_match = re.search(r'As of[:\*\s]+(.+?)(?:\n|$)', ai_response, re.IGNORECASE)

        forward_pe = float(pe_match.group(1)) if pe_match else None
        num_analysts = int(analysts_match.group(1)) if analysts_match else None
        as_of_date = date_match.group(1).strip() if date_match else None

        # Fuzzy fallback if primary regex failed
        if forward_pe is None:
            forward_pe = fuzzy_extract_number(ai_response, ['forward p/e', 'forward pe', 'fwd p/e', 'fwd pe'])

        if forward_pe is not None:
            # Validate P/E (reasonable range: 1-200)
            if 1 <= forward_pe <= 200:
                log(f"✓ Extracted forward P/E: {forward_pe}" + (f" ({num_analysts} analysts)" if num_analysts else ""))
                result = {
                    'forward_pe': forward_pe,
                    'source': 'gemini_search.forward_pe',
                    'unit': 'multiple',
                    'extraction_status': 'extracted'
                }
                if num_analysts:
                    result['num_analysts'] = num_analysts
                if as_of_date:
                    result['as_of_date'] = as_of_date
                return result
            else:
                log(f"⚠️  Invalid forward P/E: {forward_pe}")

    log(f"✗ Failed to extract forward P/E for {ticker}")
    return {
        'forward_pe': None,
        'source': 'extraction_failed',
        'extraction_status': 'failed',
        'reason': 'Gemini search returned UNKNOWN or unparseable response'
    }

def extract_eps_estimates_with_search(ticker, company_name, market_cap, cost_analyzer):
    """
    Extract EPS estimates for current and next fiscal year using Gemini + Google Search

    Returns dict with: {current_fy_eps, next_fy_eps, num_analysts, source, extraction_status, as_of_date}
    """
    # Convert market_cap to float if it's a string
    if market_cap and isinstance(market_cap, str):
        try:
            market_cap = float(market_cap)
        except:
            market_cap = None

    # Only use for companies > $500M market cap
    if not market_cap or market_cap < 500_000_000:
        return {
            'current_fy': {'value': None, 'num_analysts': None, 'source': 'not_extracted', 'extraction_status': 'skipped'},
            'next_fy': {'value': None, 'num_analysts': None, 'source': 'not_extracted', 'extraction_status': 'skipped'},
            'reason': 'Market cap below $500M threshold'
        }

    log(f"Extracting EPS estimates for {company_name}")

    prompt = f"""What are the analyst consensus EPS estimates for {company_name} (ticker: {ticker}) for the current fiscal year and next fiscal year AS OF TODAY ({datetime.now().strftime('%Y-%m-%d')})?

Requirements:
- Provide the MOST RECENT analyst consensus EPS estimate for current fiscal year (FY1)
- Provide the MOST RECENT analyst consensus EPS estimate for next fiscal year (FY2)
- Include number of analysts covering the stock
- Specify currency (USD)
- Handle negative EPS (use "-$X.XX" format)
- If uncertain, return: UNKNOWN

Format response as:
Current FY EPS: $[X.XX] or -$[X.XX]
Next FY EPS: $[X.XX] or -$[X.XX]
Number of Analysts: [N]
As of: [YYYY-MM-DD]
"""

    ai_response = call_gemini_simple(prompt, cost_analyzer, use_search=True)

    if ai_response and ai_response != 'UNKNOWN':
        # Parse EPS estimates - handle positive, negative, or zero values with flexible $ placement
        current_fy_match = re.search(r'Current FY EPS[:\*\s]+(-?\$?\s*\d+(?:\.\d+)?)', ai_response, re.IGNORECASE)
        next_fy_match = re.search(r'Next FY EPS[:\*\s]+(-?\$?\s*\d+(?:\.\d+)?)', ai_response, re.IGNORECASE)
        analysts_match = re.search(r'Number of Analysts[:\*\s]+(\d+)', ai_response, re.IGNORECASE)
        date_match = re.search(r'As of[:\*\s]+(.+?)(?:\n|$)', ai_response, re.IGNORECASE)

        current_fy_eps = float(current_fy_match.group(1).replace('$', '').replace(' ', '')) if current_fy_match else None
        next_fy_eps = float(next_fy_match.group(1).replace('$', '').replace(' ', '')) if next_fy_match else None
        num_analysts = int(analysts_match.group(1)) if analysts_match else None
        as_of_date = date_match.group(1).strip() if date_match else None

        # Fuzzy fallback if primary regex failed
        if current_fy_eps is None:
            current_fy_eps = fuzzy_extract_number(ai_response, ['current fy eps', 'current year eps', 'this year eps', 'fy eps'])
        if next_fy_eps is None:
            next_fy_eps = fuzzy_extract_number(ai_response, ['next fy eps', 'next year eps', 'fy+1 eps'])

        if current_fy_eps is not None or next_fy_eps is not None:
            log(f"✓ Extracted EPS estimates: Current FY ${current_fy_eps}, Next FY ${next_fy_eps}")
            return {
                'current_fy': {
                    'value': current_fy_eps,
                    'num_analysts': num_analysts,
                    'source': 'gemini_search.eps_estimates',
                    'unit': 'USD_per_share',
                    'extraction_status': 'extracted' if current_fy_eps is not None else 'failed',
                    'as_of_date': as_of_date
                },
                'next_fy': {
                    'value': next_fy_eps,
                    'num_analysts': num_analysts,
                    'source': 'gemini_search.eps_estimates',
                    'unit': 'USD_per_share',
                    'extraction_status': 'extracted' if next_fy_eps is not None else 'failed',
                    'as_of_date': as_of_date
                }
            }

    log(f"✗ Failed to extract EPS estimates for {ticker}")
    return {
        'current_fy': {'value': None, 'num_analysts': None, 'source': 'extraction_failed', 'extraction_status': 'failed'},
        'next_fy': {'value': None, 'num_analysts': None, 'source': 'extraction_failed', 'extraction_status': 'failed'},
        'reason': 'Gemini search returned UNKNOWN or unparseable response'
    }

def extract_52week_range_with_search(ticker, market_cap, cost_analyzer):
    """
    Extract 52-week high and low prices using Gemini + Google Search

    Returns dict with: {high, high_date, low, low_date, source, extraction_status}
    """
    # Convert market_cap to float if it's a string
    if market_cap and isinstance(market_cap, str):
        try:
            market_cap = float(market_cap)
        except:
            market_cap = None

    # Only use for companies > $500M market cap
    if not market_cap or market_cap < 500_000_000:
        return {
            'high': None,
            'low': None,
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'Market cap below $500M threshold'
        }

    log(f"Extracting 52-week range for {ticker}")

    prompt = f"""What are the 52-week high and low stock prices for {ticker}?

Requirements:
- Provide 52-week high price in USD
- Provide 52-week low price in USD
- Include dates when high/low occurred if available
- If uncertain, return: UNKNOWN

Format response as:
52-Week High: $[XXX.XX] (on YYYY-MM-DD)
52-Week Low: $[XXX.XX] (on YYYY-MM-DD)
As of: [YYYY-MM-DD]
"""

    ai_response = call_gemini_simple(prompt, cost_analyzer, use_search=True)

    if ai_response and ai_response != 'UNKNOWN':
        # Parse 52-week high/low - handle various formats
        high_match = re.search(r'52-Week High[:\*\s]+\$?\s*(\d+(?:\.\d+)?)', ai_response, re.IGNORECASE)
        low_match = re.search(r'52-Week Low[:\*\s]+\$?\s*(\d+(?:\.\d+)?)', ai_response, re.IGNORECASE)
        high_date_match = re.search(r'High[:\*\s]+\$?\d+(?:\.\d+)?\s*\(on\s+(\d{4}-\d{2}-\d{2})\)', ai_response, re.IGNORECASE)
        low_date_match = re.search(r'Low[:\*\s]+\$?\d+(?:\.\d+)?\s*\(on\s+(\d{4}-\d{2}-\d{2})\)', ai_response, re.IGNORECASE)

        if high_match and low_match:
            high_price = float(high_match.group(1))
            low_price = float(low_match.group(1))
            high_date = high_date_match.group(1) if high_date_match else None
            low_date = low_date_match.group(1) if low_date_match else None

            # Validate: High > Low
            if high_price > low_price and low_price > 0:
                log(f"✓ Extracted 52-week range: High ${high_price}, Low ${low_price}")
                result = {
                    'high': high_price,
                    'low': low_price,
                    'source': 'gemini_search.52week_range',
                    'unit': 'USD',
                    'extraction_status': 'extracted'
                }
                if high_date:
                    result['high_date'] = high_date
                if low_date:
                    result['low_date'] = low_date
                return result
            else:
                log(f"⚠️  Invalid 52-week range: High ${high_price}, Low ${low_price}")

    log(f"✗ Failed to extract 52-week range for {ticker}")
    return {
        'high': None,
        'low': None,
        'source': 'extraction_failed',
        'extraction_status': 'failed',
        'reason': 'Gemini search returned UNKNOWN or unparseable response'
    }

def extract_recent_news_with_search(ticker, company_name, market_cap, cost_analyzer):
    """
    Extract recent news headlines (30 days) using Gemini + Google Search

    Returns dict with: {headlines: [{date, headline, source}], source, extraction_status}
    """
    # Convert market_cap to float if it's a string
    if market_cap and isinstance(market_cap, str):
        try:
            market_cap = float(market_cap)
        except:
            market_cap = None

    # Only use for companies > $500M market cap
    if not market_cap or market_cap < 500_000_000:
        return {
            'headlines': [],
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'Market cap below $500M threshold'
        }

    log(f"Extracting recent news headlines for {company_name}")

    prompt = f"""What are the top 3 most significant news headlines about {company_name} (ticker: {ticker}) in the past 30 days?

Requirements:
- List actual headlines, not summaries
- Include publication date
- Include source (news outlet)
- Focus on material events (earnings, products, M&A, regulation)
- If no significant news, return: No material news in past 30 days

Format response as:
1. [YYYY-MM-DD] - "[Headline]" - [Source]
2. [YYYY-MM-DD] - "[Headline]" - [Source]
3. [YYYY-MM-DD] - "[Headline]" - [Source]
"""

    ai_response = call_gemini_simple(prompt, cost_analyzer, use_search=True)

    if ai_response and 'No material news' not in ai_response and ai_response != 'UNKNOWN':
        # Parse news headlines - relaxed parsing to handle various formats
        headlines = []
        lines = ai_response.strip().split('\n')

        for line in lines:
            # Match patterns - more flexible to handle markdown, asterisks and quotes
            # Matches: 1. 2025-10-03 - "Headline" - Source
            #          1. **2025-10-03** - Headline - *Source*
            clean_line = line.replace('**', '').replace('*', '')
            match = re.search(r'(\d{4}-\d{2}-\d{2})\s*[-–]\s*["\']?([^"\']+?)["\']?\s*[-–]\s*(.+?)(?:\s*\(|$)', clean_line)
            if match:
                date = match.group(1).strip()
                headline = match.group(2).strip()
                source = match.group(3).strip()

                # Basic validation - don't be too strict on date
                if len(headline) > 10:  # Reasonable headline length
                    headlines.append({
                        'date': date,
                        'headline': headline,
                        'source': source
                    })

        if headlines:
            log(f"✓ Extracted {len(headlines)} recent news headlines")
            return {
                'headlines': headlines[:3],  # Limit to top 3
                'source': 'gemini_search.recent_news',
                'extraction_status': 'extracted',
                'lookback_period': '30_days'
            }

    log(f"✗ No recent news headlines found for {ticker}")
    return {
        'headlines': [],
        'source': 'extraction_failed',
        'extraction_status': 'failed',
        'reason': 'No material news in past 30 days or unparseable response'
    }

def extract_industry_growth_rate_with_search(industry, market_cap, cost_analyzer):
    """
    Extract industry growth rate (CAGR) using Gemini + Google Search

    Returns dict with: {cagr, period, geography, source_firm, extraction_status}
    """
    # Convert market_cap to float if it's a string
    if market_cap and isinstance(market_cap, str):
        try:
            market_cap = float(market_cap)
        except:
            market_cap = None

    # Only use for companies > $500M market cap
    if not market_cap or market_cap < 500_000_000:
        return {
            'cagr': None,
            'period': None,
            'geography': None,
            'source_firm': None,
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'Market cap below $500M threshold'
        }

    if not industry:
        return {
            'cagr': None,
            'period': None,
            'geography': None,
            'source_firm': None,
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'No industry available'
        }

    log(f"Extracting industry growth rate for {industry}")

    prompt = f"""What is the projected annual growth rate (CAGR) for the {industry} industry over the next 5 years?

Requirements:
- Provide CAGR percentage
- Specify time period (e.g., 2024-2029)
- Include geographic scope (US or Global)
- Cite source if mentioned (e.g., Gartner, IDC, MarketResearch)
- If uncertain, return: UNKNOWN

Format response as:
Industry CAGR: [X.X%]
Period: [YYYY-YYYY]
Geography: [US/Global]
Source: [Analyst firm if available]
"""

    ai_response = call_gemini_simple(prompt, cost_analyzer, use_search=True)

    if ai_response and ai_response != 'UNKNOWN':
        # Parse CAGR
        cagr = None
        cagr_match = re.search(r'Industry CAGR[:\*\s]+(?:Approximately\s+|About\s+|~)?(\d+(?:\.\d+)?)\s*%', ai_response, re.IGNORECASE)
        if cagr_match:
            cagr = float(cagr_match.group(1))

        # Parse period
        period = None
        period_match = re.search(r'Period[:\*\s]+(\d{4})[\s\-–to]+(\d{4})', ai_response, re.IGNORECASE)
        if period_match:
            period = f"{period_match.group(1)}-{period_match.group(2)}"

        # Parse geography
        geography = None
        geography_match = re.search(r'Geography[:\*\s]+(US|Global|North America|Worldwide)', ai_response, re.IGNORECASE)
        if geography_match:
            geography = geography_match.group(1)

        # Parse source firm
        source_firm = None
        source_match = re.search(r'Source[:\*\s]+(.+?)(?:\n|$)', ai_response, re.IGNORECASE)
        if source_match:
            source_firm = source_match.group(1).strip()

        # Validate CAGR is reasonable (between -20% and 100%)
        if cagr is not None and -20 <= cagr <= 100:
            log(f"✓ Extracted industry growth rate: {cagr}% CAGR")
            result = {
                'cagr': cagr,
                'period': period,
                'geography': geography,
                'source_firm': source_firm,
                'source': 'gemini_search.industry_growth',
                'extraction_status': 'extracted'
            }

            # Add warning for emerging/niche industries where broad category may be misleading
            if industry and industry.upper() in ['COMPUTER HARDWARE', 'TECHNOLOGY']:
                result['caveat'] = f'⚠️ CAGR based on broad "{industry}" category; may not represent company\'s specific niche (e.g., quantum computing, AI chips). Use with caution.'

            return result

    log(f"✗ Failed to extract industry growth rate for {industry}")
    return {
        'cagr': None,
        'period': None,
        'geography': None,
        'source_firm': None,
        'source': 'extraction_failed',
        'extraction_status': 'failed',
        'reason': 'Gemini search returned UNKNOWN or unparseable response'
    }

def extract_regulatory_environment_with_search(ticker, company_name, industry, market_cap, cost_analyzer):
    """
    Extract key regulatory bodies and regulations using Gemini + Google Search

    Returns dict with: {regulatory_bodies, key_regulations, pending_changes, extraction_status}
    """
    # Convert market_cap to float if it's a string
    if market_cap and isinstance(market_cap, str):
        try:
            market_cap = float(market_cap)
        except:
            market_cap = None

    # Only use for companies > $500M market cap
    if not market_cap or market_cap < 500_000_000:
        return {
            'regulatory_bodies': [],
            'key_regulations': [],
            'pending_changes': None,
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'Market cap below $500M threshold'
        }

    if not industry or not company_name:
        return {
            'regulatory_bodies': [],
            'key_regulations': [],
            'pending_changes': None,
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'Missing industry or company name'
        }

    log(f"Extracting regulatory environment for {company_name}")

    prompt = f"""What are the key regulatory bodies and regulations that govern {company_name}'s (ticker: {ticker}) operations in the {industry} industry?

Requirements:
- List 2-3 most important regulatory bodies (e.g., FDA, FCC, SEC, EPA, FTC)
- List 1-2 key regulations or laws that apply
- Mention any pending regulatory changes if significant
- Keep to most material/relevant items
- If uncertain, return: UNKNOWN

Format response as:
Regulatory Bodies:
- [Body 1]
- [Body 2]
Key Regulations:
- [Regulation 1]
- [Regulation 2]
Pending Changes: [Description or None]
"""

    ai_response = call_gemini_simple(prompt, cost_analyzer, use_search=True)

    if ai_response and ai_response != 'UNKNOWN':
        # Parse regulatory bodies - flexible to handle structured or prose format
        regulatory_bodies = []
        bodies_section = re.search(r'Regulatory Bodies[:\*\s]*[:\n]+(.*?)(?:\n\n|Key Regulations:|$)', ai_response, re.IGNORECASE | re.DOTALL)
        if bodies_section:
            bodies_text = bodies_section.group(1)
            # Match patterns like: - Body Name OR *Body Name* OR just listed items
            body_lines = re.findall(r'[-•\*]+\s*\*?\*?([^\n*]+?)\*?\*?(?:\*\*|:)', bodies_text)
            if not body_lines:
                # Try simpler pattern for prose
                body_lines = re.findall(r'[-•]\s*([^\n]+)', bodies_text)
            regulatory_bodies = [body.strip() for body in body_lines if len(body.strip()) > 5]

        # Parse key regulations
        key_regulations = []
        regs_section = re.search(r'Key Regulations[:\*\s]*[:\n]+(.*?)(?:\n\n|Pending Changes:|$)', ai_response, re.IGNORECASE | re.DOTALL)
        if regs_section:
            regs_text = regs_section.group(1)
            # Match patterns like: - Regulation Name
            reg_lines = re.findall(r'[-•\*]+\s*\*?\*?([^\n*]+?)\*?\*?(?:\*\*|:)', regs_text)
            if not reg_lines:
                reg_lines = re.findall(r'[-•]\s*([^\n]+)', regs_text)
            key_regulations = [reg.strip() for reg in reg_lines if len(reg.strip()) > 5]

        # Parse pending changes
        pending_changes = None
        pending_match = re.search(r'Pending Changes[:\*\s]+(.+?)(?:\n|$)', ai_response, re.IGNORECASE)
        if pending_match:
            pending_text = pending_match.group(1).strip()
            if pending_text.lower() not in ['none', 'n/a', 'not applicable', 'no pending changes']:
                pending_changes = pending_text

        if regulatory_bodies or key_regulations:
            log(f"✓ Extracted regulatory environment: {len(regulatory_bodies)} bodies, {len(key_regulations)} regulations")
            return {
                'regulatory_bodies': regulatory_bodies[:3],  # Limit to 3
                'key_regulations': key_regulations[:2],  # Limit to 2
                'pending_changes': pending_changes,
                'source': 'gemini_search.regulatory_environment',
                'extraction_status': 'extracted'
            }

    log(f"✗ Failed to extract regulatory environment for {company_name}")
    return {
        'regulatory_bodies': [],
        'key_regulations': [],
        'pending_changes': None,
        'source': 'extraction_failed',
        'extraction_status': 'failed',
        'reason': 'Gemini search returned UNKNOWN or unparseable response'
    }

def extract_ma_activity_with_search(ticker, company_name, market_cap, cost_analyzer):
    """
    Extract recent M&A activity (acquisitions) using Gemini + Google Search

    Returns dict with: {acquisitions: [{year, target, price, purpose}], extraction_status}
    """
    # Convert market_cap to float if it's a string
    if market_cap and isinstance(market_cap, str):
        try:
            market_cap = float(market_cap)
        except:
            market_cap = None

    # Only use for companies > $500M market cap
    if not market_cap or market_cap < 500_000_000:
        return {
            'acquisitions': [],
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'Market cap below $500M threshold'
        }

    if not company_name:
        return {
            'acquisitions': [],
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'No company name available'
        }

    log(f"Extracting M&A activity for {company_name}")

    prompt = f"""What are the most significant acquisitions made by {company_name} (ticker: {ticker}) in the past 3 years?

Requirements:
- List up to 3 most material acquisitions
- Include target company name
- Include acquisition price if disclosed (in millions or billions USD)
- Include acquisition year
- Brief strategic rationale if known
- If no material acquisitions, return: No significant M&A activity

Format response as:
1. [Year] - Acquired [Company] for $[X] [million/billion] (or undisclosed)
   Purpose: [Brief strategic rationale]
2. [Year] - Acquired [Company] for $[X] [million/billion]
   Purpose: [Brief rationale]
"""

    ai_response = call_gemini_simple(prompt, cost_analyzer, use_search=True)

    if ai_response and 'No significant M&A activity' not in ai_response and ai_response != 'UNKNOWN':
        # Parse acquisitions - relaxed parsing to handle markdown formatting
        acquisitions = []
        lines = ai_response.strip().split('\n')

        current_acquisition = None
        for line in lines:
            # Match patterns like: 1. 2024 - Acquired **Company** for $X million OR for undisclosed amount
            # Remove markdown formatting first
            clean_line = line.replace('**', '').replace('*', '')

            # Try to match acquisition lines
            acq_match = re.search(r'(\d{4})\s*[-–]\s*Acquired\s+(.+?)\s+for\s+[\\$]?([0-9.,]+)\s*(million|billion)', clean_line, re.IGNORECASE)
            if not acq_match:
                # Try to match "undisclosed amount" or "an undisclosed amount"
                acq_match = re.search(r'(\d{4})\s*[-–]\s*Acquired\s+(.+?)\s+for\s+(an?\s+)?undisclosed', clean_line, re.IGNORECASE)

            if acq_match:
                # Extract acquisition info
                year = acq_match.group(1).strip()
                target = acq_match.group(2).strip()

                # Try to parse price if available
                price = None
                if len(acq_match.groups()) >= 4 and acq_match.group(3):
                    price_str = acq_match.group(3).strip()
                    unit = acq_match.group(4).strip().lower() if acq_match.group(4) else None
                    if unit and unit != 'undisclosed':
                        try:
                            price_val = float(price_str.replace(',', ''))
                            price = price_val * 1000 if unit == 'billion' else price_val
                        except:
                            pass

                current_acquisition = {
                    'year': year,
                    'target': target,
                    'price_usd_millions': price,
                    'purpose': None
                }
                acquisitions.append(current_acquisition)

            # Match purpose line for current acquisition
            elif current_acquisition:
                purpose_match = re.search(r'Purpose[:\*\s]+(.+?)$', line, re.IGNORECASE)
                if purpose_match:
                    current_acquisition['purpose'] = purpose_match.group(1).strip()
                    current_acquisition = None

        if acquisitions:
            log(f"✓ Extracted {len(acquisitions)} acquisitions")
            return {
                'acquisitions': acquisitions[:3],  # Limit to top 3
                'source': 'gemini_search.ma_activity',
                'extraction_status': 'extracted'
            }

    log(f"✗ No M&A activity found for {company_name}")
    return {
        'acquisitions': [],
        'source': 'extraction_failed',
        'extraction_status': 'failed',
        'reason': 'No significant M&A activity or unparseable response'
    }

def extract_beta_with_search(ticker, market_cap, cost_analyzer):
    """
    Extract Beta (volatility measure) using Gemini + Google Search

    Returns dict with: {beta, source, extraction_status}
    """
    # Convert market_cap to float if it's a string
    if market_cap and isinstance(market_cap, str):
        try:
            market_cap = float(market_cap)
        except:
            market_cap = None

    # Only use for companies > $500M market cap
    if not market_cap or market_cap < 500_000_000:
        return {
            'beta': None,
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'Market cap below $500M threshold'
        }

    log(f"Extracting Beta for {ticker}")

    prompt = f"""What is the Beta coefficient for {ticker}?

Requirements:
- Provide the Beta value (typically 0.5 to 2.0 for most stocks)
- Beta measures volatility relative to market (S&P 500)
- If uncertain, return: UNKNOWN

Format response as:
Beta: [X.XX]
"""

    ai_response = call_gemini_simple(prompt, cost_analyzer, use_search=True)

    if ai_response and ai_response != 'UNKNOWN':
        # Parse Beta - handle both single values and ranges, with escaped brackets
        beta_match = re.search(r'Beta[:\*\s]+\\?\[?(\d+(?:\.\d+)?)\s*(?:-|to)?\s*(\d+(?:\.\d+)?)?\\?\]?', ai_response, re.IGNORECASE)
        beta = None

        if beta_match:
            beta1 = float(beta_match.group(1))
            beta2 = float(beta_match.group(2)) if beta_match.group(2) else beta1
            # Use midpoint if range provided
            beta = (beta1 + beta2) / 2
        else:
            # Fuzzy fallback
            beta = fuzzy_extract_number(ai_response, ['beta', 'beta coefficient', 'beta value'])

        if beta is not None:
            # Validate Beta is reasonable (0.1 to 5.0)
            if 0.1 <= beta <= 5.0:
                log(f"✓ Extracted Beta: {beta}")
                return {
                    'beta': beta,
                    'source': 'gemini_search.beta',
                    'extraction_status': 'extracted'
                }

    log(f"✗ Failed to extract Beta for {ticker}")
    return {
        'beta': None,
        'source': 'extraction_failed',
        'extraction_status': 'failed',
        'reason': 'Gemini search returned UNKNOWN or unparseable response'
    }

def extract_brand_value_with_search(company_name, market_cap, cost_analyzer):
    """
    Extract brand value ranking using Gemini + Google Search

    Returns dict with: {brand_value_billions, global_rank, source_firm, year, extraction_status}
    """
    # Convert market_cap to float if it's a string
    if market_cap and isinstance(market_cap, str):
        try:
            market_cap = float(market_cap)
        except:
            market_cap = None

    # Only use for companies > $500M market cap
    if not market_cap or market_cap < 500_000_000:
        return {
            'brand_value_billions': None,
            'global_rank': None,
            'source_firm': None,
            'year': None,
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'Market cap below $500M threshold'
        }

    if not company_name:
        return {
            'brand_value_billions': None,
            'global_rank': None,
            'source_firm': None,
            'year': None,
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'No company name available'
        }

    log(f"Extracting brand value for {company_name}")

    prompt = f"""What is {company_name}'s brand value ranking according to major brand valuation firms (Interbrand, BrandZ, Forbes)?

Requirements:
- Provide brand value in USD billions if available
- Include global rank if available
- Specify source (Interbrand/BrandZ/Forbes)
- Include year of ranking
- If not ranked or uncertain, return: UNKNOWN

Format response as:
Brand Value: $[X] billion USD
Global Rank: [#N]
Source: [Firm name]
Year: [YYYY]
"""

    ai_response = call_gemini_simple(prompt, cost_analyzer, use_search=True)

    if ai_response and ai_response != 'UNKNOWN':
        # Parse brand value
        brand_value = None
        value_match = re.search(r'Brand Value[:\*\s]+\$?\s*([0-9.,]+)\s*billion', ai_response, re.IGNORECASE)
        if value_match:
            try:
                brand_value = float(value_match.group(1).replace(',', ''))
            except:
                pass

        # Parse global rank
        global_rank = None
        rank_match = re.search(r'Global Rank[:\*\s]+#?(\d+)', ai_response, re.IGNORECASE)
        if rank_match:
            try:
                global_rank = int(rank_match.group(1))
            except:
                pass

        # Parse source firm
        source_firm = None
        source_match = re.search(r'Source[:\*\s]+(.+?)(?:\n|$)', ai_response, re.IGNORECASE)
        if source_match:
            source_firm = source_match.group(1).strip()

        # Parse year
        year = None
        year_match = re.search(r'Year[:\*\s]+(\d{4})', ai_response, re.IGNORECASE)
        if year_match:
            try:
                year = int(year_match.group(1))
            except:
                pass

        if brand_value or global_rank:
            log(f"✓ Extracted brand value: ${brand_value}B, Rank #{global_rank}")
            return {
                'brand_value_billions': brand_value,
                'global_rank': global_rank,
                'source_firm': source_firm,
                'year': year,
                'source': 'gemini_search.brand_value',
                'extraction_status': 'extracted'
            }

    log(f"✗ No brand value found for {company_name}")
    return {
        'brand_value_billions': None,
        'global_rank': None,
        'source_firm': None,
        'year': None,
        'source': 'extraction_failed',
        'extraction_status': 'failed',
        'reason': 'Not ranked or unparseable response'
    }

def extract_activist_presence_with_search(ticker, company_name, market_cap, cost_analyzer):
    """
    Extract activist investor presence using Gemini + Google Search

    Returns dict with: {activists: [{name, stake_pct, objectives, as_of_date}], extraction_status}
    """
    # Convert market_cap to float if it's a string
    if market_cap and isinstance(market_cap, str):
        try:
            market_cap = float(market_cap)
        except:
            market_cap = None

    # Only use for companies > $500M market cap
    if not market_cap or market_cap < 500_000_000:
        return {
            'activists': [],
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'Market cap below $500M threshold'
        }

    if not company_name:
        return {
            'activists': [],
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'No company name available'
        }

    log(f"Extracting activist presence for {company_name}")

    prompt = f"""Are there any known activist investors with significant positions in {company_name} (ticker: {ticker})?

Requirements:
- List activist investor names if present
- Include stake percentage if disclosed
- Mention stated objectives if known
- If no known activists, return: No known activist positions

Format response as:
Activist: [Investor name]
Stake: [X%]
Objectives: [Stated goals]
As of: [YYYY-MM-DD]
"""

    ai_response = call_gemini_simple(prompt, cost_analyzer, use_search=True)

    if ai_response and 'No known activist positions' not in ai_response and ai_response != 'UNKNOWN':
        # Parse activist info
        activists = []

        # Split by lines and look for Activist entries
        lines = ai_response.strip().split('\n')
        current_activist = None

        for line in lines:
            # Match activist name
            activist_match = re.search(r'Activist[:\*\s]+(.+?)$', line, re.IGNORECASE)
            if activist_match:
                if current_activist:
                    activists.append(current_activist)
                current_activist = {
                    'name': activist_match.group(1).strip(),
                    'stake_pct': None,
                    'objectives': None,
                    'as_of_date': None
                }
            elif current_activist:
                # Match stake
                stake_match = re.search(r'Stake[:\*\s]+([0-9.]+)%?', line, re.IGNORECASE)
                if stake_match:
                    try:
                        current_activist['stake_pct'] = float(stake_match.group(1))
                    except:
                        pass

                # Match objectives
                objectives_match = re.search(r'Objectives[:\*\s]+(.+?)$', line, re.IGNORECASE)
                if objectives_match:
                    current_activist['objectives'] = objectives_match.group(1).strip()

                # Match date
                date_match = re.search(r'As of[:\*\s]+(\d{4}-\d{2}-\d{2})', line, re.IGNORECASE)
                if date_match:
                    current_activist['as_of_date'] = date_match.group(1).strip()

        # Add last activist if exists
        if current_activist:
            activists.append(current_activist)

        if activists:
            log(f"✓ Extracted {len(activists)} activist investor(s)")
            return {
                'activists': activists,
                'source': 'gemini_search.activist_presence',
                'extraction_status': 'extracted'
            }

    log(f"✗ No activist presence found for {company_name}")
    return {
        'activists': [],
        'source': 'extraction_failed',
        'extraction_status': 'failed',
        'reason': 'No known activist positions or unparseable response'
    }

def extract_peer_multiples_with_alphavantage(ticker, company_name, competitors_list, market_cap):
    """
    Extract peer valuation multiples (EV/Sales) using AlphaVantage API.

    Calculate EV/Sales directly: (MarketCap + Debt - Cash) / Revenue

    Args:
        ticker: Company ticker
        company_name: Full company name
        competitors_list: List of competitor dicts with 'ticker' field
        market_cap: Market cap for threshold check

    Returns dict with: {peers: [{ticker, name, ev_sales_ttm}], extraction_status}
    """
    # Convert market_cap to float if it's a string
    if market_cap and isinstance(market_cap, str):
        try:
            market_cap = float(market_cap)
        except:
            market_cap = None

    # Only use for companies > $500M market cap
    if not market_cap or market_cap < 500_000_000:
        return {
            'peers': [],
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'Market cap below $500M threshold'
        }

    if not competitors_list or len(competitors_list) == 0:
        return {
            'peers': [],
            'source': 'not_extracted',
            'extraction_status': 'failed',
            'reason': 'No competitors list available'
        }

    # Extract competitor tickers (up to 5)
    comp_tickers = [c.get('ticker') for c in competitors_list[:5] if c.get('ticker')]

    if not comp_tickers:
        return {
            'peers': [],
            'source': 'not_extracted',
            'extraction_status': 'failed',
            'reason': 'No valid competitor tickers'
        }

    log(f"Extracting peer multiples for {ticker} vs {', '.join(comp_tickers)} using AlphaVantage")

    # Fetch AlphaVantage data for all tickers (subject + peers)
    all_tickers = [ticker] + comp_tickers
    peers = []

    for t in all_tickers:
        time.sleep(0.5)  # AlphaVantage rate limiting (5 calls/min for free tier)

        try:
            overview = get_alphavantage_overview(t)
            if not overview:
                log(f"⚠️  No AlphaVantage data for {t}")
                continue

            # Extract financial data
            mc_str = overview.get('MarketCapitalization')
            revenue_str = overview.get('RevenueTTM')
            ebitda_str = overview.get('EBITDATTM')

            if not mc_str or not revenue_str or mc_str == 'None' or revenue_str == 'None':
                log(f"⚠️  Incomplete data for {t}")
                continue

            mc = float(mc_str)
            revenue = float(revenue_str)
            ebitda = float(ebitda_str) if ebitda_str and ebitda_str != 'None' else None

            # Calculate EV (simplified: no debt/cash adjustment for peers)
            # For more accuracy, would need to fetch balance sheet separately
            ev_sales = mc / revenue if revenue > 0 else None

            # Find company name
            peer_name = overview.get('Name')
            if t == ticker:
                peer_name = company_name or peer_name
            else:
                # Try to get from competitors list
                for comp in competitors_list:
                    if comp.get('ticker') == t:
                        peer_name = comp.get('name') or peer_name
                        break

            peers.append({
                'ticker': t,
                'name': peer_name,
                'ev_sales_ttm': round(ev_sales, 2) if ev_sales else None,
                'market_cap': mc,
                'revenue_ttm': revenue
            })
            log(f"✓ {t}: EV/Sales = {ev_sales:.2f}" if ev_sales else f"✗ {t}: Insufficient data")

        except Exception as e:
            log(f"✗ Error fetching data for {t}: {e}")
            continue

    if peers:
        # Calculate quartiles for valuation bands
        ev_sales_values = [p['ev_sales_ttm'] for p in peers if p['ev_sales_ttm'] is not None]

        quartiles = {}
        if len(ev_sales_values) >= 3:
            ev_sales_sorted = sorted(ev_sales_values)
            quartiles['ev_sales_p25'] = round(ev_sales_sorted[len(ev_sales_sorted)//4], 2)
            quartiles['ev_sales_p50'] = round(ev_sales_sorted[len(ev_sales_sorted)//2], 2)
            quartiles['ev_sales_p75'] = round(ev_sales_sorted[3*len(ev_sales_sorted)//4], 2)

        log(f"✓ Extracted multiples for {len(peers)} peers")

        # Add note distinguishing pure-play vs diversified platform tech
        pure_play_tickers = []
        platform_tech_tickers = []
        for p in peers:
            t = p['ticker']
            # Classify based on market cap (rough heuristic: <$50B = pure-play, >$200B = platform)
            if p['market_cap'] < 50_000_000_000:
                pure_play_tickers.append(t)
            elif p['market_cap'] > 200_000_000_000:
                platform_tech_tickers.append(t)

        note = None
        if pure_play_tickers and platform_tech_tickers:
            note = f'⚠️ Peer set mixes pure-play companies ({", ".join(pure_play_tickers)}) with large platform tech ({", ".join(platform_tech_tickers)}). Quartile bands may be distorted; use platform tech as narrative comps only.'

        result = {
            'peers': peers,
            'quartiles': quartiles,
            'source': 'alphavantage_overview.calculated_ev_sales',
            'extraction_status': 'extracted',
            'as_of_date': datetime.now().strftime('%Y-%m-%d')
        }

        if note:
            result['comparability_note'] = note

        return result

    log(f"✗ Failed to extract peer multiples")
    return {
        'peers': [],
        'source': 'extraction_failed',
        'extraction_status': 'failed',
        'reason': 'Unable to extract peer multiples or unparseable response'
    }

def extract_risk_factors_with_search(ticker, company_name, market_cap, cost_analyzer):
    """
    Extract top 5 risk factors from 10-K Item 1A using Gemini search.

    Args:
        ticker: Company ticker
        company_name: Full company name
        market_cap: Market cap for threshold check

    Returns dict with: {risks: [risk_text], extraction_status}
    """
    # Convert market_cap to float if it's a string
    if market_cap and isinstance(market_cap, str):
        try:
            market_cap = float(market_cap)
        except:
            market_cap = None

    # Only use for companies > $500M market cap
    if not market_cap or market_cap < 500_000_000:
        return {
            'risks': [],
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'Market cap below $500M threshold'
        }

    if not company_name:
        return {
            'risks': [],
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'No company name available'
        }

    log(f"Extracting risk factors from 10-K Item 1A for {company_name}")

    prompt = f"""What are the top 5 most material risk factors disclosed by {company_name} (ticker: {ticker}) in their latest SEC 10-K filing Item 1A (Risk Factors)?

Requirements:
- List the 5 most significant business/financial risks
- Use the actual risk language from the 10-K where possible
- Focus on material risks (not boilerplate legal risks)
- Keep each risk to 1-2 sentences
- If uncertain or filing unavailable, return: UNKNOWN

Format response as:
1. [Risk factor description]
2. [Risk factor description]
3. [Risk factor description]
4. [Risk factor description]
5. [Risk factor description]
"""

    ai_response = call_gemini_simple(prompt, cost_analyzer, use_search=True)

    if ai_response and ai_response != 'UNKNOWN':
        # Parse risk factors
        risks = []

        for line in ai_response.split('\n'):
            # Match pattern: 1. Risk description
            match = re.search(r'^\s*\d+\.\s+(.+?)$', line.strip())
            if match:
                risk_text = match.group(1).strip()
                if len(risk_text) > 10:  # Filter out noise
                    risks.append(risk_text)

        if risks:
            log(f"✓ Extracted {len(risks)} risk factors from 10-K Item 1A")
            return {
                'risks': risks[:5],  # Cap at 5
                'source': 'gemini_search.10k_item_1a',
                'extraction_status': 'extracted',
                'as_of_date': datetime.now().strftime('%Y-%m-%d')
            }

    log(f"✗ Failed to extract risk factors for {company_name}")
    return {
        'risks': [],
        'source': 'extraction_failed',
        'extraction_status': 'failed',
        'reason': 'Unable to extract risk factors or unparseable response'
    }

# ============================================================================
# FINVIZ SHORT INTEREST
# ============================================================================

def get_short_interest_from_finviz(ticker):
    """Extract short interest from Finviz"""
    url = f"https://finviz.com/quote.ashx?t={ticker}"
    html = fetch_url(url, "Finviz Quote", return_text=True)

    if not html:
        return None

    try:
        soup = BeautifulSoup(html, 'html.parser')

        for element in soup.find_all(string=re.compile(r'Short Float', re.IGNORECASE)):
            parent = element.find_parent('td')
            if parent:
                next_cell = parent.find_next_sibling('td')
                if next_cell:
                    short_pct_str = next_cell.get_text(strip=True)
                    short_pct_str = short_pct_str.replace('%', '')
                    return float(short_pct_str)
        return None
    except:
        return None

# ============================================================================
# MAIN EXTRACTION
# ============================================================================

def extract_stock_data(ticker):
    """Main extraction function with Phase 2 fixes"""
    cost_analyzer = CostAnalyzer()

    # Load schema
    with open('schema.json', 'r') as f:
        data = json.load(f)

    # Update meta
    data['meta']['ticker'] = ticker
    data['meta']['extraction_date'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    # Get CIK
    cik = get_cik_from_ticker(ticker)
    data['meta']['cik'] = cik or "NOT_FOUND"

    if not cik:
        log("ERROR: Could not find CIK for ticker")
        return data

    # Fetch data sources
    av_overview = get_alphavantage_overview(ticker)
    price, price_date = get_alphavantage_price(ticker)
    sec_facts = get_sec_xbrl_facts(cik)

    # ========================================================================
    # CHAPTER 1: BUSINESS
    # ========================================================================

    if av_overview:
        # Prefer SEC official name over AlphaVantage (AV can be outdated)
        sec_name = get_sec_company_name(cik)
        if sec_name:
            data['ch1_business']['company_name']['value'] = sec_name
            data['ch1_business']['company_name']['source'] = 'sec_submissions.name'
            data['ch1_business']['company_name']['extraction_status'] = 'extracted'
        else:
            data['ch1_business']['company_name']['value'] = av_overview.get('Name')
            data['ch1_business']['company_name']['extraction_status'] = 'extracted'

        data['ch1_business']['ticker_symbol']['value'] = av_overview.get('Symbol')
        data['ch1_business']['ticker_symbol']['extraction_status'] = 'extracted'

        av_description = av_overview.get('Description')

        # Use 3-tier fallback for business description (AlphaVantage → AI → None)
        # Need market cap first for AI fallback eligibility
        market_cap_str = av_overview.get('MarketCapitalization')
        market_cap_for_desc = None
        if market_cap_str and market_cap_str != 'None':
            try:
                market_cap_for_desc = float(market_cap_str)
            except:
                pass

        # Get company name for AI prompts
        company_name = data['ch1_business']['company_name'].get('value')

        desc_result = get_business_description_with_ai_fallback(ticker, cik, market_cap_for_desc, company_name, av_description, cost_analyzer)

        # Populate business description data
        data['ch1_business']['business_model_description']['value'] = desc_result['description']
        data['ch1_business']['business_model_description']['source'] = desc_result['source']
        data['ch1_business']['business_model_description']['extraction_status'] = desc_result['extraction_status']
        if 'confidence' in desc_result:
            data['ch1_business']['business_model_description']['confidence'] = desc_result['confidence']
        if 'warning' in desc_result:
            data['ch1_business']['business_model_description']['warning'] = desc_result['warning']
        if 'reason' in desc_result:
            data['ch1_business']['business_model_description']['reason'] = desc_result['reason']

        data['ch1_business']['sector']['value'] = av_overview.get('Sector')
        data['ch1_business']['sector']['extraction_status'] = 'extracted'

        data['ch1_business']['industry']['value'] = av_overview.get('Industry')
        data['ch1_business']['industry']['extraction_status'] = 'extracted'

        data['ch1_business']['market_cap']['value'] = av_overview.get('MarketCapitalization')
        data['ch1_business']['market_cap']['extraction_status'] = 'extracted'

        data['ch1_business']['exchange']['value'] = av_overview.get('Exchange')
        data['ch1_business']['exchange']['extraction_status'] = 'extracted'

    data['ch1_business']['analysis_date']['value'] = datetime.now().strftime('%Y-%m-%d')
    data['ch1_business']['analysis_date']['extraction_status'] = 'extracted'

    # Task 1.5: Brand Strength Analysis
    # Synthesize brand strength from: market cap, margins (pricing power), description keywords
    brand_indicators = []
    brand_score = 0  # 0-100 scale

    # Indicator 1: Market cap size (scale advantage)
    market_cap_val = data['ch1_business'].get('market_cap', {}).get('value')
    if market_cap_val:
        market_cap_num = float(market_cap_val)
        if market_cap_num > 1_000_000_000_000:  # >$1T
            brand_indicators.append("Mega-cap valuation (>$1T) reflects exceptional market dominance")
            brand_score += 40
        elif market_cap_num > 500_000_000_000:  # >$500B
            brand_indicators.append("Large-cap leader (>$500B) with significant market presence")
            brand_score += 30
        elif market_cap_num > 100_000_000_000:  # >$100B
            brand_indicators.append("Established large-cap (>$100B) with strong brand recognition")
            brand_score += 20

    # Indicator 2: Gross margin (pricing power indicator)
    gross_margin_val = data['ch3_financials'].get('gross_margin_current', {}).get('value')
    if gross_margin_val and gross_margin_val > 50:
        brand_indicators.append(f"Premium gross margin ({gross_margin_val:.1f}%) indicates strong brand pricing power")
        brand_score += 25
    elif gross_margin_val and gross_margin_val > 40:
        brand_indicators.append(f"Strong gross margin ({gross_margin_val:.1f}%) suggests differentiated brand positioning")
        brand_score += 15

    # Indicator 3: Description keyword analysis
    description = data['ch1_business'].get('business_model_description', {}).get('value', '')
    if description:
        brand_keywords = {
            'leading': 10, 'leader': 10, 'largest': 10, 'premier': 15, 'renowned': 15,
            'innovative': 10, 'innovation': 10, 'iconic': 20, 'flagship': 10,
            'dominant': 15, 'market leader': 15, 'industry leader': 15,
            'world\'s': 10, 'global': 5, 'international': 5, 'multinational': 5
        }

        description_lower = description.lower()
        keyword_matches = []
        for keyword, points in brand_keywords.items():
            if keyword in description_lower:
                keyword_matches.append(keyword)
                brand_score = min(brand_score + points, 100)  # Cap at 100

        if keyword_matches:
            brand_indicators.append(f"Description emphasizes market leadership: {', '.join(keyword_matches[:3])}")

    # Indicator 4: Margin expansion (brand strengthening)
    margin_trend = data['ch1_business'].get('gross_margin_trend_direction', {}).get('value')
    if margin_trend and margin_trend > 3:
        brand_indicators.append(f"Expanding margins (+{margin_trend:.1f}pp) signal strengthening brand power")
        brand_score += 10

    # Determine brand strength category
    if brand_score >= 70:
        brand_strength_category = "Very Strong"
    elif brand_score >= 50:
        brand_strength_category = "Strong"
    elif brand_score >= 30:
        brand_strength_category = "Moderate"
    else:
        brand_strength_category = "Developing"

    # Store brand strength analysis
    if brand_indicators:
        data['ch1_business']['brand_strength_analysis'] = {
            'value': {
                'category': brand_strength_category,
                'score': brand_score,
                'indicators': brand_indicators
            },
            'source': 'synthesized.from_market_cap_margins_description',
            'extraction_status': 'extracted'
        }
        log(f"Brand Strength: {brand_strength_category} (score: {brand_score}/100, {len(brand_indicators)} indicators)")

    # Extract competitors and market share (Chapter 1 continued)
    industry = data['ch1_business'].get('industry', {}).get('value')
    company_name = data['ch1_business'].get('company_name', {}).get('value')
    market_cap_for_competitive = None
    if av_overview:
        market_cap_str = av_overview.get('MarketCapitalization')
        if market_cap_str and market_cap_str != 'None':
            try:
                market_cap_for_competitive = float(market_cap_str)
            except:
                pass

    # Extract key competitors
    if industry and company_name:
        competitors_result = extract_competitors_with_search(ticker, company_name, industry, market_cap_for_competitive, cost_analyzer)
        data['ch1_business']['key_competitors'] = competitors_result

    # Extract market share
    if industry and company_name:
        market_share_result = extract_market_share_with_search(ticker, company_name, industry, market_cap_for_competitive, cost_analyzer)
        data['ch1_business']['market_share'] = market_share_result

    # Extract TAM (Total Addressable Market)
    if industry:
        tam_result = extract_tam_with_search(industry, market_cap_for_competitive, cost_analyzer)
        data['ch1_business']['total_addressable_market'] = tam_result

    # Extract Industry Growth Rate
    if industry:
        growth_result = extract_industry_growth_rate_with_search(industry, market_cap_for_competitive, cost_analyzer)
        data['ch1_business']['industry_growth_rate'] = growth_result

    # Extract Regulatory Environment
    if industry and company_name:
        regulatory_result = extract_regulatory_environment_with_search(ticker, company_name, industry, market_cap_for_competitive, cost_analyzer)
        data['ch1_business']['regulatory_environment'] = regulatory_result

    # Extract Brand Value
    if company_name:
        brand_result = extract_brand_value_with_search(company_name, market_cap_for_competitive, cost_analyzer)
        data['ch1_business']['brand_value'] = brand_result

    # ========================================================================
    # CHAPTER 2: MANAGEMENT
    # ========================================================================

    # Get market cap and company name for AI fallback eligibility check
    market_cap_value = None
    if av_overview:
        market_cap_str = av_overview.get('MarketCapitalization')
        if market_cap_str and market_cap_str != 'None':
            try:
                market_cap_value = float(market_cap_str)
            except:
                pass

    # Get company name for AI prompts
    company_name = data['ch1_business']['company_name'].get('value')

    # Extract CEO with 3-tier fallback (DEF 14A → AI → None)
    ceo_result = get_executive_with_ai_fallback(ticker, cik, market_cap_value, company_name, cost_analyzer, role='CEO')
    ceo_name = ceo_result['name']

    # Populate CEO data
    data['ch2_management']['ceo_name']['value'] = ceo_result['name']
    data['ch2_management']['ceo_name']['source'] = ceo_result['source']
    data['ch2_management']['ceo_name']['extraction_status'] = ceo_result['extraction_status']
    if 'confidence' in ceo_result:
        data['ch2_management']['ceo_name']['confidence'] = ceo_result['confidence']
    if 'warning' in ceo_result:
        data['ch2_management']['ceo_name']['warning'] = ceo_result['warning']
    if 'staleness_warning' in ceo_result:
        data['ch2_management']['ceo_name']['staleness_warning'] = ceo_result['staleness_warning']
    if 'verification_url' in ceo_result:
        data['ch2_management']['ceo_name']['verification_url'] = ceo_result['verification_url']
    if 'reason' in ceo_result:
        data['ch2_management']['ceo_name']['reason'] = ceo_result['reason']
    if 'discrepancy_note' in ceo_result:
        data['ch2_management']['ceo_name']['discrepancy_note'] = ceo_result['discrepancy_note']
    if 'def14a_filing_date' in ceo_result:
        data['ch2_management']['ceo_name']['def14a_filing_date'] = ceo_result['def14a_filing_date']
    if 'def14a_previous_executive' in ceo_result:
        data['ch2_management']['ceo_name']['def14a_previous_executive'] = ceo_result['def14a_previous_executive']
    if 'ai_as_of_date' in ceo_result:
        data['ch2_management']['ceo_name']['ai_as_of_date'] = ceo_result['ai_as_of_date']

    # Extract CEO tenure
    if ceo_name:
        tenure_result = extract_ceo_tenure_with_search(ticker, company_name, ceo_name, market_cap_value, cost_analyzer)
        data['ch2_management']['ceo_name']['tenure_start_date'] = tenure_result.get('start_date')
        data['ch2_management']['ceo_name']['tenure_years'] = tenure_result.get('tenure_years')
        data['ch2_management']['ceo_name']['tenure_source'] = tenure_result.get('source')

    # Extract CEO background
    if ceo_name:
        background_result = extract_ceo_background_with_search(ceo_name, company_name, market_cap_value, cost_analyzer)
        data['ch2_management']['ceo_name']['background']['education'] = background_result.get('education')
        data['ch2_management']['ceo_name']['background']['previous_roles'] = background_result.get('previous_roles', [])
        data['ch2_management']['ceo_name']['background']['notable_achievements'] = background_result.get('notable_achievements')
        data['ch2_management']['ceo_name']['background']['source'] = background_result.get('source')

    # Extract CFO with 3-tier fallback
    cfo_result = get_executive_with_ai_fallback(ticker, cik, market_cap_value, company_name, cost_analyzer, role='CFO')
    cfo_name = cfo_result['name']

    # Populate CFO data
    data['ch2_management']['cfo_name']['value'] = cfo_result['name']
    data['ch2_management']['cfo_name']['source'] = cfo_result['source']
    data['ch2_management']['cfo_name']['extraction_status'] = cfo_result['extraction_status']
    if 'confidence' in cfo_result:
        data['ch2_management']['cfo_name']['confidence'] = cfo_result['confidence']
    if 'warning' in cfo_result:
        data['ch2_management']['cfo_name']['warning'] = cfo_result['warning']
    if 'staleness_warning' in cfo_result:
        data['ch2_management']['cfo_name']['staleness_warning'] = cfo_result['staleness_warning']
    if 'verification_url' in cfo_result:
        data['ch2_management']['cfo_name']['verification_url'] = cfo_result['verification_url']
    if 'reason' in cfo_result:
        data['ch2_management']['cfo_name']['reason'] = cfo_result['reason']
    if 'discrepancy_note' in cfo_result:
        data['ch2_management']['cfo_name']['discrepancy_note'] = cfo_result['discrepancy_note']
    if 'def14a_filing_date' in cfo_result:
        data['ch2_management']['cfo_name']['def14a_filing_date'] = cfo_result['def14a_filing_date']
    if 'def14a_previous_executive' in cfo_result:
        data['ch2_management']['cfo_name']['def14a_previous_executive'] = cfo_result['def14a_previous_executive']
    if 'ai_as_of_date' in cfo_result:
        data['ch2_management']['cfo_name']['ai_as_of_date'] = cfo_result['ai_as_of_date']

    # Extract M&A activity
    if company_name:
        ma_result = extract_ma_activity_with_search(ticker, company_name, market_cap_value, cost_analyzer)
        data['ch2_management']['ma_activity'] = ma_result

    # ========================================================================
    # CHAPTER 3: FINANCIALS
    # ========================================================================

    if av_overview:
        data['ch3_financials']['market_cap']['value'] = av_overview.get('MarketCapitalization')
        data['ch3_financials']['market_cap']['extraction_status'] = 'extracted'

        # Operating Margin: Convert decimal to percentage (Phase 2 fix)
        om_ttm = av_overview.get('OperatingMarginTTM')
        if om_ttm and om_ttm != 'None':
            data['ch3_financials']['operating_margin_current']['value'] = float(om_ttm) * 100
            data['ch3_financials']['operating_margin_current']['extraction_status'] = 'extracted'
            data['ch3_financials']['operating_margin_current']['source'] = 'alphavantage_overview.OperatingMarginTTM'
            data['ch3_financials']['operating_margin_current']['period'] = 'TTM'

        # Net Margin: Convert decimal to percentage
        profit_margin = av_overview.get('ProfitMargin')
        if profit_margin and profit_margin != 'None':
            data['ch3_financials']['net_margin_current']['value'] = float(profit_margin) * 100
            data['ch3_financials']['net_margin_current']['extraction_status'] = 'extracted'
            data['ch3_financials']['net_margin_current']['source'] = 'alphavantage_overview.ProfitMargin'
            data['ch3_financials']['net_margin_current']['period'] = 'TTM'

        # PE Ratio (Task 3.8)
        pe_ratio = av_overview.get('PERatio')
        if pe_ratio and pe_ratio != 'None':
            data['ch3_financials']['pe_ratio']['value'] = float(pe_ratio)
            data['ch3_financials']['pe_ratio']['extraction_status'] = 'extracted'
            data['ch3_financials']['pe_ratio']['source'] = 'alphavantage_overview.PERatio'

    # Extract forward P/E with Gemini search
    if company_name and market_cap_value:
        forward_pe_result = extract_forward_pe_with_search(ticker, company_name, market_cap_value, cost_analyzer)
        data['ch3_financials']['forward_pe_ratio']['value'] = forward_pe_result.get('forward_pe')
        data['ch3_financials']['forward_pe_ratio']['num_analysts'] = forward_pe_result.get('num_analysts')
        data['ch3_financials']['forward_pe_ratio']['source'] = forward_pe_result.get('source')
        data['ch3_financials']['forward_pe_ratio']['extraction_status'] = forward_pe_result.get('extraction_status')
        if 'as_of_date' in forward_pe_result:
            data['ch3_financials']['forward_pe_ratio']['as_of_date'] = forward_pe_result['as_of_date']

    # Extract from XBRL
    if sec_facts:
        # Revenue series - Try multiple tags and pick the one with most recent data
        revenue_candidates = []
        for tag in ['RevenueFromContractWithCustomerExcludingAssessedTax', 'SalesRevenueNet', 'Revenues']:
            series = get_fact_series(sec_facts, tag, 5)
            if series:
                revenue_candidates.append((tag, series))

        # Pick the series with the most recent data (first entry has latest date)
        if revenue_candidates:
            revenue_candidates.sort(key=lambda x: x[1][0]['date'], reverse=True)
            best_tag, revenue_series = revenue_candidates[0]
            data['ch3_financials']['revenue_5y_series']['value'] = revenue_series
            data['ch3_financials']['revenue_5y_series']['extraction_status'] = 'extracted'
            data['ch3_financials']['revenue_5y_series']['source'] = f'sec_xbrl_companyfacts.us-gaap:{best_tag}'

        # Gross Margin from XBRL
        # Try all cost tags and pick the one with data matching the revenue period
        cost_tags = ['CostOfRevenue', 'CostOfGoodsAndServicesSold', 'CostOfGoodsSold']
        latest_revenue = None
        latest_cogs = None
        revenue_end_date = None

        # Get revenue and its end date
        for rev_tag in ['RevenueFromContractWithCustomerExcludingAssessedTax', 'SalesRevenueNet', 'Revenues']:
            rev_data = get_latest_fact_with_date(sec_facts, rev_tag)
            if rev_data:
                latest_revenue, revenue_end_date = rev_data
                break

        # Get cost matching the same period
        if revenue_end_date:
            for cost_tag in cost_tags:
                cost_data = get_fact_for_period(sec_facts, cost_tag, revenue_end_date)
                if cost_data:
                    latest_cogs = cost_data
                    break

        if latest_revenue and latest_cogs and latest_revenue > 0:
            gross_margin = ((latest_revenue - latest_cogs) / latest_revenue) * 100

            # Phase 2: Validate GM plausibility (use broad thresholds only - no sector-specific)
            # Removed tech-specific 60-85% range that incorrectly flagged power semiconductors (NVTS 26.8%)
            gm_implausible = gross_margin > GM_MAX_PLAUSIBLE or gross_margin < GM_MIN_PLAUSIBLE
            gm_range = f"{GM_MIN_PLAUSIBLE}-{GM_MAX_PLAUSIBLE}%"

            data['ch3_financials']['gross_margin_current']['value'] = round(gross_margin, 2)
            data['ch3_financials']['gross_margin_current']['extraction_status'] = 'extracted'
            data['ch3_financials']['gross_margin_current']['source'] = 'calculated.sec_xbrl_10K.(Revenue - CostOfRevenue)/Revenue'
            if revenue_end_date:
                data['ch3_financials']['gross_margin_current']['period_end_date'] = revenue_end_date

            if gm_implausible:
                data['ch3_financials']['gross_margin_current']['reason'] = f'WARNING: GM {gross_margin:.1f}% outside typical range ({gm_range}); likely XBRL tag mismatch. Will override with 10-Q if available.'
                data['ch3_financials']['gross_margin_current']['validation_flag'] = 'implausible'

        # Cash + Marketable Securities
        # PRIORITY 1: Try combined tag first (for mega-caps like MSFT that report total liquidity)
        cash_and_investments = get_latest_fact_value(sec_facts, 'CashCashEquivalentsAndShortTermInvestments')

        if cash_and_investments:
            # Store total liquidity
            data['ch3_financials']['liquidity_total']['value'] = cash_and_investments
            data['ch3_financials']['liquidity_total']['extraction_status'] = 'extracted'
            data['ch3_financials']['liquidity_total']['source'] = 'sec_xbrl.CashCashEquivalentsAndShortTermInvestments'

            # Try to get breakdown for informational purposes
            cash_data = get_latest_fact_with_date(sec_facts, 'CashAndCashEquivalentsAtCarryingValue')
            if not cash_data:
                cash_data = get_latest_fact_with_date(sec_facts, 'CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents')

            short_term_inv_data = get_latest_fact_with_date(sec_facts, 'ShortTermInvestments')

            if cash_data:
                cash, cash_date = cash_data
                data['ch3_financials']['cash_and_equivalents']['value'] = cash
                data['ch3_financials']['cash_and_equivalents']['extraction_status'] = 'extracted'
                data['ch3_financials']['cash_and_equivalents']['source'] = 'sec_xbrl.Cash'
                data['ch3_financials']['cash_and_equivalents']['as_of_date'] = cash_date

            if short_term_inv_data:
                short_term_inv, sti_date = short_term_inv_data
                data['ch3_financials']['marketable_securities_current']['value'] = short_term_inv
                data['ch3_financials']['marketable_securities_current']['extraction_status'] = 'extracted'
                data['ch3_financials']['marketable_securities_current']['source'] = 'sec_xbrl.ShortTermInvestments'
                data['ch3_financials']['marketable_securities_current']['as_of_date'] = sti_date
        else:
            # PRIORITY 2: Try breakdown approach (for companies like NVDA)
            cash_data = get_latest_fact_with_date(sec_facts, 'CashAndCashEquivalentsAtCarryingValue')
            ms_current_data = get_latest_fact_with_date(sec_facts, 'MarketableSecuritiesCurrent')
            ms_noncurrent_data = get_latest_fact_with_date(sec_facts, 'MarketableSecuritiesNoncurrent')
            ms_noncurrent_tag = 'MarketableSecuritiesNoncurrent'
            if not ms_noncurrent_data:
                # Fallback: Try AvailableForSaleSecuritiesNoncurrent (e.g., EXPE)
                ms_noncurrent_data = get_latest_fact_with_date(sec_facts, 'AvailableForSaleSecuritiesNoncurrent')
                ms_noncurrent_tag = 'AvailableForSaleSecuritiesNoncurrent'

            # Store individual components if available
            if cash_data:
                cash, cash_date = cash_data
                data['ch3_financials']['cash_and_equivalents']['value'] = cash
                data['ch3_financials']['cash_and_equivalents']['extraction_status'] = 'extracted'
                data['ch3_financials']['cash_and_equivalents']['source'] = 'sec_xbrl.CashAndCashEquivalentsAtCarryingValue'
                data['ch3_financials']['cash_and_equivalents']['as_of_date'] = cash_date

            if ms_current_data:
                ms_current, ms_current_date = ms_current_data
                data['ch3_financials']['marketable_securities_current']['value'] = ms_current
                data['ch3_financials']['marketable_securities_current']['extraction_status'] = 'extracted'
                data['ch3_financials']['marketable_securities_current']['source'] = 'sec_xbrl.MarketableSecuritiesCurrent'
                data['ch3_financials']['marketable_securities_current']['as_of_date'] = ms_current_date

            if ms_noncurrent_data:
                ms_noncurrent, ms_noncurrent_date = ms_noncurrent_data
                data['ch3_financials']['marketable_securities_noncurrent']['value'] = ms_noncurrent
                data['ch3_financials']['marketable_securities_noncurrent']['extraction_status'] = 'extracted'
                data['ch3_financials']['marketable_securities_noncurrent']['source'] = f'sec_xbrl.{ms_noncurrent_tag}'
                data['ch3_financials']['marketable_securities_noncurrent']['as_of_date'] = ms_noncurrent_date

            # Calculate liquidity_total
            if cash_data or ms_current_data or ms_noncurrent_data:
                cash_val = cash_data[0] if cash_data else 0
                ms_current_val = ms_current_data[0] if ms_current_data else 0
                ms_noncurrent_val = ms_noncurrent_data[0] if ms_noncurrent_data else 0
                total = cash_val + ms_current_val + ms_noncurrent_val
                data['ch3_financials']['liquidity_total']['value'] = total
                data['ch3_financials']['liquidity_total']['extraction_status'] = 'extracted'
                data['ch3_financials']['liquidity_total']['source'] = 'calculated.cash_plus_marketable_securities'

        # Total Debt - Try multiple XBRL tags
        total_debt_data = get_latest_fact_with_date(sec_facts, 'LongTermDebtAndCapitalLeaseObligations')
        if not total_debt_data:
            total_debt_data = get_latest_fact_with_date(sec_facts, 'LongTermDebt')
        if not total_debt_data:
            total_debt_data = get_latest_fact_with_date(sec_facts, 'DebtLongtermAndShorttermCombinedAmount')
        if not total_debt_data:
            # Try to combine current + noncurrent debt
            debt_current_data = get_latest_fact_with_date(sec_facts, 'DebtCurrent')
            debt_noncurrent_data = get_latest_fact_with_date(sec_facts, 'LongTermDebtNoncurrent')
            if not debt_noncurrent_data:
                debt_noncurrent_data = get_latest_fact_with_date(sec_facts, 'LongTermDebtAndCapitalLeaseObligationsNoncurrent')

            if debt_current_data or debt_noncurrent_data:
                debt_current_val = debt_current_data[0] if debt_current_data else 0
                debt_noncurrent_val = debt_noncurrent_data[0] if debt_noncurrent_data else 0
                total_debt = debt_current_val + debt_noncurrent_val
                # Use the most recent date from the components
                debt_date = debt_noncurrent_data[1] if debt_noncurrent_data else (debt_current_data[1] if debt_current_data else None)
                if debt_date:
                    total_debt_data = (total_debt, debt_date)

        if total_debt_data is not None:
            total_debt, debt_date = total_debt_data
            data['ch3_financials']['total_debt']['value'] = total_debt
            data['ch3_financials']['total_debt']['extraction_status'] = 'extracted'
            data['ch3_financials']['total_debt']['source'] = 'sec_xbrl_companyfacts.debt_tags_combined'
            data['ch3_financials']['total_debt']['as_of_date'] = debt_date

            # Check if debt data is stale (>12 months old)
            import datetime as dt
            debt_date_obj = dt.datetime.strptime(debt_date, '%Y-%m-%d')
            months_old = (dt.datetime.now() - debt_date_obj).days / 30.44
            if months_old > 12:
                data['ch3_financials']['total_debt']['warning'] = f'Stale debt data ({months_old:.1f} months old); refresh from latest 10-Q/K recommended'
                log(f"⚠️  Debt data is {months_old:.1f} months old (as of {debt_date})")
        else:
            # Debt not found in XBRL - will try 10-Q fallback if triggered
            # For now, keep as None and will handle after 10-Q attempt
            log("⚠️  Debt not found in XBRL tags - will attempt 10-Q fallback if needed")

    # ========================================================================
    # PHASE 2: 10-Q FALLBACK CHECK
    # ========================================================================

    use_10q_fallback = False
    fallback_reason = None

    # Check if XBRL data is stale (>6 months)
    if data['ch3_financials']['revenue_5y_series']['value']:
        import datetime as dt
        latest_rev_date = data['ch3_financials']['revenue_5y_series']['value'][0]['date']
        latest_date_obj = dt.datetime.strptime(latest_rev_date, '%Y-%m-%d')
        months_old = (dt.datetime.now() - latest_date_obj).days / 30.44

        if months_old > XBRL_STALENESS_THRESHOLD_MONTHS:
            log(f"XBRL data is {months_old:.1f} months old - triggering 10-Q fallback")
            use_10q_fallback = True
            fallback_reason = f"stale_data_{months_old:.1f}_months"

    # Also trigger if GM implausible
    gm_validation_flag = data['ch3_financials']['gross_margin_current'].get('validation_flag')
    if gm_validation_flag == 'implausible':
        log(f"Gross margin {data['ch3_financials']['gross_margin_current']['value']}% is implausible - triggering 10-Q fallback")
        use_10q_fallback = True
        fallback_reason = f"implausible_gm_{data['ch3_financials']['gross_margin_current']['value']}"

    # Also trigger if debt is missing (common for microcaps/spinoffs)
    if data['ch3_financials']['total_debt']['value'] is None:
        log("Debt missing from XBRL - triggering 10-Q fallback")
        use_10q_fallback = True
        fallback_reason = f"missing_debt_xbrl"

    # Execute 10-Q fallback if needed
    if use_10q_fallback:
        log("Extracting fresh financials from latest 10-Q")
        tenq_data = extract_financials_from_10q(cik, cost_analyzer)

        if tenq_data:
            # Update liquidity breakdown from 10-Q
            cash_10q = tenq_data.get('cash', 0) or 0
            ms_current_10q = tenq_data.get('marketable_securities_current', 0) or 0
            ms_noncurrent_10q = tenq_data.get('marketable_securities_noncurrent', 0) or 0
            total_liquidity_10q = cash_10q + ms_current_10q + ms_noncurrent_10q
            as_of_date = tenq_data.get('as_of_date', 'latest')

            if cash_10q > 0:
                data['ch3_financials']['cash_and_equivalents']['value'] = cash_10q
                data['ch3_financials']['cash_and_equivalents']['extraction_status'] = 'extracted'
                data['ch3_financials']['cash_and_equivalents']['source'] = f'sec_10q.balance_sheet.{as_of_date}'
                log(f"Updated cash from 10-Q: ${cash_10q/1e9:.2f}B (as of {as_of_date})")

            if ms_current_10q > 0:
                data['ch3_financials']['marketable_securities_current']['value'] = ms_current_10q
                data['ch3_financials']['marketable_securities_current']['extraction_status'] = 'extracted'
                data['ch3_financials']['marketable_securities_current']['source'] = f'sec_10q.balance_sheet.{as_of_date}'
                log(f"Updated MS (current) from 10-Q: ${ms_current_10q/1e9:.2f}B")

            if ms_noncurrent_10q > 0:
                data['ch3_financials']['marketable_securities_noncurrent']['value'] = ms_noncurrent_10q
                data['ch3_financials']['marketable_securities_noncurrent']['extraction_status'] = 'extracted'
                data['ch3_financials']['marketable_securities_noncurrent']['source'] = f'sec_10q.balance_sheet.{as_of_date}'
                log(f"Updated MS (non-current) from 10-Q: ${ms_noncurrent_10q/1e9:.2f}B")

            if total_liquidity_10q > 0:
                data['ch3_financials']['liquidity_total']['value'] = total_liquidity_10q
                data['ch3_financials']['liquidity_total']['extraction_status'] = 'extracted'
                data['ch3_financials']['liquidity_total']['source'] = f'calculated.cash_plus_marketable_securities.{as_of_date}'
                log(f"Updated total liquidity from 10-Q: ${total_liquidity_10q/1e9:.2f}B")

            # Update debt
            debt_10q = tenq_data.get('total_debt')
            if debt_10q:
                data['ch3_financials']['total_debt']['value'] = debt_10q
                data['ch3_financials']['total_debt']['extraction_status'] = 'extracted'
                data['ch3_financials']['total_debt']['source'] = f'sec_10q.balance_sheet.{tenq_data.get("as_of_date", "latest")}'
                log(f"Updated debt from 10-Q: ${debt_10q/1e9:.1f}B")

            # Update gross margin
            revenue_10q = tenq_data.get('revenue')
            cost_10q = tenq_data.get('cost_of_revenue')
            if revenue_10q and cost_10q and revenue_10q > 0:
                gm_10q = ((revenue_10q - cost_10q) / revenue_10q) * 100
                data['ch3_financials']['gross_margin_current']['value'] = round(gm_10q, 2)
                data['ch3_financials']['gross_margin_current']['extraction_status'] = 'extracted'
                data['ch3_financials']['gross_margin_current']['source'] = f'calculated.sec_10q.{tenq_data.get("period_end_date", "latest")}'
                data['ch3_financials']['gross_margin_current']['reason'] = f'Computed from latest 10-Q (as of {tenq_data.get("period_end_date")})'
                if 'validation_flag' in data['ch3_financials']['gross_margin_current']:
                    del data['ch3_financials']['gross_margin_current']['validation_flag']
                log(f"Updated GM from 10-Q: {gm_10q:.2f}%")

            # Update operating margin
            operating_income_10q = tenq_data.get('operating_income')
            if revenue_10q and operating_income_10q and revenue_10q > 0:
                om_10q = (operating_income_10q / revenue_10q) * 100
                data['ch3_financials']['operating_margin_current']['value'] = round(om_10q, 2)
                data['ch3_financials']['operating_margin_current']['extraction_status'] = 'extracted'
                data['ch3_financials']['operating_margin_current']['source'] = f'calculated.sec_10q.{tenq_data.get("period_end_date", "latest")}'
                log(f"Updated OM from 10-Q: {om_10q:.2f}%")

            # Update net margin
            net_income_10q = tenq_data.get('net_income')
            if revenue_10q and net_income_10q is not None and revenue_10q > 0:
                nm_10q = (net_income_10q / revenue_10q) * 100
                data['ch3_financials']['net_margin_current']['value'] = round(nm_10q, 2)
                data['ch3_financials']['net_margin_current']['extraction_status'] = 'extracted'
                data['ch3_financials']['net_margin_current']['source'] = f'calculated.sec_10q.{tenq_data.get("period_end_date", "latest")}'
                log(f"Updated Net Margin from 10-Q: {nm_10q:.2f}%")
        else:
            log("10-Q fallback failed - continuing with stale XBRL data")

    # ========================================================================
    # POST-EXTRACTION: Handle zero-debt companies
    # ========================================================================

    # If debt is still None after XBRL + 10-Q attempts, assume zero debt
    # (Many early-stage tech companies have no debt)
    if data['ch3_financials']['total_debt']['value'] is None:
        data['ch3_financials']['total_debt']['value'] = 0
        data['ch3_financials']['total_debt']['extraction_status'] = 'extracted'
        data['ch3_financials']['total_debt']['source'] = 'assumed_zero.no_debt_in_xbrl_or_10q'
        data['ch3_financials']['total_debt']['note'] = 'No debt found in XBRL or 10-Q filings; assumed zero debt (common for early-stage companies)'
        log("ℹ️  No debt found in filings - assuming zero debt")

    # ========================================================================
    # ENTERPRISE VALUE CALCULATION (NOT inside 10-Q block!)
    # ========================================================================

    if sec_facts:
        market_cap_value = data['ch3_financials']['market_cap'].get('value')

        # For mega-caps with 10-Q data, use liquidity_total (cash + marketable securities)
        # Otherwise use cash_and_equivalents
        liquidity_total = data['ch3_financials'].get('liquidity_total', {}).get('value')
        cash_value = liquidity_total if liquidity_total else data['ch3_financials']['cash_and_equivalents'].get('value')

        debt_value = data['ch3_financials']['total_debt'].get('value')

        log(f"[EV] Checking components: MC={market_cap_value}, Liquidity={cash_value}, Debt={debt_value}")

        if market_cap_value and cash_value is not None and debt_value is not None:
            try:
                enterprise_value = float(market_cap_value) + float(debt_value) - float(cash_value)
                log(f"Computed EV: ${enterprise_value/1e9:.2f}B = MC ${float(market_cap_value)/1e9:.2f}B + Debt ${float(debt_value)/1e9:.2f}B - Liquidity ${float(cash_value)/1e9:.2f}B")

                data['ch3_financials']['enterprise_value'] = {
                    'value': round(enterprise_value, 0),
                    'source': 'calculated.market_cap_plus_debt_minus_liquidity',
                    'unit': 'USD',
                    'extraction_status': 'extracted'
                }
            except (ValueError, TypeError) as e:
                log(f"ERROR computing EV: {e}")
                data['ch3_financials']['enterprise_value'] = {
                    'value': None,
                    'extraction_status': 'broken',
                    'reason': f'Invalid values: {str(e)}'
                }
        else:
            log(f"EV calc skipped - missing components")
            data['ch3_financials']['enterprise_value'] = {
                'value': None,
                'extraction_status': 'broken',
                'reason': f'Missing components: market_cap={market_cap_value is not None}, debt={debt_value is not None}, liquidity={cash_value is not None}'
            }

    # ========================================================================
    # DERIVED FINANCIAL CALCULATIONS (Tasks 3.1, 3.5, etc.)
    # ========================================================================

    # Task 3.1: Revenue Growth 5-Year CAGR
    revenue_series = data['ch3_financials']['revenue_5y_series'].get('value')
    if revenue_series and len(revenue_series) >= 2:
        # Check time-series continuity (flag gaps > 1 year)
        dates_sorted = [entry['date'] for entry in revenue_series]
        has_gap = False
        for i in range(len(dates_sorted) - 1):
            from datetime import datetime as dt
            date1 = dt.strptime(dates_sorted[i], '%Y-%m-%d')
            date2 = dt.strptime(dates_sorted[i+1], '%Y-%m-%d')
            years_diff = abs((date1 - date2).days / 365.25)
            if years_diff > 1.5:  # Gap > 18 months
                has_gap = True
                log(f"⚠️  Revenue series has gap: {dates_sorted[i+1]} → {dates_sorted[i]} ({years_diff:.1f} years)")

        # Series is sorted newest to oldest, so reverse for CAGR calc
        oldest_revenue = revenue_series[-1]['value']
        newest_revenue = revenue_series[0]['value']
        num_years = len(revenue_series) - 1

        if oldest_revenue > 0 and num_years > 0:
            revenue_cagr = (pow(newest_revenue / oldest_revenue, 1 / num_years) - 1) * 100
            data['ch3_financials']['revenue_growth_5y_cagr']['value'] = round(revenue_cagr, 2)
            data['ch3_financials']['revenue_growth_5y_cagr']['extraction_status'] = 'extracted'
            data['ch3_financials']['revenue_growth_5y_cagr']['source'] = 'calculated.from_revenue_series'
            if has_gap:
                data['ch3_financials']['revenue_growth_5y_cagr']['warning'] = 'Time series has gaps; CAGR may be distorted'
            log(f"Calculated Revenue 5Y CAGR: {revenue_cagr:.2f}%{' (with gaps)' if has_gap else ''}")

    # Task 1.6: Margin Trends (5-Year Gross & Operating Margins)
    if sec_facts and revenue_series:
        # Extract gross margin 5Y series
        cost_series = get_fact_series(sec_facts, 'CostOfRevenue', 5)
        if not cost_series:
            cost_series = get_fact_series(sec_facts, 'CostOfGoodsAndServicesSold', 5)

        if cost_series:
            gross_margin_series = []
            for rev_entry in revenue_series:
                rev_date = rev_entry['date']
                rev_value = rev_entry['value']
                cost_match = next((c for c in cost_series if c['date'] == rev_date), None)
                if cost_match and rev_value > 0:
                    gm = ((rev_value - cost_match['value']) / rev_value) * 100
                    gross_margin_series.append({
                        'date': rev_date,
                        'gross_margin': round(gm, 2)
                    })

            if gross_margin_series and len(gross_margin_series) >= 2:
                data['ch1_business']['gross_margin_5y_trend'] = {
                    'value': gross_margin_series,
                    'source': 'calculated.from_revenue_and_cogs_series',
                    'unit': 'percentage',
                    'extraction_status': 'extracted'
                }

                # Calculate margin expansion/contraction
                oldest_gm = gross_margin_series[-1]['gross_margin']
                newest_gm = gross_margin_series[0]['gross_margin']
                gm_change = newest_gm - oldest_gm
                data['ch1_business']['gross_margin_trend_direction'] = {
                    'value': round(gm_change, 2),
                    'source': 'calculated.gm_change_5y',
                    'unit': 'percentage_points',
                    'extraction_status': 'extracted',
                    'interpretation': 'Positive = expanding, Negative = contracting'
                }
                log(f"Calculated Gross Margin trend: {gm_change:+.2f} pp over 5Y")

        # Extract operating margin 5Y series
        operating_income_series = get_fact_series(sec_facts, 'OperatingIncomeLoss', 5)
        if operating_income_series:
            operating_margin_series = []
            for rev_entry in revenue_series:
                rev_date = rev_entry['date']
                rev_value = rev_entry['value']
                oi_match = next((o for o in operating_income_series if o['date'] == rev_date), None)
                if oi_match and rev_value > 0:
                    om = (oi_match['value'] / rev_value) * 100
                    operating_margin_series.append({
                        'date': rev_date,
                        'operating_margin': round(om, 2)
                    })

            if operating_margin_series and len(operating_margin_series) >= 2:
                data['ch1_business']['operating_margin_5y_trend'] = {
                    'value': operating_margin_series,
                    'source': 'calculated.from_revenue_and_oi_series',
                    'unit': 'percentage',
                    'extraction_status': 'extracted'
                }

                # Calculate margin expansion/contraction
                oldest_om = operating_margin_series[-1]['operating_margin']
                newest_om = operating_margin_series[0]['operating_margin']
                om_change = newest_om - oldest_om
                data['ch1_business']['operating_margin_trend_direction'] = {
                    'value': round(om_change, 2),
                    'source': 'calculated.om_change_5y',
                    'unit': 'percentage_points',
                    'extraction_status': 'extracted',
                    'interpretation': 'Positive = expanding, Negative = contracting'
                }
                log(f"Calculated Operating Margin trend: {om_change:+.2f} pp over 5Y")

    # Task 3.5: Current Ratio
    if sec_facts:
        # Extract total equity for ROIC and Debt-to-Equity calculations
        total_equity = get_latest_fact_value(sec_facts, 'StockholdersEquity')

        current_assets = get_latest_fact_value(sec_facts, 'AssetsCurrent')
        current_liabilities = get_latest_fact_value(sec_facts, 'LiabilitiesCurrent')

        if current_assets and current_liabilities and current_liabilities > 0:
            current_ratio = current_assets / current_liabilities
            data['ch3_financials']['current_ratio']['value'] = round(current_ratio, 2)
            data['ch3_financials']['current_ratio']['extraction_status'] = 'extracted'
            data['ch3_financials']['current_ratio']['source'] = 'calculated.AssetsCurrent / LiabilitiesCurrent'
            log(f"Calculated Current Ratio: {current_ratio:.2f}")

        # Task 3.4: Fix Debt-to-Equity ratio
        total_debt_value = data['ch3_financials']['total_debt'].get('value')

        if total_equity and total_debt_value and total_equity > 0:
            debt_to_equity = float(total_debt_value) / total_equity
            data['ch3_financials']['debt_to_equity']['value'] = round(debt_to_equity, 2)
            data['ch3_financials']['debt_to_equity']['extraction_status'] = 'extracted'
            data['ch3_financials']['debt_to_equity']['source'] = 'calculated.total_debt / StockholdersEquity'
            log(f"Calculated Debt-to-Equity: {debt_to_equity:.2f}")

        # Additional Financial Ratios: ROA, ROE, Quick Ratio, Book Value per Share
        # ROA (Return on Assets) = Net Income / Total Assets
        total_assets = get_latest_fact_value(sec_facts, 'Assets')
        net_income_current = get_latest_fact_value(sec_facts, 'NetIncomeLoss')

        if total_assets and net_income_current and total_assets > 0:
            roa = (net_income_current / total_assets) * 100
            data['ch3_financials']['roa'] = {
                'value': round(roa, 2),
                'source': 'calculated.NetIncomeLoss / Assets',
                'unit': 'percentage',
                'extraction_status': 'extracted'
            }
            log(f"Calculated ROA: {roa:.2f}%")

        # ROE (Return on Equity) = Net Income / Shareholders' Equity
        if total_equity and net_income_current and total_equity > 0:
            roe = (net_income_current / total_equity) * 100
            data['ch3_financials']['roe'] = {
                'value': round(roe, 2),
                'source': 'calculated.NetIncomeLoss / StockholdersEquity',
                'unit': 'percentage',
                'extraction_status': 'extracted'
            }
            log(f"Calculated ROE: {roe:.2f}%")

        # Quick Ratio (Acid Test) = (Current Assets - Inventory) / Current Liabilities
        if current_assets and current_liabilities and current_liabilities > 0:
            inventory = get_latest_fact_value(sec_facts, 'InventoryNet') or 0
            quick_ratio = (current_assets - inventory) / current_liabilities
            data['ch3_financials']['quick_ratio'] = {
                'value': round(quick_ratio, 2),
                'source': 'calculated.(AssetsCurrent - InventoryNet) / LiabilitiesCurrent',
                'unit': 'ratio',
                'extraction_status': 'extracted'
            }
            log(f"Calculated Quick Ratio: {quick_ratio:.2f}")

        # Book Value per Share = Shareholders' Equity / Shares Outstanding
        shares_outstanding_bvps = get_latest_fact_value(sec_facts, 'WeightedAverageNumberOfSharesOutstandingBasic')
        if not shares_outstanding_bvps:
            shares_outstanding_bvps = get_latest_fact_value(sec_facts, 'CommonStockSharesOutstanding')

        if total_equity and shares_outstanding_bvps and shares_outstanding_bvps > 0:
            book_value_per_share = total_equity / shares_outstanding_bvps
            data['ch3_financials']['book_value_per_share'] = {
                'value': round(book_value_per_share, 2),
                'source': 'calculated.StockholdersEquity / SharesOutstanding',
                'unit': 'USD_per_share',
                'extraction_status': 'extracted'
            }
            log(f"Calculated Book Value per Share: ${book_value_per_share:.2f}")
            # Note: P/B ratio calculated later after current_price is fetched

        # Asset Turnover = Revenue / Average Total Assets
        # Using average of beginning and ending assets for the period
        # Try modern tag first (post-2018), then fall back to legacy Revenues tag
        revenue_latest = get_latest_fact_value(sec_facts, 'RevenueFromContractWithCustomerExcludingAssessedTax')
        if not revenue_latest:
            revenue_latest = get_latest_fact_value(sec_facts, 'Revenues')

        # Get asset series to calculate average
        assets_series = get_fact_series(sec_facts, 'Assets', 2)

        if revenue_latest and assets_series and len(assets_series) >= 2:
            # Use average of most recent 2 periods (beginning and ending)
            avg_assets = (assets_series[0]['value'] + assets_series[1]['value']) / 2
            asset_turnover = revenue_latest / avg_assets
            data['ch3_financials']['asset_turnover'] = {
                'value': round(asset_turnover, 2),
                'source': 'calculated.Revenue / AverageAssets',
                'unit': 'ratio',
                'extraction_status': 'extracted',
                'notes': 'Uses average of beginning and ending period assets'
            }
            log(f"Calculated Asset Turnover: {asset_turnover:.2f}x (using avg assets ${avg_assets/1e9:.1f}B)")
        elif revenue_latest and total_assets and total_assets > 0:
            # Fallback to point-in-time if asset series not available
            asset_turnover = revenue_latest / total_assets
            data['ch3_financials']['asset_turnover'] = {
                'value': round(asset_turnover, 2),
                'source': 'calculated.Revenue / Assets',
                'unit': 'ratio',
                'extraction_status': 'extracted',
                'notes': 'Uses point-in-time assets (series unavailable)'
            }
            log(f"Calculated Asset Turnover: {asset_turnover:.2f}x (point-in-time)")

        # Working Capital = Current Assets - Current Liabilities
        if current_assets and current_liabilities:
            working_capital = current_assets - current_liabilities
            data['ch3_financials']['working_capital'] = {
                'value': working_capital,
                'source': 'calculated.AssetsCurrent - LiabilitiesCurrent',
                'unit': 'USD',
                'extraction_status': 'extracted'
            }
            log(f"Calculated Working Capital: ${working_capital:,.0f}")

        # Interest Coverage Ratio = EBIT / Interest Expense
        # EBIT = Net Income + Interest Expense + Income Tax Expense
        interest_expense_current = get_latest_fact_value(sec_facts, 'InterestExpense')
        income_tax_expense = get_latest_fact_value(sec_facts, 'IncomeTaxExpenseBenefit')

        if net_income_current and interest_expense_current and interest_expense_current > 0:
            # Calculate EBIT
            ebit = net_income_current
            if interest_expense_current:
                ebit += interest_expense_current
            if income_tax_expense:
                ebit += income_tax_expense

            # Only compute ratio if EBIT is positive; otherwise report as NM
            if ebit > 0:
                interest_coverage = ebit / interest_expense_current
                data['ch3_financials']['interest_coverage_ratio'] = {
                    'value': round(interest_coverage, 2),
                    'source': 'calculated.EBIT / InterestExpense',
                    'unit': 'ratio',
                    'extraction_status': 'extracted',
                    'interpretation': '>2.5 is healthy, <1.5 indicates financial stress'
                }
                log(f"Calculated Interest Coverage: {interest_coverage:.2f}x")
            else:
                data['ch3_financials']['interest_coverage_ratio'] = {
                    'value': None,
                    'source': 'calculated.EBIT / InterestExpense',
                    'unit': 'ratio',
                    'extraction_status': 'not_meaningful',
                    'reason': f'NM (negative EBIT: ${ebit:,.0f})',
                    'interpretation': 'Company has negative EBIT; cannot service debt from operations'
                }
                log(f"Interest Coverage: NM (negative EBIT: ${ebit:,.0f})")

        # Task 3.2: Free Cash Flow 5-Year Series
        ocf_series = get_fact_series(sec_facts, 'NetCashProvidedByUsedInOperatingActivities', 5)
        capex_series = get_fact_series(sec_facts, 'PaymentsToAcquirePropertyPlantAndEquipment', 5)
        if not capex_series:
            # Fallback: Some companies use PaymentsToAcquireProductiveAssets (e.g., FTNT)
            capex_series = get_fact_series(sec_facts, 'PaymentsToAcquireProductiveAssets', 5)

        if ocf_series and capex_series:
            fcf_series = []
            # Match by date
            for ocf_entry in ocf_series:
                ocf_date = ocf_entry['date']
                ocf_value = ocf_entry['value']

                # Find matching CapEx entry
                capex_match = next((c for c in capex_series if c['date'] == ocf_date), None)
                if capex_match:
                    # CapEx is typically reported as positive in XBRL but represents cash outflow
                    # FCF = OCF - CapEx
                    fcf_value = ocf_value - abs(capex_match['value'])
                    fcf_series.append({
                        'date': ocf_date,
                        'value': fcf_value
                    })

            if fcf_series:
                data['ch3_financials']['fcf_5y_series']['value'] = fcf_series
                data['ch3_financials']['fcf_5y_series']['extraction_status'] = 'extracted'
                data['ch3_financials']['fcf_5y_series']['source'] = 'calculated.operating_cf_minus_capex'
                log(f"Calculated FCF 5Y series: {len(fcf_series)} periods")

                # Cash Runway Analysis (for negative-FCF companies)
                cash_for_runway = data['ch3_financials'].get('liquidity_total', {}).get('value') or data['ch3_financials'].get('cash_and_equivalents', {}).get('value')
                if fcf_series and cash_for_runway:
                    fcf_latest = fcf_series[0].get('value')
                    if fcf_latest < 0:  # Negative FCF = cash burn
                        quarterly_burn = abs(fcf_latest)
                        runway_years = float(cash_for_runway) / quarterly_burn
                        runway_months = runway_years * 12

                        # Calculate sensitivity scenarios (±15% burn rate)
                        burn_low = quarterly_burn * 0.85  # 15% lower burn (optimistic)
                        burn_high = quarterly_burn * 1.15  # 15% higher burn (pessimistic)
                        runway_optimistic = (float(cash_for_runway) / burn_low) * 12
                        runway_pessimistic = (float(cash_for_runway) / burn_high) * 12

                        data['ch3_financials']['cash_runway_months'] = {
                            'value': round(runway_months, 1),
                            'source': 'calculated.cash / abs(fcf_ttm)',
                            'unit': 'months',
                            'extraction_status': 'extracted',
                            'interpretation': f'Months of runway at current burn rate (${quarterly_burn:,.0f}/year)',
                            'cash_balance': float(cash_for_runway),
                            'annual_burn': quarterly_burn,
                            'sensitivity_analysis': {
                                'base_case': round(runway_months, 1),
                                'optimistic_case': round(runway_optimistic, 1),
                                'pessimistic_case': round(runway_pessimistic, 1),
                                'optimistic_burn': round(burn_low, 0),
                                'pessimistic_burn': round(burn_high, 0),
                                'note': '±15% burn rate scenarios'
                            }
                        }
                        log(f"Cash Runway: {runway_months:.1f} months base (Optimistic: {runway_optimistic:.1f}, Pessimistic: {runway_pessimistic:.1f})")
                        log(f"  Cash: ${cash_for_runway:,.0f}, Base Burn: ${quarterly_burn:,.0f}/yr")

                # Enhancement: FCF per Share (latest FCF / shares outstanding)
                shares_for_fcf = get_latest_fact_value(sec_facts, 'WeightedAverageNumberOfSharesOutstandingBasic')
                if not shares_for_fcf:
                    shares_for_fcf = get_latest_fact_value(sec_facts, 'CommonStockSharesOutstanding')

                if shares_for_fcf and len(fcf_series) > 0:
                    latest_fcf = fcf_series[0]['value']
                    fcf_per_share = latest_fcf / shares_for_fcf
                    data['ch3_financials']['fcf_per_share'] = {
                        'value': round(fcf_per_share, 2),
                        'source': 'calculated.fcf / shares_outstanding',
                        'unit': 'USD_per_share',
                        'extraction_status': 'extracted'
                    }
                    log(f"Calculated FCF per Share: ${fcf_per_share:.2f}")

        # Tasks 2.10-2.11: ROIC Calculation
        # ROIC = NOPAT / Invested Capital
        # NOPAT = Net Income + Interest Expense × (1 - Tax Rate)
        # Invested Capital = Total Debt + Total Equity - Cash
        # (total_equity already extracted at top of this if sec_facts block)

        net_income_series = get_fact_series(sec_facts, 'NetIncomeLoss', 5)
        interest_expense_series = get_fact_series(sec_facts, 'InterestExpense', 5)

        if net_income_series and total_equity and total_debt_value:
            roic_series = []
            cash_value_for_roic = data['ch3_financials']['cash_and_equivalents'].get('value', 0) or 0

            for ni_entry in net_income_series:
                ni_date = ni_entry['date']
                net_income = ni_entry['value']

                # Find matching interest expense (if available)
                interest_match = next((i for i in interest_expense_series if i['date'] == ni_date), None) if interest_expense_series else None
                interest_expense = interest_match['value'] if interest_match else 0

                # Simplified NOPAT (assume 21% tax rate if not available)
                tax_rate = 0.21
                nopat = net_income + (interest_expense * (1 - tax_rate))

                # Invested Capital (using current balance sheet values - limitation for historical)
                invested_capital = float(total_debt_value) + total_equity - cash_value_for_roic

                if invested_capital > 0:
                    roic = (nopat / invested_capital) * 100
                    roic_series.append({
                        'date': ni_date,
                        'roic': round(roic, 2)
                    })

            if roic_series:
                # Task 2.10: Current ROIC (most recent)
                data['ch2_management']['roic_current']['value'] = roic_series[0]['roic']
                data['ch2_management']['roic_current']['extraction_status'] = 'extracted'
                data['ch2_management']['roic_current']['source'] = 'calculated.nopat / invested_capital'
                log(f"Calculated Current ROIC: {roic_series[0]['roic']:.2f}%")

                # Task 2.11: 5-Year Average ROIC
                avg_roic = sum(r['roic'] for r in roic_series) / len(roic_series)
                data['ch2_management']['roic_5y_avg']['value'] = round(avg_roic, 2)
                data['ch2_management']['roic_5y_avg']['extraction_status'] = 'extracted'
                data['ch2_management']['roic_5y_avg']['source'] = 'calculated.5y_average_roic'
                log(f"Calculated 5Y Avg ROIC: {avg_roic:.2f}%")

        # Tasks 3.6-3.7: Dividend History and Growth
        dividend_series = get_fact_series(sec_facts, 'PaymentsOfDividends', 5)

        if dividend_series and len(dividend_series) >= 2:
            # Dividends are cash outflows, stored as positive in XBRL
            # Convert to absolute values and create series
            div_series = []
            for div_entry in dividend_series:
                # Get shares outstanding for the same period to calculate per-share
                shares = get_fact_for_period(sec_facts, 'WeightedAverageNumberOfSharesOutstandingBasic', div_entry['date'])
                if shares and shares > 0:
                    div_per_share = abs(div_entry['value']) / shares
                    div_series.append({
                        'date': div_entry['date'],
                        'value': round(div_per_share, 2),
                        'total': abs(div_entry['value'])
                    })

            if div_series:
                # Task 3.6: Dividend per share history
                data['ch3_financials']['dividend_per_share_5y'] = {
                    'value': div_series,
                    'source': 'calculated.PaymentsOfDividends / SharesOutstanding',
                    'unit': 'USD_per_share',
                    'extraction_status': 'extracted',
                    'note': '⚠️ XBRL PaymentsOfDividends may include preferred dividends or special distributions. Verify if company pays regular common stock dividends.'
                }
                log(f"Calculated Dividend per share 5Y series: {len(div_series)} periods")

                # Task 3.7: Dividend growth rate (CAGR)
                if len(div_series) >= 2:
                    oldest_div = div_series[-1]['value']
                    newest_div = div_series[0]['value']
                    num_years = len(div_series) - 1

                    if oldest_div > 0 and newest_div > 0:
                        div_cagr = (pow(newest_div / oldest_div, 1 / num_years) - 1) * 100
                        data['ch3_financials']['dividend_growth_5y_cagr'] = {
                            'value': round(div_cagr, 2),
                            'source': 'calculated.from_dividend_series',
                            'unit': 'percentage',
                            'extraction_status': 'extracted'
                        }
                        log(f"Calculated Dividend 5Y CAGR: {div_cagr:.2f}%")

                # Enhancement: Calculate Dividend Yield (annual dividend / current price)
                # Note: Current price fetched later in Ch4, so we'll calculate yield there

        # Task 2.8: Share Buyback History
        buyback_series = get_fact_series(sec_facts, 'PaymentsForRepurchaseOfCommonStock', 5)

        if buyback_series:
            # Store buyback history (cash outflows for buybacks)
            buyback_data = []
            for bb_entry in buyback_series:
                buyback_data.append({
                    'date': bb_entry['date'],
                    'value': abs(bb_entry['value'])  # Make positive for clarity
                })

            data['ch2_management']['share_buyback_5y'] = {
                'value': buyback_data,
                'source': 'sec_xbrl.PaymentsForRepurchaseOfCommonStock',
                'unit': 'USD',
                'extraction_status': 'extracted'
            }
            log(f"Extracted share buyback 5Y series: {len(buyback_data)} periods")

        # Task 2.9: Dividend History (total payments already captured above)
        if dividend_series:
            div_total_data = []
            for div_entry in dividend_series:
                div_total_data.append({
                    'date': div_entry['date'],
                    'value': abs(div_entry['value'])
                })

            data['ch2_management']['dividend_paid_5y'] = {
                'value': div_total_data,
                'source': 'sec_xbrl.PaymentsOfDividends',
                'unit': 'USD',
                'extraction_status': 'extracted'
            }
            log(f"Extracted dividend payment 5Y series: {len(div_total_data)} periods")

        # Task 3.3: Earnings Consistency (Coefficient of Variation)
        if net_income_series and len(net_income_series) >= 3:
            # Calculate mean and standard deviation
            earnings_values = [e['value'] for e in net_income_series]
            mean_earnings = sum(earnings_values) / len(earnings_values)

            if mean_earnings != 0:
                variance = sum((x - mean_earnings) ** 2 for x in earnings_values) / len(earnings_values)
                std_dev = variance ** 0.5
                coeff_variation = (std_dev / abs(mean_earnings)) * 100

                data['ch3_financials']['earnings_consistency_cv'] = {
                    'value': round(coeff_variation, 2),
                    'source': 'calculated.coefficient_of_variation_net_income',
                    'unit': 'percentage',
                    'extraction_status': 'extracted',
                    'interpretation': 'Lower is better (more consistent)'
                }
                log(f"Calculated Earnings Consistency CV: {coeff_variation:.2f}% (lower = more consistent)")

        # Task 2.6: CapEx as % of Revenue
        capex_series = get_fact_series(sec_facts, 'PaymentsToAcquirePropertyPlantAndEquipment', 5)
        if not capex_series:
            # Fallback: Some companies use PaymentsToAcquireProductiveAssets (e.g., FTNT)
            capex_series = get_fact_series(sec_facts, 'PaymentsToAcquireProductiveAssets', 5)
        revenue_series_for_capex = data['ch3_financials']['revenue_5y_series'].get('value')

        if capex_series and revenue_series_for_capex:
            capex_pct_series = []
            for capex_entry in capex_series:
                # Find matching revenue
                revenue_match = next((r for r in revenue_series_for_capex if r['date'] == capex_entry['date']), None)
                if revenue_match and revenue_match['value'] > 0:
                    capex_pct = (abs(capex_entry['value']) / revenue_match['value']) * 100
                    capex_pct_series.append({
                        'date': capex_entry['date'],
                        'capex_pct_revenue': round(capex_pct, 2),
                        'capex_amount': abs(capex_entry['value']),
                        'revenue': revenue_match['value']
                    })

            if capex_pct_series:
                # Store the series
                data['ch2_management']['capex_pct_revenue_5y'] = {
                    'value': capex_pct_series,
                    'source': 'calculated.capex / revenue',
                    'unit': 'percentage',
                    'extraction_status': 'extracted'
                }

                # Calculate average
                avg_capex_pct = sum(c['capex_pct_revenue'] for c in capex_pct_series) / len(capex_pct_series)
                data['ch2_management']['capex_pct_revenue_avg'] = {
                    'value': round(avg_capex_pct, 2),
                    'source': 'calculated.average_capex_pct_revenue',
                    'unit': 'percentage',
                    'extraction_status': 'extracted'
                }
                log(f"Calculated CapEx % Revenue (5Y avg): {avg_capex_pct:.2f}%")

        # Tasks 3.9-3.12: DCF Model Implementation
        fcf_series_for_dcf = data['ch3_financials']['fcf_5y_series'].get('value')
        revenue_series_for_growth = data['ch3_financials']['revenue_5y_series'].get('value')
        shares_outstanding = get_latest_fact_value(sec_facts, 'WeightedAverageNumberOfSharesOutstandingBasic')

        if fcf_series_for_dcf and len(fcf_series_for_dcf) >= 2 and shares_outstanding and shares_outstanding > 0:
            # Get base FCF (most recent year)
            base_fcf = fcf_series_for_dcf[0]['value']

            # GUARD CLAUSE: DCF not applicable if base FCF is negative
            if base_fcf <= 0:
                log(f"⚠️  DCF skipped - negative base FCF (${base_fcf:,.0f}). Company must reach FCF breakeven first.")
                data['ch3_financials']['dcf_fair_value'] = {
                    'value': None,
                    'source': 'calculated.dcf_model',
                    'unit': 'USD_per_share',
                    'extraction_status': 'not_applicable',
                    'reason': f'DCF not meaningful with negative base FCF (${base_fcf:,.0f}). Company must reach FCF breakeven before DCF valuation is appropriate.'
                }
                data['ch3_financials']['dcf_assumptions'] = {
                    'growth_rate': None,
                    'discount_rate': None,
                    'terminal_growth': None,
                    'base_fcf': base_fcf,
                    'shares_outstanding': shares_outstanding,
                    'source': 'n/a',
                    'extraction_status': 'not_applicable',
                    'reason': 'Negative base FCF'
                }
            else:
                # Task 3.11: Determine growth rate from historical revenue CAGR
                revenue_cagr_value = data['ch3_financials']['revenue_growth_5y_cagr'].get('value')
                if revenue_cagr_value:
                    # Use historical revenue CAGR, capped at realistic limits (max 15%, min 0%)
                    # Per feedback: cap at min(historical_cagr, 15%) to avoid unrealistic projections
                    growth_rate = max(0, min(revenue_cagr_value / 100, 0.15))
                else:
                    growth_rate = 0.10  # Default 10% if no historical data

                # Task 3.12: Determine discount rate (simplified WACC)
                # For simplicity, use 10% default (approximates WACC for many companies)
                # A full WACC would require: risk-free rate, beta, equity risk premium, cost of debt
                discount_rate = 0.10
                terminal_growth = 0.03  # Long-term GDP growth assumption

                # Task 3.9-3.10: DCF Calculation (2-stage model)
                # Stage 1: High growth for 5 years
                # Stage 2: Terminal value with perpetual growth

                pv_fcf_stage1 = 0
                fcf_projections = []

                for year in range(1, 6):  # Years 1-5
                    projected_fcf = base_fcf * ((1 + growth_rate) ** year)
                    pv_fcf = projected_fcf / ((1 + discount_rate) ** year)
                    pv_fcf_stage1 += pv_fcf
                    fcf_projections.append({
                        'year': year,
                        'fcf': round(projected_fcf, 0),
                        'pv': round(pv_fcf, 0)
                    })

                # Terminal value: FCF_year5 × (1 + terminal_growth) / (discount_rate - terminal_growth)
                fcf_year5 = base_fcf * ((1 + growth_rate) ** 5)
                terminal_value = fcf_year5 * (1 + terminal_growth) / (discount_rate - terminal_growth)
                pv_terminal_value = terminal_value / ((1 + discount_rate) ** 5)

                # Enterprise Value = PV of Stage 1 FCFs + PV of Terminal Value
                enterprise_value_dcf = pv_fcf_stage1 + pv_terminal_value

                # Equity Value = EV - Net Debt
                net_debt = 0
                debt_value_dcf = data['ch3_financials']['total_debt'].get('value', 0) or 0
                cash_value_dcf = data['ch3_financials'].get('liquidity_total', {}).get('value') or data['ch3_financials']['cash_and_equivalents'].get('value', 0) or 0
                net_debt = float(debt_value_dcf) - float(cash_value_dcf)

                equity_value = enterprise_value_dcf - net_debt

                # Fair value per share
                fair_value_per_share = equity_value / shares_outstanding

                # Store DCF results
                data['ch3_financials']['dcf_fair_value'] = {
                    'value': round(fair_value_per_share, 2),
                    'source': 'calculated.dcf_model',
                    'unit': 'USD_per_share',
                    'extraction_status': 'extracted'
                }

                data['ch3_financials']['dcf_assumptions'] = {
                    'growth_rate': round(growth_rate * 100, 2),
                    'discount_rate': round(discount_rate * 100, 2),
                    'terminal_growth': round(terminal_growth * 100, 2),
                    'base_fcf': base_fcf,
                    'shares_outstanding': shares_outstanding,
                    'source': 'calculated.from_historical_or_default',
                    'extraction_status': 'extracted'
                }

                data['ch3_financials']['dcf_valuation_detail'] = {
                    'fcf_projections': fcf_projections,
                    'pv_fcf_stage1': round(pv_fcf_stage1, 0),
                    'terminal_value': round(terminal_value, 0),
                    'pv_terminal_value': round(pv_terminal_value, 0),
                    'enterprise_value': round(enterprise_value_dcf, 0),
                    'net_debt': round(net_debt, 0),
                    'equity_value': round(equity_value, 0),
                    'source': 'calculated.dcf_model',
                    'extraction_status': 'extracted'
                }

                log(f"Calculated DCF Fair Value: ${fair_value_per_share:.2f}/share (growth: {growth_rate*100:.1f}%, discount: {discount_rate*100:.1f}%)")

                # Calculate upside/downside vs current price (use the price variable from top-level fetch)
                if price:
                    upside_pct = ((fair_value_per_share - float(price)) / float(price)) * 100
                    data['ch3_financials']['dcf_upside_downside'] = {
                        'value': round(upside_pct, 2),
                        'source': 'calculated.fair_value_vs_current_price',
                        'unit': 'percentage',
                        'extraction_status': 'extracted',
                        'interpretation': 'Positive = undervalued, Negative = overvalued'
                    }
                    log(f"DCF Upside/Downside: {upside_pct:+.1f}%")

    # Task 16: Peer Valuation Multiples (EV/Sales, EV/GP)
    competitors_list = data['ch1_business'].get('key_competitors', {}).get('competitors', [])
    market_cap_for_peers = data['ch1_business'].get('market_cap', {}).get('value')
    if competitors_list and market_cap_for_peers:
        peer_comps = extract_peer_multiples_with_alphavantage(ticker, company_name, competitors_list, market_cap_for_peers)
        data['ch3_financials']['peer_valuation_multiples'] = peer_comps
    else:
        data['ch3_financials']['peer_valuation_multiples'] = {
            'peers': [],
            'source': 'not_extracted',
            'extraction_status': 'skipped',
            'reason': 'No competitors or market cap available'
        }

    # ========================================================================
    # CHAPTER 4: MARKET SENTIMENT
    # ========================================================================

    # Get market cap and company name for Gemini extractions
    market_cap_ch4 = None
    if av_overview:
        market_cap_str = av_overview.get('MarketCapitalization')
        if market_cap_str and market_cap_str != 'None':
            try:
                market_cap_ch4 = float(market_cap_str)
            except:
                pass

    company_name_ch4 = data['ch1_business']['company_name'].get('value')

    if price:
        data['ch4_market_sentiment']['current_price']['value'] = price
        data['ch4_market_sentiment']['current_price']['extraction_status'] = 'extracted'

        data['ch4_market_sentiment']['price_date']['value'] = price_date
        data['ch4_market_sentiment']['price_date']['extraction_status'] = 'extracted'

        # Now that we have price, calculate P/B ratio if we have book value
        book_value_per_share = data['ch3_financials'].get('book_value_per_share', {}).get('value')
        if book_value_per_share and book_value_per_share > 0:
            pb_ratio = float(price) / book_value_per_share
            data['ch3_financials']['pb_ratio'] = {
                'value': round(pb_ratio, 2),
                'source': 'calculated.current_price / book_value_per_share',
                'unit': 'ratio',
                'extraction_status': 'extracted'
            }
            log(f"Calculated Price-to-Book Ratio: {pb_ratio:.2f}")

        # Enhancement: Dividend Yield (annual dividend per share / current price)
        div_series = data['ch3_financials'].get('dividend_per_share_5y', {}).get('value')
        if div_series and len(div_series) > 0 and price:
            latest_annual_dividend = div_series[0].get('value', 0)
            if latest_annual_dividend > 0:
                dividend_yield = (latest_annual_dividend / float(price)) * 100
                data['ch3_financials']['dividend_yield'] = {
                    'value': round(dividend_yield, 2),
                    'source': 'calculated.annual_dividend / current_price',
                    'unit': 'percentage',
                    'extraction_status': 'extracted'
                }
                log(f"Calculated Dividend Yield: {dividend_yield:.2f}%")

        # Enhancement: FCF Yield (latest FCF / market cap)
        market_cap = data['ch1_business'].get('market_cap', {}).get('value')
        fcf_series = data['ch3_financials'].get('fcf_5y_series', {}).get('value')
        if market_cap and fcf_series and len(fcf_series) > 0:
            latest_fcf = fcf_series[0].get('value', 0)
            if latest_fcf > 0:
                fcf_yield = (latest_fcf / float(market_cap)) * 100
                data['ch3_financials']['fcf_yield'] = {
                    'value': round(fcf_yield, 2),
                    'source': 'calculated.fcf / market_cap',
                    'unit': 'percentage',
                    'extraction_status': 'extracted'
                }
                log(f"Calculated FCF Yield: {fcf_yield:.2f}%")

    if av_overview:
        data['ch4_market_sentiment']['analyst_target_price']['value'] = av_overview.get('AnalystTargetPrice')
        data['ch4_market_sentiment']['analyst_target_price']['extraction_status'] = 'extracted' if av_overview.get('AnalystTargetPrice') != 'None' else 'broken'

        # Analyst ratings
        ratings = data['ch4_market_sentiment']['analyst_consensus_rating']
        ratings['strong_buy'] = av_overview.get('AnalystRatingStrongBuy')
        ratings['buy'] = av_overview.get('AnalystRatingBuy')
        ratings['hold'] = av_overview.get('AnalystRatingHold')
        ratings['sell'] = av_overview.get('AnalystRatingSell')
        ratings['strong_sell'] = av_overview.get('AnalystRatingStrongSell')
        ratings['extraction_status'] = 'extracted'

        # Moving averages - compute price vs MA percentage
        dma50 = av_overview.get('50DayMovingAverage')
        if dma50 and dma50 != 'None' and price:
            ma_50_val = float(dma50)
            price_vs_50 = ((float(price) / ma_50_val) - 1) * 100
            data['ch4_market_sentiment']['price_vs_50dma']['value'] = round(price_vs_50, 2)
            data['ch4_market_sentiment']['price_vs_50dma']['unit'] = 'percentage'
            data['ch4_market_sentiment']['price_vs_50dma']['extraction_status'] = 'extracted'
            data['ch4_market_sentiment']['price_vs_50dma']['ma_50'] = ma_50_val
            data['ch4_market_sentiment']['price_vs_50dma']['interpretation'] = 'Positive = price above MA, Negative = price below MA'

        dma200 = av_overview.get('200DayMovingAverage')
        if dma200 and dma200 != 'None' and price:
            ma_200_val = float(dma200)
            price_vs_200 = ((float(price) / ma_200_val) - 1) * 100
            data['ch4_market_sentiment']['price_vs_200dma']['value'] = round(price_vs_200, 2)
            data['ch4_market_sentiment']['price_vs_200dma']['unit'] = 'percentage'
            data['ch4_market_sentiment']['price_vs_200dma']['extraction_status'] = 'extracted'
            data['ch4_market_sentiment']['price_vs_200dma']['ma_200'] = ma_200_val
            data['ch4_market_sentiment']['price_vs_200dma']['interpretation'] = 'Positive = price above MA, Negative = price below MA'

    # Short interest from Finviz
    short_interest = get_short_interest_from_finviz(ticker)
    if short_interest is not None:
        data['ch4_market_sentiment']['short_interest_pct_float']['value'] = short_interest
        data['ch4_market_sentiment']['short_interest_pct_float']['extraction_status'] = 'extracted'

    # Extract EPS estimates with Gemini search
    if company_name_ch4 and market_cap_ch4:
        eps_result = extract_eps_estimates_with_search(ticker, company_name_ch4, market_cap_ch4, cost_analyzer)

        # Current FY EPS
        current_fy = eps_result.get('current_fy', {})
        data['ch4_market_sentiment']['eps_estimate_current_fy']['value'] = current_fy.get('value')
        data['ch4_market_sentiment']['eps_estimate_current_fy']['num_analysts'] = current_fy.get('num_analysts')
        data['ch4_market_sentiment']['eps_estimate_current_fy']['source'] = current_fy.get('source')
        data['ch4_market_sentiment']['eps_estimate_current_fy']['extraction_status'] = current_fy.get('extraction_status')
        if 'as_of_date' in current_fy:
            data['ch4_market_sentiment']['eps_estimate_current_fy']['as_of_date'] = current_fy['as_of_date']

        # Next FY EPS
        next_fy = eps_result.get('next_fy', {})
        data['ch4_market_sentiment']['eps_estimate_next_fy']['value'] = next_fy.get('value')
        data['ch4_market_sentiment']['eps_estimate_next_fy']['num_analysts'] = next_fy.get('num_analysts')
        data['ch4_market_sentiment']['eps_estimate_next_fy']['source'] = next_fy.get('source')
        data['ch4_market_sentiment']['eps_estimate_next_fy']['extraction_status'] = next_fy.get('extraction_status')
        if 'as_of_date' in next_fy:
            data['ch4_market_sentiment']['eps_estimate_next_fy']['as_of_date'] = next_fy['as_of_date']

    # Extract 52-week high/low with Gemini search
    if market_cap_ch4:
        range_result = extract_52week_range_with_search(ticker, market_cap_ch4, cost_analyzer)
        data['ch4_market_sentiment']['52_week_high']['value'] = range_result.get('high')
        data['ch4_market_sentiment']['52_week_high']['source'] = range_result.get('source')
        data['ch4_market_sentiment']['52_week_high']['extraction_status'] = range_result.get('extraction_status')
        if 'high_date' in range_result:
            data['ch4_market_sentiment']['52_week_high']['date'] = range_result['high_date']

        data['ch4_market_sentiment']['52_week_low']['value'] = range_result.get('low')
        data['ch4_market_sentiment']['52_week_low']['source'] = range_result.get('source')
        data['ch4_market_sentiment']['52_week_low']['extraction_status'] = range_result.get('extraction_status')
        if 'low_date' in range_result:
            data['ch4_market_sentiment']['52_week_low']['date'] = range_result['low_date']

    # Extract Beta with Gemini search
    if market_cap_ch4:
        beta_result = extract_beta_with_search(ticker, market_cap_ch4, cost_analyzer)
        data['ch4_market_sentiment']['beta']['value'] = beta_result.get('beta')
        data['ch4_market_sentiment']['beta']['source'] = beta_result.get('source')
        data['ch4_market_sentiment']['beta']['extraction_status'] = beta_result.get('extraction_status')

    # Extract recent news headlines with Gemini search
    if company_name_ch4 and market_cap_ch4:
        news_result = extract_recent_news_with_search(ticker, company_name_ch4, market_cap_ch4, cost_analyzer)
        data['ch4_market_sentiment']['recent_news_headlines']['value'] = news_result.get('headlines', [])
        data['ch4_market_sentiment']['recent_news_headlines']['source'] = news_result.get('source')
        data['ch4_market_sentiment']['recent_news_headlines']['extraction_status'] = news_result.get('extraction_status')
        if 'lookback_period' in news_result:
            data['ch4_market_sentiment']['recent_news_headlines']['lookback_period'] = news_result['lookback_period']

    # ========================================================================
    # CHAPTER 5: OWNERSHIP
    # ========================================================================

    if av_overview:
        data['ch5_ownership']['insider_ownership_pct']['value'] = float(av_overview.get('PercentInsiders', 0))
        data['ch5_ownership']['insider_ownership_pct']['extraction_status'] = 'extracted'

        data['ch5_ownership']['institutional_ownership_pct']['value'] = float(av_overview.get('PercentInstitutions', 0))
        data['ch5_ownership']['institutional_ownership_pct']['extraction_status'] = 'extracted'

    # Extract Activist Presence
    if company_name:
        activist_result = extract_activist_presence_with_search(ticker, company_name, market_cap_value, cost_analyzer)
        data['ch5_ownership']['activist_presence'] = activist_result

    # ========================================================================
    # CHAPTER 6: RISK ASSESSMENT (SWOT ANALYSIS)
    # ========================================================================

    # Extract Item 1A Risk Factors from latest 10-K
    # Priority 1: Try sec_parser (direct HTML parsing)
    risks_extracted = False
    try:
        from sec_parser import get_filing_url, fetch_filing_html, extract_10k_item, extract_risk_factors
        filing_url = get_filing_url(cik, '10-K')
        if filing_url:
            log(f"Fetching 10-K Item 1A: {filing_url}")
            filing_html = fetch_filing_html(filing_url)
            if filing_html:
                item_1a_text = extract_10k_item(filing_html, 'Item 1A')
                if item_1a_text:
                    risks_list = extract_risk_factors(item_1a_text)
                    # Take top 5 risks
                    top_risks = [r['title'] for r in risks_list[:5] if r.get('title')]
                    if top_risks:
                        data['ch6_risk_swot']['risks_from_10k']['value'] = top_risks
                        data['ch6_risk_swot']['risks_from_10k']['extraction_status'] = 'extracted'
                        data['ch6_risk_swot']['risks_from_10k']['source'] = f'sec_10k.Item1A_RiskFactors.CIK{cik}'
                        log(f"Extracted {len(top_risks)} risks from 10-K Item 1A")
                        risks_extracted = True
    except Exception as e:
        log(f"⚠️  Could not extract Item 1A risks via sec_parser: {e}")

    # Priority 2: Fallback to Gemini websearch if sec_parser failed
    if not risks_extracted:
        log("Falling back to Gemini websearch for risk factors")
        market_cap_ch6 = data['ch1_business'].get('market_cap', {}).get('value')
        company_name_ch6 = data['ch1_business']['company_name'].get('value')
        risk_result = extract_risk_factors_with_search(ticker, company_name_ch6, market_cap_ch6, cost_analyzer)
        if risk_result.get('extraction_status') == 'extracted':
            data['ch6_risk_swot']['risks_from_10k'] = {
                'value': risk_result['risks'],
                'extraction_status': 'extracted',
                'source': risk_result['source'],
                'as_of_date': risk_result.get('as_of_date')
            }
        else:
            data['ch6_risk_swot']['risks_from_10k'] = risk_result

    # Task 6.3: SWOT Strengths - synthesized from financial metrics
    strengths = []

    # Financial strength indicators
    roe = data['ch3_financials'].get('roe', {}).get('value')
    if roe and roe > 15:
        strengths.append(f"Strong return on equity ({roe:.1f}%) demonstrates efficient use of shareholder capital")

    roic = data['ch2_management'].get('roic_current', {}).get('value')
    if roic and roic > 12:
        strengths.append(f"High return on invested capital ({roic:.1f}%) indicates competitive advantages and pricing power")

    gross_margin = data['ch3_financials'].get('gross_margin_current', {}).get('value')
    if gross_margin and gross_margin > 40:
        strengths.append(f"Premium gross margins ({gross_margin:.1f}%) reflect strong brand value and operational efficiency")

    revenue_cagr = data['ch3_financials'].get('revenue_growth_5y_cagr', {}).get('value')
    if revenue_cagr and revenue_cagr > 10:
        strengths.append(f"Consistent revenue growth ({revenue_cagr:.1f}% CAGR over 5 years) demonstrates market demand")

    fcf_series = data['ch3_financials'].get('fcf_5y_series', {}).get('value', [])
    if fcf_series and len(fcf_series) >= 2:
        # Check if FCF is positive and growing
        latest_fcf = fcf_series[0].get('value', 0)
        oldest_fcf = fcf_series[-1].get('value', 0)
        # ONLY add strength if BOTH are positive AND growing
        if latest_fcf > 0 and oldest_fcf > 0 and latest_fcf > oldest_fcf:
            strengths.append("Strong and growing free cash flow generation provides financial flexibility")
        # Note: If FCF is negative or declining, this is not a strength - will be captured in weaknesses

    interest_coverage = data['ch3_financials'].get('interest_coverage_ratio', {}).get('value')
    if interest_coverage and interest_coverage > 5:
        strengths.append(f"Excellent interest coverage ({interest_coverage:.1f}x) indicates low financial risk")

    market_cap = data['ch1_business'].get('market_cap', {}).get('value')
    if market_cap:
        market_cap_num = float(market_cap)
        if market_cap_num > 100_000_000_000:  # >$100B
            strengths.append("Large market capitalization provides stability and access to capital markets")

    # Add generic strength if we found specific ones
    if not strengths:
        strengths.append("Company demonstrates operational capabilities in its sector")

    data['ch6_risk_swot']['strengths'] = {
        'value': strengths,
        'source': 'synthesized.from_financial_metrics',
        'extraction_status': 'extracted'
    }

    # Task 6.4: SWOT Weaknesses - synthesized from financial metrics
    weaknesses = []

    # Financial weakness indicators
    if roe and roe < 10:
        weaknesses.append(f"Low return on equity ({roe:.1f}%) suggests inefficient capital utilization")

    debt_to_equity = data['ch3_financials'].get('debt_to_equity', {}).get('value')
    if debt_to_equity and debt_to_equity > 2:
        weaknesses.append(f"High leverage (D/E ratio {debt_to_equity:.2f}) increases financial risk")

    current_ratio = data['ch3_financials'].get('current_ratio', {}).get('value')
    if current_ratio and current_ratio < 1:
        weaknesses.append(f"Current ratio below 1.0 ({current_ratio:.2f}) may indicate liquidity concerns")

    if interest_coverage and interest_coverage < 2.5:
        weaknesses.append(f"Low interest coverage ({interest_coverage:.1f}x) suggests potential debt servicing challenges")

    if revenue_cagr and revenue_cagr < 0:
        weaknesses.append(f"Declining revenue ({revenue_cagr:.1f}% CAGR) indicates market share loss or sector headwinds")

    operating_margin = data['ch3_financials'].get('operating_margin_current', {}).get('value')
    if operating_margin and operating_margin < 10:
        weaknesses.append(f"Thin operating margins ({operating_margin:.1f}%) limit profitability and flexibility")

    # Valuation weakness
    dcf_upside = None
    dcf_base_for_swot = data['ch3_financials'].get('dcf_fair_value', {}).get('value')
    current_price_for_swot = data['ch4_market_sentiment'].get('current_price', {}).get('value')
    if dcf_base_for_swot and current_price_for_swot:
        dcf_upside = ((dcf_base_for_swot - float(current_price_for_swot)) / float(current_price_for_swot)) * 100
        if dcf_upside < -20:
            weaknesses.append(f"Stock appears overvalued relative to DCF analysis ({abs(dcf_upside):.1f}% premium)")

    # Add generic weakness if we found specific ones
    if not weaknesses:
        weaknesses.append("Company faces typical industry competitive pressures")

    data['ch6_risk_swot']['weaknesses'] = {
        'value': weaknesses,
        'source': 'synthesized.from_financial_metrics',
        'extraction_status': 'extracted'
    }

    log(f"Generated {len(strengths)} SWOT strengths and {len(weaknesses)} SWOT weaknesses")

    # Task 6.5: SWOT Opportunities - synthesized from financial metrics and market position
    opportunities = []

    # Growth opportunity indicators
    if revenue_cagr and revenue_cagr > 15:
        opportunities.append(f"Strong revenue momentum ({revenue_cagr:.1f}% CAGR) suggests market expansion opportunities")

    # Market expansion from strong margins
    if gross_margin and gross_margin > 50 and revenue_cagr and revenue_cagr > 5:
        opportunities.append("Premium margins combined with revenue growth enable investment in new markets")

    # FCF for strategic investments
    if fcf_series and len(fcf_series) >= 2:
        latest_fcf = fcf_series[0].get('value', 0)
        if latest_fcf > 10_000_000_000:  # >$10B FCF
            opportunities.append("Substantial free cash flow provides capital for acquisitions and R&D expansion")

    # Low leverage enables strategic financing
    if debt_to_equity and debt_to_equity < 0.5:
        opportunities.append("Conservative capital structure allows flexibility for strategic debt financing")

    # Strong balance sheet for expansion
    working_capital_val = data['ch3_financials'].get('working_capital', {}).get('value')
    if current_ratio and current_ratio > 1.5 and working_capital_val:
        if working_capital_val > 20_000_000_000:  # >$20B working capital
            opportunities.append("Strong liquidity position supports organic growth and strategic investments")

    # Operating leverage potential
    margin_trend = data['ch3_financials'].get('operating_margin_trend_direction', {}).get('value')
    if margin_trend and margin_trend > 2:  # Expanding margins
        opportunities.append(f"Improving operating leverage (+{margin_trend:.1f}pp) indicates scalability potential")

    # Market position strength
    if market_cap:
        market_cap_num = float(market_cap)
        if market_cap_num > 500_000_000_000 and revenue_cagr and revenue_cagr > 0:
            opportunities.append("Market leadership position enables expansion into adjacent markets")

    # Add generic opportunity if none found
    if not opportunities:
        opportunities.append("Company positioned to benefit from industry growth trends")

    data['ch6_risk_swot']['opportunities'] = {
        'value': opportunities,
        'source': 'synthesized.from_financial_metrics',
        'extraction_status': 'extracted'
    }

    # Task 6.6: SWOT Threats - synthesized from financial metrics and risk indicators
    threats = []

    # Competitive pressure from declining margins
    gross_margin_trend = data['ch1_business'].get('gross_margin_trend_direction', {}).get('value')
    if gross_margin_trend and gross_margin_trend < -2:  # Declining margins
        threats.append(f"Margin compression ({gross_margin_trend:.1f}pp decline) suggests intensifying competition")

    # Revenue slowdown threat
    if revenue_cagr and 0 < revenue_cagr < 5:
        threats.append(f"Slowing revenue growth ({revenue_cagr:.1f}% CAGR) indicates market maturation")

    # High valuation risk
    if dcf_base_for_swot and current_price_for_swot:
        dcf_downside = ((dcf_base_for_swot - float(current_price_for_swot)) / float(current_price_for_swot)) * 100
        if dcf_downside < -30:  # Overvalued by >30%
            threats.append(f"Elevated valuation ({abs(dcf_downside):.0f}% premium) vulnerable to multiple contraction")

    # Leverage risk
    if debt_to_equity and debt_to_equity > 1.5:
        threats.append("High debt levels increase vulnerability to interest rate rises and economic downturns")

    # Profitability pressure
    if operating_margin and operating_margin < 15 and margin_trend and margin_trend < 0:
        threats.append("Thin and declining margins limit ability to absorb cost inflation or pricing pressure")

    # Execution risk from high growth
    if revenue_cagr and revenue_cagr > 30:
        threats.append(f"Rapid growth ({revenue_cagr:.0f}% CAGR) creates execution and integration risks")

    # Market concentration risk (large cap in mature market)
    if market_cap:
        market_cap_num = float(market_cap)
        if market_cap_num > 1_000_000_000_000 and revenue_cagr and revenue_cagr < 10:
            threats.append("Market saturation limits future growth as company reaches scale constraints")

    # Capital allocation pressure
    fcf_growth_pct = None
    if fcf_series and len(fcf_series) >= 2:
        latest_fcf = fcf_series[0].get('value', 0)
        oldest_fcf = fcf_series[-1].get('value', 0)
        if oldest_fcf > 0:
            years = len(fcf_series) - 1
            fcf_growth_pct = ((latest_fcf / oldest_fcf) ** (1 / years) - 1) * 100
            if fcf_growth_pct < 0:
                threats.append(f"Declining free cash flow ({fcf_growth_pct:.1f}% CAGR) constrains strategic options")

    # Add generic threat if none found
    if not threats:
        threats.append("Company exposed to typical industry cyclicality and competitive dynamics")

    data['ch6_risk_swot']['threats'] = {
        'value': threats,
        'source': 'synthesized.from_financial_metrics',
        'extraction_status': 'extracted'
    }

    log(f"Generated {len(opportunities)} SWOT opportunities and {len(threats)} SWOT threats")

    # ========================================================================
    # CHAPTER 7: VALUATION CONCLUSION
    # ========================================================================

    # Task 7.3: DCF Scenario Analysis (Bull/Base/Bear cases)
    dcf_base = data['ch3_financials'].get('dcf_fair_value', {}).get('value')
    current_price_conclusion = data['ch4_market_sentiment'].get('current_price', {}).get('value')
    revenue_cagr = data['ch3_financials'].get('revenue_growth_5y_cagr', {}).get('value')
    dcf_assumptions = data['ch3_financials'].get('dcf_assumptions', {})
    fcf_series_for_scenarios = data['ch3_financials'].get('fcf_5y_series', {}).get('value')
    shares_outstanding_for_scenarios = dcf_assumptions.get('shares_outstanding')

    # Only run scenarios if DCF was successfully computed (positive base FCF)
    if dcf_base and current_price_conclusion and revenue_cagr is not None and dcf_assumptions.get('extraction_status') == 'extracted':
        # Get base case parameters
        base_growth = dcf_assumptions.get('growth_rate', 10) / 100  # Already stored as percentage
        discount_rate = dcf_assumptions.get('discount_rate', 10) / 100
        terminal_growth = dcf_assumptions.get('terminal_growth', 3) / 100
        base_fcf = dcf_assumptions.get('base_fcf')

        # Bull case: +2% growth rate assumption (or 20% boost)
        growth_bull = min(base_growth + 0.02, 0.30)  # Cap at 30%
        # Bear case: -3% growth rate assumption (or 30% cut)
        growth_bear = max(base_growth - 0.03, 0.00)  # Floor at 0%

        # Helper function to compute DCF with given growth rate
        def compute_dcf_scenario(base_fcf, growth, discount, terminal_g, shares):
            pv_stage1 = sum(
                (base_fcf * ((1 + growth) ** yr)) / ((1 + discount) ** yr)
                for yr in range(1, 6)
            )
            fcf_yr5 = base_fcf * ((1 + growth) ** 5)
            terminal_val = fcf_yr5 * (1 + terminal_g) / (discount - terminal_g)
            pv_terminal = terminal_val / ((1 + discount) ** 5)
            ev = pv_stage1 + pv_terminal
            # Net debt
            debt_val = data['ch3_financials']['total_debt'].get('value', 0) or 0
            cash_val = data['ch3_financials'].get('liquidity_total', {}).get('value') or data['ch3_financials']['cash_and_equivalents'].get('value', 0) or 0
            net_debt = float(debt_val) - float(cash_val)
            equity_val = ev - net_debt
            return equity_val / shares

        # Compute bull and bear scenarios
        dcf_bull = compute_dcf_scenario(base_fcf, growth_bull, discount_rate, terminal_growth, shares_outstanding_for_scenarios)
        dcf_bear = compute_dcf_scenario(base_fcf, growth_bear, discount_rate, terminal_growth, shares_outstanding_for_scenarios)

        data['ch7_conclusion']['dcf_scenario_analysis'] = {
            'value': {
                'bull_case': round(dcf_bull, 2),
                'base_case': round(dcf_base, 2),
                'bear_case': round(dcf_bear, 2),
                'bull_upside': round(((dcf_bull - float(current_price_conclusion)) / float(current_price_conclusion)) * 100, 2),
                'bear_downside': round(((dcf_bear - float(current_price_conclusion)) / float(current_price_conclusion)) * 100, 2)
            },
            'source': 'calculated.dcf_scenarios',
            'unit': 'USD_per_share',
            'extraction_status': 'extracted',
            'assumptions': {
                'bull_growth': f"{growth_bull*100:.1f}%",
                'base_growth': f"{base_growth*100:.1f}%",
                'bear_growth': f"{growth_bear*100:.1f}%"
            }
        }
        log(f"DCF Scenarios - Bull: ${dcf_bull:.2f}, Base: ${dcf_base:.2f}, Bear: ${dcf_bear:.2f}")
    elif dcf_base is None:
        # DCF was not applicable (negative FCF) - skip scenarios
        log("⚠️  DCF scenarios skipped - base DCF not applicable (negative FCF)")
        data['ch7_conclusion']['dcf_scenario_analysis'] = {
            'value': None,
            'source': 'calculated.dcf_scenarios',
            'extraction_status': 'not_applicable',
            'reason': 'Base DCF not computable due to negative FCF'
        }

    # Task 7.1 & 7.2: Bull and Bear Case Summaries
    bull_points = []
    bear_points = []

    # Analyze financial metrics for bull/bear points
    roe = data['ch3_financials'].get('roe', {}).get('value')
    roic = data['ch2_management'].get('roic_current', {}).get('value')
    gross_margin = data['ch3_financials'].get('gross_margin_current', {}).get('value')
    operating_margin = data['ch3_financials'].get('operating_margin_current', {}).get('value')
    current_ratio = data['ch3_financials'].get('current_ratio', {}).get('value')
    debt_to_equity = data['ch3_financials'].get('debt_to_equity', {}).get('value')
    fcf_series = data['ch3_financials'].get('fcf_5y_series', {}).get('value', [])
    margin_trend = data['ch1_business'].get('gross_margin_trend_direction', {}).get('value')

    # Bull case points (positive factors)
    if roe and roe > 20:
        bull_points.append(f"Strong ROE of {roe:.1f}% indicates excellent capital efficiency")
    if roic and roic > 15:
        bull_points.append(f"High ROIC of {roic:.1f}% shows competitive moat and pricing power")
    if gross_margin and gross_margin > 40:
        bull_points.append(f"Premium gross margin of {gross_margin:.1f}% reflects strong brand/product differentiation")
    if margin_trend and margin_trend > 2:
        bull_points.append(f"Expanding margins (+{margin_trend:.1f}pp) demonstrate operating leverage")
    if fcf_series and len(fcf_series) >= 2:
        latest_fcf = fcf_series[0]['value']
        oldest_fcf = fcf_series[-1]['value']
        # Only claim FCF growth if BOTH values are positive AND growing
        if latest_fcf > 0 and oldest_fcf > 0 and latest_fcf > oldest_fcf:
            fcf_growth = ((latest_fcf - oldest_fcf) / oldest_fcf) * 100
            if fcf_growth > 10:
                bull_points.append(f"Strong FCF growth of {fcf_growth:.1f}% over {len(fcf_series)-1} years")
    if current_ratio and current_ratio > 1.5:
        bull_points.append(f"Healthy liquidity with current ratio of {current_ratio:.2f}")

    # Bear case points (risk factors)
    if debt_to_equity and debt_to_equity > 2:
        bear_points.append(f"High leverage with D/E ratio of {debt_to_equity:.2f} increases financial risk")
    if current_ratio and current_ratio < 1:
        bear_points.append(f"Tight liquidity with current ratio of {current_ratio:.2f} below 1.0")
    if margin_trend and margin_trend < -2:
        bear_points.append(f"Contracting margins ({margin_trend:.1f}pp) signal pricing pressure or cost inflation")
    if roe and roe < 10:
        bear_points.append(f"Low ROE of {roe:.1f}% suggests capital inefficiency")
    if revenue_cagr and revenue_cagr < 3:
        bear_points.append(f"Slow revenue growth of {revenue_cagr:.1f}% CAGR indicates market maturity")

    # Valuation concerns
    dcf_upside = data['ch3_financials'].get('dcf_upside_downside', {}).get('value')
    if dcf_upside and dcf_upside < -30:
        bear_points.append(f"Stock appears overvalued by {abs(dcf_upside):.1f}% vs DCF fair value")
    elif dcf_upside and dcf_upside > 30:
        bull_points.append(f"Stock appears undervalued by {dcf_upside:.1f}% vs DCF fair value")

    # Add generic points if we don't have enough
    if len(bull_points) == 0:
        bull_points.append("Established market presence with proven business model")
    if len(bear_points) == 0:
        bear_points.append("Market competition and economic conditions present ongoing challenges")

    data['ch7_conclusion']['bull_case_summary'] = {
        'value': bull_points,
        'source': 'synthesized.from_financial_metrics',
        'extraction_status': 'extracted'
    }

    data['ch7_conclusion']['bear_case_summary'] = {
        'value': bear_points,
        'source': 'synthesized.from_financial_metrics',
        'extraction_status': 'extracted'
    }

    log(f"Generated {len(bull_points)} bull case points and {len(bear_points)} bear case points")

    # Task 7.4: Neutral Outlook
    outlook_text = ""
    recommendation = "HOLD"

    if dcf_base is None:
        # DCF not applicable - use alternative valuation guidance
        outlook_text = f"Stock trading at ${current_price_conclusion:.2f}. DCF valuation not applicable due to negative free cash flow. "
        outlook_text += "Valuation should be based on EV/Sales or EV/Gross Profit multiples relative to comparable companies. "
        outlook_text += "Monitor cash runway and path to FCF breakeven before applying DCF framework."
        recommendation = "NO_RATING"
        data['ch7_conclusion']['neutral_outlook'] = {
            'value': outlook_text,
            'source': 'synthesized.alternative_valuation_guidance',
            'extraction_status': 'extracted'
        }
        data['ch7_conclusion']['recommendation'] = {
            'value': recommendation,
            'source': 'n/a',
            'extraction_status': 'not_applicable',
            'reason': 'DCF not computable; requires EV-based comparable valuation',
            'interpretation': 'Complete EV calculation and comp analysis before rating'
        }
    elif dcf_upside:
        if dcf_upside > 30:
            outlook_text = f"Stock trading at ${current_price_conclusion:.2f} appears UNDERVALUED vs DCF fair value of ${dcf_base:.2f} ({dcf_upside:.1f}% upside). "
            recommendation = "BUY"
        elif dcf_upside < -30:
            outlook_text = f"Stock trading at ${current_price_conclusion:.2f} appears OVERVALUED vs DCF fair value of ${dcf_base:.2f} ({abs(dcf_upside):.1f}% downside). "
            recommendation = "SELL"
        else:
            outlook_text = f"Stock trading at ${current_price_conclusion:.2f} is FAIRLY VALUED vs DCF fair value of ${dcf_base:.2f} ({dcf_upside:+.1f}%). "
            recommendation = "HOLD"

        # Add context from scenarios
        if 'dcf_scenario_analysis' in data['ch7_conclusion']:
            scenarios = data['ch7_conclusion']['dcf_scenario_analysis'].get('value')
            if scenarios:
                outlook_text += f"Bull case (${scenarios['bull_case']:.2f}) offers {scenarios['bull_upside']:.1f}% upside, while bear case (${scenarios['bear_case']:.2f}) presents {abs(scenarios['bear_downside']):.1f}% downside risk."

        data['ch7_conclusion']['neutral_outlook'] = {
            'value': outlook_text,
            'source': 'synthesized.dcf_vs_current_price',
            'extraction_status': 'extracted'
        }

        data['ch7_conclusion']['recommendation'] = {
            'value': recommendation,
            'source': 'calculated.from_dcf_upside_downside',
            'extraction_status': 'extracted',
            'interpretation': 'BUY if >30% upside, SELL if >30% downside, otherwise HOLD'
        }

    log(f"Investment Recommendation: {recommendation}")

    # ========================================================================
    # QUALITY GATES
    # ========================================================================

    passed = []
    failed = []
    warnings = []

    # Gate 1: SEC XBRL retrieved
    if sec_facts:
        passed.append({'gate': 'SEC XBRL companyfacts retrieved', 'details': f'CIK {cik} companyfacts available'})
    else:
        failed.append({'gate': 'SEC XBRL companyfacts', 'reason': 'Could not retrieve companyfacts', 'impact': 'Missing fundamental financial data'})

    # Gate 2: Leadership identified
    if ceo_name and cfo_name:
        passed.append({'gate': 'Leadership identified', 'details': f'CEO: {ceo_name}, CFO: {cfo_name}'})
    else:
        warnings.append({'gate': 'Leadership incomplete', 'reason': 'Could not extract CEO/CFO from DEF 14A', 'recommendation': 'Verify names manually'})

    # Gate 3: EV Bridge complete
    ev_val = data['ch3_financials'].get('enterprise_value', {}).get('value')
    if ev_val is not None:
        passed.append({'gate': 'EV Bridge COMPLETE', 'details': f'Enterprise value: ${ev_val/1e9:.2f}B'})
    else:
        failed.append({'gate': 'EV Bridge INCOMPLETE - BLOCKING', 'reason': 'Missing required components', 'impact': 'Cannot calculate EV multiples or comparable valuation'})

    # Gate 4: Check for AI-sourced data (provenance warning)
    ai_sourced_fields = []

    # Check CEO
    if data['ch2_management'].get('ceo_name', {}).get('source') == 'gemini_ai.fallback':
        ai_sourced_fields.append(f"CEO name: {ceo_name}")

    # Check CFO
    if data['ch2_management'].get('cfo_name', {}).get('source') == 'gemini_ai.fallback':
        ai_sourced_fields.append(f"CFO name: {cfo_name}")

    # Check business description
    if data['ch1_business'].get('business_model_description', {}).get('source') == 'gemini_ai.fallback':
        ai_sourced_fields.append("Business description")

    if ai_sourced_fields:
        warnings.append({
            'gate': 'AI-sourced data present',
            'reason': f"{len(ai_sourced_fields)} field(s) extracted using Gemini AI fallback: {', '.join(ai_sourced_fields)}",
            'recommendation': 'Verify AI-sourced fields from SEC filings (DEF 14A, 10-K Item 1)'
        })

    # Store quality gates (create provenance section if needed)
    if 'provenance' not in data:
        data['provenance'] = {}

    data['provenance']['quality_gates'] = {
        'passed': passed,
        'failed': failed,
        'warnings': warnings
    }

    # ========================================================================
    # SAVE OUTPUT
    # ========================================================================

    output_path = f'extractions/stock_data_{ticker}.json'
    with open(output_path, 'w') as f:
        json.dump(data, f, indent=2)

    # Print summary
    log("=" * 80)
    if failed:
        log("⛔ QUALITY GATE FAILURE - Output generated with warnings")
    else:
        log("✅ ALL QUALITY GATES PASSED")
    log("=" * 80)

    for item in failed:
        log(f"FAILED: {item['gate']}")
        log(f"  Reason: {item['reason']}")
        log(f"  Impact: {item['impact']}")

    for item in warnings:
        log(f"WARNING: {item['gate']}")
        log(f"  Reason: {item['reason']}")

    log("=" * 80)
    if failed:
        log("Data saved but should be reviewed before use in decision-making")
        log("=" * 80)

    log(f"✓ Extraction complete: {output_path}")
    log(f"Quality Gates: {len(passed)} passed, {len(failed)} failed, {len(warnings)} warnings")

    print(cost_analyzer.get_summary())
    return data

# ============================================================================
# ENTRY POINT
# ============================================================================

if __name__ == '__main__':
    if len(sys.argv) != 2:
        print("Usage: python extract.py TICKER")
        sys.exit(1)

    ticker = sys.argv[1].upper()
    log(f"Starting extraction for {ticker}")
    extract_stock_data(ticker)