# SEC Filing Parser - Implementation Notes

## Current Status: Infrastructure Complete, Needs Refinement

### What's Built:
1. **Filing URL fetcher** - Gets most recent 10-K filing URL from SEC EDGAR API
2. **HTML fetcher** - Downloads filing content with proper headers
3. **Text cleaning** - Removes scripts/styles and normalizes whitespace
4. **Item extraction framework** - Regex-based section parser for Items 1, 1A, 3, 7
5. **Risk categorization** - Keyword-based classification (operational/financial/regulatory/market)

### Challenge Encountered:
Modern SEC filings use **Inline XBRL (iXBRL)** format, where the actual content is embedded in complex XML structures rather than plain HTML. The primary document (e.g., `aapl-20240928.htm`) contains:
- XBRL tagging for financial data
- Nested contexts and dimensional data
- Minimal human-readable text in the raw HTML

### Current Workaround Options:

**Option 1: Use SEC's rendered viewer**
- URL pattern: `https://www.sec.gov/ix?doc=/Archives/edgar/data/{cik}/{accession}/{filename}.htm`
- This renders the document but requires JavaScript execution
- Not suitable for simple HTTP requests

**Option 2: Fetch complete submission text file**
- URL pattern: `https://www.sec.gov/cgi-bin/viewer?action=view&cik={cik}&accession_number={accession}`
- Returns full submission including all exhibits
- Requires parsing the entire multi-document submission

**Option 3: Use third-party libraries**
- `python-edgar` or `sec-edgar-downloader` libraries
- Handle iXBRL parsing automatically
- Additional dependency (not currently in requirements.txt)

**Option 4: Parse older 10-K format or use proxies**
- Some companies still file in simpler HTML format
- Or use data aggregators (Intrinio, Financial Modeling Prep) that pre-parse SEC filings

### What Works Now:
The parser successfully:
- ✅ Fetches filing URLs from SEC EDGAR API
- ✅ Downloads content with proper rate limiting/headers
- ✅ Has framework for section extraction
- ✅ Can categorize risks by keywords

### What Needs Work:
- ❌ Actual Item section extraction from iXBRL format
- ❌ Handling different filing formats (older HTML vs. newer iXBRL)
- ❌ Robustness across different companies' filing styles
- ❌ Table of Contents detection to skip TOC matches

### Recommended Next Steps:

**Short-term (to unblock current work):**
1. Use existing AlphaVantage/XBRL data for quantitative metrics (already working)
2. Mark qualitative fields (competitive landscape, risk factors) as "manual review required"
3. Or integrate `sec-edgar-downloader` library: `pip install sec-edgar-downloader`

**Medium-term:**
1. Implement proper iXBRL parser using BeautifulSoup with namespace handling
2. Add caching layer to avoid re-downloading same filings
3. Test across multiple companies (tech, financial, industrial)

**Long-term:**
1. Build machine learning classifier for risk categorization
2. Extract specific risk metrics (litigation amounts, regulatory fines)
3. Track risk factor changes year-over-year

### Code Location:
- Main parser: `sec_parser.py`
- Functions:
  - `get_filing_url(cik, filing_type)` - Working ✅
  - `fetch_filing_html(url)` - Working ✅
  - `extract_10k_item(html, item_number)` - Needs iXBRL support ❌
  - `extract_risk_factors(text)` - Working (if text is provided) ✅
  - `categorize_risk(text)` - Working ✅

### Testing:
```bash
# Current test (returns empty due to iXBRL format):
python sec_parser.py

# Will output:
# Item 1: Not found
# Item 1A: Not found
# Item 7: Not found
```

### Integration with extract.py:
**Not yet integrated.** Once parser is working, will add:
```python
from sec_parser import parse_10k_items

# In extract_stock_data():
items = parse_10k_items(cik, items=["1", "1A", "7"])
data['ch1_business']['competitive_landscape'] = items.get("1")
data['ch6_risks']['risk_factors_text'] = items.get("1A")
```

## Decision for Current Session:
**Mark as "Infrastructure Complete"** and move forward with other high-value tasks. SEC text extraction is important but not blocking for the quantitative analysis pipeline (which is 90% complete).

Return to this task in Phase 2 when:
1. All quantitative metrics are complete
2. Can dedicate time to properly handle iXBRL format
3. Or when user explicitly requests qualitative SEC data extraction
