#!/usr/bin/env python3
"""
Main entry point for the stock data extraction tool.
This script coordinates the extraction of data from various sources,
processes it, and generates a comprehensive JSON report.
"""

import sys
import json
from datetime import datetime

# Configuration and utility imports
from config import *
from utils import log
import sys

# Data extractor imports
from sec_data_extractor import (
    get_cik_from_ticker, get_sec_company_name, get_sec_xbrl_facts,
    get_latest_fact_value, get_latest_fact_with_date, get_fact_for_period,
    get_fact_series, fetch_latest_10q
)
from gemini_extractor import (
    extract_financials_from_10q, get_executive_with_ai_fallback,
    get_business_description_with_ai_fallback, extract_competitors_with_search,
    extract_market_share_with_search, extract_tam_with_search,
    extract_ceo_tenure_with_search, extract_ceo_background_with_search,
    extract_forward_pe_with_search, extract_eps_estimates_with_search,
    extract_52week_range_with_search, extract_recent_news_with_search,
    extract_industry_growth_rate_with_search, extract_regulatory_environment_with_search,
    extract_ma_activity_with_search, extract_beta_with_search,
    extract_brand_value_with_search, extract_activist_presence_with_search,
    extract_risk_factors_with_search
)
from financial_calculator import (
    get_alphavantage_overview, get_alphavantage_price,
    extract_peer_multiples_with_alphavantage, calculate_revenue_cagr,
    calculate_margin_trends, calculate_dcf_fair_value,
    calculate_current_ratio, calculate_debt_to_equity,
    calculate_roa, calculate_roe, calculate_quick_ratio,
    calculate_book_value_per_share, calculate_working_capital,
    calculate_pb_ratio, calculate_dividend_yield, calculate_fcf_yield
)
from finviz_extractor import get_short_interest_from_finviz


