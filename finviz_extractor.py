import re
from bs4 import BeautifulSoup
from utils import log, log_data_source
import requests

def fetch_url(url, description, return_text=False):
    """Fetch URL with error handling and data source logging."""
    log_data_source('web_scrape', description, url)
    try:
        log(f"Fetching: {description}")
        log(f"URL: {url}")
        # Use a generic user-agent for external APIs
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'}
        resp = requests.get(url, headers=headers, timeout=30)
        resp.raise_for_status()
        return resp.text if return_text else resp.json()
    except Exception as e:
        log(f"Error fetching {description}: {e}")
        return None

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
    except Exception as e:
        log(f"Error parsing Finviz HTML for short interest: {e}")
        return None