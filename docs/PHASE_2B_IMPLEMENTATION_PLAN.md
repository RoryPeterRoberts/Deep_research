# Phase 2B Implementation Plan: SEC 13F + FINRA Short Interest

## Status: READY FOR IMPLEMENTATION

Phase 2 core extraction is **COMPLETE** and validated:
- ✅ Q2/Q3 2025 quarterly data from 10-Q filings
- ✅ Revenue series through 2024 from updated XBRL tags  
- ✅ Correct EV calculations with cash + marketable securities
- ✅ Computed margins from authoritative 10-Q statements

## Remaining Work: Data Source Upgrades (Phase 2B)

### 1. SEC Form 13F Institutional Holders

**Current Implementation** (extract_stock_data.py:314-380):
- Function: `extract_13f_holders_with_gemini(ticker, cik)`
- Method: Scrapes Finviz for fund tickers → uses Gemini to expand to names
- Source: `finviz_13f_aggregate.{ticker}` (non-authoritative)

**Required Implementation**:

```python
def fetch_sec_13f_holders(cusip, ticker, quarter_end='latest'):
    """
    Fetch top-10 institutional managers from SEC Form 13F Data Sets
    
    Data Source: https://www.sec.gov/data-research/sec-markets-data/form-13f-data-sets
    Format: Quarterly TSV files (updated Feb, May, Aug, Nov)
    Files per quarter:
      - INFOTABLE_1.tsv: Holdings data (CUSIP, shares, value, manager CIK)
      - COVERPAGE.tsv: Quarter-end dates
      - MANAGER.tsv: Manager names (CIK → Institution name)
    
    Algorithm:
    1. Download latest quarter's INFOTABLE TSV
    2. Filter by CUSIP (or ticker if CUSIP unavailable)
    3. Aggregate total shares/value by manager CIK
    4. Join with MANAGER.tsv to get institution names
    5. Sort by total value DESC, return top 10
    6. Extract quarter-end date from COVERPAGE.tsv
    
    Returns:
    {
        'holders': [
            {'name': 'Vanguard Group Inc', 'shares': 123456789, 'value': 12345678900},
            ...
        ],
        'quarter_end': '2025-06-30',
        'source': 'sec_form_13f.Q2_2025'
    }
    """
    pass  # Implementation placeholder
```

**Integration Point** (extract_stock_data.py:1815):
```python
# Replace this:
holders = extract_13f_holders_with_gemini(ticker, cik)
if holders:
    data['ch5_ownership']['top_institutional_holders']['value'] = holders
    data['ch5_ownership']['top_institutional_holders']['source'] = f'finviz_13f_aggregate.{ticker}'

# With this:
cusip = get_cusip_for_ticker(ticker)  # New helper function
holders_data = fetch_sec_13f_holders(cusip, ticker)
if holders_data and holders_data['holders']:
    # Format: ["Institution Name (shares: X, value: $Y)", ...]
    formatted_holders = [
        f"{h['name']} ({h['shares']:,} shares, ${h['value']/1e9:.2f}B)"
        for h in holders_data['holders'][:10]
    ]
    data['ch5_ownership']['top_institutional_holders']['value'] = formatted_holders
    data['ch5_ownership']['top_institutional_holders']['source'] = holders_data['source']
    data['ch5_ownership']['top_institutional_holders']['quarter_end'] = holders_data['quarter_end']
```

**Quality Gate Update** (extract_stock_data.py:1912-1916):
```python
# Change warning to passed gate when 13F implemented:
if '13f' in data['ch5_ownership']['top_institutional_holders'].get('source', '').lower():
    quality_gates['passed'].append({
        'gate': 'Institutional holders from SEC 13F',
        'details': f"Top-10 as of {data['ch5_ownership']['top_institutional_holders'].get('quarter_end', 'N/A')}"
    })
```

---

### 2. FINRA Short Interest with Settlement Dates

**Current Implementation** (extract_stock_data.py ~1700s, uses Finviz):
- Source: Finviz scraping (no settlement date)
- Field: `ch4_market_sentiment.short_interest_pct_float`

**Required Implementation**:

