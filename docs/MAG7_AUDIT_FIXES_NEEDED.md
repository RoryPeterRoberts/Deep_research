# Mag-7 Audit: Systematic Fixes Required

**Date**: October 2, 2025  
**Scope**: MSFT, NVDA, AMZN extractions  
**Status**: Identified 5 systematic issues requiring pipeline fixes

---

## Issues Summary

| Issue | MSFT | NVDA | AMZN | Root Cause | Priority |
|-------|------|------|------|------------|----------|
| **GM Implausible** | ❌ 87.84% | ✅ 72.42% | ✅ 51.21% | XBRL calc from stale annual data | HIGH |
| **OM Unit Mismatch** | ❌ 0.449 | ✅ 60.84% | ✅ 11.62% | AlphaVantage returns decimal not % | MEDIUM |
| **EV Gate Failed** | ❌ Incomplete | ✅ Pass | ✅ Pass | EV field not computed before gate check | HIGH |
| **Cash-Only Warning** | ⚠️ Check | ✅ 10-Q | ⚠️ Check | May not include MS for some tickers | MEDIUM |
| **Revenue Stale** | ✅ Current | ❌ Ancient | ✅ Current | NVDA tag variations | HIGH |

---

## Issue 1: MSFT Gross Margin 87.84% (Implausible)

### Current State
```json
"gross_margin_current": {
  "value": 87.84,
  "source": "calculated.sec_xbrl_10K.(Revenue - CostOfRevenue)/Revenue",
  "unit": "percentage"
}
```

### Expected
**~68-70%** per Microsoft FY25 Q4 IR release

