"""
This module contains all functions for fetching and parsing data directly from SEC EDGAR.
This includes CIK mapping, XBRL facts, and parsing specific filing documents.
"""

import re
import requests
from bs4 import BeautifulSoup
from utils import log, log_data_source
from config import SEC_USER_AGENT

# ============================================================================
# SEC API AND FILING HELPERS
# ============================================================================

def get_cik_from_ticker(ticker):
    """Get CIK from ticker using SEC mapping"""
    url = "https://www.sec.gov/files/company_tickers.json"
    description = "SEC ticker->CIK mapping"
    log_data_source('api', description, url)
    try:
        data = requests.get(url, headers={'User-Agent': SEC_USER_AGENT}).json()
        for entry in data.values():
            if entry.get('ticker', '').upper() == ticker.upper():
                cik = str(entry['cik_str']).zfill(10)
                log(f"Found CIK: {cik}")
                return cik
    except Exception as e:
        log(f"Error fetching {description}: {e}")
    return None

def get_sec_company_name(cik):
    """Get official company name from SEC submissions"""
    url = f"https://data.sec.gov/submissions/CIK{cik}.json"
    description = "SEC submissions for company name"
    log_data_source('api', description, url)
    try:
        submissions = requests.get(url, headers={'User-Agent': SEC_USER_AGENT}, timeout=30).json()
        return submissions.get('name')
    except Exception:
        return None

def get_sec_xbrl_facts(cik):
    """Fetch SEC XBRL companyfacts"""
    if not cik:
        return None
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
    description = "SEC XBRL companyfacts"
    log_data_source('api', description, url)
    try:
        return requests.get(url, headers={'User-Agent': SEC_USER_AGENT}).json()
    except Exception as e:
        log(f"Error fetching {description}: {e}")
        return None

def fetch_latest_10q(cik):
    """Fetch most recent 10-Q filing HTML"""
    try:
        url = f"https://data.sec.gov/submissions/CIK{cik}.json"
        log(f"Fetching SEC submissions for CIK {cik}")
        log_data_source('api', "SEC submissions for 10-Q", url)

        submissions = requests.get(url, headers={'User-Agent': SEC_USER_AGENT}, timeout=30).json()

        filings = submissions.get('filings', {}).get('recent', {})
        forms = filings.get('form', [])
        accession_numbers = filings.get('accessionNumber', [])
        primary_docs = filings.get('primaryDocument', [])
        filing_dates = filings.get('filingDate', [])

        for i, form in enumerate(forms):
            if form == '10-Q':
                accession = accession_numbers[i].replace('-', '')
                primary_doc = primary_docs[i]
                filing_date = filing_dates[i]
                filing_url = f"https://www.sec.gov/Archives/edgar/data/{cik.lstrip('0')}/{accession}/{primary_doc}"

                log_data_source('sec_filing', "10-Q HTML", filing_url)
                resp_text = requests.get(filing_url, headers={'User-Agent': SEC_USER_AGENT}, timeout=30).text
                return filing_url, resp_text, filing_date

        return None, None, None
    except Exception as e:
        log(f"Error fetching 10-Q: {e}")
        return None, None, None

from gemini_extractor import call_gemini

def extract_executives_from_def14a(cik):
    """Extract CEO/CFO from proxy statement using a Gemini-powered approach."""
    try:
        url = f"https://data.sec.gov/submissions/CIK{cik}.json"
        log_data_source('api', "SEC submissions for DEF 14A", url)
        submissions = requests.get(url, headers={'User-Agent': SEC_USER_AGENT}, timeout=30).json()

        filings = submissions.get('filings', {}).get('recent', {})
        forms = filings.get('form', [])
        accession_numbers = filings.get('accessionNumber', [])
        primary_docs = filings.get('primaryDocument', [])
        filing_dates = filings.get('filingDate', [])

        for i, form in enumerate(forms):
            if form == 'DEF 14A':
                accession = accession_numbers[i].replace('-', '')
                primary_doc = primary_docs[i]
                filing_date = filing_dates[i] if i < len(filing_dates) else None
                filing_url = f"https://www.sec.gov/Archives/edgar/data/{cik.lstrip('0')}/{accession}/{primary_doc}"

                log(f"Fetching DEF 14A for AI-powered executive extraction: {filing_url}")
                log_data_source('sec_filing', "DEF 14A HTML", filing_url)
                html = requests.get(filing_url, headers={'User-Agent': SEC_USER_AGENT}, timeout=30).text
                soup = BeautifulSoup(html, 'html.parser')
                text_content = soup.get_text()

                # Use a more targeted prompt for Gemini
                prompt = """
                From the following DEF 14A proxy statement text, please extract the full names of the Chief Executive Officer (CEO) and the Chief Financial Officer (CFO).
                Look for tables like the "Summary Compensation Table" or lists of executive officers.

                Return the answer in this exact JSON format:
                {
                  "ceo_name": "John Doe",
                  "cfo_name": "Jane Smith"
                }
                If you cannot find one or both of the executives, return null for the corresponding value.
                """

                # Limit the text sent to Gemini to a reasonable size to improve focus
                response_text = call_gemini(text_content[:50000], prompt) # Use first 50k chars

                if response_text:
                    try:
                        # Clean the response text
                        response_text = response_text.strip().replace('```json', '').replace('```', '')
                        exec_data = json.loads(response_text)
                        ceo_name = exec_data.get('ceo_name')
                        cfo_name = exec_data.get('cfo_name')

                        if ceo_name and cfo_name:
                            log(f"✓ Successfully extracted executives via AI from DEF 14A: CEO - {ceo_name}, CFO - {cfo_name}")
                            return ceo_name, cfo_name, filing_date
                    except json.JSONDecodeError:
                        log(f"[ERROR] Failed to parse JSON from Gemini response for executives: {response_text}")

        log("[WARN] Could not extract executives from any available DEF 14A filing.")
        return None, None, None
    except Exception as e:
        log(f"Error in AI-powered executive extraction: {e}")
        return None, None, None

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