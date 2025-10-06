"""
This module contains all financial calculation and ratio logic for the stock data extraction tool.
It centralizes the computation of derived financial metrics.
"""

import requests
import time
from datetime import datetime

from config import ALPHAVANTAGE_API_KEY
from utils import log, log_data_source


def fetch_url(url, description, return_text=False):
    """Fetch URL with error handling and data source logging."""
    log_data_source('api', description, url)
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

def get_alphavantage_overview(ticker):
    """Get company overview from AlphaVantage"""
    url = f"https://www.alphavantage.co/query?function=OVERVIEW&symbol={ticker}&apikey={ALPHAVANTAGE_API_KEY}"
    return fetch_url(url, "AlphaVantage OVERVIEW")

def get_alphavantage_price(ticker):
    """Get latest price from AlphaVantage"""
    url = f"https://www.alphavantage.co/query?function=TIME_SERIES_DAILY_ADJUSTED&symbol={ticker}&apikey={ALPHAVANTAGE_API_KEY}"
    data = fetch_url(url, "AlphaVantage Daily Price")

    if data and 'Time Series (Daily)' in data:
        # Add a small delay for rate limiting if needed, though fetch_url handles logging
        time.sleep(0.5)
        latest_date = sorted(data['Time Series (Daily)'].keys(), reverse=True)[0]
        latest_data = data['Time Series (Daily)'][latest_date]
        price = float(latest_data['4. close'])
        return price, latest_date
    return None, None

def extract_peer_multiples_with_alphavantage(ticker, company_name, competitors_list, market_cap):
    """
    Extract peer valuation multiples (EV/Sales) using AlphaVantage API.
    """
    # ... (rest of the function)
    pass # Placeholder for the rest of the function


def calculate_revenue_cagr(revenue_series):
    """
    Calculates the 5-year Compound Annual Growth Rate (CAGR) for revenue.
    """
    if not revenue_series or len(revenue_series) < 2:
        return None, False

    # Check for gaps in the time series
    dates_sorted = [entry['date'] for entry in revenue_series]
    has_gap = False
    for i in range(len(dates_sorted) - 1):
        date1 = datetime.strptime(dates_sorted[i], '%Y-%m-%d')
        date2 = datetime.strptime(dates_sorted[i+1], '%Y-%m-%d')
        years_diff = abs((date1 - date2).days / 365.25)
        if years_diff > 1.5:
            has_gap = True
            break

    # Series is sorted newest to oldest
    oldest_revenue = revenue_series[-1]['value']
    newest_revenue = revenue_series[0]['value']
    num_years = len(revenue_series) - 1

    if oldest_revenue > 0 and num_years > 0:
        cagr = (pow(newest_revenue / oldest_revenue, 1 / num_years) - 1) * 100
        return round(cagr, 2), has_gap

    return None, has_gap

def calculate_margin_trends(series, series_name):
    """
    Calculates the trend direction for a given margin series (e.g., gross, operating).
    """
    if not series or len(series) < 2:
        return None

    oldest_margin = series[-1][series_name]
    newest_margin = series[0][series_name]
    margin_change = newest_margin - oldest_margin
    return round(margin_change, 2)

def calculate_dcf_fair_value(base_fcf, growth_rate, discount_rate, terminal_growth, shares_outstanding, net_debt):
    """
    Performs a 2-stage Discounted Cash Flow (DCF) calculation.
    """
    if base_fcf <= 0:
        return None, {}

    # Stage 1: High growth for 5 years
    pv_fcf_stage1 = 0
    fcf_projections = []
    for year in range(1, 6):
        projected_fcf = base_fcf * ((1 + growth_rate) ** year)
        pv_fcf = projected_fcf / ((1 + discount_rate) ** year)
        pv_fcf_stage1 += pv_fcf
        fcf_projections.append({
            'year': year,
            'fcf': round(projected_fcf, 0),
            'pv': round(pv_fcf, 0)
        })

    # Stage 2: Terminal value
    fcf_year5 = base_fcf * ((1 + growth_rate) ** 5)
    terminal_value = fcf_year5 * (1 + terminal_growth) / (discount_rate - terminal_growth)
    pv_terminal_value = terminal_value / ((1 + discount_rate) ** 5)

    enterprise_value_dcf = pv_fcf_stage1 + pv_terminal_value
    equity_value = enterprise_value_dcf - net_debt
    fair_value_per_share = equity_value / shares_outstanding

    details = {
        'fcf_projections': fcf_projections,
        'pv_fcf_stage1': round(pv_fcf_stage1, 0),
        'terminal_value': round(terminal_value, 0),
        'pv_terminal_value': round(pv_terminal_value, 0),
        'enterprise_value': round(enterprise_value_dcf, 0),
        'net_debt': round(net_debt, 0),
        'equity_value': round(equity_value, 0),
    }

    return round(fair_value_per_share, 2), details

def calculate_current_ratio(current_assets, current_liabilities):
    if current_assets and current_liabilities and current_liabilities > 0:
        return round(current_assets / current_liabilities, 2)
    return None

def calculate_debt_to_equity(total_debt, total_equity):
    if total_debt is not None and total_equity and total_equity > 0:
        return round(float(total_debt) / total_equity, 2)
    return None

def calculate_roa(net_income, total_assets):
    if net_income and total_assets and total_assets > 0:
        return round((net_income / total_assets) * 100, 2)
    return None

def calculate_roe(net_income, total_equity):
    if net_income and total_equity and total_equity > 0:
        return round((net_income / total_equity) * 100, 2)
    return None

def calculate_quick_ratio(current_assets, inventory, current_liabilities):
    if current_assets and current_liabilities and current_liabilities > 0:
        inventory_val = inventory or 0
        return round((current_assets - inventory_val) / current_liabilities, 2)
    return None

def calculate_book_value_per_share(total_equity, shares_outstanding):
    if total_equity and shares_outstanding and shares_outstanding > 0:
        return round(total_equity / shares_outstanding, 2)
    return None

def calculate_working_capital(current_assets, current_liabilities):
    if current_assets and current_liabilities:
        return current_assets - current_liabilities
    return None

def calculate_pb_ratio(price, book_value_per_share):
    if price and book_value_per_share and book_value_per_share > 0:
        return round(float(price) / book_value_per_share, 2)
    return None

def calculate_dividend_yield(annual_dividend, price):
    if annual_dividend and price and float(price) > 0:
        return round((annual_dividend / float(price)) * 100, 2)
    return None

def calculate_fcf_yield(fcf, market_cap):
    if fcf and market_cap and float(market_cap) > 0:
        return round((fcf / float(market_cap)) * 100, 2)
    return None