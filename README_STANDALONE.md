# Stock Data Extraction - Standalone Version

This folder contains a fully self-contained stock data extraction system that can be copied anywhere and run independently.

## Quick Start

```bash
# Install dependencies
pip install -r requirements.txt

# Run extraction
python3 extract.py TICKER
```

## Files Included

### Core Files
- `extract.py` - Main extraction script
- `config.py` - Configuration (loads from local .env)
- `schema.json` - Data schema definition
- `.env` - API keys (DO NOT commit to git)
- `requirements.txt` - Python dependencies
- `.gitignore` - Git ignore rules

### Documentation
- `README.md` - Original project documentation
- `FINAL_AUDIT_RESPONSE.md` - Quality audit results
- `AUDIT_RESPONSE_SUMMARY.md` - Audit summary
- Various fix documentation files

### Output
- `extractions/` - JSON output files for each ticker

## API Keys Required

The `.env` file contains:
- `GEMINI_API_KEY` - Google Gemini for parsing 10-Q/10-K filings
- `ALPHAVANTAGE_API_KEY` - AlphaVantage for stock price/overview data

SEC EDGAR APIs require no authentication (just User-Agent header).

## Usage

```bash
# Extract single ticker
python3 extract.py MRVL

# Output will be saved to:
# extractions/stock_data_MRVL.json
```

## Quality Gates

Each extraction validates:
1. ✅ SEC XBRL companyfacts retrieved
2. ✅ Leadership identified (CEO/CFO)
3. ✅ EV Bridge complete (Enterprise Value calculation)

## What Gets Extracted

- **Ch1 Business**: Company name, ticker, sector, industry, market cap
- **Ch2 Management**: CEO, CFO names
- **Ch3 Financials**: Revenue (5Y), margins, cash, debt, enterprise value
- **Ch4 Market Sentiment**: Current price, analyst ratings, short interest
- **Ch5 Ownership**: Insider/institutional ownership percentages
- **Ch6 Risk/SWOT**: (Pending implementation)
- **Ch7 Valuation**: (Pending DCF implementation)

## Recent Fixes (Decision-Grade)

### MRVL (7/10 → Decision-Grade):
- ✅ Company name: Now uses SEC submissions (authoritative)
- ✅ Net margin: Calculated from 10-Q filing (not AlphaVantage)

### MSFT (6/10 → 9/10):
- ✅ Liquidity: Total cash + short-term investments ($94.6B)
- ✅ Gross margin: Period-matched calculation (68.82%)

### NVDA (8/10 → 9/10):
- ✅ Liquidity breakdown: Cash + marketable securities
- ✅ EV bridge: Explicit with as-of dates

## Known Limitations (Phase 2B - Not Blocking)

- Top-10 institutional holders: Requires SEC Form 13F integration
- Short interest dates: Requires FINRA Rule 4560 settlement dates
- DCF valuation: Pending implementation

## Portability

This folder is fully portable - copy it anywhere with Python 3.8+ and run:

```bash
pip install -r requirements.txt
python3 extract.py TICKER
```

No external dependencies on parent directories.
