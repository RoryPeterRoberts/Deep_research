"""
SEC Filing Parser - Extract structured text from 10-K, 10-Q, DEF 14A, 8-K filings
Supports Item-level extraction from 10-K filings for analysis
"""

import re
import requests
from typing import Dict, Optional, List
from bs4 import BeautifulSoup


def get_filing_url(cik: str, filing_type: str = '10-K') -> Optional[str]:
    """
    Get the most recent filing URL for a given CIK and filing type.
    Returns the full .txt filing which contains all sections.

    Args:
        cik: Company CIK (zero-padded to 10 digits)
        filing_type: Type of filing (10-K, 10-Q, DEF 14A, 8-K)

    Returns:
        URL to the filing document (.txt full submission), or None if not found
    """
    cik_padded = cik.zfill(10)

    # Get submissions data from SEC EDGAR
    submissions_url = f"https://data.sec.gov/submissions/CIK{cik_padded}.json"
    headers = {'User-Agent': 'Investment Research Tool contact@example.com'}

    try:
        response = requests.get(submissions_url, headers=headers, timeout=10)
        response.raise_for_status()
        data = response.json()

        recent_filings = data.get('filings', {}).get('recent', {})
        forms = recent_filings.get('form', [])
        accession_numbers = recent_filings.get('accessionNumber', [])

        # Find the most recent filing of the requested type
        for i, form in enumerate(forms):
            if form == filing_type and i < len(accession_numbers):
                accession = accession_numbers[i].replace('-', '')
                accession_dashes = accession_numbers[i]

                # Return the full .txt filing (complete submission text file)
                filing_url = f"https://www.sec.gov/cgi-bin/viewer?action=view&cik={int(cik)}&accession_number={accession_dashes}&xbrl_type=v"

                return filing_url

        return None

    except Exception as e:
        print(f"Error fetching filing URL: {e}")
        return None


def fetch_filing_html(url: str) -> Optional[str]:
    """
    Fetch the HTML content of a filing from SEC EDGAR.

    Args:
        url: URL to the filing document

    Returns:
        Raw HTML content, or None if fetch fails
    """
    headers = {'User-Agent': 'Investment Research Tool contact@example.com'}

    try:
        response = requests.get(url, headers=headers, timeout=30)
        response.raise_for_status()
        return response.text
    except Exception as e:
        print(f"Error fetching filing HTML: {e}")
        return None


def clean_html_text(html: str) -> str:
    """
    Clean HTML to extract plain text, removing tags and excess whitespace.

    Args:
        html: Raw HTML content

    Returns:
        Cleaned plain text
    """
    soup = BeautifulSoup(html, 'html.parser')

    # Remove script and style elements
    for script in soup(['script', 'style', 'head', 'title', 'meta', '[document]']):
        script.extract()

    # Get text
    text = soup.get_text()

    # Clean up whitespace
    lines = (line.strip() for line in text.splitlines())
    chunks = (phrase.strip() for line in lines for phrase in line.split("  "))
    text = '\n'.join(chunk for chunk in chunks if chunk)

    return text


def extract_10k_item(html: str, item_number: str) -> Optional[str]:
    """
    Extract a specific Item section from a 10-K filing.

    Common Items:
    - Item 1: Business
    - Item 1A: Risk Factors
    - Item 1B: Unresolved Staff Comments
    - Item 2: Properties
    - Item 3: Legal Proceedings
    - Item 7: Management's Discussion and Analysis (MD&A)
    - Item 7A: Quantitative and Qualitative Disclosures About Market Risk
    - Item 8: Financial Statements and Supplementary Data

    Args:
        html: Raw HTML content of 10-K filing
        item_number: Item to extract (e.g., "1", "1A", "7")

    Returns:
        Extracted text for the Item, or None if not found
    """
    text = clean_html_text(html)

    # Normalize item number (handle "1A" vs "1a" vs "1.A")
    item_normalized = item_number.upper().replace('.', '')

    # Build regex patterns for item headers with full title
    # This helps distinguish actual sections from TOC entries
    item_patterns = [
        # "ITEM 1. BUSINESS" or "ITEM 1 - BUSINESS" (section headers have titles)
        rf'\bITEM\s+{re.escape(item_normalized)}[\.\:\-]\s*[A-Z][A-Za-z\s]{{10,}}\n',
        # Fallback: "ITEM 1." followed by substantial content (not just a page number)
        rf'\bITEM\s+{re.escape(item_normalized)}[\.\:\-]\s*\n[A-Z]'
    ]

    # Find all potential matches
    all_matches = []
    for pattern in item_patterns:
        all_matches.extend(list(re.finditer(pattern, text, re.IGNORECASE)))

    if not all_matches:
        return None

    # Sort by position and use the match with the most content after it
    all_matches.sort(key=lambda m: m.start())

    # Try each match and use the one that has substantial content
    for match in all_matches:
        start_pos = match.start()

        # Find the next item to determine where this section ends
        # Look for any "ITEM X" pattern after the current item
        next_item_pattern = r'\bITEM\s+\d+[A-Z]?[\.\:\-]'
        next_matches = list(re.finditer(next_item_pattern, text[start_pos+50:], re.IGNORECASE))

        if next_matches:
            end_pos = start_pos + 50 + next_matches[0].start()
        else:
            # If no next item found, take the rest of the document (or reasonable limit)
            end_pos = min(start_pos + 200000, len(text))

        extracted = text[start_pos:end_pos].strip()

        # Check if this extract has substantial content (more than 500 chars)
        if len(extracted) > 500:
            return extracted

    # If no match had substantial content, return the longest one
    if all_matches:
        start_pos = all_matches[-1].start()
        end_pos = min(start_pos + 200000, len(text))
        return text[start_pos:end_pos].strip()

    return None