```python
def fetch_finra_short_interest(ticker, exchange='NASDAQ'):
    """
    Fetch short interest from FINRA Rule 4560 reporting
    
    Data Source: https://www.finra.org/finra-data/browse-catalog/equity-short-interest
    Schedule: Bi-monthly (settlement dates: 15th and last day of month)
    Reporting Lag: ~6 business days after settlement
    
    FINRA provides consolidated short interest data via:
    - Web interface: https://www.finra.org/finra-data/browse-catalog/equity-short-interest/data
    - Possible bulk download (check current API availability)
    
    Returns:
    {
        'short_interest': 12345678,  # Total shares short
        'pct_float': 2.34,  # % of float
        'settlement_date': '2025-09-30',  # FINRA settlement date
        'report_date': '2025-10-08',  # When FINRA published
        'source': 'finra_rule_4560.settlement_2025-09-30'
    }
    """
    # Note: FINRA may require web scraping or CSV download
    # Check if they have a programmatic API as of 2025
    pass
```

**Integration Point**:
```python
# Add new field to ch4_market_sentiment:
data['ch4_market_sentiment']['short_interest_settlement_date'] = {
    'value': None,
    'source': 'finra_rule_4560',
    'extraction_status': 'pending'
}

# Update extraction:
finra_data = fetch_finra_short_interest(ticker)
if finra_data:
    data['ch4_market_sentiment']['short_interest_pct_float']['value'] = finra_data['pct_float']
    data['ch4_market_sentiment']['short_interest_pct_float']['source'] = finra_data['source']
    data['ch4_market_sentiment']['short_interest_settlement_date']['value'] = finra_data['settlement_date']
    data['ch4_market_sentiment']['short_interest_settlement_date']['extraction_status'] = 'extracted'
```

**Quality Gate Update** (extract_stock_data.py:1919-1925):
```python
# Change warning to passed when FINRA implemented:
settlement_date = data['ch4_market_sentiment'].get('short_interest_settlement_date', {}).get('value')
if settlement_date:
    quality_gates['passed'].append({
        'gate': 'Short interest from FINRA Rule 4560',
        'details': f"As of settlement date {settlement_date}"
    })
```

---

## Implementation Priority

**High Priority (Decision-Critical)**:
1. ✅ Phase 2 core (COMPLETE): 10-Q fallback, revenue refresh, EV calculations
2. 🔄 SEC 13F parser: Institutional holder concentration affects investment thesis
3. 🔄 FINRA short interest: Settlement dates required for days-to-cover accuracy

**Medium Priority (Enhancement)**:
- Add CUSIP lookup helper function
- Cache quarterly 13F files locally to reduce SEC API load
- Add fallback to previous quarter if current quarter not yet published

---

## Testing Checklist

Once implemented, verify:
- [ ] META 13F shows Vanguard/BlackRock/State Street (not ETFs)
- [ ] GOOG 13F shows same institutional managers
- [ ] AAPL 13F shows institutional concentration
- [ ] All three show quarter-end date (e.g., "2025-06-30")
- [ ] Short interest shows bi-monthly settlement date (15th or month-end)
- [ ] Quality gates pass for 13F and FINRA
- [ ] Provenance block lists SEC 13F endpoint + quarter

---

## Acceptance Criteria (from user audit)

✅ **EV Bridge**: MC + Debt - (Cash + MS) with as-of dates  
✅ **Revenue**: Through 2024 from companyfacts  
✅ **Margins**: GM/OM from quarterly 10-Q  
⚠️ **13F Holders**: Top-10 institutional managers with quarter-end  
⚠️ **Short Interest**: FINRA % with settlement date  

**Current Status**: 3/5 gates passing (Phase 2 complete)  
**Target**: 5/5 gates passing (Phase 2B complete)

---

## Notes

- SEC 13F files are ~500MB-1GB per quarter (TSV format)
- Consider implementing incremental download or API if SEC provides one
- FINRA short interest may require web scraping if no API exists
- Both datasets update on known schedules (quarterly for 13F, bi-monthly for FINRA)
- Cache locally with expiration dates to minimize API calls

