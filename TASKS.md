# Data Extraction Tasks

**Goal**: Complete all data requirements from `prompt.txt` for any US stock

**Current Completion**: 34% (22/64 requirements) ⬆️ +7 completed in this session

---

## CH1: Business Analysis (4/12 complete)

### ✅ Complete
- [x] Business model & revenue streams
- [x] Key products/services
- [x] Market position & scale
- [x] Primary value proposition

### 🔴 Missing
- [ ] **Task 1.1**: Extract market trends & growth potential from 10-K Item 7 (MD&A)
- [ ] **Task 1.2**: Extract competitive landscape from 10-K Item 1 (Business section)
- [ ] **Task 1.3**: Extract regulatory environment from 10-K Item 1
- [ ] **Task 1.4**: Extract barriers to entry from 10-K Item 1
- [ ] **Task 1.5**: Analyze brand strength (qualitative from description + market share data)
- [ ] **Task 1.6**: Calculate cost advantages from margin trends (5-year gross/operating margin analysis)
- [ ] **Task 1.7**: Identify network effects/switching costs from 10-K Item 1
- [ ] **Task 1.8**: Extract unique assets/capabilities from 10-K Item 1

---

## CH2: Management Evaluation (2/11 complete)

### ✅ Complete
- [x] **Task 2.10**: Calculate ROIC current (Net Income / Invested Capital) - COMPLETED: Added NOPAT/Invested Capital calculation
- [x] **Task 2.11**: Calculate ROIC 5-year average - COMPLETED: Averaging 5-year ROIC series

### ⚠️ Partial
- [ ] **Task 2.1**: Fix CEO/CFO extraction (replace Gemini with regex-based DEF 14A parser)

### 🔴 Missing
- [ ] **Task 2.2**: Extract management track record (tenure from DEF 14A, prior roles)
- [ ] **Task 2.3**: Analyze crisis response history (8-K filings during market downturns)
- [ ] **Task 2.4**: Assess communication transparency (earnings call transcripts, shareholder letters)
- [ ] **Task 2.5**: Check ethical reputation (litigation from 10-K Item 3, governance scores)
- [ ] **Task 2.6**: Calculate CapEx as % of revenue (investment in core business)
- [ ] **Task 2.7**: Extract M&A activity from 10-K Item 7 + 8-K filings
- [ ] **Task 2.8**: Extract share buyback history from Cash Flow Statement (5-year)
- [ ] **Task 2.9**: Extract dividend history from Cash Flow Statement (5-year)

---

## CH3: Financial Analysis (11/18 complete)

### ✅ Complete
- [x] Market Cap
- [x] Gross margin (current)
- [x] Operating margin (current)
- [x] Net margin (current)
- [x] Revenue 5-year series (raw data)
- [x] Enterprise Value
- [x] **Task 3.1**: Calculate revenue growth 5-year CAGR - COMPLETED: Using compound growth formula on revenue series
- [x] **Task 3.2**: Extract Free Cash Flow 5-year series - COMPLETED: OCF - CapEx for each matching period
- [x] **Task 3.4**: Fix debt-to-equity calculation - COMPLETED: Using StockholdersEquity from XBRL
- [x] **Task 3.5**: Calculate current ratio - COMPLETED: AssetsCurrent / LiabilitiesCurrent
- [x] **Task 3.8**: Extract P/E ratio - COMPLETED: Added source field and float conversion from AlphaVantage

### 🔴 Missing
- [ ] **Task 3.3**: Calculate earnings consistency (net income 5-10 year trend, coefficient of variation)
- [ ] **Task 3.6**: Extract dividend per share history (5-year)
- [ ] **Task 3.7**: Calculate dividend growth rate (5-year CAGR)
- [ ] **Task 3.9**: Implement DCF model (2-stage growth model)
- [ ] **Task 3.10**: Calculate DCF fair value per share
- [ ] **Task 3.11**: Determine DCF growth rate assumption (from historical or analyst estimates)
- [ ] **Task 3.12**: Calculate DCF discount rate (WACC or default to 10%)

---

## CH4: Market Sentiment (5/8 complete)

