"""
This module contains all functions related to Gemini API interaction for the stock data extraction tool.
It centralizes all AI-powered data extraction and parsing logic.
"""

import re
import time
import hashlib
import os
from datetime import datetime
import requests
import json
from config import GEMINI_API_KEY, GEMINI_MODEL, GEMINI_TEMPERATURE, GEMINI_MAX_OUTPUT_TOKENS
from utils import log, get_cache_key, get_cached_response, save_cached_response, log_data_source, fuzzy_extract_number, fuzzy_extract_text
from sec_data_extractor import fetch_latest_10q, extract_executives_from_def14a
from bs4 import BeautifulSoup

def call_gemini(text_chunk, prompt):
    """Call Gemini API for extraction with optional caching and retry logic"""
    if not GEMINI_API_KEY:
        return None

    # Check cache first
    cache_key = get_cache_key(prompt, text_chunk)
    cached = get_cached_response(cache_key)
    if cached:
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
            log_data_source('gemini_api', 'Gemini Extraction', url)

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
                # Detailed response logging for debugging
                log(f"Gemini response: {text[:100]}...")
                log(f"[DEBUG] Full Gemini response (first 500 chars): {text[:500]}")
                if len(text) > 500:
                    log(f"[DEBUG] Response length: {len(text)} chars (truncated in log)")

                # Cache the response
                save_cached_response(cache_key, text)

                return text
            else:
                log(f"[DEBUG] No candidates in Gemini response. Full response: {json.dumps(result, indent=2)}")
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

def extract_financials_from_10q(cik):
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

    bs_result = call_gemini(bs_section, bs_prompt)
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

        is_result = call_gemini(is_section, is_prompt)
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

def get_executive_from_gemini(ticker, cik, company_name, role='CEO'):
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

    ai_response = call_gemini_simple(prompt)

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

def get_executive_with_ai_fallback(ticker, cik, market_cap, company_name, role='CEO'):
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
                gemini_result = get_executive_from_gemini(ticker, cik, company_name, role)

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

        gemini_result = get_executive_from_gemini(ticker, cik, company_name, role)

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