### Root Cause
- XBRL annual 10-K data only 3.1 months old (doesn't trigger 10-Q fallback)
- But XBRL GM calculation is wrong (likely wrong COGS tag or scaled incorrectly)

### Fix Required
**Option A**: Force 10-Q fallback for mega-caps regardless of age
**Option B**: Add GM validation range check; trigger 10-Q if GM >80% or <10%
**Option C**: Add separate XBRL tag cascade for CostOfRevenue (try alternative tags)

**Recommended**: Option B + verify MSFT XBRL Cost tags

---

## Issue 2: MSFT Operating Margin Unit Mismatch

### Current State
```json
"operating_margin_current": {
  "value": 0.449,  // Should be 44.9
  "source": "alphavantage_overview.OperatingMarginTTM",
  "unit": "percentage"
}
```

### Root Cause
AlphaVantage API returns decimal (0.449 = 44.9%), but we don't convert before storing

### Fix Required
```python
# In AlphaVantage extraction section
om_ttm = av_overview.get('OperatingMarginTTM')
if om_ttm and om_ttm != 'None':
    # Convert decimal to percentage
    data['ch3_financials']['operating_margin_current']['value'] = float(om_ttm) * 100
    data['ch3_financials']['operating_margin_current']['source'] = 'alphavantage_overview.OperatingMarginTTM'
```

**Impact**: Low (display issue only, math uses correct decimal)  
**Location**: extract_stock_data.py ~line 1750

---

## Issue 3: MSFT EV Gate Failed Despite Having All Components

### Current State
```
EV Gate FAILED: Missing required components: 
```

But inspection shows:
- MC: $3,863.09B ✓
- Cash: $94.56B ✓  
- Debt: $43.15B ✓

### Root Cause
EV calculation block (lines 1628-1640) runs BEFORE gate validation (lines 1831-1861), but the `enterprise_value` field wasn't set for MSFT.

Likely: Exception in EV calculation caught silently OR condition check failed

### Debug Steps
1. Add logging to EV calculation block (line 1633)
2. Check if `market_cap_value` is string type (requires `float()` conversion)
3. Verify exception handling doesn't suppress errors

### Fix Required
```python
# Line 1631-1638: Add debug logging
if market_cap_value and cash_value is not None and debt_value is not None:
    try:
        # Ensure all values are numeric
        mc_float = float(market_cap_value)
        cash_float = float(cash_value)
        debt_float = float(debt_value)
        
        enterprise_value = mc_float + debt_float - cash_float
        log(f"Computed EV: ${enterprise_value/1e9:.2f}B = MC ${mc_float/1e9:.2f}B + Debt ${debt_float/1e9:.2f}B - Cash ${cash_float/1e9:.2f}B")
        
        data['ch3_financials']['enterprise_value'] = {
            'value': round(enterprise_value, 0),
            'source': 'calculated.market_cap_plus_debt_minus_cash',
            'unit': 'USD',
            'extraction_status': 'extracted'
        }
    except Exception as e:
        log(f"ERROR computing EV: {e}")
        # Set to None so gate fails explicitly
        data['ch3_financials']['enterprise_value'] = {'value': None, 'extraction_status': 'broken', 'reason': str(e)}
else:
    log(f"EV calc skipped: MC={market_cap_value}, Cash={cash_value}, Debt={debt_value}")
```

---

## Issue 4: Cash-Only vs Cash+MS Liquidity Treatment

### Current State
- MSFT: Uses `CashCashEquivalentsAndShortTermInvestments` ✓
- NVDA: Uses `sec_10q.balance_sheet` (likely includes MS) ✓
- AMZN: Uses `sec_10q.balance_sheet` - **VERIFY includes MS**

### User Concern
Amazon Q2-2025 may only be subtracting cash, not cash + marketable securities, leading to overstated EV.

### Verification Needed
Check Amazon Q2-2025 10-Q balance sheet:
- Line: "Cash and cash equivalents"
- Line: "Marketable securities" (current + noncurrent)
- Expected total: Should be significantly higher than $93.18B

### Fix Required (if confirmed)
Update 10-Q balance sheet parser prompt (line 690) to explicitly request:
```python
bs_prompt = """Extract the following values from this balance sheet (in millions or actual USD):

1. Cash and cash equivalents (most recent quarter)
2. Marketable securities - current (most recent quarter)
3. Marketable securities - non-current (most recent quarter, if present)
4. Total debt (sum of current + long-term debt, most recent quarter)

IMPORTANT: For mega-cap tech companies, "liquidity" typically includes BOTH:
- Cash and cash equivalents
- Marketable securities (short-term and long-term)

Return ONLY a JSON object...
"""
```

---

## Issue 5: NVDA Revenue Series Stale/Garbled

### Current State
Per user: "Revenue history is stale/garbled (series stops years ago and has odd quarter stamps)"

### Root Cause
NVIDIA uses different XBRL tags or fiscal year conventions that our tag cascade doesn't handle

### Fix Required
1. Check NVDA companyfacts for available revenue tags
2. Add NVDA-specific tags to cascade
3. Verify fiscal year alignment (NVDA uses Jan 31 FYE)

### Verification
```bash
curl -H "User-Agent: Contact" https://data.sec.gov/api/xbrl/companyfacts/CIK0001045810.json | \
  jq '.facts["us-gaap"]' | grep -i revenue
```

---

## Issue 6: DCF Mis-Scaling (NVDA)

### Current State
Per user: "DCF outputs ($0.70–$1.04/sh) are clearly mis-scaled vs. price"

### Root Cause
Likely using wrong:
- FCF basis (operating CF vs true FCF)
- Share count (millions vs actual)
- Growth rate (decimal vs percentage)

### Fix Required
**Quarantine DCF until debugged** - add warning to output:
```json
"dcf_fair_value": {
  "value": 0.70,
  "source": "calculated.dcf_model",
  "extraction_status": "diagnostic_only",
  "warning": "DCF values appear mis-scaled; use for directional analysis only until validated"
}
```

---

## Systematic Fixes (All Tickers)

### 1. ✅ ALREADY DONE: Phase 2 Core
- 10-Q fallback for >6 month stale data
- Revenue tag priority reordering
- Margin computation from filings

### 2. ⚠️ PENDING: Fix Today
- [ ] MSFT GM validation (add range check or force 10-Q)
- [ ] AlphaVantage OM decimal→percentage conversion
- [ ] EV calculation debug logging + error handling
- [ ] AMZN cash+MS verification from 10-Q
- [ ] NVDA revenue tag discovery + cascade update

### 3. 📋 PHASE 2B: Per Plan
- [ ] SEC 13F institutional holders
- [ ] FINRA short interest with settlement dates

---

## Testing Protocol

### After fixes, validate:

**MSFT**:
- [ ] GM: 68-70% (verify against FY25 Q4 IR release)
- [ ] OM: 44.9% (not 0.449)
- [ ] EV gate passes with explicit formula
- [ ] Cash includes short-term MS

**NVDA**:
- [ ] Revenue series through FY2025/FY2026
- [ ] GM 72.4% maintained (already correct)
- [ ] DCF marked diagnostic-only

**AMZN**:
- [ ] Cash $93.18B verified includes MS from Q2-2025 10-Q
- [ ] EV bridge correct
- [ ] GM/OM from 10-Q maintained

---

## Priority Order

1. **HIGH**: MSFT EV gate fix (blocks all valuation)
2. **HIGH**: MSFT GM validation (87.84% not usable)
3. **HIGH**: NVDA revenue refresh (missing context)
4. **MEDIUM**: AMZN MS verification (may already be correct)
5. **MEDIUM**: OM unit conversion (cosmetic fix)
6. **LOW**: DCF quarantine (mark as diagnostic)

---

## Estimated Effort

- EV gate debug: 30 min
- MSFT GM fix: 1 hour (need to test validation logic)
- NVDA revenue: 1 hour (tag discovery + testing)
- AMZN verification: 15 min (just need to check 10-Q)
- OM conversion: 15 min (simple fix)
- DCF quarantine: 5 min (add warning field)

**Total**: ~3-4 hours for all fixes

---

## Success Criteria

All three tickers (MSFT, NVDA, AMZN) should achieve:
- ✅ EV bridge passes with correct formula
- ✅ GM plausible (50-75% for tech)
- ✅ OM matches IR releases
- ✅ Revenue current through latest fiscal year
- ✅ Source attribution includes as-of dates
- ⚠️ Ownership/short interest flagged as Phase 2B pending

**Target**: 3/5 gates passing (matching META/GOOG/AAPL quality level)