def parse_10k_items(cik: str, items: List[str] = None) -> Dict[str, str]:
    """
    Parse multiple items from the most recent 10-K filing.

    Args:
        cik: Company CIK
        items: List of item numbers to extract (default: ["1", "1A", "3", "7"])

    Returns:
        Dictionary mapping item numbers to extracted text
    """
    if items is None:
        items = ["1", "1A", "3", "7"]

    # Get 10-K URL (SEC viewer which provides rendered HTML)
    filing_url = get_filing_url(cik, '10-K')
    if not filing_url:
        print(f"Could not find 10-K filing for CIK {cik}")
        return {}

    print(f"Fetching 10-K from: {filing_url}")

    # Fetch HTML from viewer
    html = fetch_filing_html(filing_url)
    if not html:
        print(f"Could not fetch 10-K HTML")
        return {}

    # The SEC viewer returns full HTML with all sections rendered
    # Extract each item
    results = {}
    for item in items:
        print(f"Extracting Item {item}...")
        extracted = extract_10k_item(html, item)
        if extracted:
            results[item] = extracted
            print(f"  Item {item}: {len(extracted)} characters extracted")
        else:
            print(f"  Item {item}: Not found")
            results[item] = None

    return results


def extract_risk_factors(item_1a_text: str) -> List[Dict[str, str]]:
    """
    Extract individual risk factors from Item 1A text.

    Args:
        item_1a_text: Text content of Item 1A (Risk Factors)

    Returns:
        List of risk factors, each with 'title' and 'description'
    """
    if not item_1a_text:
        return []

    risks = []

    # Common patterns for risk factor headers
    # "Risks Related to...", "We may...", "Our business could...", etc.
    patterns = [
        r'\n([A-Z][^\n]{20,200}(?:risks?|could|may|might|uncertain|fail|depend|subject to)[^\n]{0,100})\n',
        r'\n•\s*([A-Z][^\n]{20,200})\n',
        r'\n\d+\.\s*([A-Z][^\n]{20,200})\n'
    ]

    # Try to find risk factor sections
    for pattern in patterns:
        matches = re.finditer(pattern, item_1a_text, re.IGNORECASE)
        for match in matches:
            risk_title = match.group(1).strip()

            # Extract description (next 500-2000 characters after title)
            start_pos = match.end()
            end_pos = min(start_pos + 2000, len(item_1a_text))
            description = item_1a_text[start_pos:end_pos].strip()

            # Stop at next risk title or double newline
            next_break = re.search(r'\n\n|' + pattern, description)
            if next_break:
                description = description[:next_break.start()]

            risks.append({
                'title': risk_title,
                'description': description[:500]  # Limit description length
            })

        if risks:  # If we found risks with this pattern, stop
            break

    # If no structured risks found, return the full text as one risk
    if not risks:
        risks.append({
            'title': 'Risk Factors',
            'description': item_1a_text[:1000]
        })

    return risks


def categorize_risk(risk_text: str) -> str:
    """
    Categorize a risk into one of: operational, financial, regulatory, market.

    Args:
        risk_text: Combined title and description of the risk

    Returns:
        Category string
    """
    text_lower = risk_text.lower()

    # Keyword matching for categorization
    if any(word in text_lower for word in ['regulation', 'compliance', 'law', 'legal', 'government', 'regulatory', 'litigation']):
        return 'regulatory'
    elif any(word in text_lower for word in ['debt', 'liquidity', 'capital', 'credit', 'financial', 'cash flow', 'interest rate', 'currency']):
        return 'financial'
    elif any(word in text_lower for word in ['market', 'competition', 'demand', 'customer', 'pricing', 'economic', 'recession', 'industry']):
        return 'market'
    else:
        return 'operational'


if __name__ == '__main__':
    # Test with Apple
    print("Testing SEC Parser with AAPL (CIK: 0000320193)\n")

    cik = "0000320193"
    items = parse_10k_items(cik, items=["1", "1A", "7"])

    print("\n" + "="*80)
    print("RESULTS")
    print("="*80)

    for item_num, content in items.items():
        if content:
            print(f"\nItem {item_num}: {len(content)} characters")
            print(f"Preview: {content[:200]}...")

            if item_num == "1A":
                print("\nExtracting risk factors...")
                risks = extract_risk_factors(content)
                print(f"Found {len(risks)} risk factors")

                if risks:
                    # Show first 3 risks with categories
                    for i, risk in enumerate(risks[:3]):
                        combined = risk['title'] + ' ' + risk['description']
                        category = categorize_risk(combined)
                        print(f"\n  Risk {i+1} [{category}]: {risk['title'][:100]}")
        else:
            print(f"\nItem {item_num}: Not found")