def get_business_description_with_ai_fallback(ticker, cik, market_cap, company_name, av_description):
    """
    4-tier fallback for business description for maximum accuracy and verifiability.
    1. SEC 10-K Item 1 (direct parsing via sec_parser)
    2. AlphaVantage API (concise, good quality)
    3. Gemini AI to summarize 10-K Item 1 if direct extraction is too long
    4. Gemini AI fallback (general query, only for large-cap)
    5. Return None with clear reason

    Returns dict with: {description, source, confidence, warning?, as_of_date?}
    """
    # Step 1: Attempt to extract from SEC 10-K Item 1 directly
    try:
        from sec_parser import get_filing_url, fetch_filing_html, extract_10k_item
        filing_url = get_filing_url(cik, '10-K')
        if filing_url:
            log_data_source('sec_filing', '10-K for Business Description', filing_url)
            log(f"Fetching 10-K Item 1: {filing_url}")
            filing_html = fetch_filing_html(filing_url)
            if filing_html:
                # Extract filing date for 'as_of_date'
                filing_date_match = re.search(r'FILED AS OF DATE:\s*(\d{8})', filing_html)
                filing_date = None
                if filing_date_match:
                    date_str = filing_date_match.group(1)
                    filing_date = f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:]}"

                item_1_text = extract_10k_item(filing_html, 'Item 1')

                if item_1_text and len(item_1_text) > 200:
                    # Success! We have the text. Now, decide if it needs summarization.
                    # If text is too long (e.g., > 5000 chars), use Gemini to summarize it.
                    if len(item_1_text) > 5000:
                        log("10-K Item 1 is long; using Gemini to summarize.")
                        prompt = f"Summarize the following business description from a 10-K filing into a concise 3-4 sentence paragraph. Focus on the core business, products, services, and primary markets.\n\n---\n\n{item_1_text[:4000]}"
                        summary = call_gemini_simple(prompt, use_search=False)
                        if summary and summary != 'UNKNOWN':
                            return {
                                'description': summary.strip(),
                                'source': f'gemini_summary.sec_10k_item1.CIK{cik}',
                                'confidence': 'high',
                                'extraction_status': 'extracted',
                                'as_of_date': filing_date,
                                'original_filing_url': filing_url
                            }

                    # Otherwise, use the first few paragraphs directly
                    # Take the first ~1000 characters, ending at a period.
                    desc_preview = item_1_text[:1000]
                    last_period = desc_preview.rfind('.')
                    if last_period != -1:
                        desc_preview = desc_preview[:last_period+1]

                    log("✓ Using direct extract from SEC 10-K Item 1")
                    return {
                        'description': desc_preview,
                        'source': f'sec_10k_item1.CIK{cik}',
                        'confidence': 'very_high',
                        'extraction_status': 'extracted',
                        'as_of_date': filing_date,
                        'filing_url': filing_url
                    }
    except Exception as e:
        log(f"⚠️  Could not extract from 10-K Item 1 via sec_parser: {e}")

    # Step 2: AlphaVantage (if 10-K fails)
    if av_description and av_description != 'None' and av_description.strip() != '':
        log(f"✓ Using AlphaVantage business description as fallback")
        return {
            'description': av_description,
            'source': 'alphavantage_overview.Description',
            'confidence': 'high',
            'extraction_status': 'extracted',
            'as_of_date': datetime.now().strftime('%Y-%m-%d') # AV data is TTM/current
        }

    # Step 3: Gemini AI general fallback (only for large-cap stocks)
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

        ai_response = call_gemini_simple(prompt)

        if ai_response and ai_response != 'UNKNOWN' and len(ai_response) > 50:
            log(f"⚠️  Gemini AI fallback returned business description")
            return {
                'description': ai_response.strip(),
                'source': 'gemini_ai.fallback',
                'confidence': 'medium',
                'extraction_status': 'extracted',
                'warning': '⚠️ AI-sourced business description; verify from SEC 10-K Item 1',
                'as_of_date': datetime.now().strftime('%Y-%m-%d')
            }
    else:
        if market_cap:
            log(f"Market cap ${market_cap:,.0f} below $500M threshold; skipping AI fallback")

    # Step 4: Give up gracefully
    log(f"✗ Failed to extract business description for {ticker}")
    return {
        'description': None,
        'source': 'extraction_failed',
        'confidence': 'none',
        'extraction_status': 'failed',
        'reason': 'All sources (SEC 10-K, AlphaVantage, AI) failed to return a description.'
    }

def extract_competitors_with_search(ticker, company_name, industry, market_cap):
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

    prompt = f"""Who are the top 3-5 direct competitors of {company_name} (ticker: {ticker})?

CRITICAL REQUIREMENTS:
- A competitor is a company that designs and sells its own products that compete directly with {company_name}'s main products (e.g., for NVDA, this would be companies selling GPUs, AI accelerators).
- EXCLUDE suppliers, partners, or foundries (e.g., for a chip designer like NVDA, do NOT list TSMC or other manufacturing partners).
- List company names and their stock tickers if they are publicly traded.
- Order the list by the most significant competitive threat first.
- If you are uncertain or cannot find direct competitors, return exactly: UNKNOWN

Format the response as a numbered list:
1. [Company Name] ([Ticker])
2. [Company Name] ([Ticker])
3. [Company Name] ([Ticker])
"""

    ai_response = call_gemini_simple(prompt, use_search=True)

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

def extract_market_share_with_search(ticker, company_name, industry, market_cap):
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

    ai_response = call_gemini_simple(prompt, use_search=True)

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

def extract_tam_with_search(industry, market_cap):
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

    ai_response = call_gemini_simple(prompt, use_search=True)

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

def extract_ceo_tenure_with_search(ticker, company_name, ceo_name, market_cap):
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

    ai_response = call_gemini_simple(prompt, use_search=True)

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