def extract_stock_data(ticker):
    """Main extraction function."""
    if not GEMINI_API_KEY:
        log("CRITICAL ERROR: The GEMINI_API_KEY environment variable is not set.")
        log("This key is required for all AI-powered data extractions.")
        log("Please set the GEMINI_API_KEY in your environment and re-run the script.")
        sys.exit(1)

    with open('schema.json', 'r') as f:
        data = json.load(f)

    data['meta']['ticker'] = ticker
    data['meta']['extraction_date'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    cik = get_cik_from_ticker(ticker)
    data['meta']['cik'] = cik or "NOT_FOUND"
    if not cik:
        log("ERROR: Could not find CIK for ticker. Aborting.")
        return data

    # --- Initial Data Fetch ---
    log("--- Fetching Initial Data ---")
    av_overview = get_alphavantage_overview(ticker)
    price, price_date = get_alphavantage_price(ticker)
    sec_facts = get_sec_xbrl_facts(cik)

    # --- Chapter 1: Business ---
    log("--- Starting Chapter 1: Business ---")
    company_name = av_overview.get('Name') if av_overview else "N/A"
    sec_name = get_sec_company_name(cik)
    if sec_name:
        company_name = sec_name
        data['ch1_business']['company_name']['source'] = 'sec_submissions.name'
    data['ch1_business']['company_name']['value'] = company_name

    market_cap_str = av_overview.get('MarketCapitalization') if av_overview else '0'
    market_cap_value = float(market_cap_str) if market_cap_str and market_cap_str != 'None' else 0
    data['ch1_business']['market_cap']['value'] = market_cap_value

    if av_overview:
        data['ch1_business']['sector']['value'] = av_overview.get('Sector')
        data['ch1_business']['industry']['value'] = av_overview.get('Industry')
        data['ch1_business']['exchange']['value'] = av_overview.get('Exchange')
        desc_result = get_business_description_with_ai_fallback(ticker, cik, market_cap_value, company_name, av_overview.get('Description'))
        data['ch1_business']['business_model_description'].update(desc_result)

    industry = data['ch1_business'].get('industry', {}).get('value')
    if industry and company_name:
        data['ch1_business']['key_competitors'] = extract_competitors_with_search(ticker, company_name, industry, market_cap_value)
        data['ch1_business']['market_share'] = extract_market_share_with_search(ticker, company_name, industry, market_cap_value)
        data['ch1_business']['total_addressable_market'] = extract_tam_with_search(industry, market_cap_value)
        data['ch1_business']['industry_growth_rate'] = extract_industry_growth_rate_with_search(industry, market_cap_value)
        data['ch1_business']['regulatory_environment'] = extract_regulatory_environment_with_search(ticker, company_name, industry, market_cap_value)

    if company_name:
        data['ch1_business']['brand_value'] = extract_brand_value_with_search(company_name, market_cap_value)

    # --- Chapter 2: Management ---
    log("--- Starting Chapter 2: Management ---")
    ceo_result = get_executive_with_ai_fallback(ticker, cik, market_cap_value, company_name, role='CEO')
    data['ch2_management']['ceo_name'].update(ceo_result)
    ceo_name = ceo_result.get('name')

    if ceo_name:
        tenure_result = extract_ceo_tenure_with_search(ticker, company_name, ceo_name, market_cap_value)
        data['ch2_management']['ceo_name'].update(tenure_result)
        background_result = extract_ceo_background_with_search(ceo_name, company_name, market_cap_value)
        data['ch2_management']['ceo_name']['background'] = background_result

    cfo_result = get_executive_with_ai_fallback(ticker, cik, market_cap_value, company_name, role='CFO')
    data['ch2_management']['cfo_name'].update(cfo_result)

    if company_name:
        data['ch2_management']['ma_activity'] = extract_ma_activity_with_search(ticker, company_name, market_cap_value)

    # --- Chapter 3: Financials ---
    log("--- Starting Chapter 3: Financials ---")
    if sec_facts:
        # Revenue
        revenue_series = get_fact_series(sec_facts, 'RevenueFromContractWithCustomerExcludingAssessedTax', 5)
        if not revenue_series:
            revenue_series = get_fact_series(sec_facts, 'Revenues', 5)
        data['ch3_financials']['revenue_5y_series']['value'] = revenue_series

        # Financial Ratios
        total_equity = get_latest_fact_value(sec_facts, 'StockholdersEquity')
        total_debt = get_latest_fact_value(sec_facts, 'LongTermDebtAndCapitalLeaseObligations') # Simplified
        net_income = get_latest_fact_value(sec_facts, 'NetIncomeLoss')
        total_assets = get_latest_fact_value(sec_facts, 'Assets')
        current_assets = get_latest_fact_value(sec_facts, 'AssetsCurrent')
        current_liabilities = get_latest_fact_value(sec_facts, 'LiabilitiesCurrent')
        inventory = get_latest_fact_value(sec_facts, 'InventoryNet')
        shares_outstanding = get_latest_fact_value(sec_facts, 'WeightedAverageNumberOfSharesOutstandingBasic')

        data['ch3_financials']['current_ratio']['value'] = calculate_current_ratio(current_assets, current_liabilities)
        data['ch3_financials']['debt_to_equity']['value'] = calculate_debt_to_equity(total_debt, total_equity)
        data['ch3_financials']['roa']['value'] = calculate_roa(net_income, total_assets)
        data['ch3_financials']['roe']['value'] = calculate_roe(net_income, total_equity)
        data['ch3_financials']['quick_ratio']['value'] = calculate_quick_ratio(current_assets, inventory, current_liabilities)

        book_value_per_share = calculate_book_value_per_share(total_equity, shares_outstanding)
        data['ch3_financials']['book_value_per_share']['value'] = book_value_per_share
        data['ch3_financials']['pb_ratio']['value'] = calculate_pb_ratio(price, book_value_per_share)

    # --- Chapter 4: Market Sentiment ---
    log("--- Starting Chapter 4: Market Sentiment ---")
    data['ch4_market_sentiment']['current_price']['value'] = price
    data['ch4_market_sentiment']['price_date']['value'] = price_date

    if av_overview:
        data['ch4_market_sentiment']['analyst_target_price']['value'] = av_overview.get('AnalystTargetPrice')
        data['ch4_market_sentiment']['analyst_consensus_rating']['strong_buy'] = av_overview.get('AnalystRatingStrongBuy')
        data['ch4_market_sentiment']['analyst_consensus_rating']['buy'] = av_overview.get('AnalystRatingBuy')
        data['ch4_market_sentiment']['analyst_consensus_rating']['hold'] = av_overview.get('AnalystRatingHold')
        data['ch4_market_sentiment']['analyst_consensus_rating']['sell'] = av_overview.get('AnalystRatingSell')
        data['ch4_market_sentiment']['analyst_consensus_rating']['strong_sell'] = av_overview.get('AnalystRatingStrongSell')

    data['ch4_market_sentiment']['short_interest_pct_float']['value'] = get_short_interest_from_finviz(ticker)

    eps_result = extract_eps_estimates_with_search(ticker, company_name, market_cap_value)
    data['ch4_market_sentiment']['eps_estimate_current_fy'].update(eps_result.get('current_fy', {}))
    data['ch4_market_sentiment']['eps_estimate_next_fy'].update(eps_result.get('next_fy', {}))

    range_result = extract_52week_range_with_search(ticker, market_cap_value)
    data['ch4_market_sentiment']['52_week_high'].update(range_result)
    data['ch4_market_sentiment']['52_week_low'].update(range_result)

    data['ch4_market_sentiment']['beta'].update(extract_beta_with_search(ticker, market_cap_value))
    data['ch4_market_sentiment']['recent_news_headlines'].update(extract_recent_news_with_search(ticker, company_name, market_cap_value))

    # --- Chapter 5: Ownership ---
    log("--- Starting Chapter 5: Ownership ---")
    if av_overview:
        data['ch5_ownership']['insider_ownership_pct']['value'] = float(av_overview.get('PercentInsiders', 0))
        data['ch5_ownership']['institutional_ownership_pct']['value'] = float(av_overview.get('PercentInstitutions', 0))

    data['ch5_ownership']['activist_presence'].update(extract_activist_presence_with_search(ticker, company_name, market_cap_value))

    # --- Chapter 6: Risk/SWOT ---
    log("--- Starting Chapter 6: Risk/SWOT ---")
    data['ch6_risk_swot']['risks_from_10k'].update(extract_risk_factors_with_search(ticker, company_name, market_cap_value))

    # Final save
    output_path = f'extractions/stock_data_{ticker}.json'
    with open(output_path, 'w') as f:
        json.dump(data, f, indent=2)
    log(f"✓ Extraction complete: {output_path}")

    return data


if __name__ == '__main__':
    if len(sys.argv) != 2:
        print("Usage: python extract.py TICKER")
        sys.exit(1)
    ticker = sys.argv[1].upper()
    log(f"Starting extraction for {ticker}")
    extract_stock_data(ticker)