### ✅ Complete
- [x] Current price
- [x] Analyst target price
- [x] Analyst consensus rating
- [x] 50-day moving average
- [x] 200-day moving average

### 🔴 Missing
- [ ] **Task 4.1**: Integrate news API (newsapi.org or Benzinga) for recent news
- [ ] **Task 4.2**: Perform sentiment analysis on recent news headlines
- [ ] **Task 4.3**: Replace Finviz short interest with FINRA API integration

---

## CH5: Ownership Structure (1/4 complete)

### ✅ Complete
- [x] Insider ownership %

### ⚠️ Partial
- [ ] **Task 5.1**: Parse Form 4 for insider transaction dollar amounts (not just counts)

### 🔴 Missing
- [ ] **Task 5.2**: Implement SEC 13F parser for top 10 institutional holders
- [ ] **Task 5.3**: Calculate ownership concentration (Herfindahl index from 13F data)
- [ ] **Task 5.4**: Extract institutional ownership % (already in AlphaVantage - fix extraction)

---

## CH6: Risk Assessment (0/6 complete)

### 🔴 Missing
- [ ] **Task 6.1**: Parse 10-K Item 1A Risk Factors section
- [ ] **Task 6.2**: Categorize risks (operational, financial, regulatory, market)
- [ ] **Task 6.3**: Extract SWOT strengths from 10-K Item 1 + financial metrics
- [ ] **Task 6.4**: Extract SWOT weaknesses from 10-K Item 1A + financial metrics
- [ ] **Task 6.5**: Extract SWOT opportunities from 10-K Item 7 (MD&A)
- [ ] **Task 6.6**: Extract SWOT threats including macro/geopolitical factors from 10-K

---

## CH7: Valuation Conclusion (0/4 complete)

### 🔴 Missing (dependent on other tasks)
- [ ] **Task 7.1**: Generate bull case summary (synthesis from Ch1-Ch6 positives)
- [ ] **Task 7.2**: Generate bear case summary (synthesis from Ch1-Ch6 negatives)
- [ ] **Task 7.3**: Calculate DCF value range (optimistic/pessimistic scenarios)
- [ ] **Task 7.4**: Generate neutral outlook (compare price to DCF range)

---

## Infrastructure Tasks

- [ ] **Task I.1**: Build SEC filing text extractor (10-K, 10-Q, DEF 14A, 8-K)
- [ ] **Task I.2**: Build section parser for 10-K (Item 1, 1A, 3, 7)
- [ ] **Task I.3**: Replace Gemini API with local table parser (avoid 403 errors)
- [ ] **Task I.4**: Add error handling for companies with missing XBRL tags
- [ ] **Task I.5**: Add fiscal year normalization (handle non-calendar year companies)
- [ ] **Task I.6**: Create validation suite (test on AAPL, MSFT, NVDA, TSLA, JPM)

---

## Priority Order (Recommended)

### Phase 1: Core Financials (High ROI)
1. Task 3.1 - Revenue CAGR
2. Task 3.2 - Free Cash Flow series
3. Task 3.8 - P/E ratio extraction
4. Task 3.9-3.12 - DCF model implementation
5. Task 2.10-2.11 - ROIC calculation

### Phase 2: SEC Filing Text Extraction
6. Task I.1-I.2 - Build filing parser infrastructure
7. Task 6.1-6.2 - Risk factors extraction
8. Task 1.2-1.4 - Competitive/regulatory landscape
9. Task 1.1 - Market trends from MD&A

### Phase 3: Management & Capital Allocation
10. Task 2.1 - Fix CEO/CFO extraction
11. Task 2.8-2.9 - Buybacks & dividends
12. Task 2.6 - CapEx analysis
13. Task 3.6-3.7 - Dividend history

### Phase 4: Ownership & Sentiment
14. Task 5.2 - 13F institutional holders
15. Task 4.1-4.2 - News & sentiment
16. Task 5.1 - Insider transaction amounts

### Phase 5: Synthesis & Validation
17. Task 6.3-6.6 - SWOT analysis
18. Task 7.1-7.4 - Conclusion synthesis
19. Task I.6 - Validation suite

---