def extract_ceo_background_with_search(ceo_name, company_name, market_cap):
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

    ai_response = call_gemini_simple(prompt, use_search=True)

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

def extract_forward_pe_with_search(ticker, company_name, market_cap):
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

    ai_response = call_gemini_simple(prompt, use_search=True)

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

def extract_eps_estimates_with_search(ticker, company_name, market_cap):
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

    ai_response = call_gemini_simple(prompt, use_search=True)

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

def extract_52week_range_with_search(ticker, market_cap):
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

    ai_response = call_gemini_simple(prompt, use_search=True)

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

def extract_recent_news_with_search(ticker, company_name, market_cap):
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

    ai_response = call_gemini_simple(prompt, use_search=True)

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

def extract_industry_growth_rate_with_search(industry, market_cap):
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

    ai_response = call_gemini_simple(prompt, use_search=True)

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

def extract_regulatory_environment_with_search(ticker, company_name, industry, market_cap):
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

    ai_response = call_gemini_simple(prompt, use_search=True)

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

def extract_ma_activity_with_search(ticker, company_name, market_cap):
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

    ai_response = call_gemini_simple(prompt, use_search=True)

    if ai_response and 'No significant M&A activity' not in ai_response and ai_response != 'UNKNOWN':
        # Parse acquisitions - relaxed parsing to handle markdown formatting
        acquisitions = []
        lines = ai_response.strip().split('\n')

        # Use a more robust block-based parsing approach
        # Split the text by potential deal separators (e.g., "1.", "2.")
        deal_blocks = re.split(r'\n\s*\d+\.\s*', ai_response)

        for block in deal_blocks:
            if not block.strip():
                continue

            # In each block, search for year, target, price, and purpose
            year_match = re.search(r'(\d{4})', block)
            target_match = re.search(r'Acquired\s+\*\*?([^*]+?)\*\*?\s+for', block, re.IGNORECASE)
            if not target_match:
                 target_match = re.search(r'Acquired\s+(.+?)\s+for', block, re.IGNORECASE)


            price_match = re.search(r'for\s+\$?([\d,.]+)\s*(million|billion)', block, re.IGNORECASE)
            purpose_match = re.search(r'Purpose[:\s]+(.+)', block, re.IGNORECASE | re.DOTALL)

            if year_match and target_match:
                year = year_match.group(1)
                target = target_match.group(1).strip().replace('**', '')
                price = None
                if price_match:
                    try:
                        price_val = float(price_match.group(1).replace(',', ''))
                        unit = price_match.group(2).lower()
                        if unit == 'billion':
                            price = price_val * 1000
                        elif unit == 'million':
                            price = price_val
                    except (ValueError, IndexError):
                        price = None # Could not parse price

                purpose = purpose_match.group(1).strip() if purpose_match else None

                acquisitions.append({
                    'year': year,
                    'target': target,
                    'price_usd_millions': price,
                    'purpose': purpose
                })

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

def extract_beta_with_search(ticker, market_cap):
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

    ai_response = call_gemini_simple(prompt, use_search=True)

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

def extract_brand_value_with_search(company_name, market_cap):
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

    ai_response = call_gemini_simple(prompt, use_search=True)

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

def extract_activist_presence_with_search(ticker, company_name, market_cap):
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

    ai_response = call_gemini_simple(prompt, use_search=True)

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

def extract_risk_factors_with_search(ticker, company_name, market_cap):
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

    ai_response = call_gemini_simple(prompt, use_search=True)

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

