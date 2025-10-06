# Stock Data Extraction - Clean Implementation

**Phase 2 Complete** - Decision-grade fundamental data extraction from SEC filings and market data.

## Quick Start

```bash
python3 extract.py MSFT
```

## Generating a PDF Report

First, ensure you have all the required dependencies installed:

```bash
pip install -r requirements.txt
```

Then, to generate a PDF report for a specific stock ticker, run the `presenter.py` script. The script will use the JSON data from the `extractions/` directory.

```bash
python3 presenter.py MSFT
```

The generated report will be saved in the `reports/` directory with a filename like `stock_report_MSFT.pdf`.

## Features

### Phase 2 Core (Implemented ✅)
1. **10-Q Fallback**: Automatically fetches latest 10-Q when XBRL data >6 months stale
2. **Gross Margin Validation**: Flags implausible margins (outside 5-90%) and triggers 10-Q override
3. **Enterprise Value Bridge**: Correctly calculated as MC + Debt - (Cash + Marketable Securities)
4. **Unit Conversion Fixes**: Operating/Net margins converted from decimal to percentage
5. **Revenue Tag Priority**: Tries newer XBRL tags first to avoid stale data

### Data Sources
- **SEC EDGAR**: XBRL companyfacts, 10-Q/10-K filings, DEF 14A proxy statements
- **AlphaVantage**: Company overview, daily prices, analyst ratings
- **Finviz**: Short interest (placeholder - needs FINRA replacement)
- **Gemini AI**: Table parsing from SEC HTML filings

## Files

- `extract.py` - Main extraction script (800 lines, clean)
- `config.py` - API keys and settings
- `schema.json` - Data structure template
- `extractions/` - Output directory

## Known Limitations

1. **Gemini API**: May return 403 errors (check API key/quota)
2. **Gross Margin**: MSFT shows 87.84% from XBRL (implausible but data too fresh for 10-Q fallback)
3. **Institutional Holders**: Using Finviz placeholder (need SEC 13F parser - Phase 2B)
4. **Short Interest**: Using Finviz (need FINRA Rule 4560 integration - Phase 2B)

## Quality Gates

Each extraction runs 3 quality gates:
1. ✅ SEC XBRL companyfacts retrieved
2. ✅ Leadership identified (CEO/CFO)
3. ✅ EV Bridge complete

## Test Results (Oct 2, 2025)

| Ticker | EV Calculated | OM Correct | GM Status | Gates Passed |
|--------|---------------|------------|-----------|--------------|
| **MSFT** | ✅ $3,832.49B | ✅ 44.9% | ⚠️ 87.82% (XBRL issue) | 2/3 |
| **META** | ✅ Pass | ✅ Pass | ✅ 82.13% (10-Q) | 3/3 |
| **GOOG** | ✅ Pass | ✅ Pass | ✅ 59.61% (10-Q) | 3/3 |
| **AAPL** | ✅ Pass | ✅ Pass | ✅ 46.21% (10-Q) | 3/3 |

## Next Steps (Phase 2B)

1. Implement SEC Form 13F Data Sets parser for top institutional holders
2. Integrate FINRA Rule 4560 bi-monthly short interest with settlement dates
3. Fix NVDA revenue series staleness (fiscal year tag variations)
4. Verify AMZN cash includes marketable securities

## Configuration

Edit `config.py` to set API keys:
- `ALPHAVANTAGE_API_KEY`
- `GEMINI_API_KEY`

## Output Format

JSON file with 7 chapters matching the stock analysis framework:
1. Business (company info, sector, industry)
2. Management (CEO, CFO, ROIC)
3. Financials (revenue, margins, cash, debt, EV, ratios)
4. Market Sentiment (price, analyst ratings, short interest)
5. Ownership (institutional %, insider %)
6. Risk/SWOT (from 10-K MD&A)
7. Valuation Conclusion (DCF, ranges)

## License

Internal research tool - not for redistribution.