**Total Tasks**: 58 (41 data + 6 infrastructure + 11 partial fixes)

**Estimated Completion**:
- Phase 1: 2-3 days
- Phase 2: 3-4 days
- Phase 3: 2-3 days
- Phase 4: 2-3 days
- Phase 5: 1-2 days

**Total**: ~10-15 days for 100% data coverage

---

## Implementation Notes

### Session 1 - Phase 1 Core Financials (Partial)
**Date**: 2025-10-02
**Completed Tasks**: 7/58 (12% of total tasks)
**Time**: ~30 minutes

#### Tasks Completed:
1. ✅ **Task 3.1** - Revenue Growth 5Y CAGR
   - Implementation: Added CAGR calculation using compound growth formula: `((newest/oldest)^(1/years) - 1) * 100`
   - Location: `extract.py` line ~854-867
   - Extracts from existing revenue_5y_series
   - Tested on AAPL: 9.25% CAGR

2. ✅ **Task 3.2** - Free Cash Flow 5Y Series
   - Implementation: Extract OCF and CapEx series from XBRL, match by date, calculate FCF = OCF - CapEx
   - Location: `extract.py` line ~892-918
   - Tags used: `NetCashProvidedByUsedInOperatingActivities`, `PaymentsToAcquirePropertyPlantAndEquipment`
   - Tested on AAPL: 5 periods extracted, latest FCF = $108.8B (FY2024)

3. ✅ **Task 3.4** - Debt-to-Equity Ratio Fix
   - Implementation: Extract `StockholdersEquity` from XBRL, calculate D/E = TotalDebt / Equity
   - Location: `extract.py` line ~881-890
   - Handles missing equity tag gracefully
   - Tested on AAPL: D/E = 1.39

4. ✅ **Task 3.5** - Current Ratio
   - Implementation: Extract `AssetsCurrent` and `LiabilitiesCurrent` from XBRL, calculate ratio
   - Location: `extract.py` line ~869-879
   - Tested on AAPL: Current Ratio = 0.87 (below 1.0 is typical for Apple's efficient working capital)

5. ✅ **Task 3.8** - P/E Ratio Extraction
   - Implementation: Fixed existing extraction to add source field and convert to float
   - Location: `extract.py` line ~568-573
   - Already extracted from AlphaVantage, just added proper metadata
   - Tested on AAPL: P/E = 38.76

6. ✅ **Task 2.10** - ROIC Current
   - Implementation: Calculate NOPAT (Net Income + Interest*(1-tax)) / Invested Capital (Debt + Equity - Cash)
   - Location: `extract.py` line ~920-966
   - Assumes 21% corporate tax rate when not available
   - Limitation: Uses current balance sheet values for invested capital (not period-specific)
   - Tested on AAPL: ROIC = 77.25% (exceptional capital efficiency)

7. ✅ **Task 2.11** - ROIC 5Y Average
   - Implementation: Calculate ROIC for each year in net income series, average the results
   - Location: Same section as 2.10
   - Tested on AAPL: 5Y Avg ROIC = 74.57%

#### Technical Details:
- All calculations use existing XBRL data (no new APIs needed)
- Gracefully handle missing data (checks for None/zero before calculation)
- Log output for debugging each calculation
- Results stored in schema.json structure with proper status tracking

#### Validation:
- Tested with: AAPL (calendar year-end, mega-cap tech)
- All calculations completed successfully
- ROIC of 77% for Apple is consistent with public estimates (very high capital efficiency)
- FCF series shows steady growth: $73B (2020) → $109B (2024)

#### Known Limitations:
1. ROIC calculation uses current balance sheet values for all historical periods (invested capital should ideally use period-specific balance sheet data)
2. Tax rate assumed at 21% when actual tax expense not available from XBRL
3. FCF calculation depends on matching dates between OCF and CapEx series (may miss periods if dates don't align)

#### Next Steps:
- Continue Phase 1 with DCF model (Tasks 3.9-3.12)
- Then add dividend extraction (Tasks 3.6-3.7, 2.8-2.9)
- Validate calculations on non-calendar year-end companies (e.g., COST, WMT)