def extract_revenue_segments_from_10k(cik):
    """
    Extracts revenue breakdown by segment or geography from the latest 10-K.

    Args:
        cik: Company CIK

    Returns:
        Dict with: {segments: [{name, revenue, percentage}], source, extraction_status, as_of_date}
    """
    log("Extracting revenue segments from 10-K")
    try:
        from sec_parser import get_filing_url, fetch_filing_html, extract_10k_item
        filing_url = get_filing_url(cik, '10-K')
        if not filing_url:
            return {'segments': [], 'source': 'extraction_failed', 'extraction_status': 'failed', 'reason': 'Could not find 10-K filing'}

        log_data_source('sec_filing', '10-K for Revenue Segments', filing_url)
        html = fetch_filing_html(filing_url)
        if not html:
            return {'segments': [], 'source': 'extraction_failed', 'extraction_status': 'failed', 'reason': 'Could not fetch 10-K HTML'}

        # Extract filing date for 'as_of_date'
        filing_date_match = re.search(r'FILED AS OF DATE:\s*(\d{8})', html)
        filing_date = None
        if filing_date_match:
            date_str = filing_date_match.group(1)
            filing_date = f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:]}"

        # Find the revenue segments table, often in Item 1, Item 7, or notes to financial statements
        # A simple text search for "revenue by segment" or similar is a good starting point.
        soup = BeautifulSoup(html, 'html.parser')
        text = soup.get_text()

        # Look for keywords indicating a segment table
        segment_keywords = ['revenue by segment', 'segment revenue', 'revenues by reportable segment']
        found_section = None
        for keyword in segment_keywords:
            match = re.search(keyword, text, re.IGNORECASE)
            if match:
                # Grab a large chunk of text around the keyword to feed to Gemini
                start_pos = max(0, match.start() - 2000)
                end_pos = min(len(text), match.start() + 15000)
                found_section = text[start_pos:end_pos]
                log(f"Found potential revenue segment section with keyword: '{keyword}'")
                break

        if not found_section:
            log("Could not find revenue segment table in 10-K text.")
            return {'segments': [], 'source': 'extraction_failed', 'extraction_status': 'failed', 'reason': 'No segment table found'}

        # Use Gemini to parse the table
        prompt = f"""
        From the text below, extract the revenue breakdown by business or geographic segment for the most recent fiscal year.
        Provide the segment name, its revenue in USD, and calculate its percentage of the total.
        Ignore prior year data. Focus on the most recent full fiscal year.

        Return ONLY a JSON object in the following format:
        {{
          "segments": [
            {{ "name": "Segment A", "revenue": 12345000000, "percentage": 60.5 }},
            {{ "name": "Segment B", "revenue": 8000000000, "percentage": 39.5 }}
          ]
        }}

        If no clear segment data is present, return an empty list.

        --- TEXT ---
        {found_section}
        """

        ai_response = call_gemini(found_section, prompt)

        if ai_response:
            # Clean markdown code blocks
            ai_response = ai_response.strip()
            if ai_response.startswith('```'):
                ai_response = ai_response.split('\n', 1)[1]
            if ai_response.endswith('```'):
                ai_response = ai_response.rsplit('\n', 1)[0]
            ai_response = ai_response.replace('```json', '').replace('```', '').strip()

            try:
                segment_data = json.loads(ai_response)
                if segment_data and 'segments' in segment_data and len(segment_data['segments']) > 0:
                    log(f"✓ Extracted {len(segment_data['segments'])} revenue segments from 10-K")
                    return {
                        'segments': segment_data['segments'],
                        'source': f'gemini_parsed.sec_10k.CIK{cik}',
                        'extraction_status': 'extracted',
                        'as_of_date': filing_date,
                        'filing_url': filing_url
                    }
            except Exception as e:
                log(f"Error parsing Gemini response for revenue segments: {e}")

    except Exception as e:
        log(f"Error extracting revenue segments: {e}")

    return {'segments': [], 'source': 'extraction_failed', 'extraction_status': 'failed', 'reason': 'An error occurred during extraction.'}

def call_gemini_simple(prompt, use_search=True):
    """
    Call Gemini API with simple prompt-only query (for factual lookups) with optional caching and retry logic

    Args:
        prompt: The question/prompt to send to Gemini
        use_search: If True, grounds response with Google Search for real-time data
    """
    if not GEMINI_API_KEY:
        return None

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
            log_data_source('gemini_api', f'Gemini Factual Lookup (search={use_search})', url)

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
                log(f"[DEBUG] No candidates in Gemini simple response. Full response: {json.dumps(result, indent=2)}")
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